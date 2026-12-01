"""Geometry of the slides built from a lesson design: how much room a text needs, and how a page is drawn.

Pages are planned in lesson_slides.py from the measurements here, so the page count, and with
it the page numbers printed in the teacher's book, are known before anything is drawn. The
measure is the one ppt-kit's check() applies to the saved file (Chinese characters one em wide,
other characters 0.56 em), so a planned page passes that check by construction.

Every page is laid out on its template's own frame (Frame below), in layout units: one unit is
1/720 of the slide height, so a size means the same to the people in the room on every template,
and a 4:3 master gets a 4:3 page instead of a shrunken 16:9 one. The drawn page is converted to
points once, at the end (pptkit_export.scale_shapes).

All shapes are native and editable: text boxes with formula runs (mathtext.py), rectangles,
lines, and figures redrawn from figures.py's display list instead of pasted as pictures.
"""
import json
import math
import re
from xml.sax.saxutils import escape

from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.util import Pt

from render import figures
from render import mathtext
from render.richdoc import latex_omml
from slides import pptkit_export  # noqa: F401  (registers the project-local ppt-kit as _lecture_pptkit)
from _lecture_pptkit.theme import _CN_RE as _WIDE, _set_ea_font, add_line, add_rect

LS = 1.3                          # line pitch of every text block, in em, set as exact points: renderers
                                  # scale a multiple of the font's own line height differently, points they agree on
MATH_FONT = 'Times New Roman'
LABEL_W = 120                     # 「练1」 in front of an answer
LABEL = 22                        # 「练 1（基础）」 above a problem
INDENT = 34                       # bullet column
UNITS = 720                       # layout units in the slide height
SMALLEST = 24                     # smallest body size: 18 pt on a 7.5 in high slide, read from the back of a room
SIDE = 0.56                       # share of the width the text keeps when a figure stands beside it
SPLITS = (0.5, 0.58, 0.66, 0.74, 0.82)   # share of a solution row given to the step; the rest is the reason
FIGURE_TEXT = 15                  # a figure shares a page with text only if its smallest label stays this large
# Fractions, roots and sums as PowerPoint formula objects (a14:m), with the text runs as the fallback that
# LibreOffice and older readers show. Off until a deck has been checked in PowerPoint and WPS: neither runs
# here, and LibreOffice draws only the fallback. A paragraph holding one gets a taller line pitch.
NATIVE_MATH = False
TALL = 2.0                        # line pitch, in em, of a paragraph with a stacked formula
STACKED = re.compile(r'\\(?:[dt]?frac|sqrt|sum|prod|int|[dt]?binom)\b')


class Frame:
    """Where the pages of one template are drawn, in layout units.

    width: the slide width in units (1280 for 16:9, 960 for 4:3); region: (x0, y0, x1, y1), the part of
    the slide the master leaves free; title_band: (y0, y1) when the title sits apart from the body,
    above artwork that crosses the page (技术办公's pencil). A short region gets a compact header and
    footer, so the room for the lesson is not spent on them.
    """

    def __init__(self, key='teaching-blue', width=1280, region=(0, 0, 1280, 720), title_band=None):
        self.key, self.width, self.region, self.title_band = key, width, tuple(region), title_band
        x0, y0, x1, y1 = region
        self.compact = title_band is None and y1 - y0 < 600
        margin = 64 if x0 < 1 else 40
        self.LEFT, self.RIGHT = x0 + margin, x1 - margin
        self.WIDTH = self.RIGHT - self.LEFT
        if title_band:
            top, bottom = title_band
            self.HEAD_Y, self.TITLE_Y, self.RULE_Y, self.TITLE_H = top + 14, top + 38, bottom - 6, bottom - top - 50
            self.TOP = y0 + 8
        elif self.compact:
            self.HEAD_Y, self.TITLE_Y, self.RULE_Y, self.TITLE_H = y0 + 14, y0 + 38, y0 + 110, 66
            self.TOP = y0 + 124
        else:
            self.HEAD_Y, self.TITLE_Y, self.RULE_Y, self.TITLE_H = y0 + 30, y0 + 64, y0 + 143, 76
            self.TOP = y0 + 164
        if title_band:
            # The footer goes under the title rule, above the artwork, and the body keeps the whole region.
            self.FOOT_LINE, self.FOOT_Y, self.BOTTOM = None, self.RULE_Y + 2, y1 - 6
        elif self.compact:
            self.FOOT_LINE, self.FOOT_Y, self.BOTTOM = y1 - 34, y1 - 26, y1 - 46
        else:
            self.FOOT_LINE, self.FOOT_Y, self.BOTTOM = y1 - 46, y1 - 32, y1 - 68
        self.ROOM = self.BOTTOM - self.TOP
        # Cover: the title on the left, the goals on a panel to the right.
        self.PANEL_X = x0 + round((x1 - x0) * 760 / 1280)
        self.COVER_X = x0 + 72
        self.COVER_W = self.PANEL_X - 48 - self.COVER_X
        self.GOALS_X = self.PANEL_X + 48
        self.GOALS_W = x1 - 52 - self.GOALS_X
        if self.compact:
            self.COVER_HEAD_Y, self.COVER_TITLE_Y, self.GOALS_HEAD_Y, self.GOALS_Y = y0 + 36, y0 + 96, y0 + 40, y0 + 92
        else:
            self.COVER_HEAD_Y, self.COVER_TITLE_Y, self.GOALS_HEAD_Y, self.GOALS_Y = y0 + 96, y0 + 168, y0 + 120, y0 + 176
        self.GOALS_ROOM = y1 - 104 - self.GOALS_Y

    def __repr__(self):
        return f'Frame({self.key}, {self.width:.0f}×{UNITS}, region={tuple(round(v) for v in self.region)})'


DEFAULT = Frame()


def frame_for(template):
    """The frame of a template record (slides.ppt_templates.template_record): its slide size and the
    region its master leaves free."""
    width = template['width'] / template['height'] * UNITS
    profile = template.get('profile') or {}
    rx, ry, rw, rh = profile.get('region', (0, 0, 1, 1))
    region = (rx * width, ry * UNITS, (rx + rw) * width, (ry + rh) * UNITS)
    band = None
    if profile.get('zones'):
        # 技术办公: the title above the pencil, the body between the pencil and the ruler.
        band = (0, 0.17 * UNITS)
        region = (0, 0.26 * UNITS, width, 0.78 * UNITS)
    return Frame(template['id'], width, region, band)


def unit_of(template):
    """Points per layout unit on this template's slide."""
    return template['height'] / 12700 / UNITS


# ---------------------------------------------------------------- measuring

NBSP, JOINER = '\u00a0', '\u2060'
_OPEN, _CLOSE_BRACKETS = '([{', ')]}'


def _unbreakable(parts):
    """Formula runs that a renderer keeps on one line: every space inside a formula becomes a no-break space,
    except the one after a relation sign outside brackets (「P(D) =」 may end a line, 「P(X =」 may not). Line
    breaking rules allow a break after |, so a word joiner (zero width) follows it."""
    out, depth, last = [], 0, ''
    for part in parts:
        if not part.math:
            depth, last = 0, ''
            out.append(part)
            continue
        text = []
        for char in part.text:
            if char == ' ':
                text.append(' ' if depth == 0 and last in mathtext.RELATIONS else NBSP)
                continue
            depth += (char in _OPEN) - (char in _CLOSE_BRACKETS)
            depth, last = max(depth, 0), char
            text.append(char + JOINER if char == '|' else char)
        out.append(part._replace(text=''.join(text)))
    return out


def runs(value):
    """A text value is a string, or {'text', 'answers'} for a handout note whose gaps are filled in."""
    if isinstance(value, dict):
        return _unbreakable(mathtext.runs(value['text'], value.get('answers')))
    return _unbreakable(mathtext.runs(value))


def chars(value):
    """The characters a text box will hold: formulas converted, gaps as wide spaces."""
    return ''.join(run.text for run in runs(value))


def width_of(text, size):
    """Like ppt-kit's estimate, but a formula's letters, digits and spaced operators count 0.62 em instead of
    0.56: fonts that stand in for the template's (LibreOffice, WPS) set them wider, and a line that wraps
    unexpectedly would run into the next row. check() measures with 0.56, so a planned box always passes it."""
    narrow = len(text) - len(_WIDE.findall(text))
    return (len(text) - narrow) * size + narrow * size * 0.62


# What a renderer keeps together on a line: a Chinese character with the closing punctuation after it
# (a line does not start with 「，」), a run of breaking spaces, or a word or formula (no-break spaces inside).
_CLOSE = '，。；：、！？）》」』”’'
_TOKENS = re.compile(r'[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef][' + _CLOSE + r']*|[ \t\n]+'
                     r'|[^ \t\n\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+')


def lines_of(text, size, width):
    """Lines a paragraph takes in a box of this width, wrapped as a renderer wraps it: between Chinese
    characters, at spaces, and inside a word only when the word is longer than the line. Never fewer than
    the total width divided by the line width, the count check() uses."""
    lines, used = 1, 0.0
    for token in _TOKENS.findall(text):
        w = width_of(token, size)
        if not token.strip(' \t\n'):
            used += w if used else 0      # spaces at the start of a line are dropped
            continue
        if used and used + w > width + 0.01:
            lines, used = lines + 1, 0.0
        while w > width + 0.01:           # a token longer than the line breaks inside
            lines, w = lines + 1, w - width
        used += w
    return max(lines, math.ceil(width_of(text, size) / width))


def native(value):
    """The formulas of a text value drawn as PowerPoint formula objects: [(piece, is_native)], or None when the
    value has none (a filled-in note keeps its runs: its answers are marked inside them)."""
    if not NATIVE_MATH or not isinstance(value, str) or not STACKED.search(value):
        return None
    pieces = [piece for piece in mathtext._PIECES.split(value) if piece]
    return [(piece, piece.startswith('$') and bool(STACKED.search(piece))) for piece in pieces]


def pitch(value):
    """Line pitch of a paragraph, in em."""
    return TALL if native(value) else LS


def height(value, size, width):
    """Room one paragraph needs; never less than check() computes. A formula object is measured by its
    fallback text, which is never narrower than the stacked formula."""
    text = chars(value)
    if not text.strip():
        return 0.0
    return lines_of(text, size, width) * size * pitch(value)


def balanced_width(value, size, width):
    """The box width for a title that wraps, so that its lines come out about equally long instead of
    leaving one or two characters alone on the last line. A title that fits one line keeps the full width."""
    need = width_of(chars(value), size)
    lines = math.ceil(need / width)
    if lines <= 1:
        return width
    # Half an em of slack per line keeps the line count when a renderer sets the text a little wider.
    return min(width, need / lines + size * 1.5)


def stack(values, size, width, gap):
    heights = [height(value, size, width) for value in values]
    return sum(heights) + gap * max(0, len(heights) - 1)


def side_size(size):
    """Size of the secondary text of a block (the reason beside a step, the check under a solution):
    two steps smaller, but never below the smallest readable size unless the block itself is below it."""
    return size - 2 if size - 2 >= SMALLEST else size


def offset(room, need):
    """Where a block shorter than its room starts: a third of the free room above it, two thirds below,
    so a short page sits near the optical centre instead of under the title."""
    return max(0.0, (room - need) / 3)


def text_w(g, side=False):
    """Width of the text on a page; narrower when a figure stands beside it."""
    return round(g.WIDTH * SIDE) if side else g.WIDTH


def figure_fit(spec, w, h):
    """(scale, smallest label size) of a figure drawn in a w × h box, as figure() draws it; None if it cannot be built."""
    try:
        _, canvas, _, _ = figures.build(json.dumps(spec, ensure_ascii=False))
    except figures.FigureError:
        return None
    scale = min(w / canvas.width, h / canvas.height, 1.8)
    return scale, min([item[4] for item in canvas.items if item[0] == 'text'] or [14]) * scale


def figure_box(g, place, room, text_need):
    """(x, y, w, h) of a figure on a page with text: in a column to the right ('side'), or under the text ('below')."""
    if place == 'side':
        x = g.LEFT + text_w(g, True) + 40
        return x, g.TOP + 4, g.RIGHT - x, room - 8
    y = g.TOP + 4 + text_need + 36
    return g.LEFT + 40, y, g.WIDTH - 80, g.TOP + room - y - 8


def question_box(text, g=DEFAULT):
    """(size, height) of the 想一想 box at the bottom of a page."""
    value, width = '想一想　' + text, g.WIDTH - 48
    size = 26 if height(value, 26, width) <= 26 * LS + 0.01 else 24
    return size, max(62.0, height(value, size, width) + 22)


def question_room(text, g=DEFAULT):
    return question_box(text, g)[1] + 16 if text else 0


def points_need(points, size, g=DEFAULT, side=False):
    return stack(points, size, text_w(g, side) - INDENT, size * 0.7)


def problems_need(items, size, g=DEFAULT, side=False):
    """items: [{'label', 'stem'}]; a label line above each stem."""
    width = text_w(g, side)
    return (sum((LABEL * LS + 4) * bool(item['label']) + height(item['stem'], size, width) for item in items)
            + 26 * max(0, len(items) - 1))


def columns(g, split):
    """(x, width) of what to write and (x, width) of why, in a solution row; split is the step's share."""
    do_x = g.LEFT + 56
    if split >= 1:
        return do_x, g.RIGHT - do_x, g.RIGHT, 0
    do_w = round((g.RIGHT - do_x - 32) * split)
    return do_x, do_w, do_x + do_w + 32, g.RIGHT - do_x - do_w - 32


def step_rows(rows, size, g=DEFAULT, split=0.66):
    _, do_w, _, why_w = columns(g, split)
    return [max(height(row['do'], size, do_w), height(row['why'], side_size(size), why_w) if why_w else 0) + 18
            for row in rows]


def best_split(rows, size, g=DEFAULT):
    """The column split that makes these rows shortest: a long formula gets a wide step column, a long
    reason a wide reason column. Steps without reasons take the whole width."""
    if not any(row['why'] for row in rows):
        return 1.0
    return min(SPLITS, key=lambda split: (round(sum(step_rows(rows, size, g, split)), 1), abs(split - 0.66)))


def strip_fits(stem, g=DEFAULT):
    """A problem short enough to repeat in a strip above its solution (three lines at the smallest size)."""
    return lines_of(chars(stem), SMALLEST, g.WIDTH - 48) <= 3


def strip_need(stem, g=DEFAULT):
    return height(stem, SMALLEST, g.WIDTH - 48) + 24 + 14


def tail_need(tail, size, g=DEFAULT):
    return sum(height(line, side_size(size), g.WIDTH - 40) for line in tail) + 8 * (len(tail) - 1) + 24


def steps_need(rows, size, tail=(), g=DEFAULT, split=None, strip=None):
    split = best_split(rows, size, g) if split is None else split
    need = sum(step_rows(rows, size, g, split))
    if strip:
        need += strip_need(strip, g)
    if tail:
        need += 16 + tail_need(tail, size, g)
    return need


def answer_gap(rows):
    return 28 if any(row.get('stem') for row in rows) else 20


def answers_need(rows, size, g=DEFAULT):
    """rows: [{'label', 'answer', 'stem'?}]; with a stem the problem is repeated above its answer."""
    width, total = g.WIDTH - LABEL_W, 0.0
    for row in rows:
        total += max(size * LS, height(row['answer'], size, width)) + answer_gap(rows)
        if row.get('stem'):
            total += height(row['stem'], side_size(size), width) + 10
    return total - answer_gap(rows) * bool(rows)


def summary_need(points, size, g=DEFAULT):
    return sum(height(point, size, g.WIDTH - 110) + 36 for point in points) + 14 * max(0, len(points) - 1)


def homework_need(groups, size, full=True, g=DEFAULT):
    need = 0
    for _, items in groups:
        need += 48
        for item in items:
            need += height(item['label'] + '　' + (item['stem'] if full else item['title']), size, g.WIDTH - INDENT) + 12
    return need + 16 * max(0, len(groups) - 1)


def cover_title(title, g=DEFAULT):
    """(size, box width, box height) of the cover title."""
    size = 52 if width_of(chars(title), 52) <= g.COVER_W * 2 else 40
    width = balanced_width(title, size, g.COVER_W)
    return size, width, height(title, size, width) + 6


def cover_sizes(title, lines, goals, sizes, g=DEFAULT):
    """(goal size, line size, plain) for the cover, the largest that fit. plain: the cover is stacked like an
    ordinary page (plain_cover), for masters whose artwork crosses the top and for frames too short for the goals
    panel to hold the goals at a readable size."""
    stacked = lambda width: lambda s: stack(goals, s, width - INDENT, s * 0.7)

    def plain():
        for line_size in (24, 22, 20):
            used = sum(height(line, line_size, g.WIDTH) + 10 for line in lines)
            room = g.BOTTOM - (g.TOP + 8 + used + 50)
            size = next((s for s in sizes if stacked(g.WIDTH)(s) <= room), None)
            if size:
                return size, line_size, True
        return sizes[-1], 20, True

    if g.title_band:
        return plain()
    room = g.region[3] - 104 - (g.COVER_TITLE_Y + cover_title(title, g)[2] + 36)
    line_size = next((s for s in (24, 22, 20) if sum(height(line, s, g.COVER_W) + 10 for line in lines) <= room), 20)
    size = next((s for s in sizes if stacked(g.GOALS_W)(s) <= g.GOALS_ROOM), sizes[-1])
    if min(size, line_size) >= SMALLEST:
        return size, line_size, False
    other = plain()
    return other if min(other[:2]) > min(size, line_size) else (size, line_size, False)


# ---------------------------------------------------------------- drawing primitives

def _rgb(value):
    return value if isinstance(value, RGBColor) else RGBColor.from_string(value.lstrip('#'))


def write(slide, th, x, y, w, h, value, size, color=None, bold=False, align='left', name='正文',
          anchor='top', accent=None):
    """One paragraph of mixed words and formulas; a blank is an underlined gap, an answer is underlined in the accent colour."""
    box = slide.shapes.add_textbox(Pt(x), Pt(y), Pt(w), Pt(h))
    box.name = name
    frame = box.text_frame
    frame.word_wrap, frame.auto_size = True, MSO_AUTO_SIZE.NONE
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = {'top': MSO_ANCHOR.TOP, 'middle': MSO_ANCHOR.MIDDLE}[anchor]
    paragraph = frame.paragraphs[0]
    paragraph.alignment = {'left': PP_ALIGN.LEFT, 'center': PP_ALIGN.CENTER, 'right': PP_ALIGN.RIGHT}[align]
    paragraph.line_spacing = Pt(round(size * pitch(value), 1))

    def add(parts):
        made = []
        for part in parts:
            run = paragraph.add_run()
            run.text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', part.text)
            font = run.font
            font.size = Pt(size)
            font.bold = bold
            font.italic = part.italic
            font.color.rgb = _rgb(accent or th.accent) if part.mark == 'answer' else _rgb(color or th.text)
            font.underline = bool(part.mark)
            font.name = MATH_FONT if part.math else th.font_en
            _set_ea_font(run, th.font_cn)
            if part.script:
                font._rPr.set('baseline', '30000' if part.script == 'sup' else '-25000')
            made.append(run._r)
        return made

    for piece, formula in native(value) or [(value, False)]:
        if not formula:
            add(runs(piece))
            continue
        choice, fallback = _formula(paragraph, piece[1:-1].strip('$'), size, _rgb(color or th.text))
        for element in add(runs(piece)):
            fallback.append(element)          # the same runs, moved under mc:Fallback
    return box


MC = 'http://schemas.openxmlformats.org/markup-compatibility/2006'
A14 = 'http://schemas.microsoft.com/office/drawing/2010/main'
DML = 'http://schemas.openxmlformats.org/drawingml/2006/main'


def _formula(paragraph, tex, size, color):
    """An mc:AlternateContent at the end of the paragraph: a PowerPoint formula object for readers that know a14,
    and an empty mc:Fallback for the text runs. Returns (choice, fallback)."""
    from lxml import etree
    properties = (f'<a:rPr xmlns:a="{DML}" lang="en-US" sz="{round(size * 100)}" i="1">'
                  f'<a:solidFill><a:srgbClr val="{escape(str(color))}"/></a:solidFill>'
                  f'<a:latin typeface="Cambria Math"/></a:rPr>')
    xml = re.sub(r'(<m:r>(?:<m:rPr>.*?</m:rPr>)?)', lambda match: match.group(1) + properties, latex_omml(tex))
    content = etree.SubElement(paragraph._p, f'{{{MC}}}AlternateContent', nsmap={'mc': MC})
    choice = etree.SubElement(content, f'{{{MC}}}Choice', nsmap={'a14': A14})
    choice.set('Requires', 'a14')
    etree.SubElement(choice, f'{{{A14}}}m').append(etree.fromstring(xml))
    return choice, etree.SubElement(content, f'{{{MC}}}Fallback')


def header(slide, th, page, progress, g=DEFAULT):
    """Section word and page title; at the right, which segment of the lesson this is."""
    x0, y0, x1, _ = g.region
    if not g.title_band:
        add_rect(slide, x0, y0, x1 - x0, 6, fill=th.primary)
    write(slide, th, g.LEFT, g.HEAD_Y, min(600, g.WIDTH - 260), 24, page['heading'], 16, th.accent, True, name='环节')
    total, current = progress
    if total > 1 and 0 <= current < total:
        write(slide, th, g.RIGHT - 240, g.HEAD_Y, 240, 24, f'环节 {current + 1} / {total}', 16, th.hint,
              align='right', name='环节进度')
    size = 34 if width_of(chars(page['title']), 34) <= g.WIDTH else 28
    if g.TITLE_H < 76 and height(page['title'], size, g.WIDTH) + 4 > g.TITLE_H:
        size = 24
    write(slide, th, g.LEFT, g.TITLE_Y, g.WIDTH, min(g.TITLE_H, height(page['title'], size, g.WIDTH) + 4), page['title'],
          size, th.primary, True, name='页标题')
    add_line(slide, g.LEFT, g.RULE_Y, g.RIGHT, g.RULE_Y, th.line, .8)
    add_line(slide, g.LEFT, g.RULE_Y, g.LEFT + 76, g.RULE_Y, th.accent, 2)


def footer(slide, th, label, index, total, g=DEFAULT):
    if g.FOOT_LINE is not None:
        add_line(slide, g.LEFT, g.FOOT_LINE, g.RIGHT, g.FOOT_LINE, th.line, .7)
    write(slide, th, g.LEFT, g.FOOT_Y, min(900, g.WIDTH - 160), 22, label, 16, th.hint, name='课题')
    if index:
        write(slide, th, g.RIGHT - 140, g.FOOT_Y, 140, 22, f'{index:02d} / {total:02d}', 16, th.primary, align='right', name='页码')


def question(slide, th, text, g=DEFAULT):
    size, h = question_box(text, g)
    y = g.BOTTOM - h
    add_rect(slide, g.LEFT, y, g.WIDTH, h, fill=th.bg_sub)
    add_rect(slide, g.LEFT, y, 5, h, fill=th.accent)
    write(slide, th, g.LEFT + 24, y, g.WIDTH - 48, h, '想一想　' + text, size, th.primary, name='课堂提问', anchor='middle')


def figure(slide, th, spec, x, y, w, h):
    """A figure from figures.py, redrawn with native shapes on a white card so it stays editable."""
    try:
        _, canvas, _, _ = figures.build(json.dumps(spec, ensure_ascii=False))
    except figures.FigureError:
        return False
    scale = min(w / canvas.width, h / canvas.height, 1.8)
    cw, ch = canvas.width * scale, canvas.height * scale
    ox, oy = x + (w - cw) / 2, y + (h - ch) / 2
    card = add_rect(slide, ox - 16, oy - 12, cw + 32, ch + 24, fill=RGBColor(255, 255, 255), line=th.line, radius=True)
    card.name = '图'
    X = lambda value: ox + value * scale
    Y = lambda value: oy + value * scale
    for item in canvas.items:
        kind = item[0]
        if kind == 'line':
            _, x1, y1, x2, y2, stroke, width, dash = item
            line = add_line(slide, X(x1), Y(y1), X(x2), Y(y2), _rgb(stroke), width * scale)
            if dash:
                line.line.dash_style = MSO_LINE.DASH
        elif kind == 'rect':
            _, rx, ry, rw, rh, fill, stroke, radius = item
            add_rect(slide, X(rx), Y(ry), rw * scale, rh * scale, fill=_rgb(fill) if fill else None,
                     line=_rgb(stroke) if stroke else None, line_w=1.2, radius=bool(radius))
        elif kind == 'circle':
            _, cx, cy, r, fill, stroke = item
            dot = slide.shapes.add_shape(MSO_SHAPE.OVAL, Pt(X(cx - r)), Pt(Y(cy - r)), Pt(2 * r * scale), Pt(2 * r * scale))
            dot.fill.solid()
            dot.fill.fore_color.rgb = _rgb(fill)
            if stroke:
                dot.line.color.rgb, dot.line.width = _rgb(stroke), Pt(2 * scale)
            else:
                dot.line.fill.background()
            dot.shadow.inherit = False
        elif kind == 'text':
            _, tx, ty, value, size, anchor, fill, bold = item
            size = size * scale
            width = figures._width(value, size) + 10
            left = X(tx) - (width / 2 if anchor == 'middle' else width - 5 if anchor == 'end' else 5)
            box = slide.shapes.add_textbox(Pt(left), Pt(Y(ty) - size * 0.75), Pt(width), Pt(size * 1.5))
            frame = box.text_frame
            frame.word_wrap, frame.auto_size = False, MSO_AUTO_SIZE.NONE
            frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
            frame.vertical_anchor = MSO_ANCHOR.MIDDLE
            paragraph = frame.paragraphs[0]
            paragraph.alignment = {'middle': PP_ALIGN.CENTER, 'start': PP_ALIGN.LEFT, 'end': PP_ALIGN.RIGHT}[anchor]
            paragraph.line_spacing = 1.0
            run = paragraph.add_run()
            run.text = value
            run.font.size, run.font.bold, run.font.color.rgb = Pt(round(size, 1)), bold, _rgb(fill)
            run.font.name = th.font_en
            _set_ea_font(run, th.font_cn)
        elif kind == 'polyline':
            _, points, stroke, width = item
            builder = slide.shapes.build_freeform(round(X(points[0][0]) * 100), round(Y(points[0][1]) * 100), scale=127)
            builder.add_line_segments([(round(X(px) * 100), round(Y(py) * 100)) for px, py in points[1:]], close=False)
            shape = builder.convert_to_shape()
            shape.fill.background()
            shape.line.color.rgb, shape.line.width = _rgb(stroke), Pt(width * scale)
            shape.shadow.inherit = False
    return True


# ---------------------------------------------------------------- pages

def _bullets(slide, th, points, size, x, y, width, numbered=False):
    gap = size * 0.7
    for index, point in enumerate(points, 1):
        h = height(point, size, width - INDENT)
        if numbered:
            write(slide, th, x, y, INDENT - 4, size * LS, str(index), size * 0.8, th.accent, True, name='序号')
        else:
            add_rect(slide, x + 4, y + size * 0.42, 9, 9, fill=th.accent)
        write(slide, th, x + INDENT, y, width - INDENT, h + 2, point, size, name='要点')
        y += h + gap
    return y


def _with_figure(slide, th, page, g, room, need):
    """The figure of a page that also has text, where the planner put it."""
    figure(slide, th, page['figure'], *figure_box(g, page.get('place', 'side'), room, need))


def cover(slide, th, page, g=DEFAULT):
    x0, y0, x1, y1 = g.region
    add_rect(slide, x0, y0, 14, y1 - y0, fill=th.primary)
    add_rect(slide, g.PANEL_X, y0, x1 - g.PANEL_X, y1 - y0, fill=th.bg_sub)
    write(slide, th, g.COVER_X, g.COVER_HEAD_Y, g.COVER_W, 26, page['heading'], 18, th.accent, True, name='封面类别')
    add_line(slide, g.COVER_X, g.COVER_HEAD_Y + 40, g.COVER_X + 64, g.COVER_HEAD_Y + 40, th.primary, 2.5)
    size, title_w, title_h = cover_title(page['title'], g)
    write(slide, th, g.COVER_X, g.COVER_TITLE_Y, title_w, title_h, page['title'], size, th.primary, True, name='封面标题')
    y, line_size = g.COVER_TITLE_Y + title_h + 36, page.get('line_size', SMALLEST)
    for line in page.get('lines', []):
        h = height(line, line_size, g.COVER_W)
        write(slide, th, g.COVER_X, y, g.COVER_W, h + 2, line, line_size, th.muted, name='封面说明')
        y += h + 10
    write(slide, th, g.GOALS_X, g.GOALS_HEAD_Y, g.GOALS_W, 30, '本课学习目标', 22, th.primary, True, name='目标标题')
    _bullets(slide, th, page['goals'], page['size'], g.GOALS_X, g.GOALS_Y, g.GOALS_W, numbered=True)


def plain_cover(slide, th, page, g=DEFAULT):
    """For masters whose artwork crosses the upper third (技术办公): the cover as an ordinary page."""
    header(slide, th, page, (0, -1), g)
    y, line_size = g.TOP + 8, page.get('line_size', SMALLEST)
    for line in page.get('lines', []):
        h = height(line, line_size, g.WIDTH)
        write(slide, th, g.LEFT, y, g.WIDTH, h + 2, line, line_size, th.muted, name='封面说明')
        y += h + 10
    write(slide, th, g.LEFT, y + 6, g.WIDTH, 30, '本课学习目标', 22, th.primary, True, name='目标标题')
    _bullets(slide, th, page['goals'], page['size'], g.LEFT, y + 50, g.WIDTH, numbered=True)


def points(slide, th, page, g=DEFAULT):
    place = page.get('figure') and page.get('place', 'side')
    room = g.ROOM - question_room(page.get('question'), g)
    need = points_need(page['points'], page['size'], g, place == 'side')
    top = g.TOP + 4 if place == 'below' else g.TOP + offset(room, need)
    _bullets(slide, th, page['points'], page['size'], g.LEFT, top, text_w(g, place == 'side'))
    if place:
        _with_figure(slide, th, page, g, room, need)


def problems(slide, th, page, g=DEFAULT):
    place, size = page.get('figure') and page.get('place', 'side'), page['size']
    width = text_w(g, place == 'side')
    room = g.ROOM - question_room(page.get('question'), g)
    need = problems_need(page['items'], size, g, place == 'side')
    y = g.TOP + 4 + (0 if place == 'below' else offset(room - 4, need))
    for item in page['items']:
        if item['label']:
            write(slide, th, g.LEFT, y, width, LABEL * LS + 2, item['label'], LABEL, th.accent, True, name='题号')
            y += LABEL * LS + 4
        h = height(item['stem'], size, width)
        write(slide, th, g.LEFT, y, width, h + 2, item['stem'], size, name='题干')
        y += h + 26
    if place:
        _with_figure(slide, th, page, g, room, need)


def steps(slide, th, page, g=DEFAULT):
    size, split, tail, strip = page['size'], page.get('split', 0.66), page.get('tail') or [], page.get('strip')
    do_x, do_w, why_x, why_w = columns(g, split)
    y = g.TOP + 2 + offset(g.ROOM - 2, steps_need(page['rows'], size, tail, g, split, strip))
    if strip:
        # The problem stays in sight while its solution is explained.
        h = height(strip, SMALLEST, g.WIDTH - 48)
        add_rect(slide, g.LEFT, y, g.WIDTH, h + 24, fill=th.bg_sub)
        add_rect(slide, g.LEFT, y, 5, h + 24, fill=th.accent)
        write(slide, th, g.LEFT + 24, y + 12, g.WIDTH - 48, h + 2, strip, SMALLEST, th.muted, name='题干条')
        y += h + 24 + 14
    for index, (row, h) in enumerate(zip(page['rows'], step_rows(page['rows'], size, g, split))):
        add_rect(slide, g.LEFT, y + 2, 34, 34, fill=th.primary)
        write(slide, th, g.LEFT, y + 2, 34, 34, str(row['number']), 18, th.on_primary, True, 'center', '步骤序号', 'middle')
        write(slide, th, do_x, y, do_w, h - 16, row['do'], size, name='步骤')
        if why_w:
            write(slide, th, why_x, y + 2, why_w, h - 16, row['why'], side_size(size), th.muted, name='依据')
        if index < len(page['rows']) - 1:
            add_line(slide, do_x, y + h - 9, g.RIGHT, y + h - 9, th.line, .5)
        y += h
    if tail:
        top, small = y + 16, side_size(size)
        add_rect(slide, g.LEFT, top, g.WIDTH, tail_need(tail, size, g), fill=th.bg_sub)
        line_y = top + 12
        for line in tail:
            h = height(line, small, g.WIDTH - 40)
            write(slide, th, g.LEFT + 20, line_y, g.WIDTH - 40, h + 2, line, small, th.primary, name='检验与易错')
            line_y += h + 8


def answers(slide, th, page, g=DEFAULT):
    """Answers, each under its problem when the page has room for both."""
    size, rows = page['size'], page['rows']
    x, width, gap = g.LEFT + LABEL_W, g.WIDTH - LABEL_W, answer_gap(rows)
    y = g.TOP + 4 + offset(g.ROOM - 4, answers_need(rows, size, g))
    for row in rows:
        write(slide, th, g.LEFT, y, LABEL_W - 16, size * LS, row['label'], size, th.accent, True, name='题号')
        if row.get('stem'):
            h = height(row['stem'], side_size(size), width)
            write(slide, th, x, y, width, h + 2, row['stem'], side_size(size), th.muted, name='题干')
            y += h + 10
        h = max(size * LS, height(row['answer'], size, width))
        write(slide, th, x, y, width, h + 2, row['answer'], size, name='答案')
        y += h + gap


def summary(slide, th, page, g=DEFAULT):
    size = page['size']
    y = g.TOP + 4 + offset(g.ROOM - 4, summary_need(page['points'], size, g))
    for index, point in enumerate(page['points'], 1):
        h = height(point, size, g.WIDTH - 110) + 36
        add_rect(slide, g.LEFT, y, g.WIDTH, h, fill=th.bg_sub)
        add_rect(slide, g.LEFT, y, 5, h, fill=th.primary)
        write(slide, th, g.LEFT + 24, y, 60, h, f'{index:02d}', 26, th.accent, True, name='序号', anchor='middle')
        write(slide, th, g.LEFT + 92, y + 18, g.WIDTH - 110, h - 34, point, size, name='小结')
        y += h + 14


def homework(slide, th, page, g=DEFAULT):
    size = page['size']
    room = g.ROOM - (40 if page.get('note') else 0)
    y = g.TOP + 2 + offset(room - 2, homework_need(page['groups'], size, page['full'], g))
    for name, items in page['groups']:
        write(slide, th, g.LEFT, y, g.WIDTH, 32, name, 24, th.accent, True, name='作业层次')
        y += 48
        for item in items:
            text = item['label'] + '　' + (item['stem'] if page['full'] else item['title'])
            h = height(text, size, g.WIDTH - INDENT)
            add_rect(slide, g.LEFT + 4, y + size * 0.42, 9, 9, fill=th.accent)
            write(slide, th, g.LEFT + INDENT, y, g.WIDTH - INDENT, h + 2, text, size, name='作业')
            y += h + 12
        y += 16
    if page.get('note'):
        write(slide, th, g.LEFT, g.BOTTOM - 32, g.WIDTH, 32, page['note'], SMALLEST, th.muted, name='说明')


def figure_page(slide, th, page, g=DEFAULT):
    room = g.ROOM - question_room(page.get('question'), g)
    figure(slide, th, page['figure'], g.LEFT + 40, g.TOP + 12, g.WIDTH - 80, room - 24)


PAGES = dict(cover=cover, points=points, problems=problems, steps=steps, answers=answers, summary=summary,
             homework=homework, figure=figure_page)


def draw(slide, th, page, progress, label, index, total, skin=None, g=DEFAULT):
    x0, y0, x1, y1 = g.region
    if skin in {'notebook', 'peter-river'}:
        add_rect(slide, x0 + 24, y0 + 16, x1 - x0 - 48, y1 - y0 - 24, fill=th.surface)   # a clean sheet over the master's ruled paper
    if page['layout'] == 'cover' and (skin == 'technical-office' or g.title_band or page.get('plain')):
        plain_cover(slide, th, page, g)
    else:
        if page['layout'] != 'cover':
            header(slide, th, page, progress, g)
        PAGES[page['layout']](slide, th, page, g)
    if page.get('question') and page['layout'] in ('points', 'problems', 'figure'):
        question(slide, th, page['question'], g)
    # A page the slide show skips keeps its number, as PowerPoint numbers it; the teacher's book says it is skipped.
    footer(slide, th, label, index, total, g)
