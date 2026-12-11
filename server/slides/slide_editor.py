"""Editing a deck online: the editor's state, saved versions, and a model's changes made on the teacher's word.

A deck is a lecture's deck built from its lesson design (run_id None) or a model-adapted deck (a lesson-beats-v1
record). Its versions are rows of slide_versions; the latest one is what the preview, the download and the lesson
package show. A version keeps the teacher's edits (slides.deck_edits), never the file, so the pages are laid out
again from them on whichever template is chosen.

A model can change one segment or the whole deck on the teacher's word. It sees the segments as the editor shows
them and answers with the same shape; the answer is checked like the teacher's own edits and becomes a candidate
the teacher accepts as a new version or discards. The deck built from a lesson design goes with its handout and
teacher's book, which stay as they were; whatever differs from them is marked in the editor and in the book.
"""
import hashlib
import json
import os
import time

from flask import jsonify, request
from psycopg.types.json import Jsonb

from lecture.prompts import PreparedRequest, learner_name, without_name
from lecture.reviews import ReviewError, lecture_row
from lecture.runs import mark_attempt, run_detail
from llm.qwen import ModelError
from llm.repair import POLICY as REPAIR_POLICY, merged_usage, retry_request
from paths import PROMPTS
from slides import deck_edits as E
from slides import lesson_beats, lesson_layout, lesson_slides
from slides.ppt_templates import DEFAULT_TEMPLATE, template_record

FEEDBACK_VERSION = 'slide-feedback-v1'
FEEDBACK_PROMPT = (PROMPTS / f'{FEEDBACK_VERSION}.md').read_text(encoding='utf-8').strip()
HISTORY = 20


def latest(conn, lecture_id, run_id=None):
    """The newest saved version of a deck, or None."""
    return conn.execute('''SELECT id,edits,note,feedback_run_id,created_at FROM slide_versions
        WHERE lecture_id=%s AND run_id IS NOT DISTINCT FROM %s ORDER BY id DESC LIMIT 1''', (lecture_id, run_id)).fetchone()


def latest_edits(conn, lecture_id, run_id=None):
    row = latest(conn, lecture_id, run_id)
    return row['edits'] if row else None


def history(conn, lecture_id, run_id=None):
    return conn.execute('''SELECT id,note,feedback_run_id,created_at FROM slide_versions
        WHERE lecture_id=%s AND run_id IS NOT DISTINCT FROM %s ORDER BY id DESC LIMIT %s''',
                        (lecture_id, run_id, HISTORY)).fetchall()


def course_line(context):
    topic = context.get('topic') or {}
    course = ' · '.join(filter(None, [topic.get('stage'), topic.get('course'), topic.get('chapter')]))
    return [course] if course else []


def allowed_sources(context):
    return ({f'M{m["id"]}' for m in context.get('materials', [])}
            | {item['citation_id'] for item in context.get('visual_evidence', [])})


class Deck:
    """What a deck is edited from: the base design, how its problems are named, its template and record."""
    def __init__(self, lecture_id, run_id, base, context, keep_names, label, template_id, student_id, goal):
        self.lecture_id, self.run_id, self.base, self.context = lecture_id, run_id, base, context
        self.keep_names, self.label, self.template_id = keep_names, label, template_id
        self.student_id, self.goal = student_id, goal

    @property
    def kind(self):
        return 'design' if self.run_id is None else 'beats'

    def design(self, edits):
        return E.apply(self.base, edits, keep_names=self.keep_names) if edits else self.base

    def plan(self, edits, template, measure=False):
        return lesson_slides.fit(self.design(edits), (edits or {}).get('pages'), label=self.label,
                                 lines=course_line(self.context), frame=lesson_layout.frame_for(template), measure=measure)


def open_deck(db, lecture_id, run_id=None):
    """The deck of a lecture (run_id None: built from its lesson design) or of one of its v4 records."""
    from slides.presentations import completed_presentation, is_beats
    if run_id is None:
        with db() as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            lecture = lecture_row(conn, lecture_id)
        design = lecture['context'].get('lesson_design')
        if not design:
            raise ReviewError('这份讲义不是按课堂设计生成的；请先用模型改编生成一份课件，再在线修改。', 409)
        return Deck(lecture_id, None, design, lecture['context'], True, design['title'], None,
                    lecture['student_id'], lecture['goal'])
    run, deck = completed_presentation(db, run_id)
    if run['context']['ppt_export']['lecture_id'] != lecture_id:
        raise ReviewError('这份课件不是由这份讲义生成的。', 404)
    if not is_beats(run['context']):
        raise ReviewError('这份课件是旧版格式，只能按页让模型修改；新生成一份课件后可以在线编辑。', 409)
    context = {key: value for key, value in run['context'].items() if key != 'ppt_slide_edit'}
    base = lesson_beats.design_of(deck, lesson_beats.provenance(context))
    return Deck(lecture_id, run_id, base, context, False, deck['title'], context['ppt_export']['template_id'],
                run['student_id'], run['goal'])


def template_of(deck, wanted=None):
    """A v4 deck stays on its record's template; a designed deck goes on the chosen one."""
    try:
        template = template_record(deck.template_id or wanted or DEFAULT_TEMPLATE)
    except ValueError as exc:
        raise ReviewError(str(exc)) from exc
    if not template['semantic']:
        raise ReviewError('课件模板不可用，请换一个模板。')
    return template


def state(db, deck, template, version=None):
    """What the editor shows: the segments as they are now, what was deleted, what differs from the original,
    the pages (read back from the file the download returns), and the saved versions."""
    from slides.presentations import page_svgs
    from slides.pptkit_export import build_lesson_pptx
    with db() as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
        current = version or latest(conn, deck.lecture_id, deck.run_id)
        versions = history(conn, deck.lecture_id, deck.run_id)
    edits = current['edits'] if current else None
    design = deck.design(edits)
    planned = deck.plan(edits, template, measure=True)
    pages = lesson_slides.outline(planned)
    for page, svg in zip(pages, page_svgs(build_lesson_pptx(planned, template['id']), template['id'], 'e')):
        page['svg'] = svg
    original = E.view(deck.base)
    found = E.changes(deck.base, edits) if edits else dict(segments={}, removed=[], moved=False, hidden=[])
    return dict(lecture_id=deck.lecture_id, run_id=deck.run_id, kind=deck.kind, title=planned['title'],
                template=template['id'], fixed_template=deck.template_id is not None,
                version=dict(id=current['id'], note=current['note'], created_at=current['created_at']) if current else None,
                versions=versions, segments=E.view(design), names=E.names(design),
                removed=[entry for entry in original if entry['id'] in found['removed']],
                base_order=[entry['id'] for entry in original],
                changed=found['segments'], moved=found['moved'], pages=pages, visible=planned['visible'],
                segment_pages=planned['pages'], fit=planned['fit'], target=(edits or {}).get('pages'),
                handout=deck.kind == 'design', limits=E.LIMITS)


def save(db, deck, edits, base_version, note='', feedback_run_id=None):
    """A new version, when the deck has not changed since base_version (the id the editor opened, or None)."""
    with db() as conn:
        conn.execute('SELECT id FROM lectures WHERE id=%s FOR UPDATE', (deck.lecture_id,))
        now = latest(conn, deck.lecture_id, deck.run_id)
        if (now['id'] if now else None) != base_version:
            raise ReviewError('课件已在别处改过，请重新打开后再改。', 409)
        if now and E.fingerprint(now['edits']) == E.fingerprint(edits):
            return now
        if not now and E.empty(deck.base, edits):
            return None
        return conn.execute('''INSERT INTO slide_versions (lecture_id,run_id,edits,note,feedback_run_id)
            VALUES (%s,%s,%s,%s,%s) RETURNING id,edits,note,feedback_run_id,created_at''',
                            (deck.lecture_id, deck.run_id, Jsonb(edits), note[:200], feedback_run_id)).fetchone()


# ---------------------------------------------------------------- the model's changes

def prepare_feedback(deck, edits, segment, instruction, model):
    """The request: the deck's segments as the editor shows them, the teacher's word, and which segment."""
    design = deck.design(edits)
    segments = E.view(design)
    target = next((entry for entry in segments if entry['id'] == segment), None) if segment else None
    user = dict(goal=deck.goal, deck_title=design['title'], handout=deck.kind == 'design', names=E.names(design),
                teacher_instruction=instruction)
    if target:
        user.update(task='segment', segment_titles=[entry['title'] for entry in segments], target_segment=target)
    else:
        user.update(task='deck', segments=segments)
    system = FEEDBACK_PROMPT
    payload = dict(model=model, messages=[dict(role='system', content=system), dict(
        role='user', content=json.dumps(without_name(user, learner_name(deck.context)), ensure_ascii=False))],
        temperature=0.3, max_tokens=5000 if target else 12000, chat_template_kwargs={'enable_thinking': False},
        response_format={'type': 'json_object'})
    body = json.dumps(payload, ensure_ascii=False, separators=(',', ':'))
    return PreparedRequest(body, hashlib.sha256(body.encode('utf-8')).hexdigest(), FEEDBACK_VERSION + '+json-v1', 'slide-feedback-context-v1')


def read_answer(content, deck, edits, segment):
    """The model's answer as a candidate: (segments after, edits). ModelError when it is not one."""
    def invalid(message):
        raise ModelError('invalid_ppt', f'模型的修改没有通过检查：{message}。请按原输入重试。', 'output')
    value = lesson_beats.loads(content, 60000) if isinstance(content, str) else None
    if not isinstance(value, dict):
        invalid('输出不是 JSON 对象')
    current = E.view(deck.design(edits))
    hidden = {entry['id'] for entry in current if entry['hidden']}
    if segment:
        answer = value.get('segment') if isinstance(value.get('segment'), dict) else value
        if answer.get('id') != segment:
            invalid(f'应只返回编号为 {segment} 的一段')
        proposed = [answer if entry['id'] == segment else entry for entry in current]
    else:
        proposed = value.get('segments')
        if not isinstance(proposed, list) or not proposed:
            invalid('缺少 segments 列表')
        known = {entry['id'] for entry in current}
        if any(not isinstance(entry, dict) or entry.get('id') not in known for entry in proposed):
            invalid('不能新增环节，环节编号要用原来的')
    for entry in proposed:
        entry['hidden'] = entry['id'] in hidden
    try:
        segments, _ = E.read_state(deck.base, dict(segments=proposed), allowed_sources(deck.context))
    except E.EditError as exc:
        invalid(str(exc).rstrip('。'))
    return segments, E.diff(deck.base, segments, (edits or {}).get('pages'))


def execute_feedback(db, call_model, job_id, run_id, context, prepared):
    """Run by the job queue for a run whose context has slide_feedback; the result waits for the teacher."""
    start = time.monotonic()
    ask = context['slide_feedback']
    deck = Deck(ask['lecture_id'], ask['run_id'], ask['base'], context, ask['keep_names'], ask['label'],
                ask['template_id'], None, ask['goal'])

    def attempted():
        with db() as conn:
            mark_attempt(conn, run_id)
    output = call_model(prepared, attempted)
    try:
        after, edits = read_answer(output.content, deck, ask['edits'], ask['segment'])
    except ModelError as exc:
        if exc.code != 'invalid_ppt':
            exc.partial = output
            raise
        retry = retry_request(prepared, output.content, str(exc))
        first_usage = output.usage
        output = call_model(retry, lambda: None)
        output.usage = merged_usage(first_usage, output.usage, str(exc), retry)
        try:
            after, edits = read_answer(output.content, deck, ask['edits'], ask['segment'])
        except ModelError as again:
            again.partial = output
            raise lesson_beats.for_teacher(again)
    with db() as conn:
        row = conn.execute('''UPDATE generation_runs SET status='succeeded',finished_at=now(),elapsed_seconds=%s,
            content=%s,usage=%s,response_metadata=%s,lecture_id=%s WHERE id=%s AND status='running' RETURNING id''',
            (round(time.monotonic() - start, 2), json.dumps(dict(edits=edits), ensure_ascii=False), Jsonb(output.usage),
             Jsonb({**output.metadata, 'operation': 'slide_feedback', 'edit_state': 'pending'}),
             ask['lecture_id'], run_id)).fetchone()
        if not row:
            raise RuntimeError('Slide feedback run is no longer running.')
        conn.execute("UPDATE generation_jobs SET status='succeeded',finished_at=now() WHERE id=%s", (job_id,))


def feedback_candidate(conn, run_id):
    run = run_detail(conn, run_id)
    if not run or not run['context'].get('slide_feedback'):
        raise ReviewError('修改记录不存在。', 404)
    if run['status'] != 'succeeded' or not run['integrity_valid']:
        raise ReviewError('这次修改尚未完成，或记录已被改动。', 409)
    return run, run['context']['slide_feedback'], json.loads(run['content'])['edits']


def register_slide_editor(app, db, queue):
    def deck_of(lecture_id, data):
        run_id = data.get('run_id') if isinstance(data, dict) else None
        if run_id is not None and (type(run_id) is not int or run_id < 1):
            raise ReviewError('请选择有效的课件。')
        return open_deck(db, lecture_id, run_id)

    def base_version(data):
        value = data.get('base_version')
        if value is not None and (type(value) is not int or value < 1):
            raise ReviewError('课件版本无效，请重新打开。')
        return value

    def editor(deck, wanted=None):
        return jsonify(state(db, deck, template_of(deck, wanted)))

    @app.get('/api/lectures/<int:lecture_id>/slide-deck')
    def slide_deck(lecture_id):
        run = request.args.get('run', '')
        if run and not run.isdigit():
            raise ReviewError('请选择有效的课件。')
        deck = open_deck(db, lecture_id, int(run) if run else None)
        return editor(deck, request.args.get('template'))

    @app.post('/api/lectures/<int:lecture_id>/slide-deck/versions')
    def save_slide_deck(lecture_id):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ReviewError('请求必须是 JSON 对象。')
        deck = deck_of(lecture_id, data)
        if 'restore' in data:
            restore = data['restore']
            if restore == 0:
                edits, note = None, '恢复原稿'
            else:
                with db() as conn:
                    row = conn.execute('SELECT edits FROM slide_versions WHERE id=%s AND lecture_id=%s AND run_id IS NOT DISTINCT FROM %s',
                                       (restore, lecture_id, deck.run_id)).fetchone() if type(restore) is int else None
                if not row:
                    raise ReviewError('要恢复的版本不存在。', 404)
                edits, note = row['edits'], f'恢复到版本 #{restore}'
            edits = edits or E.original(deck.base)
        else:
            try:
                segments, pages = E.read_state(deck.base, data, allowed_sources(deck.context))
            except E.EditError as exc:
                raise ReviewError(str(exc)) from exc
            edits = E.diff(deck.base, segments, pages)
            note = data.get('note') if isinstance(data.get('note'), str) else ''
        save(db, deck, edits, base_version(data), note)
        return editor(deck, data.get('template'))

    @app.post('/api/lectures/<int:lecture_id>/slide-deck/feedback')
    def slide_feedback(lecture_id):
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise ReviewError('请求必须是 JSON 对象。')
        deck = deck_of(lecture_id, data)
        instruction, segment = data.get('instruction'), data.get('segment')
        if not isinstance(instruction, str) or not 1 <= len(instruction.strip()) <= 1500:
            raise ReviewError('请填写 1—1500 字的修改意见。')
        with db() as conn:
            current = latest(conn, lecture_id, deck.run_id)
        if (current['id'] if current else None) != base_version(data):
            raise ReviewError('课件已在别处改过，请重新打开后再改。', 409)
        edits = current['edits'] if current else None
        if segment is not None and segment not in {entry['id'] for entry in E.view(deck.design(edits))}:
            raise ReviewError('请选择课件里现有的一段。')
        prepared = prepare_feedback(deck, edits, segment, instruction.strip(), os.environ.get('QWEN_MODEL', 'qwen3.8-27b'))
        source = deck.context.get('ppt_export') or {}
        context = {**deck.context, 'ppt_export': {**source, 'lecture_id': lecture_id,
                                                   'export_version': source.get('export_version', FEEDBACK_VERSION)},
                   'slide_feedback': dict(lecture_id=lecture_id, run_id=deck.run_id, base=deck.base, edits=edits,
                                          base_version=current['id'] if current else None, segment=segment,
                                          instruction=instruction.strip(), keep_names=deck.keep_names, label=deck.label,
                                          template_id=deck.template_id, goal=deck.goal, auto_repair=REPAIR_POLICY)}
        return jsonify(queue().submit(deck.student_id, 'slide_feedback', deck.goal, context, prepared,
                                      parent=deck.run_id)), 202

    @app.get('/api/slide-feedback/<int:run_id>')
    def slide_feedback_detail(run_id):
        with db() as conn:
            run, ask, edits = feedback_candidate(conn, run_id)
        deck = open_deck(db, ask['lecture_id'], ask['run_id'])
        before, after = E.view(deck.design(ask['edits'])), E.view(deck.design(edits))
        shown = lambda segments: {entry['id']: entry for entry in segments}
        old, new = shown(before), shown(after)
        changed = [identity for identity in dict.fromkeys([*old, *new]) if old.get(identity) != new.get(identity)]
        return jsonify(id=run_id, lecture_id=ask['lecture_id'], run_id=ask['run_id'], segment=ask['segment'],
                       instruction=ask['instruction'], base_version=ask['base_version'],
                       state=run['response_metadata'].get('edit_state', 'pending'), changed=changed,
                       moved=[entry['id'] for entry in before if entry['id'] in new] != [entry['id'] for entry in after if entry['id'] in old],
                       before=[old[identity] for identity in changed if identity in old],
                       after=[new[identity] for identity in changed if identity in new],
                       names_before=E.names(deck.design(ask['edits'])), names_after=E.names(deck.design(edits)))

    @app.post('/api/slide-feedback/<int:run_id>/<action>')
    def decide_slide_feedback(run_id, action):
        if action not in {'accept', 'discard'}:
            raise ReviewError('操作不存在。', 404)
        with db() as conn:
            conn.execute('SELECT id FROM generation_runs WHERE id=%s FOR UPDATE', (run_id,))
            run, ask, edits = feedback_candidate(conn, run_id)
            state_now = run['response_metadata'].get('edit_state', 'pending')
            desired = 'accepted' if action == 'accept' else 'discarded'
            if state_now not in {'pending', desired}:
                raise ReviewError('这次修改已处理，请重新打开课件。', 409)
        deck = open_deck(db, ask['lecture_id'], ask['run_id'])
        if action == 'accept' and state_now == 'pending':
            note = ('按意见修改「' + next((entry['title'] for entry in E.view(deck.design(ask['edits']))
                                         if entry['id'] == ask['segment']), '') + '」' if ask['segment'] else '按意见修改整份课件')
            try:
                save(db, deck, edits, ask['base_version'], note + '：' + ask['instruction'][:60], run_id)
            except ReviewError as exc:
                if exc.status != 409:
                    raise
                raise ReviewError('提意见之后课件又改过，这份修改稿是按旧版本写的，不能直接采用；请重新提一次意见。', 409) from None
        with db() as conn:
            conn.execute('UPDATE generation_runs SET response_metadata=%s WHERE id=%s',
                         (Jsonb({**run['response_metadata'], 'edit_state': desired}), run_id))
        return jsonify(id=run_id, state=desired, lecture_id=ask['lecture_id'], run_id=ask['run_id'])
