"""What a reader sees on the drawn slides: no text running into other text on any template, no title that
leaves one or two characters alone, no source marker on a page students see, and a page that uses its
template's own frame instead of a shrunken 16:9 page. Measured on the saved file by slides/slide_quality.py
and ppt-kit's check(). No database and no model call.
"""
import copy
import unittest
from io import BytesIO

from pptx import Presentation
from pptx.util import Pt

from test_lesson_design import CONTEXT, with_notes   # first: it puts server/ on the import path
from lecture import design as D
from slides import lesson_layout as L
from slides import lesson_slides as LS
from slides import slide_quality as Q
from slides.ppt_templates import available_templates, template_record
from slides.pptkit_export import build_lesson_pptx, check

BALANCE = {'type': 'balance', 'title': '移项即等式两边同减 [M13]', 'solution': {'x': 6},
           'steps': [{'left': '2x + 5', 'right': '17', 'note': '原方程 [M13]'},
                     {'left': '2x + 5 - 5', 'right': '17 - 5', 'note': '两边同减 5 [M13]'},
                     {'left': '2x', 'right': '12', 'note': '化简'}]}


def designs():
    """The test lesson, the same lesson with a long title and a figure whose labels carry source markers,
    and a crowded lesson with long solutions and many problems."""
    plain = with_notes()
    marked = with_notes()
    marked['title'] = '一元一次方程：从等式到移项'
    marked['figures'].append({'segment': 'S1', 'spec': copy.deepcopy(BALANCE)})
    crowded = with_notes()
    crowded['title'] = '贝叶斯公式推导与先验敏感性'
    crowded['items'][0]['steps'] = [{'do': f'$P(D) = 0.6 \\times 0.02 + 0.4 \\times 0.05 + {n} \\times 0.001 = 0.03{n}$',
                                     'why': f'第 {n} 步：把每条产线的贡献逐项加起来，不能漏掉任何一项'} for n in range(1, 7)]
    crowded['items'] += [dict(copy.deepcopy(crowded['items'][2]), id=f'P{n}', title='',
                              stem='某校三个年级人数之比为 3:3:4，各年级近视率依次为 0.30、0.42、0.55。随机抽一名学生'
                                   f'发现近视，求他来自三年级的概率（第 {n} 组数据）。') for n in range(4, 8)]
    crowded['segments'][2]['items'] += [f'P{n}' for n in range(4, 8)]
    return [D.validate(reply, CONTEXT)[0] for reply in (plain, marked, crowded)]


def planned(design, template):
    """The deck of a design cut to a template's frame, and the saved file drawn on that template."""
    deck = LS.plan(design, label=design['title'], lines=['大学 · 概率论'], frame=L.frame_for(template_record(template)))
    return deck, build_lesson_pptx(deck, template)


class ReaderChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.designs = designs()
        cls.templates = [item['id'] for item in available_templates() if item['semantic']]
        cls.built = {(n, template): planned(design, template)
                     for n, design in enumerate(cls.designs) for template in cls.templates}
        cls.decks = [cls.built[n, 'teaching-blue'][0] for n in range(len(cls.designs))]

    def test_no_text_runs_into_other_text_on_any_template(self):
        for (n, template), (_, data) in self.built.items():
            found = [i for i in Q.issues(data) if i[0] == 'overlap']
            self.assertEqual(found, [], (n, template))

    def test_a_formula_is_never_broken_inside(self):
        # Spaces inside a formula do not break, except after a relation sign outside brackets.
        for (n, template), (_, data) in self.built.items():
            self.assertEqual([i for i in Q.issues(data) if i[0] == 'formula'], [], (n, template))
        self.assertEqual(L.chars('$P(X = k) = 0.2$'), 'P(X\u00a0=\u00a0k)\u00a0= 0.2')
        self.assertEqual(L.chars('$P(A_1\\mid D)$'), 'P(A1\u00a0|\u2060\u00a0D)')
        # The planner measures a formula as one word: it moves to the next line whole.
        formula = L.chars('$P(A_1\\mid D) + P(A_2\\mid D)$')
        width = L.width_of(formula, 20) + 10           # the formula fits a line, but not after 「解得」
        self.assertEqual(L.lines_of('解得 ' + formula, 20, width), 2)

    def test_a_template_uses_its_own_frame_and_never_shrinks_the_text(self):
        # A 4:3 master gets a 4:3 page: the title rule spans the slide, not a letterboxed 16:9 page in the middle.
        for (n, template), (deck, data) in self.built.items():
            self.assertEqual(deck['frame'], template)
            prs = Presentation(BytesIO(data))
            g, unit = L.frame_for(template_record(template)), prs.slide_height / 12700 / 720
            if template_record(template)['profile']['region'] == (0, 0, 1, 1):
                self.assertEqual(round(g.WIDTH), round(prs.slide_width / 12700 / unit) - 128, template)
            rule = max((shape for shape in prs.slides[1].shapes if shape.shape_type == 9), key=lambda shape: shape.width)
            self.assertAlmostEqual(rule.left / 12700 / unit, g.LEFT, delta=1, msg=(n, template))
            self.assertAlmostEqual(rule.width / 12700 / unit, g.WIDTH, delta=1, msg=(n, template))
            # Sizes are planned in layout units (1/720 of the slide height): no template takes text below the
            # smallest readable size, as the old fit into a 16:9 box did on 4:3 and framed masters.
            sizes = [run.font.size.pt / unit for slide in prs.slides for shape in slide.shapes
                     if shape.has_text_frame and shape.name in Q.BODY
                     for p in shape.text_frame.paragraphs for run in p.runs if run.font.size]
            self.assertGreaterEqual(min(sizes), L.SMALLEST - 0.05, (n, template))
            self.assertEqual([i for i in Q.issues(data) if i[0] == 'small'], [], (n, template))

    def test_pages_are_composed_instead_of_cut_per_item(self):
        # The page uses its room: few pages end in the upper part of the content area, the problems of a
        # practice share a page, each answer comes under its problem, and a solution keeps its problem in sight.
        for (n, template), (deck, data) in self.built.items():
            self.assertLessEqual(len(Q.sparse_pages(data)), max(1, deck['visible'] // 10), (n, template))
        crowded = self.built[2, 'teaching-blue'][0]
        practice = [page for page in crowded['slides'] if page['layout'] == 'problems' and len(page['items']) > 2]
        self.assertTrue(practice)
        plain = self.built[0, 'teaching-blue'][0]
        answers = [page for page in plain['slides'] if page['layout'] == 'answers']
        self.assertTrue(answers and all(row.get('stem') for page in answers for row in page['rows']))
        # ... unless repeating the problems would take more pages than the answers alone.
        self.assertFalse(any(row.get('stem') for page in crowded['slides'] if page['layout'] == 'answers' for row in page['rows']))
        self.assertTrue(any(page['layout'] == 'steps' and page.get('strip') for page in plain['slides']))
        # A solution split over pages: about equal halves at one size, the answer on the last page.
        steps = [page for page in crowded['slides'] if page['layout'] == 'steps' and page['title'].startswith('例1')]
        self.assertEqual(len({page['size'] for page in steps}), 1)
        self.assertTrue(steps[-1]['tail'][0].startswith('答案'))

    def test_the_deck_is_drawn_only_on_the_template_it_was_cut_for(self):
        with self.assertRaisesRegex(ValueError, '版面'):
            build_lesson_pptx(self.decks[0], 'notebook')
        short = self.built[2, 'notebook'][0]
        self.assertGreaterEqual(short['visible'], self.decks[2]['visible'])   # a shorter frame never needs fewer pages

    def test_a_shrunken_page_keeps_its_line_pitch_in_proportion(self):
        # Native 4:3 masters shrink the page; spacing set in points must shrink with the font.
        for template in ('simple-dark', 'notebook', 'technical-office'):
            prs = Presentation(BytesIO(self.built[2, template][1]))
            ratios = {round(p.line_spacing.pt / max(r.font.size.pt for r in p.runs if r.font.size), 2)
                      for slide in prs.slides for shape in slide.shapes
                      if shape.has_text_frame and shape.name in ('要点', '题干', '小结', '答案')
                      for p in shape.text_frame.paragraphs if p.runs and hasattr(p.line_spacing, 'pt')}
            self.assertTrue(ratios and all(1.25 <= ratio <= 1.35 for ratio in ratios), (template, ratios))

    def test_a_wrapping_cover_title_leaves_no_character_alone(self):
        for n in range(len(self.designs)):
            for template in ('teaching-blue', 'simple-dark', 'vivid-blue'):
                found = [i for i in Q.issues(self.built[n, template][1]) if i[0] == 'orphan']
                self.assertEqual(found, [], (n, template))

    def test_students_see_no_source_marker_even_inside_a_figure(self):
        marked = self.decks[1]
        self.assertTrue(any(page.get('figure', {}).get('type') == 'balance' for page in marked['slides']))
        for template in ('teaching-blue', 'notebook'):
            self.assertEqual([i for i in Q.issues(self.built[1, template][1]) if i[0] == 'marker'], [])
        spec = D.figure_spec(self.designs[1], BALANCE)
        self.assertEqual(spec['title'], '移项即等式两边同减')
        self.assertEqual([step['note'] for step in spec['steps']], ['原方程', '两边同减 5', '化简'])


class Detection(unittest.TestCase):
    """The checks see the faults they exist for."""

    def deck_with(self, draw):
        prs = Presentation()
        prs.slide_width, prs.slide_height = Pt(1280), Pt(720)
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        draw(slide)
        out = BytesIO()
        prs.save(out)
        return out.getvalue()

    @staticmethod
    def box(slide, name, x, y, w, h, text, size, pitch=None):
        shape = slide.shapes.add_textbox(Pt(x), Pt(y), Pt(w), Pt(h))
        shape.name = name
        frame = shape.text_frame
        frame.word_wrap = True
        frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
        paragraph = frame.paragraphs[0]
        paragraph.line_spacing = Pt(pitch) if pitch else 1.3
        run = paragraph.add_run()
        run.text = text
        run.font.size = Pt(size)
        return shape

    def test_check_measures_spacing_set_in_points(self):
        # Three lines of 16 pt text with a 40 pt pitch need 120 pt; the box was sized for a 1.3 pitch.
        data = self.deck_with(lambda s: self.box(s, '要点', 64, 200, 160, 63, '条件概率要求分母大于零两个方向不能交换后验之和为一', 16, pitch=40))
        self.assertTrue(any(level == 'error' and '溢出' in message for level, message in check(BytesIO(data))))

    def test_overlap_orphan_marker_and_small_text_are_reported(self):
        def draw(slide):
            self.box(slide, '页标题', 64, 60, 640, 120, '泊松分布与二项分布的泊松近似', 52)
            self.box(slide, '要点', 64, 200, 400, 40, '后验 = 先验 × 似然 ÷ 全概率 [M13]，分母是全概率，不能只写一项', 24)
            self.box(slide, '答案', 64, 240, 400, 40, '0.375', 20)
            self.box(slide, '步骤', 64, 400, 600, 40, 'P(X = k) = 0.2', 24).text_frame.paragraphs[0].runs[0].font.name = Q.MATH_FONT
        codes = {code for code, _, _ in Q.issues(self.deck_with(draw))}
        self.assertEqual(codes, {'overlap', 'orphan', 'marker', 'small', 'formula'})


class NativeFormulas(unittest.TestCase):
    """Fractions, roots and sums as PowerPoint formula objects (lesson_layout.NATIVE_MATH, off by default until a deck
    is checked in PowerPoint and WPS). LibreOffice shows the fallback, so what can be tested here is the XML."""

    def setUp(self):
        self.addCleanup(setattr, L, 'NATIVE_MATH', L.NATIVE_MATH)
        L.NATIVE_MATH = True

    def test_a_stacked_formula_is_a_formula_object_with_its_text_as_fallback(self):
        design = designs()[0]
        design['items'][0]['steps'][1]['do'] = '$P(A_1\\mid D) = \\frac{0.012}{0.032} = 0.375$'
        for template in ('teaching-blue', 'notebook'):
            deck, data = planned(design, template)
            self.assertEqual(Q.issues(data), [], template)
            prs = Presentation(BytesIO(data))
            unit = prs.slide_height / 12700 / 720
            found = []
            for slide in prs.slides:
                for shape in slide.shapes:
                    if not shape.has_text_frame:
                        continue
                    for paragraph in shape.text_frame.paragraphs:
                        for content in paragraph._p.iter(f'{{{L.MC}}}AlternateContent'):
                            found.append((paragraph, content))
            self.assertTrue(found, template)
            paragraph, content = found[0]
            choice, fallback = list(content)
            self.assertEqual(choice.get('Requires'), 'a14')
            math = choice.find(f'{{{L.A14}}}m')
            self.assertEqual(len(math.findall('.//{http://schemas.openxmlformats.org/officeDocument/2006/math}f')), 1)
            text = ''.join(t.text for t in fallback.iter(Q.A + 't'))
            self.assertEqual(text, L.chars('$P(A_1\\mid D) = \\frac{0.012}{0.032} = 0.375$'))
            # Every run is scaled to the slide, the formula object's too, and the paragraph has room for the fraction.
            sizes = {round(int(rpr.get('sz')) / 100 / unit) for rpr in paragraph._p.iter(Q.A + 'rPr') if rpr.get('sz')}
            self.assertEqual(len(sizes), 1, (template, sizes))
            self.assertAlmostEqual(paragraph.line_spacing.pt / unit, sizes.pop() * L.TALL, delta=1)
        self.assertIsNone(L.native('$x = 5$'))


if __name__ == '__main__':
    unittest.main()
