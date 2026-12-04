"""Course knowledge library and recognition contracts; the model and the upload store are fixtures."""
from io import BytesIO
import json
from threading import Lock
from unittest.mock import patch

from test_profiles import ProfileDatabaseFixture, module
from agents import duplicates, knowledgegap
from course.classes import ensure_course_structure, library_ids
from course import knowledge
from course.duplicates import DuplicateChecks
from course.knowledge import (KnowledgeError, KnowledgeQueue, PROMPT_CHARS, blocks, confirmed_items, merge_points,
                              parse_points, plan_segments, strip_furniture, structure)
from llm.qwen import ModelResult

NOTES = '\n'.join([
    '第二章 随机变量与分布', '',
    '2.1.1 Definition of Random Variable', '随机变量是定义在样本空间上的实值函数。' * 12, '',
    '2.1.2 Description of Probability Distribution', '分布律、概率密度与分布函数描述随机变量的取值规律。' * 12, '',
    '2.2 Common Discrete Distributions', '伯努利分布、二项分布与泊松分布；泊松定理给出二项分布的近似。' * 12,
])
UPLOAD = {'id': 'a' * 32, 'title': '第二章讲义', 'filename': 'chapter2.md', 'source_url': '', 'content': NOTES,
          'kind': 'file', 'raw': NOTES.encode()}


def slide_text(n):
    """About 110 characters no other slide repeats, so none of it is taken for page furniture."""
    return f'第{n}页讲解：' + ''.join(chr(0x4E00 + n * 131 + i) for i in range(100))


def deck(count):
    """A PPTX of count slides: slide n is titled 「主题k 第n页」 for k = (n-1)//5 and has notes."""
    from pptx import Presentation
    presentation = Presentation()
    for n in range(1, count + 1):
        slide = presentation.slides.add_slide(presentation.slide_layouts[1])
        slide.shapes.title.text = f'主题{(n - 1) // 5} 第{n}页 {chr(0x9000 + n)}'   # not the same on every slide
        slide.placeholders[1].text = slide_text(n)
        slide.notes_slide.notes_text_frame.text = f'讲第{n}页时提问{chr(0x9100 + n)}'
    buffer = BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def call(name, arguments, ident=None):
    return {'id': ident or f'call-{name}', 'type': 'function',
            'function': {'name': name, 'arguments': json.dumps(arguments, ensure_ascii=False)}}


class RuleTests(ProfileDatabaseFixture):
    def test_pages_keep_headings_drop_running_footers_and_skip_contents_pages(self):
        pages = [('第 1 页', '第二章随机变量与分布\nChapter 2'),
                 ('第 2 页', 'Chapter 2  Random Variables\n• 2.1 Introduction\n• 2.1.1 Definition\n• 2.2 Discrete\nChapter 2')]
        pages += [(f'第 {n} 页', f'{head}\nChapter 2  Page {n}\n正文 {n}') for n, head in
                  enumerate(['2.1 Introduction', '2.1.1 Definition of Random Variable', '', '0.667 0.083 0.250',
                             '2.2 Common Discrete Distributions', '2.1 Introduction'], 3)]
        cleaned = strip_furniture(pages)
        self.assertNotIn('Page', ''.join(text for _, text in cleaned))
        self.assertIn('2.2 Common Discrete Distributions', cleaned[6][1])
        chapter, sections, toc = structure(cleaned)
        self.assertEqual(chapter, '第二章 随机变量与分布')
        self.assertEqual(toc, [2])
        # Pages without a heading (and a row of numbers) continue the section; a repeated number extends it.
        self.assertEqual([(s['number'], s['units']) for s in sections],
                         [('2.1', [3, 8]), ('2.1.1', [4, 6]), ('2.2', [7, 7])])

    def test_a_short_text_keeps_every_section_it_holds(self):
        # The whole file is one block; each heading in it is still its own section, with its number.
        text = '\n\n'.join(['# 第七章 大数定律与中心极限定理', '## 7.1 切比雪夫不等式', '偏离概率的上界。',
                             '## 7.2 大数定律', '样本均值依概率收敛。', '## 7.3 中心极限定理', '标准化的和近似正态。', '## 小结'])
        units = blocks(text)
        self.assertEqual(len(units), 1)
        chapter, sections, _ = structure(units)
        self.assertEqual(chapter, '第七章 大数定律与中心极限定理')
        self.assertEqual([(s['number'], s['title'], s['units']) for s in sections],
                         [('7.1', '切比雪夫不等式', [1, 1]), ('7.2', '大数定律', [1, 1]),
                          ('7.3', '中心极限定理', [1, 1]), ('', '小结', [1, 1])])
        # Markdown headings are the author's own, so a number used once is not taken for a stray value.
        _, sections, _ = structure(blocks('## 1.1 计数原理\n\n## 2.1 随机事件\n\n## 3.1 古典概型'))
        self.assertEqual([s['number'] for s in sections], ['1.1', '2.1', '3.1'])

    def test_model_points_are_clamped_merged_and_invalid_ones_dropped(self):
        chapter, items = parse_points('```json\n' + json.dumps({'chapter': '第二章', 'points': [
            {'name': '随机变量', 'units': [0, 2], 'summary': 's'}, {'name': '随机变量', 'units': [3, 3]},
            {'name': '', 'units': [1, 1]}, {'name': '越界', 'units': [9, 12]}, {'name': '单页', 'units': 4}]},
            ensure_ascii=False) + '\n```', 5)
        self.assertEqual(chapter, '第二章')
        self.assertEqual([(i['name'], i['units']) for i in items], [('随机变量', [1, 3]), ('单页', [4, 4])])
        with self.assertRaises(module.ModelError):
            parse_points('不是 JSON', 5)
        with self.assertRaises(module.ModelError):
            parse_points('{"points": [{"name": "x"}]}', 5)
        # One segment's points are clamped to its own units, and a segment may hold none.
        _, items = parse_points(json.dumps({'points': [{'name': '跨段', 'units': [3, 40]}]}), 30, 21)
        self.assertEqual(items[0]['units'], [21, 30])
        self.assertEqual(parse_points('{"points": []}', 30, 21, allow_empty=True), ('', []))

    def test_there_is_no_limit_on_the_number_of_points(self):
        reply = {'points': [{'name': f'知识点{n}', 'units': [n, n]} for n in range(1, 91)]}
        _, items = parse_points(json.dumps(reply, ensure_ascii=False), 100)
        self.assertEqual(len(items), 90)
        self.assertEqual(len(confirmed_items({'items': items}, 100)), 90)
        self.assertEqual(knowledge.rule_items('第一章', [{'title': f'节{n}', 'number': f'1.{n}', 'units': [n, n]}
                                                          for n in range(1, 81)])[-1]['name'], '节80')
        with self.assertRaises(KnowledgeError):
            confirmed_items({'items': []}, 100)

    def test_long_material_is_read_in_segments_cut_at_headings_or_with_overlap(self):
        units = [(f'第 {n} 页', '内' * 500) for n in range(1, 101)]
        self.assertEqual(plan_segments(units[:40]), [(1, 40)])
        # No headings: about the same size each, two units shared, and a short tail joins the last segment.
        self.assertEqual(plan_segments(units), [(1, 34), (33, 66), (65, 100)])
        # Section headings near the size limit end a segment, with no overlap.
        sections = [{'number': '3.2', 'title': 'b', 'units': [30, 61]}, {'number': '3.3', 'title': 'c', 'units': [62, 100]},
                    {'number': '3.1', 'title': 'a', 'units': [1, 29]}]
        self.assertEqual(plan_segments(units, sections), [(1, 29), (30, 61), (62, 100)])
        # Dense pages: each segment stays within one call's characters, and every unit is read.
        dense = [(f'第 {n} 页', '密' * 3000) for n in range(1, 51)]
        plan = plan_segments(dense)
        self.assertTrue(all(sum(len(t) for _, t in dense[a - 1:b]) <= PROMPT_CHARS for a, b in plan))
        self.assertEqual(set().union(*(range(a, b + 1) for a, b in plan)), set(range(1, 51)))
        self.assertEqual((plan[0][0], plan[-1][1]), (1, 50))

    def test_segments_merge_points_by_name_and_a_far_repeat_keeps_the_first_range(self):
        items = []
        merge_points(items, [dict(name='停等协议', units=[30, 34], summary='', section=''),
                             dict(name='流水线协议', units=[35, 36], summary='s', section='')])
        merge_points(items, [dict(name='流水线协议', units=[35, 40], summary='', section='3.4'),
                             dict(name='停等协议（stop-and-wait）', units=[41, 42], summary='', section=''),
                             dict(name='停等协议', units=[90, 92], summary='复习', section='')])
        self.assertEqual([(i['name'], i['units']) for i in items],
                         [('停等协议', [30, 34]), ('流水线协议', [35, 40]), ('停等协议（stop-and-wait）', [41, 42])])
        self.assertEqual((items[1]['summary'], items[1]['section']), ('s', '3.4'))

    def test_gaps_are_uncovered_runs_with_text_and_not_outline_pages(self):
        text = '正文' * 50
        units = [(f'第 {n} 页', text) for n in range(1, 21)]
        units[4] = ('第 5 页', 'Chapter 3: roadmap\n' + text)
        units[6] = ('第 7 页', '图 3.1')
        units[15] = ('第 16 页', '本章小结\n' + text)
        items = [dict(name='a', units=[1, 3]), dict(name='b', units=[9, 12])]
        runs = knowledgegap.gaps(units, items, toc=[14])
        # 4 alone (5 is a roadmap); 6—8 runs through the nearly empty 7; 14 is contents and 16 a summary.
        self.assertEqual([r['units'] for r in runs], [[4, 4], [6, 8], [13, 13], [15, 15], [17, 20]])
        # Switched off (or no tool calls): the draft stays as it is and says which pages no point covers.
        same, record = knowledgegap.check(units, items, [14], '讲义', call_model=None, gate=Lock(), model='m',
                                          ready=lambda: (False, '知识点补漏 Agent已在设置里关闭。'))
        self.assertIs(same, items)
        self.assertEqual((record['status'], record['gaps'][0], record['actions']), ('skipped', [4, 4], []))
        clean = knowledgegap.check(units[:3], items[:1], [], '讲义', call_model=None, gate=Lock(), model='m', ready=None)[1]
        self.assertEqual(clean['status'], 'clean')

    def test_the_agent_is_given_page_text_and_told_which_pages_repeat(self):
        roadmap = 'Transport layer: roadmap\nTransport-layer services\nMultiplexing and demultiplexing\nConnectionless transport: UDP\n'
        topic = lambda n: chr(0x4E00 + 7 * n)   # each page its own topic, with no digits to blur them
        units = [(f'第 {n} 页', f'主题{topic(n)}\n{topic(n)}的定义\n' + f'{topic(n)}的讲解' * 30) for n in range(1, 31)]
        for n in (2, 12, 22):
            units[n - 1] = (f'第 {n} 页', roadmap + f'Transport Layer: 3-{n}')   # the same slide, its own footer
        units[17] = ('第 18 页', units[5][1])                                     # slide 6 shown again
        units[26] = ('第 27 页', '长页\n' + '很长的正文' * 200)
        items = [dict(name='a', units=[1, 1]), dict(name='b', units=[3, 10]), dict(name='c', units=[13, 17]),
                 dict(name='d', units=[19, 21]), dict(name='e', units=[23, 26]), dict(name='f', units=[29, 30])]
        # Roadmap pages 2, 12 and 22 are only "roadmap" in their title, which the program leaves out of any run.
        runs = knowledgegap.gaps(units, items)
        self.assertEqual([r['units'] for r in runs], [[11, 11], [18, 18], [27, 28]])
        for n in (2, 12, 22):
            units[n - 1] = (f'第 {n} 页', roadmap.replace('roadmap', 'overview') + f'Transport Layer: 3-{n}')
        runs = knowledgegap.gaps(units, items)
        self.assertEqual([r['units'] for r in runs], [[2, 2], [11, 12], [18, 18], [22, 22], [27, 28]])
        self.assertEqual(knowledgegap.repeats(units, [2, 11, 12, 18, 22, 27, 28]), {12: 2, 18: 6, 22: 2})
        draft = knowledgegap.Draft(units, items, runs)
        given = {page['n']: page for gap in knowledgegap.gap_input(units, draft, runs) for page in gap['pages']}
        self.assertTrue(given[2]['text'].startswith('Transport layer: overview'))
        self.assertEqual((given[12]['same_as'], given[12]['same_as_point'], 'text' in given[12]), (2, None, False))
        self.assertEqual((given[18]['same_as'], given[18]['same_as_point']), (6, 'b'))
        self.assertTrue(given[27]['text'].endswith('…（后文略）'))
        self.assertEqual(len(given[27]['text']), knowledgegap.PAGE_CHARS + len('…（后文略）'))
        with patch.object(knowledgegap, 'INPUT_CHARS', 200):   # text stops once the budget is spent
            given = {page['n']: page for gap in knowledgegap.gap_input(units, draft, runs) for page in gap['pages']}
        self.assertEqual(['text' in given[n] for n in (2, 11, 27, 28)], [True, True, False, False])
        self.assertEqual((knowledgegap.limits(3).steps, knowledgegap.limits(9).steps, knowledgegap.limits(15).steps), (16, 22, 34))
        # A gap that only repeats an earlier page (18 is slide 6 again, 22 the roadmap of slide 2) is left out by the
        # program with the page it repeats; 12 repeats too, but 11 beside it is new, so that gap goes to the agent.
        kept, record = knowledgegap.check(units, items, [], '讲义', call_model=None, gate=Lock(), model='m',
                                          ready=lambda: (False, '知识点补漏 Agent已在设置里关闭。'))
        self.assertIs(kept, items)
        self.assertEqual([(a['units'], a['reason'], a['auto']) for a in record['actions']],
                         [([18, 18], '和第 6 页的内容相同', True), ([22, 22], '和第 2 页的内容相同', True)])
        self.assertEqual((record['status'], record['gaps'], record['left']),
                         ('skipped', [[2, 2], [11, 12], [18, 18], [22, 22], [27, 28]], [[2, 2], [11, 12], [27, 28]]))
        # Nothing but repeats: the gaps are settled without asking whether the agent may run.
        only, record = knowledgegap.check(units, [*items, dict(name='g', units=[2, 2]), dict(name='h', units=[11, 12]),
                                                  dict(name='i', units=[27, 28])], [], '讲义',
                                          call_model=None, gate=Lock(), model='m', ready=None)
        self.assertEqual((record['status'], record['left'], [a['units'] for a in record['actions']]),
                         ('finished', [], [[18, 18], [22, 22]]))

    def test_several_gaps_are_skipped_in_one_call_or_none_are(self):
        units = [(f'第 {n} 页', '正文' * 50) for n in range(1, 13)]
        items = [dict(name='a', units=[2, 4]), dict(name='b', units=[6, 9])]
        runs = knowledgegap.gaps(units, items)
        self.assertEqual([r['units'] for r in runs], [[1, 1], [5, 5], [10, 12]])
        draft = knowledgegap.Draft(units, items, runs)
        skip = next(tool for tool in draft.tools() if tool.name == 'skip_pages')
        bad = {'pages': [{'first': 1, 'last': 1, 'reason': '标题页'}, {'first': 3, 'last': 3, 'reason': '不是空缺'}]}
        with self.assertRaises(knowledgegap.ToolError):
            skip.run(bad)
        self.assertEqual(draft.unsettled(), [[1, 1], [5, 5], [10, 12]])
        with self.assertRaises(knowledgegap.ToolError):
            skip.run({'first': 1, 'last': 1, 'reason': '旧的写法'})
        done = skip.run({'pages': [{'first': 1, 'last': 1, 'reason': '标题页'}, {'first': 10, 'last': 12, 'reason': '小结'}]})
        self.assertEqual((done['skipped'], draft.unsettled()), ([[1, 1], [10, 12]], [[5, 5]]))
        self.assertEqual([(a['units'], a['reason']) for a in draft.actions], [([1, 1], '标题页'), ([10, 12], '小结')])
        self.assertEqual(skip.summary(bad, None), '第 1 页：标题页；第 3 页：不是空缺')


class RecognitionFixture(ProfileDatabaseFixture):
    def setUp(self):
        super().setUp()
        with self.fixture_db() as conn:
            ensure_course_structure(conn)
            self.course = conn.execute("SELECT id FROM courses WHERE preset_key='junior-math'").fetchone()['id']
        self.upload = {**UPLOAD, 'course_id': self.course, 'class_id': None}
        self.reader = patch.object(knowledge, 'read_upload', lambda root, uid, raw=False: dict(self.upload) if uid == self.upload['id'] else None)
        self.reader.start()
        self.calls = []
        self.reply = None
        self.queue = KnowledgeQueue(lambda: module.db(), module.DATA, self.model, Lock(), lambda: 'fixture-model')
        self.queue_patch = patch.object(module, 'KNOWLEDGE', self.queue)
        self.queue_patch.start()
        self.offline = patch.object(module, 'call_qwen', side_effect=module.ModelError('test', '隔离测试，不调用模型。'))
        self.offline.start()
        # Each confirmation that creates points queues a duplicate check; the 查重 Agent is off unless a test scripts it.
        self.duplicate_ready, self.duplicate_replies, self.duplicate_calls = (False, '测试中不运行知识点查重 Agent。'), [], []
        self.checks = DuplicateChecks(lambda: module.db(), lambda new, others, dismissed, read, course: duplicates.check(
            new, others, dismissed, read, course, call_model=self.duplicate_model, gate=Lock(), model='fixture-model',
            ready=lambda: self.duplicate_ready))
        self.checks_patch = patch.object(module, 'DUPLICATES', self.checks)
        self.checks_patch.start()

    def tearDown(self):
        self.queue.wait_idle(5)
        self.checks.wait_idle(5)
        self.checks_patch.stop()
        self.queue_patch.stop()
        self.reader.stop()
        self.offline.stop()

    def model(self, prepared, on_attempt):
        on_attempt()
        self.calls.append(prepared)
        if self.reply is None:
            raise module.ModelError('offline', '模型服务不可用')
        return module.ModelResult(json.dumps(self.reply, ensure_ascii=False))

    def duplicate_model(self, prepared, on_attempt):
        on_attempt()
        body = json.loads(prepared.body)
        self.duplicate_calls.append(body)
        reply = self.duplicate_replies.pop(0)
        if callable(reply):    # built from what the agent was given: point ids are known only then
            reply = reply(json.loads(self.duplicate_calls[0]['messages'][1]['content']))
        return ModelResult('', {'total_tokens': 100}, tool_calls=reply)

    def json(self, method, url, body=None, status=200):
        response = getattr(self.client, method)(url, json=body)
        self.assertEqual(response.status_code, status, response.get_json())
        return response.get_json()

    def recognize(self):
        self.json('post', '/api/knowledge/recognize', {'upload_id': self.upload['id']}, 202)
        self.assertTrue(self.queue.wait_idle(10))
        return self.json('get', f"/api/knowledge/drafts/{self.upload['id']}")


class LibraryTests(RecognitionFixture):
    def test_backfill_files_lesson_points_under_their_course(self):
        with self.fixture_db() as conn:
            rows = conn.execute('SELECT id,course_id,chapter FROM knowledge_points ORDER BY id').fetchall()
            self.assertEqual({(r['course_id'], r['chapter']) for r in rows}, {(self.course, '等式与一元一次方程')})
            self.assertEqual(library_ids(conn, self.course), [1, 2, 3])

    def test_model_draft_is_reviewed_then_confirmed_into_the_library_with_source_segments(self):
        self.reply = {'chapter': '第二章 随机变量与分布', 'points': [
            {'name': '随机变量的定义', 'section': '2.1.1', 'units': [1, 2], 'summary': '样本空间上的实值函数'},
            {'name': '泊松分布', 'section': '2.2', 'units': [3, 3], 'summary': '泊松定理'}]}
        detail = self.recognize()
        draft = detail['draft']
        self.assertEqual((draft['status'], draft['method']), ('ready', 'rules+model'))
        self.assertEqual([i['name'] for i in draft['items']], ['随机变量的定义', '泊松分布'])
        body = json.loads(self.calls[0].body)
        self.assertEqual(body['response_format'], {'type': 'json_object'})
        sent = json.loads(body['messages'][1]['content'])
        self.assertEqual([s['number'] for s in sent['sections']], ['2.1.1', '2.1.2', '2.2'])
        # The model sees the library's names so a segment about an existing point reuses its name.
        with self.fixture_db() as conn:
            shelf = [r['name'] for r in conn.execute('SELECT name FROM knowledge_points WHERE id=ANY(%s) ORDER BY position,id',
                                                     (library_ids(conn, self.course),))]
        self.assertEqual(sent['library'], shelf)
        self.assertEqual(self.calls[0].prompt_version, 'knowledge-recognition-v3')
        self.assertNotIn('segment', sent)
        self.assertNotIn('6—25', body['messages'][0]['content'])
        self.assertIn('逐字使用 library 中的名称', body['messages'][0]['content'])
        self.assertTrue(all(u['label'].endswith('段') for u in detail['units']))
        # The teacher renames one point, adds one whose name the library already has, and keeps the other.
        items = [{**draft['items'][0], 'name': '随机变量'}, draft['items'][1],
                 {'name': '两步方程与移项', 'units': [2, 2], 'chapter': '第二章 随机变量与分布'}]
        stale = self.client.post(f"/api/knowledge/drafts/{self.upload['id']}/confirm", json={'items': items, 'version': 'old'})
        self.assertEqual(stale.status_code, 409)
        duplicate = self.client.post(f"/api/knowledge/drafts/{self.upload['id']}/confirm",
                                     json={'items': items + [items[0]], 'version': draft['version']})
        self.assertEqual(duplicate.status_code, 400)
        result = self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm", {'items': items, 'version': draft['version']})
        self.assertEqual((result['created'], result['reused']), (2, 1))
        self.assertEqual(result['items'][2]['knowledge_id'], 3)
        library = self.json('get', f'/api/courses/{self.course}/knowledge')
        names = [p['name'] for p in library['points']]
        self.assertEqual(names[-2:], ['随机变量', '泊松分布'])
        point = library['points'][-1]
        self.assertEqual(point['chapter'], '第二章 随机变量与分布')
        self.assertEqual(point['sources'][0]['source_url'], f"upload:{self.upload['id']}#s3-3")
        self.assertIn('第 3 段', point['sources'][0]['section'])
        self.assertEqual(library['drafts'][0]['status'], 'confirmed')
        with self.fixture_db() as conn:
            content = conn.execute('SELECT content FROM materials WHERE knowledge_id=%s', (point['id'],)).fetchone()['content']
        self.assertTrue(content.startswith('【第 3 段】'))
        self.assertIn('泊松定理', content)
        # Confirming again refreshes the same segments instead of duplicating them.
        again = self.json('get', f"/api/knowledge/drafts/{self.upload['id']}")['draft']
        self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm", {'items': items, 'version': again['version']})
        self.assertEqual(len(self.json('get', f'/api/courses/{self.course}/knowledge')['points'][-1]['sources']), 1)

    def test_model_failure_falls_back_to_section_headings_and_unscoped_uploads_are_refused(self):
        draft = self.recognize()['draft']
        self.assertEqual(draft['method'], 'rules')
        self.assertIn('模型识别未完成', draft['notice'])
        self.assertEqual([i['name'] for i in draft['items']],
                         ['Definition of Random Variable', 'Description of Probability Distribution', 'Common Discrete Distributions'])
        self.assertEqual(draft['items'][0]['chapter'], '第二章 随机变量与分布')
        self.upload['course_id'] = None
        refused = self.client.post('/api/knowledge/recognize', json={'upload_id': self.upload['id']})
        self.assertEqual(refused.status_code, 400)

    def test_lessons_tick_library_points_share_their_materials_and_follow_renames(self):
        point = self.json('post', f'/api/courses/{self.course}/knowledge', {'name': '泊松分布', 'chapter': '第二章'}, 201)['point']
        self.assertEqual(self.client.post(f'/api/courses/{self.course}/knowledge', json={'name': '泊松分布'}).status_code, 409)
        with self.fixture_db() as conn:
            conn.execute('''INSERT INTO materials(id,knowledge_id,title,content,source_title,source_url,section)
                VALUES (900,%s,'泊松分布 · 讲义','泊松定理：n 大 p 小时二项分布近似泊松分布。','ch2.pdf','upload:x#p3-4','')''', (point['id'],))
        lesson = {'course_id': self.course, 'chapter': '第二章', 'title': '泊松分布', 'goal': '理解泊松定理',
                  'task_level': '基础任务', 'student_ids': [1], 'knowledge_ids': [point['id'], 2],
                  'knowledge_names': ['泊松分布', '等式的加减性质', '泊松近似的条件']}
        saved = self.json('post', '/api/course-tasks', lesson, 201)['task']
        self.assertEqual(saved['knowledge_ids'][:3], [point['id'], 2, 1])
        new_point = saved['knowledge_ids'][3]
        self.assertEqual(saved['knowledge_names'][3], '泊松近似的条件')
        with self.fixture_db() as conn:
            self.assertIn(new_point, library_ids(conn, self.course))
        context = module.get_context(1, next(k for k, t in module.topic_catalog().items() if t.get('title') == '泊松分布'))
        self.assertIn('M900', [f"M{m['id']}" for m in context['materials']])
        refused = self.client.post('/api/course-tasks', json={**lesson, 'knowledge_ids': [999]})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(self.client.post('/api/course-tasks', json={**lesson, 'knowledge_ids': [], 'knowledge_names': []}).status_code, 400)
        # Renaming a library point updates the lesson's copy of the name; archiving hides it from the picker only.
        key = next(k for k, t in module.topic_catalog().items() if t.get('title') == '泊松分布')
        self.json('put', f"/api/knowledge/{point['id']}", {'name': '泊松分布（Poisson）'})
        self.assertEqual(module.topic_catalog()[key]['knowledge_names'][0], '泊松分布（Poisson）')
        self.json('put', f"/api/knowledge/{point['id']}", {'archived': True})
        with self.fixture_db() as conn:
            self.assertNotIn(point['id'], library_ids(conn, self.course))
        self.assertIn(point['id'], module.topic_catalog()[key]['knowledge_ids'])
        # Typing the archived name again brings the same point back instead of a duplicate.
        again = self.json('post', '/api/course-tasks', {**lesson, 'title': '复习', 'knowledge_ids': [],
                                                         'knowledge_names': ['泊松分布（Poisson）']}, 201)['task']
        self.assertEqual(again['knowledge_ids'], [point['id']])
        self.assertEqual(self.client.put('/api/knowledge/1', json={'name': '泊松近似的条件'}).status_code, 409)

    def test_names_differing_only_in_width_spacing_or_case_name_one_library_point(self):
        point = self.json('post', f'/api/courses/{self.course}/knowledge', {'name': '泊松分布（Poisson）'}, 201)['point']
        clash = self.json('post', f'/api/courses/{self.course}/knowledge', {'name': '泊松分布 (poisson)'}, status=409)
        self.assertIn('「泊松分布（Poisson）」', clash['error'])
        other = self.json('post', f'/api/courses/{self.course}/knowledge', {'name': '二项分布'}, 201)['point']
        self.json('put', f"/api/knowledge/{other['id']}", {'name': '泊松分布(POISSON)'}, status=409)
        self.json('put', f"/api/knowledge/{point['id']}", {'archived': True})
        self.assertIn('已归档', self.json('post', f'/api/courses/{self.course}/knowledge', {'name': '泊松分布(Poisson)'}, status=409)['error'])
        # A lesson typing the name another way reuses the point (restoring it) under the library spelling.
        lesson = {'course_id': self.course, 'chapter': '第二章', 'title': '泊松分布', 'goal': '理解泊松定理',
                  'task_level': '基础任务', 'student_ids': [1], 'knowledge_ids': [], 'knowledge_names': ['泊松分布(poisson)']}
        self.json('post', '/api/course-tasks', {**lesson, 'knowledge_names': ['A（B）', 'a(b)']}, status=400)
        created = self.json('post', '/api/course-tasks', lesson, 201)
        self.assertEqual((created['task']['knowledge_ids'], created['task']['knowledge_names']), ([point['id']], ['泊松分布（Poisson）']))
        # Editing the lesson and naming a new point keeps the lesson's own key.
        edited = self.json('put', f"/api/course-tasks/{created['key']}",
                           {**lesson, 'revision': 0, 'knowledge_ids': [point['id']], 'knowledge_names': ['泊松近似的条件']})
        self.assertEqual((edited['key'], edited['task']['revision']), (created['key'], 1))
        self.assertEqual([k for k, t in module.topic_catalog().items() if t.get('title') == '泊松分布'], [created['key']])
        # Recognition confirms 「泊松分布(POISSON)」 into the same point and files its segment under the library name.
        self.reply = {'chapter': '第二章 随机变量与分布', 'points': [
            {'name': '泊松分布(POISSON)', 'section': '2.2', 'units': [3, 3], 'summary': '泊松定理'}]}
        detail = self.recognize()
        self.assertIn('泊松分布（Poisson）', detail['library'])
        result = self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm",
                           {'items': detail['draft']['items'], 'version': detail['draft']['version']})
        self.assertEqual((result['created'], result['items'][0]['knowledge_id'], result['items'][0]['name']),
                         (0, point['id'], '泊松分布（Poisson）'))
        with self.fixture_db() as conn:
            title = conn.execute("SELECT title FROM materials WHERE knowledge_id=%s AND source_url LIKE 'upload:%%'",
                                 (point['id'],)).fetchone()['title']
        self.assertTrue(title.startswith('泊松分布（Poisson） · '))

    def test_student_record_in_a_course_lists_library_points(self):
        point = self.json('post', f'/api/courses/{self.course}/knowledge', {'name': '泊松分布'}, 201)['point']
        states = self.json('get', f'/api/students/1/profile?course_id={self.course}')['states']
        self.assertIn(point['id'], [s['id'] for s in states])
        self.assertIn(1, [s['id'] for s in states])

    def test_library_keeps_chapter_order_whatever_the_confirmation_order(self):
        for name, chapter in (('联合分布', '第三章 联合分布'), ('散记', ''), ('泊松分布', '第二章 随机变量与分布'),
                              ('卡方检验', '第十一章 检验')):
            self.json('post', f'/api/courses/{self.course}/knowledge', {'name': name, 'chapter': chapter}, 201)
        names = [p['name'] for p in self.json('get', f'/api/courses/{self.course}/knowledge')['points']]
        self.assertEqual(names, ['等式的加减性质', '等式的乘除性质', '两步方程与移项', '泊松分布', '联合分布', '卡方检验', '散记'])
        with self.fixture_db() as conn:
            self.assertEqual(library_ids(conn, self.course)[3:5], [p for p in [
                conn.execute("SELECT id FROM knowledge_points WHERE name=%s", (n,)).fetchone()['id'] for n in ('泊松分布', '联合分布')]])


class SegmentedRecognitionTests(RecognitionFixture):
    """A 50-slide deck: two segments, a hole the model leaves on slides 21—25, and the 补漏 Agent."""

    def setUp(self):
        super().setUp()
        raw = deck(50)
        self.upload.update(filename='deck.pptx', raw=raw, content='\n'.join(knowledge.slide_texts(raw)))
        self.agent_replies = [
            [call('read_pages', {'first': 21, 'last': 25}, 'r1'), call('list_points', {'first': 21, 'last': 25}, 'r2')],
            [call('extend_point', {'name': '知识点3', 'first': 21, 'last': 21}, 'a1'),
             call('add_point', {'name': '重叠', 'first': 19, 'last': 22, 'summary': '跨到别的知识点'}, 'a2'),
             call('add_point', {'name': '知识点4', 'first': 22, 'last': 24, 'summary': '主题四'}, 'a3'),
             call('finish', {}, 'a4')],
            [call('skip_pages', {'pages': [{'first': 25, 'last': 25, 'reason': '本页只是小结'}]}, 'a5'),
             call('finish', {'note': '补上了主题四'}, 'a6')],
        ]
        self.ready = (True, '')
        self.queue.gap_check = lambda units, items, toc, title: knowledgegap.check(
            units, items, toc, title, call_model=self.model, gate=Lock(), model='fixture-model', ready=lambda: self.ready)

    def model(self, prepared, on_attempt):
        on_attempt()
        self.calls.append(prepared)
        body = json.loads(prepared.body)
        if 'tools' in body:
            return ModelResult('', {'total_tokens': 100}, tool_calls=self.agent_replies.pop(0))
        sent = json.loads(body['messages'][1]['content'])
        first, last = sent['segment']['units']
        # One point per topic of five slides, as far as this segment sees it; topic 4 (slides 21—25) is missed.
        points = [{'name': f'知识点{k}', 'units': [max(first, 5 * k + 1), min(last, 5 * k + 5)], 'summary': f'主题{k}'}
                  for k in range(10) if k != 4 and 5 * k + 1 <= last and 5 * k + 5 >= first]
        return ModelResult(json.dumps({'chapter': '第三章 运输层', 'points': points}, ensure_ascii=False))

    def test_a_deck_is_read_in_parts_and_the_agent_fills_the_hole(self):
        detail = self.recognize()
        draft = detail['draft']
        self.assertEqual(len(detail['units']), 50)
        self.assertTrue(detail['units'][0]['label'] == '第 1 页' and '主题0 第1页' in detail['units'][0]['preview'])
        self.assertEqual([(s['units'], s['status']) for s in draft['segments']], [([1, 25], 'model'), ([24, 50], 'model')])
        recognition = [json.loads(json.loads(c.body)['messages'][1]['content']) for c in self.calls if 'tools' not in json.loads(c.body)]
        self.assertEqual(recognition[1]['segment'], {'index': 2, 'of': 2, 'units': [24, 50], 'total_units': 50})
        self.assertEqual([p['name'] for p in recognition[1]['earlier']], [f'知识点{k}' for k in (0, 1, 2, 3)])
        self.assertEqual([u['n'] for u in recognition[1]['units']][:2], [24, 25])
        self.assertIn('备注：讲第24页时提问' + chr(0x9100 + 24), recognition[1]['units'][0]['text'])
        # The two segments' 知识点9 is one point; the agent widened 知识点3 and added 知识点4 between the others.
        self.assertEqual([(i['name'], i['units'], i['source']) for i in draft['items']][2:6],
                         [('知识点2', [11, 15], 'model'), ('知识点3', [16, 21], 'model'), ('知识点4', [22, 24], 'agent'),
                          ('知识点5', [26, 30], 'model')])
        self.assertEqual(len(draft['items']), 10)
        self.assertIn('延伸到第 16—21 页', draft['items'][3]['note'])
        agent = draft['agent']
        self.assertEqual((agent['status'], agent['gaps'], agent['left']), ('finished', [[21, 25]], []))
        self.assertEqual([a['kind'] for a in agent['actions']], ['extend', 'add', 'skip'])
        self.assertEqual(agent['actions'][2]['reason'], '本页只是小结')
        self.assertIn('补上了主题四', agent['note'])
        errors = [step.get('error') for step in agent['record']['trace']]
        self.assertEqual(errors.count('refused'), 2)   # the overlapping add, and the first finish with slide 25 open
        first_agent = json.loads(next(c.body for c in self.calls if 'tools' in json.loads(c.body)))
        self.assertEqual(json.loads(first_agent['messages'][1]['content'])['gaps'][0]['units'], [21, 25])
        self.assertEqual(draft['progress'], '')
        # The draft list and the confirm step take every point, the agent's too.
        listed = self.json('get', f'/api/courses/{self.course}/knowledge')['drafts'][0]
        self.assertEqual((listed['count'], listed['progress']), (10, ''))
        result = self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm",
                           {'items': draft['items'], 'version': draft['version']})
        self.assertEqual(result['created'], 10)

    def test_with_the_agent_off_the_draft_lists_the_uncovered_pages(self):
        self.ready = (False, '知识点补漏 Agent已在设置里关闭。')
        draft = self.recognize()['draft']
        self.assertNotIn('知识点4', [i['name'] for i in draft['items']])
        self.assertEqual((draft['agent']['status'], draft['agent']['gaps']), ('skipped', [[21, 25]]))
        self.assertFalse(any('tools' in json.loads(c.body) for c in self.calls))

    def test_a_failed_segment_falls_back_to_headings_and_says_where(self):
        replies = iter([module.ModelError('timeout', '模型服务超时')])
        model = self.model

        def flaky(prepared, on_attempt):
            sent = json.loads(json.loads(prepared.body)['messages'][1]['content'])
            if 'tools' not in json.loads(prepared.body) and sent['segment']['index'] == 2:
                raise next(replies)
            return model(prepared, on_attempt)
        self.queue.call_model = flaky
        self.ready = (False, '关闭')
        draft = self.recognize()['draft']
        self.assertEqual(draft['method'], 'rules+model')
        self.assertEqual([s['status'] for s in draft['segments']], ['model', 'rules'])
        self.assertIn('第 2 部分（第 24—50 页）模型识别未完成', draft['notice'])
        self.assertEqual(draft['items'][-1]['name'], '知识点3')
