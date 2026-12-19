"""阅卷复查 Agent: after the one-shot first pass, the questions the program picks are checked one at a time.

The first pass (GRADE_PROMPT, one model call) still grades the whole paper and stays the result whenever
the agent is off or cannot run. The program then picks the questions worth a second look: the first
pass could not grade them, graded them without a reference answer, gave part marks, or wrote a sum that
does not add up. Those rules cannot see a wrong answer given full marks, or a right one written another
way and given none, so the agent then reads the whole first pass and may add a few questions of its own
(the whole-paper read: triage below). Each picked question gets its own agent loop with read-only tools: re-read part of a
page, the reference answer for that number, a recomputation, and (when the teacher said whose paper it
is) the student's recent evidence on that point. It ends by submitting a grade, which passes the same
checks as the first pass, or by handing the question to the teacher. Nothing here writes a profile:
evidence drafts are still confirmed one by one by the teacher.
"""
from dataclasses import dataclass, field
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
import re
import time
from typing import Callable, Optional

from agents.loop import Limits, Tool, ToolError, run_agent
from lecture.prompts import without_name
from paths import PROMPTS
from render import mathcheck

VERSION = 'grading-agent-v1'
REREAD_VERSION = 'grading-reread-v1'
CAUSES = ('概念错误', '计算错误', '审题错误', '步骤缺失', '未作答')
NO_CAUSE = '无'
QUESTION_LIMITS = Limits(steps=6, tokens=40000, seconds=240)
TRIAGE_VERSION = 'grading-triage-v1'
TRIAGE_LIMITS = Limits(steps=4, tokens=30000, seconds=120)
EXTRA_PICKS = 4         # questions the whole-paper read may add to the program's
PAPER_STEPS = 40        # model calls of one paper: the whole-paper read and every question's loop
TRIAGE_FIELD = 300      # characters of each field the whole-paper read shows of one question
AGENT_PICK = 'Agent 通读后挑出：'

HISTORY_LIMIT = 3
SECTION_LIMIT = 3000
GENERAL_LIMIT = 600      # characters of what a reference says before its first question
QUESTION_MARK = r'^\s*(?:#+\s*)?(?:第\s*{n}\s*题|[（(]\s*{n}\s*[)）]|{n}\s*(?:[.、．:：)）](?!\d)))'
ANY_NUMBER = r'(?:\d{1,3}|[一二三四五六七八九十]{1,3})'
# Overlapping bands so an answer on the boundary is whole in one of them.
REGIONS = {'whole': (0, 0, 1, 1), 'top': (0, 0, 1, .42), 'middle': (0, .29, 1, .71), 'bottom': (0, .58, 1, 1)}
REGION_NAMES = {'whole': '整页', 'top': '上部', 'middle': '中部', 'bottom': '下部', 'box': '指定区域'}
ACTIONS = {'first_pass': '沿用第一遍', 'confirmed': 'Agent 已核对', 'changed': '已改分',
           'escalated': '交教师', 'unfinished': '未核对完'}


@dataclass(frozen=True)
class Hooks:
    """What the grading host asks the rest of the program; each is read-only."""
    ready: Callable[[], tuple]                              # -> (bool, reason): AgentSettings.ready('grading')
    student: Callable[[int], Optional[dict]]                # id -> {'id', 'name'} or None
    history: Callable[[int, int], list]                     # (student id, knowledge id) -> recent evidence, newest first


@dataclass
class Paper:
    """What the agent may read about one uploaded paper; every field is read-only."""
    note: str = ''                                  # the teacher's grading requirements
    pages: list = field(default_factory=list)       # [{'page': 1, 'label': '第1页'}]
    load_page: Optional[Callable[[int], dict]] = None   # page -> {'raw', 'normalized_sha256'}
    read: Optional[Callable[..., dict]] = None      # vision.analyse(image, prompt=, max_tokens=)
    reference_kind: str = 'none'                    # quiz (system quiz teacher version), file, none
    reference_text: str = ''
    points: dict = field(default_factory=dict)      # number_key -> {'knowledge_id', 'knowledge_name'}
    number_key: Callable[[str], str] = str
    student: Optional[dict] = None                  # {'id', 'name'} when the teacher said whose paper it is
    history: Optional[Callable[[int, int], list]] = None   # (student id, knowledge id) -> recent evidence


def system_prompt():
    return (PROMPTS / 'agent-grading-v1.md').read_text(encoding='utf-8').strip()


def reread_prompt(page, region, number, stem):
    text = (PROMPTS / f'{REREAD_VERSION}.md').read_text(encoding='utf-8').strip()
    for key, value in (('page', str(page)), ('region', REGION_NAMES[region]), ('number', number),
                       ('stem', re.sub(r'\s+', ' ', stem).strip()[:60])):
        text = text.replace('{' + key + '}', value)
    return text


def reasons(question):
    """Why the program hands this question to the agent; [] keeps the first pass as it is."""
    found = []
    if question['status'] == 'needs_review':
        found.append('第一遍未能评分（识读不清、无法对应或答案冲突）')
    if question['basis'] == 'inferred':
        found.append('没有参考答案，答案由模型推导')
    score = question['score']
    if score is not None and 0 < score < question['max_score']:
        found.append('得了部分分')
    for label, text in (('学生作答', question['student_answer']), ('第一遍评语', question['feedback'])):
        findings = mathcheck.check_text(text)['findings']
        if findings:
            found.append(f'{label}里的算式对不上：{findings[0]["detail"]}')
    return found


def reference_section(text, number):
    """The part of a reference answer about one question number, or '' when no line starts it."""
    digits = re.escape(str(number).strip())
    own, other = re.compile(QUESTION_MARK.format(n=digits)), re.compile(QUESTION_MARK.format(n=ANY_NUMBER))
    parts, current = [], None
    for line in (text or '').splitlines():
        if own.match(line):
            current = [line]
            parts.append(current)
        elif other.match(line):
            current = None
        elif current is not None:
            current.append(line)
    section = '\n\n'.join('\n'.join(part).strip() for part in parts).strip()
    return section[:SECTION_LIMIT]


def reference_general(text):
    """What a reference says before its first question, such as scoring rules for the whole paper; '' when
    nothing comes first or no line starts a question (then the whole text is the fallback anyway)."""
    first = re.compile(QUESTION_MARK.format(n=ANY_NUMBER))
    head = []
    for line in (text or '').splitlines():
        if first.match(line):
            return '\n'.join(head).strip()[:GENERAL_LIMIT]
        head.append(line)
    return ''


_TEX = [(re.compile(r'\\(?:times|cdot)'), '×'), (re.compile(r'\\div'), '÷'), (re.compile(r'\\[dt]?frac\{([^{}]*)\}\{([^{}]*)\}'), r'\1/\2'),
        (re.compile(r'\\(?:left|right|quad|qquad|,|;|!)|[{}$\s]|【空白】'), '')]
_WIDE = str.maketrans('，；：（）＝－＋', ',;:()=-+')


def plain_answer(text):
    """An answer as written, without spacing, TeX wrapping or full-width punctuation, to compare two readings."""
    text = (text or '').translate(_WIDE)
    for pattern, replacement in _TEX:
        text = pattern.sub(replacement, text)
    return text


def crop(raw, region, box=None):
    """One band of a page (or a box in fractions of it), enlarged for re-reading, as JPEG bytes."""
    from PIL import Image
    left, top, right, bottom = box or REGIONS[region]
    with Image.open(BytesIO(raw)) as opened:
        image = opened.convert('RGB')
    width, height = image.size
    part = image.crop((int(left * width), int(top * height), max(int(right * width), 1), max(int(bottom * height), 1)))
    scale = min(2.0, 2000 / max(part.size))
    if scale > 1:
        part = part.resize((max(1, int(part.width * scale)), max(1, int(part.height * scale))), Image.LANCZOS)
    buffer = BytesIO()
    part.save(buffer, format='JPEG', quality=90)
    return buffer.getvalue()


def _display(value):
    if isinstance(value, Fraction):
        return mathcheck._display(value) + (f'（= {value.numerator}/{value.denominator}）' if value.denominator != 1 else '')
    return str(value)


def _brief(text, limit=120):
    text = re.sub(r'\s+', ' ', text or '').strip()
    return text if len(text) <= limit else text[:limit - 1] + '…'


def reference_for(paper, number):
    """The reference answer's part for one question number, as a tool result."""
    if paper.reference_kind == 'none' or not paper.reference_text.strip():
        return dict(available=False, note='这份作答没有参考答案。请独立求解，basis 写 inferred。')
    section = reference_section(paper.reference_text, paper.number_key(number))
    source = '系统题组的教师版' if paper.reference_kind == 'quiz' else '上传的参考答案'
    if section:
        general = reference_general(paper.reference_text)
        return dict(available=True, source=source, text=section, **({'general': general} if general else {}))
    return dict(available=True, source=source, found=False,
                note=f'参考答案里没有找到以第 {number} 题开头的一段，下面是参考答案的开头部分，请自行对应。',
                text=paper.reference_text[:SECTION_LIMIT])


def recompute(args):
    expression, text = args.get('expression'), args.get('text')
    if isinstance(expression, str) and expression.strip() and '=' not in expression:
        try:
            return dict(expression=expression.strip(), value=_display(mathcheck.evaluate(expression)))
        except (mathcheck.MathError, ZeroDivisionError, OverflowError):
            raise ToolError('无法计算这个式子：只支持数字、四则运算、括号、乘方、分数、百分数和组合数。') from None
    source = text if isinstance(text, str) and text.strip() else expression
    if not isinstance(source, str) or not source.strip():
        raise ToolError('请给出 expression（一个算式）或 text（一段计算过程）。')
    checked = mathcheck.check_text(source[:4000])
    return dict(checked=checked['checked'], findings=[f['detail'] for f in checked['findings']],
                note='checked 为 0 表示没有找到能复算的式子。' if not checked['checked'] else
                ('全部对得上。' if not checked['findings'] else '以上几处对不上。'))


def tools_for(question, paper, validate, reads):
    """The tools of one question's loop; a tool the paper cannot back (no pages, no student) is left out."""
    number, maximum = question['number'], question['max_score']
    point = paper.points.get(paper.number_key(number))
    cache = {}

    def reread(args):
        page, region = args.get('page'), args.get('region', 'whole')
        if type(page) is not int or not any(p['page'] == page for p in paper.pages):
            raise ToolError(f'没有第 {page} 页；可用的页码：{", ".join(str(p["page"]) for p in paper.pages)}。')
        box = args.get('box')
        if box is not None:
            if (not isinstance(box, list) or len(box) != 4 or any(type(v) not in (int, float) for v in box)
                    or not (0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)
                    or box[2] - box[0] < .1 or box[3] - box[1] < .1):
                raise ToolError('box 写成 [左, 上, 右, 下]，取 0—1 的比例，宽和高都不小于 0.1。')
            region = 'box'
        elif region not in REGIONS:
            raise ToolError('region 只能是 whole、top、middle、bottom 之一。')
        key = (page, region, tuple(box or ()))
        if key not in cache:
            image = paper.load_page(page)
            raw = crop(image['raw'], region, box)
            try:
                result = paper.read({'raw': raw, 'normalized_sha256': sha256(raw).hexdigest()},
                                    prompt=reread_prompt(page, region, number, question['stem']), max_tokens=2000)
            except ValueError as exc:   # VisionError: the image service is down or the read was cut short
                raise ToolError(f'重新识读失败：{exc}', shown=f'重新识读失败：{exc}') from None
            reads.append(dict(page=page, region=region, box=box, request_sha256=result.get('request_sha256')))
            cache[key] = dict(page=page, region=REGION_NAMES[region], text=result['content'])
        return cache[key]

    def reference(args):
        return reference_for(paper, number)

    def history(args):
        rows = paper.history(paper.student['id'], point['knowledge_id'])[:HISTORY_LIMIT]
        return dict(knowledge=point.get('knowledge_name') or '', evidence=rows,
                    note='没有这名学生在本知识点上的证据。' if not rows else '按时间从新到旧。')

    def submit(args):
        status, score, cause = args.get('status'), args.get('score'), args.get('cause')
        if status not in ('graded', 'needs_review'):
            raise ToolError('status 只能是 graded 或 needs_review。')
        if status == 'needs_review':
            if score is not None:
                raise ToolError('待核对的题不计分，score 请省略。')
            cause = cause if cause in CAUSES else NO_CAUSE
        elif cause not in CAUSES + (NO_CAUSE,):
            raise ToolError('cause 只能是 概念错误、计算错误、审题错误、步骤缺失、未作答、无 之一。')
        elif type(score) in (int, float) and score == maximum and cause != NO_CAUSE:
            raise ToolError('满分的题 cause 写「无」。')
        elif type(score) in (int, float) and score < maximum and cause == NO_CAUSE:
            raise ToolError('没拿满分的题请写错因 cause 和一句具体说明 cause_detail。')
        feedback = args.get('feedback')
        if not isinstance(feedback, str) or not feedback.strip():
            raise ToolError('请写评语 feedback：评分依据、错在哪里和正确步骤。')
        graded = {**question, 'status': status, 'score': score, 'feedback': feedback.strip()}
        for key in ('student_answer', 'reference_answer', 'basis'):
            if args.get(key) is not None:
                graded[key] = args[key].strip() if isinstance(args[key], str) else args[key]
        try:
            validate(json.dumps({'questions': [graded]}, ensure_ascii=False))
        except ValueError as exc:
            raise ToolError(str(exc), shown=str(exc)) from None
        detail = args.get('cause_detail')
        graded['cause'] = None if cause == NO_CAUSE else cause
        graded['cause_detail'] = _brief(detail, 200) if isinstance(detail, str) and graded['cause'] else ''
        note = args.get('history_note')
        graded['history_note'] = _brief(note, 200) if isinstance(note, str) and point and paper.student else ''
        return graded

    def escalate(args):
        reason = args.get('reason')
        if not isinstance(reason, str) or not reason.strip():
            raise ToolError('请写明交给教师的原因 reason。')
        handed = {**question, 'status': 'needs_review', 'score': None, 'cause': None, 'cause_detail': '',
                  'feedback': (question['feedback'].strip() + '\n交教师核对：' + _brief(reason, 300)).strip()[:8000]}
        try:
            validate(json.dumps({'questions': [handed]}, ensure_ascii=False))
        except ValueError as exc:
            raise ToolError(str(exc), shown=str(exc)) from None
        return handed

    def graded_line(args, result):
        if result['score'] is None:
            return '待核对：' + _brief(result['feedback'], 100)
        cause = f"{result['cause']}：{result['cause_detail']}" if result.get('cause') else '无错因'
        return f"{result['score']} / {maximum} 分 · {cause}"

    submit_properties = {
        'status': {'type': 'string', 'enum': ['graded', 'needs_review'],
                   'description': 'graded：已评分；needs_review：仍需教师核对（不计分）'},
        'score': {'type': 'number', 'description': f'本题得分，0—{maximum}；needs_review 时省略'},
        'feedback': {'type': 'string', 'description': '评分依据、错在哪里和正确步骤'},
        'cause': {'type': 'string', 'enum': [*CAUSES, NO_CAUSE], 'description': '错因类别；满分写「无」'},
        'cause_detail': {'type': 'string', 'description': '一句具体说明，例如：把 P(A|B) 当成了 P(B|A)'},
        'student_answer': {'type': 'string', 'description': '复查时读到的作答和第一遍不同时必填，写复查时读到的作答；相同时省略'},
        'reference_answer': {'type': 'string', 'description': '更正后的参考答案；没有更正时省略'},
        'basis': {'type': 'string', 'enum': ['provided', 'inferred'],
                  'description': 'provided：依据提供的参考答案；inferred：自己求解'}}
    if point and paper.student and paper.history:
        submit_properties['history_note'] = {
            'type': 'string', 'description': '和这名学生以往证据的关联，例如：和 11-20 测验第 4 题同一类错误；没有关联时省略'}
    tools = []
    if paper.pages and paper.load_page and paper.read:
        tools.append(Tool('reread_region', '重新识读', '把答卷某一页的一部分放大后重新识读，只转录与本题有关的作答。', {
            'type': 'object', 'properties': {
                'page': {'type': 'integer', 'description': '页码：' + '、'.join(f"{p['page']}（{p['label']}）" for p in paper.pages)},
                'region': {'type': 'string', 'enum': list(REGIONS), 'description': 'whole 整页，top 上部，middle 中部，bottom 下部'},
                'box': {'type': 'array', 'items': {'type': 'number'},
                        'description': '可选：[左, 上, 右, 下]，0—1 的比例；给出时不看 region'}},
            'required': ['page']}, reread,
            summary=lambda a, r: f"第 {r['page']} 页{r['region']}：{_brief(r['text'])}"))
    tools.append(Tool('get_reference', '取参考答案', '取本题的参考答案、解析和易错点；参考答案开头写有整份的评分说明时，放在 general 里一并给出。', {'type': 'object', 'properties': {}},
                      reference, summary=lambda a, r: (f"{r['source']}：{_brief(r['text'])}" if r.get('available')
                                                       else r['note'])))
    tools.append(Tool('recompute', '复算', '复算一个算式的值，或检查一段计算过程里的等式是否对得上。', {
        'type': 'object', 'properties': {
            'expression': {'type': 'string', 'description': '一个算式，例如 0.3*0.8/(0.3*0.8+0.7*0.1)'},
            'text': {'type': 'string', 'description': '一段带等号的计算过程，逐行检查'}}}, recompute,
        summary=lambda a, r: (f"{a.get('expression')} = {r['value']}" if 'value' in r
                              else f"检查 {r['checked']} 处，" + ('；'.join(r['findings']) or '都对得上'))))
    if point and paper.student and paper.history:
        tools.append(Tool('student_history', '查历史证据',
                          f'这名学生在本题知识点（{point.get("knowledge_name") or "本题知识点"}）上最近 {HISTORY_LIMIT} 条已确认的证据。',
                          {'type': 'object', 'properties': {}}, history,
                          summary=lambda a, r: f"{len(r['evidence'])} 条证据" + (
                              '：' + _brief(r['evidence'][0].get('performance', ''), 80) if r['evidence'] else '')))
    tools.append(Tool('submit_grade', '提交评分', '提交本题核对后的结果并结束。没有问题时照原分数提交。', {
        'type': 'object', 'properties': submit_properties, 'required': ['status', 'feedback', 'cause']},
        submit, final=True, summary=graded_line))
    tools.append(Tool('escalate', '交给教师', '判断不了时交给教师核对并结束；本题不计分。', {
        'type': 'object', 'properties': {'reason': {'type': 'string', 'description': '为什么判断不了'}},
        'required': ['reason']}, escalate, final=True, summary=lambda a, r: _brief(a.get('reason'), 160)))
    return tools


def _view(question):
    return {k: question[k] for k in ('number', 'stem', 'student_answer', 'reference_answer', 'basis',
                                     'max_score', 'score', 'status', 'feedback')}


def check_question(question, why, paper, *, call_model, gate, model, validate, steps, clock=time.monotonic):
    """One question's loop: (Outcome, [re-reads])."""
    reads = []
    tools = tools_for(question, paper, validate, reads)
    name = (paper.student or {}).get('name')
    scrub = (lambda text: without_name(text, name)) if name else None
    user = json.dumps(dict(question=_view(question), reasons=why,
                           pages=[f"{p['page']}（{p['label']}）" for p in paper.pages],
                           reference={'quiz': '系统题组的教师版答案', 'file': '上传的参考答案', 'none': '没有参考答案'}[paper.reference_kind],
                           teacher_requirements=paper.note,
                           history='可以用 student_history 查看' if any(t.name == 'student_history' for t in tools) else '不提供'),
                      ensure_ascii=False)
    outcome = run_agent(call_model=call_model, gate=gate, model=model, system=system_prompt(),
                        user=scrub(user) if scrub else user, tools=tools, version=VERSION,
                        limits=Limits(steps=steps, tokens=QUESTION_LIMITS.tokens, seconds=QUESTION_LIMITS.seconds),
                        scrub=scrub, clock=clock)
    return outcome, reads


def _glance(question):
    view = {k: question[k] for k in ('number', 'basis', 'max_score', 'score', 'status')}
    view.update({k: _brief(question[k], TRIAGE_FIELD) for k in ('stem', 'student_answer', 'reference_answer', 'feedback')})
    return view


def triage(result, picked, paper, *, call_model, gate, model, steps, clock=time.monotonic):
    """The whole-paper read: the agent looks over every question's first pass and names up to EXTRA_PICKS
    more to check, each with a reason. picked: the numbers the program already took. Returns the Outcome;
    a finished one's result is [{number, reason}]."""
    numbers = {q['number']: q for q in result['questions']}
    name = (paper.student or {}).get('name')
    scrub = (lambda text: without_name(text, name)) if name else None

    def reference(args):
        number = args.get('number')
        if not isinstance(number, str) or number not in numbers:
            raise ToolError('number 写题号，例如 "3"；可用的题号：' + '、'.join(numbers) + '。')
        return reference_for(paper, number)

    def pick(args):
        items = args.get('questions')
        if not isinstance(items, list) or len(items) > EXTRA_PICKS:
            raise ToolError(f'questions 是一个列表，最多 {EXTRA_PICKS} 题；没有要复查的题时提交空列表。')
        chosen = []
        for item in items:
            number, reason = (item.get('number'), item.get('reason')) if isinstance(item, dict) else (None, None)
            if not isinstance(number, str) or number not in numbers:
                raise ToolError(f'没有第 {number} 题；可用的题号：' + '、'.join(numbers) + '。')
            if number in picked:
                raise ToolError(f'第 {number} 题程序已经挑出，会照常复查，不用再提交。')
            if number in (c['number'] for c in chosen):
                raise ToolError(f'第 {number} 题提交了两次。')
            if not isinstance(reason, str) or not reason.strip():
                raise ToolError(f'请写明第 {number} 题为什么要复查（reason）。')
            chosen.append(dict(number=number, reason=_brief(reason, 200)))
        return chosen

    tools = [
        Tool('get_reference', '取参考答案', '取某一题的参考答案和评分细则；参考答案开头写有整份的评分说明时，放在 general 里一并给出。', {'type': 'object', 'properties': {
            'number': {'type': 'string', 'description': '题号，例如 "3"'}}, 'required': ['number']}, reference,
             summary=lambda a, r: f"第 {a.get('number')} 题：" + (_brief(r['text']) if r.get('available') else r['note'])),
        Tool('recompute', '复算', '复算一个算式的值，或检查一段计算过程里的等式是否对得上。', {
            'type': 'object', 'properties': {
                'expression': {'type': 'string', 'description': '一个算式，例如 3*4-5'},
                'text': {'type': 'string', 'description': '一段带等号的计算过程，逐行检查'}}}, recompute,
             summary=lambda a, r: (f"{a.get('expression')} = {r['value']}" if 'value' in r
                                   else f"检查 {r['checked']} 处，" + ('；'.join(r['findings']) or '都对得上'))),
        Tool('pick_questions', '挑出要复查的题', f'提交程序没有挑出、但需要复查的题（最多 {EXTRA_PICKS} 题）并结束；没有就提交空列表。', {
            'type': 'object', 'properties': {'questions': {'type': 'array', 'maxItems': EXTRA_PICKS, 'items': {
                'type': 'object', 'properties': {
                    'number': {'type': 'string', 'description': '题号'},
                    'reason': {'type': 'string', 'description': '一句话：第一遍可能哪里判错了'}},
                'required': ['number', 'reason']}}}, 'required': ['questions']}, pick, final=True,
             summary=lambda a, r: '；'.join(f"第 {c['number']} 题：{c['reason']}" for c in r) or '没有另外要复查的题'),
    ]
    user = json.dumps(dict(questions=[_glance(q) for q in result['questions']], already=sorted(picked, key=list(numbers).index),
                           reference={'quiz': '系统题组的教师版答案', 'file': '上传的参考答案', 'none': '没有参考答案'}[paper.reference_kind],
                           teacher_requirements=paper.note, max_extra=EXTRA_PICKS), ensure_ascii=False)
    system = (PROMPTS / 'agent-grading-triage-v1.md').read_text(encoding='utf-8').strip()
    return run_agent(call_model=call_model, gate=gate, model=model, system=system, user=scrub(user) if scrub else user,
                     tools=tools, version=TRIAGE_VERSION,
                     limits=Limits(steps=steps, tokens=TRIAGE_LIMITS.tokens, seconds=TRIAGE_LIMITS.seconds),
                     scrub=scrub, clock=clock)


def conflicting(question, updated):
    """A recheck whose new score rests on another reading of the answer, handed to the teacher unscored."""
    first, again = _brief(question['student_answer'], 200) or '空白', _brief(updated['student_answer'], 200) or '空白'
    feedback = (f"两次识读不一致：第一遍读作「{first}」，复查时读作「{again}」。"
                f"Agent 按复查的识读建议 {updated['score']} 分（第一遍 {question['score']} 分），请对照原卷核对。\n"
                f"Agent 的评语：{updated['feedback']}")
    return {**updated, 'status': 'needs_review', 'score': None, 'cause': None, 'cause_detail': '', 'history_note': '',
            'student_answer': question['student_answer'], 'feedback': feedback.strip()[:8000]}


def check_paper(result, paper, *, call_model, gate, model, validate, progress=None, clock=time.monotonic):
    """The first-pass result with the picked questions checked: (result, record, requests).

    result is parse_result()'s value and validate is parse_result itself; the merged result passes it
    again. record is what the page shows (no request bodies); requests are the frozen bodies in order.
    """
    picked = [(q, why) for q in result['questions'] if (why := reasons(q))]
    record = dict(version=VERSION, ran=True, selected=[dict(number=q['number'], reasons=why, by='program') for q, why in picked],
                  triage=None, questions=[], steps=0, usage={})
    requests, budget, stopped = [], PAPER_STEPS, ''
    checked = {}
    if progress:
        progress(record)

    def spent(outcome, number):
        nonlocal budget
        budget -= len(outcome.requests)
        requests.extend(dict(number=number, **r) for r in outcome.requests)
        for key, value in outcome.usage.items():
            record['usage'][key] = record['usage'].get(key, 0) + value

    # The whole-paper read first, so what it adds is checked like the program's picks (budget - 1: see below).
    outcome = triage(result, {q['number'] for q, _ in picked}, paper, call_model=call_model, gate=gate, model=model,
                     steps=min(TRIAGE_LIMITS.steps, budget - 1), clock=clock)
    spent(outcome, '通读')
    added = outcome.result if outcome.finished else []
    order = [q['number'] for q in result['questions']]
    by_number = {q['number']: q for q in result['questions']}
    picked = sorted(picked + [(by_number[c['number']], [AGENT_PICK + c['reason']]) for c in added],
                    key=lambda pair: order.index(pair[0]['number']))
    record['selected'] = [dict(number=q['number'], reasons=why, by='agent' if why[0].startswith(AGENT_PICK) else 'program')
                          for q, why in picked]
    record['triage'] = dict(version=TRIAGE_VERSION, agent=outcome.record(), added=[c['number'] for c in added],
                            note='' if outcome.finished else f'{outcome.note or "通读未完成"}，只复查自动检查挑出的题。')
    if outcome.status == 'error':
        stopped = '模型调用失败，其余题沿用第一遍，请核对。'
    record['steps'] = PAPER_STEPS - budget
    if progress:
        progress(record)
    for question, why in picked:
        entry = dict(number=question['number'], reasons=why, from_score=question['score'], from_status=question['status'])
        if stopped or budget < 2:
            entry.update(action='unfinished', to_score=question['score'],
                         note=stopped or f'整份已用满 {PAPER_STEPS} 步，这题沿用第一遍，请核对。')
        else:
            # budget - 1: the loop may add one step after the last (agents.loop), which still fits.
            outcome, reads = check_question(question, why, paper, call_model=call_model, gate=gate, model=model,
                                            validate=validate, steps=min(QUESTION_LIMITS.steps, budget - 1), clock=clock)
            spent(outcome, question['number'])
            if outcome.finished:
                updated = outcome.result
                action = ('escalated' if outcome.final_tool == 'escalate' else
                          'changed' if (updated['score'], updated['status']) != (question['score'], question['status'])
                          else 'confirmed')
                if (action == 'changed' and question['status'] == 'graded'
                        and plain_answer(updated['student_answer']) != plain_answer(question['student_answer'])):
                    # One re-read is not an independent check: a new score that rests on a different reading
                    # goes to the teacher with both readings (it once read a whole working out of a bare 「是」).
                    updated, action = conflicting(question, updated), 'escalated'
                    entry['note'] = '两次识读不一致，没有改分，请对照原卷核对。'
                checked[question['number']] = updated
                entry.update(action=action, to_score=updated['score'])
            else:
                entry.update(action='unfinished', to_score=question['score'],
                             note=f'{outcome.note or "Agent 未完成"}，这题沿用第一遍，请核对。')
                if outcome.status == 'error':
                    stopped = '模型调用失败，其余题沿用第一遍，请核对。'
            entry.update(agent=outcome.record(), reads=reads)
        record['questions'].append(entry)
        record['steps'] = PAPER_STEPS - budget
        if progress:
            progress(record)
    entries = {e['number']: e for e in record['questions']}
    merged = []
    for question in result['questions']:
        entry = entries.get(question['number'])
        updated = dict(checked.get(question['number'], question))
        updated['review'] = dict(action=entry['action'] if entry else 'first_pass',
                                 from_score=question['score'], from_status=question['status'],
                                 note=entry.get('note', '') if entry else '')
        merged.append(updated)
    try:
        final = validate(json.dumps({'questions': merged}, ensure_ascii=False))
    except ValueError:
        record['note'] = '核对结果格式有误，已沿用第一遍评分。'
        return result, record, requests
    return final, record, requests


def not_run(reason):
    return dict(version=VERSION, ran=False, reason=reason)
