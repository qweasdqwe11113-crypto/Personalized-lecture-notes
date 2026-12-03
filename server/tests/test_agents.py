"""The shared agent loop, tool calls in model replies, and the agent switches: scripted models, no network."""
from hashlib import sha256
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import urllib.error

from flask import Flask

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agents.loop import Limits, Tool, ToolError, run_agent
from agents.settings import AgentSettings, model_key, register_agent_settings
from llm import model_settings
from llm.gate import ModelGate
from llm.qwen import ModelError, ModelResult, _reply


def call(name, arguments, ident=None):
    return {'id': ident or f'call-{name}', 'type': 'function',
            'function': {'name': name, 'arguments': json.dumps(arguments, ensure_ascii=False)}}


class ScriptedModel:
    """Answers each step with the next scripted reply and keeps what it was sent."""

    def __init__(self, *replies, gate=None):
        self.replies, self.bodies, self.gate, self.in_use = list(replies), [], gate, []

    def __call__(self, prepared, on_attempt):
        body = json.loads(prepared.body)
        self.bodies.append(body)
        self.in_use.append(self.gate.in_use() if self.gate else None)
        assert sha256(prepared.body.encode('utf-8')).hexdigest() == prepared.sha256
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, str):
            return ModelResult(reply, {'total_tokens': 100})
        return ModelResult('', {'total_tokens': 100}, tool_calls=reply)


class AgentLoopTests(unittest.TestCase):
    def setUp(self):
        self.gate = ModelGate(1)
        self.seen = []

        def lookup(arguments):
            self.seen.append(('lookup', arguments, self.gate.in_use()))
            if arguments.get('number') == 'missing':
                raise ToolError('没有这道题。')
            return {'answer': '5', 'student_name': '张三'}

        def submit(arguments):
            if arguments.get('score', -1) < 0:
                raise ToolError('分数不能为负。')
            return {'score': arguments['score']}

        self.tools = [
            Tool('lookup', '查参考答案', 'Look up the reference answer.',
                 {'type': 'object', 'properties': {'number': {'type': 'string'}}}, lookup,
                 summary=lambda args, result: f"第 {args.get('number')} 题答案 {result['answer']}"),
            Tool('submit', '提交评分', 'Submit the grade.',
                 {'type': 'object', 'properties': {'score': {'type': 'number'}}}, submit, final=True)]

    def go(self, model, **kwargs):
        return run_agent(call_model=model, gate=self.gate, model='m', system='系统', user='第 1 题',
                         tools=self.tools, version='agent-test-v1', **kwargs)

    def test_finishes_with_the_final_tool_and_freezes_every_step(self):
        model = ScriptedModel([call('lookup', {'number': '1'})], [call('submit', {'score': 8})], gate=self.gate)
        outcome = self.go(model)
        self.assertEqual(outcome.status, 'finished')
        self.assertEqual((outcome.final_tool, outcome.result), ('submit', {'score': 8}))
        self.assertEqual(len(outcome.requests), 2)
        for sent, request in zip(model.bodies, outcome.requests):
            self.assertEqual(json.loads(request['body']), sent)
            self.assertEqual(sha256(request['body'].encode('utf-8')).hexdigest(), request['sha256'])
        second = model.bodies[1]['messages']
        self.assertEqual(second[2]['tool_calls'][0]['function']['name'], 'lookup')
        self.assertEqual((second[3]['role'], second[3]['tool_call_id']), ('tool', 'call-lookup'))
        self.assertEqual([t['function']['name'] for t in model.bodies[0]['tools']], ['lookup', 'submit'])
        self.assertEqual(outcome.trace[0]['summary'], '第 1 题答案 5')
        self.assertEqual(outcome.trace[0]['label'], '查参考答案')
        self.assertEqual(outcome.usage['total_tokens'], 200)
        self.assertEqual(outcome.record()['request_sha256'], [r['sha256'] for r in outcome.requests])
        self.assertNotIn('requests', outcome.record())

    def test_the_gate_is_held_only_while_the_model_is_called(self):
        model = ScriptedModel([call('lookup', {'number': '1'})], [call('submit', {'score': 1})], gate=self.gate)
        self.go(model)
        self.assertEqual(model.in_use, [1, 1])
        self.assertEqual(self.seen[0][2], 0, 'tools run with the gate free')

    def test_a_refused_tool_goes_back_to_the_model_and_the_loop_goes_on(self):
        model = ScriptedModel([call('lookup', {'number': 'missing'})], [call('submit', {'score': -1})],
                              [call('submit', {'score': 3})])
        outcome = self.go(model)
        self.assertEqual((outcome.status, outcome.result), ('finished', {'score': 3}))
        self.assertEqual([e.get('error') for e in outcome.trace], ['refused', 'refused', None])
        told = model.bodies[1]['messages'][-1]
        self.assertEqual(json.loads(told['content']), {'error': '没有这道题。'})

    def test_bad_arguments_and_unknown_tools_are_reported_not_raised(self):
        broken = {'id': 'x', 'type': 'function', 'function': {'name': 'lookup', 'arguments': '{not json'}}
        model = ScriptedModel([broken, call('erase_profile', {})], [call('submit', {'score': 2})])
        outcome = self.go(model)
        self.assertEqual(outcome.status, 'finished')
        self.assertEqual([e.get('error') for e in outcome.trace[:2]], ['invalid_arguments', 'unknown_tool'])
        tool_messages = [m for m in model.bodies[1]['messages'] if m['role'] == 'tool']
        self.assertEqual(len(tool_messages), 2, 'every tool call gets an answer')

    def test_the_same_call_twice_in_a_row_stops_the_loop(self):
        model = ScriptedModel([call('lookup', {'number': '1'})], [call('lookup', {'number': '1'}, 'again')])
        outcome = self.go(model)
        self.assertEqual(outcome.status, 'stalled')
        self.assertEqual(len(self.seen), 1, 'the repeated call is not run')

    def test_an_answer_in_words_is_nudged_once_then_ends(self):
        model = ScriptedModel('我认为 8 分。', [call('submit', {'score': 8})])
        self.assertEqual(self.go(model).status, 'finished')
        self.assertIn('submit', model.bodies[1]['messages'][-1]['content'])
        model = ScriptedModel('8 分。', '还是 8 分。')
        outcome = self.go(model)
        self.assertEqual(outcome.status, 'no_tool')
        self.assertIsNone(outcome.result)

    def test_limits_end_the_loop(self):
        endless = [[call('lookup', {'number': str(n)})] for n in range(10)]
        model = ScriptedModel(*endless)
        outcome = self.go(model, limits=Limits(steps=3))
        # The last step tells the model it is out of steps and offers only the tool that ends the work; a
        # lookup it calls anyway is not run, and it gets one more step (once) to finish.
        self.assertEqual((outcome.status, len(outcome.requests)), ('limit', 4))
        self.assertEqual([body['messages'][-1]['role'] for body in model.bodies], ['user', 'tool', 'user', 'user'])
        self.assertEqual(model.bodies[-1]['messages'][-1]['content'], '只剩最后一步：请现在调用 submit 结束，不要再调用别的工具。')
        self.assertEqual([[t['function']['name'] for t in body['tools']] for body in model.bodies],
                         [['lookup', 'submit'], ['lookup', 'submit'], ['submit'], ['submit']])
        self.assertEqual([entry.get('error') for entry in outcome.trace], [None, None, 'not_offered', 'not_offered'])
        finishing = ScriptedModel(*endless[:3], [call('submit', {'score': 8})])
        self.assertEqual(self.go(finishing, limits=Limits(steps=3)).status, 'finished')
        outcome = self.go(ScriptedModel(*endless), limits=Limits(steps=9, tokens=250))
        self.assertEqual((outcome.status, len(outcome.requests)), ('limit', 3))
        ticks = iter(range(0, 1000, 100))
        outcome = self.go(ScriptedModel(*endless), limits=Limits(steps=9, seconds=150), clock=lambda: next(ticks))
        self.assertEqual(outcome.status, 'limit')
        self.assertIn('秒', outcome.note)

    def test_a_failed_model_call_ends_with_error(self):
        outcome = self.go(ScriptedModel(ModelError('timeout', '模型请求超时，请稍后重试。')))
        self.assertEqual(outcome.status, 'error')
        self.assertEqual(outcome.trace[0]['error'], 'timeout')

    def test_scrub_applies_to_every_tool_result(self):
        model = ScriptedModel([call('lookup', {'number': '1'})], [call('submit', {'score': 1})])
        self.go(model, scrub=lambda text: text.replace('张三', '该生'))
        sent = json.dumps(model.bodies[1], ensure_ascii=False)
        self.assertNotIn('张三', sent)
        self.assertIn('该生', sent)

    def test_calls_after_the_final_tool_are_not_run(self):
        model = ScriptedModel([call('submit', {'score': 4}), call('lookup', {'number': '1'})])
        outcome = self.go(model)
        self.assertEqual((outcome.status, outcome.result), ('finished', {'score': 4}))
        self.assertEqual(self.seen, [])


class ToolCallReplyTests(unittest.TestCase):
    def reply(self, message, finish='tool_calls'):
        return _reply({'choices': [{'message': message, 'finish_reason': finish}], 'usage': {'total_tokens': 9}})

    def test_a_reply_with_only_tool_calls_is_accepted(self):
        output = self.reply({'content': None, 'tool_calls': [call('lookup', {'number': '1'})]})
        self.assertEqual(output.content, '')
        self.assertEqual(output.tool_calls[0]['function']['name'], 'lookup')

    def test_object_arguments_from_local_servers_are_kept_as_json_text(self):
        message = {'content': '', 'tool_calls': [{'id': 'a', 'function': {'name': 'lookup', 'arguments': {'number': '2'}}}]}
        self.assertEqual(json.loads(self.reply(message).tool_calls[0]['function']['arguments']), {'number': '2'})

    def test_malformed_tool_calls_and_cut_calls_are_errors(self):
        with self.assertRaises(ModelError) as caught:
            self.reply({'content': '', 'tool_calls': [{'function': {'name': 'lookup'}}]})
        self.assertEqual(caught.exception.code, 'invalid_protocol')
        with self.assertRaises(ModelError) as caught:
            self.reply({'content': '', 'tool_calls': [call('lookup', {})]}, finish='length')
        self.assertEqual(caught.exception.code, 'truncated')

    def test_plain_replies_behave_as_before(self):
        self.assertEqual(self.reply({'content': '正文'}, 'stop').tool_calls, [])
        with self.assertRaises(ModelError) as caught:
            self.reply({'content': ''}, 'stop')
        self.assertEqual(caught.exception.code, 'empty_output')


class ToolProbeTests(unittest.TestCase):
    channel = {'base_url': 'http://127.0.0.1:11434/v1', 'model': 'm', 'api_key': ''}

    def answer(self, data):
        return patch.object(model_settings.urllib.request, 'urlopen', return_value=io.BytesIO(json.dumps(data).encode()))

    def test_a_tool_call_means_supported(self):
        with self.answer({'choices': [{'message': {'content': None, 'tool_calls': [call('report_sum', {'value': 5})]}}]}) as sent:
            self.assertTrue(model_settings.probe_tools(self.channel)['supported'])
        body = json.loads(sent.call_args.args[0].data)
        self.assertEqual(body['tools'][0]['function']['name'], 'report_sum')

    def test_words_or_a_refused_request_mean_unsupported(self):
        with self.answer({'choices': [{'message': {'content': '5'}}]}):
            self.assertFalse(model_settings.probe_tools(self.channel)['supported'])
        refused = urllib.error.HTTPError('http://x', 400, 'bad', {}, None)
        with patch.object(model_settings.urllib.request, 'urlopen', side_effect=refused):
            self.assertFalse(model_settings.probe_tools(self.channel)['supported'])

    def test_an_unreachable_service_tells_nothing(self):
        with patch.object(model_settings.urllib.request, 'urlopen', side_effect=urllib.error.URLError('down')):
            with self.assertRaises(model_settings.SettingsError):
                model_settings.probe_tools(self.channel)


class AgentSettingsTests(unittest.TestCase):
    def setUp(self):
        self.store, self.probes = {}, []
        self.channel = {'base_url': 'http://127.0.0.1:11434/v1/', 'model': 'm1', 'api_key': 'secret'}
        self.answer = {'supported': True, 'message': '工具调用可用，可以使用 Agent。'}

        def probe(channel):
            self.probes.append(channel['model'])
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer
        self.settings = AgentSettings(lambda: self.store.get('agents'), lambda v: self.store.__setitem__('agents', v),
                                      probe, lambda: self.channel, unavailable=(model_settings.SettingsError,))
        self.app = Flask(__name__)
        register_agent_settings(self.app, self.settings, unavailable=(model_settings.SettingsError,))
        self.client = self.app.test_client()

    def test_all_on_by_default_and_the_tool_question_is_asked_once(self):
        state = self.client.get('/api/agents').json
        self.assertEqual([a['enabled'] for a in state['agents']], [True, True, True, True, True])
        self.assertEqual(state['tools']['status'], 'unknown')
        self.assertEqual(self.settings.ready('grading'), (True, ''))
        self.assertEqual(self.settings.ready('quiz'), (True, ''))
        self.assertEqual(self.probes, ['m1'])
        self.assertNotIn('secret', json.dumps(self.store, ensure_ascii=False))

    def test_a_switched_off_agent_or_a_model_without_tools_stands_aside(self):
        response = self.client.post('/api/agents', json={'enabled': {'retrieval': False}})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.settings.ready('retrieval')[0])
        self.assertIn('关闭', self.settings.ready('retrieval')[1])
        self.answer = {'supported': False, 'message': '模型没有调用工具，Agent 会按原流程处理。'}
        self.assertEqual(self.settings.ready('grading')[0], False)
        self.assertEqual(self.client.get('/api/agents').json['tools']['status'], 'unsupported')

    def test_answers_are_kept_per_model(self):
        self.settings.ready('grading')
        self.channel = {**self.channel, 'model': 'm2'}
        self.answer = {'supported': False, 'message': '不支持'}
        self.assertFalse(self.settings.ready('grading')[0])
        self.channel = {**self.channel, 'model': 'm1'}
        self.assertTrue(self.settings.ready('grading')[0])
        self.assertEqual(self.probes, ['m1', 'm2'])
        self.assertEqual(model_key({'base_url': 'http://a/v1/', 'model': 'x'}), model_key({'base_url': 'http://a/v1', 'model': 'x'}))

    def test_an_unreachable_service_is_not_remembered_as_unsupported(self):
        self.answer = model_settings.SettingsError('无法连接服务')
        self.assertFalse(self.settings.ready('grading')[0])
        self.assertEqual(self.client.get('/api/agents').json['tools']['status'], 'unknown')
        self.assertEqual(self.client.post('/api/agents/check').status_code, 502)

    def test_invalid_switches_are_refused(self):
        for body in ({}, {'enabled': {}}, {'enabled': {'lecture': True}}, {'enabled': {'quiz': 'yes'}}):
            self.assertEqual(self.client.post('/api/agents', json=body).status_code, 400, body)
        self.assertEqual(self.store, {})


class ModelTestRemembersToolsTests(unittest.TestCase):
    def test_the_language_model_test_reports_and_hands_on_the_tool_answer(self):
        import tempfile
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / '.env'
        path.write_text('QWEN_BASE_URL=http://127.0.0.1:11434/v1\nQWEN_MODEL=m\n', encoding='utf-8')
        told = []
        app = Flask(__name__)
        model_settings.register_model_settings(app, path, on_tool_probe=lambda channel, found: told.append(found))
        replies = [{'choices': [{'message': {'content': '5'}, 'finish_reason': 'stop'}]},
                   {'choices': [{'message': {'content': None, 'tool_calls': [call('report_sum', {'value': 5})]}}]}]
        with patch.object(model_settings.urllib.request, 'urlopen',
                          side_effect=[io.BytesIO(json.dumps(r).encode()) for r in replies]):
            response = app.test_client().post('/api/model-settings/test', json={
                'channel': 'llm', 'config': {'base_url': 'http://127.0.0.1:11434/v1', 'model': 'm', 'api_key': ''}})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertTrue(response.json['tools'])
        self.assertIn('工具调用可用', response.json['message'])
        self.assertEqual([found['supported'] for found in told], [True])


if __name__ == '__main__':
    unittest.main()
