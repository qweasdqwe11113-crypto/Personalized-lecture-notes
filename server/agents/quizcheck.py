"""出题核对 Agent: every generated question is solved again before the teacher sees the set.

A model that writes a question, its answer and its analysis in one pass also checks itself in that pass,
so a wrong answer usually arrives with an analysis that agrees with it. The program therefore has each
question solved once more by a request that sees only the stem and the options (盲解) and compares: the
letter of a single-choice question, the final values of the others (render/mathcheck evaluates both
sides, so 0.5, 1/2 and 50% agree). It also recomputes the arithmetic the answer and analysis write down,
looks for a question that nearly repeats another one in the set, and reads the solver's own doubts about
the stem (条件不足、没有正确选项).

A question with no problem is marked 已核对. Only a question with a problem goes to the agent, which may
recompute expressions and have the question solved again, and then decides: the reference answer stands
(accept), the question is wrong and is written again by the same path as 换一道 (rewrite), or it cannot
tell (flag, 请核对). The program checks a rewritten question once more. The agent changes no question
itself, and every mark and its reason stay on the teacher's page.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from fractions import Fraction
from hashlib import sha256
import json
import logging
import re
import threading

from agents.loop import Limits, Tool, ToolError, run_agent
from lecture.prompts import PreparedRequest, learner_name, without_name
from llm.qwen import ModelError
from paths import PROMPTS
from quiz.quizzes import REPLACE_FIELDS, TYPES, _bare, _option_value, copied_problem, prepare_quiz
from render import mathcheck

log = logging.getLogger(__name__)

VERSION = 'quiz-check-v1'
BLIND = 'quiz-solve-blind-v1'
PROMPT = 'agent-quiz-check-v1'
LIMITS = Limits(steps=6, tokens=40000, seconds=180)
WORKERS = 3          # blind solves at the same time; each still waits for the shared model gate
SOLVES = 2           # extra blind solves one agent may ask for
STEPS_SHOWN = 800    # characters of a blind solution kept for the agent and the page
REASON_LIMIT = 200
FOCUS_LIMIT = 200
PROBLEMS = {'answer_wrong': '参考答案错误', 'no_correct_option': '没有正确选项', 'several_correct': '不止一个正确选项',
            'conditions': '条件不足或矛盾', 'analysis_wrong': '解析算错', 'too_similar': '与另一题几乎相同'}
STATUSES = ('checked', 'accepted', 'corrected', 'rewritten', 'review', 'unchecked')


def rewrites_allowed(count):
    """At most a third of the set is written again; a set where more is wrong goes back to the teacher."""
    return max(1, count // 3)


# ---- the blind solve -------------------------------------------------------------------------------------

_REFERENCE = re.compile(r'第\s*(\d{1,2})\s*题')


def related(q, questions):
    """Stems of the other questions this one builds on (「接第 5 题的模型」): the solver needs their data."""
    numbers = {int(n) for n in _REFERENCE.findall(q['stem'])} - {q['number']}
    return {f'第 {o["number"]} 题': o['stem'] for o in questions if o['number'] in numbers}


def referenced_by(q, questions):
    """Numbers of the questions that build on this one; writing it again would leave them without their data."""
    return [o['number'] for o in questions
            if o['number'] != q['number'] and q['number'] in {int(n) for n in _REFERENCE.findall(o['stem'])}]


def blind_request(q, model, name=None, focus='', earlier=None):
    """The stem (and options) alone: neither the answer nor the analysis is sent. earlier: the stems of
    questions this one refers to, again without their answers."""
    system = (PROMPTS / f'{BLIND}.md').read_text(encoding='utf-8').strip()
    question = dict(type=TYPES[q['type']], stem=q['stem'])
    if q['type'] == 'single_choice':
        question['options'] = dict(zip('ABCD', q['options']))
    data = dict(question=question, **({'earlier': earlier} if earlier else {}), **({'focus': focus} if focus else {}))
    payload = dict(model=model, temperature=0, max_tokens=3000, chat_template_kwargs={'enable_thinking': False},
                   response_format={'type': 'json_object'}, messages=[
                       {'role': 'system', 'content': system},
                       {'role': 'user', 'content': json.dumps(without_name(data, name), ensure_ascii=False)}])
    body = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    return PreparedRequest(body, sha256(body.encode()).hexdigest(), BLIND, BLIND)


def parse_blind(content):
    text = (content or '').strip()
    if text.startswith('```json') and text.endswith('```'):
        text = text[7:-3].strip()
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        raise ModelError('invalid_blind', '独立解答的格式不对。', 'output')
    if not isinstance(data, dict):
        raise ModelError('invalid_blind', '独立解答的格式不对。', 'output')
    final = data.get('final')
    if final is None and data.get('choice'):
        final = []   # a single choice answered by its letter alone
    if isinstance(final, dict):
        final = list(final.values())
    if isinstance(final, (str, int, float)):
        final = [str(final)]
    if isinstance(final, list):
        final = [v for v in final if v is not None]
    if not isinstance(final, list) or any(not isinstance(v, (str, int, float)) for v in final):
        raise ModelError('invalid_blind', '独立解答缺少最终答案。', 'output')
    choice = data.get('choice')
    choice = choice.strip().upper()[:1] if isinstance(choice, str) and choice.strip() else None
    return dict(steps=_clip(str(data.get('steps') or ''), STEPS_SHOWN), final=[str(v).strip() for v in final][:6],
                choice=choice if choice in ('A', 'B', 'C', 'D') else None,
                doubt=_clip(str(data.get('doubt') or '').strip(), REASON_LIMIT))


def _clip(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + '…'


# ---- comparing answers -----------------------------------------------------------------------------------

_PARTS = re.compile(r'[（(]\s*\d{1,2}\s*[)）]|[①②③④⑤⑥⑦⑧⑨⑩]|第\s*\d\s*问[：:]?|[；;，,、]\s*|\n+')
# 「（2）2/9+3/9」: the label of a sub-question, not a factor of the sum after it.
_LABEL = re.compile(r'（\s*\d{1,2}\s*）|(?:^|(?<=[；;。，,：:\s]))\(\s*\d{1,2}\s*\)', re.M)
_TAIL = re.compile(r'(?:=|＝|≈|约为|约等于|约|为|是|得|:|：)(?!.*(?:=|＝|≈))')
_WORDS = re.compile(r'^[\s一-鿿，。、：:]+|[\s一-鿿，。、；;：:.!！]+$')


_ALTERNATIVE = re.compile(r'[（(]\s*(?:或|即|也可写作?)[^）)]*[）)]')


def _value(text):
    """The number a piece of an answer ends with (「$P(D)=0.019$」「约 0.33」「x=2」「1/4（或0.25）」), or None."""
    text = _ALTERNATIVE.sub('', re.sub(r'\$+', ' ', text)).strip()
    for piece in (text, _TAIL.split(text)[-1]):
        piece = _WORDS.sub('', piece.strip())
        if piece and re.search(r'\d', piece):
            try:
                return mathcheck.evaluate(piece), piece
            except Exception:
                continue
    return None


def final_values(texts):
    """[(value, text)] of the numbers a list of answers (or one answer split at （1）（2）) arrives at."""
    found = []
    for text in texts:
        for part in _PARTS.split(text):
            got = _value(part) if part and part.strip() else None
            if got:
                found.append(got)
    return found


_SECTIONS = re.compile(r'[（(]\s*\d{1,2}\s*[)）]|[①②③④⑤⑥⑦⑧⑨⑩]|第\s*\d\s*问[：:]?')
_CHECKING = re.compile(r'检验|验算|验证')


def worked_results(text):
    """[(value, text)]: the result of each （1）（2） part of a worked answer, the last value before its 检验.
    A calculation's reference answer often writes the working out (「移项，得 x=14-6；…；x=8。检验：…=7」);
    a blind solve arrives at the results only."""
    found = []
    for section in _SECTIONS.split(text):
        values = final_values([_CHECKING.split(section)[0]])
        if values:
            found.append(values[-1])
    return found


def same_value(a, b, a_text, b_text):
    """Two answers are the same number: exactly, or within the rounding the less precise one shows
    (0.33 and 1/3 agree, 0.5 and 0.6 do not). mathcheck's own rule allows a full unit, too loose here."""
    if a == b:
        return True
    shown = [p for p in (mathcheck._precision(a_text), mathcheck._precision(b_text)) if p is not None]
    return bool(shown) and abs(a - b) <= Fraction(6, 10 ** (min(shown) + 1))


def _matched(values, others):
    return all(any(same_value(a, b, at, bt) for b, bt in others) for a, at in values)


def compare(q, blind):
    """('agree' | 'differ' | 'uncompared', detail) between the reference answer and a blind solve."""
    if q['type'] == 'single_choice':
        choice = blind['choice']
        if choice is None:
            # No letter: the solver's value against the options' values.
            mine = final_values(blind['final'])
            hits = [letter for letter, option in zip('ABCD', q['options'])
                    if (value := _option_value(option)) is not None and any(value == v for v, _ in mine)]
            choice = hits[0] if len(hits) == 1 else None
        if choice is None:
            return 'uncompared', '独立解答没有选出选项。'
        if choice == q['answer']:
            return 'agree', ''
        return 'differ', f'独立重解选 {choice}，参考答案是 {q["answer"]}。'
    if q['type'] == 'short_answer':
        return 'uncompared', ''
    given, solved = final_values([q['answer']]), final_values(blind['final'])
    if given and solved:
        # A worked calculation: its results must be among the solve's, and the solve's anywhere in the answer.
        results = (worked_results(q['answer']) if q['type'] == 'calculation' else None) or given
        if _matched(results, solved) and _matched(solved, given):
            return 'agree', ''
        return 'differ', (f'独立重解得到 {"、".join(t for _, t in solved[:3])}，'
                          f'参考答案是 {"、".join(t for _, t in results[:3])}。')
    bare = _bare(q['answer'])
    if blind['final'] and all(_bare(v) and (_bare(v) in bare or bare in _bare(v)) for v in blind['final']):
        return 'agree', ''
    return 'uncompared', '答案不是数值，没有和独立解答比对，只复算了算式。'


def initial_problems(q, blind, others):
    """What the program finds wrong with one question: [{kind, detail}] and how the answer compared."""
    problems, compared = [], ('uncompared', '')
    if blind and 'error' not in blind:
        compared = compare(q, blind)
        if compared[0] == 'differ':
            problems.append(dict(kind='answer', detail=compared[1]))
        if blind['doubt']:
            problems.append(dict(kind='doubt', detail='独立解答认为：' + blind['doubt']))
    for finding in mathcheck.check_text(_LABEL.sub('\n', q['answer'] + '\n' + q['analysis']))['findings'][:3]:
        problems.append(dict(kind='arithmetic', detail='复算不一致：' + finding['detail']))
    same = copied_problem(q['stem'], [dict(name=f'第 {o["number"]} 题', stem=o['stem']) for o in others])
    if same:
        problems.append(dict(kind='similar', detail=f'与{same}几乎相同。'))
    return problems, compared


# ---- the agent ---------------------------------------------------------------------------------------------

def tools_for(q, solve, rewrites_left, first=None, dependents=()):
    """solve(focus) -> blind result; rewrites_left() -> how many rewrites the set still allows; first: the
    program's blind solve; dependents: numbers of the questions that build on this one."""
    solved = []

    def recompute(arguments):
        expression, expected = arguments.get('expression'), arguments.get('expected')
        if not isinstance(expression, str) or not expression.strip() or len(expression) > 300:
            raise ToolError('expression 要写一个算式，不超过 300 字。')
        try:
            value = mathcheck.evaluate(expression)
        except Exception:
            raise ToolError('无法计算：只支持数字、加减乘除、乘方、括号、分数、百分数和组合数。')
        out = dict(value=_shown(value))
        if isinstance(expected, str) and expected.strip():
            try:
                other = mathcheck.evaluate(expected)
            except Exception:
                raise ToolError('expected 无法计算，请只写一个数或算式。')
            out.update(expected=_shown(other), equal=same_value(value, other, expression, expected))
        return out

    def solve_again(arguments):
        focus = arguments.get('focus', '')
        if not isinstance(focus, str) or len(focus) > FOCUS_LIMIT:
            raise ToolError(f'focus 不超过 {FOCUS_LIMIT} 字。')
        if len(solved) >= SOLVES:
            raise ToolError(f'已经重解过 {SOLVES} 次，请根据已有结果结束。')
        blind = solve(focus.strip())
        solved.append(blind)
        if 'error' in blind:
            raise ToolError('独立解答没有完成：' + blind['error'], shown='独立解答没有完成：' + blind['error'])
        state, detail = compare(q, blind)
        return dict(blind, compared={'agree': '与参考答案一致', 'differ': '与参考答案不一致'}.get(state, '无法比较'),
                    detail=detail)

    def finish(kind):
        def run(arguments):
            text = arguments.get('reason' if kind != 'rewrite' else 'instruction')
            if not isinstance(text, str) or not text.strip() or len(text) > REASON_LIMIT:
                raise ToolError(f'请用一句话（不超过 {REASON_LIMIT} 字）写明理由。')
            if kind == 'rewrite':
                if arguments.get('problem') not in PROBLEMS:
                    raise ToolError('problem 只能取给定的几种错误类型。')
                if dependents:
                    raise ToolError(f'第 {"、".join(map(str, dependents))} 题引用了这道题，重出会让它失去依据；'
                                    '只是参考答案写错时用 correct_answer，否则用 flag。')
                if rewrites_left() <= 0:
                    raise ToolError('本组题重出的次数已用完，请用 correct_answer、accept 或 flag 结束。')
                return dict(decision='rewrite', problem=arguments['problem'], reason=text.strip())
            if kind == 'correct':
                return dict(decision='correct', reason=text.strip(), **corrected(arguments.get('answer')))
            return dict(decision=kind, reason=text.strip())
        return run

    def corrected(answer):
        """The program, not the agent, decides whether the answer alone may change: the new answer must agree
        with an independent solve, and for a number the analysis must already arrive at it."""
        if not isinstance(answer, str) or not answer.strip() or len(answer) > 300:
            raise ToolError('answer 写改正后的答案，不超过 300 字。')
        answer = answer.strip().upper() if q['type'] == 'single_choice' else answer.strip()
        if q['type'] == 'single_choice' and answer not in ('A', 'B', 'C', 'D'):
            raise ToolError('单选题的答案只能是 A、B、C、D 中的一个字母。')
        if _bare(answer) == _bare(q['answer']):
            raise ToolError('这和原来的参考答案相同；答案没错就用 accept。')
        fixed = dict(q, answer=answer)
        if q['type'] not in ('single_choice', 'short_answer') and not final_values([answer]):
            raise ToolError('只有数值答案或选项字母可以直接改正；其他情况请用 rewrite 或 flag。')
        agreeing = [b for b in [first, *solved] if b and 'error' not in b and compare(fixed, b)[0] == 'agree']
        if not agreeing:
            raise ToolError('改正后的答案和独立解答都不一致，不能只改答案；请用 rewrite 或 flag。')
        if q['type'] != 'single_choice' and not _matched(final_values([answer]), final_values([q['analysis']])):
            raise ToolError('解析里没有得出这个答案，只改答案会让答案和解析矛盾；请用 rewrite。')
        return dict(answer=answer, blind=agreeing[0])

    reason = {'type': 'string', 'description': f'一句话，不超过 {REASON_LIMIT} 字。'}
    return [
        Tool('recompute', '复算', '计算一个算式的值；给了 expected 时同时判断两者是否相等（允许四舍五入误差）。',
             {'type': 'object', 'properties': {'expression': {'type': 'string', 'description': '如 0.01*0.95/(0.01*0.95+0.99*0.05)'},
                                               'expected': {'type': 'string', 'description': '要比较的数或算式，可省略'}},
              'required': ['expression']}, recompute,
             summary=lambda a, r: f'{a["expression"]} = {r["value"]}' + ('' if 'equal' not in r else
                                                                          ('，与 ' + a['expected'] + (' 相等' if r['equal'] else ' 不相等')))),
        Tool('solve_again', '再次独立解题', '让独立解答者再解一次这道题（它看不到参考答案）。focus 写要注意的地方，不要写出答案。',
             {'type': 'object', 'properties': {'focus': {'type': 'string', 'description': '要注意的地方，可省略'}}}, solve_again,
             summary=lambda a, r: f'得到 {"、".join(r["final"]) or "（无）"}' + (f'，选 {r["choice"]}' if r.get('choice') else '')
             + f'，{r["compared"]}'),
        Tool('correct_answer', '改正参考答案', '题干、选项和解析都没错，只是参考答案（或单选题的字母）写错了；answer 写改正后的答案。'
             '程序会核对它和独立解答一致、解析也得出它，不一致时会退回。', {
            'type': 'object', 'properties': {'answer': {'type': 'string', 'description': '改正后的参考答案'}, 'reason': reason},
            'required': ['answer', 'reason']}, finish('correct'), final=True,
             summary=lambda a, r: f'改为 {r["answer"]}：{r["reason"]}'),
        Tool('accept', '维持原题', '参考答案和解析都正确，问题出在独立解答或复算的误报。', {
            'type': 'object', 'properties': {'reason': reason}, 'required': ['reason']}, finish('accept'), final=True,
             summary=lambda a, r: r['reason']),
        Tool('rewrite', '重出这道题', '题目确实有错，交给出题程序按原计划重出一道。instruction 写给出题人：原题错在哪、新题要避免什么。', {
            'type': 'object', 'properties': {'problem': {'type': 'string', 'enum': list(PROBLEMS)},
                                             'instruction': {'type': 'string', 'description': f'一句话，不超过 {REASON_LIMIT} 字。'}},
            'required': ['problem', 'instruction']}, finish('rewrite'), final=True,
             summary=lambda a, r: f'{PROBLEMS[r["problem"]]}：{r["reason"]}'),
        Tool('flag', '交给教师核对', '看不出哪边对，或者是表述、口径上的分歧。', {
            'type': 'object', 'properties': {'reason': reason}, 'required': ['reason']}, finish('flag'), final=True,
             summary=lambda a, r: r['reason']),
    ]


def _shown(value):
    text = f'{value.numerator}/{value.denominator}' if value.denominator != 1 else str(value.numerator)
    decimal = f'{float(value):.6g}'
    return text if text == decimal else f'{text}（约 {decimal}）'


def agent_input(q, problems, blind, rewrites_left, earlier=None):
    question = dict(number=q['number'], type=TYPES[q['type']], stem=q['stem'], answer=q['answer'], analysis=q['analysis'])
    if earlier:
        question['earlier'] = earlier
    if q['type'] == 'single_choice':
        question['options'] = dict(zip('ABCD', q['options']))
        values = {letter: _shown(v) for letter, option in zip('ABCD', q['options']) if (v := _option_value(option)) is not None}
        if values:
            question['option_values'] = values
    blind = {k: v for k, v in blind.items() if k != 'error'} if blind and 'error' not in blind else dict(
        note='独立解答没有完成' + (f'：{blind["error"]}' if blind else '（简答题不做独立解答）'))
    return json.dumps(dict(question=question, problems=[p['detail'] for p in problems], blind=blind,
                           rewrites_left=rewrites_left), ensure_ascii=False)


# ---- one set -----------------------------------------------------------------------------------------------

def rewrite_request(context, options, questions, number, note, model):
    """The 换一道 request for one question, with the checker's note in place of the teacher's."""
    ctx = {k: v for k, v in context.items() if k not in REPLACE_FIELDS}
    old = next(q for q in questions if q['number'] == number)
    ctx['question_plan'] = [entry for entry in context['question_plan'] if entry['number'] == number]
    ctx['replace'] = dict(quiz_id=None, number=number, old=old['stem'], note=note,
                          keep=[q['stem'] for q in questions if q['number'] != number])
    ctx['replace_base'] = questions
    return ctx, prepare_quiz(ctx, {**options, 'count': 1}, model)


def check_set(context, options, result, *, call_model, gate, model, agent, generate, progress=lambda trace: None,
              workers=WORKERS):
    """Check every question of result that carries no verification yet.

    agent: (ready, reason) of the 出题核对 Agent; when not ready a flagged question goes to the teacher with
    the reason. generate(ctx, prepared) -> (result, usage): the queue's own generation with its repair.
    Returns (result, trace, requests): questions with their verification, the record for the page, and
    every request body sent, in order."""
    questions = [dict(q) for q in result['questions']]
    # A 换一道 set checks the new question only; the rest is what the teacher already saw.
    replacing = (context.get('replace') or {}).get('number')
    targets = [q for q in questions if 'verification' not in q and replacing in (None, q['number'])]
    name = learner_name(context)
    ready, why = agent
    trace = dict(version=VERSION, stage='checking', mode='full' if ready else 'initial', note='' if ready else why,
                 done=0, total=len(targets), usage={}, questions={})
    requests, lock = [], threading.Lock()
    progress(trace)

    def spend(prepared, usage):
        with lock:
            requests.append(dict(sha256=prepared.sha256, body=prepared.body))
            for key in ('prompt_tokens', 'completion_tokens', 'total_tokens'):
                if isinstance((usage or {}).get(key), int):
                    trace['usage'][key] = trace['usage'].get(key, 0) + usage[key]

    def solve(q, focus='', tries=2):
        prepared = blind_request(q, model, name, focus, related(q, questions))
        for _ in range(tries):
            try:
                with gate:
                    reply = call_model(prepared, lambda: None)
            except ModelError as exc:
                spend(prepared, {})
                return dict(error=str(exc))
            spend(prepared, reply.usage)
            try:
                return parse_blind(reply.content)
            except ModelError as exc:
                failed = dict(error=str(exc), raw=_clip(reply.content or '', 300))   # asked once more: replies vary
        return failed

    def entry(q):
        return trace['questions'].setdefault(str(q['number']), {})

    def done(q, status, problems, note='', **extra):
        q['verification'] = dict(status=status, problems=[p['detail'] for p in problems], note=note, **extra)
        trace['done'] += 1
        progress(trace)

    # 1. Blind solves, a few at a time (a short answer is only recomputed), and the program's check of each
    # as its solve comes back; a question with nothing wrong is done here.
    blinds, flagged = {}, []

    def first_check(q, blind):
        blinds[q['number']] = blind
        problems, compared = initial_problems(q, blind, [o for o in questions if o['number'] != q['number']])
        entry(q).update(blind=blind, problems=problems, compared=compared[0])
        if problems:
            flagged.append((q, problems))
        elif blind and 'error' in blind:
            done(q, 'unchecked', problems, '独立解答没有完成，只复算了算式：' + blind['error'])
        else:
            done(q, 'checked', problems, compared[1] if compared[0] == 'uncompared' else '')

    for q in targets:
        if q['type'] == 'short_answer':
            first_check(q, None)
    solvable = [q for q in targets if q['type'] != 'short_answer']
    if solvable:
        with ThreadPoolExecutor(max_workers=min(workers, len(solvable))) as pool:
            futures = {pool.submit(solve, q): q for q in solvable}
            for future in as_completed(futures):
                first_check(futures[future], future.result())
    flagged.sort(key=lambda item: item[0]['number'])

    # 2. The agent, one flagged question at a time; rewrites share one allowance for the set.
    left = [rewrites_allowed(len(targets))]
    system = (PROMPTS / f'{PROMPT}.md').read_text(encoding='utf-8').strip()
    for q, problems in flagged:
        if not ready:
            done(q, 'review', problems, why)
            continue
        blind = blinds.get(q['number'])
        outcome = run_agent(call_model=call_model, gate=gate, model=model, system=system,
                            user=without_name(agent_input(q, problems, blind, left[0], related(q, questions)), name),
                            tools=tools_for(q, lambda focus, q=q: solve(q, focus), lambda: left[0], blind,
                                            referenced_by(q, questions)),
                            version=PROMPT, limits=LIMITS, scrub=lambda text: without_name(text, name))
        with lock:
            requests.extend(outcome.requests)
            for key, value in outcome.usage.items():
                trace['usage'][key] = trace['usage'].get(key, 0) + value
        entry(q)['agent'] = outcome.record()
        if not outcome.finished:
            done(q, 'review', problems, f'核对没有做完（{outcome.note or "未结束"}），请核对。')
        elif outcome.result['decision'] == 'accept':
            done(q, 'accepted', problems, outcome.result['reason'])
        elif outcome.result['decision'] == 'flag':
            done(q, 'review', problems, outcome.result['reason'])
        elif outcome.result['decision'] == 'correct':
            original = dict(answer=q['answer'])
            q['answer'] = outcome.result['answer']
            again, _ = initial_problems(q, outcome.result['blind'], [o for o in questions if o['number'] != q['number']])
            if again:
                done(q, 'review', again, f'参考答案已由 {original["answer"]} 改为 {q["answer"]}，但仍有问题，请核对。', original=original)
            else:
                done(q, 'corrected', problems, outcome.result['reason'], original=original)
        else:
            left[0] -= 1
            _rewrite(context, options, questions, q, problems, outcome.result, model=model, generate=generate,
                     solve=solve, spend=spend, done=done, entry=entry)
    trace['stage'] = 'done'
    trace['counts'] = {status: sum(1 for q in questions if (q.get('verification') or {}).get('status') == status)
                       for status in STATUSES}
    return dict(result, questions=questions), trace, requests


def _rewrite(context, options, questions, q, problems, decision, *, model, generate, solve, spend, done, entry):
    """Write one question again by the 换一道 path, then check the new one once (no agent this time)."""
    note = f'原题{PROBLEMS[decision["problem"]]}：{decision["reason"]}'
    ctx, prepared = rewrite_request(context, options, questions, q['number'], note, model)
    original = dict(stem=q['stem'], answer=q['answer'])
    try:
        made, usage = generate(ctx, prepared)
    except ModelError as exc:
        spend(prepared, {})
        entry(q)['rewrite'] = dict(request_sha256=prepared.sha256, error=str(exc))
        done(q, 'review', problems, f'判断为{PROBLEMS[decision["problem"]]}（{decision["reason"]}），但重出没有成功：{exc}，保留原题。')
        return
    spend(prepared, usage)
    new = next(item for item in made['questions'] if item['number'] == q['number'])
    q.clear()
    q.update(new)
    blind = solve(q) if q['type'] != 'short_answer' else None
    others = [o for o in questions if o['number'] != q['number']]
    again, compared = initial_problems(q, blind, others)
    entry(q)['rewrite'] = dict(request_sha256=prepared.sha256, note=note, blind=blind, problems=again, compared=compared[0])
    if again:
        done(q, 'review', again, f'原题{PROBLEMS[decision["problem"]]}，已重出，但新题仍有问题，请核对。', original=original)
    else:
        done(q, 'rewritten', problems, note, original=original)
