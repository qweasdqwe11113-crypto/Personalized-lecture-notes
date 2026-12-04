"""Small, deterministic lecture plans and explicit character budgets, not an evaluator."""
import copy
from datetime import datetime, timezone
import hashlib
import json
import re

from course.profiles import CLASS_STRATEGIES, STRATEGIES
from lecture.prompts import retrieved

MATERIAL_BUDGET = 16000
CONTEXT_BUDGET = 56000
# Both budgets were set for lessons of up to 20 points. Past 20 they grow in proportion: each point beyond
# adds 800 characters of material, so it keeps its best passage, and 2800 of input, which also hold its
# state and teaching plan (about 750 characters a point in a whole-class lesson).
BUDGET_POINTS = 20


def scaled(budget, points):
    """A budget for a lesson of that many knowledge points."""
    return budget * max(points, BUDGET_POINTS) // BUDGET_POINTS


class LectureInputError(ValueError):
    pass


def plan_for(context, overrides=None):
    if overrides is not None and not isinstance(overrides, dict):
        raise LectureInputError('讲解安排格式无效，请重新读取当前课程。')
    states = context.get('states', []) if context.get('personalization_mode') != 'none' else []
    defaults = CLASS_STRATEGIES if context.get('personalization_mode') == 'class' else STRATEGIES
    allowed = {str(s['id']) for s in states}
    if overrides and set(overrides) - allowed:
        raise LectureInputError('讲解安排含不属于本次画像的知识点。无画像模式不发送个体安排。')
    result = []
    for state in states:
        action = (overrides or {}).get(str(state['id']), defaults[state['state']])
        if not isinstance(action, str) or not action.strip() or len(action.strip()) > 400:
            raise LectureInputError('每个知识点的讲解安排请填写 1—400 字。')
        evidence = state.get('recent_evidence', [])
        warnings = []
        dated = [e.get('observed_at') for e in evidence if e.get('observed_at')]
        spread = state.get('distribution')
        if spread is not None:
            if spread['unknown'] * 2 > state['class_size']:
                warnings.append('超过一半学生未诊断，班级判断依据有限。')
            if spread['needs_support'] and spread['mastered']:
                warnings.append('班内同时有需要补充和已掌握的学生，建议分层安排例题与练习。')
        if state['state'] == 'unknown':
            warnings.append('未诊断，不能当作薄弱。')
        elif not dated:
            warnings.append('依据未提供观察时间，请核对是否仍适用。')
        elif all((datetime.now(timezone.utc) - datetime.fromisoformat(d)).days > 90 for d in dated):
            warnings.append('所列证据均超过90天，请核对是否仍适用。')
        if any(e.get('decision') == 'retain' for e in evidence):
            warnings.append('存在保留原判断的证据，请核对差异；不自动更改掌握状态。')
        result.append(dict(knowledge_id=state['id'], name=state['name'], state=state['state'],
            evidence=state.get('evidence', ''), evidence_ids=[e['id'] for e in evidence],
            action=action.strip(), teacher_modified=action.strip()!=defaults[state['state']],
            target_section='核心讲解、例题与检验', warnings=warnings))
    return result


def _excerpts(material, query, quota):
    content = material['content']
    if len(content) <= quota:
        return material
    tokens = set(re.findall(r'[A-Za-z]{3,}|[\u4e00-\u9fff]{2,}', query))
    # Long Chinese phrases also contribute short terms, without guessing semantics.
    tokens |= {s[i:i+2] for s in list(tokens) for i in range(0, len(s)-1, 2)}
    width = min(900, quota)
    windows = [(start, min(start + width, len(content))) for start in range(0, len(content), max(1,width-100))]
    windows.sort(key=lambda r: (-sum(content[r[0]:r[1]].count(t) for t in tokens), r[0]))
    chosen, used = [], 0
    for start, end in windows:
        if any(start < b and end > a for a,b in chosen):
            continue
        separator = 3 if chosen else 0
        end = min(end, start + quota - used - separator)
        if end > start:
            chosen.append((start,end)); used += end-start+separator
        if quota-used < 100:
            break
    chosen.sort()
    return {**material, 'content':'\n…\n'.join(content[a:b] for a,b in chosen),
        'selection':dict(method='goal-excerpts-v1', original_characters=len(content), ranges=chosen,
                         content_sha256=hashlib.sha256(content.encode()).hexdigest())}


def _counted(ctx):
    """The context as the budget counts it: what the lecture model reads. The record of a retrieval (hybrid,
    anchored) stays out of the model input (prompts.retrieved): its kept chunks are already in materials, and
    with every chunk of a cut lesson listed again it ran to twice the material. The 学情检索 Agent's request
    bodies (agents/retrieval.py frozen) are the record of its own model calls, kept for replay; the lecture
    model never reads them either."""
    if retrieved(ctx):
        return {k: v for k, v in ctx.items() if k != 'retrieval'}
    agent = (ctx.get('retrieval') or {}).get('learner_agent')
    if not isinstance(agent, dict) or not agent.get('requests'):
        return ctx
    return {**ctx, 'retrieval': {**ctx['retrieval'], 'learner_agent': {k: v for k, v in agent.items() if k != 'requests'}}}


def budget_context(context, goal):
    """Budget the actual saved model context; no alteration of stored source documents."""
    ctx = copy.deepcopy(context)
    notes = list(ctx.get('input_budget', {}).get('notes', []))
    materials = ctx['materials']
    previous = ctx.get('input_budget', {})
    original_material_ids = previous.get('original_material_ids', [m['id'] for m in materials])
    original_characters = previous.get('original_material_characters', sum(len(m['content']) for m in materials))
    points = len(ctx['topic'].get('knowledge_ids') or [])
    material_budget, context_budget = scaled(MATERIAL_BUDGET, points), scaled(CONTEXT_BUDGET, points)
    if sum(len(m['content']) for m in materials) > material_budget:
        # Round-robin knowledge points before relevance ranking to preserve coverage.
        groups = {}
        for material in materials:
            groups.setdefault(material['knowledge_id'], []).append(material)
        selected, room = [], max(24, len(groups))
        while groups and len(selected) < room:
            for kid in list(groups):
                selected.append(groups[kid].pop(0))
                if not groups[kid]: del groups[kid]
                if len(selected) == room: break
        quota = max(200, (material_budget - len(selected)*6)//max(1,len(selected)))
        query = goal + ' ' + ' '.join(s['name'] for s in ctx.get('states',[]) if s['state']=='needs_support')
        ctx['materials'] = [_excerpts(m, query, quota) for m in selected]
        notes.append('材料超过字符预算，按知识点轮流保留并按目标选取原文片段；范围和原文指纹随输入保存。')
    plan = ctx['topic'].get('lesson_plan', '')
    if len(plan) > 8000:
        raise LectureInputError('教案正文超过本次生成的8000字符预算，请精简教案或拆分教学目标；原教案未修改。')
    for state in ctx.get('states', []):
        for evidence in state.get('recent_evidence', []):
            for key, limit in [('performance',600),('task_content',300),('reason',200),('previous_evidence',300)]:
                value = evidence.get(key, '')
                if isinstance(value,str) and len(value)>limit:
                    evidence[key] = value[:limit] + '…（输入节选，完整证据保留在学生档案）'
                    notes.append('较长证据仅发送节选，完整记录仍在学生档案。')
    ctx['input_budget'] = dict(
        version='lecture-budget-v1',
        material_characters=sum(len(m['content']) for m in ctx['materials']),
        original_material_ids=original_material_ids,
        original_material_characters=original_characters,
        omitted_material_ids=[i for i in original_material_ids if i not in {m['id'] for m in ctx['materials']}],
        limit=context_budget, notes=list(dict.fromkeys(notes)), context_characters=0,
        note='这是字符预算，不是精确token计数；仍受实际模型上下文限制。')
    for _ in range(3):
        size = len(json.dumps(dict(goal=goal, context=_counted(ctx)), ensure_ascii=False, default=str))
        ctx['input_budget']['context_characters'] = size
    if size > context_budget:
        raise LectureInputError(f'本次输入约{size}字符，超过{context_budget}字符预算，请减少知识点、材料、教案或图片解析后重试。')
    return ctx


def finalize_context(context, goal, overrides=None):
    if context.get('lecture_workflow') != 'teacher-v2':
        return context
    context = {**context, 'personalization_plan':plan_for(context, overrides)}
    return budget_context(context, goal)
