"""Slides laid out from a lesson design: formulas as editable text, page planning, every template,
and the run sheet's page numbers. No database and no model call; the routes and the package are
tested in test_lesson_design.DesignedPipeline.
"""
import copy
import json
import unittest
from io import BytesIO
from zipfile import ZipFile

from pptx import Presentation

from test_lesson_design import CONTEXT, TREE, with_notes   # first: it puts server/ on the import path
from lecture import design as D
from render import figures
from render import handouts
from slides import lesson_layout as L
from slides import lesson_slides as LS
from render import mathtext
from render import packages
from slides.ppt_templates import available_templates, template_record
from slides.pptkit_export import LESSON_TEMPLATE_ERROR, build_lesson_pptx


def lesson():
    return D.validate(with_notes(), CONTEXT)[0]


def frame(template):
    return L.frame_for(template_record(template))


def texts(slide):
    return '\n'.join(shape.text_frame.text for shape in slide.shapes if shape.has_text_frame)


class FormulaText(unittest.TestCase):
    def test_latex_becomes_text_with_real_scripts_and_math_spacing(self):
        runs = mathtext.runs('$P(A_1\\mid B) = \\frac{0.012}{0.032}$')
        self.assertEqual(''.join(run.text for run in runs), 'P(A1 | B) = 0.012/0.032')
        self.assertIn(('1', 'sub'), [(run.text, run.script) for run in runs])
        self.assertTrue(all(run.math for run in runs))
        self.assertEqual({run.text: run.italic for run in runs if run.text in ('P', 'A', 'B')}, {'P': True, 'A': True, 'B': True})
        self.assertFalse(any(run.italic for run in runs if any(c.isdigit() for c in run.text)))
        self.assertEqual(mathtext.plain('$P(A_1\\mid B) = \\frac{0.012}{0.032}$'), 'P(A₁ | B) = 0.012/0.032')
        self.assertEqual(mathtext.plain('$x^2 - 1 = 0$'), 'x² − 1 = 0')
        self.assertEqual(mathtext.plain('$\\binom{5}{2}p^2(1-p)^3$'), 'C₅²p²(1 − p)³')
        self.assertEqual(mathtext.plain('两条产线 $A_1$、$A_2$'), '两条产线 A₁、A₂')

    def test_a_fraction_brackets_only_what_would_read_wrong(self):
        for latex, shown in (('\\frac{P(A\\cap B)}{P(B)}', 'P(A∩B)/P(B)'), ('\\frac{P(A_1)P(D\\mid A_1)}{P(D)}', 'P(A₁)P(D | A₁)/P(D)'),
                             ('\\frac{a}{b+c}', 'a/(b + c)'), ('\\frac{1}{1-p}', '1/(1 − p)'),
                             ('\\frac{a}{P(A)P(B)}', 'a/(P(A)P(B))'), ('\\frac{x}{(a)(b)}', 'x/((a)(b))')):
            self.assertEqual(mathtext.plain(f'${latex}$'), shown, latex)

    def test_gaps_are_blank_until_answers_fill_them_in_order(self):
        blank = mathtext.runs('$P(D) = ____$ 和 ____')
        self.assertEqual([run.mark for run in blank if run.mark], ['blank', 'blank'])
        self.assertTrue(all(run.text == mathtext.BLANK for run in blank if run.mark))
        filled = mathtext.runs('$P(D) = ____$ 和 ____', ['0.032', '全概率'])
        self.assertEqual([run.text for run in filled if run.mark == 'answer'], ['0.032', '全概率'])
        self.assertEqual(mathtext.plain('后验 = 先验 × 似然 ÷ ____'), '后验 = 先验 × 似然 ÷ ____')
        self.assertEqual(mathtext.plain('后验 = 先验 × 似然 ÷ ____', ['全概率']), '后验 = 先验 × 似然 ÷ 【全概率】')

    def test_a_gap_inside_a_formula_reaches_the_word_handout_as_a_line(self):
        self.assertEqual(D.open_gaps('若 $P(D) = ____$，则 ____'), '若 $P(D) = \\gap$，则 ____')
        self.assertEqual(D.open_gaps('$____ x + ____$'), '$\\gap x + \\gap$')
        self.assertEqual(D.filled({'text': '$P(D) = ____$ 且 ____', 'answer': '0.032；全概率'}),
                         '$P(D) = \\text{【}\\text{0.032}\\text{】}$ 且 【全概率】')
        reply = with_notes()
        reply['segments'][0]['notes'].append({'text': '若 $P(D) = ____$，则分母不能为 ____', 'answer': '0.032；0'})
        design = D.validate(reply, CONTEXT)[0]
        sheet = handouts.student_handout(design)
        self.assertIn('- 若 $P(D) = \\gap$，则分母不能为 ____', sheet)
        xml = ZipFile(BytesIO(packages.markdown_docx(sheet))).read('word/document.xml').decode()
        self.assertIn('＿＿＿＿', xml)           # drawn inside the Word formula
        self.assertNotIn('\\gap', xml)          # never the source
        key = handouts.student_handout(design, answers=True)
        self.assertIn('- 若 $P(D) = \\text{【}\\text{0.032}\\text{】}$，则分母不能为 【0】', key)


class SlidePlan(unittest.TestCase):
    def setUp(self):
        self.design = lesson()
        self.deck = LS.plan(self.design, label='隔离课堂设计', lines=['大学 · 概率论'])
        self.pages = LS.outline(self.deck)

    def test_pages_follow_the_class_order_and_say_nothing_about_how_they_were_made(self):
        self.assertEqual(self.deck['version'], 'lesson-slides-v4')
        self.assertEqual(self.deck['pages'], {'S1': [2, 3], 'S2': [4, 7], 'S3': [8, 9], 'homework': [10, 10]})
        self.assertEqual((self.deck['visible'], len(self.deck['slides'])), (10, 10))
        # Composed pages: the probability tree under the example it belongs to, the three practice problems on one
        # page, each answer under its problem.
        self.assertEqual([page['layout'] for page in self.pages],
                         ['cover', 'points', 'points', 'problems', 'steps', 'problems', 'steps', 'problems', 'answers', 'homework'])
        self.assertEqual(self.deck['slides'][3]['figure']['type'], 'probability_tree')
        self.assertEqual([row['stem'] for row in self.deck['slides'][8]['rows']],
                         [self.deck['slides'][7]['items'][n]['stem'] for n in range(3)])
        self.assertEqual([page['hidden'] for page in self.pages], [False] * 10)
        everything = '\n'.join(page['title'] + '\n'.join(page['body']) + page['notes'] for page in self.pages)
        for hidden in ('AI', '程序', '模型', '依据材料', 'M13'):
            self.assertNotIn(hidden, everything)
        self.assertEqual((LS.page_range(self.deck, 'S1'), LS.page_range(self.deck, 'homework'), LS.page_range(self.deck, 'S9')),
                         ('第 2—3 页', '第 10 页', ''))
        cover = self.pages[0]
        self.assertEqual(cover['body'], ['能用贝叶斯公式求后验', '能说明先验变化的影响'])
        for shown in ('重点：贝叶斯公式的推导', '难点：区分两个方向的条件概率', '学情与对策：'):
            self.assertIn(shown, cover['notes'])

    def test_slides_quote_the_handout_problems_and_keep_answers_for_later_pages(self):
        shown = '\n'.join(line for page in self.pages for line in page['body'])
        for item in self.design['items']:
            self.assertIn(mathtext.plain(handouts._clean(item['stem'])), shown, item['id'])
        notes, filled = self.pages[1], self.pages[2]
        self.assertIn('后验 = 先验 × 似然 ÷ ____', notes['body'])
        self.assertIn('后验 = 先验 × 似然 ÷ 【全概率】', filled['body'])
        self.assertEqual(filled['title'], '贝叶斯公式（填空答案）')
        self.assertIn('想一想：分母是什么？', notes['body'])
        example, practice = self.pages[3], self.pages[7]
        self.assertEqual(example['body'], ['两条产线 A₁、A₂ 的产量占比为 0.6、0.4，次品率为 0.02、0.05。抽到一件次品，求它来自 A₁ 的概率。',
                                           '【图】双产线'])
        for page in (example, practice):
            for answer in ('0.375', '7/15', '变小'):
                self.assertNotIn(answer, '\n'.join(page['body']))
        self.assertIn('练1 答案：7/15', practice['notes'])           # the teacher sees it in the notes
        self.assertEqual(self.pages[8]['body'], ['练1　7/15', '练2　0.2', '练3　变小'])
        self.assertIn('答案：0.375', self.pages[4]['body'])
        everything = shown + '\n'.join(page['title'] + page['notes'] for page in self.pages)
        for hidden in ('$', '\\frac', '\\mid', '[M13]', 'AI 改编稿', 'S1', 'E1'):
            self.assertNotIn(hidden, everything)

    def test_every_template_draws_the_deck_and_passes_the_layout_check(self):
        semantic = [item['id'] for item in available_templates() if item['semantic']]
        self.assertGreaterEqual(len(semantic), 9)
        long = with_notes()
        long['items'][0]['steps'] = [{'do': f'$P(D) = 0.6 \\times 0.02 + 0.4 \\times 0.05 + {n} \\times 0.001 = 0.03{n}$',
                                      'why': f'第 {n} 步：把每条产线的贡献逐项加起来，不能漏掉任何一项'} for n in range(1, 9)]
        long['items'] += [dict(copy.deepcopy(long['items'][2]), id=f'P{n}', title='',
                               stem='某校三个年级人数之比为 3:3:4，各年级近视率依次为 0.30、0.42、0.55。随机抽一名学生发现近视，'
                                    f'求他来自三年级的概率，并说明先验改变时后验怎样变化（第 {n} 组数据）。')
                          for n in range(4, 10)]
        long['segments'][2]['items'] += [f'P{n}' for n in range(4, 10)]
        long['segments'][2]['minutes'] = 9
        crowded = D.validate(long, CONTEXT)[0]
        self.assertGreater(LS.plan(crowded, label='很长的一节课')['visible'], self.deck['visible'])
        for design, label in ((self.design, '隔离课堂设计'), (crowded, '很长的一节课')):
            for template in semantic:
                deck = LS.plan(design, label=label, frame=frame(template))
                prs = Presentation(BytesIO(build_lesson_pptx(deck, template)))
                slides = list(prs.slides)
                self.assertEqual(len(slides), len(deck['slides']), template)
                self.assertEqual([slide._element.get('show') for slide in slides], [None] * len(slides), template)
                drawn = '\n'.join(texts(slide) for slide in slides)
                for hidden in ('$', '\\frac', '\\times'):
                    self.assertNotIn(hidden, drawn, template)
                self.assertTrue(all(slide.notes_slide.notes_text_frame.text.strip() for slide in slides), template)
        with self.assertRaisesRegex(ValueError, LESSON_TEMPLATE_ERROR):
            build_lesson_pptx(self.deck, 'no-such-template')

    def test_every_figure_kind_stays_inside_its_card_in_every_template(self):
        specs = [TREE,
                 {'type': 'number_line', 'min': -2, 'max': 8, 'points': [{'x': 5, 'label': 'x = 5'}]},
                 {'type': 'balance', 'steps': [{'left': '3x + 5', 'right': '20'}, {'left': 'x', 'right': '5'}], 'solution': {'x': 5}},
                 {'type': 'function_plot', 'x': [0, 8], 'functions': [{'expr': '0.5*exp(-0.5*x)'}, {'expr': '2exp(-2x)'}]},
                 {'type': 'bar_chart', 'bars': [{'label': '先验', 'value': 0.6}, {'label': '后验', 'value': 0.375}]}]
        self.assertEqual({spec['type'] for spec in specs}, set(figures.TYPES))
        semantic = [item['id'] for item in available_templates() if item['semantic']]
        for group in (specs[:3], specs[3:]):
            reply = with_notes()
            reply['figures'] = [{'segment': segment['id'], 'spec': spec} for segment, spec in zip(reply['segments'], group)]
            design = D.validate(reply, CONTEXT)[0]
            drawn = [len(figures.build(json.dumps(spec, ensure_ascii=False))[1].items) for spec in group]
            for template in semantic:
                prs = Presentation(BytesIO(build_lesson_pptx(LS.plan(design, label='图示页', frame=frame(template)), template)))
                width, height = prs.slide_width, prs.slide_height
                cards = [(list(slide.shapes), [shape.name for shape in slide.shapes].index('图'))
                         for slide in prs.slides if '图' in [shape.name for shape in slide.shapes]]
                self.assertEqual(len(cards), len(group), template)
                for (shapes, at), count in zip(cards, drawn):
                    card, slack = shapes[at], height // 100
                    self.assertTrue(0 <= card.left and card.left + card.width <= width and card.top + card.height <= height, template)
                    for shape in shapes[at + 1:at + 1 + count]:
                        self.assertGreaterEqual(shape.left, card.left - slack, (template, shape.name))
                        self.assertGreaterEqual(shape.top, card.top - slack, (template, shape.name))
                        self.assertLessEqual(shape.left + shape.width, card.left + card.width + slack, (template, shape.name))
                        self.assertLessEqual(shape.top + shape.height, card.top + card.height + slack, (template, shape.name))
                        for run in (r for p in shape.text_frame.paragraphs for r in p.runs) if shape.has_text_frame else ():
                            self.assertGreater(run.font.size, height / 80, (template, run.text))   # still readable when projected

    def test_run_sheet_names_the_slides_and_an_edited_sheet_gets_its_own_table(self):
        pages = {segment: LS.page_range(self.deck, segment) for segment in self.deck['pages']}
        self.assertNotIn('课件', D.schedule(self.design))
        sheet = D.schedule(self.design, pages)
        self.assertIn('| 时间 | 环节 | 学生 | 题目 | 课件 |', sheet)
        self.assertIn('| 例题：双产线 | 独立完成 | 例1、例2 | 第 4—7 页 |', sheet)
        lesson_text = D.document(self.design, {'S1': '先问分母是什么。'}, CONTEXT)
        book = handouts.teacher_book(self.design, lesson_text, [('课程', '概率论')], pages)
        self.assertIn('第 4—7 页 |', book)
        self.assertNotIn('**课件页码**', book)
        # The book puts the suggested timing between the overview and the first segment.
        self.assertLess(book.index('## 本课要点'), book.index('## 建议的课堂安排'))
        self.assertLess(book.index('## 建议的课堂安排'), book.index('## 一、'))
        self.assertEqual(handouts.teacher_book(self.design, lesson_text, []),
                         handouts.teacher_book(self.design, lesson_text, [], None))
        # A printed [M13] is looked up in the book itself.
        parts = {'lecture': {'context': {'materials': [{'id': 13, 'title': '贝叶斯公式', 'source_title': '教材', 'section': '1.4'},
                                                       {'id': 14, 'title': '未引用'}]}}}
        sources = packages.book_sources(parts, lesson_text)
        self.assertEqual(sources, [('M13', '贝叶斯公式 · 教材 · 1.4')])
        cited = handouts.teacher_book(self.design, lesson_text, [], None, sources)
        self.assertIn('**资料对照**（正文里方括号中的编号）\n\n| 编号 | 资料 |\n| --- | --- |\n| M13 | 贝叶斯公式 · 教材 · 1.4 |', cited)
        self.assertLess(cited.index('**资料对照**'), cited.index('## 答案速查'))
        self.assertNotIn('**资料对照**', book)
        # A lesson written before the timing left the handout keeps its own run sheet.
        lesson_text = lesson_text.replace('\n\n## 一、', '\n\n**课堂流程**\n\n' + D.schedule(self.design) + '\n\n## 一、', 1)
        book = handouts.teacher_book(self.design, lesson_text, [], pages)
        self.assertNotIn('## 建议的课堂安排', book)
        self.assertIn('| 例题：双产线 | 独立完成 | 例1、例2 | 第 4—7 页 |', book)
        edited = lesson_text.replace(D.schedule(self.design), '老师改过的课堂流程')
        book = handouts.teacher_book(self.design, edited, [], pages)
        self.assertIn('老师改过的课堂流程', book)
        self.assertIn('**课件页码**\n\n| 环节 | 课件 |\n| --- | --- |\n| 新授：贝叶斯公式 | 第 2—3 页 |', book)


if __name__ == '__main__':
    unittest.main()
