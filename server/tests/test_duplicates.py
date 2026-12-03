"""知识点查重: the agent's tools and fallback, the check a confirmation starts, merging two points, and
deleting a point nothing uses."""
import json
from threading import Lock
import unittest

from psycopg.types.json import Jsonb

from test_knowledge import RecognitionFixture, call
from agents import duplicates
from agents.loop import ToolError
from course.duplicates import FAILED, start_check
from llm.qwen import ModelResult

NEW = [{'id': 10, 'name': '检验和（Internet Checksum）', 'chapter': '第六章 链路层', 'summary': '差错检测'},
       {'id': 11, 'name': 'Traceroute原理', 'chapter': '第一章 概述', 'summary': ''}]
OTHERS = [{'id': 1, 'name': '因特网校验和（internet  checksum）', 'chapter': '第三章 运输层', 'summary': '运输层差错检测'},
          {'id': 2, 'name': 'Traceroute测量工具', 'chapter': '第一章 概述', 'summary': ''},
          {'id': 3, 'name': 'HTTP/2', 'chapter': '第二章 应用层', 'summary': ''}]


class Scripted:
    def __init__(self, *replies):
        self.replies, self.bodies = list(replies), []

    def __call__(self, prepared, on_attempt):
        on_attempt()
        self.bodies.append(json.loads(prepared.body))
        reply = self.replies.pop(0)
        if isinstance(reply, str):
            return ModelResult(reply, {'total_tokens': 100})
        return ModelResult('', {'total_tokens': 100}, tool_calls=reply)


class AgentTests(unittest.TestCase):
    def check(self, model, ready=(True, ''), new=NEW, others=OTHERS, dismissed=frozenset()):
        return duplicates.check(new, others, dismissed, lambda ids: {}, '计算机网络', call_model=model, gate=Lock(),
                                model='fixture-model', ready=lambda: ready)

    def test_names_with_other_numbers_or_only_generic_words_in_common_are_not_alike(self):
        self.assertEqual(duplicates.likeness(NEW[0]['name'], OTHERS[0]['name']), 1.0)     # the same bracketed term
        self.assertGreaterEqual(duplicates.likeness('Traceroute原理', 'Traceroute测量工具'), 0.6)
        self.assertEqual(duplicates.likeness('HTTP/1.1', 'HTTP/2'), 0.0)
        self.assertEqual(duplicates.likeness('IPv4数据报格式', 'IPv6数据报格式'), 0.0)
        self.assertLess(duplicates.likeness('TCP拥塞控制', 'TCP慢启动'), 0.6)
        self.assertEqual(duplicates.guesses(NEW, OTHERS),
                         [{'point_id': 10, 'other_id': 1, 'reason': '名称相近'}, {'point_id': 11, 'other_id': 2, 'reason': '名称相近'}])
        said = {duplicates.pair_key('Traceroute原理', 'Traceroute测量工具')}
        self.assertEqual([g['point_id'] for g in duplicates.guesses(NEW, OTHERS, said)], [10])
        # A new point is compared with the new points before it too.
        batch = [{'id': 20, 'name': 'Traceroute测量工具'}, {'id': 21, 'name': 'Traceroute原理'}]
        self.assertEqual(duplicates.guesses(batch, []), [{'point_id': 21, 'other_id': 20, 'reason': '名称相近'}])

    def test_each_flag_pairs_a_new_point_with_another_once_with_a_reason(self):
        said = {duplicates.pair_key('Traceroute原理', 'Traceroute测量工具')}
        sources = {1: [{'section': '第 3 页', 'content': '校' * 700}]}
        review = duplicates.Review(NEW, OTHERS, said, lambda ids: {i: sources.get(i, []) for i in ids})
        refused = [
            {'pairs': [{'point_id': 1, 'other_id': 10, 'reason': '同一个'}]},                 # point_id is not new
            {'pairs': [{'point_id': 10, 'other_id': 10, 'reason': '同一个'}]},
            {'pairs': [{'point_id': 10, 'other_id': 99, 'reason': '同一个'}]},
            {'pairs': [{'point_id': 10, 'other_id': 1, 'reason': ''}]},
            {'pairs': [{'point_id': 10, 'other_id': 1, 'reason': '长' * 81}]},
            {'pairs': [{'point_id': 11, 'other_id': 2, 'reason': '同一个工具'}]},             # the teacher said these differ
            {'pairs': [{'point_id': 10, 'other_id': 1, 'reason': '同一个'}, {'point_id': 10, 'other_id': 3, 'reason': '又一个'}]},
            {'pairs': []},
        ]
        for arguments in refused:
            with self.assertRaises(ToolError, msg=arguments):
                review.flag(arguments)
        self.assertEqual(review.pairs(), [])      # a refused call keeps none of its pairs
        self.assertEqual(review.flag({'pairs': [{'point_id': 10, 'other_id': 1, 'reason': ' 都讲因特网检验和 '}]}),
                         {'flagged': [[10, 1]], 'total': 1})
        with self.assertRaises(ToolError):
            review.flag({'pairs': [{'point_id': 10, 'other_id': 2, 'reason': '再标一次'}]})
        self.assertEqual(review.pairs(), [{'point_id': 10, 'other_id': 1, 'reason': '都讲因特网检验和'}])
        # Within the batch, the reverse of a flagged pair is the same pair.
        both = duplicates.Review([{'id': 20, 'name': '甲'}, {'id': 21, 'name': '乙'}], [], set(), lambda ids: {})
        both.flag({'pairs': [{'point_id': 21, 'other_id': 20, 'reason': '同一个'}]})
        with self.assertRaises(ToolError):
            both.flag({'pairs': [{'point_id': 20, 'other_id': 21, 'reason': '同一个'}]})
        with self.assertRaises(ToolError):
            review.read({'ids': [1, 2, 3, 10, 11, 1, 2]})
        with self.assertRaises(ToolError):
            review.read({'ids': [99]})
        read = review.read({'ids': [1, 11]})['points']
        self.assertEqual([p['name'] for p in read], [OTHERS[0]['name'], 'Traceroute原理'])
        self.assertEqual(len(read[0]['sources'][0]['text']), duplicates.READ_CHARS + len('…（后文略）'))
        self.assertEqual(read[1]['sources'], [])

    def test_the_agent_flags_pairs_and_without_it_name_guesses_come_unticked(self):
        model = Scripted([call('flag_duplicates', {'pairs': [{'point_id': 10, 'other_id': 1, 'reason': '都是因特网检验和'}]}, 'f1'),
                          call('finish', {'note': '只有检验和重复'}, 'f2')])
        pairs, record = self.check(model)
        self.assertEqual(pairs, [{'point_id': 10, 'other_id': 1, 'reason': '都是因特网检验和', 'suggested': True}])
        self.assertEqual((record['status'], record['note'], record['points']), ('finished', '只有检验和重复', 2))
        sent = json.loads(model.bodies[0]['messages'][1]['content'])
        self.assertEqual(([p['id'] for p in sent['new']], [p['id'] for p in sent['library']], sent['library_total']),
                         ([10, 11], [1, 2, 3], 3))
        self.assertIn('宁缺毋滥', model.bodies[0]['messages'][0]['content'])
        # Switched off: the program's guesses, unticked, and the reason why.
        pairs, record = self.check(Scripted(), ready=(False, '知识点查重 Agent已在设置里关闭。'))
        self.assertEqual([(p['point_id'], p['other_id'], p['suggested']) for p in pairs], [(10, 1, False), (11, 2, False)])
        self.assertEqual((record['status'], record['note']), ('skipped', '知识点查重 Agent已在设置里关闭。'))
        # A model that does not call tools: the guesses as well, with what went wrong.
        pairs, record = self.check(Scripted('我觉得没有重复。', '确实没有。'))
        self.assertEqual((len(pairs), record['status']), (2, 'skipped'))
        self.assertIn('没有完成', record['note'])
        self.assertIn('trace', record['record'])
        # Nothing to compare: the agent is not asked whether it may run.
        asked = []
        pairs, record = duplicates.check(NEW[:1], [], set(), lambda ids: {}, '课程', call_model=Scripted(), gate=Lock(),
                                         model='m', ready=lambda: asked.append(1) or (True, ''))
        self.assertEqual((pairs, record['status'], asked), ([], 'clean', []))


class CheckTests(RecognitionFixture):
    POINTS = {'chapter': '第二章 随机变量与分布', 'points': [
        {'name': '随机变量的定义', 'section': '2.1.1', 'units': [1, 2], 'summary': '样本空间上的实值函数'},
        {'name': '泊松分布', 'section': '2.2', 'units': [3, 3], 'summary': '泊松定理'}]}

    def add(self, name, chapter='', summary=''):
        return self.json('post', f'/api/courses/{self.course}/knowledge', {'name': name, 'chapter': chapter, 'summary': summary},
                         201)['point']['id']

    def confirm(self):
        """Recognize the upload as POINTS, confirm it and wait for the check it starts."""
        self.reply = self.POINTS
        draft = self.recognize()['draft']
        result = self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm",
                           {'items': draft['items'], 'version': draft['version']})
        self.assertTrue(self.checks.wait_idle(10))
        return result, {i['name']: i['knowledge_id'] for i in result['items']}

    def pairs(self):
        return self.json('get', f'/api/courses/{self.course}/knowledge/duplicates')

    def decide(self, *decisions, status=200):
        return self.json('post', f'/api/courses/{self.course}/knowledge/duplicates', {'decisions': list(decisions)}, status)

    def test_confirming_new_points_starts_a_check_that_lists_what_the_agent_flagged(self):
        library = self.add('随机变量的概念', '第二章', '取值随试验结果而定的量')
        self.duplicate_ready = (True, '')
        ids = lambda sent: {p['name']: p['id'] for p in sent['new'] + sent['library']}
        self.duplicate_replies = [
            lambda sent: [call('read_points', {'ids': [ids(sent)['随机变量的定义'], library]}, 'd1')],
            lambda sent: [call('flag_duplicates', {'pairs': [{'point_id': ids(sent)['随机变量的定义'], 'other_id': library,
                                                              'reason': '都讲随机变量是什么'}]}, 'd2'),
                          call('finish', {'note': '找到一组'}, 'd3')]]
        result, made = self.confirm()
        self.assertIsInstance(result['check'], int)
        sent = json.loads(self.duplicate_calls[0]['messages'][1]['content'])
        self.assertEqual([p['name'] for p in sent['new']], ['随机变量的定义', '泊松分布'])
        self.assertIn('随机变量的概念', [p['name'] for p in sent['library']])
        read = next(m for m in self.duplicate_calls[1]['messages'] if m['role'] == 'tool')['content']
        self.assertIn('随机变量是定义在样本空间上的实值函数', read)
        found = self.pairs()
        self.assertEqual((found['checking'], found['pending'], found['failed']), (False, 1, None))
        pair = found['pairs'][0]
        self.assertEqual((pair['point']['name'], pair['other']['name'], pair['reason'], pair['suggested'], pair['other_new']),
                         ('随机变量的定义', '随机变量的概念', '都讲随机变量是什么', True, False))
        self.assertEqual(pair['point']['id'], made['随机变量的定义'])
        self.assertTrue(pair['point']['sources'] and not pair['other']['sources'])
        self.assertEqual((found['check']['agent']['status'], found['check']['agent']['note']), ('finished', '找到一组'))
        self.assertEqual(self.json('get', f'/api/courses/{self.course}/knowledge')['duplicates'],
                         {'checking': False, 'pending': 1, 'failed': None})
        # Confirming again creates nothing new, so nothing is checked.
        again = self.json('get', f"/api/knowledge/drafts/{self.upload['id']}")['draft']
        self.assertIsNone(self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm",
                                    {'items': again['items'], 'version': again['version']})['check'])

    def test_a_pair_said_to_differ_is_not_offered_again(self):
        self.add('泊松分布律')
        self.confirm()
        found = self.pairs()
        self.assertEqual([(p['point']['name'], p['other']['name'], p['suggested'], p['reason']) for p in found['pairs']],
                         [('泊松分布', '泊松分布律', False, '名称相近')])
        self.assertEqual(found['check']['agent']['status'], 'skipped')
        self.assertEqual(self.decide({'id': found['pairs'][0]['id'], 'action': 'dismiss'}),
                         {'merged': 0, 'dismissed': 1, 'skipped': 0})
        point = found['pairs'][0]['point']['id']
        with self.fixture_db() as conn:
            check = start_check(conn, self.course, '', [point])
        self.checks.submit(check)
        self.assertTrue(self.checks.wait_idle(10))
        self.assertEqual(self.pairs()['pending'], 0)
        # A pair already decided, or not this course's, is skipped; an unknown action is refused.
        self.assertEqual(self.decide({'id': found['pairs'][0]['id'], 'action': 'merge'})['skipped'], 1)
        self.decide({'id': found['pairs'][0]['id'], 'action': 'delete'}, status=400)
        self.decide(status=400)

    def test_a_merge_moves_everything_onto_the_kept_point(self):
        library = self.add('随机变量的概念', '第二章')
        result, made = self.confirm()
        drop, poisson = made['随机变量的定义'], made['泊松分布']
        pair = self.pairs()['pairs'][0]
        self.assertEqual((pair['point']['id'], pair['other']['id'], pair['suggested']), (drop, library, False))
        copy = self.add('随机变量的定义（副本）')    # before the rows below: adding a point locks the table
        with self.fixture_db() as conn:
            passage = conn.execute('SELECT * FROM materials WHERE knowledge_id=%s', (drop,)).fetchone()
            next_id = conn.execute('SELECT max(id)+1 AS n FROM materials').fetchone()['n']
            # The kept point already has the same passage; the dropped one has a second passage with a search chunk.
            conn.execute('INSERT INTO materials(id,knowledge_id,title,content,source_title,source_url,section) VALUES '
                         '(%s,%s,%s,%s,%s,%s,%s),(%s,%s,%s,%s,%s,%s,%s)',
                         (next_id, library, '随机变量的概念 · 第二章讲义', passage['content'], passage['source_title'],
                          passage['source_url'], passage['section'],
                          next_id + 1, drop, '随机变量的定义 · 补充', '补充说明', '补充', 'manual:extra', '补充'))
            conn.execute('''INSERT INTO material_chunks(material_id,knowledge_id,chunk_index,title,source_title,source_url,section,
                content,char_length,content_sha256,embed_model,embedding) VALUES (%s,%s,0,'t','s','manual:extra','补充','补充说明',4,'x','m',%s)''',
                         (next_id + 1, drop, [0.1]))
            students = [r['id'] for r in conn.execute('SELECT id FROM students ORDER BY id LIMIT 2')]
            conn.execute("DELETE FROM student_knowledge WHERE knowledge_id IN (%s,%s)", (library, drop))
            conn.execute('''INSERT INTO student_knowledge(student_id,knowledge_id,state,evidence) VALUES
                (%s,%s,'mastered','会'),(%s,%s,'needs_support','不会'),(%s,%s,'partial','部分')''',
                         (students[0], library, students[0], drop, students[1], drop))
            conn.execute('''INSERT INTO learning_evidence(student_id,knowledge_id,source,task_content,performance,recorder)
                VALUES (%s,%s,'homework','作业','错','教师')''', (students[0], drop))
            conn.execute('INSERT INTO knowledge_aliases(knowledge_id,canonical_id) VALUES (%s,%s)', (copy, drop))
            conn.execute('INSERT INTO course_tasks(key,payload) VALUES (%s,%s)', ('merge-lesson', Jsonb({
                'course_id': self.course, 'student_ids': [], 'knowledge_ids': [drop, library, poisson],
                'knowledge_names': ['随机变量的定义', '随机变量的概念', '泊松分布']})))
            # A later check said 泊松分布 repeats the dropped point; that pair follows the merge.
            conn.execute('''INSERT INTO knowledge_duplicates(check_id,course_id,point_id,other_id,point_name,other_name,reason)
                VALUES (%s,%s,%s,%s,'泊松分布','随机变量的定义','测试')''', (pair['check_id'], self.course, poisson, drop))
        self.assertEqual(self.decide({'id': pair['id'], 'action': 'merge'}), {'merged': 1, 'dismissed': 0, 'skipped': 0})
        with self.fixture_db() as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM knowledge_points WHERE id=%s', (drop,)).fetchone())
            kept = conn.execute('SELECT name,chapter FROM knowledge_points WHERE id=%s', (library,)).fetchone()
            self.assertEqual(dict(kept), {'name': '随机变量的概念', 'chapter': '第二章'})
            materials = conn.execute('SELECT id,title,source_url FROM materials WHERE knowledge_id=%s ORDER BY id', (library,)).fetchall()
            self.assertEqual([(m['id'], m['title']) for m in materials],
                             [(next_id, '随机变量的概念 · 第二章讲义'), (next_id + 1, '随机变量的概念 · 补充')])
            self.assertIsNone(conn.execute('SELECT 1 FROM materials WHERE id=%s', (passage['id'],)).fetchone())
            self.assertEqual(conn.execute('SELECT knowledge_id FROM material_chunks WHERE material_id=%s', (next_id + 1,)).fetchone()['knowledge_id'], library)
            records = conn.execute('SELECT student_id,state FROM student_knowledge WHERE knowledge_id=%s ORDER BY student_id', (library,)).fetchall()
            self.assertEqual([(r['student_id'], r['state']) for r in records], [(students[0], 'mastered'), (students[1], 'partial')])
            self.assertEqual(conn.execute('SELECT knowledge_id FROM learning_evidence WHERE student_id=%s AND task_content=%s',
                                          (students[0], '作业')).fetchone()['knowledge_id'], library)
            self.assertEqual(conn.execute('SELECT canonical_id FROM knowledge_aliases WHERE knowledge_id=%s', (copy,)).fetchone()['canonical_id'], library)
            lesson = conn.execute("SELECT payload,revision FROM course_tasks WHERE key='merge-lesson'").fetchone()
            self.assertEqual((lesson['payload']['knowledge_ids'], lesson['payload']['knowledge_names'], lesson['revision']),
                             ([library, poisson], ['随机变量的概念', '泊松分布'], 1))
            waiting = conn.execute("SELECT point_id,other_id,status FROM knowledge_duplicates WHERE course_id=%s ORDER BY id", (self.course,)).fetchall()
            self.assertEqual([(r['point_id'], r['other_id'], r['status']) for r in waiting],
                             [(drop, library, 'merged'), (poisson, library, 'pending')])
        # Confirming the upload again files the merged item under the kept point instead of making it again.
        again = self.json('get', f"/api/knowledge/drafts/{self.upload['id']}")['draft']
        self.assertEqual([i['name'] for i in again['items']], ['随机变量的概念', '泊松分布'])
        redo = self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm", {'items': again['items'], 'version': again['version']})
        self.assertEqual((redo['created'], redo['reused'], redo['check']), (0, 2, None))

    def test_merges_follow_each_other_and_a_name_another_point_has_is_refused(self):
        first, second, third = self.add('TCP三次握手'), self.add('三次握手建立连接'), self.add('TCP连接建立')
        with self.fixture_db() as conn:
            check = start_check(conn, self.course, '', [second, third])
            rows = [conn.execute('''INSERT INTO knowledge_duplicates(check_id,course_id,point_id,other_id,point_name,other_name,reason)
                VALUES (%s,%s,%s,%s,'','','同一个') RETURNING id''', (check, self.course, a, b)).fetchone()['id']
                    for a, b in ((second, first), (third, second))]
        # The second pair's 三次握手建立连接 has gone into TCP三次握手 by then, which takes the name the teacher chose.
        self.assertEqual(self.decide({'id': rows[0], 'action': 'merge', 'keep': 'point'}, {'id': rows[1], 'action': 'merge'}),
                         {'merged': 2, 'dismissed': 0, 'skipped': 0})
        names = {p['id']: p['name'] for p in self.json('get', f'/api/courses/{self.course}/knowledge')['points']}
        self.assertEqual(names.get(first), '三次握手建立连接')
        self.assertNotIn(second, names)
        self.assertNotIn(third, names)
        # An archived point carries the name the teacher asks for: nothing changes.
        keep, drop = self.add('快速重传'), self.add('快速重传机制')
        with self.fixture_db() as conn:
            conn.execute('UPDATE knowledge_points SET name=%s WHERE id=%s', ('快速重传机制（旧）', drop))
            conn.execute('''INSERT INTO knowledge_points(id,name,course_id,archived) VALUES
                ((SELECT max(id)+1 FROM knowledge_points),'快速重传机制（旧） ',%s,true)''', (self.course,))
            pair = conn.execute('''INSERT INTO knowledge_duplicates(check_id,course_id,point_id,other_id,point_name,other_name,reason)
                VALUES (%s,%s,%s,%s,'','','同一个') RETURNING id''', (check, self.course, drop, keep)).fetchone()['id']
        self.assertIn('已有名为', self.decide({'id': pair, 'action': 'merge', 'keep': 'point'}, status=409)['error'])
        self.assertEqual(self.pairs()['pending'], 1)
        names = {p['id']: p['name'] for p in self.json('get', f'/api/courses/{self.course}/knowledge')['points']}
        self.assertEqual((names[keep], names[drop]), ('快速重传', '快速重传机制（旧）'))

    def test_only_a_point_nothing_uses_can_be_deleted(self):
        self.add('泊松分布律')
        _, made = self.confirm()
        poisson, variable = made['泊松分布'], made['随机变量的定义']
        self.assertEqual(self.pairs()['pending'], 1)            # 泊松分布 and 泊松分布律, by name
        with self.fixture_db() as conn:
            material = conn.execute('SELECT id FROM materials WHERE knowledge_id=%s', (poisson,)).fetchone()['id']
            conn.execute('''INSERT INTO material_chunks(material_id,knowledge_id,chunk_index,title,source_title,source_url,section,
                content,char_length,content_sha256,embed_model,embedding) VALUES (%s,%s,0,'t','s','u','节','泊松',2,'x','m',%s)''',
                         (material, poisson, [0.1]))
        preview = self.json('get', f'/api/knowledge/{poisson}/delete-preview')
        self.assertEqual((preview['deletable'], preview['materials'], preview['name']), (True, 1, '泊松分布'))
        self.assertEqual(self.json('post', f'/api/knowledge/{poisson}/delete')['deleted']['id'], poisson)
        with self.fixture_db() as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM knowledge_points WHERE id=%s', (poisson,)).fetchone())
            self.assertIsNone(conn.execute('SELECT 1 FROM materials WHERE id=%s', (material,)).fetchone())
            self.assertIsNone(conn.execute('SELECT 1 FROM material_chunks WHERE knowledge_id=%s', (poisson,)).fetchone())
        self.assertEqual(self.pairs()['pending'], 0)
        # Confirming the upload again does not bring the deleted point back.
        again = self.json('get', f"/api/knowledge/drafts/{self.upload['id']}")['draft']
        self.assertEqual([i['name'] for i in again['items']], ['随机变量的定义'])
        redo = self.json('post', f"/api/knowledge/drafts/{self.upload['id']}/confirm", {'items': again['items'], 'version': again['version']})
        self.assertEqual((redo['created'], redo['reused']), (0, 1))
        # A point a lesson chose, a student has evidence on, or a lesson copy stands for stays; it can be archived.
        recorded, copied = self.add('二项分布'), self.add('几何分布')
        with self.fixture_db() as conn:
            conn.execute('INSERT INTO course_tasks(key,payload) VALUES (%s,%s)', ('delete-lesson', Jsonb({
                'course_id': self.course, 'student_ids': [], 'knowledge_ids': [variable], 'knowledge_names': ['随机变量的定义']})))
            student = conn.execute('SELECT id FROM students ORDER BY id LIMIT 1').fetchone()['id']
            conn.execute('''INSERT INTO learning_evidence(student_id,knowledge_id,source,task_content,performance,recorder)
                VALUES (%s,%s,'homework','作业','错','教师')''', (student, recorded))
        copy = self.add('几何分布（副本）')
        with self.fixture_db() as conn:
            conn.execute('INSERT INTO knowledge_aliases(knowledge_id,canonical_id) VALUES (%s,%s)', (copy, copied))
        for kid, said in ((variable, '1 份备课'), (recorded, '1 名学生的诊断记录'), (copied, '1 份备课副本')):
            preview = self.json('get', f'/api/knowledge/{kid}/delete-preview')
            self.assertFalse(preview['deletable'])
            self.assertIn(said, preview['reason'])
            refused = self.json('post', f'/api/knowledge/{kid}/delete', status=409)
            self.assertIn('可以归档', refused['error'])
        names = [p['name'] for p in self.json('get', f'/api/courses/{self.course}/knowledge')['points']]
        self.assertTrue({'随机变量的定义', '二项分布', '几何分布'} <= set(names))
        self.json('get', '/api/knowledge/99999/delete-preview', status=404)

    def test_a_failed_check_can_be_retried_and_a_restart_runs_unfinished_ones(self):
        point = self.add('泊松分布律')
        broken = self.checks.check
        self.checks.check = lambda *args: (_ for _ in ()).throw(RuntimeError('boom'))
        with self.fixture_db() as conn:
            check = start_check(conn, self.course, '', [point])
        self.checks.submit(check)
        self.assertTrue(self.checks.wait_idle(10))
        self.assertEqual(self.pairs()['failed'], {'id': check, 'error': FAILED})
        self.checks.check = broken
        self.json('post', f'/api/knowledge/checks/{check}/retry', status=202)
        self.assertTrue(self.checks.wait_idle(10))
        found = self.pairs()
        self.assertEqual((found['failed'], found['check']['id'], found['check']['status']), (None, check, 'done'))
        self.json('post', f'/api/knowledge/checks/{check}/retry', status=409)
        with self.fixture_db() as conn:
            stuck = start_check(conn, self.course, '', [point])
            conn.execute("UPDATE knowledge_checks SET status='running' WHERE id=%s", (stuck,))
        self.checks.recover()
        self.assertTrue(self.checks.wait_idle(10))
        self.assertEqual(self.pairs()['check']['id'], stuck)


if __name__ == '__main__':
    unittest.main()
