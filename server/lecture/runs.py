"""Generation trace persistence; successful trace and lecture commit together."""
import hashlib
import json

from psycopg.types.json import Jsonb


def target_class(context):
    """Class lectures and everything derived from them (sections, slides) carry their class."""
    return (context.get('class_target') or {}).get('id')


def create_run(conn, student_id, topic_key, goal, context, prepared):
    return conn.execute('''INSERT INTO generation_runs
        (student_id,class_id,topic_key,topic,goal,context,prompt_version,input_version,request_body,request_sha256,retrieval)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id''',
        (student_id, target_class(context), topic_key, context['topic']['title'], goal, Jsonb(context),
         prepared.prompt_version, prepared.input_version, prepared.body, prepared.sha256,
         Jsonb(context.get('retrieval', {})))).fetchone()['id']


def mark_attempt(conn, run_id):
    row = conn.execute('''UPDATE generation_runs SET attempted_at=now()
        WHERE id=%s AND status='running' AND attempted_at IS NULL RETURNING id''', (run_id,)).fetchone()
    if not row:
        raise RuntimeError('Generation run is no longer available for dispatch.')


def fail_run(conn, run_id, error, elapsed, check=None):
    output = error.partial
    updated = conn.execute('''UPDATE generation_runs SET status='failed',finished_at=now(),elapsed_seconds=%s,
        content=%s,usage=%s,response_metadata=%s,citation_check=%s,
        error_stage=%s,error_code=%s,error_message=%s WHERE id=%s AND status='running' RETURNING id''',
        (elapsed, output.content, Jsonb(output.usage), Jsonb(output.metadata), Jsonb(check or {}),
         error.stage, error.code, str(error), run_id)).fetchone()
    if not updated:
        raise RuntimeError('Generation failure could not be finalized.')


def save_success(conn, run_id, student_id, goal, context, prepared, output, elapsed, check):
    model = json.loads(prepared.body)['model']
    lecture = conn.execute('''INSERT INTO lectures
        (student_id,class_id,topic,goal,context,content,model,elapsed_seconds,usage,citation_check)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,created_at''',
        (student_id, target_class(context), context['topic']['title'], goal, Jsonb(context), output.content, model,
         elapsed, Jsonb(output.usage), Jsonb(check))).fetchone()
    updated = conn.execute('''UPDATE generation_runs SET status='succeeded',finished_at=now(),
        elapsed_seconds=%s,content=%s,usage=%s,response_metadata=%s,citation_check=%s,lecture_id=%s
        WHERE id=%s AND status='running' RETURNING id''',
        (elapsed, output.content, Jsonb(output.usage), Jsonb(output.metadata), Jsonb(check),
         lecture['id'], run_id)).fetchone()
    if not updated:
        raise RuntimeError('Generation run cannot be completed twice.')
    return lecture


def save_candidate(conn, run_id, output, elapsed):
    """A finished run that is not a lecture: a lesson design waiting for the teacher."""
    updated = conn.execute('''UPDATE generation_runs SET status='succeeded',finished_at=now(),
        elapsed_seconds=%s,content=%s,usage=%s,response_metadata=%s WHERE id=%s AND status='running' RETURNING id''',
        (elapsed, output.content, Jsonb(output.usage), Jsonb(output.metadata), run_id)).fetchone()
    if not updated:
        raise RuntimeError('Generation run cannot be completed twice.')


def _follow_up(design):
    """What came of a lesson design: the job writing its lecture ('confirmed') or the job redoing it on the
    teacher's request ('revised'). A retry keeps the frozen context, so it still points at the same design;
    a failed or cancelled job leaves the design open. `design` is the SQL expression of the design run's id."""
    return f'''SELECT j.id AS job_id,j.status,f.id AS run_id,f.lecture_id,
        CASE WHEN f.context->'designed'->'feedback'->>'source_run_id'=({design})::text THEN 'revised' ELSE 'confirmed' END AS kind
        FROM generation_runs f JOIN generation_jobs j ON j.run_id=f.id
        WHERE j.status IN ('queued','running','succeeded') AND ({design})::text IN
        (f.context->'designed'->'confirmed'->>'source_run_id',f.context->'designed'->'feedback'->>'source_run_id')
        ORDER BY j.created_at DESC LIMIT 1'''


# For the job and run lists: 'confirmed', 'revised' or null, read next to design_review.
DESIGN_FOLLOW_UP = f"(SELECT kind FROM ({_follow_up('r.id')}) follow) AS design_follow_up"


def design_follow_up(conn, run_id):
    return conn.execute(_follow_up('%s'), (run_id, run_id)).fetchone()


def pending_designs(conn, limit=20):
    """Designs nobody has confirmed or redone yet, newest first. A lecture saved later for the same lesson and the
    same student or class means the teacher went on without this design, so it no longer waits."""
    return conn.execute(f'''SELECT r.id,r.topic_key,r.topic,r.finished_at,COALESCE(s.name,c.name||'（全班）') AS name
        FROM generation_runs r LEFT JOIN students s ON s.id=r.student_id LEFT JOIN classes c ON c.id=r.class_id
        WHERE r.status='succeeded' AND r.response_metadata->>'operation'='lesson_design'
        AND NOT EXISTS ({_follow_up('r.id')})
        AND NOT EXISTS (SELECT 1 FROM generation_runs g WHERE g.lecture_id IS NOT NULL AND g.id>r.id
            AND g.topic_key=r.topic_key AND g.student_id IS NOT DISTINCT FROM r.student_id
            AND g.class_id IS NOT DISTINCT FROM r.class_id)
        ORDER BY r.id DESC LIMIT %s''', (limit,)).fetchall()


def recent_runs(conn):
    return conn.execute(f'''SELECT r.id,r.status,r.topic,r.created_at,r.finished_at,r.elapsed_seconds,
        r.lecture_id,r.prompt_version,r.error_code,r.error_message,COALESCE(s.name,c.name||'（全班）') AS name,
        r.context ? 'section_edit' AS section_rewrite,r.context ? 'ppt_export' AS ppt_generation,
        COALESCE((r.context->'designed'->>'stop')::boolean,false) AS design_review,{DESIGN_FOLLOW_UP} FROM generation_runs r
        LEFT JOIN students s ON s.id=r.student_id LEFT JOIN classes c ON c.id=r.class_id
        ORDER BY r.id DESC LIMIT 10''').fetchall()


def interrupted_runs(conn, limit=60):
    """Runs a restart cut off (jobs.JobQueue.recover) that nobody has sent again yet, oldest first."""
    return conn.execute('''SELECT r.id FROM generation_runs r WHERE r.status='failed' AND r.error_code='process_interrupted'
        AND NOT EXISTS (SELECT 1 FROM generation_jobs j WHERE j.parent_run_id=r.id) ORDER BY r.id LIMIT %s''',
                        (limit,)).fetchall()


def recent_costs(conn, mode, limit=10):
    """Tokens and seconds of the latest complete lessons written the same way and straight through (a lesson
    written from a confirmed design had its design paid for by an earlier run), newest first."""
    return conn.execute('''SELECT (usage->>'total_tokens')::float AS tokens, elapsed_seconds::float AS seconds
        FROM generation_runs WHERE status='succeeded' AND lecture_id IS NOT NULL
        AND COALESCE(context->>'generation_mode','single')=%s AND jsonb_typeof(usage->'total_tokens')='number'
        AND elapsed_seconds IS NOT NULL AND NOT context ? 'section_edit' AND NOT context ? 'ppt_export'
        AND COALESCE(context->'designed'->>'confirmed','')='' ORDER BY id DESC LIMIT %s''', (mode, limit)).fetchall()


def run_detail(conn, run_id):
    row = conn.execute('SELECT * FROM generation_runs WHERE id=%s', (run_id,)).fetchone()
    if not row:
        return None
    row['integrity_valid'] = hashlib.sha256(row['request_body'].encode('utf-8')).hexdigest() == row['request_sha256']
    try:
        payload = json.loads(row['request_body'])
        row['request_payload'] = payload if isinstance(payload, dict) else None
    except (json.JSONDecodeError, TypeError):
        row['request_payload'] = None
    return row
