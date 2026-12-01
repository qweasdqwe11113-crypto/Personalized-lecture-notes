"""What a reader notices on a drawn deck, measured on the saved file.

ppt-kit's check() guards the boxes (text taller than its box, a shape off the page). These rules are
about the people in the room:

- overlap: the lines of one text block run into another block;
- small:   body text below a size readable from the back of a classroom (18 pt on a 13.33 × 7.5 in slide);
- orphan:  a title that wraps and leaves one or two characters alone on its last line;
- marker:  a source marker such as [M3] on a page students see;
- sparse:  the body ends in the upper part of the content area, leaving most of the page empty;
- formula: a formula a renderer may break inside (a breaking space within brackets or between terms).

Text is measured the way the planner measures it (Chinese one em, other characters 0.56 em) but with the
paragraph's real line pitch, whether set as a multiple or in points, and with lines wrapped character by
character, so the last line of a title is known. The numbers are estimates for comparison and tests;
they are not a renderer.
"""
from io import BytesIO
import re

from pptx import Presentation
from pptx.text.text import _Run
from pptx.util import Length

CJK = re.compile(r'[⺀-鿿　-〿＀-￯]')
MARKER = re.compile(r'\[[MV]\d+\]')
TITLES = {'封面标题', '页标题'}
BODY = {'要点', '题干', '题干条', '步骤', '依据', '答案', '小结', '作业', '检验与易错', '封面说明',
        # model-adapted classroom pages (ppt-kit classroom.py)
        '内容条目', '本页重点', 'term', 'definition', 'formula', '推导表达式', '变形依据', '完整练习题干',
        '作答要求', '回顾说明', '回顾方法', '比较对象', '流程说明', '流程节点', '数据基准', '例题题干', '检验', '封面副标题'}
EMU = 12700
A = '{http://schemas.openxmlformats.org/drawingml/2006/main}'
MATH_FONT = 'Times New Roman'
RELATIONS = set('=<>≤≥≈≠∼≡∝→⇒⇔∈∉⊂⊆')
STANDARD_HEIGHT = 540     # a 13.33 × 7.5 in slide, in points
READABLE = 18             # smallest body size on that slide


def char_width(char, size):
    return size if CJK.match(char) else size * 0.56


TOKENS = re.compile(r'[⺀-鿿　-〿＀-￯][，。；：、！？）》」』”’]*|[ \t\n]+|[^ \t\n⺀-鿿　-〿＀-￯]+')   # no-break spaces join


def wrap(text, size, width):
    """Lines of text in a box of this width, broken between Chinese characters (never before closing
    punctuation) and at spaces; a word longer than the line breaks inside."""
    lines, line, used = [], '', 0.0
    for token in TOKENS.findall(text):
        w = sum(char_width(char, size) for char in token)
        space = not token.strip(' \t\n')
        if space and not line:
            continue
        if line and not space and used + w > width + 0.5:
            lines.append(line)
            line, used = '', 0.0
        for char in token:
            cw = char_width(char, size)
            if line and used + cw > width + 0.5 and not space:
                lines.append(line)
                line, used = '', 0.0
            line += char
            used += cw
    if line or not lines:
        lines.append(line)
    return lines


def _pitch(paragraph, size):
    spacing = paragraph.line_spacing
    if isinstance(spacing, float):
        return size * spacing
    if isinstance(spacing, Length):
        return spacing / EMU
    return size * 1.2


def blocks(slide):
    """(name, left, top, right, bottom of the text, text, largest size, [lines]) of each named text box."""
    found = []
    for shape in slide.shapes:
        if not getattr(shape, 'has_text_frame', False) or not ''.join(t.text or '' for t in shape.text_frame._txBody.iter(A + 't')).strip():
            continue
        if shape.name.startswith('TextBox') or shape.left is None:
            continue   # unnamed boxes are figure labels, placed by the figure itself
        frame = shape.text_frame
        width = (shape.width - (frame.margin_left or 0) - (frame.margin_right or 0)) / EMU
        top = shape.top / EMU + (frame.margin_top or 0) / EMU
        need, largest, lines = 0.0, 0.0, []
        for paragraph in frame.paragraphs:
            # All text, also the fallback runs of a formula object (under mc:AlternateContent).
            text = ''.join(t.text or '' for t in paragraph._p.iter(A + 't'))
            sizes = [int(rpr.get('sz')) / 100 for rpr in paragraph._p.iter(A + 'rPr') if rpr.get('sz')]
            size = max(sizes) if sizes else 18.0
            if not text.strip():
                continue
            wrapped = wrap(text, size, width)
            lines += wrapped
            need += len(wrapped) * _pitch(paragraph, size)
            if paragraph.space_after is not None:
                need += paragraph.space_after / EMU
            largest = max(largest, size)
        found.append(dict(name=shape.name, left=shape.left / EMU, top=top, right=shape.left / EMU + width,
                          bottom=top + need, text=''.join(t.text or '' for t in frame._txBody.iter(A + 't')).strip(),
                          size=largest, lines=lines,
                          sizes=[int(rpr.get('sz')) / 100 for rpr in frame._txBody.iter(A + 'rPr') if rpr.get('sz')]))
    return found


def _breakable_formula(paragraph):
    """The text of a formula (consecutive runs in the math font) with a breaking space other than right after a
    relation sign outside brackets, or ''."""
    formula, depth, last, bad = '', 0, '', False
    for element in list(paragraph._p.iter(A + 'r')) + [None]:
        run = element is not None and _Run(element, paragraph)
        if element is None or run.font.name != MATH_FONT:
            if bad:
                return formula
            formula, depth, last, bad = '', 0, '', False
            continue
        formula += run.text
        for char in run.text:
            if char == ' ':
                bad |= not (depth == 0 and last in RELATIONS)
                continue
            depth = max(0, depth + (char in '([{') - (char in ')]}'))
            last = char
    return ''


def issues(data, student=True, readable=READABLE):
    """[(code, page, message)] for a saved deck (bytes or path). student: the pages are projected to students."""
    prs = Presentation(BytesIO(data) if isinstance(data, (bytes, bytearray)) else data)
    height = prs.slide_height / EMU
    found = []
    for number, slide in enumerate(prs.slides, 1):
        drawn = blocks(slide)
        for a_index, a in enumerate(drawn):
            for b in drawn[a_index + 1:]:
                x = min(a['right'], b['right']) - max(a['left'], b['left'])
                y = min(a['bottom'], b['bottom']) - max(a['top'], b['top'])
                if x > 2 and y > 2:
                    found.append(('overlap', number, f'「{a["text"][:12]}」与「{b["text"][:12]}」重叠 {y:.0f}pt'))
            if a['name'] in TITLES and len(a['lines']) > 1 and len(a['lines'][-1].strip()) <= 2:
                found.append(('orphan', number, f'标题「{a["text"][:16]}」最后一行只有「{a["lines"][-1]}」'))
            if a['name'] in BODY and a['sizes']:
                smallest = min(a['sizes']) * STANDARD_HEIGHT / height
                if smallest < readable - 0.05:
                    found.append(('small', number, f'「{a["text"][:12]}」字号折合标准页 {smallest:.1f}pt'))
        for shape in slide.shapes:
            if getattr(shape, 'has_text_frame', False) and shape.name in BODY:
                for paragraph in shape.text_frame.paragraphs:
                    broken = _breakable_formula(paragraph)
                    if broken:
                        found.append(('formula', number, f'公式「{broken[:16]}」可能在中间断行'))
        if student:
            text = '\n'.join(shape.text_frame.text for shape in slide.shapes
                             if getattr(shape, 'has_text_frame', False))
            for marker in sorted(set(MARKER.findall(text))):
                found.append(('marker', number, f'学生可见页面出现来源编号 {marker}'))
            for command in sorted(set(re.findall(r'\\[A-Za-z]{2,}', text)))[:3]:
                found.append(('latex', number, f'页面上出现未转换的公式命令 {command}'))
    return found


def measures(data):
    """Per page: how far down the content area the body reaches (fill, 0–1), for comparisons."""
    prs = Presentation(BytesIO(data) if isinstance(data, (bytes, bytearray)) else data)
    height = prs.slide_height / EMU
    top, bottom = 0.20 * height, 0.92 * height
    pages = []
    for slide in prs.slides:
        body = [block for block in blocks(slide) if block['name'] in BODY and top - 4 <= block['top'] <= bottom]
        cards = [(shape.top + shape.height) / EMU for shape in slide.shapes
                 if shape.name in ('图', '课堂提问')]   # a figure and a question are content too
        reach = max([block['bottom'] for block in body] + cards, default=top)
        pages.append(dict(fill=round(min(1.0, max(0.0, (reach - top) / (bottom - top))), 2),
                          smallest=round(min([min(b['sizes']) for b in body if b['sizes']], default=0)
                                         * STANDARD_HEIGHT / height, 1)))
    return pages


def sparse_pages(data, below=0.45):
    """Page numbers whose body ends in the upper part of the content area (cover excluded)."""
    return [number for number, page in enumerate(measures(data), 1) if number > 1 and page['fill'] < below]


def summary(data):
    found = issues(data)
    pages = measures(data)
    codes = {}
    for code, _, _ in found:
        codes[code] = codes.get(code, 0) + 1
    return dict(pages=len(pages), sparse=len(sparse_pages(data)), issues=codes,
                smallest=min([p['smallest'] for p in pages if p['smallest']], default=0),
                mean_fill=round(sum(p['fill'] for p in pages) / max(1, len(pages)), 2))


if __name__ == '__main__':   # python -m slides.slide_quality deck.pptx ...
    import sys
    for path in sys.argv[1:]:
        print(path, summary(path))
        for code, page, message in issues(path):
            print(f'  p{page:02d} [{code}] {message}')
