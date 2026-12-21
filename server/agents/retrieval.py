"""学情检索 Agent: passages from the rest of the course aimed at the learner's actual errors.

The anchored mode gives the lesson's own material whole and adds passages from the rest of the course
for the learner, found by one query the program strings together from the weak points' evidence. This
agent replaces that query with its own judgement: it reads the evidence, guesses which earlier point
the trouble comes from, writes its own queries, reads the hits and proposes at most three passages,
each with the evidence it answers and why it helps. The page adds them to 课程资料依据 (ticked, with
the reason) and the teacher may still remove them; a lecture then freezes them through the usual keep
list (key@hash) and the lecture model reads each one's use as 「学情补充：<理由>」.

It runs in the background while the teacher looks at the page and never holds up a lecture: a lecture
generated before it is done uses the list as it was. Every tool reads; none changes the course or a
profile. Evidence reaches the model without the learner's name, and so do the queries sent to the
embedding service.
"""
from collections import OrderedDict
import json
import logging
import re
import threading
import time
import uuid

from agents.loop import Limits, Tool, ToolError, run_agent
from llm.embed import EmbeddingError
from paths import PROMPTS
from retrieval import engine

log = logging.getLogger(__name__)

VERSION = 'learner-retrieval-agent-v1'
PROMPT = 'agent-learner-retrieval-v1'
LIMITS = Limits(steps=8, tokens=60000, seconds=180)
MAX_PICKS = 3
TOP = 5
SNIPPET = 200
READ_LIMIT = 1500
EVIDENCE_LIMIT = 3
QUERY_LIMIT = 200
REASON_LIMIT = 120
SEARCHES = 3            # after this many searches each result reminds the model to propose or give up
KINDS = {'definition': '定义', 'theorem': '定理', 'example': '例题', 'exercise': '练习', 'text': '正文'}
STATES = {'needs_support': '需要补充', 'partial': '部分掌握', 'mastered': '已掌握', 'unknown': '未知'}


def wanted(ctx):
    """(True, '') when the agent has something to look for in this context, else (False, why not)."""
    retrieval = ctx.get('retrieval') or {}
    if retrieval.get('mode') != 'anchored':
        return False, '只有「本课知识点的全部资料 + 整门课补充」会做学情补充。'
    if ctx.get('personalization_mode') not in ('profile', 'class'):
        return False, '无画像讲义不做学情补充。'
    weak = [s for s in ctx.get('states') or [] if s.get('state') in ('needs_support', 'partial') and s.get('recent_evidence')]
    if not weak and not (ctx.get('learner_note') or '').strip():
        return False, '本课知识点没有「需要补充」或「部分掌握」的证据，不做学情补充。'
    return True, ''


def room(retrieval):
    """Characters the passages may add: the anchored budget less the lesson's own material (or excerpts)."""
    base = retrieval.get('base') or {}
    if base.get('kind') == 'chunks':
        used = sum(item['char_length'] + engine.GAP for item in retrieval.get('items') or [] if item.get('anchor'))
    else:
        used = base.get('characters') or 0
    return max(0, (base.get('budget') or 0) - used)


def _brief(text, limit):
    text = re.sub(r'\s+', ' ', text or '').strip()
    return text if len(text) <= limit else text[:limit - 1] + '…'


class Library:
    """The part of the course the agent may search: chunks of points outside the lesson, what comes after the
    lesson left out, with their stored vectors; the points it may ask evidence about; and the room left in the budget."""

    def __init__(self, *, pieces, vectors, embed, vector_note, points, evidence, room, lesson_ids):
        self.pieces, self.vectors, self.embed, self.vector_note = pieces, vectors, embed, vector_note
        self.lexical = engine.BM25([engine.index_text(piece['title'], piece['content']) for piece in pieces])
        self.points, self.evidence, self.room, self.lesson_ids = points, evidence, room, frozenset(lesson_ids)
        self.by_key = {piece['key']: piece for piece in pieces}


def ahead_in_chapter(order, lesson_ids):
    """Points after the lesson's last point in its own chapter: not taught yet either, when the library is in
    teaching order. engine.later_points draws the line at chapters; the agent looks for what was learned before
    the lesson, so it stops at the lesson within the chapter too. The order is (position, id), the order the
    points are listed in: points filed before positions existed all have position 0 and keep the order they
    were added in."""
    last = {}
    for point in lesson_ids:
        position, chapter = order.get(point, (None, ''))
        if chapter:
            last[chapter] = max((position, point), last.get(chapter, (position, point)))
    return {point for point, (position, chapter) in order.items()
            if chapter in last and (position, point) > last[chapter] and point not in lesson_ids}


def build_library(conn, embedder, *, scope_ids, lesson_ids, class_id, evidence, room, vector_note=None):
    """embedder None (not configured, or the lesson's own retrieval found it unavailable): keywords only."""
    order = engine.library_order(conn, scope_ids)
    later = engine.later_points(order, lesson_ids) | ahead_in_chapter(order, lesson_ids)
    lesson = set(lesson_ids)
    eligible = [point for point in dict.fromkeys(scope_ids) if point not in later]
    pieces = engine.candidates(conn, [point for point in eligible if point not in lesson], class_id)
    vectors = engine.stored_vectors(conn, embedder, pieces) if embedder is not None and pieces else {}
    if embedder is not None and pieces and not vectors:
        vector_note = vector_note or '资料尚未建立语义索引，本次只按关键词排序。'
    names = {row['id']: row['name'] for row in
             conn.execute('SELECT id,name FROM knowledge_points WHERE id=ANY(%s)', (eligible,)).fetchall()}
    with_material = {piece['knowledge_id'] for piece in pieces}
    points = [dict(id=point, name=names.get(point, ''), chapter=order.get(point, (0, ''))[1], in_lesson=point in lesson,
                   has_material=point in lesson or point in with_material)
              for point in sorted(eligible, key=lambda k: (order.get(k, (10 ** 9, ''))[0], k))]
    return Library(pieces=pieces, vectors=vectors, embed=embedder.embed if embedder is not None and vectors else None,
                   vector_note=vector_note, points=points, evidence=evidence, room=room, lesson_ids=lesson_ids)


def _hit(piece, score, points):
    return dict(key=piece['key'], material=f"M{piece['material_id']} {piece['title']}",
                point=points.get(piece['knowledge_id'], ''), kind='、'.join(KINDS.get(k, k) for k in piece['kind'].split()),
                characters=piece['char_length'], score=None if score is None else round(score, 4),
                text=_brief(piece['content'], SNIPPET))


def tools_for(library, states, queries, scrub=None):
    """The agent's tools over one library. states: the lesson points' states from the context. queries: a
    list the search tool appends each query to (with its hits), for the record."""
    point_names = {point['id']: point['name'] for point in library.points}
    known = {state['id']: state for state in states}

    def list_points(args):
        return dict(points=[{**point, **({'state': STATES.get(known[point['id']]['state'], '未知')} if point['id'] in known else {})}
                            for point in library.points][:120],
                    note='只列本课和之前学过的知识点（本章在本课之后的也不列）；has_material 为 false 的知识点没有可检索的资料。')

    def get_evidence(args):
        point = args.get('knowledge_id')
        if type(point) is not int or point not in point_names:
            raise ToolError('knowledge_id 不在可查的知识点里，请先用 list_points 查看。')
        rows = known[point].get('recent_evidence') if point in known else None
        rows = [dict(observed_on=(row.get('observed_at') or row.get('created_at') or '')[:10], source=row.get('source'),
                     task=row.get('task_content'), performance=row.get('performance'), state=row.get('confirmed_state'))
                for row in rows] if rows is not None else library.evidence(point)
        state = known.get(point)
        return dict(knowledge=point_names[point], state=STATES.get(state['state']) if state else None,
                    summary=_brief(state.get('evidence'), 300) if state else None,
                    evidence=[{k: _brief(v, 300) if isinstance(v, str) else v for k, v in row.items()}
                              for row in rows[:EVIDENCE_LIMIT]],
                    note='没有这个知识点上的证据。' if not rows else '按时间从新到旧。')

    def search_course(args):
        text, kind = args.get('query'), args.get('kind')
        if not isinstance(text, str) or not text.strip() or len(text) > QUERY_LIMIT:
            raise ToolError(f'query 写一句 {QUERY_LIMIT} 字以内的查询。')
        if kind is not None and kind not in KINDS:
            raise ToolError('kind 只能是 definition、theorem、example、exercise、text 之一。')
        text = scrub(text.strip()) if scrub else text.strip()
        query, query_vectors, note = dict(role='agent', text=text), {}, library.vector_note
        if library.embed is not None:
            try:
                query_vectors = {'agent': library.embed([text])[0]}
            except EmbeddingError as exc:
                note = f'{str(exc).rstrip("。. ")}，这次只按关键词排序。'
        order, scores, _ = engine._query_ranking(query, library.pieces, library.lexical, library.vectors, query_vectors)
        hits = [index for index in order if kind is None or kind in library.pieces[index]['kind'].split()][:TOP]
        how = '按关键词和意思相近程度一起排序。' if query_vectors else (note or '只按关键词排序。')
        if kind is not None and not hits:
            # A kind the course hardly labels should not cost the agent a step: say so and show the rest.
            hits, how = order[:TOP], f'没有标为「{KINDS[kind]}」的片段，下面是不限类型的结果；' + how
        queries.append(dict(text=text, kind=kind, hits=[library.pieces[index]['key'] for index in hits]))
        if len(queries) >= SEARCHES:
            how += f'已检索 {len(queries)} 次：读过合适的片段就用 propose 提交，找不到就调用 give_up。'
        return dict(results=[_hit(library.pieces[index], scores.get(index), point_names) for index in hits], note=how)

    def read_chunk(args):
        piece = library.by_key.get(args.get('key'))
        if piece is None:
            raise ToolError('没有这个片段，请用 search_course 结果里的 key。')
        return dict(key=piece['key'], material=f"M{piece['material_id']} {piece['title']}",
                    point=point_names.get(piece['knowledge_id'], ''), heading=piece['heading'],
                    kind='、'.join(KINDS.get(k, k) for k in piece['kind'].split()), characters=piece['char_length'],
                    text=piece['content'][:READ_LIMIT] + ('…（后面省略）' if len(piece['content']) > READ_LIMIT else ''))

    def propose(args):
        passages = args.get('passages')
        if not isinstance(passages, list) or not 1 <= len(passages) <= MAX_PICKS:
            raise ToolError(f'passages 写 1—{MAX_PICKS} 段；找不到合适的就调用 give_up。')
        picks, contents, size = [], set(), 0
        for passage in passages:
            piece = library.by_key.get(passage.get('key')) if isinstance(passage, dict) else None
            if piece is None:
                raise ToolError('有一段的 key 不存在，请用 search_course 结果里的 key。')
            reason, evidence = passage.get('reason'), passage.get('evidence')
            if not isinstance(reason, str) or not reason.strip() or not isinstance(evidence, str) or not evidence.strip():
                raise ToolError('每段都要写 evidence（针对哪条证据）和 reason（为什么有用）。')
            if piece['content_sha256'] in contents:
                raise ToolError(f"{piece['key']} 和前面一段重复了。")
            contents.add(piece['content_sha256'])
            size += piece['char_length'] + engine.GAP
            picks.append(dict(key=piece['key'], id=engine.kept_id(piece), reason=_brief(reason, REASON_LIMIT),
                              evidence=_brief(evidence, REASON_LIMIT),
                              item=engine._item(piece, engine.SUPPLEMENT, engine.SUPPLEMENT_LABEL, None, {}, library.lesson_ids)))
        if size > library.room:
            raise ToolError(f'这几段共约 {size} 字，超过剩下的 {library.room} 字，请少选或换短一些的片段。')
        for pick in picks:
            pick['item']['reason'] = pick['reason']
        return picks

    def give_up(args):
        reason = args.get('reason')
        if not isinstance(reason, str) or not reason.strip():
            raise ToolError('请写明为什么找不到合适的补充。')
        return dict(reason=_brief(reason, 200))

    return [
        Tool('list_points', '列出知识点', '列出本课和之前章节的知识点（编号、名称、章节、是否本课、有没有资料）；后面还没学的不列。',
             {'type': 'object', 'properties': {}}, list_points,
             summary=lambda a, r: f"{len(r['points'])} 个知识点"),
        Tool('get_evidence', '查证据', '取某个知识点上的近期证据和教师判断。',
             {'type': 'object', 'properties': {'knowledge_id': {'type': 'integer', 'description': 'list_points 里的编号'}},
              'required': ['knowledge_id']}, get_evidence,
             summary=lambda a, r: f"{r['knowledge']}：{len(r['evidence'])} 条证据"),
        Tool('search_course', '检索资料', f'用一句查询在本课以外、之前章节的资料里检索，返回前 {TOP} 段的 key、所属资料、知识点、类型、字数和开头。',
             {'type': 'object', 'properties': {
                 'query': {'type': 'string', 'description': '一句查询，写要找的概念、做法或题型'},
                 'kind': {'type': 'string', 'enum': list(KINDS), 'description': '可选：只要定义、定理、例题、练习或正文'}},
              'required': ['query']}, search_course,
             summary=lambda a, r: f"「{_brief(a.get('query'), 40)}」：{len(r['results'])} 段"
                                  + (f"，第一段 {r['results'][0]['material']}" if r['results'] else '')),
        Tool('read_chunk', '读片段', '读某一段的全文。', {'type': 'object', 'properties': {
            'key': {'type': 'string', 'description': 'search_course 结果里的 key，例如 M12#3'}}, 'required': ['key']},
             read_chunk, summary=lambda a, r: f"{r['material']}（{r['characters']} 字）"),
        Tool('propose', '提交补充', f'提交最多 {MAX_PICKS} 段补充并结束，每段写明针对哪条证据、为什么有用。', {
            'type': 'object', 'properties': {'passages': {'type': 'array', 'maxItems': MAX_PICKS, 'items': {
                'type': 'object', 'properties': {
                    'key': {'type': 'string'},
                    'evidence': {'type': 'string', 'description': '针对哪条证据，一句话'},
                    'reason': {'type': 'string', 'description': f'为什么有用，{REASON_LIMIT} 字以内；会写进资料用途，例如：该生把条件概率的方向弄反，这是条件概率的例题（全班时写「班上有学生……」）'}},
                'required': ['key', 'evidence', 'reason']}}}, 'required': ['passages']},
             propose, final=True, summary=lambda a, r: '；'.join(f"「{library.by_key[p['key']]['title']}」：{p['reason']}" for p in r)),
        Tool('give_up', '没有合适的', '找不到合适的补充时说明原因并结束。', {
            'type': 'object', 'properties': {'reason': {'type': 'string'}}, 'required': ['reason']},
             give_up, final=True, summary=lambda a, r: r['reason']),
    ]


def find(ctx, library, *, goal, call_model, gate, model, scrub=None, clock=time.monotonic):
    """Run the agent for one frozen context. Returns the job result: status found (picks), none (it gave up),
    unfinished (a limit, or the model never called a tool) or failed (a model call failed)."""
    states = ctx.get('states') or []
    whole_class = ctx.get('personalization_mode') == 'class'
    lesson = dict(title=ctx['topic'].get('title'), goal=goal,
                  points=[s['name'] for s in states] or ctx['topic'].get('knowledge_names') or [])
    learner = dict(target='全班' if whole_class else '一名学生', note=ctx.get('learner_note') or '',
                   states=[dict(knowledge_id=s['id'], name=s['name'], state=STATES.get(s['state'], '未知'),
                                summary=_brief(s.get('evidence'), 200),
                                recent=[_brief(e.get('performance'), 160) for e in (s.get('recent_evidence') or [])[:2]
                                        if e.get('performance')]) for s in states])
    already = [dict(key=item['key'], material=f"M{item['material_id']} {item['title']}", text=_brief(item['content'], 80))
               for item in (ctx.get('retrieval') or {}).get('items') or [] if not item.get('anchor')]
    user = json.dumps(dict(lesson=lesson, learner=learner, automatic=already, room=library.room, max_passages=MAX_PICKS),
                      ensure_ascii=False)
    queries = []
    tools = tools_for(library, states, queries, scrub)
    system = (PROMPTS / f'{PROMPT}.md').read_text(encoding='utf-8').strip()
    outcome = run_agent(call_model=call_model, gate=gate, model=model, system=system, user=scrub(user) if scrub else user,
                        tools=tools, version=VERSION, limits=LIMITS, scrub=scrub, clock=clock)
    result = dict(version=VERSION, queries=queries, agent=outcome.record(), requests=outcome.requests,
                  room=library.room, searched=dict(chunks=len(library.pieces), vector=library.embed is not None,
                                                   note=library.vector_note))
    if outcome.finished and outcome.final_tool == 'propose':
        return dict(result, status='found', picks=outcome.result, note='')
    if outcome.finished:
        return dict(result, status='none', picks=[], note=outcome.result['reason'])
    return dict(result, status='failed' if outcome.status == 'error' else 'unfinished', picks=[],
                note=f'{outcome.note or "没有找完"}，本次只用自动检索的结果。')


def frozen(job, kept):
    """What a lecture keeps of a finished job: the picks the teacher left ticked, the queries and the steps."""
    return dict(version=job['version'], status=job['status'], note=job.get('note', ''), queries=job.get('queries', []),
                picks=[{k: pick[k] for k in ('key', 'id', 'reason', 'evidence')} | dict(kept=pick['id'] in kept)
                       for pick in job.get('picks', [])],
                agent=job.get('agent'), requests=job.get('requests', []))


class Jobs:
    """Background runs, one per page context (student or class, lesson, mode, goal). A page that reloads the
    same context gets the run already going; a run that failed may be started again. Results live in memory:
    a lecture freezes what it used, and after a restart the page simply starts a new run."""

    def __init__(self, keep=40, running=3):
        self.lock, self.jobs, self.keep, self.running = threading.Lock(), OrderedDict(), keep, running

    @staticmethod
    def view(job):
        return {k: v for k, v in job.items() if k not in ('key', 'owner', 'requests')}

    def start(self, key, owner, work):
        with self.lock:
            for job in self.jobs.values():
                if job['key'] == key and job['status'] != 'failed':
                    return self.view(job)
            if sum(job['status'] == 'running' for job in self.jobs.values()) >= self.running:
                return dict(status='skipped', note='正在为其他备课查找学情补充，本次只使用自动检索的结果。')
            job = dict(id=uuid.uuid4().hex, key=key, owner=owner, status='running', started_at=time.time())
            self.jobs[job['id']] = job
            while len(self.jobs) > self.keep:
                oldest = next((k for k, v in self.jobs.items() if v['status'] != 'running'), None)
                if oldest is None:
                    break
                del self.jobs[oldest]
        threading.Thread(target=self._run, args=(job, work), daemon=True).start()
        return self.view(job)

    def _run(self, job, work):
        try:
            result = work()
        except Exception:
            log.exception('Learner retrieval agent failed')
            result = dict(status='failed', note='学情补充出错，本次只使用自动检索的结果。')
        with self.lock:
            job.update(result, finished_at=time.time())

    def get(self, identity, full=False):
        with self.lock:
            job = self.jobs.get(identity)
            return None if job is None else (dict(job) if full else self.view(job))
