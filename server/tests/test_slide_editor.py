"""Editing a deck online: segments moved, skipped in the slide show, deleted, edited and added to; a number of pages
aimed for; a model's changes accepted or discarded. The file the download returns, the editor's preview and the
lesson package all follow the latest version; the handout stays as the design made it."""
import copy
import json
import re
import unittest
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

from pptx import Presentation
from psycopg.types.json import Jsonb

from test_lesson_design import CONTEXT, with_notes   # first: it puts server/ on the import path
from test_lesson_beats import beats_deck
from test_profiles import ProfileDatabaseFixture, module
from lecture import design as D
from lecture.jobs import JobQueue
from slides import deck_edits as E, lesson_layout as L, lesson_slides as LS, slide_quality as Q
from slides.ppt_templates import template_record
from slides.pptkit_export import build_lesson_pptx

NS = '{http://schemas.openxmlformats.org/presentationml/2006/main}'


def designed():
    return D.validate(with_notes(), CONTEXT)[0]


def texts(data):
    prs = Presentation(BytesIO(data))
    return [' '.join(shape.text_frame.text for shape in slide.shapes if shape.has_text_frame) for slide in prs.slides]


def state_of(design):
    return dict(segments=E.view(design))


def edited(design, change, pages=None):
    state = copy.deepcopy(state_of(design))
    change(state['segments'])
    segments, _ = E.read_state(design, state)
    return E.diff(design, segments, pages)


def planned(design, edits=None, template='teaching-blue'):
    shown = E.apply(design, edits, keep_names=True) if edits else design
    return LS.fit(shown, (edits or {}).get('pages'), label=shown['title'], frame=L.frame_for(template_record(template)),
                  measure=True)


class EditsOnTheDesign(unittest.TestCase):
    def setUp(self):
        self.design = designed()

    def test_a_deck_nobody_touched_has_no_edits_and_lays_out_as_before(self):
        edits = E.original(self.design)
        self.assertTrue(E.empty(self.design, edits))
        self.assertEqual(planned(self.design, edits)['slides'], planned(self.design)['slides'])

    def test_moved_skipped_deleted_and_edited_segments(self):
        def change(segments):
            segments[0], segments[1] = segments[1], segments[0]          # the example before the notes
            segments[1]['hidden'] = True                                  # the notes skipped in the show
            practice = next(entry for entry in segments if entry['kind'] == 'practice')
            practice['items'][0]['stem'] = '改过的题干：解方程 $2x+1=5$。'
            practice['items'].pop(1)
            practice['items'].append(dict(id='', title='', level='basic', stem='新题：$3x=9$，求 $x$。', steps=[],
                                          answer='$x=3$', check='', mistake=''))
            segments[:] = [entry for entry in segments if entry['kind'] != 'homework']
        edits = edited(self.design, change)
        self.assertEqual(edits['order'], ['S2', 'S1', 'S3'])
        self.assertEqual(edits['hidden'], ['S1'])
        self.assertEqual(edits['items'], {'P1': {'stem': '改过的题干：解方程 $2x+1=5$。'}})
        self.assertEqual([item['id'] for item in edits['added']], ['new-1'])
        self.assertEqual(edits['removed_items'], ['P2'])
        found = E.changes(self.design, edits)
        self.assertEqual(found['removed'], ['homework'])
        self.assertTrue(found['moved'])
        self.assertIn('练1 的文字', found['segments']['S3'])
        self.assertEqual(set(found['segments']['S3']), {'练1 的文字', '新增题目', '删除的题目'})   # no reorder of kept ones
        swapped = E.changes(self.design, edited(self.design, lambda segments: segments[2]['items'].reverse()))
        self.assertEqual(swapped['segments']['S3'], ['题目顺序'])
        deck = planned(self.design, edits)
        layouts = [(page['layout'], page.get('segment'), page.get('hidden', False)) for page in deck['slides']]
        self.assertEqual(layouts[1][1], 'S2')
        self.assertTrue(all(hidden for _, segment, hidden in layouts if segment == 'S1'))
        self.assertNotIn('homework', [layout for layout, _, _ in layouts])
        self.assertEqual(deck['visible'], sum(not hidden for _, _, hidden in layouts))
        self.assertIn('（放映时跳过）', LS.page_range(deck, 'S1'))
        # The handout's names stay: 练2 is gone, 练3 is still 练3, the new problem is 练4.
        names = E.names(E.apply(self.design, edits, keep_names=True))
        self.assertEqual((names['P1'], names['P3'], names['new-1']), ('练1', '练3', '练4'))
        data = build_lesson_pptx(deck, 'teaching-blue')
        prs = Presentation(BytesIO(data))
        shown = [slide._element.get('show') for slide in prs.slides]
        self.assertEqual(shown.count('0'), len([1 for _, segment, _ in layouts if segment == 'S1']))
        joined = ' '.join(texts(data))
        self.assertIn('改过的题干', joined)
        self.assertIn('练4', joined)
        self.assertEqual(Q.issues(data), [])

    def test_aiming_for_fewer_pages_takes_the_steps_in_order(self):
        most = planned(self.design)
        fewest = planned(self.design, edited(self.design, lambda segments: None, pages=3))
        self.assertEqual(fewest['fit']['steps'], list(LS.DENSER))
        self.assertLess(fewest['visible'], most['visible'])
        self.assertEqual(fewest['fit']['fewest'], fewest['visible'])
        one = planned(self.design, edited(self.design, lambda segments: None, pages=most['visible'] - 1))
        self.assertLessEqual(one['visible'], most['visible'] - 1)
        # ...with no more steps than it takes: one step fewer would not have reached the target.
        frame = L.frame_for(template_record('teaching-blue'))
        self.assertGreaterEqual(one['fit']['dense'], 1)
        fewer_steps = LS.plan(self.design, self.design['title'], (), frame, one['fit']['dense'] - 1)
        self.assertGreater(fewer_steps['visible'], most['visible'] - 1)
        # Nothing on the slides is lost: what a step takes off a page is in the speaker notes.
        notes = '\n'.join(page['notes'] for page in fewest['slides'])
        for item in self.design['items']:
            if item['role'] != 'homework':
                self.assertIn(D.labels(self.design)[item['id']], notes)
        for template in ('notebook', 'cinema'):
            data = build_lesson_pptx(planned(self.design, edited(self.design, lambda segments: None, pages=3), template), template)
            self.assertEqual(Q.issues(data), [], template)

    def test_what_a_slide_cannot_take_is_refused_with_every_problem_named(self):
        def change(segments):
            example = next(entry for entry in segments if entry['kind'] == 'example')
            example['items'][0]['steps'] = []
            example['items'][0]['answer'] = ''
            example['points'] = ['引用了不存在的材料 [M999]']
        with self.assertRaises(E.EditError) as caught:
            edited(self.design, change)
        message = str(caught.exception)
        self.assertIn('至少要有一步解答', message)
        self.assertIn('答案', message)
        self.assertIn('M999', message)
        for broken in (lambda s: s.append(copy.deepcopy(s[0])), lambda s: s[0].update(id='S99'),
                       lambda s: s[2]['items'][0].update(id='P9')):
            with self.assertRaises(E.EditError):
                edited(self.design, broken)

    def test_a_bare_formula_is_put_between_dollars_and_an_untouched_one_is_no_change(self):
        edits = edited(self.design, lambda segments: segments[2]['items'][0].update(answer=r'x = \frac{1}{2}'))
        self.assertEqual(edits['items']['P1']['answer'], r'$x = \frac{1}{2}$')
        self.assertEqual(edited(self.design, lambda segments: None)['items'], {})


class EditorRecords(ProfileDatabaseFixture):
    """The editor's API on the two kinds of deck, with a stubbed model."""

    def setUp(self):
        super().setUp()
        self.queue = JobQueue(lambda: module.db(), module.execute_job)
        self.queue_patch = patch.object(module, 'TASKS', self.queue)
        self.queue_patch.start()
        self.design = designed()
        with self.fixture_db() as conn:
            base = module.get_context(2, 'linear')
            context = dict(base, lesson_design=self.design, topic={**base['topic'], **CONTEXT['topic']})
            self.designed_id = conn.execute('''INSERT INTO lectures (student_id,topic,goal,context,content,model,elapsed_seconds,citation_check)
                VALUES (2,%s,%s,%s,%s,'fixture-only',0,%s) RETURNING id''',
                (self.design['title'], '隔离测试：课堂设计', Jsonb(context), '# 隔离课堂设计讲义\n按课堂设计生成 [M3]',
                 Jsonb({'has_citations': True}))).fetchone()['id']

    def tearDown(self):
        self.queue.wait_idle(10); self.queue.close(); self.queue_patch.stop()

    def deck(self, lecture=None, run=None, template=None):
        query = '&'.join(filter(None, [f'run={run}' if run else '', f'template={template}' if template else '']))
        response = self.client.get(f'/api/lectures/{lecture or self.designed_id}/slide-deck?{query}')
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def save(self, state, change, lecture=None, run=None, pages=None, status=200):
        segments = copy.deepcopy(state['segments'])
        change(segments)
        response = self.client.post(f'/api/lectures/{lecture or self.designed_id}/slide-deck/versions', json=dict(
            run_id=run, base_version=state['version']['id'] if state['version'] else None, segments=segments,
            pages=state['target'] if pages is None else pages, template=state['template']))
        self.assertEqual(response.status_code, status, response.json)
        return response.json

    def model(self, reply):
        sent = []

        def answer(prepared, attempted):
            attempted()
            sent.append(json.loads(prepared.body))
            body = reply(json.loads(sent[-1]['messages'][1]['content'])) if callable(reply) else reply
            return module.ModelResult(json.dumps(body, ensure_ascii=False), {'total_tokens': 21})
        return answer, sent

    def candidate(self, job):
        response = self.client.get(f'/api/slide-feedback/{job["run_id"]}')
        self.assertEqual(response.status_code, 200, response.json)
        return response.json

    def ask(self, state, instruction, segment=None, reply=None, lecture=None, run=None):
        answer, sent = self.model(reply)
        with patch.object(module, 'call_qwen', answer):
            response = self.client.post(f'/api/lectures/{lecture or self.designed_id}/slide-deck/feedback', json=dict(
                run_id=run, base_version=state['version']['id'] if state['version'] else None, segment=segment,
                instruction=instruction))
            self.assertEqual(response.status_code, 202, response.json)
            self.assertTrue(self.queue.wait_idle(15))
        return self.client.get('/api/jobs/' + response.json['id']).json, sent

    def test_the_designed_deck_is_edited_downloaded_and_packaged_from_the_latest_version(self):
        first = self.deck()
        self.assertIsNone(first['version'])
        self.assertTrue(first['handout'])
        self.assertEqual([entry['id'] for entry in first['segments']], ['S1', 'S2', 'S3', 'homework'])
        self.assertTrue(all(page['svg'].startswith('<svg') for page in first['pages']))
        original = self.client.get(f'/api/lectures/{self.designed_id}/lesson-slides/download').data

        def change(segments):
            segments[2]['items'][0]['stem'] = '老师改过的练习：解方程 $4x=8$。'
            segments[1]['hidden'] = True
            del segments[3]
        saved = self.save(first, change)
        self.assertEqual(len(saved['versions']), 1)
        self.assertEqual([entry['id'] for entry in saved['removed']], ['homework'])
        self.assertIn('S3', saved['changed'])
        self.assertTrue(any(page['hidden'] for page in saved['pages']))
        download = self.client.get(f'/api/lectures/{self.designed_id}/lesson-slides/download').data
        self.assertNotEqual(texts(download), texts(original))
        self.assertIn('老师改过的练习', ' '.join(texts(download)))
        self.assertNotIn('课后作业', ' '.join(texts(download)))
        self.assertEqual(len(Presentation(BytesIO(download)).slides), len(saved['pages']))
        outline = self.client.get(f'/api/lectures/{self.designed_id}/lesson-slides').json
        self.assertEqual(len(outline['pages']), len(saved['pages']))
        # The package: the slides of the latest version, the handout as the design made it, the book saying where they differ.
        archive = ZipFile(BytesIO(self.client.get(f'/api/lectures/{self.designed_id}/package?slides=teaching-blue').data))
        names = archive.namelist()
        self.assertEqual(texts(archive.read(next(name for name in names if name.endswith('.pptx')))), texts(download))
        book = self.client.get(f'/api/lectures/{self.designed_id}/package?format=md&slides=teaching-blue').get_data(as_text=True)
        self.assertIn('与学案不同', book)
        self.assertIn('放映时跳过', book)
        handout = self.client.get(f'/api/lectures/{self.designed_id}/package?format=handout').data
        self.assertNotIn('老师改过的练习', ''.join(texts_of_docx(handout)))
        # A second editor that opened the first version cannot overwrite the second.
        self.save(first, lambda segments: None, status=409)
        # Fewer pages, then back to the original.
        fewer = self.save(saved, lambda segments: None, pages=3)
        self.assertEqual(fewer['target'], 3)
        self.assertLess(fewer['visible'], saved['visible'])
        self.assertTrue(fewer['fit']['steps'])
        back = self.client.post(f'/api/lectures/{self.designed_id}/slide-deck/versions', json=dict(
            base_version=fewer['version']['id'], restore=0)).json
        self.assertEqual(back['changed'], {})
        self.assertEqual(len(back['versions']), 3)
        self.assertEqual(texts(self.client.get(f'/api/lectures/{self.designed_id}/lesson-slides/download').data), texts(original))
        again = self.client.post(f'/api/lectures/{self.designed_id}/slide-deck/versions', json=dict(
            base_version=back['version']['id'], restore=saved['version']['id'])).json
        self.assertIn('S3', again['changed'])
        # A lecture without a design has no deck to edit here.
        self.assertEqual(self.client.get(f'/api/lectures/{self.lecture_id}/slide-deck').status_code, 409)

    def test_a_model_changes_one_segment_and_the_teacher_accepts_or_discards(self):
        state = self.deck()

        def rewrite(payload):
            target = payload['target_segment']
            self.assertEqual(payload['task'], 'segment')
            self.assertTrue(payload['handout'])
            target['items'][0]['stem'] = '模型换的练习：解方程 $5x=15$。'
            target['items'][0]['answer'] = '$x=3$'
            return dict(segment=target)
        job, sent = self.ask(state, '把第一道练习换成更简单的', segment='S3', reply=rewrite)
        self.assertEqual(job['status'], 'succeeded', job)
        self.assertTrue(job['ppt_generation'])
        self.assertIn('按意见修改一份授课课件', sent[0]['messages'][0]['content'])
        candidate = self.candidate(job)
        self.assertEqual(candidate['changed'], ['S3'])
        self.assertEqual(candidate['after'][0]['items'][0]['stem'], '模型换的练习：解方程 $5x=15$。')
        self.assertIsNone(self.deck()['version'])                 # nothing changes before the teacher decides
        # The run is not listed as a deck of its own.
        listed = self.client.get(f'/api/lectures/{self.designed_id}/presentations').json['presentations']
        self.assertEqual(listed, [])
        self.assertEqual(self.client.get(f'/api/presentations/{job["run_id"]}').status_code, 404)
        accepted = self.client.post(f'/api/slide-feedback/{job["run_id"]}/accept')
        self.assertEqual(accepted.status_code, 200, accepted.json)
        now = self.deck()
        self.assertIn('按意见修改「当堂练习」', now['version']['note'])
        self.assertIn('S3', now['changed'])
        self.assertIn('模型换的练习', ' '.join(texts(self.client.get(f'/api/lectures/{self.designed_id}/lesson-slides/download').data)))
        self.assertEqual(self.client.post(f'/api/slide-feedback/{job["run_id"]}/discard').status_code, 409)
        # A candidate written for an older version cannot be accepted once the deck has changed.
        stale, _ = self.ask(now, '再改一次', segment='S3', reply=rewrite)
        self.save(now, lambda segments: segments[0].update(title='老师先改了标题'))
        refused = self.client.post(f'/api/slide-feedback/{stale["run_id"]}/accept')
        self.assertEqual(refused.status_code, 409)
        self.assertIn('重新提一次意见', refused.json['error'])
        discarded = self.client.post(f'/api/slide-feedback/{stale["run_id"]}/discard')
        self.assertEqual(discarded.json['state'], 'discarded')

    def test_a_model_changes_the_whole_deck_and_a_bad_answer_is_retried_once(self):
        state = self.deck()
        replies = []

        def whole(payload):
            self.assertEqual(payload['task'], 'deck')
            replies.append(1)
            if len(replies) == 1:
                return dict(segments=[dict(payload['segments'][0], id='S42')])     # an unknown segment
            segments = [entry for entry in payload['segments'] if entry['kind'] != 'homework']
            segments[0]['points'] = segments[0]['points'][:2]
            return dict(segments=segments)
        job, sent = self.ask(state, '删掉课后作业，导入的要点只留两条', reply=whole)
        self.assertEqual(job['status'], 'succeeded', job)
        self.assertEqual(len(sent), 2)
        self.assertIn('不能新增环节', sent[1]['messages'][-1]['content'])
        candidate = self.candidate(job)
        self.assertIn('homework', candidate['changed'])
        self.assertEqual(self.client.post(f'/api/slide-feedback/{job["run_id"]}/accept').status_code, 200)
        now = self.deck()
        self.assertEqual([entry['id'] for entry in now['removed']], ['homework'])
        self.assertTrue(now['version']['note'].startswith('按意见修改整份课件：'))

    def test_a_model_adapted_deck_is_edited_the_same_way(self):
        answer, _ = self.model(beats_deck())
        with patch.object(module, 'call_qwen', answer):
            job = self.client.post(f'/api/lectures/{self.lecture_id}/presentations',
                                   json=dict(base_revision=0, slide_count=8, template_id='notebook')).json
            self.assertTrue(self.queue.wait_idle(15))
        run = self.client.get('/api/jobs/' + job['id']).json['run_id']
        state = self.deck(self.lecture_id, run, template='teaching-blue')
        self.assertEqual((state['kind'], state['template'], state['handout']), ('beats', 'notebook', False))
        before = self.client.get(f'/api/presentations/{run}/download').data

        def change(segments):
            segments[0], segments[1] = segments[1], segments[0]
            next(entry for entry in segments if entry['kind'] == 'summary')['points'] = ['老师自己写的要点。']
        saved = self.save(state, change, lecture=self.lecture_id, run=run)
        self.assertEqual(saved['segments'][0]['id'], 'beat-2')
        after = self.client.get(f'/api/presentations/{run}/download').data
        self.assertNotEqual(texts(before), texts(after))
        self.assertIn('老师自己写的要点', ' '.join(texts(after)))
        detail = self.client.get(f'/api/presentations/{run}').json
        self.assertEqual(len(detail['pages']), len(saved['pages']))
        self.assertEqual(Q.issues(after), [])
        # The design deck of another lecture is not this one's.
        self.assertEqual(self.client.get(f'/api/lectures/{self.designed_id}/slide-deck?run={run}').status_code, 404)

    def test_deleting_the_lecture_deletes_its_versions(self):
        state = self.deck()
        self.save(state, lambda segments: segments[0].update(title='改过'))
        self.assertEqual(self.client.post(f'/api/lectures/{self.designed_id}/delete').status_code, 200)
        with self.fixture_db() as conn:
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM slide_versions').fetchone()['n'], 0)


def texts_of_docx(data):
    with ZipFile(BytesIO(data)) as package:
        return re.findall(r'<w:t[^>]*>([^<]*)</w:t>', package.read('word/document.xml').decode('utf-8'))


if __name__ == '__main__':
    unittest.main()
