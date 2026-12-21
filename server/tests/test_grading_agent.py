"""The 阅卷复查 Agent: which questions it takes, its tools, and the grading records it leaves; scripted models only."""
from contextlib import closing
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Lock
import time
import unittest
from unittest.mock import patch

from flask import Flask
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agents import grading as agent  # noqa: E402
from deletion import delete_grading, forget_grading_student  # noqa: E402
from llm.qwen import ModelError, ModelResult  # noqa: E402
from quiz import grading  # noqa: E402

NAME = '许嘉禾'


def question(number, **change):
    base = dict(number=str(number), stem=f'第{number}题题干', student_answer='3', reference_answer='3', basis='provided',
                max_score=10, score=10, status='graded', feedback='正确。')
    return {**base, **change}


def first_pass():
    return {'questions': [question(1, student_answer='6', reference_answer='5', score=0, feedback='加法计算错误，2+3=5。'),
                          question(2, student_answer='【无法确认】', reference_answer='x=3', basis='inferred', score=None,
                                   status='needs_review', feedback='作答无法识读，请核对原卷。')]}


def call(name, arguments, ident=None):
    return {'id': ident or f'call-{name}', 'type': 'function',
            'function': {'name': name, 'arguments': json.dumps(arguments, ensure_ascii=False)}}


def triage_request(body):
    return any(tool['function']['name'] == 'pick_questions' for tool in body.get('tools', []))


class Model:
    """The first pass answers with first_pass(); the whole-paper read takes the next reply of triage (none
    left: it adds nothing); each question's agent step takes the next scripted reply."""

    def __init__(self, *steps, grade=None):
        self.steps, self.grade, self.bodies, self.triage = list(steps), grade or first_pass(), [], []

    def __call__(self, prepared, attempt):
        assert sha256(prepared.body.encode('utf-8')).hexdigest() == prepared.sha256
        body = json.loads(prepared.body)
        self.bodies.append(body)
        attempt()
        if 'tools' not in body:
            return ModelResult(json.dumps(self.grade, ensure_ascii=False), {'total_tokens': 1000})
        if triage_request(body):
            reply = self.triage.pop(0) if self.triage else [call('pick_questions', {'questions': []})]
        else:
            reply = self.steps.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return ModelResult(reply, {'total_tokens': 100})
        return ModelResult('', {'total_tokens': 100}, tool_calls=reply)

    def agent_bodies(self):
        """The question loops' requests (not the whole-paper read's)."""
        return [b for b in self.bodies if 'tools' in b and not triage_request(b)]


class SelectionTests(unittest.TestCase):
    def test_the_program_picks_unsure_inferred_partial_and_miscalculated_questions(self):
        self.assertEqual(agent.reasons(question(1)), [])
        self.assertEqual(agent.reasons(question(1, score=0)), [])
        self.assertIn('第一遍未能评分（识读不清、无法对应或答案冲突）', agent.reasons(question(1, status='needs_review', score=None)))
        self.assertIn('没有参考答案，答案由模型推导', agent.reasons(question(1, basis='inferred')))
        self.assertEqual(agent.reasons(question(1, score=6)), ['得了部分分'])
        [found] = agent.reasons(question(1, student_answer='12×3=38，所以答案是 38', score=0))
        self.assertTrue(found.startswith('学生作答里的算式对不上'), found)

    def test_reference_sections_follow_question_numbers(self):
        quiz = ('## 第 1 题 · 计算\n\n2+3=?\n\n## 第 2 题 · 计算\n\n解方程\n\n## 参考答案与解析\n\n'
                '### 第 1 题\n参考答案：5\n\n### 第 2 题\n参考答案：x=3\n易错点：移项不变号\n### 第 12 题\n参考答案：7')
        section = agent.reference_section(quiz, '2')
        self.assertIn('x=3', section)
        self.assertIn('解方程', section)
        self.assertNotIn('7', section)
        self.assertNotIn('参考答案：5', section)
        plain = '1. 5\n1.5 是常见错误\n2、x=3\n12. 7\n（3）y=1'
        self.assertEqual(agent.reference_section(plain, '1'), '1. 5\n1.5 是常见错误')
        self.assertEqual(agent.reference_section(plain, '3'), '（3）y=1')
        self.assertEqual(agent.reference_section(plain, '9'), '')

    def test_reference_carries_rules_written_before_the_first_question(self):
        rules = '随堂检测 · 参考答案\n\n评分说明：前面出错后，后面按错误结果做对的步骤照常给分。\n\n'
        paper = agent.Paper(reference_kind='file', reference_text=rules + '第 1 题：x = 8\n第 2 题：x = -4')
        found = agent.reference_for(paper, '2')
        self.assertEqual(found['text'], '第 2 题：x = -4')
        self.assertIn('评分说明：前面出错后', found['general'])
        self.assertNotIn('general', agent.reference_for(agent.Paper(reference_kind='file', reference_text='1. 5\n2. 7'), '1'))
        self.assertEqual(agent.reference_general('只有一段说明，没有题号'), '')
        self.assertEqual(len(agent.reference_general('说' * 900 + '\n1. 5')), agent.GENERAL_LIMIT)


class Fixture(unittest.TestCase):
    ready = (True, '')

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.app = Flask(__name__)
        self.app.testing = True
        self.model = Model()
        self.history_calls = []
        hooks = agent.Hooks(ready=lambda: self.ready, student=self.student, history=self.history)
        self.recover = grading.register_grading(self.app, self.directory.name, lambda p, a: self.model(p, a), Lock(),
                                                quiz_reference=lambda identity: dict(self.reference), hooks=hooks)
        self.client = self.app.test_client()

    reference = dict(quiz_id='a' * 32, topic_key='linear', title='一元一次方程 · 练习题', lecture_id=7,
                     text='### 第 1 题\n参考答案：5\n\n### 第 2 题\n参考答案：x=3\n易错点：移项忘了变号',
                     questions=[dict(number='1', knowledge_id=1, knowledge_name='等式的加减性质'),
                                dict(number='2', knowledge_id=3, knowledge_name='两步方程与移项')])

    def student(self, student_id):
        return {'id': 7, 'name': NAME} if student_id == 7 else None

    def history(self, student_id, knowledge_id):
        self.history_calls.append((student_id, knowledge_id))
        return [dict(observed_on='2026-11-20', source='quiz', task='11-20 测验第 4 题',
                     performance=f'{NAME}移项忘了变号', state='partial')]

    def submit(self, paper=b'1. 2+3=? student:6\n2. x+2=5 student:unclear', filename='paper.txt', **fields):
        data = {'paper': (BytesIO(paper), filename), 'quiz_id': 'a' * 32, **fields}
        response = self.client.post('/api/grading', data=data)
        self.assertEqual(response.status_code, 202, response.json)
        return response.json['id']

    def wait(self, identity):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            row = self.client.get('/api/grading/' + identity).json
            if row['status'] in ('completed', 'failed'):
                time.sleep(.02)
                return row
            time.sleep(.01)
        self.fail('task did not complete')

    def stored(self, identity):
        with closing(sqlite3.connect(Path(self.directory.name) / '.runtime' / 'grading.sqlite3')) as conn:
            conn.row_factory = sqlite3.Row
            return dict(conn.execute('SELECT * FROM grading_jobs WHERE id=?', (identity,)).fetchone())


class GradingAgentTests(Fixture):
    def test_a_picked_question_is_checked_and_its_new_score_kept_beside_the_first_pass(self):
        self.model.steps = [[call('get_reference', {})],
                            [call('submit_grade', {'status': 'graded', 'score': 10, 'cause': '无', 'basis': 'provided',
                                                   'student_answer': 'x=3', 'reference_answer': 'x=3',
                                                   'feedback': '重新核对：作答为 x=3，正确。'})]]
        identity = self.submit()
        row = self.wait(identity)
        self.assertEqual(row['status'], 'completed', row)
        q1, q2 = row['result']['questions']
        self.assertEqual((q2['score'], q2['status'], q2['student_answer']), (10, 'graded', 'x=3'))
        self.assertEqual(q2['review'], dict(action='changed', from_score=None, from_status='needs_review', note=''))
        self.assertEqual(q1['review']['action'], 'first_pass')
        self.assertEqual((row['result']['score'], row['result']['pending']), (10, 0))
        # Only the unsure question went to the agent; the reference tool read that number's part.
        self.assertEqual([s['number'] for s in row['agent']['selected']], ['2'])
        [entry] = row['agent']['questions']
        self.assertEqual(entry['action'], 'changed')
        self.assertEqual(entry['agent']['status'], 'finished')
        self.assertEqual([t['tool'] for t in entry['agent']['trace']], ['get_reference', 'submit_grade'])
        tool_message = self.model.agent_bodies()[1]['messages'][3]
        self.assertIn('x=3', tool_message['content'])
        self.assertNotIn('参考答案：5', tool_message['content'])
        stored = self.stored(identity)
        self.assertEqual(json.loads(stored['first_pass'])['pending'], 1)
        self.assertEqual(stored['agent_version'], agent.VERSION)
        requests = json.loads(stored['agent_requests'])
        # The whole-paper read comes first; it added nothing here.
        self.assertEqual([r['number'] for r in requests], ['通读', '2', '2'])
        self.assertEqual((row['agent']['triage']['added'], row['agent']['triage']['agent']['status']), ([], 'finished'))
        for kept in requests:   # every step can be replayed byte for byte
            self.assertEqual(sha256(kept['body'].encode('utf-8')).hexdigest(), kept['sha256'])
        self.assertEqual([r['sha256'] for r in requests[1:]], entry['agent']['request_sha256'])
        self.assertNotIn('agent_requests', row)
        text = self.client.get(f'/api/grading/{identity}/download').get_data(as_text=True)
        self.assertIn('处理：已改分（原 待核对）', text)

    def test_with_the_agent_off_the_first_pass_is_the_result(self):
        self.ready = (False, '阅卷复查 Agent 已在设置里关闭。')
        row = self.wait(self.submit())
        self.assertEqual(len(self.model.bodies), 1)
        self.assertEqual(row['agent'], dict(version=agent.VERSION, ran=False, reason='阅卷复查 Agent 已在设置里关闭。'))
        self.assertNotIn('review', row['result']['questions'][1])
        self.assertEqual(row['result']['pending'], 1)
        self.assertIsNone(self.stored(row['id'])['agent_version'])

    def test_a_refused_grade_goes_back_to_the_model_and_its_fixed_version_is_kept(self):
        self.model.grade = {'questions': [question(1, score=6, feedback='第二步算错。')]}
        self.model.steps = [[call('submit_grade', {'status': 'graded', 'score': 11, 'cause': '计算错误', 'feedback': '…'})],
                            [call('submit_grade', {'status': 'graded', 'score': 6, 'cause': '无', 'feedback': '…'})],
                            [call('submit_grade', {'status': 'graded', 'score': 4, 'cause': '计算错误',
                                                   'cause_detail': '把 3×4 算成 7', 'feedback': '第二步乘法算错，扣 6 分。'})]]
        row = self.wait(self.submit())
        [q] = row['result']['questions']
        self.assertEqual((q['score'], q['cause'], q['cause_detail']), (4, '计算错误', '把 3×4 算成 7'))
        trace = row['agent']['questions'][0]['agent']['trace']
        self.assertEqual([t.get('error') for t in trace], ['refused', 'refused', None])
        self.assertIn('题目得分或参考答案无效', trace[0]['summary'])
        self.assertIn('没拿满分', trace[1]['detail'])
        drafts = self.client.get(f"/api/grading/{row['id']}/evidence-drafts").json
        self.assertIn('（计算错误：把 3×4 算成 7）', drafts['groups'][0]['performance'])

    def test_escalating_hands_the_question_to_the_teacher_without_a_score(self):
        self.model.grade = {'questions': [question(1, score=6)]}
        self.model.steps = [[call('escalate', {'reason': '两种解法得分标准不清楚'})]]
        row = self.wait(self.submit())
        [q] = row['result']['questions']
        self.assertEqual((q['score'], q['status'], q['review']['action']), (None, 'needs_review', 'escalated'))
        self.assertIn('交教师核对：两种解法得分标准不清楚', q['feedback'])
        self.assertEqual(row['result']['pending'], 1)

    def test_a_new_score_from_another_reading_goes_to_the_teacher_with_both_readings(self):
        self.model.grade = {'questions': [question(1, score=2, max_score=6, student_answer='是'),
                                          question(2, score=6, student_answer='x = 3')]}
        self.model.steps = [[call('submit_grade', {'status': 'graded', 'score': 6, 'cause': '无', 'feedback': '过程完整。',
                                                   'student_answer': '把 x = 3 代入：左边 7，右边 7，是解'})],
                            [call('submit_grade', {'status': 'graded', 'score': 10, 'cause': '无', 'feedback': '正确。',
                                                   'student_answer': '$x＝3$'})]]
        row = self.wait(self.submit())
        q1, q2 = row['result']['questions']
        self.assertEqual((q1['score'], q1['status'], q1['review']['action'], q1['student_answer']), (None, 'needs_review', 'escalated', '是'))
        self.assertIn('两次识读不一致：第一遍读作「是」，复查时读作「把 x = 3 代入：左边 7，右边 7，是解」', q1['feedback'])
        self.assertIn('建议 6 分（第一遍 2 分）', q1['feedback'])
        self.assertEqual(q1['review']['note'], '两次识读不一致，没有改分，请对照原卷核对。')
        self.assertTrue(q1['feedback'].startswith('两次识读不一致'), q1['feedback'])
        # The same answer written another way is not another reading.
        self.assertEqual((q2['score'], q2['review']['action']), (10, 'changed'))
        self.assertEqual(agent.plain_answer('$\\frac{1}{4}$ ， x \\times 2【空白】'), '1/4,x×2')

    def test_an_unfinished_check_keeps_the_first_pass_and_a_failed_model_stops_the_rest(self):
        self.model.grade = {'questions': [question(1, score=6), question(2, score=3), question(3, score=2)]}
        self.model.steps = ['我认为 6 分合理。', '确实是 6 分。',
                            ModelError('timeout', '模型服务超时。', 'model')]
        row = self.wait(self.submit())
        reviews = [q['review'] for q in row['result']['questions']]
        self.assertEqual([r['action'] for r in reviews], ['unfinished'] * 3)
        self.assertEqual([q['score'] for q in row['result']['questions']], [6, 3, 2])
        notes = [e['note'] for e in row['agent']['questions']]
        self.assertIn('模型未调用工具', notes[0])
        self.assertIn('模型服务超时', notes[1])
        self.assertEqual(notes[2], '模型调用失败，其余题沿用第一遍，请核对。')
        self.assertNotIn('agent', row['agent']['questions'][2])

    def test_the_whole_paper_has_a_step_budget(self):
        questions = [question(n, score=5) for n in range(1, 10)]
        steps = iter(range(1000))
        model = lambda prepared, attempt: ModelResult('', {'total_tokens': 10}, tool_calls=[
            call('recompute', {'expression': f'{next(steps)}+1'})])
        merged, record, requests = agent.check_paper(
            grading.parse_result(json.dumps({'questions': questions})), agent.Paper(reference_kind='none'),
            call_model=model, gate=Lock(), model='m', validate=grading.parse_result)
        self.assertEqual(record['steps'], agent.PAPER_STEPS)
        self.assertEqual(len(requests), agent.PAPER_STEPS)
        used = [len(e.get('agent', {}).get('request_sha256', [])) for e in record['questions']]
        # Each loop's last step offers only the finishing tools; the refused call earns one more step. The
        # whole-paper read (4 steps and that one) comes out of the same 40.
        self.assertEqual(len(record['triage']['agent']['request_sha256']), 5)
        self.assertIn('只复查自动检查挑出的题', record['triage']['note'])
        self.assertEqual(used, [7, 7, 7, 7, 7, 0, 0, 0, 0])
        self.assertIn('整份已用满 40 步', record['questions'][-1]['note'])
        self.assertEqual([q['score'] for q in merged['questions']], [5] * 9)

    def test_the_whole_paper_read_adds_what_the_rules_cannot_see(self):
        # Full marks for a wrong answer: no rule picks it; the read does, and its check takes the marks back.
        self.model.grade = {'questions': [question(1, student_answer='6', reference_answer='5', score=10, feedback='正确。'),
                                          question(2, score=6, feedback='第二步算错。')]}
        self.model.triage = [[call('get_reference', {'number': '1'})],
                             [call('pick_questions', {'questions': [{'number': '1', 'reason': '作答 6 与参考答案 5 不同，却给了满分'}]})]]
        self.model.steps = [[call('submit_grade', {'status': 'graded', 'score': 0, 'cause': '计算错误', 'cause_detail': '2+3 算成 6',
                                                   'feedback': '作答 6，应为 5，不得分。'})],
                            [call('submit_grade', {'status': 'graded', 'score': 6, 'cause': '计算错误', 'cause_detail': '第二步算错',
                                                   'feedback': '核对后维持 6 分。'})]]
        row = self.wait(self.submit())
        q1, q2 = row['result']['questions']
        self.assertEqual((q1['score'], q1['review']['action'], q2['review']['action']), (0, 'changed', 'confirmed'))
        selected = row['agent']['selected']
        self.assertEqual([(s['number'], s['by']) for s in selected], [('1', 'agent'), ('2', 'program')])
        self.assertEqual(selected[0]['reasons'], [agent.AGENT_PICK + '作答 6 与参考答案 5 不同，却给了满分'])
        triage = row['agent']['triage']
        self.assertEqual((triage['added'], [t['tool'] for t in triage['agent']['trace']]), (['1'], ['get_reference', 'pick_questions']))
        # The read sees every question and what the program already took; its reference tool reads one number.
        read = next(b for b in self.model.bodies if 'tools' in b and any(t['function']['name'] == 'pick_questions' for t in b['tools']))
        shown = json.loads(read['messages'][1]['content'])
        self.assertEqual(([q['number'] for q in shown['questions']], shown['already']), (['1', '2'], ['2']))
        self.assertEqual(row['agent']['steps'], 4)

    def test_what_the_read_hands_on_is_checked_before_it_is_kept(self):
        self.model.triage = [[call('pick_questions', {'questions': [{'number': '2', 'reason': '再看看'}]})],
                             [call('pick_questions', {'questions': [{'number': '9', 'reason': '看看'}]})],
                             [call('pick_questions', {'questions': [{'number': '1'}]})],
                             [call('pick_questions', {'questions': []})]]
        self.model.steps = [[call('escalate', {'reason': '仍看不清'})]]
        row = self.wait(self.submit())
        trace = row['agent']['triage']['agent']['trace']
        self.assertEqual([t.get('error') for t in trace], ['refused', 'refused', 'refused', None])
        self.assertIn('程序已经挑出', trace[0]['detail'])
        self.assertIn('没有第 9 题', trace[1]['detail'])
        self.assertIn('为什么要复查', trace[2]['detail'])
        self.assertEqual([s['number'] for s in row['agent']['selected']], ['2'])
        # More than EXTRA_PICKS is refused too.
        too_many = [{'number': str(n), 'reason': '看看'} for n in range(1, agent.EXTRA_PICKS + 2)]
        model = lambda prepared, attempt: ModelResult('', {'total_tokens': 10}, tool_calls=[
            call('pick_questions', {'questions': too_many})])
        outcome = agent.triage(grading.parse_result(json.dumps({'questions': [question(n) for n in range(1, 7)]})), set(),
                               agent.Paper(), call_model=model, gate=Lock(), model='m', steps=1)
        self.assertEqual((outcome.status, outcome.trace[0]['error']), ('limit', 'refused'))

    def test_a_paper_nothing_was_picked_on_is_still_read_once(self):
        self.model.grade = {'questions': [question(1), question(2)]}
        row = self.wait(self.submit())
        self.assertEqual((len(self.model.agent_bodies()), len(row['agent']['triage']['agent']['trace'])), (0, 1))
        self.assertEqual(row['agent']['selected'], [])
        self.assertEqual([q['review']['action'] for q in row['result']['questions']], ['first_pass', 'first_pass'])

    def test_a_failed_read_stops_the_rest_and_an_unfinished_one_leaves_the_programs_picks(self):
        self.model.grade = {'questions': [question(1, score=6)]}
        self.model.triage = [ModelError('timeout', '模型服务超时。', 'model')]
        row = self.wait(self.submit())
        self.assertEqual(row['result']['questions'][0]['review']['action'], 'unfinished')
        self.assertEqual(row['agent']['questions'][0]['note'], '模型调用失败，其余题沿用第一遍，请核对。')
        self.model.triage = ['先看看第 1 题。', '还是先看看。']
        self.model.steps = [[call('submit_grade', {'status': 'graded', 'score': 6, 'cause': '计算错误', 'cause_detail': '第二步算错',
                                                   'feedback': '维持 6 分。'})]]
        row = self.wait(self.submit())
        self.assertIn('只复查自动检查挑出的题', row['agent']['triage']['note'])
        self.assertEqual(row['agent']['questions'][0]['action'], 'confirmed')

    def test_rereading_crops_the_saved_page_and_deleting_the_record_removes_it(self):
        image = BytesIO()
        Image.new('RGB', (400, 600), 'white').save(image, format='PNG')
        self.model.grade = {'questions': [question(1, score=None, status='needs_review', feedback='看不清。')]}
        self.model.steps = [[call('reread_region', {'page': 3})],
                            [call('reread_region', {'page': 1, 'region': 'bottom'})],
                            [call('submit_grade', {'status': 'graded', 'score': 10, 'cause': '无', 'feedback': '放大后看清是 3。'})]]
        seen = []

        def analyse(image, prompt, max_tokens):
            seen.append((image, prompt))
            assert sha256(image['raw']).hexdigest() == image['normalized_sha256']
            return {'content': '第 1 题 学生作答：3', 'request_sha256': 'f' * 64}
        with patch('quiz.grading.analyse', analyse):
            identity = self.submit(paper=image.getvalue(), filename='photo.png')
            row = self.wait(identity)
        self.assertEqual(row['status'], 'completed', row)
        first_read, reread = seen
        self.assertIn('学生手写作答', first_read[1])
        self.assertIn('第 1 页的下部', reread[1])
        self.assertIn('第 1 题', reread[1])
        with Image.open(BytesIO(reread[0]['raw'])) as cropped:   # the bottom band, enlarged
            self.assertEqual(cropped.size, (800, 504))
        trace = row['agent']['questions'][0]['agent']['trace']
        self.assertEqual(trace[0]['error'], 'refused')
        self.assertEqual(row['agent']['questions'][0]['reads'],
                         [dict(page=1, region='bottom', box=None, request_sha256='f' * 64)])
        store = Path(self.directory.name) / '.runtime' / 'grading.sqlite3'
        with closing(sqlite3.connect(store)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM grading_pages WHERE job_id=?', (identity,)).fetchone()[0], 1)
        delete_grading(self.directory.name, identity)
        with closing(sqlite3.connect(store)) as conn:
            self.assertEqual(conn.execute('SELECT count(*) FROM grading_pages').fetchone()[0], 0)

    def test_a_named_student_lends_history_and_their_name_never_reaches_the_model(self):
        self.model.grade = {'questions': [question(2, score=4, feedback=f'{NAME}移项后没有变号。')]}
        self.model.steps = [[call('student_history', {})],
                            [call('submit_grade', {'status': 'graded', 'score': 4, 'cause': '概念错误',
                                                   'cause_detail': '移项不变号', 'history_note': '和 11-20 测验第 4 题同一类错误',
                                                   'feedback': '移项后没有变号，扣 6 分。'})]]
        identity = self.submit(paper=f'姓名：{NAME}\n2. x+2=5 student: x=7'.encode(), student_id='7')
        row = self.wait(identity)
        self.assertEqual(row['status'], 'completed', row)
        self.assertEqual(row['student_id'], 7)
        self.assertEqual(self.history_calls, [(7, 3)])
        for body in self.model.bodies:
            self.assertNotIn(NAME, json.dumps(body, ensure_ascii=False))
        self.assertIn('该生', json.loads(self.model.bodies[0]['messages'][1]['content'])['paper'])
        self.assertIn('该生移项忘了变号', self.model.agent_bodies()[1]['messages'][3]['content'])
        [q] = row['result']['questions']
        self.assertEqual(q['history_note'], '和 11-20 测验第 4 题同一类错误')
        drafts = self.client.get(f'/api/grading/{identity}/evidence-drafts').json
        self.assertEqual(drafts['student_id'], 7)
        self.assertIn('和 11-20 测验第 4 题同一类错误', drafts['groups'][0]['performance'])
        forget_grading_student(self.directory.name, 7)
        self.assertIsNone(self.client.get('/api/grading/' + identity).json['student_id'])

    def test_without_a_student_there_is_no_history_tool(self):
        self.model.grade = {'questions': [question(2, score=4)]}
        self.model.steps = [[call('submit_grade', {'status': 'graded', 'score': 4, 'cause': '步骤缺失', 'feedback': '缺少检验。'})]]
        self.wait(self.submit())
        names = [t['function']['name'] for t in self.model.agent_bodies()[0]['tools']]
        self.assertEqual(names, ['get_reference', 'recompute', 'submit_grade', 'escalate'])
        causes = self.model.agent_bodies()[0]['tools'][2]['function']['parameters']['properties']['cause']['enum']
        self.assertEqual(causes, ['概念错误', '计算错误', '审题错误', '步骤缺失', '未作答', '无'])

    def test_an_unknown_student_is_refused_at_upload(self):
        for value in ('8', 'x', '-1'):
            data = {'paper': (BytesIO(b'1. x'), 'paper.txt'), 'student_id': value}
            self.assertEqual(self.client.post('/api/grading', data=data).status_code, 400, value)
        plain = Flask(__name__)
        grading.register_grading(plain, self.directory.name, self.model, Lock())
        response = plain.test_client().post('/api/grading', data={'paper': (BytesIO(b'1. x'), 'paper.txt'), 'student_id': '7'})
        self.assertEqual(response.status_code, 400)

    def test_records_from_before_the_agent_open_as_they_were(self):
        store = Path(self.directory.name) / '.runtime' / 'grading.sqlite3'
        store.parent.mkdir(parents=True)
        with closing(sqlite3.connect(store)) as conn, conn:
            conn.execute('''CREATE TABLE grading_jobs (id TEXT PRIMARY KEY, filename TEXT NOT NULL, created_at TEXT NOT NULL,
                status TEXT NOT NULL, error TEXT NOT NULL DEFAULT '', extracted TEXT NOT NULL DEFAULT '',
                reference_text TEXT NOT NULL DEFAULT '', result TEXT, request_body TEXT, model TEXT, quiz_reference TEXT)''')
            conn.execute("INSERT INTO grading_jobs(id,filename,created_at,status,result) VALUES ('old','旧答卷.pdf','2026-11-01T08:00:00','completed',?)",
                         (json.dumps(grading.parse_result(json.dumps(first_pass())), ensure_ascii=False),))
            conn.execute("INSERT INTO grading_jobs(id,filename,created_at,status) VALUES ('stuck','卡住.pdf','2026-11-01T08:00:00','checking')")
        row = self.client.get('/api/grading/old').json
        self.assertEqual((row['status'], row['agent'], row['student_id']), ('completed', None, None))
        self.assertIsNone(self.client.get('/api/grading/old/evidence-drafts').json['student_id'])
        self.assertIn('旧答卷.pdf', self.client.get('/api/grading/old/download').get_data(as_text=True))
        self.recover()
        self.assertEqual(self.client.get('/api/grading/stuck').json['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
