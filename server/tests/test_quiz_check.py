"""出题核对 Agent (agents/quizcheck.py): the blind solve, the program's comparison, the agent's three endings,
a rewrite through the 换一道 path, and the set as the quiz page receives it."""
import json
from threading import Lock
from unittest.mock import patch

import unittest

from test_agents import call
from test_quizzes import QuizFixture, fixture_result
from test_profiles import module
from agents import quizcheck as C
from llm.gate import ModelGate
from llm.qwen import ModelError, ModelResult
from quiz.quizzes import QuizQueue

NAME = '林小雨'
# Stems different enough that none counts as a copy of another; the blind solver is answered by keyword.
STEMS = {1: '两条产线的产量占比为 0.6 和 0.4，次品率分别为 0.01 和 0.02，抽到次品时来自甲线的概率是多少？',
         2: '某检测的灵敏度为 0.9，人群患病率为 0.05，检测呈阳性时确实患病的概率是多少？',
         3: '袋中有 3 个红球和 5 个白球，不放回地连取两球，第二个是红球的概率是多少？'}
NEW = '甲乙两台机器各生产一半零件，次品率为 0.02 与 0.06，抽到次品时来自甲机器的概率是多少？'
KEYS = {1: '产线', 2: '灵敏度', 3: '红球'}


def question(number, answer='0.5', kind='calculation', stem=None, analysis='$0.01 \\times 0.95 / 0.019 = 0.5$', options=None):
    return dict(number=number, type=kind, difficulty='medium', knowledge_id=1, stem=stem or STEMS[number],
                options=options or [], answer=answer, analysis=analysis, common_mistake='分母只算一条产线。', source_ids=[])


def blind(final, choice=None, doubt=''):
    return json.dumps(dict(steps='按贝叶斯公式计算。', final=final, choice=choice, doubt=doubt), ensure_ascii=False)


class Model:
    """Blind solves answered by stem (they run in parallel, so not in order); agent steps from a script."""

    def __init__(self, solves, agent=(), gate=None):
        self.solves, self.agent, self.gate = solves, list(agent), gate
        self.bodies, self.in_use = [], []

    def __call__(self, prepared, attempted):
        body = json.loads(prepared.body)
        self.bodies.append(body)
        self.in_use.append(self.gate.in_use() if self.gate else None)
        if 'tools' in body:
            reply = self.agent.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return ModelResult('', {'total_tokens': 50}, tool_calls=reply)
        stem = json.loads(body['messages'][1]['content'])['question']['stem']
        reply = next(answer for key, answer in self.solves.items() if key in stem)
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if isinstance(reply, Exception):
            raise reply
        return ModelResult(reply, {'total_tokens': 20})

    def kinds(self):
        return ['agent' if 'tools' in body else 'blind' for body in self.bodies]


class CompareTests(unittest.TestCase):
    def test_final_values_are_read_from_how_answers_are_written(self):
        cases = {'$P(A_1\\mid D)=\\frac{0.0095}{0.019}=0.5$': ['0.5'], '约 0.33': ['0.33'], 'x=2': ['2'],
                 '（1）0.019；（2）0.5': ['0.019', '0.5'], '概率为 37.5%': ['37.5%'], '互斥事件': [],
                 'P(L|出险)=2/9，P(M|出险)=1/3': ['2/9', '1/3'], '5/19, 6/19': ['5/19', '6/19'],
                 # An alternative way of writing it is not a second answer (a rewritten question in the evaluation).
                 '1/4（或0.25）；不变': ['1/4'], '两两互斥（或互不相容）': []}
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual([shown for _, shown in C.final_values([text])], expected)

    def test_values_agree_within_the_rounding_shown_and_no_further(self):
        q = question(1, answer='（1）$P(D)=0.019$；（2）$P(A_1|D)=0.5$')
        for final, state in ((['0.019', '1/2'], 'agree'), (['19/1000', '0.50'], 'agree'), (['0.019', '0.6'], 'differ')):
            with self.subTest(final):
                self.assertEqual(C.compare(q, dict(final=final, choice=None))[0], state)
        rounded = question(1, answer='约 0.33')
        self.assertEqual(C.compare(rounded, dict(final=['1/3'], choice=None))[0], 'agree')
        self.assertEqual(C.compare(rounded, dict(final=['0.35'], choice=None)),
                         ('differ', '独立重解得到 0.35，参考答案是 0.33。'))

    def test_a_worked_calculation_is_compared_by_its_results(self):
        # Real reference answers: the working, then a check whose sides are not the answer.
        worked = {'方程两边同时乘2，得 x + 6 = 14；移项，得 x = 14 - 6；合并同类项，得 x = 8。检验：8/2 + 3 = 4 + 3 = 7，左右相等。': '8',
                  '移项，得 5x = -2 - 8。合并同类项，得 5x = -10。系数化为1，得 x = -2。检验：左边 = 5 × (-2) + 8 = -2，右边 = -2。': '-2',
                  '（1）由全概率公式 P(D)=0.6×0.02+0.4×0.05=0.032；（2）P(甲|D)=0.012/0.032=0.375。': ['0.032', '0.375']}
        for answer, final in worked.items():
            with self.subTest(answer):
                final = final if isinstance(final, list) else [final]
                self.assertEqual(C.compare(question(1, answer=answer), dict(final=final, choice=None))[0], 'agree')
                wrong = ['9'] if final == ['8'] else [*final[:-1], '0.475'] if len(final) > 1 else ['2']
                self.assertEqual(C.compare(question(1, answer=answer), dict(final=wrong, choice=None))[0], 'differ')
        # A wrong result stays wrong even when the right one shows up in the working.
        self.assertEqual(C.compare(question(1, answer='x + 6 = 14；x = 14 - 6 = 8；所以 x = 7。'),
                                   dict(final=['8'], choice=None)),
                         ('differ', '独立重解得到 8，参考答案是 7。'))
        # A fill-in answer keeps the strict rule: every value it gives is an answer.
        self.assertEqual(C.compare(question(1, answer='14；8', kind='fill_blank'), dict(final=['8'], choice=None))[0], 'differ')

    def test_a_choice_is_compared_by_letter_or_by_the_value_of_the_options(self):
        q = question(1, answer='B', kind='single_choice', options=['0.25', '$\\frac{1}{2}$', '0.75', '1'])
        self.assertEqual(C.compare(q, dict(final=['0.75'], choice='C'))[0], 'differ')
        self.assertEqual(C.compare(q, dict(final=['0.5'], choice=None))[0], 'agree')
        self.assertEqual(C.compare(q, dict(final=['0.6'], choice=None))[0], 'uncompared')

    def test_words_are_compared_loosely_and_short_answers_not_at_all(self):
        q = question(1, answer='互斥事件', kind='fill_blank')
        self.assertEqual(C.compare(q, dict(final=['互斥'], choice=None))[0], 'agree')
        self.assertEqual(C.compare(q, dict(final=['独立'], choice=None))[0], 'uncompared')
        self.assertEqual(C.compare(question(1, kind='short_answer'), dict(final=['x'], choice=None))[0], 'uncompared')

    def test_the_program_also_recomputes_reads_doubts_and_finds_near_copies(self):
        q = question(1, analysis='$0.3 \\times 0.2 = 0.08$')
        twin = question(2, stem=q['stem'].replace('0.6 和 0.4', '0.4 和 0.6'))
        problems, _ = C.initial_problems(q, dict(json.loads(blind(['0.5'], doubt='没有给出乙线的产量占比'))), [twin])
        self.assertEqual([p['kind'] for p in problems], ['doubt', 'arithmetic', 'similar'])
        # 「（2）2/9+3/9+4/9」 is the second part's label, not 2 × 2/9 (found in a real set).
        labelled = question(1, answer='（1）2/9；（2）2/9+3/9+4/9=9/9=1', analysis='(2) 2/9+3/9+4/9=1，且 (2)(3)=6。')
        self.assertEqual(C.initial_problems(labelled, None, [])[0], [])

    def test_the_blind_request_sees_only_the_stem_and_options(self):
        q = question(1, answer='SECRET-ANSWER', analysis='SECRET-ANALYSIS', stem=f'{NAME}抛两枚硬币，求两枚都正面的概率。')
        prepared = C.blind_request(q, 'qwen-test', NAME)
        self.assertNotIn('SECRET', prepared.body)
        self.assertNotIn(NAME, prepared.body)
        body = json.loads(prepared.body)
        self.assertEqual((body['temperature'], body['response_format']), (0, {'type': 'json_object'}))
        self.assertEqual(prepared.prompt_version, 'quiz-solve-blind-v1')
        with self.assertRaises(ModelError):
            C.parse_blind('不是 JSON')
        self.assertEqual(C.parse_blind('{"steps":"s","final":0.5,"choice":"b","doubt":""}')['choice'], 'B')
        self.assertEqual(C.parse_blind('{"steps":"s","final":null,"choice":"C","doubt":""}')['final'], [])

    def test_a_question_that_builds_on_another_is_solved_with_that_stem(self):
        later = question(2, stem='接第 1 题的产线数据，若抽到两件次品，求都来自甲线的概率。', answer='SECRET')
        earlier = C.related(later, [question(1, answer='SECRET'), later])
        self.assertEqual(earlier, {'第 1 题': STEMS[1]})
        body = C.blind_request(later, 'qwen-test', None, '', earlier).body
        self.assertIn(STEMS[1], body)
        self.assertNotIn('SECRET', body)


class CheckSetTests(unittest.TestCase):
    def setUp(self):
        self.gate = ModelGate(2)
        self.generated = []

    def run_check(self, questions, model, agent=(True, ''), context=None, made=None):
        def generate(ctx, prepared):
            self.generated.append((ctx, prepared))
            if isinstance(made, Exception):
                raise made
            return dict(questions=[made if q['number'] == made['number'] else q for q in ctx['replace_base']]), {'total_tokens': 30}
        ctx = context or dict(student={'name': NAME}, personalization_mode='profile',
                              question_plan=[dict(number=q['number'], type=q['type'], difficulty='medium', knowledge_id=1)
                                             for q in questions], materials=[], topic={'title': '贝叶斯'})
        progress = []
        result, trace, requests = C.check_set(ctx, dict(count=len(questions), difficulty='medium', student_level='profile',
                                                        types=['calculation'], knowledge_ids=[1], requirements=''),
                                              dict(questions=questions), call_model=model, gate=self.gate, model='qwen-test',
                                              agent=agent, generate=generate, progress=lambda t: progress.append(t['done']))
        self.progress = progress
        return result['questions'], trace, requests

    def test_questions_that_agree_are_checked_without_the_agent(self):
        model = Model({'产线': blind(['1/2']), '灵敏度': blind(['0.50'])}, gate=self.gate)
        questions, trace, requests = self.run_check([question(1), question(2)], model)
        self.assertEqual([q['verification']['status'] for q in questions], ['checked', 'checked'])
        self.assertEqual(model.kinds(), ['blind', 'blind'])
        self.assertTrue(all(n >= 1 for n in model.in_use))   # each solve waits for the shared gate
        self.assertEqual((trace['stage'], trace['counts']['checked'], len(requests)), ('done', 2, 2))
        self.assertEqual(self.progress[-1], 2)

    def test_the_agent_keeps_a_right_answer_the_blind_solve_got_wrong(self):
        model = Model({'产线': blind(['0.6'])}, [
            [call('recompute', {'expression': '0.0095/0.019', 'expected': '0.5'})],
            [call('accept', {'reason': '复算 0.0095/0.019=0.5，独立解答的分母算错。'})]], gate=self.gate)
        questions, trace, _ = self.run_check([question(1)], model)
        v = questions[0]['verification']
        self.assertEqual((v['status'], v['note']), ('accepted', '复算 0.0095/0.019=0.5，独立解答的分母算错。'))
        self.assertEqual(v['problems'], ['独立重解得到 0.6，参考答案是 0.5。'])
        record = trace['questions']['1']['agent']
        self.assertEqual([step['tool'] for step in record['trace']], ['recompute', 'accept'])
        self.assertIn('= 1/2（约 0.5），与 0.5 相等', record['trace'][0]['summary'])
        agent_user = model.bodies[1]['messages'][1]['content']
        self.assertIn('独立重解得到 0.6', agent_user)
        self.assertNotIn(NAME, json.dumps(model.bodies, ensure_ascii=False))

    def test_a_wrong_question_is_written_again_and_checked_once_more(self):
        new = question(1, answer='0.25', stem=NEW, analysis='$0.01 / 0.04 = 0.25$')
        model = Model({'机器': blind(['1/4']), '产线': blind(['0.6']), '灵敏度': blind(['0.5'])},
                      [[call('rewrite', {'problem': 'answer_wrong', 'instruction': '参考答案把分母算错，新题要核对分母。'})]],
                      gate=self.gate)
        questions, trace, requests = self.run_check([question(1), question(2)], model, made=new)
        v = questions[0]['verification']
        self.assertEqual(v['status'], 'rewritten')
        self.assertEqual(questions[0]['stem'], new['stem'])
        self.assertEqual(v['original']['answer'], '0.5')
        ctx, prepared = self.generated[0]
        self.assertEqual(ctx['replace']['note'], '原题参考答案错误：参考答案把分母算错，新题要核对分母。')
        self.assertEqual([entry['number'] for entry in ctx['question_plan']], [1])
        self.assertIn('+replace-v1', prepared.prompt_version)
        self.assertIn(prepared.sha256, [r['sha256'] for r in requests])
        self.assertEqual(trace['questions']['1']['rewrite']['problems'], [])
        self.assertEqual(questions[1]['verification']['status'], 'checked')

    def test_a_rewrite_that_still_disagrees_or_fails_goes_to_the_teacher(self):
        script = lambda: [[call('rewrite', {'problem': 'answer_wrong', 'instruction': '答案错。'})]]
        new = question(1, stem=NEW, answer='0.3')
        questions, _, _ = self.run_check([question(1)], Model({'机器': blind(['0.4']), '产线': blind(['0.6'])}, script()),
                                         made=new)
        self.assertEqual(questions[0]['verification']['status'], 'review')
        self.assertEqual(questions[0]['stem'], new['stem'])
        questions, _, _ = self.run_check([question(1)], Model({'产线': blind(['0.6'])}, script()),
                                         made=ModelError('timeout', '超时。'))
        self.assertEqual((questions[0]['verification']['status'], questions[0]['answer']), ('review', '0.5'))
        self.assertIn('保留原题', questions[0]['verification']['note'])

    def test_a_wrong_answer_alone_is_corrected_only_when_the_program_agrees(self):
        wrong = question(1, answer='0.054', analysis='$0.5 \\times 0.02 + 0.3 \\times 0.05 + 0.2 \\times 0.10 = 0.045$')
        model = Model({'产线': blind(['0.045'])}, [
            [call('correct_answer', {'answer': '0.45', 'reason': '答案写错。'})],
            [call('correct_answer', {'answer': '0.045', 'reason': '解析算出 0.045，答案误写成 0.054。'})]])
        questions, trace, _ = self.run_check([wrong], model)
        v = questions[0]['verification']
        self.assertEqual((v['status'], questions[0]['answer'], v['original']), ('corrected', '0.045', {'answer': '0.054'}))
        steps = trace['questions']['1']['agent']['trace']
        self.assertEqual(steps[0]['error'], 'refused')   # 0.45 agrees with neither the solve nor the analysis
        self.assertEqual(self.generated, [])
        letter = question(1, kind='single_choice', answer='B', options=['P(A)', 'P(B)', 'P(B)P(A|B)', '1'],
                          analysis='由乘法公式，C 恒成立。')
        model = Model({'产线': blind([], choice='C')}, [[call('correct_answer', {'answer': 'c', 'reason': '解析说 C 成立。'})]])
        questions, _, _ = self.run_check([letter], model)
        self.assertEqual((questions[0]['verification']['status'], questions[0]['answer']), ('corrected', 'C'))

    def test_a_question_another_builds_on_is_not_written_again(self):
        later = question(2, stem='接第 1 题的产线数据，若抽到两件次品，求两件都来自甲线的概率。', answer='0.25')
        model = Model({'接第': blind(['1/4']), '产线': blind(['0.6'])},   # the later stem names 产线 too
                      [[call('rewrite', {'problem': 'answer_wrong', 'instruction': '答案错。'})],
                       [call('flag', {'reason': '第 2 题引用了它，请教师核对。'})]])
        questions, _, _ = self.run_check([question(1), later], model)
        self.assertEqual(self.generated, [])
        self.assertEqual(questions[0]['verification']['status'], 'review')
        refused = [m for m in model.bodies[-1]['messages'] if m['role'] == 'tool'][-1]['content']
        self.assertIn('第 2 题引用了这道题', refused)
        # The later question was solved with the earlier stem beside it.
        sent = [json.loads(b['messages'][1]['content']) for b in model.bodies if 'tools' not in b]
        self.assertEqual([s.get('earlier') for s in sent if '接第' in s['question']['stem']], [{'第 1 题': STEMS[1]}])

    def test_an_unreadable_blind_solve_is_asked_once_more(self):
        model = Model({'产线': ['不是 JSON', blind(['0.5'])], '灵敏度': ['{"steps":"","final":{"x":[]}}'] * 2})
        questions, trace, _ = self.run_check([question(1), question(2)], model)
        self.assertEqual([q['verification']['status'] for q in questions], ['checked', 'unchecked'])
        self.assertEqual(model.kinds(), ['blind'] * 4)
        self.assertIn('final', trace['questions']['2']['blind']['raw'])

    def test_a_set_may_rewrite_only_a_third_of_its_questions(self):
        rewrite = [call('rewrite', {'problem': 'answer_wrong', 'instruction': '答案错。'})]
        model = Model({'机器': blind(['0.5']), '产线': blind(['0.6']), '灵敏度': blind(['0.6']), '红球': blind(['0.5'])},
                      [rewrite, rewrite, [call('flag', {'reason': '重出次数已用完，请教师核对。'})]])
        questions, _, _ = self.run_check([question(1), question(2), question(3)], model, made=question(1, stem=NEW))
        self.assertEqual(len(self.generated), 1)
        self.assertEqual([q['verification']['status'] for q in questions][1:], ['review', 'checked'])
        refused = [s for s in model.bodies[-1]['messages'] if s['role'] == 'tool']
        self.assertIn('重出的次数已用完', refused[-1]['content'])

    def test_without_tool_calls_a_flagged_question_goes_to_the_teacher_with_the_reason(self):
        model = Model({'产线': blind(['0.6']), '灵敏度': ModelError('timeout', '超时。')})
        questions, trace, _ = self.run_check([question(1), question(2)], model,
                                             agent=(False, '当前模型不支持工具调用，本次按原流程处理。'))
        self.assertEqual([q['verification']['status'] for q in questions], ['review', 'unchecked'])
        self.assertEqual(questions[0]['verification']['note'], '当前模型不支持工具调用，本次按原流程处理。')
        self.assertEqual((trace['mode'], model.kinds()), ('initial', ['blind', 'blind']))

    def test_a_replacement_checks_only_the_new_question(self):
        kept = dict(question(1), verification=dict(status='checked', problems=[], note=''))
        new = question(2)
        model = Model({'灵敏度': blind(['0.5'])})
        ctx = dict(student={'name': '通用练习'}, personalization_mode='none', replace=dict(number=2),
                   question_plan=[dict(number=2, type='calculation', difficulty='medium', knowledge_id=1)])
        questions, trace, _ = self.run_check([kept, new], model, context=ctx)
        self.assertEqual((trace['total'], len(model.bodies)), (1, 1))
        self.assertEqual(questions[0]['verification'], kept['verification'])


class QueueTests(QuizFixture):
    """The check as the quiz page meets it: progress while running, marks on the saved set."""

    def setUp(self):
        super().setUp()
        self.queue.close()
        self.queue = QuizQueue(lambda: module.db(), lambda prepared, attempted: module.call_qwen(prepared, attempted), Lock(),
                               check=module.check_quiz)
        self.queue_patch.stop()
        self.queue_patch = patch.object(module, 'QUIZZES', self.queue)
        self.queue_patch.start()
        module.AGENTS.set_enabled({'quiz': True})
        ready = patch.object(module.AGENTS, 'ready', lambda kind: (True, ''))
        ready.start()
        self.addCleanup(ready.stop)

    def model(self, agent=(), wrong=()):
        """The fixture set with numeric answers; the blind solver disagrees on the numbers in wrong."""
        steps, bodies = list(agent), []

        def answer(prepared, attempted):
            body = json.loads(prepared.body)
            bodies.append(body)
            if 'tools' in body:
                return ModelResult('', {'total_tokens': 50}, tool_calls=steps.pop(0))
            content = json.loads(body['messages'][1]['content'])
            if 'question' in content:
                number = next(n for n, key in KEYS.items() if key in content['question']['stem'])
                single = content['question']['type'] == '单项选择'
                return ModelResult(blind(['0'], choice='B' if number in wrong else 'A') if single else
                                   blind(['0.6' if number in wrong else '1/2']), {'total_tokens': 20})
            result = fixture_result(content['context'])
            for q in result['questions']:
                q['stem'] = STEMS[q['number']]
                if q['type'] != 'single_choice':
                    q['answer'] = '0.5'
            return ModelResult(json.dumps(result, ensure_ascii=False), {'total_tokens': 10})
        answer.bodies = bodies
        return answer

    def submit_checked(self, model, **changes):
        with patch.object(module, 'call_qwen', model):
            response = self.client.post('/api/quizzes', json={**self.payload(), 'count': 3,
                                                               'types': ['single_choice', 'calculation'], **changes})
            self.assertEqual(response.status_code, 202, response.json)
            self.assertTrue(self.queue.wait_idle(5))
        return self.client.get('/api/quizzes/' + response.json['id']).json

    def test_a_set_is_saved_with_its_marks_and_the_record_of_the_check(self):
        model = self.model(agent=[[call('flag', {'reason': '两种口径都说得通，请教师核对。'})]], wrong={2})
        quiz = self.submit_checked(model)
        self.assertEqual(quiz['status'], 'succeeded', quiz)
        self.assertEqual([q['verification']['status'] for q in quiz['result']['questions']], ['checked', 'review', 'checked'])
        self.assertEqual(quiz['agent_trace']['counts']['review'], 1)
        self.assertNotIn('agent_requests', quiz)
        full = module.QUIZZES.detail(quiz['id'], True)
        self.assertEqual(len(full['agent_requests']), 4)   # three blind solves and one agent step
        self.assertEqual(quiz['context']['answer_check'], 'quiz-check-v1')
        generation = json.loads(model.bodies[0]['messages'][1]['content'])
        self.assertNotIn('answer_check', generation['context'])
        with self.fixture_db() as conn:
            row = conn.execute('SELECT request_body FROM quiz_jobs WHERE id=%s', (quiz['id'],)).fetchone()
        self.assertNotIn('answer_check', row['request_body'])
        # The teacher's own wording is marked as such and not checked again.
        edited = self.client.post(f"/api/quizzes/{quiz['id']}/questions/2/edit", json={'answer': 'A'}).json
        self.assertEqual(edited['result']['questions'][1]['verification']['status'], 'edited')

    def test_the_check_is_off_when_the_agent_is_switched_off_and_a_failed_check_keeps_the_set(self):
        module.AGENTS.set_enabled({'quiz': False})
        model = self.model()
        quiz = self.submit_checked(model)
        self.assertNotIn('answer_check', quiz['context'])
        self.assertIsNone(quiz['agent_trace'])
        self.assertEqual(len(model.bodies), 1)
        module.AGENTS.set_enabled({'quiz': True})
        with patch.object(module.quizcheck, 'check_set', side_effect=RuntimeError('boom')), \
                self.assertLogs('quiz.quizzes', 'ERROR'):
            broken = self.submit_checked(self.model())
        self.assertEqual(broken['status'], 'succeeded')
        self.assertTrue(broken['agent_trace']['failed'])
        self.assertNotIn('verification', broken['result']['questions'][0])


if __name__ == '__main__':
    unittest.main()
