"""Duplicate points in a course library (知识点库 → 疑似重复).

Each confirmation that creates points starts a check: the 知识点去重 Agent (agents/duplicates.py)
compares the new points with the rest of the library and flags the ones that mean the same as another
point under a different name. The teacher sees the pairs in a dialog, ticked when the agent flagged
them, and merges each pair or says the two differ. A merge moves everything that hangs on the point
being dropped (its course materials and their search chunks, students' records and evidence, lessons
that chose it) onto the point that stays, then deletes the dropped point.
"""
from collections import deque
from threading import Condition, Thread

from flask import jsonify, request
from psycopg.types.json import Jsonb

from agents.duplicates import pair_key
from course.classes import LIBRARY, name_key
from course.knowledge import KnowledgeError, rename_in_lessons, renumber

FAILED = '去重检查没有完成，可以点「重新检查」再试。'
SOURCES = 4    # sources listed per point in the dialog


def start_check(conn, course_id, upload_id, point_ids):
    """Queue a check of the points one confirmation created; the caller submits the id after commit."""
    return conn.execute('INSERT INTO knowledge_checks(course_id,upload_id,point_ids) VALUES (%s,%s,%s) RETURNING id',
                        (course_id, upload_id or '', list(point_ids))).fetchone()['id']


def library_points(conn, course_id):
    return conn.execute(f'SELECT k.id,k.name,k.chapter,k.summary {LIBRARY} ORDER BY k.position,k.id', (course_id,)).fetchall()


def dismissed(conn, course_id):
    return {pair_key(r['point_name'], r['other_name']) for r in conn.execute(
        "SELECT point_name,other_name FROM knowledge_duplicates WHERE course_id=%s AND status='dismissed'", (course_id,))}


def sources(conn, ids):
    """{point id: [{'section', 'content', 'source_title'}]}: the course materials filed under each point."""
    found = {}
    for row in conn.execute('''SELECT knowledge_id,section,content,source_title FROM materials
            WHERE knowledge_id=ANY(%s) ORDER BY id''', (list(ids),)):
        found.setdefault(row.pop('knowledge_id'), []).append(row)
    return found


class DuplicateChecks:
    """One background worker for duplicate checks. check(new, others, dismissed, read, course) ->
    (pairs, record) is agents.duplicates.check bound to the model; it may take a while, so it runs
    outside any transaction."""

    def __init__(self, db, check):
        self.db, self.check = db, check
        self.condition, self.pending, self.active, self.thread = Condition(), deque(), None, None

    def recover(self):
        """Checks a restart interrupted run again; they only read the library and write their own rows."""
        with self.db() as conn:
            ids = [r['id'] for r in conn.execute(
                "UPDATE knowledge_checks SET status='queued' WHERE status IN ('queued','running') RETURNING id")]
        for check_id in sorted(ids):
            self.submit(check_id)

    def submit(self, check_id):
        with self.condition:
            if check_id != self.active and check_id not in self.pending:
                self.pending.append(check_id)
            if self.thread is None:
                self.thread = Thread(target=self._work, daemon=True, name='duplicate-checks')
                self.thread.start()
            self.condition.notify_all()

    def wait_idle(self, timeout=5):
        with self.condition:
            return self.condition.wait_for(lambda: self.active is None and not self.pending, timeout)

    def _work(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending)
                check_id = self.active = self.pending.popleft()
            try:
                self.run(check_id)
            except Exception as exc:
                try:
                    with self.db() as conn:
                        conn.execute("UPDATE knowledge_checks SET status='failed',error=%s,updated_at=now() WHERE id=%s",
                                     (str(exc) if isinstance(exc, KnowledgeError) else FAILED, check_id))
                except Exception:
                    pass
            finally:
                with self.condition:
                    self.active = None
                    self.condition.notify_all()

    def read(self, ids):
        with self.db() as conn:
            return sources(conn, ids)

    def run(self, check_id):
        with self.db() as conn:
            row = conn.execute("UPDATE knowledge_checks SET status='running',error='',updated_at=now() WHERE id=%s "
                               'RETURNING course_id,point_ids', (check_id,)).fetchone()
            if row is None:
                return
            course = conn.execute('SELECT name FROM courses WHERE id=%s', (row['course_id'],)).fetchone()
            points = library_points(conn, row['course_id'])
            said = dismissed(conn, row['course_id'])
        batch = set(row['point_ids'])
        new = [p for p in points if p['id'] in batch]
        others = [p for p in points if p['id'] not in batch]
        pairs, record = self.check(new, others, said, self.read, course['name'] if course else '')
        names = {p['id']: p['name'] for p in points}
        with self.db() as conn:
            open_ = {frozenset((r['point_id'], r['other_id'])) for r in conn.execute(
                "SELECT point_id,other_id FROM knowledge_duplicates WHERE course_id=%s AND status='pending'", (row['course_id'],))}
            for pair in pairs:
                if frozenset((pair['point_id'], pair['other_id'])) in open_:
                    continue
                conn.execute('''INSERT INTO knowledge_duplicates(check_id,course_id,point_id,other_id,point_name,other_name,
                    reason,suggested) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                             (check_id, row['course_id'], pair['point_id'], pair['other_id'], names[pair['point_id']],
                              names[pair['other_id']], pair['reason'], pair['suggested']))
            conn.execute("UPDATE knowledge_checks SET status='done',agent=%s,updated_at=now() WHERE id=%s",
                         (Jsonb(record), check_id))


PENDING = f'''FROM knowledge_duplicates d WHERE d.course_id=%s AND d.status='pending'
    AND d.point_id IN (SELECT k.id {LIBRARY}) AND d.other_id IN (SELECT k.id {LIBRARY})'''


def pending_pairs(conn, course_id):
    """Pairs waiting for the teacher whose two points are both still in the library, oldest first."""
    rows = conn.execute(f'''SELECT d.id,d.check_id,d.point_id,d.other_id,d.reason,d.suggested,
        (SELECT d.other_id=ANY(c.point_ids) FROM knowledge_checks c WHERE c.id=d.check_id) AS other_new
        {PENDING} ORDER BY d.id''', (course_id, course_id, course_id)).fetchall()
    ids = {i for r in rows for i in (r['point_id'], r['other_id'])}
    points = {p['id']: p for p in conn.execute('SELECT id,name,chapter,summary FROM knowledge_points WHERE id=ANY(%s)',
                                               (list(ids),))}
    found = sources(conn, ids)
    view = lambda kid: {**points[kid], 'sources': [{'source_title': s['source_title'], 'section': s['section']}
                                                   for s in found.get(kid, [])[:SOURCES]]}
    return [{'id': r['id'], 'check_id': r['check_id'], 'reason': r['reason'], 'suggested': r['suggested'],
             'other_new': bool(r['other_new']), 'point': view(r['point_id']), 'other': view(r['other_id'])} for r in rows]


def summary(conn, course_id):
    """What the library tab shows: a check still running, and how many pairs wait for the teacher."""
    checking = conn.execute("SELECT 1 FROM knowledge_checks WHERE course_id=%s AND status IN ('queued','running') LIMIT 1",
                            (course_id,)).fetchone() is not None
    failed = conn.execute('''SELECT id,error FROM knowledge_checks WHERE course_id=%s AND status='failed'
        ORDER BY id DESC LIMIT 1''', (course_id,)).fetchone()
    pending = conn.execute(f'SELECT count(*) AS n {PENDING}', (course_id, course_id, course_id)).fetchone()['n']
    return {'checking': checking, 'pending': pending, 'failed': failed}


def latest_check(conn, course_id):
    row = conn.execute('''SELECT id,status,agent,error,point_ids,updated_at FROM knowledge_checks WHERE course_id=%s
        AND status IN ('done','failed') ORDER BY id DESC LIMIT 1''', (course_id,)).fetchone()
    return row and {**row, 'points': len(row.pop('point_ids'))}


def retitle(conn, kid, old, new):
    """Materials are titled 「<point> · <source>」; keep the point part in step with the point's name."""
    if old == new:
        return
    for row in conn.execute('SELECT id,title FROM materials WHERE knowledge_id=%s', (kid,)).fetchall():
        if row['title'].startswith(old + ' · '):
            conn.execute('UPDATE materials SET title=%s WHERE id=%s', ((new + row['title'][len(old):])[:200], row['id']))


def drop_material(conn, material_id):
    assets = [r['id'] for r in conn.execute('SELECT id FROM material_assets WHERE material_id=%s', (material_id,))]
    conn.execute('DELETE FROM generation_run_assets WHERE asset_id=ANY(%s)', (assets,))
    conn.execute('DELETE FROM material_assets WHERE id=ANY(%s)', (assets,))
    conn.execute('DELETE FROM materials WHERE id=%s', (material_id,))     # its chunks go with it


def merge_in_lessons(conn, drop, keep, name):
    """Lessons that chose the dropped point choose the kept one instead (once), under its name."""
    for row in conn.execute("SELECT key,payload FROM course_tasks WHERE payload->'knowledge_ids' @> %s::jsonb",
                            (Jsonb([drop]),)).fetchall():
        ids, names = [], []
        for kid, label in zip(row['payload']['knowledge_ids'], row['payload']['knowledge_names']):
            kid = keep if kid == drop else kid
            if kid not in ids:
                ids.append(kid)
                names.append(name if kid == keep else label)
        conn.execute('''UPDATE course_tasks SET payload=payload||jsonb_build_object('knowledge_ids',%s::jsonb,
            'knowledge_names',%s::jsonb),revision=revision+1 WHERE key=%s''', (Jsonb(ids), Jsonb(names), row['key']))


def merge_in_drafts(conn, course_id, drop, keep, name):
    """A confirmed draft names the point each of its items went to; confirming it again must reach the
    kept point, under its name, instead of making the dropped one again."""
    for row in conn.execute("SELECT upload_id,items FROM knowledge_drafts WHERE course_id=%s AND status='confirmed'",
                            (course_id,)).fetchall():
        items, changed = row['items'], False
        for item in items:
            if item.get('knowledge_id') in (drop, keep) and (item['knowledge_id'], item.get('name')) != (keep, name):
                item.update(knowledge_id=keep, name=name)
                changed = True
        if changed:
            conn.execute('UPDATE knowledge_drafts SET items=%s WHERE upload_id=%s', (Jsonb(items), row['upload_id']))


def merge_point(conn, course_id, drop, keep, name=None):
    """Fold point `drop` into point `keep` and delete it; `name` (optional) renames the kept point.
    Where a student has a record on both, the kept point's record stays; the evidence of both stays."""
    rows = {r['id']: r for r in conn.execute(f'''SELECT k.id,k.name,k.chapter,k.summary {LIBRARY} AND k.id=ANY(%s)
        FOR UPDATE''', (course_id, [drop, keep]))}
    if drop == keep or len(rows) != 2:
        raise KnowledgeError('要合并的知识点已不在知识点库中，请刷新后重试。', 409)
    final = (name or rows[keep]['name']).strip()
    for material in conn.execute('SELECT id,source_url FROM materials WHERE knowledge_id=%s', (drop,)).fetchall():
        if conn.execute('SELECT 1 FROM materials WHERE knowledge_id=%s AND source_url=%s',
                        (keep, material['source_url'])).fetchone():
            drop_material(conn, material['id'])      # the same passage is already filed under the kept point
        else:
            conn.execute('UPDATE materials SET knowledge_id=%s WHERE id=%s', (keep, material['id']))
    conn.execute('UPDATE material_chunks SET knowledge_id=%s WHERE knowledge_id=%s', (keep, drop))
    conn.execute('''DELETE FROM student_knowledge s WHERE s.knowledge_id=%s AND EXISTS (SELECT 1 FROM student_knowledge t
        WHERE t.student_id=s.student_id AND t.knowledge_id=%s)''', (drop, keep))
    conn.execute('UPDATE student_knowledge SET knowledge_id=%s WHERE knowledge_id=%s', (keep, drop))
    conn.execute('UPDATE learning_evidence SET knowledge_id=%s WHERE knowledge_id=%s', (keep, drop))
    conn.execute('DELETE FROM knowledge_aliases WHERE knowledge_id=%s OR (knowledge_id=%s AND canonical_id=%s)', (drop, keep, drop))
    conn.execute('UPDATE knowledge_aliases SET canonical_id=%s WHERE canonical_id=%s', (keep, drop))
    merge_in_lessons(conn, drop, keep, rows[keep]['name'])
    conn.execute('DELETE FROM knowledge_points WHERE id=%s', (drop,))
    # Another point of the course (an archived one too) may already carry the chosen name.
    if name_key(final) != name_key(rows[keep]['name']) and any(name_key(r['name']) == name_key(final) for r in conn.execute(
            'SELECT name FROM knowledge_points WHERE course_id=%s AND id<>%s', (course_id, keep))):
        raise KnowledgeError(f'知识点库中已有名为「{final}」的知识点，请保留另一个名称。', 409)
    conn.execute('''UPDATE knowledge_points SET name=%s,chapter=CASE WHEN chapter='' THEN %s ELSE chapter END,
        summary=CASE WHEN summary='' THEN %s ELSE summary END WHERE id=%s''',
                 (final, rows[drop]['chapter'], rows[drop]['summary'], keep))
    retitle(conn, keep, rows[drop]['name'], final)
    retitle(conn, keep, rows[keep]['name'], final)
    if final != rows[keep]['name']:
        rename_in_lessons(conn, keep, final)
    merge_in_drafts(conn, course_id, drop, keep, final)
    # Pairs still waiting that name the dropped point now name the kept one; one that became a point and
    # itself, or the same two points as an earlier pair, is settled.
    conn.execute('''UPDATE knowledge_duplicates SET point_id=%s WHERE course_id=%s AND status='pending' AND point_id=%s''',
                 (keep, course_id, drop))
    conn.execute('''UPDATE knowledge_duplicates SET other_id=%s WHERE course_id=%s AND status='pending' AND other_id=%s''',
                 (keep, course_id, drop))
    conn.execute('''DELETE FROM knowledge_duplicates d WHERE d.course_id=%s AND d.status='pending' AND (d.point_id=d.other_id
        OR EXISTS (SELECT 1 FROM knowledge_duplicates e WHERE e.course_id=d.course_id AND e.status='pending' AND e.id<d.id
        AND least(e.point_id,e.other_id)=least(d.point_id,d.other_id)
        AND greatest(e.point_id,e.other_id)=greatest(d.point_id,d.other_id)))''', (course_id,))
    renumber(conn, course_id)


def resolve(conn, course_id, decisions):
    """decisions: [{'id', 'action': 'merge' | 'dismiss', 'keep': 'other' (default) | 'point'}], applied in
    order. A pair whose point was merged earlier in the same request follows it to where it went."""
    if not isinstance(decisions, list) or not decisions or not all(isinstance(d, dict) for d in decisions):
        raise KnowledgeError('请选择要处理的疑似重复。')
    conn.execute('LOCK TABLE knowledge_points IN EXCLUSIVE MODE')
    pairs = {r['id']: r for r in conn.execute('''SELECT id,point_id,other_id FROM knowledge_duplicates
        WHERE course_id=%s AND status='pending' FOR UPDATE''', (course_id,))}
    names = {r['id']: r['name'] for r in conn.execute('SELECT id,name FROM knowledge_points WHERE course_id=%s', (course_id,))}
    moved, merged, kept_apart, skipped = {}, 0, 0, 0
    follow = lambda kid: follow(moved[kid]) if kid in moved else kid
    for decision in decisions:
        action, keep_name = decision.get('action'), decision.get('keep', 'other')
        if action not in ('merge', 'dismiss') or keep_name not in ('other', 'point'):
            raise KnowledgeError('处理方式无效。')
        pair = pairs.pop(decision.get('id'), None)
        if pair is None:
            skipped += 1
            continue
        point, other = follow(pair['point_id']), follow(pair['other_id'])
        if point not in names or other not in names:
            skipped += 1
            continue
        if action == 'dismiss':
            conn.execute('''UPDATE knowledge_duplicates SET status='dismissed',decided_at=now(),point_name=%s,other_name=%s
                WHERE id=%s''', (names[point], names[other], pair['id']))
            kept_apart += 1
            continue
        conn.execute("UPDATE knowledge_duplicates SET status='merged',decided_at=now() WHERE id=%s", (pair['id'],))
        if point != other:
            merge_point(conn, course_id, point, other, names[point] if keep_name == 'point' else None)
            names[other] = names[point] if keep_name == 'point' else names[other]
            del names[point]
            moved[point] = other
        merged += 1
    return {'merged': merged, 'dismissed': kept_apart, 'skipped': skipped}


def register_duplicates(app, db, checks):
    """checks() -> the DuplicateChecks queue."""

    def course_or_404(conn, course_id):
        if not conn.execute('SELECT 1 FROM courses WHERE id=%s', (course_id,)).fetchone():
            raise KnowledgeError('课程不存在，请刷新后重试。', 404)

    @app.get('/api/courses/<int:course_id>/knowledge/duplicates')
    def duplicate_pairs(course_id):
        with db() as conn:
            course_or_404(conn, course_id)
            return jsonify(**summary(conn, course_id), pairs=pending_pairs(conn, course_id), check=latest_check(conn, course_id))

    @app.post('/api/courses/<int:course_id>/knowledge/duplicates')
    def resolve_duplicates(course_id):
        data = request.get_json(silent=True)
        with db() as conn:
            course_or_404(conn, course_id)
            result = resolve(conn, course_id, data.get('decisions') if isinstance(data, dict) else None)
        return jsonify(result)

    @app.post('/api/knowledge/checks/<int:check_id>/retry')
    def retry_check(check_id):
        with db() as conn:
            row = conn.execute("UPDATE knowledge_checks SET status='queued',error='',updated_at=now() WHERE id=%s "
                               "AND status='failed' RETURNING id", (check_id,)).fetchone()
        if row is None:
            raise KnowledgeError('这次去重检查已完成或不存在。', 409)
        checks().submit(check_id)
        return jsonify(id=check_id, status='queued'), 202
