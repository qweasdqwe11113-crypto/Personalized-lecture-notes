"""One process, a few workers, bounded queue; saved input freezes at submission."""
from collections import deque
from threading import Condition, Thread
from uuid import uuid4

from lecture.prompts import PreparedRequest
from llm.qwen import ModelError, StopSignal
from lecture.runs import DESIGN_FOLLOW_UP, create_run, fail_run, run_detail


class JobError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class JobQueue:
    def __init__(self, db, execute, capacity=4, workers=1, bulk_capacity=80):
        self.db, self.execute, self.capacity = db, execute, capacity
        self.workers, self.bulk_capacity = max(1, workers), max(capacity, bulk_capacity)
        self.pending, self.active_signals = deque(), {}
        self.condition = Condition()
        self.threads = []
        self.stopping = False

    @property
    def active(self):
        return bool(self.active_signals)

    def stop_signal(self, job_id):
        with self.condition:
            return self.active_signals.get(job_id)

    def recover(self):
        """Called once before starting a new server; never replay old requests."""
        with self.db() as conn:
            rows = conn.execute("SELECT id,run_id FROM generation_jobs WHERE status IN ('queued','running') FOR UPDATE").fetchall()
            for row in rows:
                run = run_detail(conn, row['run_id'])
                status = 'succeeded' if run['status'] == 'succeeded' else 'interrupted'
                if run['status'] == 'running':
                    fail_run(conn, run['id'], ModelError('process_interrupted', '知页在生成过程中重启，任务已中断，请重试。', 'process'), 0)
                conn.execute('UPDATE generation_jobs SET status=%s,finished_at=now() WHERE id=%s', (status, row['id']))

    def submit(self, sid, topic, goal, context, prepared, parent=None, bulk=False):
        """Interactive submissions keep the small bound; a class batch may queue further."""
        with self.condition:
            if self.stopping:
                raise JobError('服务正在停止，请稍后重试。', 503)
            waiting = len(self.pending) + len(self.active_signals)
            if waiting >= (self.bulk_capacity if bulk else self.capacity):
                raise JobError(f'本地队列已满（最多 {self.bulk_capacity if bulk else self.capacity} 个任务），请等待后再提交。', 429)
            job_id = uuid4().hex
            with self.db() as conn:
                run_id = create_run(conn, sid, topic, goal, context, prepared)
                conn.execute("INSERT INTO generation_jobs (id,run_id,parent_run_id,status) VALUES (%s,%s,%s,'queued')", (job_id, run_id, parent))
            self.pending.append((job_id, run_id, sid, topic, goal, context, prepared))
            while len(self.threads) < self.workers:
                thread = Thread(target=self._work, daemon=True, name=f'lecture-worker-{len(self.threads) + 1}')
                self.threads.append(thread)
                thread.start()
            self.condition.notify_all()
        return self.detail(job_id)

    def retry(self, run_id, bulk=False):
        with self.db() as conn:
            run = run_detail(conn, run_id)
        if not run:
            raise JobError('生成记录不存在。', 404)
        if run['status'] != 'failed':
            raise JobError('只能重试已失败记录。', 409)
        if not run['integrity_valid'] or not run['request_payload']:
            raise JobError('原始输入已被改动，无法按原输入重试。', 409)
        prepared = PreparedRequest(run['request_body'], run['request_sha256'], run['prompt_version'], run['input_version'])
        return self.submit(run['student_id'], run['topic_key'], run['goal'], run['context'], prepared, parent=run_id, bulk=bulk)

    def cancel(self, job_id):
        with self.condition:
            with self.db() as conn:
                row = conn.execute('''SELECT j.*, NOT (r.context ?| ARRAY['section_edit', 'ppt_export']) AS is_lecture,
                    COALESCE(EXTRACT(EPOCH FROM now() - j.started_at), 0)::float AS elapsed
                    FROM generation_jobs j JOIN generation_runs r ON r.id=j.run_id
                    WHERE j.id=%s FOR UPDATE OF j''', (job_id,)).fetchone()
                if not row:
                    raise JobError('任务不存在。',404)
                if row['status'] == 'cancelled':
                    return {'id':job_id,'status':'cancelled'}
                if row['status'] == 'queued':
                    message = '教师已取消排队任务，未调用模型。'
                elif row['status'] == 'running' and row['is_lecture']:
                    message = '已停止生成，未保存讲义。'
                else:
                    raise JobError('当前任务无法停止，可能已结束。', 409)
                fail_run(conn, row['run_id'], ModelError('cancelled', message, 'queue'), round(row['elapsed'], 2))
                conn.execute("UPDATE generation_jobs SET status='cancelled',finished_at=now() WHERE id=%s", (job_id,))
            signal = self.active_signals.get(job_id)
            if signal:
                signal.cancel()
            self.pending = deque(item for item in self.pending if item[0] != job_id)
            self.condition.notify_all()
        return self.detail(job_id)

    def detail(self, job_id):
        with self.db() as conn:
            row = conn.execute(f'''SELECT j.*,r.lecture_id,r.error_message,r.error_code,r.usage,
                r.elapsed_seconds,r.topic,r.student_id,r.class_id,r.context ? 'section_edit' AS section_rewrite,
                r.context ? 'ppt_export' AS ppt_generation,
                COALESCE((r.context->'designed'->>'stop')::boolean,false) AS design_review,{DESIGN_FOLLOW_UP},
                r.response_metadata->'saved_revision' AS saved_revision FROM generation_jobs j
                JOIN generation_runs r ON r.id=j.run_id WHERE j.id=%s''', (job_id,)).fetchone()
            if not row:
                raise JobError('任务不存在。', 404)
            row['queue_position'] = conn.execute("SELECT count(*) AS n FROM generation_jobs WHERE status='queued' AND created_at<=%s", (row['created_at'],)).fetchone()['n'] if row['status'] == 'queued' else 0
        with self.condition:
            owned = job_id in self.active_signals or any(item[0] == job_id for item in self.pending)
        row['confirmation_pending'] = row['status'] in ('queued', 'running') and not owned
        return row

    def recent(self, active_only=False):
        where = "WHERE j.status IN ('queued', 'running')" if active_only else ''
        limit = '' if active_only else 'LIMIT 12'
        with self.db() as conn:
            return conn.execute(f'''SELECT j.*,r.lecture_id,r.error_message,r.topic,COALESCE(s.name,c.name||'（全班）') AS name,
                r.context ? 'section_edit' AS section_rewrite,r.context ? 'ppt_export' AS ppt_generation,
                COALESCE((r.context->'designed'->>'stop')::boolean,false) AS design_review,{DESIGN_FOLLOW_UP}
                FROM generation_jobs j JOIN generation_runs r ON r.id=j.run_id
                LEFT JOIN students s ON s.id=r.student_id LEFT JOIN classes c ON c.id=r.class_id
                {where}
                ORDER BY j.created_at DESC {limit}''').fetchall()

    def _work(self):
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.pending or self.stopping)
                if self.stopping and not self.pending:
                    return
                item = self.pending.popleft()
                self.active_signals[item[0]] = StopSignal()
            try:
                self.execute(*item)
            except Exception:
                # Attempt a safe terminal state without logging raw credentials.
                try:
                    with self.db() as conn:
                        job = conn.execute('SELECT status FROM generation_jobs WHERE id=%s FOR UPDATE', (item[0],)).fetchone()
                        if not job or job['status'] not in ('queued', 'running'):
                            continue
                        run = run_detail(conn, item[1])
                        status = 'succeeded' if run['status'] == 'succeeded' else 'failed'
                        if run['status'] == 'running':
                            fail_run(conn, run['id'], ModelError('worker_error', '任务处理出错，请重试；仍失败时请重启知页。', 'process'), 0)
                        conn.execute('UPDATE generation_jobs SET status=%s,finished_at=now() WHERE id=%s', (status, item[0]))
                except Exception:
                    pass  # Missing final confirmation remains visible, recovered on restart.
            finally:
                with self.condition:
                    self.active_signals.pop(item[0], None)
                    self.condition.notify_all()

    def wait_idle(self, timeout=5):
        with self.condition:
            return self.condition.wait_for(lambda: not self.active_signals and not self.pending, timeout)

    def close(self):
        with self.condition:
            self.stopping = True
            self.condition.notify_all()
        for thread in self.threads:
            thread.join(timeout=5)
