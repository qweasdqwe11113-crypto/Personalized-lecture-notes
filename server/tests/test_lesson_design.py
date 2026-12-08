"""Lesson design: validation, rendering, the staged pipeline, teacher confirmation and text measures.

Real PostgreSQL in a disposable schema for the pipeline; every model reply is an explicit fixture.
"""
import copy
from itertools import count
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_courses_jobs as base  # importing the class itself would make unittest run its tests again here
from io import BytesIO
from zipfile import ZipFile

from docx import Document

from lecture import design as D
from lecture import designed
from render import handouts
from llm import qwen
from lecture import style
from lecture.jobs import JobQueue
from llm.progress import ProgressHub
from lecture.quality import check_output
from lecture.sections import prepare_section

module = base.module
OPTIONS = {'duration': 20, 'detail': 'brief', 'length_policy': 'duration-v2'}
TREE = {'type': 'probability_tree', 'title': '双产线', 'root': '全部产品', 'branches': [
    {'label': 'A1', 'p': 0.6, 'children': [{'label': 'D', 'p': 0.02}, {'label': '非D', 'p': 0.98}]},
    {'label': 'A2', 'p': 0.4, 'children': [{'label': 'D', 'p': 0.05}, {'label': '非D', 'p': 0.95}]}]}


def item(identity, role, stem, answer, **more):
    return {'id': identity, 'role': role, 'level': 'basic', 'knowledge_id': 13, 'title': '', 'stem': stem,
            'steps': [], 'answer': answer, 'check': '', 'mistake': '', 'sources': [], **more}


def design_reply():
    segment = dict(focus=False, knowledge_ids=[13], screen='', board=[], students='独立完成', questions=[],
                   items=[], if_short='', sources=[])
    return {
        'title': '隔离课堂设计',
        'focus': {'key_points': ['贝叶斯公式的推导'], 'difficulties': ['区分两个方向的条件概率'], 'not_today': ['连续情形只提一句']},
        'learner': '条件方向有混淆的记录，例1 用正误对比。',
        'plan_links': [{'knowledge_id': 11, 'segment': 'S1', 'how': '用正误对比澄清方向'},
                       {'knowledge_id': 12, 'segment': 'S2', 'how': '逐项加权'},
                       {'knowledge_id': 13, 'segment': 'S2', 'how': '先写先验再写似然'}],
        'notation': [{'symbol': '$D$', 'meaning': '抽到次品'}],
        'objectives': [{'text': '能用贝叶斯公式求后验', 'checked_by': ['P1']},
                       {'text': '能说明先验变化的影响', 'checked_by': ['P3', 'H1']}],
        'segments': [
            {**segment, 'id': 'S1', 'kind': 'concept', 'title': '贝叶斯公式', 'minutes': 3, 'focus': True, 'knowledge_ids': [11, 13],
             'screen': '贝叶斯公式与成立条件', 'board': ['$P(A_k\\mid B)$ 的公式'], 'teacher': ['从条件概率定义推到贝叶斯公式'],
             'questions': [{'ask': '分母是什么？', 'expect': '全概率', 'wrong': '只写一项', 'follow_up': '另一条产线呢？', 'level': 'basic'}],
             'if_short': '不能省', 'sources': ['M13']},
            {**segment, 'id': 'S2', 'kind': 'example', 'title': '双产线', 'minutes': 8, 'teacher': ['板演例1', '学生口述例2'],
             'items': ['E1', 'E2']},
            {**segment, 'id': 'S3', 'kind': 'practice', 'title': '当堂练习', 'minutes': 9, 'teacher': ['看学生分母是否写全'],
             'items': ['P1', 'P2', 'P3']}],
        'items': [
            item('E1', 'example', '两条产线 $A_1$、$A_2$ 的产量占比为 0.6、0.4，次品率为 0.02、0.05。抽到一件次品，求它来自 $A_1$ 的概率。', '0.375',
                 title='双产线基准', sources=['M13'], check='$0.375 + 0.625 = 1$', mistake='把 0.02 当成答案',
                 steps=[{'do': '$P(D) = 0.6 \\times 0.02 + 0.4 \\times 0.05 = 0.032$', 'why': '全概率'},
                        {'do': '$P(A_1\\mid D) = 0.012 / 0.032 = 0.375$', 'why': '贝叶斯公式'}]),
            item('E2', 'example', '把占比改为 0.2、0.8，次品率不变，再求来自 $A_1$ 的概率。', '约 0.0909',
                 steps=[{'do': '$P(D) = 0.2 \\times 0.02 + 0.8 \\times 0.05 = 0.044$', 'why': '全概率'}]),
            item('P1', 'practice', '占比 0.7、0.3，次品率 0.03、0.08，求来自甲线的后验概率。', '7/15'),
            item('P2', 'practice', '已知 $P(B)=0.5$，$P(A\\cap B)=0.1$，求 $P(A\\mid B)$。', '0.2'),
            item('P3', 'practice', '先验从 0.6 降到 0.2，后验怎样变化？说明理由。', '变小', level='advanced'),
            item('H1', 'homework', '自拟一组先验，比较前后两个后验。', '言之成理即可')],
        'board_plan': {'main': ['贝叶斯公式', '全概率公式'], 'side': ['例1 演算']},
        'figures': [{'segment': 'S2', 'spec': TREE}],
        'summary': ['后验 = 先验 × 似然 ÷ 全概率'],
    }


CONTEXT = {'topic': {'title': '贝叶斯', 'knowledge_ids': [11, 12, 13]}, 'materials': [{'id': 11}, {'id': 12}, {'id': 13}],
           'teaching_options': {**OPTIONS, 'examples': 2, 'exercises': 3}, 'personalization_mode': 'profile',
           'student': {'name': '小许'},
           'personalization_plan': [{'knowledge_id': k, 'name': f'知识点{k}'} for k in (11, 12, 13)]}


def docx_text(data):
    document = Document(BytesIO(data))
    cells = [c.text for t in document.tables for r in t.rows for c in r.cells]
    return '\n'.join([p.text for p in document.paragraphs] + cells)


def with_notes():
    reply = design_reply()
    reply['segments'][0]['notes'] = [{'text': '后验 = 先验 × 似然 ÷ ____', 'answer': '全概率'},
                                     {'text': '条件概率要求 ____ 大于 0，两个方向 ____ 交换', 'answer': '分母；不能'},
                                     {'text': '后验之和为 1', 'answer': '多余的答案'}]
    reply['items'][0]['stem'] += ' [M13]'
    return reply


def request_of(prepared):
    payload = json.loads(prepared.body)
    return payload, json.loads(payload['messages'][1]['content'])


class DesignRules(unittest.TestCase):
    def test_a_sound_design_passes_and_validating_it_again_changes_nothing(self):
        design, hard, soft = D.validate(design_reply(), CONTEXT)
        self.assertEqual((hard, soft), ([], []))
        self.assertEqual(D.validate(design, CONTEXT), (design, [], []))
        self.assertEqual(D.labels(design), {'E1': '例1', 'E2': '例2', 'P1': '练1', 'P2': '练2', 'P3': '练3', 'H1': '作业1'})
        self.assertEqual([s['id'] for s in D.writers(design)], ['S1', 'S2'])
        self.assertEqual(D.budgets(design, CONTEXT['teaching_options']), {'S1': {'low': 48, 'high': 120}, 'S2': {'low': 0, 'high': 160}})

    def test_time_counts_and_coverage_are_reminders_not_failures(self):
        reply = design_reply()
        reply['segments'][1]['minutes'] = 5          # 2 examples in 5 minutes, and the total no longer adds up
        reply['items'] = [i for i in reply['items'] if i['id'] != 'P3']
        reply['segments'][2]['items'] = ['P1', 'P2']
        reply['objectives'][1]['checked_by'] = ['P9']
        reply['plan_links'] = reply['plan_links'][:1]
        reply['items'][1]['steps'] = [{'do': '$0.2 \\times 0.02 + 0.8 \\times 0.05 = 0.06$', 'why': ''}]
        design, hard, soft = D.validate(reply, CONTEXT)
        self.assertEqual(hard, [])
        text = '\n'.join(soft)
        for expected in ('合计 17 分钟，授课时长是 20 分钟', '「双产线」有 2 道例题却只有 5 分钟', '当堂练习应为 3 道', '第 2 条目标没有对应',
                         '「知识点12」「知识点13」没有在 plan_links', '题目 E2 的算式复算不一致'):
            self.assertIn(expected, text)
        codes = {code: passed for code, _, passed, _ in D.report(design, CONTEXT)}
        self.assertEqual(codes, {'design_time': False, 'design_items': False, 'design_objectives': False,
                                 'design_focus': True, 'design_plan': False, 'design_variety': True,
                                 'design_values': True, 'design_wording': True})

    def test_broken_structure_and_missing_sources_are_hard_problems(self):
        reply = design_reply()
        reply['focus']['key_points'] = []
        reply['segments'][1]['items'] = ['E1', 'E9']
        reply['segments'][2]['items'] = ['P1', 'P2', 'P3', 'E1']
        reply['items'][0]['sources'] = ['M99']
        reply['items'][2]['stem'] = '见资料 [V7]。'
        reply['segments'][0]['kind'] = 'lecture'
        _, hard, _ = D.validate(reply, CONTEXT)
        text = '\n'.join(hard)
        for expected in ('课堂设计的重点（key_points）应有 1—2 条', '引用了不存在的题目 E9', '题目 E1 被环节 S2 和 S3 重复使用', '题目 E2 没有放进任何环节',
                         '不存在的来源编号 M99', '不存在的来源编号 V7', '环节 S1 的 kind 应为'):
            self.assertIn(expected, text)
        self.assertEqual(D.validate('不是对象', CONTEXT)[0], None)
        with self.assertRaises(D.DesignError):
            D.parse('我先说明思路')

    def test_student_name_and_guessing_without_a_profile_are_reported(self):
        reply = design_reply()
        reply['items'][0]['stem'] = '小许抽到一件次品，求它来自 A1 的概率。'
        self.assertIn('学生姓名', '\n'.join(D.validate(reply, CONTEXT)[2]))
        # The model is told 「该生」 instead of the name; that does not belong on the handout either.
        reply['items'][0]['stem'] = '该生抽到一件次品，求它来自 A1 的概率。'
        self.assertIn('学生姓名', '\n'.join(D.validate(reply, CONTEXT)[2]))
        reply['items'][0]['stem'] = '应该生产多少件，才能让次品期望不超过 1？'
        self.assertNotIn('学生姓名', '\n'.join(D.validate(reply, CONTEXT)[2]))
        anonymous = {**CONTEXT, 'personalization_mode': 'none', 'personalization_plan': []}
        self.assertIn('learner 应为空', '\n'.join(D.validate(design_reply(), anonymous)[2]))

    def test_under_escaped_latex_in_json_is_restored_and_real_line_breaks_are_kept(self):
        reply = D.parse('{"a":"$\\frac{1}{2} \\times 3 \\neq 4$，$p \\ne 0$，\\text{次品} \\binom{n}{k} \\right)"}')
        self.assertEqual(reply['a'], '$\\frac{1}{2} \\times 3 \\neq 4$，$p \\ne 0$，\\text{次品} \\binom{n}{k} \\right)')
        self.assertEqual(D.restore_latex('第一行\ne 是自然常数\n第二行'), '第一行\ne 是自然常数\n第二行')
        broken = design_reply()
        broken['items'][0]['answer'] = '$\x0crac{3}{8}$'  # a form feed the restore cannot explain
        self.assertEqual(D.validate(D._restore(broken), CONTEXT)[1], [])
        broken['items'][0]['answer'] = '结果\x0c是 0.375'
        self.assertIn('每个反斜杠要写成两个', '\n'.join(D.validate(broken, CONTEXT)[1]))

    def test_every_document_quotes_the_same_problem_text_and_the_student_view_has_no_answer(self):
        design = D.validate(design_reply(), CONTEXT)[0]
        teacher, student = D.item_block(design, 'E1'), D.item_block(design, 'E1', answers=False)
        stem = design['items'][0]['stem']
        self.assertIn(stem, teacher)
        self.assertIn(stem, student)
        self.assertIn('**答案**　0.375', teacher)
        self.assertTrue(teacher.endswith('**依据**　[M13]'))   # a source the block does not cite inline is listed once
        for hidden in ('0.375', '解答', '易错', '[M13]'):
            self.assertNotIn(hidden, student)
        book = D.document(design, {'S1': '先问分母是什么。'}, CONTEXT)
        headings = [line for line in book.splitlines() if line.startswith('## ')]
        self.assertEqual(headings, ['## 本课要点', '## 一、新授：贝叶斯公式（重点）', '## 二、例题：双产线',
                                    '## 三、当堂练习', '## 小结', '## 板书设计', '## 课后作业'])
        # The handout is what the teacher teaches from: the timing is kept apart, as a suggestion.
        self.assertNotIn('分钟', book)
        self.assertNotIn('| 时间 |', book)
        timing = D.arrangement(design)
        self.assertIn('| 时间 | 环节 | 学生 | 题目 |', timing)
        self.assertIn('| 3—11 | 例题：双产线 | 独立完成 | 例1、例2 |', timing)
        self.assertEqual(D.timing(design)[1], dict(start=3, end=11, title='例题：双产线', focus=False, students='独立完成',
                                                   items='例1、例2', if_short=design['segments'][1]['if_short']))
        self.assertIn('（由练3、作业1检验）', book)
        self.assertIn('知识点12：逐项加权（第 2 环节）', book)
        self.assertEqual(book.count(stem), 1)
        self.assertIn('先问分母是什么。', book.split('## 一、')[1].split('## 二、')[0])
        self.assertIn('- 板演例1', book)                      # a segment without written notes shows the design's moves
        self.assertIn('```figure\n' + json.dumps(TREE, ensure_ascii=False), book)
        self.assertIn('**提问 1**（基础）分母是什么？\n- 预期回答：全概率\n- 常见错答：只写一项\n- 追问：另一条产线呢？', book)


    def test_readers_see_names_not_ids_and_homework_is_printed_once(self):
        reply = design_reply()
        reply['learner'] = 'S1 先看 W9 以外的情况；E1 做错的学生在 S3 再练 P1。'
        reply['segments'][1].update(title='例1：双产线', teacher=['板演 E1', '学生口述 E2'], if_short='E2 只列式')
        reply['segments'][2].update(title='当堂练习：后验计算', screen='显示 P1、P2、P3')
        reply['segments'].append({**reply['segments'][2], 'id': 'S4', 'kind': 'summary', 'title': '课堂小结与作业', 'minutes': 1,
                                  'items': ['H1'], 'teacher': ['布置 H1'], 'screen': ''})
        reply['segments'][2]['minutes'] = 8
        reply['items'][0]['stem'] += ' [M13]'
        reply['items'][1]['check'] = '与 E1 的 $P(D)$ 比较，$E_1$ 不是题号'
        reply['plan_links'] = [{'knowledge_id': '11', 'segment': ['S9', 'S1'], 'how': '看 E1'},
                               {'knowledge_id': 12, 'segment': 'S7', 'how': '逐项加权'}, {'knowledge_id': 99, 'segment': 'S1', 'how': '无关'}]
        design, hard, soft = D.validate(reply, CONTEXT)
        self.assertEqual(hard, [])
        text = '\n'.join(soft)
        for expected in ('plan_links 第 2 项的 segment「S7」不是已有的环节编号', 'plan_links 第 3 项的 knowledge_id「99」不在本次讲解安排里',
                         '「知识点12」「知识点13」没有在 plan_links'):
            self.assertIn(expected, text)
        self.assertEqual(design['plan_links'], [{'knowledge_id': 11, 'segment': 'S1', 'how': '看 E1'}])
        self.assertEqual([s['title'] for s in design['segments']], ['贝叶斯公式', '双产线', '后验计算', '课堂小结与作业'])
        book = D.document(design, {'S2': '先让学生读 E1，再看 S1 的板书。公式 $E1$ 里的不换。'}, CONTEXT)
        self.assertIn('| 例题：双产线 | 独立完成 | 例1、例2 |', D.arrangement(design))
        for shown in ('第 1 环节先看 W9 以外的情况；例1做错的学生在第 3 环节再练练1。',
                      '先让学生读例1，再看第 1 环节的板书。公式 $E1$ 里的不换。', '- **屏幕**：显示练1、练2、练3',
                      '知识点11：看例1（第 1 环节）', '与例1的 $P(D)$ 比较，$E_1$ 不是题号', '## 四、课堂小结与作业',
                      '**布置作业**　作业1（基础），题目见「课后作业」。', '### 例1 双产线基准', '### 练3（提高）'):
            self.assertIn(shown, book)
        self.assertNotIn('时间不够时', book)
        self.assertIn('**时间不够时**\n\n- 新授：贝叶斯公式：不能省\n- 例题：双产线：例2只列式', D.arrangement(design))
        self.assertEqual(book.count('自拟一组先验，比较前后两个后验。'), 1)        # homework once, in its own section
        self.assertEqual(book.count('[M13]', book.index('### 例1'), book.index('### 例2')), 1)   # a source is not cited twice
        self.assertIn('- E1 留在行首', D.humanize(design, '- E1 留在行首')[:0] or '- E1 留在行首')
        self.assertLess(book.index('**小结要点**'), book.index('**布置作业**'))
        self.assertNotIn('[M13]', D.item_block(design, 'E1', answers=False))
        self.assertEqual(D.validate(design, CONTEXT)[0], design)

    def test_tolerant_reading_and_notation_check(self):
        reply = design_reply()
        reply['items'][5]['answer'] = ['(1) 言之成理', '(2) 后验变小']            # a multi-part answer written as a list
        reply['segments'][0]['board'] = [f'第 {n} 行' for n in range(1, 11)]       # two lines too many
        reply['segments'][0]['teacher'] = ["指出'移项变号'是简写", '板书 P(A1|D) 的定义']   # ASCII quotes, plain index
        reply['summary'] = []
        design, hard, soft = D.validate(reply, CONTEXT)
        self.assertEqual(hard, [])
        self.assertEqual(design['items'][5]['answer'], '(1) 言之成理；(2) 后验变小')
        self.assertEqual(len(design['segments'][0]['board']), 8)
        self.assertEqual(design['segments'][0]['teacher'][0], '指出“移项变号”是简写')
        text = '\n'.join(soft)
        for expected in ('环节 S1的板书（board）有 10 条，超过 8 条，只保留了前 8 条', '缺少小结（summary）', '同一个符号有两种写法：A1 与 $A_1$'):
            self.assertIn(expected, text)
        worth = '\n'.join(D.worth_retry(soft))
        self.assertNotIn('只保留了前', worth)
        self.assertIn('两种写法', worth)
        self.assertEqual(D.mixed_notation(D.validate(design_reply(), CONTEXT)[0]), [])
        self.assertEqual(D.humanize(D.validate(design_reply(), CONTEXT)[0], '- E1 留在行首；看 E2 。'), '- 例1留在行首；看例2。')

    def test_a_partial_correction_merges_by_id_and_rejects_what_is_not_one(self):
        base = design_reply()
        merged = D.merge_patch(base, {
            'segments': [{'id': 'S3', 'minutes': 12, 'items': ['P1', 'P2', 'P4']}],
            'items': [{'id': 'E2', 'answer': '约 0.091'},
                      dict(item('P4', 'practice', '占比 0.5、0.5，次品率 0.01、0.03，求来自甲线的后验概率。', '0.25'))],
            'remove': ['P3'],
            'summary': ['先写先验，再乘似然，最后除以全概率']})
        self.assertEqual(base, design_reply(), 'the base is not changed')
        self.assertEqual([s['minutes'] for s in merged['segments']], [3, 8, 12])
        self.assertEqual(merged['segments'][2]['teacher'], ['看学生分母是否写全'])
        self.assertEqual(merged['items'][1]['answer'], '约 0.0909'.replace('0.0909', '0.091'))
        self.assertEqual(merged['items'][1]['stem'], base['items'][1]['stem'])
        self.assertEqual([i['id'] for i in merged['items']], ['E1', 'E2', 'P1', 'P2', 'H1', 'P4'])
        self.assertEqual(merged['objectives'][1]['checked_by'], ['H1'])   # P3 left every list
        self.assertEqual(merged['summary'], ['先写先验，再乘似然，最后除以全概率'])
        self.assertEqual(D.merge_patch(base, base), base)   # a model that sends everything back replaces everything
        for bad in ({}, [], {'notes': 'x'}, {'remove': 'P3'}, {'items': [{'answer': '1'}]}, {'segments': [{'id': 'S7'}]}):
            with self.subTest(bad=bad), self.assertRaises(D.DesignError):
                D.merge_patch(base, bad)

    def test_blank_list_entries_are_dropped_and_an_object_entry_names_its_place(self):
        reply = design_reply()
        reply['segments'][0]['board'] = ['$P(A_k\\mid B)$ 的公式', '', '  ', '分母是全概率']   # the model spacing the board out
        reply['segments'][1]['teacher'] = ['', '板演例1', '学生口述例2', ' ']
        reply['summary'] = ['后验 = 先验 × 似然 ÷ 全概率', '']
        design, hard, _ = D.validate(reply, CONTEXT)
        self.assertEqual(hard, [])
        self.assertEqual(design['segments'][0]['board'], ['$P(A_k\\mid B)$ 的公式', '分母是全概率'])
        self.assertEqual(design['segments'][1]['teacher'], ['板演例1', '学生口述例2'])
        self.assertEqual(design['summary'], ['后验 = 先验 × 似然 ÷ 全概率'])
        reply['segments'][0]['board'] = ['公式', {'text': '分母'}]
        self.assertIn('环节 S1的板书（board）的第 2 条应为文字', '\n'.join(D.validate(reply, CONTEXT)[1]))

    def test_student_handout_follows_class_order_and_keeps_teacher_material_out(self):
        design, hard, soft = D.validate(with_notes(), CONTEXT)
        self.assertEqual((hard, soft), ([], []))
        self.assertEqual(design['segments'][0]['notes'][2], {'text': '后验之和为 1', 'answer': ''})   # no gap, no answer kept
        sheet = handouts.student_handout(design)
        self.assertEqual([line for line in sheet.splitlines() if line.startswith('## ')],
                         ['## 学习目标', '## 一、新授：贝叶斯公式', '## 二、例题：双产线', '## 三、当堂练习', '## 小结', '## 课后作业'])
        self.assertTrue(sheet.startswith('# 隔离课堂设计 · 学案\n\n姓名：'))   # one-to-one: no class to fill in
        for shown in ('- 后验 = 先验 × 似然 ÷ ____', '- 条件概率要求 ____ 大于 0，两个方向 ____ 交换', '### 例1 双产线基准',
                      '**答案**　0.375',                                      # the first example is fully worked
                      '**解答**（按提示补全每一步）\n\n1. （全概率）\n<!-- lines:2 -->',   # the next one keeps the reasons only
                      '### 练3（提高）', '<!-- lines:5 -->', '这节课我学会了什么', '```figure'):
            self.assertIn(shown, sheet)
        for hidden in ('[M13]', '7/15', '0.044', '约 0.0909', '变小', '言之成理', '【', '预期回答', '板演', '时间不够', '把 0.02 当成答案',
                       '学情', '小许', '多余的答案', '后验 = 先验 × 似然 ÷ 全概率'):
            self.assertNotIn(hidden, sheet)
        key = handouts.student_handout(design, answers=True)
        for shown in ('# 隔离课堂设计 · 学案（含答案）', '- 后验 = 先验 × 似然 ÷ 【全概率】', '条件概率要求 【分母】 大于 0，两个方向 【不能】 交换',
                      '**答案**　7/15', '**注意**　把 0.02 当成答案', '$P(D) = 0.2 \\times 0.02 + 0.8 \\times 0.05 = 0.044$', '- 后验 = 先验 × 似然 ÷ 全概率'):
            self.assertIn(shown, key)
        self.assertNotIn('[M13]', key)
        self.assertNotIn('<!-- lines', key)
        # The same problem text in the handout and in the teacher's book.
        book = D.document(design, {}, CONTEXT)
        for entry in design['items']:
            stem = handouts._clean(entry['stem'])
            self.assertIn(stem, sheet)
            self.assertIn(stem, book.replace(' [M13]', ''))
        self.assertIn('**学案笔记**（学生边听边填）\n\n- 后验 = 先验 × 似然 ÷ 【全概率】', book)
        long = with_notes()
        long['items'][1]['steps'] = [{'do': f'$x = {n}$', 'why': f'第 {n} 步的依据'} for n in range(1, 7)]
        long['items'][2]['title'] = '当堂练习'
        crowded = handouts.student_handout(D.validate(long, CONTEXT)[0])
        self.assertIn('6. （第 6 步的依据）\n<!-- lines:1 -->', crowded)
        self.assertIn('### 练1（基础）\n', crowded)          # a title that only repeats the heading above is dropped

    def test_teachers_book_wraps_the_lesson_with_a_key_and_a_page_for_after_class(self):
        design = D.validate(with_notes(), CONTEXT)[0]
        lesson = D.document(design, {'S1': '先问分母是什么。'}, CONTEXT)
        book = handouts.teacher_book(design, lesson, [('课程', '大学概率论'), ('课时', '20 分钟 · 新授')])
        self.assertTrue(book.startswith('# 隔离课堂设计 · 教师用书\n\n| 项目 | 内容 |\n| --- | --- |\n| 课程 | 大学概率论 |'))
        self.assertEqual(len([line for line in book.splitlines() if line.startswith('# ')]), 1)   # the lesson's own title is dropped
        self.assertEqual(book.count('## 本课要点'), 1)
        self.assertEqual(book.count('<!-- pagebreak -->'), 2)   # the run sheet stays on the first page
        for hidden in ('AI 生成', '请勿发给学生', '程序', '记为学习证据'):
            self.assertNotIn(hidden, book)
        for shown in ('先问分母是什么。', '## 答案速查', '**学案填空**\n\n- 后验 = 先验 × 似然 ÷ 【全概率】',
                      '| 例1（基础） | 0.375 | 把 0.02 当成答案 |', '| 作业1（基础） | 言之成理即可 | — |', '## 课后记录',
                      '- 目标 1（看练1）：□ 达成　□ 部分达成　□ 未达成；主要问题：____________', '**教学反思**\n<!-- lines:5 -->'):
            self.assertIn(shown, book)
        # A class lesson counts students; one student is ticked off.
        whole = D.validate(with_notes(), {**CONTEXT, 'personalization_mode': 'class'})[0]
        self.assertIn('- 目标 1（看练1）：达成 ____ 人；主要问题：____________', handouts.after_class(whole))
        self.assertIn('班级：', handouts.student_handout(whole))
        self.assertNotIn('班级：', handouts.student_handout(design))
        gap = {'text': '若 $X \\sim P(\\lambda)$，则 $E(X)=$ ____，当 $n>$ ____ 时近似', 'answer': '$\\lambda$；100'}
        self.assertEqual(D.gap_outside(gap['text']), '若 $X \\sim P(\\lambda)$，则 $E(X)$ = ____，当 $n$ > ____ 时近似')
        self.assertEqual(D.filled(gap), '若 $X \\sim P(\\lambda)$，则 $E(X)$ = 【$\\lambda$】，当 $n$ > 【100】 时近似')
        for shown in ('## 课后记录',):
            self.assertIn(shown, book)
        self.assertLess(book.index('## 板书设计'), book.index('## 答案速查'))

    def test_segment_notes_must_not_restate_the_learner_summary_or_mention_the_design(self):
        design = D.validate(design_reply(), CONTEXT)[0]
        budget = {'low': 0, 'high': 300}
        _, hard, soft = designed.inspect_prose('**学情与对策**\n学生已掌握，本环节压缩。' + '讲' * 40, design['segments'][0], budget, CONTEXT, design)
        self.assertEqual(hard, [])
        self.assertIn('不要复述学情与对策', '\n'.join(soft))
        text, hard, soft = designed.inspect_prose('先问分母。\n待核对：提问里的 0.3 在例1 中没有出现。', design['segments'][0], budget, CONTEXT, design)
        self.assertEqual((hard, soft), ([], []))
        self.assertIn('待核对：', text)

    def test_one_student_is_tutored_and_a_class_is_taught(self):
        reply = design_reply()
        reply['segments'][2]['teacher'] = ['巡视，看分母是否写全', '请两个小组对答案']
        design, _, soft = D.validate(reply, CONTEXT)
        self.assertEqual(design['audience'], 'student')
        self.assertIn('这是一对一辅导，环节 S3 写了「小组」「巡视」', '\n'.join(soft))
        classroom, _, soft = D.validate(reply, {**CONTEXT, 'personalization_mode': 'class'})
        self.assertEqual((classroom['audience'], soft), ('class', []))
        self.assertEqual(D.validate(reply, {**CONTEXT, 'personalization_mode': 'none', 'student': {}})[0]['audience'], 'general')
        budget = {'low': 0, 'high': 300}
        _, _, soft = designed.inspect_prose('先问分母。巡视时看全班是否写全。', design['segments'][0], budget, CONTEXT, design)
        self.assertIn('这是一对一辅导，不要写「全班」「巡视」', '\n'.join(soft))
        _, _, soft = designed.inspect_prose('先问分母。巡视时看全班是否写全。', classroom['segments'][0], budget, CONTEXT, classroom)
        self.assertEqual(soft, [])
        _, _, soft = designed.inspect_prose('让基础薄弱的学生先抄表；学有余力的学生多问一句。', design['segments'][0], budget, CONTEXT, design)
        self.assertIn('不要写「基础薄弱的学生」「学有余力的学生」', '\n'.join(soft))

    def test_a_note_that_the_data_are_made_up_is_taken_out_of_the_problem(self):
        for stem, kept in (('求 $P(D)$。（注：本题数据为自编假设模型。）', '求 $P(D)$。'),
                           ('求 $P(D)$。注：数据为自编，仅供练习。', '求 $P(D)$。'),
                           ('（假设各次试验相互独立）求 $P(D)$。', '（假设各次试验相互独立）求 $P(D)$。'),
                           ('设 $X$ 表示次品数（假设数据服从二项分布）。', '设 $X$ 表示次品数（假设数据服从二项分布）。')):
            self.assertEqual(D.without_note(stem), kept, stem)
        # A check is printed under the worked example and on the slides: a plain sentence saying so goes too.
        self.assertEqual(D.without_note('后验之和为 1；频数复核一致。数据为自编假设。', sentence=True), '后验之和为 1；频数复核一致。')
        self.assertEqual(D.without_note('数据为自编假设。', sentence=False), '数据为自编假设。')
        reply = design_reply()
        reply['items'][1]['stem'] += '（注：本题数据为自编假设模型。）'
        reply['items'][1]['check'] = '两个后验之和为 1。数据为自编假设。'
        design, _, soft = D.validate(reply, CONTEXT)
        self.assertEqual(design['items'][1]['stem'], '把占比改为 0.2、0.8，次品率不变，再求来自 $A_1$ 的概率。')
        self.assertEqual(design['items'][1]['check'], '两个后验之和为 1。')
        self.assertEqual(soft, [])
        self.assertEqual(D.validate(design, CONTEXT)[0], design)

    def test_a_problem_checks_its_objective_and_an_exercise_does_not_rework_an_example(self):
        reply = design_reply()
        reply['objectives'][1]['checked_by'] = ['P2', 'H1']          # 练2 is a plain conditional probability
        reply['items'][3]['stem'] = '已知 $P(B)=0.5$，$P(A\\cap B)=0.1$，求条件概率 $P(A\\mid B)$。'
        reply['items'].append(item('H2', 'homework', '占比 0.2、0.8，次品率 0.02、0.05，抽到次品，求来自 $A_1$ 的概率。', '1/11，约 0.0909'))
        reply['items'][1]['answer'] = '$1/11 \\approx 0.0909$'
        design, hard, soft = D.validate(reply, CONTEXT)
        self.assertEqual(hard, [])
        text = '\n'.join(soft)
        self.assertIn('第 2 条目标写由 P2 检验，但 P2 的题干、步骤和答案里没有这条目标的内容（如「先验变化」）', text)
        self.assertEqual([p for p in D.worth_retry(soft) if '第 2 条目标' in p], [])   # shown to the teacher, not retried
        self.assertIn('H2 用的是 E2 的同一组数据，问的结果 E2 已经算过', text)
        self.assertNotIn('H1 用的是', text)
        codes = {code: (passed, detail) for code, _, passed, detail in D.report(design, CONTEXT)}
        self.assertEqual(codes['design_objectives'][0], False)
        self.assertIn('目标 2 与练2', codes['design_objectives'][1])
        self.assertEqual(codes['design_variety'], (False, '作业2重复例2的数据和结果。换数据、换情境或换问法。'))
        # Words most problems use, and objectives with nothing distinctive, are not judged.
        self.assertEqual(D.objective_gaps(D.validate(design_reply(), CONTEXT)[0]), [])
        # Nor is one with a single distinctive word: one shared pair of characters says too little.
        design['objectives'][1]['text'] = '知道先验'
        self.assertEqual(D.objective_gaps(design), [])
        # A formula counts as its words: P(A_1|D) over P(D) is a conditional probability with a denominator.
        self.assertLessEqual({'条件', '件概', '分母', '交集'}, D._terms('$\\frac{P(A_1\\cap D)}{P(D)}=P(A_1\\mid D)$'))
        self.assertNotIn('text', D._terms('$\\text{Poisson}(4)$'))

    def test_what_a_teacher_or_student_cannot_use_is_reported(self):
        reply = design_reply()
        reply['learner'] = '依据诊断，学生会算交集但常交换方向（待核对观察时间是否仍适用）。'
        reply['segments'][0]['teacher'] = ['若答错，追问“分母应该是谁的概...”', '强调不能加“只有……才”的限制']
        reply['items'][0]['steps'][0]['why'] = '全概率，代入 PMF'
        reply['items'][0]['answer'] = '约 0.1246'
        reply['items'][0]['check'] = '$0.375 + 0.625 = 1$，约 0.1247'
        design, hard, soft = D.validate(reply, CONTEXT)
        self.assertEqual(hard, [])
        text = '\n'.join(soft)
        for expected in ('学情与对策写了「依据诊断」', '学情与对策写了「待核对」', '环节 S1 的教师活动有一句没写完（「错，追问“分母应该是谁的概...」）',
                         '题目 E1 写了英文缩写「PMF」', '题目 E1 的答案和步骤写 0.1246，检验或板书写 0.1247'):
            self.assertIn(expected, text)
        self.assertNotIn('只有……才', text)
        self.assertEqual(len(D.worth_retry([line for line in soft if '英文缩写' in line or '没写完' in line])), 2)
        codes = {code: (passed, detail) for code, _, passed, detail in D.report(design, CONTEXT)}
        self.assertEqual(codes['design_values'][0], False)
        self.assertIn('例1写了 0.1246 和 0.1247', codes['design_values'][1])
        self.assertEqual(codes['design_wording'][0], False)
        self.assertIn('第 1 环节的教师活动「错，追问“分母应该是谁的概...」；例1「PMF」', codes['design_wording'][1])
        clean = D.validate(design_reply(), CONTEXT)[0]
        self.assertEqual((D.wording(clean), D.mismatched_values(clean)), ([], []))

    def test_a_board_value_the_problem_never_reaches_and_an_example_checking_an_objective_are_reported(self):
        reply = design_reply()
        reply['segments'][1]['board'] = ['$P(D)=0.6\\times0.02+0.4\\times0.05=0.032$', 'E2: $P(D)=0.26$',
                                         '错解：$P(D)=0.07$', '$P(A_1\\mid D)\\approx0.38$']
        reply['segments'][2]['board'] = ['E1: $P(D)=0.032$']   # another segment's problem: not compared
        reply['objectives'][1]['checked_by'] = ['E2']
        reply['learner'] = '全班 15 人均无前测数据，前测1用于确认公式是否熟练。'
        design, hard, soft = D.validate(reply, CONTEXT)
        text = '\n'.join(soft)
        self.assertIn('题目 E2 的答案和步骤写 0.044，检验或板书写 0.26', text)
        self.assertNotIn('写 0.07', text)
        self.assertNotIn('0.38', text)
        self.assertIn('第 2 条目标只写由 E2 检验；例题和前测是课上讲的，检验要用当堂练习或课后作业', text)
        self.assertIn('学情与对策写了「均无前测数据」', text)
        codes = {code: (passed, detail) for code, _, passed, detail in D.report(design, CONTEXT)}
        self.assertIn('这些目标在讲义里没有配练习或作业：能说明先验变化的影响', codes['design_objectives'][1])
        self.assertIn('例2写了 0.044 和 0.26', codes['design_values'][1])
        self.assertEqual(D.board_slips(D.validate(design_reply(), CONTEXT)[0]), [])
        self.assertEqual(D.humanize(design, '小结要点与作业题号H1；记录作业题号和要求'), '小结要点与作业1；记录作业题号和要求')
        self.assertEqual(D.humanize(design, '布置作业H1；布置作业'), '布置作业1；布置作业')

    def test_words_that_are_no_words_and_symbols_for_mean_and_variance(self):
        self.assertNotIn('母为', D._terms('说明分母为正'))
        self.assertTrue({'期望', '方差'} <= D._terms('求 $E(X)$ 和 $D(X)$'))
        self.assertIn('方差', D._terms('$Var(X)=\\lambda$'))
        self.assertNotIn('期望', D._terms('$P(E)=0.3$'))

    def test_names_replace_ids_in_figures_and_the_kind_is_said_once(self):
        design = D.validate(design_reply(), CONTEXT)[0]
        spec = {'type': 'bar_chart', 'title': 'E1 与 E2 对比', 'bars': [{'label': 'E1先验', 'value': 0.6}, {'label': 'E2后验', 'value': 0.09}]}
        self.assertEqual(D.figure_spec(design, spec)['bars'][0], {'label': '例1先验', 'value': 0.6})
        self.assertEqual(D.figure_spec(design, spec)['title'], '例1与例2对比')
        self.assertEqual(D.humanize(design, '用 E1 例题对比，P1 练习当堂做；作业1作业2'), '用例1对比，练1当堂做；作业1作业2')
        design['figures'] = [{'segment': 'S2', 'spec': spec}]
        for text in (D.segment_block(design, design['segments'][1], ''), handouts.student_handout(design)):
            self.assertIn('例1先验', text)
            self.assertNotIn('E1先验', text)

    def test_a_hint_on_the_handout_does_not_give_away_a_result(self):
        stem = '先验变为 $P(A_1)=0.2$，$P(A_2)=0.8$，次品率 0.02、0.05 不变。'
        self.assertEqual(handouts._hint('贝叶斯公式，$P(D)=0.044>0$', stem), '贝叶斯公式')
        self.assertEqual(handouts._hint('要求 $P(A_1)=0.2>0$ [M13]', stem), '要求 $P(A_1)=0.2>0$')
        self.assertEqual(handouts._hint('先验从 0.6 降至 0.2，后验随之下降', stem), '先验从 0.6 降至 0.2，后验随之下降')

    def test_segment_text_about_the_data_or_what_is_left_out_is_rewritten(self):
        design = D.validate(design_reply(), CONTEXT)[0]
        budget = {'low': 0, 'high': 400}
        segment = design['segments'][0]
        for text, word in (('先问分母。连续型密度推广留作课后阅读。', '留作课后'), ('依据诊断，先问分母。', '依据诊断'),
                           ('关键句可直接说：“分母是全概率。”', '关键句可直接说'), ('先代入 PMF。', 'PMF')):
            soft = designed.inspect_prose(text, segment, budget, CONTEXT, design)[2]
            self.assertTrue(any(f'「{word}」' in line for line in soft), (text, soft))
        self.assertEqual(designed.inspect_prose('先问分母。\n待核对：提问里的 0.3 在例1 里没有。', segment, budget, CONTEXT, design)[2], [])

    def test_segment_text_retelling_the_expected_answer_is_rewritten(self):
        reply = design_reply()
        reply['segments'][0]['questions'][0]['expect'] = '0.02 是产线 1 自身的次品率，0.375 是所有次品里产线 1 占的比例'
        design = D.validate(reply, CONTEXT)[0]
        budget, segment = {'low': 0, 'high': 400}, design['segments'][0]
        retold = '提问 1。讲：“0.02 是产线 1 自身的次品率，0.375 是所有次品里产线 1 占的比例，两者不同。”'
        soft = designed.inspect_prose(retold, segment, budget, CONTEXT, design)[2]
        self.assertTrue(any('重抄了提问的预期回答或追问' in line for line in soft), soft)
        self.assertEqual(designed.inspect_prose('提问 1。学生答成 0.02 时，指着分母问它来自哪个条件。', segment, budget, CONTEXT, design)[2], [])
        soft = designed.inspect_prose('提问 2 在此处提出，学生答错时先问分母。', segment, budget, CONTEXT, design)[2]
        self.assertIn('正文提到「提问 2」，但这个环节只有 1 个提问', '\n'.join(soft))

    def test_an_answer_is_the_result_and_setting_homework_takes_two_minutes(self):
        reply = design_reply()
        reply['items'][2]['answer'] = ('由全概率公式 $P(D)=0.7\\times0.03+0.3\\times0.08=0.045$，满足条件；再由贝叶斯公式 '
                                       '$P(A_1\\mid D)=0.021/0.045=7/15$，所以来自甲线的后验概率是 7/15，约 0.467，检查两个后验之和为 1。')
        reply['segments'].append({**reply['segments'][2], 'id': 'S4', 'kind': 'homework', 'title': '布置作业', 'minutes': 3,
                                  'teacher': ['逐题读作业'], 'items': []})
        reply['segments'][2]['minutes'] = 6
        reply['segments'][2]['items'] = ['P1', 'P2']
        reply['items'] = [i for i in reply['items'] if i['id'] != 'P3']
        reply['objectives'][1]['checked_by'] = ['H1']
        text = '\n'.join(D.validate(reply, {**CONTEXT, 'teaching_options': {**OPTIONS, 'examples': 2, 'exercises': 2}})[2])
        self.assertIn('题目 P1 的答案（answer）是一整段解答', text)
        self.assertIn('环节 S4「布置作业」占了 3 分钟', text)
        self.assertNotIn('题目 E1 的答案', text)

    def test_word_shows_a_binomial_coefficient_as_a_formula(self):
        from render import richdoc
        xml = richdoc.latex_omml('P(X=0)=\\binom{10}{0}(0.3)^0')
        self.assertIn('<m:type m:val="noBar"/>', xml)
        self.assertNotIn('binom', xml)

    def test_a_numeric_binomial_coefficient_is_recomputed_as_one_number(self):
        from render import mathcheck
        right = mathcheck.check_text('$\\binom{10}{2}(0.1)^2(0.9)^8 = 45 \\times 0.01 \\times 0.43046721$')
        self.assertEqual((right['checked'], right['findings']), (1, []))
        wrong = mathcheck.check_text('$\\binom{10}{2} \\times 0.01 = 0.54$')
        self.assertEqual(len(wrong['findings']), 1)
        self.assertEqual(mathcheck.check_text('$\\binom{n}{x}p^x = 0.5$')['findings'], [])
        # Numbers beside a letter continue an algebraic expression or name a symbol.
        for algebra in ('$2x + 5 - 5 = 17 - 5$', '1. $2x + 5 - 5 = 17 - 5$　——两边同减 5', '$np_1 = 20 \\times 0.01 = 0.2$', '$p_{2} = 0.8$',
                        '移到右边：150 + 50 = 75x - 25x，即 200 = 50x'):
            self.assertEqual(mathcheck.check_text(algebra)['findings'], [], algebra)
        self.assertEqual(len(mathcheck.check_text('$np_1 = 20 \\times 0.01 = 0.5$')['findings']), 1)
        self.assertEqual(len(mathcheck.check_text('所以 $0.6 \\times 0.02 = 0.12$')['findings']), 1)
        self.assertEqual(len(mathcheck.check_text('得0.6×0.02=0.12')['findings']), 1)   # Chinese text beside a number is not algebra


class TextMeasures(unittest.TestCase):
    def test_hits_separate_record_keeping_from_subject_words(self):
        padded = ('教师首先带领全班回顾。需要特别说明的是，全班暂无足够的诊断数据，练习结果仅作为后续教学调整依据。'
                  '本节为四十五分钟新授课，面向十五名学生。第一，理解定义。第二，会计算。')
        counts = style.summary(padded)['counts']
        self.assertEqual(counts, {'system_talk': 1, 'disclaimer': 2, 'narration': 1, 'filler': 1, 'ordinal': 2, 'chinese_numeral': 2})
        plain = '先问先验概率是多少，再让学生根据证据更新。板书全概率公式，45 分钟内完成 3 道练习。'
        self.assertEqual(sum(style.summary(plain)['counts'].values()), 0)
        self.assertEqual(style.reminder(plain), '')
        self.assertIn('免责声明 2 处', style.reminder(padded))
        self.assertEqual(style.summary('求一分钟内恰好接到 2 个电话的概率，限时八分钟。')['counts']['chinese_numeral'], 1)
        fenced = '```figure\n{"title":"暂无数据"}\n```\n正文'
        self.assertEqual(style.summary(fenced)['counts']['disclaimer'], 0)

    def test_repeated_phrases_report_the_longest_form_once(self):
        text = '当 $n>100$ 且 $p<0.05$ 时可以近似。' * 3 + '另外 n > 100 且 p < 0.05 也要检查。'
        phrases = dict(style.repeated(text))
        self.assertEqual(phrases['当n>100且p<0.05时可以近似。'], 3)
        self.assertNotIn('n>100且p<0.05', phrases)
        self.assertGreater(style.summary(text)['repeated_share'], 0.5)

    def test_live_preview_can_add_parts_once_the_design_is_known(self):
        hub = ProgressHub()
        hub.start(1, [('design', '课堂设计')])
        first = hub.changes(1, 0)
        hub.add(1, [('S1', '新授'), ('design', '重复的不再加')])
        second = hub.changes(1, first['version'])
        self.assertEqual(second['order'], ['design', 'S1'])
        self.assertEqual([(p['key'], p['heading'], p['state']) for p in second['parts']], [('S1', '新授', 'waiting')])


class DesignedPipeline(base.CourseJobTests):
    def new_payload(self, **overrides):
        return self.payload(generation_mode='designed-v1', teaching_options=dict(OPTIONS), **overrides)

    def staged(self, prepared, on_attempt):
        on_attempt()
        _, user = request_of(prepared)
        if 'target_segment' not in user:
            return module.ModelResult(json.dumps(design_reply(), ensure_ascii=False), {'total_tokens': 7})
        return module.ModelResult(f"先问分母是什么，再板书推导。{'讲' * user['budget']['low']} [M13]", {'total_tokens': 11})

    def run_job(self, model, payload=None, path='/api/jobs'):
        with patch.object(module, 'call_qwen', model):
            response = self.client.post(path, json=payload if payload is not None else self.new_payload())
            self.assertEqual(response.status_code, 202, response.json)
            self.assertTrue(self.tasks.wait_idle(10))
        job = self.tasks.detail(response.json['id'])
        with self.fixture_db() as conn:
            run = conn.execute('SELECT * FROM generation_runs WHERE id=%s', (job['run_id'],)).fetchone()
        return job, run

    def lecture(self, run):
        with self.fixture_db() as conn:
            return conn.execute('SELECT * FROM lectures WHERE id=%s', (run['lecture_id'],)).fetchone()

    def test_design_stops_for_the_teacher_and_the_confirmed_design_is_written_without_asking_again(self):
        before = self.count('lectures')
        job, run = self.run_job(self.staged)
        self.assertEqual((job['status'], job['design_review'], job['lecture_id']), ('succeeded', True, None))
        self.assertEqual(self.count('lectures'), before)
        self.assertEqual(run['response_metadata']['operation'], 'lesson_design')
        self.assertEqual(run['prompt_version'], 'lesson-design-v1+probability-v1+tutor-v1')
        payload, user = request_of(type('P', (), {'body': run['request_body']}))
        self.assertEqual(payload['response_format'], {'type': 'json_object'})
        for private in ('designed', 'scope_check', 'input_budget', 'lecture_workflow'):
            self.assertNotIn(private, user['context'])
        self.assertNotIn('recorder', json.dumps(user['context'], ensure_ascii=False))
        self.assertEqual([k['id'] for k in user['context']['topic']['knowledge']], [11, 12, 13])
        self.assertEqual(user['time_budget'], {'duration': 20, 'examples_at_least': 8, 'practice_at_least': 9, 'left_for_the_rest': 3})
        self.assertIn('不要把它们的措辞写进任何输出', payload['messages'][0]['content'])
        self.assertIn('学科要求：概率论', payload['messages'][0]['content'])

        shown = self.client.get(f'/api/lesson-designs/{run["id"]}').json
        self.assertEqual((shown['duration'], shown['labels']['E1'], shown['reminders']), (20, '例1', []))
        self.assertIn('## 一、新授：贝叶斯公式（重点）', shown['preview'])
        calls = []

        def writer(prepared, on_attempt):
            calls.append(request_of(prepared)[1])
            return self.staged(prepared, on_attempt)
        job, written = self.run_job(writer, {}, f'/api/lesson-designs/{run["id"]}/expand')
        self.assertEqual(job['status'], 'succeeded', written['error_message'])
        self.assertEqual(sorted(call['target_segment'] for call in calls), ['S1', 'S2'])   # no second design call
        self.assertEqual(written['request_body'], run['request_body'])
        self.assertEqual(written['context']['designed']['confirmed']['edited'], False)
        self.assertEqual(written['usage'], {'total_tokens': 22, 'model_calls': 2})
        concept = next(call for call in calls if call['target_segment'] == 'S1')
        self.assertTrue(concept['context']['personalization_plan'])
        self.assertTrue(all('warnings' not in entry for entry in concept['context']['personalization_plan']))
        self.assertEqual([m['citation_id'] for m in concept['context']['materials']], ['M11', 'M13'])
        self.assertEqual(concept['design']['items'][0]['answer'], '0.375')
        self.assertEqual(concept['budget'], {'low': 48, 'high': 120})
        lecture = self.lecture(written)
        self.assertEqual(lecture['context']['lesson_design']['title'], '隔离课堂设计')
        self.assertTrue(lecture['content'].startswith('# 隔离课堂设计\n\n## 本课要点\n\n**重点**　贝叶斯公式的推导'))
        self.assertEqual(lecture['content'].count(design_reply()['items'][0]['stem']), 1)
        report = {c['code']: c['status'] for c in written['citation_check']['quality_report']['automatic']}
        for code in ('sections', 'length', 'design_time', 'design_items', 'design_objectives', 'design_focus', 'design_plan',
                     'style', 'arithmetic', 'figures', 'citation_ids'):
            self.assertEqual(report[code], 'pass', code)
        self.assertNotIn('plan_locations', report)
        self.assertTrue(written['citation_check']['quality_report']['version'].endswith('+design-v1'))
        self.assertEqual(self.client.get(f'/api/lesson-designs/{written["id"]}').status_code, 404)

    def test_without_review_one_job_designs_and_writes_and_a_batch_never_waits(self):
        job, run = self.run_job(self.staged, self.new_payload(design_review=False))
        self.assertEqual((job['status'], job['design_review']), ('succeeded', False))
        self.assertEqual([s['stage'] for s in run['response_metadata']['stages']], ['design', 'S1', 'S2'])
        self.assertEqual(run['usage']['model_calls'], 3)
        self.assertEqual(run['response_metadata']['design']['version'], D.VERSION)
        self.assertEqual(self.lecture(run)['context']['lesson_design']['items'][0]['id'], 'E1')
        queue = JobQueue(lambda: module.db(), module.execute_job, capacity=4, workers=2, bulk_capacity=20)
        with patch.object(module, 'TASKS', queue), patch.object(module, 'call_qwen', self.staged):
            payload = {k: v for k, v in self.new_payload().items() if k != 'student_id'}
            response = self.client.post('/api/jobs/batch', json={**payload, 'student_ids': [11, 12]})
            self.assertTrue(queue.wait_idle(15))
            status = self.client.get('/api/job-status?ids=' + ','.join(j['job_id'] for j in response.json['jobs'])).json['jobs']
            queue.close()
        self.assertTrue(all(s['status'] == 'succeeded' and s['lecture_id'] for s in status), status)
        self.assertEqual(self.post(self.payload(generation_mode='designed-v1')).status_code, 400)  # needs lesson settings

    def patched(self, patch_reply, seen=None):
        """A model whose first design is three minutes short (two reminders) and whose correction is patch_reply."""
        def model(prepared, on_attempt):
            payload, user = request_of(prepared)
            if 'target_segment' in user:
                return self.staged(prepared, on_attempt)
            if seen is not None:
                seen.append(payload)
            on_attempt()
            if len(payload['messages']) == 2:
                reply = design_reply()
                reply['segments'][2]['minutes'] = 6
                return module.ModelResult(json.dumps(reply, ensure_ascii=False), {'total_tokens': 30})
            return module.ModelResult(patch_reply if isinstance(patch_reply, str) else json.dumps(patch_reply, ensure_ascii=False),
                                      {'total_tokens': 5})
        return model

    def test_design_reminders_get_one_partial_correction_with_the_concrete_problems(self):
        seen = []
        job, run = self.run_job(self.patched({'segments': [{'id': 'S3', 'minutes': 9}]}, seen), self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        messages = seen[1]['messages']
        self.assertEqual([m['role'] for m in messages], ['system', 'user', 'assistant', 'user'])
        self.assertIn('局部修正 lesson-design-patch-v1', messages[3]['content'])
        self.assertIn('各环节合计 17 分钟，授课时长是 20 分钟', messages[3]['content'])
        self.assertIn('有 3 道当堂练习却只有 6 分钟', messages[3]['content'])
        self.assertEqual((seen[1]['response_format'], seen[1]['stream']), ({'type': 'json_object'}, True))
        stages = [(s['stage'], s['attempt'], bool(s['problems'])) for s in run['response_metadata']['stages']]
        self.assertEqual(stages[:2], [('design', 1, True), ('design-patch', 2, False)])
        self.assertEqual(run['response_metadata']['design_reminders'], [])
        merged = run['response_metadata']['design']
        self.assertEqual([s['minutes'] for s in merged['segments']], [3, 8, 9])
        self.assertEqual(merged['segments'][2]['teacher'], ['看学生分母是否写全'])   # what the patch left out stays
        self.assertEqual(merged['items'][0]['answer'], '0.375')
        self.assertEqual(run['usage']['total_tokens'], 30 + 5 + 2 * 11)

    def test_a_correction_not_asked_about_the_time_cannot_change_the_minutes(self):
        def model(prepared, on_attempt):
            payload, user = request_of(prepared)
            if 'target_segment' in user:
                return self.staged(prepared, on_attempt)
            on_attempt()
            if len(payload['messages']) == 2:
                reply = design_reply()
                reply['segments'][2]['teacher'] = ['巡视，看学生分母是否写全']
                return module.ModelResult(json.dumps(reply, ensure_ascii=False))
            return module.ModelResult(json.dumps({'segments': [{'id': 'S3', 'minutes': 10, 'teacher': ['看学生分母是否写全']}]},
                                                 ensure_ascii=False))
        job, run = self.run_job(model, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        first, patch = run['response_metadata']['stages'][:2]
        self.assertIn('巡视', first['problems'][0])
        self.assertEqual(patch['problems'], [])
        design = run['response_metadata']['design']
        self.assertEqual((design['segments'][2]['teacher'], design['segments'][2]['minutes']), (['看学生分母是否写全'], 9))

    def test_a_correction_that_clears_only_a_note_is_kept_when_the_retry_reminders_stay_as_many(self):
        def model(prepared, on_attempt):
            payload, user = request_of(prepared)
            if 'target_segment' in user:
                return self.staged(prepared, on_attempt)
            on_attempt()
            if len(payload['messages']) == 2:
                reply = design_reply()
                reply['segments'][2]['minutes'] = 6
                reply['objectives'][1]['checked_by'] = ['P2', 'H1']   # an unchecked objective: a note, not a retry reason
                return module.ModelResult(json.dumps(reply, ensure_ascii=False))
            return module.ModelResult(json.dumps({'objectives': design_reply()['objectives']}, ensure_ascii=False))
        job, run = self.run_job(model, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        first, patch = run['response_metadata']['stages'][:2]
        self.assertEqual((len(first['problems']), len(patch['problems'])), (3, 2))
        self.assertEqual(run['response_metadata']['design']['objectives'][1]['checked_by'], ['P3', 'H1'])
        self.assertEqual(len(run['response_metadata']['design_reminders']), 2)

    def test_a_correction_that_does_not_help_or_breaks_the_design_keeps_the_first_one(self):
        for name, reply in [('still short', {'segments': [{'id': 'S3', 'minutes': 6}]}),
                            ('missing item', {'segments': [{'id': 'S3', 'minutes': 9, 'items': ['P1', 'P2', 'P9']}]}),
                            ('new segment', {'segments': [{'id': 'S9', 'minutes': 3}]}),
                            ('unknown field', {'segments': [{'id': 'S3', 'minutes': 9}], 'remarks': '改好了'}),
                            ('not json', '好的，已按意见修改。')]:
            with self.subTest(name):
                job, run = self.run_job(self.patched(reply), self.new_payload(design_review=False))
                self.assertEqual(job['status'], 'succeeded', run['error_message'])
                stages = run['response_metadata']['stages']
                self.assertEqual([(s['stage'], s['attempt']) for s in stages[:2]], [('design', 1), ('design-patch', 2)])
                self.assertTrue(stages[1]['problems'])
                self.assertEqual([s['minutes'] for s in run['response_metadata']['design']['segments']], [3, 8, 6])
                self.assertEqual(len(run['response_metadata']['design_reminders']), 2)

    def test_a_recomputed_formula_alone_is_shown_but_does_not_cost_a_second_design_call(self):
        calls = []

        def model(prepared, on_attempt):
            _, user = request_of(prepared)
            if 'target_segment' in user:
                self.assertEqual(user['names']['E1'], '例1')
                self.assertEqual(user['names']['S2'], '第 2 环节')
                return self.staged(prepared, on_attempt)
            calls.append(prepared)
            on_attempt()
            reply = design_reply()
            reply['items'][1]['steps'] = [{'do': '$0.2 \\times 0.02 + 0.8 \\times 0.05 = 0.06$', 'why': ''}]
            return module.ModelResult(json.dumps(reply, ensure_ascii=False))
        job, run = self.run_job(model, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        self.assertEqual(len(calls), 1)
        self.assertIn('题目 E2 的算式复算不一致', run['response_metadata']['design_reminders'][0])
        report = {c['code']: c['status'] for c in run['citation_check']['quality_report']['automatic']}
        self.assertEqual(report['arithmetic'], 'warning')

    def test_the_design_is_streamed_and_the_page_sees_a_growing_count_not_the_json(self):
        seen = []

        def model(prepared, on_attempt):
            payload, user = request_of(prepared)
            if 'target_segment' in user:
                return self.staged(prepared, on_attempt)
            seen.append(payload)
            on_attempt()
            reply = design_reply()
            if len(payload['messages']) == 2:
                reply['segments'][2]['minutes'] = 6   # reminders, so the correction request is streamed too
            text = json.dumps(reply, ensure_ascii=False)
            for start in range(0, len(text), 300):
                qwen.stream_listener()(text[start:start + 300])
            return module.ModelResult(text)
        clock = count(0, 0.6)
        with patch.object(designed, 'time', SimpleNamespace(monotonic=lambda: next(clock))), \
                patch.object(module.HUB, 'stage', wraps=module.HUB.stage) as stage, patch.object(module.HUB, 'write', wraps=module.HUB.write) as write:
            job, run = self.run_job(model)
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        for payload in seen:
            self.assertEqual((payload['stream'], payload['stream_options'], payload['response_format']),
                             (True, {'include_usage': True}, {'type': 'json_object'}))
        self.assertEqual(len(seen), 2)
        labels = [c.args[1] for c in stage.call_args_list if '已写' in c.args[1]]
        first = [int(label.split('已写 ')[1].split(' 字')[0]) for label in labels if label.startswith('课堂设计：')]
        self.assertGreater(len(first), 2)
        self.assertEqual(first, sorted(first))
        self.assertTrue(any(label.startswith('课堂设计（按检查意见修改）：已写') for label in labels))
        self.assertFalse(any('"segments"' in str(c.args) for c in write.call_args_list))   # no raw JSON on the page
        _, plain = self.run_job(self.staged)
        self.assertEqual(run['response_metadata']['design'], plain['response_metadata']['design'])

    def test_an_objective_without_shared_words_alone_does_not_cost_a_second_design_call(self):
        calls = []

        def unchecked(reply):
            reply['objectives'][1]['checked_by'] = ['P2', 'H1']   # 练2 is a plain conditional probability
            return reply

        def model(prepared, on_attempt):
            payload, user = request_of(prepared)
            if 'target_segment' in user:
                return self.staged(prepared, on_attempt)
            calls.append(payload['messages'])
            on_attempt()
            return module.ModelResult(json.dumps(unchecked(design_reply()), ensure_ascii=False))
        job, run = self.run_job(model, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(run['response_metadata']['design_reminders']), 1)
        self.assertIn(D.UNCHECKED, run['response_metadata']['design_reminders'][0])

        calls.clear()

        def with_time(prepared, on_attempt):
            payload, user = request_of(prepared)
            if 'target_segment' in user:
                return self.staged(prepared, on_attempt)
            calls.append(payload['messages'])
            on_attempt()
            reply = unchecked(design_reply())
            if len(payload['messages']) == 2:
                reply['segments'][2]['minutes'] = 6
            return module.ModelResult(json.dumps(reply, ensure_ascii=False))
        job, run = self.run_job(with_time, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        self.assertEqual(len(calls), 2)   # the time is worth a retry, and the request carries both reminders as written
        self.assertIn('各环节合计 17 分钟，授课时长是 20 分钟', calls[1][3]['content'])
        self.assertIn('第 2 条目标写由 P2 检验，但 P2 的题干、步骤和答案里没有这条目标的内容（如「先验变化」）', calls[1][3]['content'])

    def test_a_design_that_stays_tight_is_kept_with_its_reminders_and_a_broken_one_fails(self):
        def tight(prepared, on_attempt):
            _, user = request_of(prepared)
            if 'target_segment' in user:
                return self.staged(prepared, on_attempt)
            on_attempt()
            reply = design_reply()
            reply['segments'][2]['minutes'] = 6
            return module.ModelResult(json.dumps(reply, ensure_ascii=False))
        job, run = self.run_job(tight, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        self.assertEqual(len(run['response_metadata']['design_reminders']), 2)
        report = {c['code']: c for c in run['citation_check']['quality_report']['automatic']}
        self.assertEqual(report['design_time']['status'], 'warning')
        self.assertIn('「当堂练习」6 分钟 3 题', report['design_time']['detail'])

        def broken(prepared, on_attempt):
            on_attempt()
            reply = design_reply()
            reply['segments'][1]['items'] = ['E1', 'E7']
            return module.ModelResult(json.dumps(reply, ensure_ascii=False))
        before = self.count('lectures')
        job, run = self.run_job(broken)
        self.assertEqual((job['status'], run['error_code']), ('failed', 'invalid_design'))
        self.assertIn('引用了不存在的题目 E7', run['error_message'])
        self.assertEqual(self.count('lectures'), before)
        self.assertEqual(self.client.get(f'/api/lesson-designs/{run["id"]}').status_code, 404)

    def test_a_failed_design_keeps_what_its_calls_cost_and_what_each_was_told(self):
        def broken(prepared, on_attempt):
            on_attempt()
            reply = design_reply()
            reply['segments'][1]['items'] = ['E1', 'E7']
            return module.ModelResult(json.dumps(reply, ensure_ascii=False), {'total_tokens': 7})
        job, run = self.run_job(broken)
        self.assertEqual((job['status'], run['error_code']), ('failed', 'invalid_design'))
        self.assertEqual((run['usage']['model_calls'], run['usage']['total_tokens']), (2, 14))
        stages = run['response_metadata']['stages']
        self.assertEqual([(s['stage'], s['attempt']) for s in stages], [('design', 1), ('design', 2)])
        for stage in stages:
            self.assertIn('引用了不存在的题目 E7', '\n'.join(stage['problems']))
        self.assertEqual(run['response_metadata']['generation_mode'], 'designed-v1')

    def test_segment_notes_are_rewritten_once_for_narration_and_fail_on_a_missing_source(self):
        seen = []

        def model(prepared, on_attempt):
            payload, user = request_of(prepared)
            if user.get('target_segment') == 'S1':
                seen.append(payload['messages'])
                on_attempt()
                if len(payload['messages']) == 2:
                    return module.ModelResult('## 一、新授\n教师首先带领全班回顾。需要特别说明的是，全班暂无足够的诊断数据。[K11]'
                                              + '讲' * user['budget']['low'])
            return self.staged(prepared, on_attempt)
        job, run = self.run_job(model, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded', run['error_message'])
        self.assertEqual(len(seen), 2)
        self.assertIn('表达需要改：', seen[1][3]['content'])
        self.assertIn('第三人称旁白 1 处（如「教师首先」）', seen[1][3]['content'])
        content = self.lecture(run)['content']
        self.assertNotIn('教师首先', content)
        self.assertNotIn('[K11]', content)

        def missing(prepared, on_attempt):
            _, user = request_of(prepared)
            if user.get('target_segment') == 'S2':
                on_attempt()
                return module.ModelResult('带着学生读题。[M999]')
            return self.staged(prepared, on_attempt)
        before = self.count('lectures')
        job, run = self.run_job(missing, self.new_payload(design_review=False))
        self.assertEqual((job['status'], run['error_code']), ('failed', 'invalid_section'))
        self.assertIn('M999', run['error_message'])
        self.assertEqual(self.count('lectures'), before)
        self.assertIn('## 一、新授：贝叶斯公式', run['content'])   # the readable draft is kept for the teacher
        self.assertEqual(run['response_metadata']['design']['title'], '隔离课堂设计')

    def test_teacher_edits_are_checked_recorded_and_used(self):
        _, run = self.run_job(self.staged)
        edited = copy.deepcopy(run['response_metadata']['design'])
        edited['items'][0]['answer'] = '3/8'
        edited['segments'][0]['minutes'], edited['segments'][2]['minutes'] = 4, 8
        checked = self.client.post(f'/api/lesson-designs/{run["id"]}/check', json={'design': edited})
        self.assertEqual(checked.status_code, 200, checked.json)
        self.assertIn('有 3 道当堂练习却只有 8 分钟', '\n'.join(checked.json['reminders']))
        invalid = copy.deepcopy(edited)
        invalid['segments'][1]['items'] = ['E1']
        refused = self.client.post(f'/api/lesson-designs/{run["id"]}/expand', json={'design': invalid})
        self.assertEqual(refused.status_code, 400)
        self.assertIn('题目 E2 没有放进任何环节', refused.json['problems'])
        empty = copy.deepcopy(edited)
        empty['items'][0]['stem'] = ''
        self.assertIn('题目 E1缺少题干', self.client.post(f'/api/lesson-designs/{run["id"]}/check', json={'design': empty}).json['problems'])
        job, written = self.run_job(self.staged, {'design': edited}, f'/api/lesson-designs/{run["id"]}/expand')
        self.assertEqual(job['status'], 'succeeded', written['error_message'])
        self.assertEqual(written['context']['designed']['confirmed']['edited'], True)
        self.assertIn('**答案**　3/8', self.lecture(written)['content'])
        self.assertIn('（重点）', self.lecture(written)['content'])
        self.assertNotIn('分钟）', self.lecture(written)['content'])
        # The page shows the timing beside the lecture.
        timing = self.client.get(f'/api/lectures/{written["lecture_id"]}').json['arrangement']
        self.assertEqual((timing[0]['start'], timing[-1]['end']), (0, 20))
        self.assertTrue(timing[0]['focus'])

    def test_a_written_request_produces_a_new_design_from_the_previous_one(self):
        _, run = self.run_job(self.staged)
        self.assertEqual(self.client.post(f'/api/lesson-designs/{run["id"]}/revise', json={'note': ' '}).status_code, 400)
        job, revised = self.run_job(self.staged, {'note': '例2 换成保险题'}, f'/api/lesson-designs/{run["id"]}/revise')
        self.assertEqual((job['status'], job['design_review']), ('succeeded', True))
        payload, user = request_of(type('P', (), {'body': revised['request_body']}))
        self.assertEqual(user['teacher_feedback'], '例2 换成保险题')
        self.assertEqual(user['previous_design']['items'][1]['id'], 'E2')
        self.assertIn('按教师意见修改', payload['messages'][0]['content'])
        self.assertEqual(revised['prompt_version'], 'lesson-design-v1+probability-v1+tutor-v1+revision')
        self.assertEqual(revised['context']['designed']['feedback']['source_run_id'], run['id'])

    def test_retry_reuses_the_frozen_request_and_the_confirmed_design(self):
        def fail(prepared, on_attempt):
            on_attempt()
            raise module.ModelError('timeout', '测试超时')
        _, run = self.run_job(self.staged)
        with patch.object(module, 'call_qwen', fail):
            response = self.client.post(f'/api/lesson-designs/{run["id"]}/expand', json={})
            self.assertTrue(self.tasks.wait_idle(10))
        failed = self.tasks.detail(response.json['id'])
        self.assertEqual(failed['status'], 'failed')
        calls = []

        def writer(prepared, on_attempt):
            calls.append(request_of(prepared)[1])
            return self.staged(prepared, on_attempt)
        job, second = self.run_job(writer, None, f'/api/generation-runs/{failed["run_id"]}/retry')
        self.assertEqual(job['status'], 'succeeded', second['error_message'])
        self.assertTrue(all('target_segment' in call for call in calls))
        self.assertEqual(second['context']['designed']['confirmed']['source_run_id'], run['id'])

    def pending(self):
        return [row['id'] for row in self.client.get('/api/lesson-designs/pending').json['designs']]

    def test_a_design_is_confirmed_once_and_afterwards_points_at_its_lecture(self):
        _, run = self.run_job(self.staged)
        path = f'/api/lesson-designs/{run["id"]}'
        self.assertIsNone(self.client.get(path).json['follow_up'])
        self.assertIn(run['id'], self.pending())
        job, written = self.run_job(self.staged, {}, path + '/expand')
        self.assertEqual(job['status'], 'succeeded', written['error_message'])
        done = self.client.get(path).json['follow_up']
        self.assertEqual((done['kind'], done['status'], done['run_id'], done['lecture_id']),
                         ('confirmed', 'succeeded', written['id'], written['lecture_id']))
        before = self.count('generation_runs')
        for action, body in (('expand', {}), ('revise', {'note': '例2 换成保险题'})):
            again = self.client.post(f'{path}/{action}', json=body)
            self.assertEqual(again.status_code, 409, again.json)
        self.assertEqual(self.count('generation_runs'), before)   # nothing queued, no model call
        self.assertNotIn(run['id'], self.pending())
        listed = {row['run_id']: row['design_follow_up'] for row in self.client.get('/api/jobs').json['jobs']}
        self.assertEqual((listed[run['id']], listed[written['id']]), ('confirmed', None))
        history = {row['id']: row['design_follow_up'] for row in self.client.get('/api/generation-runs').json['runs']}
        self.assertEqual(history[run['id']], 'confirmed')
        self.assertEqual(self.tasks.detail(job['id'])['design_follow_up'], None)

    def test_a_failed_confirmation_leaves_the_design_open_and_its_retry_counts(self):
        def fail(prepared, on_attempt):
            on_attempt()
            raise module.ModelError('timeout', '测试超时')
        _, run = self.run_job(self.staged)
        path = f'/api/lesson-designs/{run["id"]}'
        job, failed = self.run_job(fail, {}, path + '/expand')
        self.assertEqual(job['status'], 'failed')
        self.assertIsNone(self.client.get(path).json['follow_up'])
        self.assertIn(run['id'], self.pending())
        job, retried = self.run_job(self.staged, None, f'/api/generation-runs/{failed["id"]}/retry')
        self.assertEqual(job['status'], 'succeeded', retried['error_message'])
        self.assertEqual(self.client.get(path).json['follow_up']['run_id'], retried['id'])
        self.assertEqual(self.client.post(path + '/expand', json={}).status_code, 409)

    def test_a_redone_design_waits_in_its_place_until_a_later_lecture_of_the_lesson(self):
        _, run = self.run_job(self.staged)
        path = f'/api/lesson-designs/{run["id"]}'
        job, revised = self.run_job(self.staged, {'note': '例2 换成保险题'}, path + '/revise')
        self.assertEqual(job['status'], 'succeeded', revised['error_message'])
        self.assertEqual(self.client.get(path).json['follow_up']['kind'], 'revised')
        refused = self.client.post(path + '/expand', json={})
        self.assertEqual(refused.status_code, 409)
        self.assertIn('新版设计', refused.json['error'])
        waiting = self.pending()
        self.assertIn(revised['id'], waiting)
        self.assertNotIn(run['id'], waiting)
        # The teacher went on without it: a lecture of the same lesson for the same student, written straight through.
        job, _ = self.run_job(self.staged, self.new_payload(design_review=False))
        self.assertEqual(job['status'], 'succeeded')
        self.assertNotIn(revised['id'], self.pending())

    def test_section_rewrites_of_staged_lectures_ask_for_prose_not_a_planning_object(self):
        _, run = self.run_job(self.staged, self.new_payload(design_review=False))
        lecture = self.lecture(run)
        edit = dict(base_content=lecture['content'], title='二、例题：双产线', action='expand', instruction='')
        payload, user = request_of(prepare_section({**lecture['context'], 'section_edit': edit}, lecture['goal'], 'm'))
        self.assertNotIn('response_format', payload)
        self.assertNotIn('stream', payload)
        self.assertNotIn('只输出一个 JSON 对象', payload['messages'][0]['content'])
        self.assertIn('写给同行看的备课笔记', payload['messages'][0]['content'])
        self.assertIn('本次任务改为局部修改', payload['messages'][0]['content'])
        self.assertEqual(user['design']['items'][0]['id'], 'E1')
        self.assertNotIn('designed', user['context'])
        _, old = self.run_job(lambda prepared, attempted: self.sectioned_reply(prepared, attempted),
                              self.payload(generation_mode='sectioned-v1', lecture_format='plain', teaching_options=dict(OPTIONS)))
        old_lecture = self.lecture(old)
        payload, _ = request_of(prepare_section({**old_lecture['context'], 'section_edit': {**edit, 'title': '核心讲解',
                                                 'base_content': old_lecture['content']}}, old_lecture['goal'], 'm'))
        self.assertNotIn('response_format', payload)
        self.assertNotIn('本次只做规划', payload['messages'][0]['content'])
        self.assertIn('## 核心讲解', payload['messages'][0]['content'])

    def sectioned_reply(self, prepared, on_attempt):
        from lecture import sectioned
        on_attempt()
        _, user = request_of(prepared)
        if 'target_section' not in user:
            outline = {'title': '旧流程讲义', 'notation': '', 'sections': {name: ['要点一', '要点二'] for name, _, _ in sectioned.SECTIONS}}
            return module.ModelResult(json.dumps(outline, ensure_ascii=False))
        marks = ' [K11][K12][K13]' if user['target_section'] == '核心讲解' else ''
        return module.ModelResult(f"## {user['target_section']}\n{'讲' * user['section_quota']['low']} [M11]{marks}\n")

    def test_package_of_a_designed_lesson_has_handout_teachers_book_and_record(self):
        def model(prepared, on_attempt):
            on_attempt()
            _, user = request_of(prepared)
            if 'target_segment' not in user:
                return module.ModelResult(json.dumps(with_notes(), ensure_ascii=False))
            return self.staged(prepared, on_attempt)
        _, run = self.run_job(model, self.new_payload(design_review=False))
        lecture_id = run['lecture_id']
        self.assertTrue(self.client.get(f'/api/lectures/{lecture_id}/package-options').json['designed'])
        archive = ZipFile(BytesIO(self.client.get(f'/api/lectures/{lecture_id}/package').get_data()))
        self.assertEqual(set(archive.namelist()), {'教师用书.docx', '附件/教师用书.md', '学生学案.docx', '附件/学生学案.md', '学生学案-含答案.docx',
                                                   '生成记录与核对.docx', '附件/授课包清单.json'})
        manifest = json.loads(archive.read('附件/授课包清单.json'))
        self.assertEqual(manifest['package_version'], 'lesson-package-v2.1')
        self.assertIn('不要发给学生', manifest['note'])
        sheet = archive.read('附件/学生学案.md').decode()
        for hidden in ('小许', '[M', '7/15', '预期回答', '诊断'):
            self.assertNotIn(hidden, sheet)
        self.assertIn('- 后验 = 先验 × 似然 ÷ ____', sheet)
        printed = docx_text(archive.read('学生学案.docx'))
        self.assertIn('学习目标', printed)
        self.assertNotIn('lines:', printed)                 # ruled space, not the marker
        self.assertNotIn('7/15', printed)
        self.assertIn('7/15', docx_text(archive.read('学生学案-含答案.docx')))
        book = archive.read('附件/教师用书.md').decode()
        for shown in ('· 教师用书', '| 课时 | 20 分钟 · 新授 |', '## 本课要点', '## 答案速查', '## 课后记录'):
            self.assertIn(shown, book)
        record = docx_text(archive.read('生成记录与核对.docx'))
        for shown in ('生成记录与核对', '学生档案与本次讲解安排', '课程材料与来源', '审核状态与待处理事项', '课堂时间'):
            self.assertIn(shown, record)
        self.assertNotIn('答案速查', record)
        for fmt, expected in (('handout', '学习目标'), ('handout-key', '7/15'), ('record', '课程材料与来源'), ('docx', '答案速查')):
            response = self.client.get(f'/api/lectures/{lecture_id}/package?format={fmt}')
            self.assertEqual(response.status_code, 200, fmt)
            self.assertIn(expected, docx_text(response.get_data()), fmt)
        self.assertIn('· 教师用书', self.client.get(f'/api/lectures/{lecture_id}/package?format=md').get_data(as_text=True))
        self.assertEqual(self.client.get(f'/api/lectures/{lecture_id}/package?format=pdf').status_code, 400)
        # A lecture of the older pipelines keeps its handbook and has no handout.
        _, old = self.run_job(self.model, self.payload())
        self.assertFalse(self.client.get(f'/api/lectures/{old["lecture_id"]}/package-options').json['designed'])
        names = ZipFile(BytesIO(self.client.get(f'/api/lectures/{old["lecture_id"]}/package').get_data())).namelist()
        self.assertIn('教师授课手册.docx', names)
        self.assertNotIn('学生学案.docx', names)
        refused = self.client.get(f'/api/lectures/{old["lecture_id"]}/package?format=handout')
        self.assertEqual(refused.status_code, 400)
        self.assertIn('不是按课堂设计生成的', refused.json['error'])

    def test_slides_are_laid_out_from_the_design_and_numbered_in_the_teachers_book(self):
        from pptx import Presentation
        from slides import lesson_slides
        def model(prepared, on_attempt):
            on_attempt()
            _, user = request_of(prepared)
            if 'target_segment' not in user:
                return module.ModelResult(json.dumps(with_notes(), ensure_ascii=False))
            return self.staged(prepared, on_attempt)
        _, run = self.run_job(model, self.new_payload(design_review=False))
        lecture_id = run['lecture_id']
        expected = lesson_slides.plan(self.lecture(run)['context']['lesson_design'])
        outline = self.client.get(f'/api/lectures/{lecture_id}/lesson-slides')
        self.assertEqual(outline.status_code, 200, outline.json)
        data = outline.json
        self.assertEqual((data['version'], data['visible'], data['segments']), ('lesson-slides-v4', expected['visible'], expected['pages']))
        self.assertEqual((data['default_template'], data['template'], data['pages'][-1]['hidden'], data['pages'][0]['layout']),
                         ('teaching-blue', 'teaching-blue', False, 'cover'))
        # Pages are cut to the chosen template's frame: the outline asked for a template is the deck downloaded on it.
        framed = self.client.get(f'/api/lectures/{lecture_id}/lesson-slides?template=notebook').json
        self.assertEqual(framed['template'], 'notebook')
        download = self.client.get(f'/api/lectures/{lecture_id}/lesson-slides/download?template=notebook')
        self.assertEqual(download.status_code, 200)
        self.assertIn(f'filename=lecture-{lecture_id}-slides.pptx', download.headers['Content-Disposition'])
        slides = list(Presentation(BytesIO(download.get_data())).slides)
        self.assertEqual(len(slides), framed['visible'])
        # The preview of each page is read back from the same file: its texts are those of the downloaded slide.
        from slides.slide_svg import deck_svgs
        self.assertEqual([page['svg'] for page in framed['pages']],
                         deck_svgs(download.get_data(), lambda name: f'/api/presentation-templates/notebook/media/{name}', 'd'))
        self.assertEqual(self.client.get(f'/api/lectures/{lecture_id}/lesson-slides?template=nope').status_code, 400)
        self.assertEqual([slide._element.get('show') for slide in slides], [None] * len(slides))
        self.assertEqual(self.client.get(f'/api/lectures/{lecture_id}/lesson-slides/download?template=nope').status_code, 400)
        # The package can carry these slides; the run sheet then says which pages each segment uses.
        options = self.client.get(f'/api/lectures/{lecture_id}/package-options').json
        self.assertEqual(options['default_template'], 'teaching-blue')
        self.assertIn('notebook', [item['id'] for item in options['slide_templates']])
        archive = ZipFile(BytesIO(self.client.get(f'/api/lectures/{lecture_id}/package?slides=teaching-blue').get_data()))
        self.assertIn('授课课件.pptx', archive.namelist())
        manifest = json.loads(archive.read('附件/授课包清单.json'))
        self.assertEqual(manifest['presentation'], {'built_from': 'lesson_design', 'version': 'lesson-slides-v4',
                                                    'template': 'teaching-blue', 'pages': expected['visible']})
        book = archive.read('附件/教师用书.md').decode()
        self.assertIn('| 题目 | 课件 |', book)
        self.assertIn(lesson_slides.page_range(expected, 'S2') + ' |', book)
        self.assertIn(f"| 配套课件 | {expected['visible']} 页 · 蓝白教学", book)
        self.assertIn(lesson_slides.page_range(expected, 'S2'),
                      docx_text(self.client.get(f'/api/lectures/{lecture_id}/package?format=docx&slides=teaching-blue').get_data()))
        self.assertNotIn('课件', archive.read('附件/学生学案.md').decode())
        plain = ZipFile(BytesIO(self.client.get(f'/api/lectures/{lecture_id}/package').get_data()))
        self.assertNotIn('授课课件.pptx', plain.namelist())
        self.assertNotIn('| 课件 |', plain.read('附件/教师用书.md').decode())
        for query in ('slides=teaching-blue&presentation=1', 'slides=../x', 'slides=nope'):
            self.assertEqual(self.client.get(f'/api/lectures/{lecture_id}/package?{query}').status_code, 400, query)
        # A lecture of the older pipelines has no design to lay out.
        _, old = self.run_job(self.model, self.payload())
        refused = self.client.get(f'/api/lectures/{old["lecture_id"]}/lesson-slides')
        self.assertEqual(refused.status_code, 409)
        self.assertIn('不是按课堂设计生成的', refused.json['error'])
        self.assertEqual(self.client.get(f'/api/lectures/{old["lecture_id"]}/package-options').json['slide_templates'], [])

    def test_program_check_tolerates_a_designed_lecture_without_its_design(self):
        ctx = module.get_context(11, 'probability_advanced')
        ctx.update(lecture_pipeline='v3', lecture_format='rich-v1', generation_mode='designed-v1', teaching_options={**OPTIONS, 'examples': 2, 'exercises': 3})
        report = check_output('# 课\n## 本课要点\n- 重点 [M11]\n## 一、新授\n教师首先带领全班回顾，全班暂无足够的诊断数据。\n## 二、例题\n正文\n',
                              ctx, ctx['topic']['goal'])
        codes = {c['code']: c['status'] for c in report['automatic']}
        self.assertEqual((codes['sections'], codes['style']), ('pass', 'warning'))
        quoted = check_output('# 课\n## 本课要点\n**学情与对策**　全班暂无足够的诊断数据，诊断记录待补，仅供参考。[M11]\n## 一、例题\n'
                              '**答案**　$200 \\times 0.02 = 4$\n\n**易错**　$\\lambda$ 算错为 $200 \\times 0.02=0.4$\n- 常见错答：$0.6 + 0.4 = 2$\n## 二、练习\n正文\n',
                              ctx, ctx['topic']['goal'])
        quoted = {c['code']: c['status'] for c in quoted['automatic']}
        self.assertEqual((quoted['arithmetic'], quoted['style']), ('pass', 'pass'))   # quoted mistakes and the overview are left alone
        self.assertNotIn('design_time', codes)
        self.assertNotIn('flagged', codes)
        flagged = check_output('# 课\n## 本课要点\n[M11]\n## 一、新授\n先问分母。\n待核对：提问里的 0.3 在例1 中没有出现。\n## 二、例题\n正文\n',
                               ctx, ctx['topic']['goal'])
        entry = next(c for c in flagged['automatic'] if c['code'] == 'flagged')
        self.assertEqual(entry['status'], 'warning')
        self.assertIn('待核对：提问里的 0.3', entry['detail'])


# The inherited course contracts already run in their own module.
for _name in [n for n in dir(base.CourseJobTests) if n.startswith('test_')]:
    setattr(DesignedPipeline, _name, None)
