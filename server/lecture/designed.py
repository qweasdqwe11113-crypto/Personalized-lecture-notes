"""Lesson design first, then the teacher's notes one segment at a time.

The frozen request asks the model for a lesson design (design.py): focus, objectives, timed
segments and one bank of examples and exercises. The program checks it, asks once more with the
concrete problems if needed, and can stop there so the teacher confirms or edits the design.
Each teaching segment is then written by its own call, which is told not to restate problems;
the program inserts titles, questions, problems and answers from the design, so every later
document quotes the same text.

Every later request is derived from the frozen request, the frozen context and the design, and
its SHA-256 is recorded with the run. Nothing is silently patched: a design or segment that
still breaks structure or cites a missing source after one retry fails the run.
"""
import hashlib
from paths import PROMPTS
import json
import re
from threading import Lock, Thread
import time

from flask import jsonify, request

from lecture import design as D
from lecture import style
from lecture.prompts import PreparedRequest, designed_system, learner_name, prepare_request, without_name
from llm.qwen import ModelError, ModelResult, stream_to, visible_text
from retrieval.engine import index_text, rank_texts

MODE = 'designed-v1'
SEGMENT_LIMIT = 12000
SEGMENT_POOL = 3   # uncited chunks of the frozen pool a segment may also see (hybrid retrieval only)
LONG_RATIO, SHORT_RATIO = 1.5, 0.7
TRANSIENT = {'timeout', 'http_error', 'unreachable', 'connection_error', 'stream_error', 'invalid_json'}
INCOMPLETE = {'truncated', 'empty_output', 'unfinished_output'}


def freeze(context, stop=True):
    """Server-side settings saved with the run; none of this is model input."""
    return dict(version=MODE, design_version=D.VERSION, segment_system=designed_system(context, 'segment'),
                stop=bool(stop), confirmed=None, feedback=None)


def chinese(text):
    return len(re.findall(r'[一-鿿]', text or ''))


def _derive(frozen_body, messages, max_tokens, stream, version, keep_format=False):
    """A request derived from a frozen one. A streamed segment asks for prose, so it drops the design's JSON format;
    keep_format keeps it (a design repair is streamed and still JSON)."""
    payload = json.loads(frozen_body)
    body = {'model': payload['model'], 'messages': messages, 'temperature': payload.get('temperature', 0.3),
            'max_tokens': max_tokens}
    if 'chat_template_kwargs' in payload:
        body['chat_template_kwargs'] = payload['chat_template_kwargs']
    if stream:
        body.update(stream=True, stream_options={'include_usage': True})
    if 'response_format' in payload and (keep_format or not stream):
        body['response_format'] = payload['response_format']
    text = json.dumps(body, ensure_ascii=False, separators=(',', ':'))
    return PreparedRequest(text, hashlib.sha256(text.encode('utf-8')).hexdigest(), version, 'lesson-design-context-v1')


def repair_request(request_, previous, problems, version, name=None):
    payload = json.loads(request_.body)
    feedback = ('上一次输出没有通过程序检查：' + '；'.join(problems[:8])
                + '。请针对这些问题重新输出完整内容，仍然只输出要求的格式，不要解释或道歉。')
    messages = payload['messages'] + [{'role': 'assistant', 'content': without_name((previous or '')[:D.LIMIT], name)},
                                      {'role': 'user', 'content': without_name(feedback, name)}]
    return _derive(request_.body, messages, payload['max_tokens'], bool(payload.get('stream')), version, keep_format=True)


PATCH_PROMPT = PROMPTS / 'lecture-design-patch-v1.md'


def patch_request(request_, previous, problems, name=None):
    """The design's own conversation, asked to send back only what has to change (lesson-design-patch-v1)."""
    payload = json.loads(request_.body)
    ask = PATCH_PROMPT.read_text(encoding='utf-8').strip() + '\n' + '\n'.join(f'- {problem}' for problem in problems[:8])
    messages = payload['messages'] + [{'role': 'assistant', 'content': without_name((previous or '')[:D.LIMIT], name)},
                                      {'role': 'user', 'content': without_name(ask, name)}]
    return _derive(request_.body, messages, payload['max_tokens'], bool(payload.get('stream')),
                   'lesson-design-patch-v1', keep_format=True)


def segment_materials(materials, segment, bank, cited, wanted, limit=SEGMENT_POOL):
    """A segment's share of a hybrid run's frozen pool: what the design cites for it, plus the uncited
    chunks that share the most terms with the segment's own text (BM25, offline and repeatable, so a
    retried segment sees the same material). With nothing cited or matched, the segment's points."""
    text = ' '.join([segment.get('title', ''), segment.get('screen', ''), *segment.get('board', []),
                     *segment.get('teacher', []), *(question['ask'] for question in segment.get('questions', [])),
                     *(bank[ref].get('stem', '') for ref in segment['items'])])
    chosen = {m['citation_id'] for m in materials if m['citation_id'] in cited}
    rest = [m for m in materials if m['citation_id'] not in cited]
    scores = rank_texts(text, [index_text(m.get('title', ''), m['content']) for m in rest]) if text.strip() else []
    order = sorted(range(len(rest)), key=lambda i: (-scores[i], rest[i]['citation_id'])) if scores else []
    chosen |= {rest[i]['citation_id'] for i in order[:limit] if scores[i] > 0}
    if not chosen:
        chosen = {m['citation_id'] for m in materials if m.get('knowledge_id') in wanted}
    return [m for m in materials if m['citation_id'] in chosen]


def segment_request(frozen_body, context, design, segment, budget):
    """One segment's request: the same goal and learner facts, only this segment's material."""
    user = json.loads(json.loads(frozen_body)['messages'][1]['content'])
    view = user['context']
    bank = {item['id']: item for item in design['items']}
    cited = set(segment['sources']) | {name for ref in segment['items'] for name in bank[ref]['sources']}
    wanted = set(segment['knowledge_ids']) | {bank[ref]['knowledge_id'] for ref in segment['items']}
    if (context.get('retrieval') or {}).get('mode') == 'hybrid':
        materials = segment_materials(view['materials'], segment, bank, cited, wanted)
    else:
        materials = [m for m in view['materials'] if m.get('knowledge_id') in wanted or m['citation_id'] in cited]
    names = {**{entry['id']: f'第 {n} 环节' for n, entry in enumerate(design['segments'], 1)}, **D.labels(design)}
    # The design's 学情与对策 already carries the caveats about the evidence; a segment only needs the teaching plan.
    view = {**view, 'personalization_plan': [{k: v for k, v in entry.items() if k != 'warnings'}
                                             for entry in view.get('personalization_plan', [])]}
    # Steps carry their number, so 「例1 第 2 步」 in the text points at the step the student sees as step 2.
    numbered = {**design, 'items': [{**item, 'steps': [{'step': n, **step} for n, step in enumerate(item['steps'], 1)]}
                                    for item in design['items']]}
    message = {'goal': user['goal'], 'context': {**view, 'materials': materials or view['materials']},
               'design': numbered, 'names': names, 'target_segment': segment['id'], 'budget': budget}
    messages = [{'role': 'system', 'content': context['designed']['segment_system']},
                {'role': 'user', 'content': json.dumps(without_name(message, learner_name(context)), ensure_ascii=False, default=str)}]
    return _derive(frozen_body, messages, min(8000, round(budget['high'] * 2.2) + 700), True, 'lesson-segment-v1')


# The design-level words (design.META) less 「待核对」, which opens the line the text uses to flag a mismatch;
# plus phrases copied from the instructions and mentions of what this lesson leaves out.
PROSE_META = re.compile(r'依据诊断|根据诊断|未诊断|不预判|(?:暂无|没有|均无|并无|尚无)[^，。；\s]{0,4}(?:诊断|数据)|无(?:前测|诊断)数据|根据[^，。；\s]{0,10}知识点|仅供参考'
                        r'|交代(?:推导)?去向|不逐题读|关键句可直接说|留作课后|课后阅读')


def inspect_prose(output, segment, budget, context, design):
    """Return (text, hard, soft). A repeated heading or wrapper is dropped; the rest is reported."""
    text = (output or '').strip()
    fenced = re.fullmatch(r'```(?:markdown|md)?[ \t]*\r?\n(.*)\r?\n```', text, re.S)
    if fenced:
        text = fenced[1].strip()
    lines = text.splitlines()
    while lines and (re.match(r'#{1,6}[ \t]', lines[0]) or not lines[0].strip()):
        lines = lines[1:]  # the assembled lesson has its own heading for this segment
    text = re.sub(r'[ \t]*\[K\d+\]', '', '\n'.join(lines)).strip()
    hard, soft = [], []
    if not text:
        hard.append('环节正文为空')
    if re.search(r'^#{1,2}[ \t]+\S', text, re.M):
        hard.append('不要写一级或二级标题，只写这个环节的正文')
    if len(text) > SEGMENT_LIMIT:
        hard.append(f'正文超过 {SEGMENT_LIMIT} 字符，请精简')
    allowed = D._allowed_sources(context)
    stray = sorted({f'{kind}{number}' for kind, number in re.findall(r'\[([MV])(\d+)\]', text)} - allowed)
    if stray:
        hard.append('引用了不存在的来源编号 ' + '、'.join(stray) + '；只能使用输入中提供的编号')
    count = chinese(text)
    if count > budget['high'] * LONG_RATIO:
        soft.append(f'篇幅有 {count} 个汉字，超过本环节上限 {budget["high"]}；删去重复和不属于本环节的内容')
    elif count < budget['low'] * SHORT_RATIO:
        soft.append(f'篇幅只有 {count} 个汉字，这是重点环节，至少写 {budget["low"]} 个汉字：补上推导的中间步骤、提问时机和纠错办法')
    squeezed = re.sub(r'\s+', '', text)
    bank = {item['id']: item for item in design['items']}
    copied = [D.labels(design)[ref] for ref in segment['items']
              if len(bank[ref]['stem']) >= 30 and re.sub(r'\s+', '', bank[ref]['stem'])[:30] in squeezed]
    if copied:
        soft.append('重抄了' + '、'.join(copied) + '的题干；题目由程序排版，这里只写怎么讲')
    if re.search(r'学情与对策|课堂设计|设计中|design', text):
        soft.append('不要复述学情与对策，也不要提到“设计”：学情已写在本课要点里；发现设计里前后对不上时，只写一行以“待核对：”开头的话')
    classroom = sorted(set(D.CLASSROOM.findall(text))) if design.get('audience') == 'student' else []
    if classroom:
        soft.append('这是一对一辅导，不要写「' + '」「'.join(classroom) + '」；写教师和这一名学生之间的动作：'
                    '让学生说思路、看学生写到哪一步、卡住时先问哪一句')
    loose = list(dict.fromkeys(match[0] for pattern in (PROSE_META, D.UNFINISHED, D.ABBREVIATION) for match in pattern.finditer(text)))
    if loose:
        soft.append('正文写了「' + '」「'.join(loose[:4]) + '」：教师拿来就用的备课笔记不写关于数据或生成过程的话，'
                    '不提本课不展开的内容（已写在本课要点里），句子写完整，学科名词写中文')
    asked = sorted({int(number) for number in re.findall(r'提问\s*(\d+)', text)} - set(range(1, len(segment['questions']) + 1)))
    if asked:
        soft.append(f'正文提到「提问 {asked[0]}」，但这个环节只有 {len(segment["questions"])} 个提问；'
                    '只引用本环节的提问，别的环节的问题不在这里问')
    said = [clip for question in segment['questions'] for key in ('expect', 'follow_up')
            for clip in [_shared(text, question.get(key, ''))] if clip]
    if said:
        soft.append('正文重抄了提问的预期回答或追问「' + '」「'.join(said[:2]) + '」：提问、预期回答、常见错答和追问程序会印在环节后面，'
                    '正文只写什么时候问、学生答错时怎么接')
    hint = style.reminder(text)
    if hint:
        soft.append('表达需要改：' + hint + '。改成教师备课笔记的口吻，用短句和阿拉伯数字，不写旁白、免责声明和套话')
    return text, hard, soft


def _shared(text, said, least=20):
    """The longest stretch of `said` (formula marks and spaces ignored) that the text repeats, if it is at
    least `least` characters long: the segment retelling an expected answer printed right below it."""
    from difflib import SequenceMatcher
    squeeze = lambda value: re.sub(r'[\s$]', '', value or '')
    a, b = squeeze(text), squeeze(said)
    match = SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return b[match.b:match.b + match.size] if match.size >= least else ''


def _distance(text, soft, budget):
    count = chinese(text)
    return len(soft) * 1000 + max(budget['low'] - count, count - budget['high'], 0)


def settle_design(call_model, prepared, context, on_attempt, record):
    """Ask for the design, once more with the concrete problems if needed. Returns (design, soft)."""
    begin = time.monotonic()
    first = call_model(prepared, on_attempt)

    def read(content):
        try:
            return D.validate(D.parse(content), context)
        except D.DesignError as exc:
            return None, [str(exc)], []
    design, hard, soft = read(first.content)
    record('design', 1, prepared, first, time.monotonic() - begin, hard + soft)
    # Notes such as a recomputed formula (possibly a false alarm) are shown to the teacher, not retried.
    if not hard and not D.worth_retry(soft):
        return design, soft, first
    if not hard:
        return patch_design(call_model, prepared, context, record, first, design, soft)
    retry = repair_request(prepared, first.content, hard + soft + [
        '改完后再核对一遍：各环节 minutes 之和等于授课时长，每道例题至少 4 分钟、每道当堂练习至少 3 分钟'],
        'lesson-design-repair-v1', learner_name(context))
    begin = time.monotonic()
    try:
        second = call_model(retry, lambda: None)
    except ModelError as exc:
        if exc.code not in TRANSIENT | INCOMPLETE or hard:
            raise
        record('design', 2, retry, exc.partial, time.monotonic() - begin, [str(exc)])
        return design, soft, first  # the first design is usable; its reminders stay visible
    again, hard2, soft2 = read(second.content)
    record('design', 2, retry, second, time.monotonic() - begin, hard2 + soft2)
    if not hard2 and (hard or len(D.worth_retry(soft2)) <= len(D.worth_retry(soft))):
        return again, soft2, second
    if hard:
        raise ModelError('invalid_design', f'课堂设计重试一次后仍未通过检查：{D.for_teacher((hard2 or hard)[0])}。未保存，请重试。',
                         'output', ModelResult(second.content))
    return design, soft, first


def patch_design(call_model, prepared, context, record, first, design, soft):
    """A usable design with reminders: ask only for the parts to change and merge them by id. The merged design is
    kept when it passes and leaves fewer reminders worth a retry (as many, but fewer reminders in all); otherwise the
    first design stays, as it would after a failed full retry."""
    patch = patch_request(prepared, first.content, soft, learner_name(context))
    begin = time.monotonic()
    try:
        second = call_model(patch, lambda: None)
    except ModelError as exc:
        if exc.code not in TRANSIENT | INCOMPLETE:
            raise
        record('design-patch', 2, patch, exc.partial, time.monotonic() - begin, [str(exc)])
        return design, soft, first
    try:
        correction = D.parse(second.content)
        if not any('分钟' in problem for problem in soft) and isinstance(correction.get('segments'), list):
            # The time was right. Rewording a segment came back with its minutes changed and the sum one off
            # (two of four lessons, 2026-11-18), so a correction not asked to touch the time leaves it alone.
            correction['segments'] = [{k: v for k, v in entry.items() if k != 'minutes'} if isinstance(entry, dict) else entry
                                      for entry in correction['segments']]
        merged, hard2, soft2 = D.validate(D.merge_patch(D.parse(first.content), correction), context)
    except D.DesignError as exc:
        merged, hard2, soft2 = None, [str(exc)], []
    record('design-patch', 2, patch, second, time.monotonic() - begin, hard2 + soft2)
    if not hard2 and (len(D.worth_retry(soft2)), len(soft2)) < (len(D.worth_retry(soft)), len(soft)):
        return merged, soft2, second
    return design, soft, first


def generate(call_model, gate, prepared, context, goal, on_attempt, publish=None, announce=None, declare=None):
    """Run the staged generation. call_model(prepared, on_attempt) -> ModelResult.

    Returns the finished lesson, or (when the frozen settings say stop) the design alone with
    metadata['operation'] == 'lesson_design'. The caller holds one gate permit; extra segment
    writers take spare permits without blocking, so a gate of 1 means plain sequential calls.
    """
    publish = publish or (lambda key, text, state: None)
    announce = announce or (lambda label: None)
    declare = declare or (lambda parts: None)
    config = context['designed']
    guard, stages, usage = Lock(), [], {}
    started = time.monotonic()

    def record(stage, attempt, request_, output, seconds, problems):
        with guard:
            for key, value in (output.usage or {}).items():
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    usage[key] = usage.get(key, 0) + value
            usage['model_calls'] = usage.get('model_calls', 0) + 1
            stages.append(dict(stage=stage, attempt=attempt, request_sha256=request_.sha256,
                               seconds=round(seconds, 2), characters=chinese(output.content),
                               finish_reason=output.metadata.get('finish_reason'),
                               total_tokens=(output.usage or {}).get('total_tokens'), problems=problems))

    def metadata(design, reminders, extra=None):
        with guard:
            return {'generation_mode': MODE, 'stages': list(stages), 'design': design, 'design_reminders': reminders,
                    'elapsed_seconds': round(time.monotonic() - started, 2), **(extra or {})}

    extra = {}
    if config.get('confirmed'):
        announce('读取已确认的课堂设计')
        design, hard, reminders = D.validate(config['confirmed']['design'], context)
        if hard:
            raise ModelError('invalid_design', '已确认的课堂设计未通过检查：' + hard[0], 'preparation')
        on_attempt()
    else:
        announce('课堂设计')
        publish('design', '', 'writing')
        progress = dict(label='课堂设计', written=0, shown=0.0)

        def count(piece):
            # Only a count reaches the page, at most once a second: the design is JSON, not something to read.
            progress['written'] += chinese(piece)
            now = time.monotonic()
            if now - progress['shown'] >= 1:
                progress['shown'] = now
                announce(f'{progress["label"]}：已写 {progress["written"]} 字')

        def counted(stage, attempt, *rest):
            record(stage, attempt, *rest)
            progress.update(label='课堂设计（按检查意见修改）', written=0, shown=0.0)
        try:
            with stream_to(count):
                design, reminders, reply = settle_design(call_model, prepared, context, on_attempt, counted)
        except ModelError as exc:
            # The failed run keeps what its design calls cost and what each one was told, for the record page.
            partial = exc.partial
            raise ModelError(exc.code, str(exc), exc.stage, ModelResult(
                partial.content, dict(usage) or dict(partial.usage or {}),
                {**(partial.metadata or {}), **metadata(None, [], extra)})) from exc
        if isinstance(reply.metadata.get('response_model'), str):
            extra['response_model'] = reply.metadata['response_model']
    publish('design', f'# {design["title"]}\n\n' + D.overview(design, context), 'done')
    if config.get('stop') and not config.get('confirmed'):
        return ModelResult(json.dumps(design, ensure_ascii=False), dict(usage),
                           metadata(design, reminders, {**extra, 'operation': 'lesson_design', 'finish_reason': 'stop'}))

    limits = D.budgets(design, context.get('teaching_options'))
    written = D.writers(design)
    declare([(segment['id'], segment['title']) for segment in design['segments']])
    for segment in design['segments']:
        if segment['id'] not in limits:
            publish(segment['id'], D.segment_block(design, segment), 'done')
    prose, failures = {}, []

    def attempt(segment, request_):
        buffer = []

        def piece(text):
            buffer.append(text)
            publish(segment['id'], D.segment_block(design, segment, visible_text(''.join(buffer))), 'writing')
        begin = time.monotonic()
        try:
            with stream_to(piece):
                output = call_model(request_, lambda: None)
            error = None
        except ModelError as exc:
            if exc.code not in TRANSIENT | INCOMPLETE:
                raise
            output, error = exc.partial, exc
        return output, error, time.monotonic() - begin

    def write(segment):
        budget = limits[segment['id']]
        request_ = segment_request(prepared.body, context, design, segment, budget)
        publish(segment['id'], '', 'writing')
        output, error, seconds = attempt(segment, request_)
        text, hard, soft = inspect_prose(output.content, segment, budget, context, design)
        if error is not None:
            hard = [str(error)] + ([] if error.code in TRANSIENT else hard)
        record(segment['id'], 1, request_, output, seconds, hard + soft)
        if hard or soft:
            publish(segment['id'], '', 'repairing')
            retry = (request_ if error is not None and error.code in TRANSIENT else
                     repair_request(request_, output.content, hard + soft, 'lesson-segment-repair-v1',
                                    learner_name(context)))
            second, second_error, seconds = attempt(segment, retry)
            text2, hard2, soft2 = inspect_prose(second.content, segment, budget, context, design)
            if second_error is not None:
                hard2 = [str(second_error)] + hard2
            record(segment['id'], 2, retry, second, seconds, hard2 + soft2)
            if not hard2 and (hard or _distance(text2, soft2, budget) <= _distance(text, soft, budget)):
                text, hard, soft = text2, hard2, soft2
        if hard:
            raise ModelError('invalid_section', f'环节「{segment["title"]}」重写一次后仍未通过检查：{D.for_teacher(hard[0])}。未保存为完整讲义，请重试。',
                             'output', ModelResult(text))
        publish(segment['id'], D.segment_block(design, segment, text), 'done')
        return text

    def helper(segment):
        try:
            prose[segment['id']] = write(segment)
        except ModelError as exc:
            failures.append(exc)
        except Exception:
            failures.append(ModelError('unexpected_error', '环节写作出现异常，未保存为完整讲义，请重试。', 'output'))
        finally:
            gate.release()

    announce('分环节写作')
    pending, threads = list(written), []
    try:
        while pending and not failures:
            while gate is not None and len(pending) > 1 and gate.acquire(blocking=False):
                thread = Thread(target=helper, args=(pending.pop(),), daemon=True, name='segment-writer')
                threads.append(thread)
                thread.start()
            segment = pending.pop(0)
            try:
                prose[segment['id']] = write(segment)
            except ModelError as exc:
                failures.append(exc)
    finally:
        for thread in threads:  # helpers own their permits; never return while one is still writing
            thread.join()

    content = D.document(design, prose, context)
    with guard:
        stages.sort(key=lambda s: (s['stage'] not in ('design', 'design-patch'), s['stage'], s['attempt']))
    if failures:
        error = failures[0]
        raise ModelError(error.code, str(error), error.stage, ModelResult(content, dict(usage), metadata(design, reminders, extra)))
    announce('程序检查')
    return ModelResult(content, dict(usage), metadata(design, reminders, {**extra, 'finish_reason': 'stop'}))


# ---------------------------------------------------------------- confirm, edit or revise a design

class DesignRequestError(ValueError):
    def __init__(self, message, status=400, problems=None):
        super().__init__(message)
        self.status, self.problems = status, problems or []


def register_designs(app, db, queue, model):
    from lecture.runs import design_follow_up, pending_designs, run_detail
    once = Lock()   # one process serves the page: checking and queueing under this lock starts at most one job

    def candidate(run_id):
        with db() as conn:
            run = run_detail(conn, run_id)
        if not run or (run['response_metadata'] or {}).get('operation') != 'lesson_design':
            raise DesignRequestError('课堂设计记录不存在。', 404)
        if run['status'] != 'succeeded' or not run['integrity_valid']:
            raise DesignRequestError('课堂设计尚未生成成功，或输入校验不一致。', 409)
        return run

    def follow_up(run):
        with db() as conn:
            return design_follow_up(conn, run['id'])

    def submit_once(run, context, prepared):
        """A design is confirmed or redone once; asking again would pay for the same lecture twice."""
        with once:
            done = follow_up(run)
            if done:
                raise DesignRequestError(('这份课堂设计已经确认过，教师详案已在写或已写好，不会再写一份。' if done['kind'] == 'confirmed'
                                          else '这份课堂设计已按意见重做过，请在新版设计上确认或修改。'), 409)
            return queue().submit(run['student_id'], run['topic_key'], run['goal'], context, prepared, parent=run['id'])

    def view(run, design, reminders):
        context = run['context']
        return dict(id=run['id'], design=design, reminders=[D.for_teacher(r) for r in reminders], preview=D.document(design, {}, context),
                    follow_up=follow_up(run),
                    duration=(context.get('teaching_options') or {}).get('duration'),
                    labels=D.labels(design), kinds=D.KINDS, goal=run['goal'], topic=run['topic'],
                    warning='课堂设计由模型生成，重点、时间和题目答案都需要教师核对。')

    @app.errorhandler(DesignRequestError)
    def design_error(exc):
        return jsonify(error=str(exc), problems=[D.for_teacher(p) for p in exc.problems or []]), exc.status

    @app.get('/api/lesson-designs/pending')
    def waiting_designs():
        with db() as conn:
            return jsonify(designs=pending_designs(conn))

    @app.get('/api/lesson-designs/<int:run_id>')
    def lesson_design(run_id):
        run = candidate(run_id)
        return jsonify(view(run, run['response_metadata']['design'], run['response_metadata'].get('design_reminders', [])))

    @app.post('/api/lesson-designs/<int:run_id>/check')
    def check_design(run_id):
        """Validate an edited design without starting anything, so the page can show reminders."""
        run, data = candidate(run_id), request.get_json(silent=True)
        design, hard, soft = D.validate((data or {}).get('design'), run['context'])
        if design is None or hard:
            raise DesignRequestError('修改后的课堂设计未通过检查，请按提示调整。', 400, hard)
        return jsonify(view(run, design, soft))

    @app.post('/api/lesson-designs/<int:run_id>/expand')
    def expand_design(run_id):
        """Write the lesson from the confirmed design. The model is not asked for a design again."""
        run, data = candidate(run_id), request.get_json(silent=True)
        if not isinstance(data, dict):
            raise DesignRequestError('请求格式必须是 JSON 对象。')
        original = run['response_metadata']['design']
        design, hard, _ = D.validate(data.get('design', original), run['context'])
        if design is None or hard:
            raise DesignRequestError('课堂设计未通过检查，不能开始写作。', 400, hard)
        # Compared after the same checks, so what validation itself adds (the audience, a note taken out of a
        # problem) does not count as the teacher's edit.
        unchanged = D.validate(original, run['context'])[0]
        settings = {**run['context']['designed'], 'stop': False, 'feedback': None,
                    'confirmed': dict(design=design, source_run_id=run_id, edited=design != unchanged)}
        context = {**run['context'], 'designed': settings}
        prepared = PreparedRequest(run['request_body'], run['request_sha256'], run['prompt_version'], run['input_version'])
        return jsonify(submit_once(run, context, prepared)), 202

    @app.post('/api/lesson-designs/<int:run_id>/revise')
    def revise_design(run_id):
        """A new design from the previous one and the teacher's written request."""
        run, data = candidate(run_id), request.get_json(silent=True)
        note = data.get('note') if isinstance(data, dict) else None
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 1500:
            raise DesignRequestError('请填写 1—1500 字的修改意见。')
        previous = data.get('design', run['response_metadata']['design'])
        design, hard, _ = D.validate(previous, run['context'])
        if design is None or hard:
            raise DesignRequestError('当前课堂设计未通过检查，请先按提示调整。', 400, hard)
        settings = {**run['context']['designed'], 'stop': True, 'confirmed': None,
                    'feedback': dict(design=design, note=note.strip(), source_run_id=run_id)}
        context = {**run['context'], 'designed': settings}
        prepared = prepare_request(context, run['goal'], model())
        return jsonify(submit_once(run, context, prepared)), 202
