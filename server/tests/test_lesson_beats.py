"""Model-adapted slides, version 4: the model writes teaching beats and the program lays them out with the
same planner and renderer as a designed lecture's slides. Fixed test replies, no database and no model call."""
import copy
import json
import unittest
from io import BytesIO

from unittest.mock import patch

from pptx import Presentation

from test_presentations import fixture_context   # first: it puts server/ on the import path
from test_profiles import ProfileDatabaseFixture, module
from lecture.jobs import JobQueue
from llm.qwen import ModelError
from slides import lesson_beats as B
from slides import lesson_layout as L, lesson_slides as LS
from slides.pptkit_export import build_lesson_pptx
from slides import slide_quality as Q
from slides.presentations import build_pptx, parse_deck, prepare_slides
from slides.ppt_templates import available_templates, template_record

BALANCE = {'type': 'balance', 'title': '两边同减 5', 'solution': {'x': 6},
           'steps': [{'left': '2x + 5', 'right': '17', 'note': '原方程'},
                     {'left': '2x', 'right': '12', 'note': '两边同减 5'},
                     {'left': 'x', 'right': '6', 'note': '两边同除以 2'}]}


def beats_deck():
    """Explicit fixed test reply, not an actual model-generated lesson."""
    return dict(
        title='隔离测试：一元一次方程', goals=['能说出等式的两条性质', '能用等式性质解一元一次方程并检验'],
        key_points=['等式两边做相同运算仍然相等'],
        beats=[
            dict(kind='intro', title='天平与等式', points=['天平两边同时加减相同质量，仍然平衡。', '等式就像平衡的天平。'],
                 ask='天平左边拿走 5 克，右边要怎样才能平衡？', expect='右边也拿走 5 克。',
                 talk='这是隔离测试讲稿。先展示天平，再引出等式两边同时进行相同运算的想法。', sources=['M3']),
            dict(kind='concept', title='等式的性质', figure=copy.deepcopy(BALANCE),
                 points=['性质 1：若 $a = b$，则 $a + c = b + c$。', '性质 2：若 $a = b$ 且 $c \\neq 0$，则 $\\frac{a}{c} = \\frac{b}{c}$。',
                         '两边必须做同一种运算 [M3]。'],
                 ask='', expect='', talk='逐条讲解两条性质，强调除数不能为零。', sources=[]),
            dict(kind='example', title='解两步方程', stem='解方程 $2x + 5 = 17$，并检验。',
                 steps=[dict(do='$2x + 5 - 5 = 17 - 5$', why='等式两边同减 5'), dict(do='$2x = 12$', why='化简'),
                        dict(do='$x = 6$', why='等式两边同除以 2')],
                 answer='$x = 6$', check='$2 \\times 6 + 5 = 17$，左右相等。', mistake='只在左边减 5，右边不变。',
                 ask='第一步为什么两边都要减 5？', expect='保持等式成立。', talk='板演每一步并说出依据。', sources=['M3']),
            dict(kind='practice', title='当堂练习', items=[
                dict(title='一步方程', stem='解方程 $x + 7 = 12$。', answer='$x = 5$', level='basic'),
                dict(title='两步方程', stem='解方程 $3x - 4 = 11$。', answer='$x = 5$', level='basic'),
                dict(title='含括号', stem='解方程 $2(x - 1) = 10$。', answer='$x = 6$', level='advanced')],
                ask='', expect='', talk='巡视后讲评第 3 题去括号的符号。', sources=[]),
            dict(kind='summary', title='课堂小结', points=['等式两边做相同运算仍然相等。', '解完方程要代回原方程检验。'],
                 talk='', sources=[])],
        homework=[dict(title='巩固', stem='解方程 $4x + 3 = 19$。', answer='$x = 4$', level='basic'),
                  dict(title='拓展', stem='解方程 $\\frac{x}{3} + 2 = 5$。', answer='$x = 9$', level='advanced')])


def beats_context(template='teaching-blue', count=10):
    ctx = fixture_context()
    record = template_record(template)
    ctx['ppt_export'].update(export_version=B.VERSION, template_id=record['id'], template_sha256=record['sha256'],
                             template_mapping_version=record['mapping_version'], slide_count=count, json_mode=True)
    ctx['topic'] = dict(stage='初中', course='数学', chapter='一元一次方程')
    return ctx


def parsed(deck=None, ctx=None):
    return parse_deck(json.dumps(deck or beats_deck(), ensure_ascii=False), ctx or beats_context())


class BeatsContract(unittest.TestCase):
    def test_a_parsed_deck_reads_back_unchanged(self):
        deck = parsed()
        self.assertEqual(parsed(deck), deck)
        self.assertEqual([beat['kind'] for beat in deck['beats']], ['intro', 'concept', 'example', 'practice', 'summary'])
        self.assertEqual(deck['beats'][1]['figure']['type'], 'balance')
        # A source marker written in the text counts as a source of the beat.
        self.assertEqual(deck['beats'][1]['sources'], ['M3'])

    def test_a_formula_whose_backslash_json_swallowed_is_restored(self):
        text = json.dumps(beats_deck(), ensure_ascii=False).replace('\\\\frac', '\\frac')   # "\f" + "rac"
        self.assertIn('\\frac{a}{c}', parse_deck(text, beats_context())['beats'][1]['points'][1])

    def test_a_rejected_reply_says_which_beat_and_what(self):
        cases = []
        bad = beats_deck(); bad['beats'][2]['kind'] = 'question'; cases.append((bad, '第 3 段的类型 kind 写成了「question」'))
        bad = beats_deck(); bad['beats'][2]['steps'] = []; cases.append((bad, '第 3 段的解答步骤'))
        bad = beats_deck(); bad['beats'][3]['items'][1]['answer'] = ''; cases.append((bad, '第 4 段第 2 题缺少答案'))
        bad = beats_deck(); bad['beats'].append(bad['beats'][0]); cases.append((bad, '最后一段应是全课唯一的小结'))
        bad = beats_deck(); bad['beats'][0]['sources'] = ['M9']; cases.append((bad, '不存在的来源编号 M9'))
        bad = beats_deck(); bad['beats'][0]['points'][0] += ' [V4]'; cases.append((bad, '不存在的来源编号 V4'))
        bad = beats_deck(); bad['goals'] = []; cases.append((bad, '学习目标'))
        bad = beats_deck(); bad['beats'] = bad['beats'][-1:]; cases.append((bad, '教学段应有 2—16 段'))
        for deck, message in cases:
            with self.subTest(message), self.assertRaisesRegex(ModelError, message):
                parsed(deck)
        with self.assertRaisesRegex(ModelError, '有效 JSON'):
            parse_deck('{"title":', beats_context())

    def test_a_formula_written_without_its_dollars_is_still_drawn_as_a_formula(self):
        # Real replies wrote steps as bare LaTeX ("P(D)=P(A_1)\\times ..."); the slide showed the backslashes.
        deck = beats_deck()
        deck['beats'][2]['steps'][0]['do'] = '2x + 5 - 5 = 17 - 5，即 2x\\times 1 = 12'
        deck['beats'][2]['answer'] = 'x = \\frac{12}{2} = 6'
        result = parsed(deck)
        # Only a stretch with a command or a sub/superscript is a formula; plain arithmetic stays text.
        self.assertEqual(result['beats'][2]['steps'][0]['do'], '2x + 5 - 5 = 17 - 5，即 $2x\\times 1 = 12$')
        self.assertEqual(result['beats'][2]['answer'], '$x = \\frac{12}{2} = 6$')
        self.assertEqual(parsed(result), result)
        ctx = beats_context()
        data = build_pptx(result, ctx['ppt_export'], ctx)
        self.assertEqual([i for i in Q.issues(data) if i[0] == 'latex'], [])
        # The check itself: a backslash command drawn on a slide is reported (parse_deck bypassed on purpose).
        raw = copy.deepcopy(result)
        raw['beats'][2]['answer'] = 'x = 12 \\div 2'
        planned = LS.plan(B.design_of(raw), label=raw['title'], frame=L.frame_for(template_record('teaching-blue')))
        self.assertIn('latex', [i[0] for i in Q.issues(build_lesson_pptx(planned, 'teaching-blue'))])

    def test_the_page_count_is_a_target_and_a_figure_that_cannot_be_drawn_is_left_out(self):
        deck = beats_deck()
        deck['beats'][0]['figure'] = {'type': 'pie', 'title': '没有这种图'}
        result = parsed(deck, beats_context(count=6))
        self.assertNotIn('figure', result['beats'][0])
        self.assertGreater(B.plan(result, beats_context(count=6))['visible'], 6)

    def test_the_request_uses_the_v4_prompt(self):
        prepared = prepare_slides(beats_context(), 'fixture')
        self.assertEqual(prepared.prompt_version, 'lecture-ppt-v4+json-v1')
        self.assertIn('教学段', json.loads(prepared.body)['messages'][0]['content'])

    def test_one_beat_is_replaced_and_the_others_stay_exactly(self):
        deck = parsed()
        beat = dict(deck['beats'][1], points=['性质 1：若 $a = b$，则 $a - c = b - c$。'])
        changed = B.replace(json.dumps(beat, ensure_ascii=False), deck, 2, beats_context())
        self.assertEqual(changed['beats'][1]['points'], beat['points'])
        self.assertEqual([b for n, b in enumerate(changed['beats']) if n != 1], [b for n, b in enumerate(deck['beats']) if n != 1])
        for reply in (json.dumps(deck), '[]', json.dumps(dict(beat, kind='summary'))):
            with self.assertRaises(ModelError):
                B.replace(reply, deck, 2, beats_context())


class BeatsDrawn(unittest.TestCase):
    """The beats are drawn by the lesson planner on every template, with its reader checks."""

    @classmethod
    def setUpClass(cls):
        cls.deck = parsed()
        cls.templates = [item['id'] for item in available_templates() if item['semantic']]
        cls.built = {}
        for template in cls.templates:
            ctx = beats_context(template)
            cls.built[template] = (B.plan(cls.deck, ctx), build_pptx(cls.deck, ctx['ppt_export'], ctx))

    def test_pages_are_composed_like_a_designed_lecture(self):
        plan = self.built['teaching-blue'][0]
        self.assertEqual([page['layout'] for page in plan['slides']],
                         ['cover', 'points', 'points', 'figure', 'problems', 'steps', 'problems', 'answers', 'summary',
                          'homework'])
        # The balance figure would not stay readable beside three points: it gets the page after them.
        self.assertEqual(plan['slides'][3]['figure']['type'], 'balance')
        self.assertEqual(plan['slides'][4]['title'], '例1 解两步方程')
        self.assertEqual([row['label'] for row in plan['slides'][7]['rows']], ['练1', '练2', '练3'])
        self.assertEqual(plan['pages']['beat-3'], [5, 6])

    def test_every_template_passes_the_reader_checks(self):
        for template, (plan, data) in self.built.items():
            self.assertEqual(plan['frame'], template)
            self.assertEqual(Q.issues(data), [], template)

    def test_students_see_no_source_marker_or_ai_notice_and_the_notes_carry_it(self):
        for template, (_, data) in self.built.items():
            prs = Presentation(BytesIO(data))
            shown = '\n'.join(shape.text_frame.text for slide in prs.slides for shape in slide.shapes if shape.has_text_frame)
            self.assertNotIn('[M3]', shown)
            self.assertNotIn('AI', shown)
            self.assertNotIn('改编', shown)
            notes = [slide.notes_slide.notes_text_frame.text for slide in prs.slides]
            self.assertIn('来源：讲义 #1 原稿（原稿未审核）。这份课件由模型改编', notes[0])
            self.assertEqual(sum('来源：讲义' in text for text in notes), 1)
            self.assertTrue(any('讲解：板演每一步并说出依据。' in text for text in notes))
            self.assertTrue(any('练3 答案：x = 6' in text for text in notes))


class BeatsRecords(ProfileDatabaseFixture):
    """A new record through the API: queued, checked, previewed, downloaded and edited one beat at a time."""

    def setUp(self):
        super().setUp()
        self.queue = JobQueue(lambda: module.db(), module.execute_job)
        self.queue_patch = patch.object(module, 'TASKS', self.queue)
        self.queue_patch.start()

    def tearDown(self):
        self.queue.wait_idle(10); self.queue.close(); self.queue_patch.stop()

    def run_model(self, replies, post):
        sent = []

        def model(prepared, attempted):
            attempted()
            sent.append(json.loads(prepared.body))
            return module.ModelResult(json.dumps(replies[len(sent) - 1], ensure_ascii=False), {'total_tokens': 15})
        with patch.object(module, 'call_qwen', model):
            response = post()
            self.assertEqual(response.status_code, 202, response.json)
            self.assertTrue(self.queue.wait_idle(15))
        return self.client.get('/api/jobs/' + response.json['id']).json, sent

    def submit(self, *replies, template='teaching-blue'):
        return self.run_model(replies or [beats_deck()], lambda: self.client.post(
            f'/api/lectures/{self.lecture_id}/presentations',
            json=dict(base_revision=0, slide_count=8, template_id=template)))

    def test_a_new_record_is_written_as_beats_and_drawn_by_the_lesson_planner(self):
        job, sent = self.submit()
        self.assertEqual(job['status'], 'succeeded', job)
        self.assertIn('教学段', sent[0]['messages'][0]['content'])
        run = self.client.get(f'/api/generation-runs/{job["run_id"]}').json
        self.assertEqual(run['prompt_version'], 'lecture-ppt-v4+json-v1')
        detail = self.client.get(f'/api/presentations/{job["run_id"]}').json
        self.assertEqual(detail['source']['export_version'], B.VERSION)
        self.assertFalse(detail['source']['aesthetic_review'])
        self.assertEqual(len(detail['deck']['beats']), 5)
        self.assertEqual(detail['visible'], len(detail['pages']))
        self.assertEqual(detail['pages'][0]['layout'], 'cover')
        self.assertEqual(detail['pages'][1]['segment'], 'beat-1')
        self.assertTrue(all(page['svg'].startswith('<svg') for page in detail['pages']))
        download = self.client.get(f'/api/presentations/{job["run_id"]}/download')
        self.assertEqual(download.status_code, 200)
        prs = Presentation(BytesIO(download.data))
        self.assertEqual(len(prs.slides), detail['visible'])
        self.assertEqual(Q.issues(download.data), [])
        self.assertEqual(self.client.post(f'/api/presentations/{job["run_id"]}/aesthetic-review', json={}).status_code, 409)

    def test_a_reply_in_the_old_shape_is_retried_once_with_the_problem_named(self):
        old = dict(title='旧格式', slides=[])
        job, sent = self.submit(old, beats_deck())
        self.assertEqual(job['status'], 'succeeded', job)
        self.assertEqual(len(sent), 2)
        self.assertIn('缺少教学段列表 beats', sent[1]['messages'][-1]['content'])

    def test_one_beat_is_edited_previewed_and_accepted(self):
        job, _ = self.submit(template='notebook')
        parent = job['run_id']
        original = self.client.get(f'/api/presentations/{parent}').json
        beat = dict(original['deck']['beats'][1], points=['若 $a = b$，则 $a - c = b - c$。', '两边必须做同一种运算。'])
        edit, sent = self.run_model([beat], lambda: self.client.post(f'/api/presentations/{parent}/slide-edits', json=dict(
            page=2, instruction='只留两条要点', base_sha256=original['deck_sha256'])))
        self.assertEqual(edit['status'], 'succeeded', edit)
        payload = json.loads(sent[0]['messages'][1]['content'])
        self.assertEqual(payload['target_beat'], original['deck']['beats'][1])
        self.assertNotIn('lecture', payload)
        candidate = edit['run_id']
        self.assertEqual(self.client.get(f'/api/presentations/{candidate}/download').status_code, 409)
        shown = self.client.get(f'/api/presentation-edits/{candidate}').json
        self.assertEqual(shown['after']['points'], beat['points'])
        self.assertEqual(shown['before'], original['deck']['beats'][1])
        # The comparison shows formulas as the slides do.
        self.assertIn('a/c = b/c', shown['shown']['before']['points'][1])
        self.assertNotIn('\\frac', json.dumps(shown['shown'], ensure_ascii=False))
        self.assertEqual(self.client.post(f'/api/presentation-edits/{candidate}/accept').status_code, 200)
        changed = self.client.get(f'/api/presentations/{candidate}').json
        self.assertEqual([b for n, b in enumerate(changed['deck']['beats']) if n != 1],
                         [b for n, b in enumerate(original['deck']['beats']) if n != 1])
        self.assertEqual(self.client.get(f'/api/presentations/{candidate}/download').status_code, 200)
        bad = self.client.post(f'/api/presentations/{parent}/slide-edits', json=dict(
            page=6, instruction='改一下', base_sha256=original['deck_sha256']))
        self.assertEqual(bad.status_code, 400)
