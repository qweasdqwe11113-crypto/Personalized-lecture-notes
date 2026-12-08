"""Transparent text checks; no claim to prove mathematics or citation entailment."""
import re
import statistics
import unicodedata
from lecture.teaching import length_range
from course.courses import course_family, subject_of
from lecture import design as lesson_design
from render import figures
from render import mathcheck
from retrieval.engine import terms
from lecture import style

CHECK_VERSION = 'math-text-check-v1'
SECTIONS = ['学习目标', '本次学习安排', '核心讲解', '例题与检验', '易错点与小结']
REVIEW_ITEMS = {
    'goal': '共同目标、知识范围与材料覆盖',
    'math': '数学推导、适用条件与术语',
    'examples': '例题运算与代入检验',
    'citations': '引用材料是否支持对应表述',
    'personalization': '调整是否对应诊断且不擅自改变状态',
}
SCOPE = {
    1: ('等式两边同加同减与平衡', ['同加', '同减', '加减', '平衡']),
    2: ('等式两边同乘同除；除数非零', ['同乘', '同除', '乘除', '非零']),
    3: ('ax + b = c 两步求解、移项依据与两边含未知数的变式', ['移项', '两步', '两边含未知数']),
    11: ('条件概率、交集、方向与正分母', ['条件概率', '交集', '分母']),
    12: ('有限互斥完备划分与全概率', ['全概率', '互斥', '完备']),
    13: ('贝叶斯推导、后验归一及先验变化', ['贝叶斯', '后验', '先验']),
}
OUTSIDE = ['概率', '贝叶斯', '导数', '积分', '微分', '二次方程', '不等式', '三角函数', '几何']


def assess_scope(context, goal):
    ids = context['topic']['knowledge_ids']
    materials = context['materials']
    coverage = []
    family = course_family(context['topic'])
    general = family == 'general'
    canonical = context['topic'].get('canonical_knowledge_ids', {})
    names = dict(zip(ids, context['topic'].get('knowledge_names', [])))
    for kid in ids:
        selected = [m for m in materials if m['knowledge_id'] == kid]
        coverage.append({'knowledge_id': kid, 'scope': names.get(kid, '未定义范围') if general else SCOPE.get(canonical.get(str(kid), kid), ('未定义范围', []))[0],
                         'material_ids': [m['id'] for m in selected], 'has_material': bool(selected)})
    warnings = []
    # Teachers know points by name, not by database id.
    missing = [f"「{names.get(c['knowledge_id']) or c['scope']}」" for c in coverage if not c['has_material']]
    if missing:
        warnings.append('知识点' + '、'.join(missing) + '缺少关联课程材料。')
    university = family == 'probability'
    outside = ['导数', '积分', '微分', '二次方程', '三角函数', '连续密度', '重复观测'] if university else OUTSIDE
    possible_outside = [] if general else [word for word in outside if word in goal]
    if university and any(word in goal for word in ['移项', '方程']):
        possible_outside.append('方程求解')
    if not general and not university and 3 not in [canonical.get(str(k),k) for k in ids] and any(word in goal for word in ['移项', '两步', '两边含未知数']):
        possible_outside.append('当前一步方程主题未包含移项知识点')
    if possible_outside:
        warnings.append('目标含可能超出所选范围的词：' + '、'.join(possible_outside) + '。请教师核查；词语匹配不解释否定语义。')
    if not general and any(word in goal for word in ['括号', '分配律']):
        warnings.append('当前材料摘要未提供分配律、去括号的课程依据，需补充材料或调整目标。')
    custom = goal != context['topic']['goal']
    if custom:
        warnings.append('这是自定义目标，程序不能确认完整目标覆盖，需教师对照下列范围。')
    version = context['topic'].get('check_version', 'probability-text-check-v1') if university else context['topic'].get('check_version', CHECK_VERSION)
    if subject_of(context['topic']):
        version += f'+{subject_of(context["topic"])}-subject-v1'
    return {'version': version, 'goal': goal, 'default_goal': context['topic']['goal'],
            'custom_goal': custom, 'coverage': coverage, 'warnings': warnings,
            'note': '材料关联表示已提供该知识点资料，不证明材料支持讲义每个结论。'}


_PROBABILITY = re.compile(r'P\s*\((?:[^()\n]|\([^()\n]*\))*\)\s*=')
_OPERAND = re.compile(r'(?:[×·*/+\-−÷]|\\times|\\cdot|\\div)\s*$|\d$')   # an operator before it, or a coefficient (2P(A))
_VALUE = re.compile(r'(-?\d+(?:\.\d+)?)(?:\s*/\s*(\d+(?:\.\d+)?))?|\\[dt]?frac\{(-?\d+(?:\.\d+)?)\}\{(\d+(?:\.\d+)?)\}')


def probabilities_out_of_range(content):
    """Every 「P(…) = value」 whose value, a plain number or a fraction, is below 0 or above 1. A chain
    (P(B) = 0.6 × 0.02 + 0.4 × 0.05 = 0.032) is read part by part; parts with arithmetic are skipped.
    A P(…) that is only a factor or term of the left side (N × P(A) × P(B|A) = … = 95, a count) is not
    the value being stated, so it is skipped too."""
    found = []
    for match in _PROBABILITY.finditer(content):
        if _OPERAND.search(content[max(0, match.start() - 12):match.start()]):
            continue
        rest = re.split(r'[，,。；;、\n$]|\\\)|\\\]', content[match.end():], maxsplit=1)[0]
        for part in re.split(r'=|≈|\\approx', rest):
            value = _VALUE.fullmatch(part.strip().replace(' ', ''))
            if not value:
                continue
            top, bottom = (value[1], value[2]) if value[1] is not None else (value[3], value[4])
            number = float(top) / float(bottom) if bottom else float(top)
            if bottom and float(bottom) == 0:
                continue
            if number < 0 or number > 1 + 1e-9:
                found.append(f'{match[0].strip()} {part.strip()}')
    return found


SUPPORT_VERSION = 'lexical-attribution-v1'
# A cited line is listed when it shares little with the material it cites (below LOW) yet clearly
# more with another material the model was given (at least CLOSER, and twice as much). Calibrated on
# 19 saved lectures: a plain share threshold flagged 34 of 87 cited lines,
# nearly all paraphrases or computed results; this rule flagged none of the 66 same-language lines.
LOW, CLOSER = 0.15, 0.2
MIN_TERMS = 6   # shorter lines (「依据：[M3]」, a bare formula) say too little to compare
_CJK, _LATIN = re.compile(r'[\u3400-\u9fff]'), re.compile(r'[A-Za-z]')


def plain_text(line):
    """A cited line without citation marks, inline formulas and LaTeX command names: what is left is prose."""
    line = re.sub(r'\[[MVK]\d+\]', ' ', line)
    return re.sub(r'\\[A-Za-z]+', ' ', re.sub(r'\$[^$]*\$', ' ', line))


def chinese_share(text):
    text = unicodedata.normalize('NFKC', text)
    chinese, latin = len(_CJK.findall(text)), len(_LATIN.findall(text))
    return chinese / (chinese + latin) if chinese + latin else 0.0


def citation_support(content, context):
    """For every line citing [M编号]: the share of its terms that also occur in the cited material as it
    was given to the model, and the closest other material. Lexical, not entailment: a paraphrase or a
    computed result is supported with little overlap, and a copied phrase can still be misused. What it
    can show is a citation number that probably points at the wrong material. A Chinese line citing
    English slides cannot be compared word by word and is only counted."""
    given = context.get('materials', [])
    materials = {str(m['id']): set(terms(m['content'])) for m in given}
    shares = {str(m['id']): chinese_share(m['content']) for m in given}
    lines, short, foreign = [], 0, 0
    for number, line in enumerate(content.splitlines(), 1):
        ids = [i for i in dict.fromkeys(re.findall(r'\[M(\d+)\]', line)) if i in materials]
        if not ids:
            continue
        claim = set(terms(re.sub(r'\\[A-Za-z]+', ' ', re.sub(r'\[[MVK]\d+\]', ' ', line))))
        if len(claim) < MIN_TERMS:
            short += 1
            continue
        share = chinese_share(plain_text(line))
        if all(abs(share - shares[i]) > 0.5 for i in ids):
            foreign += 1
            continue
        own = len(claim & set().union(*(materials[i] for i in ids))) / len(claim)
        closest, closer = None, 0.0
        for other, words in materials.items():
            overlap = len(claim & words) / len(claim)
            if other not in ids and overlap > closer:
                closest, closer = other, overlap
        lines.append(dict(line=number, ids=['M' + i for i in ids], terms=len(claim), support=round(own, 3),
                          closest=f'M{closest}' if closest else None, closest_support=round(closer, 3),
                          excerpt=line.strip()[:120]))
    suspect = [entry for entry in lines if entry['support'] < LOW and entry['closest']
               and entry['closest_support'] >= max(CLOSER, 2 * entry['support'])]
    return dict(version=SUPPORT_VERSION, low=LOW, closer=CLOSER, checked=len(lines), skipped_short=short,
                skipped_language=foreign,
                median=round(statistics.median(entry['support'] for entry in lines), 3) if lines else None,
                suspect=suspect, lines=lines)


def citation_locations(content, context):
    available = {str(m['id']) for m in context['materials']}
    visuals = {v['citation_id'] for v in context.get('visual_evidence', [])}
    return [{'line': i, 'excerpt': line, 'material_ids': re.findall(r'\[M(\d+)\]', line),
             'invalid_ids': sorted(set(re.findall(r'\[M(\d+)\]', line)) - available),
             'visual_ids': re.findall(r'\[(V\d+)\]', line),
             'invalid_visual_ids': sorted(set(re.findall(r'\[(V\d+)\]', line)) - visuals)}
            for i, line in enumerate(content.splitlines(), 1) if re.search(r'\[[MV]\d+\]', line)]


def check_output(content, context, goal):
    general = course_family(context['topic']) == 'general'
    scope = assess_scope(context, goal)
    headings = re.findall(r'^##\s+(.+?)\s*$', content, re.M)
    missing = [s for s in SECTIONS if s not in headings]
    chinese = len(re.findall(r'[\u4e00-\u9fff]', content))
    citations = citation_locations(content, context)
    invalid = sorted({v for c in citations for v in c['invalid_ids']})
    invalid_visual = sorted({v for c in citations for v in c['invalid_visual_ids']})
    invalid_sources = ['M'+v for v in invalid] + invalid_visual
    checks = []
    def add(code, label, passed, detail):
        checks.append({'code': code, 'label': label, 'status': 'pass' if passed else 'warning', 'detail': detail})
    add('title', '讲义标题', len(re.findall(r'^#\s+\S', content, re.M)) == 1, '应有一个一级标题。')
    designed = context.get('generation_mode') == 'designed-v1'
    if designed:
        add('sections', '环节结构', len(headings) >= 3, f'检测到 {len(headings)} 个二级标题（本课要点与各环节）；不代表环节内容充分。')
    else:
        add('sections', '约定章节', not missing, '缺少：' + '、'.join(missing) if missing else '五个约定章节均已出现；不代表章节内容充分。')
    minimum, maximum = context['topic'].get('length_range', [600, 900])
    expanded = context.get('lecture_length_policy') == 'expanded-v1'
    if expanded:
        minimum, maximum = 4000, 8000
    if context.get('teaching_options'):
        minimum, maximum = length_range(context['teaching_options'], expanded)
    if designed:
        # Segments are budgeted by their minutes; only a lesson too long to use is worth a reminder.
        minutes = (context.get('teaching_options') or {}).get('duration') or 45
        add('length', '篇幅', chinese <= maximum, f'篇幅和 {minutes} 分钟的课相称。' if chinese <= maximum
            else f'讲义写得比 {minutes} 分钟能讲完的多，上课时可以挑重点讲；想要短一些，把「讲得多细」调成简明提纲后重新生成。')
    else:
        add('length', '篇幅', minimum <= chinese <= maximum, '篇幅合适。' if minimum <= chinese <= maximum
            else '讲义明显偏短，可能没写完，可以重新生成。' if chinese < minimum
            else '讲义偏长，一节课可能讲不完，上课时可以挑重点讲。')
    add('citations', '引用标记', bool(citations), '检测到来源编号。' if citations else '正文未检测到 [M数字] 或 [V数字] 引用。')
    add('citation_ids', '引用编号有效性', not invalid_sources, '不存在的来源编号：' + '、'.join(invalid_sources) if invalid_sources else '未检测到无效编号；仍需检查引用支持关系。')
    add('materials', '知识点资料关联', all(c['has_material'] for c in scope['coverage']), '仅检查所选知识点是否有关联材料，材料内容充分性需人工判断。')
    university = course_family(context['topic']) == 'probability'
    visible_brackets = not general and not university and bool(re.search(r'去括号|分配律|\d\s*[（(]\s*[-+]?\s*\d*\s*[xX]', content))
    if not general:
        add('bracket_evidence', '去括号的资料依据', not visible_brackets, '正文出现去括号、分配律或含括号方程，当前摘要未提供分配律依据，需复核来源与范围。' if visible_brackets else '未触发当前含括号关键词规则；不表示证明了范围完整。')
    add('goal_scope', '目标范围提示', not scope['warnings'], '；'.join(scope['warnings']) if scope['warnings'] else '使用主题默认目标，关联范围已列明；完整覆盖仍需教师复核。')
    if university:
        add('probability_conditions', '概率公式条件提示', all(word in content for word in ['互斥', '完备']) and bool(re.search(r'>\s*0|大于\s*(?:零|0)|正分母', content)), '仅匹配互斥、完备及正分母提示词；不证明每次公式使用都满足条件。')
    if subject_of(context['topic']) == 'probability':
        wrong = probabilities_out_of_range(content)
        add('probability_range', '概率值范围', not wrong,
            '写成 P(…) = 数值的概率不在 0 到 1 之间：' + '；'.join(wrong[:3]) if wrong else
            '写成 P(…) = 数值的概率都在 0 到 1 之间；只查这种写法，不证明计算正确。')
    if university and scope['version'] == 'probability-text-check-v2':
        risky = bool(re.search(r'Ai\s*∩\s*Bi|(?:仅在|只有).*P\(A\)\s*=\s*P\(B\).*相等', content))
        add('known_probability_hints', '已发现问题的词语提示', not risky, '匹配未定义 Bi 的已知表达或过强相等条件；词语提示不解释否定或完整上下文，需人工判断。')
    approach = context.get('retrieval') or {}
    if approach.get('mode') == 'vector':
        recalled = {str(item['material_id']) for item in approach.get('items', [])}
        missing = sorted(recalled - set(re.findall(r'\[M(\d+)\]', content)))
        add('retrieval_usage', '召回片段的引用情况', not missing,
            '以下本次召回的材料未在正文引用：' + '、'.join('M' + item for item in missing) if missing
            else '本次召回的材料在正文中都出现了编号；不代表引用位置恰当或内容被正确理解。')
    elif approach.get('mode') == 'hybrid' and approach.get('items'):
        items = approach['items']
        found = sorted({item['material_id'] for item in items})
        cited = {int(i) for i in re.findall(r'\[M(\d+)\]', content)}
        unused = [i for i in found if i not in cited]
        learner = {item['material_id'] for item in items if 'learner' in (item.get('role'), *item.get('also', []))}
        detail = f'本次从整门课检索到 {len(found)} 份材料的 {len(items)} 段，正文引用了其中 {len(found) - len(unused)} 份'
        detail += ('；没有引用：' + '、'.join(f'M{i}' for i in unused)) if unused else ''
        if learner:
            detail += ('；针对学情取来的材料已引用' if learner & cited else
                       '；针对学情取来的材料没有被引用，请看讲义是否照顾到学情')
        # Not citing every retrieved chunk is normal; citing none of them means the retrieval was ignored.
        add('retrieval_usage', '检索材料的使用', len(unused) < len(found),
            detail + '。引用了不代表用得恰当。')
    elif approach.get('mode') == 'anchored':
        items = approach.get('items') or []
        lesson = set(approach.get('selected_knowledge_ids') or [])
        cited = {int(i) for i in re.findall(r'\[M(\d+)\]', content)}
        own = {m['id'] for m in context.get('materials', []) if m.get('knowledge_id') in lesson}
        extra = sorted({item['material_id'] for item in items if item.get('knowledge_id') not in lesson})
        whole = (approach.get('base') or {}).get('kind') != 'chunks'
        detail = (f'本课知识点的资料{"" if whole else "节选"} {len(own)} 份，正文引用了其中 {len(own & cited)} 份')
        if extra:
            used = [i for i in extra if i in cited]
            detail += (f'；从整门课补充了 {len(extra)} 份，引用了 {len(used)} 份' +
                       ('' if used else '，请看讲义是否照顾到学情'))
        if approach.get('learner_in_lesson'):
            detail += '；与学情有关的本课资料：' + '、'.join(f'M{i}' for i in approach['learner_in_lesson'])
        add('retrieval_usage', '检索材料的使用', bool((own | set(extra)) & cited) or not (own or extra),
            detail + '。引用了不代表用得恰当。')
    if context.get('visual_evidence') or re.search(r'\[V\d+\]', content):
        available = {item['citation_id'] for item in context.get('visual_evidence', [])}
        used = set(re.findall(r'\[(V\d+)\]', content))
        add('visual_citations', '图片解析引用', bool(used) and used <= available,
            '已引用有效图片解析编号；识读与引用支持关系仍需教师核对。' if used and used <= available else
            '未引用图片解析或存在无效图片编号；图片可能与本次目标无关，请核对。')
    if designed:
        if context.get('lesson_design'):
            for code, label, passed, detail in lesson_design.report(context['lesson_design'], context):
                add(code, label, passed, detail)
        flagged = [line.strip() for line in content.splitlines() if lesson_design.FLAG in line]
        if flagged:
            add('flagged', '写作时标出的待核对之处', False, f'{len(flagged)} 处：' + '；'.join(line[:80] for line in flagged[:3])
                + '。这是模型写环节时自己指出的前后不一致，请优先核对。')
        # 本课要点 is the one place that may speak about diagnoses; the reminder looks at the segments.
        body = content.split('\n## ', 2)[2] if content.count('\n## ') >= 2 else content
        hint = style.reminder(body)
        add('style', '表达提醒', not hint, (hint + '。这是词语匹配，可能把引用的错误说法也算进去。') if hint
            else '未匹配到系统话术、免责声明、旁白或套话；表达是否自然需教师判断。')
    elif context.get('personalization_plan'):
        planned = {str(p['knowledge_id']) for p in context['personalization_plan']}
        marked = set(re.findall(r'\[K(\d+)\]',content))
        names = {str(p['knowledge_id']): p.get('name') or 'K' + str(p['knowledge_id']) for p in context['personalization_plan']}
        missing, extra = sorted(planned - marked), sorted(marked - planned)
        problems = []
        if missing:
            problems.append('正文里没标出这些知识点的分层讲解写在哪里：' + '、'.join(names[k] for k in missing) + '。翻一下正文，看看有没有照学生情况讲到')
        if extra:
            problems.append('正文里出现了不在本次安排里的标记：' + '、'.join('K' + k for k in extra) + '，可以忽略或在「编辑正文」里删掉')
        add('plan_locations', '分层讲解的位置', not problems,
            '每个知识点的分层讲解都在正文里标出了位置，讲得是否合适仍请你看一下。' if not problems else '；'.join(problems) + '。')
    teaching = context.get('teaching_options') or {}
    version = scope['version'] + ('+teaching-v2' if teaching.get('length_policy') == 'duration-v2' else '+teaching-v1' if teaching else '')
    if context.get('lecture_workflow') == 'teacher-v2':
        version += '+lecture-workflow-v2'
    extras = {}
    if context.get('lecture_pipeline') == 'v3':
        # Figure blocks hold JSON, not prose arithmetic; blank them but keep the line numbers.
        prose = figures.FENCE.sub(lambda match: '\n' * match[0].count('\n'), content)
        if context.get('generation_mode') == 'designed-v1':
            # These lines quote the mistake a student is expected to make; recomputing them only raises false alarms.
            prose = re.sub(r'^(?:\*\*易错\*\*|\*\*注意\*\*|- 常见错答：).*$', '', prose, flags=re.M)
        arithmetic = mathcheck.check_text(prose)
        add('arithmetic', '算式复算', not arithmetic['findings'],
            '；'.join(f'第 {f["line"]} 行：{f["detail"]}' for f in arithmetic['findings'][:3])
            + ('（可能误报，请结合上下文判断）' if arithmetic['findings'] else
               f'重算了 {arithmetic["checked"]} 处能识别的算式，未发现不一致；未识别的式子和推理过程不在检查范围内。'))
        extras['arithmetic'] = arithmetic
        if context.get('lecture_format') == 'rich-v1':
            drawn = figures.check(content)
            add('figures', '结构化图', not drawn['problems'],
                '；'.join(f'第 {p["line"]} 行的图：{p["detail"]}' for p in drawn['problems'][:3]) if drawn['problems']
                else f'{drawn["count"]} 幅图的数据可以绘制且自身一致；图与正文是否对应需教师核对。')
            unbalanced = [number for number, line in enumerate(prose.splitlines(), 1)
                          if len(re.findall(r'(?<!\\)\$', line)) % 2]
            add('math_markup', '公式标记', not unbalanced,
                '以下行的 $ 没有成对出现，公式可能无法显示：' + '、'.join(map(str, unbalanced[:8])) if unbalanced
                else '公式标记成对出现；公式内容是否正确需教师核对。')
            extras['figures'] = drawn
        support = citation_support(prose, context)
        if support['checked']:
            suspect = support['suspect']
            foreign = (f'另有 {support["skipped_language"]} 处引用的是外文材料，无法按字面比较。'
                       if support['skipped_language'] else '')
            add('citation_support', '引用编号与材料的对应', not suspect,
                f'{len(suspect)} 处句子与所引材料共有的词很少，却与另一份材料更接近：'
                + '；'.join(f'第 {e["line"]} 行引用 {"、".join(e["ids"])}（重合 {e["support"]:.0%}），'
                           f'与 {e["closest"]} 重合 {e["closest_support"]:.0%}' for e in suspect[:3])
                + '。可能引错了编号，请核对。' + foreign if suspect else
                f'检查了 {support["checked"]} 处带 [M编号] 的句子，没有发现明显更像另一份材料的引用。{foreign}'
                '只按共有的词判断，不能确认内容被材料支持。')
        extras['citation_support'] = support
        version += '+support-v1+pipeline-v3'
    if designed:
        version += '+design-v1'
    return {**extras, 'version': version, 'metrics': {'chinese_characters': chinese, 'line_count': len(content.splitlines())}, 'invalid_source_ids': invalid_sources,
            'scope': scope, 'automatic': checks, 'citation_locations': citations,
            'teacher_review': [{'code': key, 'label': label, 'status': 'needs_review'} for key, label in ({**REVIEW_ITEMS, 'math': '学科知识、适用条件与术语', 'examples': '示例与检验过程'} if general else REVIEW_ITEMS).items()],
            'note': '程序只检查文本结构、篇幅、标记和关联；不能判定任意数学结论或来源支持。'}
