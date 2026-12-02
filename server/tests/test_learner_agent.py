"""学情检索 Agent (agents/retrieval.py): its tools over the course, the background runs, and what a lecture
freezes of them. Scripted models and the offline hashing embedder; no network."""
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_agents import ScriptedModel, call
from test_quick_start import LESSON, NOTE, CourseFixture
import app as module
from agents import retrieval as agent
from agents.loop import ToolError
from lecture import prompts
from llm.embed import EmbeddingError
from llm.gate import ModelGate
from llm.qwen import ModelError
from paths import PROMPTS
from retrieval import engine

NAME = '小许'          # student 11 in the fixture
REASON = '该生把条件概率的方向弄反，这是方向不能互换的应用题'
EVIDENCE = '把 P(A|B) 的分母写为 P(A)'


def piece(conn, key):
    return next(item for item in engine.candidates(conn, [16]) if item['key'] == key)


class LibraryFixture(CourseFixture):
    def setUp(self):
        super().setUp()
        self.more_material_outside()

    def context(self, student=11, mode='profile', retrieval_mode='anchored', **options):
        return module.get_context(student, 'probability_advanced', mode, retrieval_mode, **options)

    def library(self, ctx=None, room=None, evidence=lambda point: []):
        ctx = ctx or self.context()
        with self.fixture_db() as conn:
            return agent.build_library(conn, self.embedder, scope_ids=module.hybrid_scope(ctx['topic']), lesson_ids=list(LESSON),
                                       class_id=None, evidence=evidence,
                                       room=agent.room(ctx['retrieval']) if room is None else room)

    def tools(self, library, ctx=None, scrub=None):
        queries = []
        tools = {tool.name: tool for tool in agent.tools_for(library, (ctx or self.context())['states'], queries, scrub)}
        return tools, queries


class WhenAndHowMuchTests(LibraryFixture):
    def test_it_runs_only_for_weak_points_with_evidence_in_the_anchored_mode(self):
        self.assertEqual(agent.wanted(self.context()), (True, ''))
        for ctx, why in ((self.context(retrieval_mode='sql'), '只有'), (self.context(mode='none'), '无画像'),
                         (self.context(student=13), '没有「需要补充」')):
            wanted, reason = agent.wanted(ctx)
            self.assertFalse(wanted)
            self.assertIn(why, reason)
        # A teacher's note about the learner is evidence enough.
        self.assertTrue(agent.wanted(self.context(student=13, learner_note=NOTE))[0])

    def test_the_room_is_the_budget_less_the_lessons_own_material(self):
        retrieval = self.context()['retrieval']
        self.assertEqual(agent.room(retrieval), retrieval['base']['budget'] - retrieval['base']['characters'])
        with patch.object(module, 'MATERIAL_BUDGET', 300):
            cut = self.context(mode='none')['retrieval']
        used = sum(item['char_length'] + engine.GAP for item in cut['items'] if item.get('anchor'))
        self.assertEqual(agent.room(cut), 300 - used)


class ToolTests(LibraryFixture):
    def test_the_library_leaves_out_the_lesson_and_later_chapters(self):
        library = self.library()
        self.assertTrue(library.pieces)
        self.assertFalse({piece['knowledge_id'] for piece in library.pieces} & set(LESSON))
        self.assertIn('M20#0', library.by_key)
        self.chapters()
        later = self.library()
        self.assertEqual(later.pieces, [])
        self.assertEqual([point['id'] for point in later.points], list(LESSON))
        # Within the lesson's chapter, what comes before it is in and what comes after it is not.
        first = '第一章 条件概率'
        self.chapters(**{'15': (first, 1), '11': (first, 2), '12': (first, 3), '13': (first, 4), '16': (first, 5)})
        within = self.library()
        self.assertEqual([point['id'] for point in within.points], [15, *LESSON])
        self.assertEqual({piece['knowledge_id'] for piece in within.pieces}, {15})
        # Points filed before positions existed all have 0 and keep the order they were added in.
        self.chapters(**{str(k): (first, 0) for k in (11, 12, 13, 14, 15, 16)})
        unnumbered = self.library()
        self.assertEqual([point['id'] for point in unnumbered.points], list(LESSON))

    def test_evidence_for_the_lesson_comes_from_the_context_and_elsewhere_from_the_profile(self):
        asked = []
        tools, _ = self.tools(self.library(evidence=lambda point: asked.append(point) or [dict(performance='旧证据')]))
        own = tools['get_evidence'].run({'knowledge_id': 11})
        self.assertEqual(own['state'], '需要补充')
        self.assertIn('分母写为 P(A)', own['evidence'][0]['performance'])
        self.assertEqual(asked, [])
        other = tools['get_evidence'].run({'knowledge_id': 16})
        self.assertEqual((other['state'], other['evidence'], asked), (None, [{'performance': '旧证据'}], [16]))
        for bad in ({'knowledge_id': 99}, {'knowledge_id': '11'}, {}):
            with self.subTest(bad=bad), self.assertRaises(ToolError):
                tools['get_evidence'].run(bad)

    def test_search_records_each_query_without_the_name_and_falls_back_to_keywords(self):
        library = self.library()
        embedded = []
        library.embed = lambda texts: embedded.extend(texts) or [self.embedder.embed(texts)[0]]
        tools, queries = self.tools(library, scrub=lambda text: module.without_names(text, [NAME]))
        found = tools['search_course'].run({'query': f'{NAME}弄反的条件概率方向'})
        self.assertTrue(found['results'])
        self.assertEqual(found['note'], '按关键词和意思相近程度一起排序。')
        self.assertNotIn(NAME, json.dumps(queries, ensure_ascii=False) + ''.join(embedded))
        self.assertEqual(queries[0]['hits'], [result['key'] for result in found['results']])

        # A kind nothing is labelled with shows the unfiltered results instead of costing a step.
        for item in library.pieces:
            item['kind'] = 'text'
        fallback = tools['search_course'].run({'query': '条件概率方向', 'kind': 'theorem'})
        self.assertTrue(0 < len(fallback['results']) <= agent.TOP)
        self.assertIn('没有标为「定理」的片段', fallback['note'])
        self.assertNotIn('已检索', found['note'])
        self.assertIn('已检索 3 次', tools['search_course'].run({'query': '后验'})['note'])

        def broken(texts):
            raise EmbeddingError('unavailable', '嵌入服务没有响应')
        library.embed = broken
        self.assertIn('只按关键词排序', tools['search_course'].run({'query': '贝叶斯 后验'})['note'])
        for bad in ({'query': ''}, {'query': 'x' * 201}, {'query': '后验', 'kind': 'slides'}):
            with self.subTest(bad=bad), self.assertRaises(ToolError):
                tools['search_course'].run(bad)

    def test_a_proposal_must_be_real_explained_distinct_and_fit_the_room(self):
        library = self.library()
        tools, _ = self.tools(library)
        good = {'key': 'M20#0', 'evidence': EVIDENCE, 'reason': REASON}
        picks = tools['propose'].run({'passages': [good]})
        with self.fixture_db() as conn:
            expected = engine.kept_id(piece(conn, 'M20#0'))
        self.assertEqual([(p['key'], p['id'], p['reason']) for p in picks], [('M20#0', expected, REASON)])
        self.assertEqual((picks[0]['item']['role'], picks[0]['item']['reason']), (engine.SUPPLEMENT, REASON))
        refused = {
            'no passages': [], 'too many': [good] * 4, 'unknown key': [{**good, 'key': 'M99#0'}],
            'the lesson itself': [{**good, 'key': 'M11#0'}], 'no reason': [{**good, 'reason': ' '}],
            'no evidence': [{'key': 'M20#0', 'reason': REASON}], 'twice': [good, good]}
        for name, passages in refused.items():
            with self.subTest(name), self.assertRaises(ToolError):
                tools['propose'].run({'passages': passages})
        library.room = 10
        with self.assertRaises(ToolError) as over:
            tools['propose'].run({'passages': [good]})
        self.assertIn('超过剩下的 10 字', str(over.exception))
        with self.assertRaises(ToolError):
            tools['give_up'].run({'reason': ''})


class FindTests(LibraryFixture):
    def find(self, model, ctx=None, library=None):
        ctx = ctx or self.context(learner_note=f'{NAME}总把条件方向弄反')
        return agent.find(ctx, library or self.library(ctx), goal=ctx['topic']['goal'], call_model=model, gate=ModelGate(1),
                          model='fixture-model', scrub=lambda text: module.without_names(text, [NAME]))

    def test_it_reads_the_evidence_searches_reads_and_proposes(self):
        model = ScriptedModel([call('get_evidence', {'knowledge_id': 11})],
                              [call('search_course', {'query': '条件概率方向不能互换的应用题'})],
                              [call('read_chunk', {'key': 'M20#0'})],
                              [call('propose', {'passages': [{'key': 'M20#0', 'evidence': EVIDENCE, 'reason': REASON}]})])
        found = self.find(model)
        self.assertEqual((found['status'], found['version'], found['note']), ('found', agent.VERSION, ''))
        self.assertEqual([pick['key'] for pick in found['picks']], ['M20#0'])
        self.assertEqual(found['agent']['status'], 'finished')
        self.assertEqual([entry['tool'] for entry in found['agent']['trace']],
                         ['get_evidence', 'search_course', 'read_chunk', 'propose'])
        self.assertEqual(len(found['requests']), 4)
        self.assertEqual(found['queries'][0]['text'], '条件概率方向不能互换的应用题')
        # The teacher's note names the learner; neither the model nor anything recorded sees the name.
        self.assertIn('该生总把条件方向弄反', model.bodies[0]['messages'][1]['content'])
        self.assertNotIn(NAME, json.dumps(model.bodies, ensure_ascii=False) + json.dumps(found, ensure_ascii=False))
        first = json.loads(model.bodies[0]['messages'][1]['content'])
        self.assertEqual((first['room'], first['max_passages']), (found['room'], agent.MAX_PICKS))
        self.assertEqual([item['key'] for item in first['automatic']],
                         [item['key'] for item in self.context(learner_note=NOTE)['retrieval']['items']][:len(first['automatic'])])
        # Fixed value sets are enums, so the model cannot ask for a kind the tool would refuse.
        spec = next(tool for tool in model.bodies[0]['tools'] if tool['function']['name'] == 'search_course')
        self.assertEqual(spec['function']['parameters']['properties']['kind']['enum'], list(agent.KINDS))

    def test_giving_up_a_limit_and_a_failed_call_leave_the_automatic_pick(self):
        none = self.find(ScriptedModel([call('give_up', {'reason': '证据只说明代入错误，之前章节没有相关资料'})]))
        self.assertEqual((none['status'], none['picks'], none['note']), ('none', [], '证据只说明代入错误，之前章节没有相关资料'))
        silent = self.find(ScriptedModel('我觉得 M20 不错。', '就选它。'))
        self.assertEqual(silent['status'], 'unfinished')
        self.assertIn('本次只用自动检索的结果', silent['note'])
        failed = self.find(ScriptedModel(ModelError('timeout', '模型服务超时')))
        self.assertEqual((failed['status'], failed['picks']), ('failed', []))


class SupplementTests(LibraryFixture):
    def test_kept_picks_are_given_as_学情补充_with_their_reason(self):
        automatic = self.context(learner_note=NOTE)['retrieval']['items']
        with self.fixture_db() as conn:
            chosen = next(item for item in engine.candidates(conn, [14, 15, 16]) if item['key'] not in {a['key'] for a in automatic})
        keep = [engine.kept_id(chosen)] + [engine.kept_id(item) for item in automatic]
        record = {'version': agent.VERSION, 'status': 'found'}
        ctx = self.context(learner_note=NOTE, keep_chunks=keep, learner_record=record,
                           supplements={chosen['key']: REASON, automatic[0]['key']: '也是 Agent 选的', 'M11#0': '本课资料'})
        items = {item['key']: item for item in ctx['retrieval']['items']}
        self.assertEqual((items[chosen['key']]['role'], items[chosen['key']]['reason']), (engine.SUPPLEMENT, REASON))
        # An automatic passage the agent also chose keeps what it was found as.
        again = items[automatic[0]['key']]
        self.assertEqual((again['role'], again['also']), (engine.SUPPLEMENT, ['learner']))
        self.assertNotIn('M11#0', items)                          # the lesson's own material is given whole anyway
        self.assertEqual(ctx['retrieval']['learner_agent'], record)
        uses = {m['id']: m['use'] for m in ctx['materials']}
        self.assertEqual(uses[chosen['material_id']], f'学情补充：{REASON}')
        # The lecture model reads the reason as the material's use, under the v2 rules; never the record.
        prepared = prompts.prepare_request(ctx, ctx['topic']['goal'], 'fixture-model')
        system, user = (message['content'] for message in json.loads(prepared.body)['messages'])
        self.assertIn('- 学情补充：<理由>', system)
        self.assertIn('+lecture-retrieval-anchored-v2', prepared.prompt_version)
        sent = json.loads(user)['context']
        self.assertNotIn('retrieval', sent)
        self.assertIn(f'学情补充：{REASON}', [m['use'] for m in sent['materials']])

    def test_a_lecture_frozen_by_the_first_version_keeps_its_rules(self):
        for version, rules in (('anchored-v1', 'lecture-retrieval-anchored-v1'), ('anchored-v2', 'lecture-retrieval-anchored-v2')):
            name = prompts.retrieval_rules_name({'retrieval': {'mode': 'anchored', 'version': version}})
            self.assertEqual(name, rules)
            self.assertTrue((PROMPTS / f'{name}.md').exists())


class JobsTests(unittest.TestCase):
    def wait(self, jobs, identity):
        for _ in range(200):
            job = jobs.get(identity)
            if job['status'] != 'running':
                return job
            time.sleep(0.01)
        self.fail('the run did not finish')

    def test_one_run_per_context_and_a_failed_one_may_start_again(self):
        jobs, release = agent.Jobs(running=1), threading.Event()
        first = jobs.start('k', {'student_id': 1}, lambda: release.wait() and dict(status='found', picks=[], requests=['body']))
        self.assertEqual(jobs.start('k', {'student_id': 1}, lambda: None)['id'], first['id'])
        busy = jobs.start('other', {'student_id': 2}, lambda: None)
        self.assertEqual(busy['status'], 'skipped')
        release.set()
        done = self.wait(jobs, first['id'])
        self.assertEqual(done['status'], 'found')
        self.assertFalse({'key', 'owner', 'requests'} & set(done))
        self.assertEqual(jobs.get(first['id'], full=True)['requests'], ['body'])

        def broken():
            raise RuntimeError('boom')
        with self.assertLogs('agents.retrieval', 'ERROR'):
            failed = jobs.start('bad', {}, broken)
            self.assertEqual(self.wait(jobs, failed['id'])['status'], 'failed')
        again = jobs.start('bad', {}, lambda: dict(status='none', picks=[]))
        self.assertNotEqual(again['id'], failed['id'])

    def test_only_the_newest_finished_runs_are_kept(self):
        jobs = agent.Jobs(keep=2)
        ids = [jobs.start(str(n), {}, lambda: dict(status='none'))['id'] for n in range(3)]
        for identity in ids[1:]:
            self.wait(jobs, identity)
        self.assertIsNone(jobs.get(ids[0]))


class ApiTests(LibraryFixture):
    def setUp(self):
        super().setUp()
        self.jobs = patch.object(module, 'LEARNER_JOBS', agent.Jobs())
        self.ready = patch.object(module.AGENTS, 'ready', lambda kind: (True, ''))
        self.jobs.start()
        self.ready.start()
        self.addCleanup(self.ready.stop)
        self.addCleanup(self.jobs.stop)
        self.model = ScriptedModel([call('search_course', {'query': '条件概率方向'})],
                                   [call('propose', {'passages': [{'key': 'M20#0', 'evidence': EVIDENCE, 'reason': REASON}]})])
        patcher = patch.object(module, 'call_qwen', self.model)
        patcher.start()
        self.addCleanup(patcher.stop)

    def body(self, **changes):
        return {'student_id': 11, 'topic': 'probability_advanced', 'goal': '', 'personalization_mode': 'profile',
                'retrieval_mode': 'anchored', 'learner_note': f'{NAME}总把 P(A|B) 和 P(B|A) 弄反', **changes}

    def run_agent(self, **changes):
        started = self.client.post('/api/retrieval/learner-agent', json=self.body(**changes))
        self.assertEqual(started.status_code, 202)
        for _ in range(500):
            job = self.client.get(f"/api/retrieval/learner-agent/{started.get_json()['id']}").get_json()
            if job['status'] != 'running':
                return job
            time.sleep(0.01)
        self.fail('the run did not finish')

    def test_a_run_finds_passages_without_the_learners_name(self):
        job = self.run_agent()
        self.assertEqual(job['status'], 'found')
        self.assertEqual([pick['key'] for pick in job['picks']], ['M20#0'])
        self.assertNotIn('requests', job)
        self.assertNotIn(NAME, json.dumps(self.model.bodies, ensure_ascii=False) + json.dumps(job, ensure_ascii=False))
        # The same context rejoins the run instead of starting another.
        again = self.client.post('/api/retrieval/learner-agent', json=self.body())
        self.assertEqual((again.status_code, again.get_json()['id']), (202, job['id']))

    def test_runs_that_would_not_help_are_skipped_without_a_model_call(self):
        for changes in ({'retrieval_mode': 'hybrid'}, {'personalization_mode': 'none'}):
            with self.subTest(changes):
                answer = self.client.post('/api/retrieval/learner-agent', json=self.body(**changes))
                self.assertEqual((answer.status_code, answer.get_json()['status']), (200, 'skipped'))
        with patch.object(module.AGENTS, 'ready', lambda kind: (False, '学情检索 Agent 已关闭。')):
            answer = self.client.post('/api/retrieval/learner-agent', json=self.body())
        self.assertEqual(answer.get_json(), {'status': 'skipped', 'note': '学情检索 Agent 已关闭。'})
        nothing = self.run_agent(student_id=13, learner_note='')
        self.assertEqual(nothing['status'], 'skipped')
        self.assertEqual(self.model.bodies, [])
        for bad in ({'student_id': None}, {'class_id': 1}, {'topic': 'missing'}, {'personalization_mode': 'x'}):
            with self.subTest(bad=bad):
                self.assertEqual(self.client.post('/api/retrieval/learner-agent', json=self.body(**bad)).status_code, 400)
        self.assertEqual(self.client.get('/api/retrieval/learner-agent/' + 'a' * 32).status_code, 404)

    def test_a_lecture_freezes_the_picks_it_kept_and_the_steps_taken(self):
        job = self.run_agent()
        pick = job['picks'][0]
        data = dict(self.body(), retrieval_chunk_ids=[pick['id']], learner_agent_id=job['id'])
        _, _, _, ctx, prepared = module.build_job(data)
        item = next(item for item in ctx['retrieval']['items'] if item['key'] == 'M20#0')
        self.assertEqual((item['role'], item['reason']), (engine.SUPPLEMENT, REASON))
        frozen = ctx['retrieval']['learner_agent']
        self.assertEqual(frozen['picks'], [dict(key='M20#0', id=pick['id'], reason=REASON, evidence=EVIDENCE, kept=True)])
        self.assertEqual([entry['tool'] for entry in frozen['agent']['trace']], ['search_course', 'propose'])
        self.assertEqual(len(frozen['requests']), 2)
        self.assertNotIn('learner_agent', json.loads(prepared.body)['messages'][1]['content'])
        # Removed on the page: recorded as found but not kept, and not given.
        _, _, _, dropped, _ = module.build_job(dict(data, retrieval_chunk_ids=[]))
        self.assertEqual(dropped['retrieval']['learner_agent']['picks'][0]['kept'], False)
        self.assertEqual(dropped['retrieval']['items'], [])
        # Another student's lecture, or a run the service no longer has: the passage is kept without a reason.
        for other in (dict(data, student_id=12), dict(data, learner_agent_id='b' * 32)):
            _, _, _, ctx, _ = module.build_job(other)
            self.assertNotIn('learner_agent', ctx['retrieval'])
            self.assertEqual([item['key'] for item in ctx['retrieval']['items']], ['M20#0'])
            self.assertTrue(all(item['role'] != engine.SUPPLEMENT and 'reason' not in item for item in ctx['retrieval']['items']))
        with self.assertRaises(module.JobError):
            module.build_job(dict(data, learner_agent_id='../x'))

    def test_the_runs_request_bodies_do_not_count_against_the_lecture_input_budget(self):
        # A real run sends eight requests of several thousand characters each; the lecture model reads none.
        job = self.run_agent()
        with module.LEARNER_JOBS.lock:
            module.LEARNER_JOBS.jobs[job['id']]['requests'] = [{'sha256': '0' * 64, 'body': 'x' * 9000}] * 8
        data = dict(self.body(), retrieval_chunk_ids=[job['picks'][0]['id']], learner_agent_id=job['id'])
        _, _, _, ctx, _ = module.build_job(data)
        self.assertEqual(len(ctx['retrieval']['learner_agent']['requests']), 8)
        self.assertLess(ctx['input_budget']['context_characters'], 20000)   # 72,000 characters of bodies not counted


if __name__ == '__main__':
    unittest.main()
