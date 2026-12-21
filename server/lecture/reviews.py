"""Lecture versions and teacher review. All writes lock a lecture and check its event revision."""
import difflib
import hashlib

from psycopg.types.json import Jsonb
from lecture import ai_evaluation
from lecture.quality import REVIEW_ITEMS, check_output

CATEGORIES = {'math','terminology','citation_support','scope','structure','other'}
SUPPORT = {'unreviewed','supported','unsupported','unclear'}
STATUS_LABELS = {'draft':'草稿', 'needs_revision':'待修订', 'reviewed':'教师已复核'}
EVALUATION_USABILITY = ('ready', 'minor', 'major', 'unusable')


class ReviewError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def text_field(data, name, maximum):
    value = data.get(name)
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ReviewError(f'{name} 内容缺失或超出长度限制。')
    return value.strip()


def lecture_row(conn, lecture_id, lock=False):
    row = conn.execute('SELECT * FROM lectures WHERE id=%s' + (' FOR UPDATE' if lock else ''),
                       (lecture_id,)).fetchone()
    if not row:
        raise ReviewError('讲义不存在。', 404)
    return row


def version_row(conn, lecture, number):
    if type(number) is not int or number < 0:
        raise ReviewError('请选择有效的原稿或修订版本。')
    if number == 0:
        return {'revision_number':0, 'content':lecture['content'], 'status':'unreviewed'}
    row = conn.execute('SELECT * FROM lecture_revisions WHERE lecture_id=%s AND revision_number=%s',
                       (lecture['id'], number)).fetchone()
    if not row:
        raise ReviewError('修订版本不存在。', 404)
    return row


def check_event(lecture, data):
    if not isinstance(data, dict):
        raise ReviewError('提交的内容格式有误，请刷新页面后重试。')
    if type(data.get('expected_revision')) is not int:
        raise ReviewError('缺少审核记录版本，请重新读取。')
    if lecture['review_revision'] != data['expected_revision']:
        raise ReviewError('这份讲义在别处有了新的保存。本次未保存，请重新读取后再试。', 409)
    if data.get('confirmed') is not True:
        raise ReviewError('请确认本次问题或修订记录。')


def locate(content, excerpt):
    offset = content.find(excerpt)
    if offset < 0:
        raise ReviewError('问题原文未出现在所选的已保存版本中，请复制该版本的准确片段。')
    if content.find(excerpt, offset + 1) >= 0:
        raise ReviewError('问题片段出现多次，请包含更多上下文以准确定位。')
    start = content.count('\n', 0, offset) + 1
    return start, start + excerpt.count('\n')


def insert_issue(conn, lecture, version, data, source='teacher', external_key=None):
    category = data.get('category')
    if not isinstance(category, str) or category not in CATEGORIES:
        raise ReviewError('请选择有效的问题类型。')
    excerpt = text_field(data, 'excerpt', 1200)
    detail = text_field(data, 'detail', 1500)
    recorder = text_field(data, 'recorder', 80)
    start, end = locate(version['content'], excerpt)
    material_id, support = data.get('material_id'), data.get('support', 'not_applicable')
    visual_id = data.get('visual_citation_id')
    if category == 'citation_support':
        available = {m['id'] for m in lecture['context']['materials']}
        visuals = {v['citation_id'] for v in lecture['context'].get('visual_evidence', [])}
        if visual_id is not None:
            if not isinstance(visual_id, str) or visual_id not in visuals or material_id is not None:
                raise ReviewError('请选择这份讲义快照中的图片解析编号。')
        elif type(material_id) is not int or material_id not in available:
            raise ReviewError('请选择这份讲义材料快照中的来源编号。')
        if not isinstance(support, str) or support not in SUPPORT:
            raise ReviewError('请选择引用支持判断。')
    elif material_id is not None or visual_id is not None or support != 'not_applicable':
        raise ReviewError('非引用问题不填写材料编号或引用支持判断。')
    result = conn.execute('''INSERT INTO lecture_issues
        (lecture_id,target_revision,category,excerpt,start_line,end_line,content_sha256,
         detail,material_id,support,source,recorder,external_key,visual_citation_id)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
        (lecture['id'], version['revision_number'], category, excerpt, start, end,
         hashlib.sha256(version['content'].encode()).hexdigest(), detail, material_id,
         support, source, recorder, external_key, visual_id)).fetchone()
    conn.execute('UPDATE lectures SET review_revision=review_revision+1 WHERE id=%s', (lecture['id'],))
    return result['id']


def add_issue(conn, lecture_id, data):
    lecture = lecture_row(conn, lecture_id, True)
    check_event(lecture, data)
    version = version_row(conn, lecture, data.get('target_revision'))
    return insert_issue(conn, lecture, version, data)


def change_report(before, after):
    old, new = before.splitlines(), after.splitlines()
    changes = []
    for tag, i, j, a, b in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag != 'equal':
            changes.append({'operation':tag, 'before_start':i+1, 'after_start':a+1,
                            'before':old[i:j], 'after':new[a:b]})
    return {'changed_blocks':changes, 'removed_lines':sum(len(c['before']) for c in changes),
            'added_lines':sum(len(c['after']) for c in changes)}


def save_revision(conn, lecture_id, data, *, preserve_whitespace=False, reason=''):
    """Store a new version. Saving an edit makes a draft; marking a version as reviewed may leave out
    the content, which keeps that version's text exactly. The teacher is asked for nothing else: the
    recorder, timing and checklist columns stay in the table for records made by earlier releases."""
    lecture = lecture_row(conn, lecture_id, True)
    check_event(lecture, data)
    base = version_row(conn, lecture, data.get('base_revision'))
    status = data.get('status', 'draft')
    if status not in ('draft', 'reviewed'):
        raise ReviewError('请选择保存草稿或完成复核。')
    if status == 'reviewed' and data.get('content') is None:
        content = base['content']
    else:
        content = text_field(data, 'content', 16000)
        if preserve_whitespace:
            content = data['content']
    report = check_output(content, lecture['context'], lecture['goal'])
    if status == 'reviewed' and report['invalid_source_ids']:
        raise ReviewError(f'正文引用了不存在的材料编号 {"、".join(report["invalid_source_ids"])}，改正后才能完成复核。')
    # Incremental version number is serialized by the lecture row lock.
    number = conn.execute('SELECT COALESCE(max(revision_number),0)+1 AS n FROM lecture_revisions WHERE lecture_id=%s', (lecture_id,)).fetchone()['n']
    row = conn.execute('''INSERT INTO lecture_revisions
        (lecture_id,revision_number,base_revision,content,status,recorder,reason,review_seconds,
         checklist,resolutions,changes,quality_report)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,revision_number''',
        (lecture_id, number, base['revision_number'], content, status, '', reason[:1500], 0,
         Jsonb({}), Jsonb(base.get('resolutions') or []), Jsonb(change_report(base['content'], content)),
         Jsonb(report))).fetchone()
    # The new version starts with the items already ticked on the one it came from.
    ticks = dict(lecture.get('review_ticks') or {})
    if ticks.get(str(base['revision_number'])):
        ticks[str(number)] = ticks[str(base['revision_number'])]
    conn.execute('UPDATE lectures SET review_revision=review_revision+1, review_ticks=%s WHERE id=%s', (Jsonb(ticks), lecture_id))
    return row


def tick_item(conn, lecture_id, data):
    """Tick or untick one review item of one version. Returns every version's ticks."""
    if not isinstance(data, dict):
        raise ReviewError('提交的内容格式有误，请刷新页面后重试。')
    code, checked = data.get('code'), data.get('checked')
    codes = list(REVIEW_ITEMS) if code == '*' else [code]
    if not all(isinstance(c, str) and c in REVIEW_ITEMS for c in codes) or type(checked) is not bool:
        raise ReviewError('请选择有效的复核项。')
    lecture = lecture_row(conn, lecture_id, True)
    version = version_row(conn, lecture, data.get('revision'))
    ticks = dict(lecture.get('review_ticks') or {})
    key = str(version['revision_number'])
    items = {c for c in ticks.get(key, []) if c in REVIEW_ITEMS}
    items = items | set(codes) if checked else items - set(codes)
    ticks[key] = [c for c in REVIEW_ITEMS if c in items]
    if not ticks[key]:
        del ticks[key]
    conn.execute('UPDATE lectures SET review_ticks=%s WHERE id=%s', (Jsonb(ticks), lecture_id))
    return ticks


def save_evaluation(conn, lecture_id, data):
    if not isinstance(data, dict) or data.get('usability') not in EVALUATION_USABILITY:
        raise ReviewError('请选择模型原稿的课堂可用性。')
    notes = {}
    for key, label in (('issues', '关键问题'), ('adaptation', '学情适配')):
        value = data.get(key, '')
        if not isinstance(value, str) or len(value) > 2000:
            raise ReviewError(f'{label}最多填写 2000 字。')
        notes[key] = value.strip()
    minutes = data.get('editing_minutes')
    if minutes is not None and (type(minutes) is not int or not 0 <= minutes <= 1440):
        raise ReviewError('修改用时须为 0–1440 之间的整数分钟。')
    lecture = lecture_row(conn, lecture_id, True)
    revised = data.get('revised_version')
    if revised is not None:
        if type(revised) is not int or revised < 1:
            raise ReviewError('请选择有效的修订版。')
        version_row(conn, lecture, revised)
    current = conn.execute('SELECT updated_at FROM lecture_evaluations WHERE lecture_id=%s', (lecture_id,)).fetchone()
    expected = current['updated_at'].isoformat() if current else None
    if data.get('expected_updated_at') != expected:
        raise ReviewError('这份评测已在别处修改，请重新打开讲义后再保存。', 409)
    return conn.execute('''INSERT INTO lecture_evaluations
        (lecture_id,revised_version,usability,issues,adaptation,editing_minutes)
        VALUES (%s,%s,%s,%s,%s,%s)
        ON CONFLICT (lecture_id) DO UPDATE SET revised_version=EXCLUDED.revised_version,
          usability=EXCLUDED.usability,issues=EXCLUDED.issues,adaptation=EXCLUDED.adaptation,
          editing_minutes=EXCLUDED.editing_minutes,updated_at=clock_timestamp()
        RETURNING *''', (lecture_id, revised, data['usability'], notes['issues'], notes['adaptation'], minutes)).fetchone()


def evaluation_export(conn):
    return conn.execute('''SELECT e.*, l.topic, l.model, l.elapsed_seconds::float AS generation_seconds,
        l.context->>'personalization_mode' AS personalization_mode,
        l.context->>'generation_mode' AS generation_mode, 0 AS original_version
        FROM lecture_evaluations e JOIN lectures l ON l.id=e.lecture_id ORDER BY e.lecture_id''').fetchall()


def evaluation_record(row):
    return {**row, 'updated_at': row['updated_at'].isoformat()} if row else None


def review_bundle(conn, lecture_id):
    lecture = lecture_row(conn, lecture_id)
    revisions = conn.execute('SELECT * FROM lecture_revisions WHERE lecture_id=%s ORDER BY revision_number DESC', (lecture_id,)).fetchall()
    issues = conn.execute('SELECT * FROM lecture_issues WHERE lecture_id=%s ORDER BY id', (lecture_id,)).fetchall()
    latest = revisions[0] if revisions else None
    resolved = {r['issue_id'] for r in latest['resolutions']} if latest else set()
    for issue in issues:
        issue['latest_resolution'] = next((r['note'] for r in latest['resolutions'] if r['issue_id'] == issue['id']), None) if latest else None
    evaluation = conn.execute('SELECT * FROM lecture_evaluations WHERE lecture_id=%s', (lecture_id,)).fetchone()
    return {'lecture_id':lecture_id, 'expected_revision':lecture['review_revision'], 'evaluation':evaluation_record(evaluation),
            'ai_evaluation':evaluation_record(ai_evaluation.read(conn, lecture_id)),
            'original':version_row(conn, lecture, 0), 'revisions':revisions, 'issues':issues,
            'review_items':REVIEW_ITEMS, 'ticks':lecture.get('review_ticks') or {}, 'pending_issue_ids':[i['id'] for i in issues if i['id'] not in resolved]}
