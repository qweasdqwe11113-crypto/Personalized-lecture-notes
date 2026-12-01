"""The saved slides as SVG, for the web preview: what the downloaded file shows, read back from the file.

The preview is drawn from the .pptx the download returns, not from a second layout, so the two cannot drift
apart. Only what the slide renderers and the eight template masters use is understood: solid, gradient and
picture fills, rectangles, rounded rectangles, ovals, straight connectors, freeform paths, groups, pictures and
text boxes. Text is broken into lines with the measure slide_quality checks against; a viewer's fonts differ
from PowerPoint's, so a line may break one character earlier or later than in PowerPoint.

Pictures of a template's master are linked by URL (they are the same for every page); a picture on a slide is
embedded. Every text is escaped: no model text reaches the markup unescaped."""
import base64
import colorsys
import re
from io import BytesIO
from xml.sax.saxutils import escape, quoteattr

from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

from slides.slide_quality import CJK, TOKENS

EMU = 12700
NS = dict(a='http://schemas.openxmlformats.org/drawingml/2006/main',
          p='http://schemas.openxmlformats.org/presentationml/2006/main',
          r='http://schemas.openxmlformats.org/officeDocument/2006/relationships',
          mc='http://schemas.openxmlformats.org/markup-compatibility/2006')
A, P, R = (f'{{{NS[k]}}}' for k in ('a', 'p', 'r'))
FONTS = "'Microsoft YaHei','PingFang SC','Noto Sans CJK SC','Source Han Sans SC',sans-serif"
MATH = "'Times New Roman','Cambria Math',serif"
DASHES = dict(dash='4 3', sysDash='3 1', dot='1 2', sysDot='1 1', lgDash='8 3', dashDot='4 3 1 3')
MIME = {'png': 'image/png', 'jpeg': 'image/jpeg', 'jpg': 'image/jpeg', 'gif': 'image/gif', 'svg': 'image/svg+xml'}


# Advance widths in em, close to Microsoft YaHei and Times New Roman, for breaking lines where PowerPoint does.
# (slide_quality measures 0.56 em for every non-Chinese character: a check needs a bound, a preview a likeness.)
_NARROW = set(' \u00a0.,:;!|()[]{}\'"`ilIjtf/\\')
_OPERATORS = set('+-=×÷−<>≤≥≈≠±·∣→')


def advance(char, size, math=False):
    if char == '\u2060':
        return 0.0
    if CJK.match(char):
        return size
    if char in _NARROW:
        em = 0.28
    elif char in _OPERATORS:
        em = 0.56
    elif char.isdigit():
        em = 0.5 if math else 0.55
    elif char.isupper():
        em = 0.64 if math else 0.62
    elif char.isalpha():
        em = 0.44 if math else 0.52
    else:
        em = 0.56
    return size * em


def _num(value, default=0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class _Colors:
    """Theme colours of a slide master, with the master's colour map (bg1 -> lt1)."""

    def __init__(self, master):
        self.scheme = {}
        try:
            theme = master.part.part_related_by(RT.THEME)
            from lxml import etree
            root = etree.fromstring(theme.blob)
            for entry in root.find(f'.//{A}clrScheme'):
                name = entry.tag.split('}')[1]
                srgb, system = entry.find(f'{A}srgbClr'), entry.find(f'{A}sysClr')
                self.scheme[name] = (srgb.get('val') if srgb is not None else
                                     system.get('lastClr', '000000') if system is not None else '000000')
        except (KeyError, ValueError, TypeError, AttributeError):
            pass
        clr = master._element.find(f'{P}clrMap')
        self.map = dict(clr.attrib) if clr is not None else {}

    def of(self, node):
        """(#rrggbb, opacity) of a colour element (srgbClr, schemeClr, sysClr, prstClr) with its modifiers."""
        if node is None:
            return None
        tag = node.tag.split('}')[1]
        value = node.get('val', '')
        if tag == 'srgbClr':
            hex_ = value
        elif tag == 'schemeClr':
            hex_ = self.scheme.get(self.map.get(value, value), self.scheme.get(value, '000000'))
        elif tag == 'sysClr':
            hex_ = node.get('lastClr', '000000')
        elif tag == 'prstClr':
            hex_ = {'black': '000000', 'white': 'FFFFFF'}.get(value, '808080')
        else:
            return None
        r, g, b = (int(hex_[i:i + 2], 16) / 255 for i in (0, 2, 4)) if re.fullmatch(r'[0-9A-Fa-f]{6}', hex_) else (0, 0, 0)
        alpha = 1.0
        for mod in node:
            kind, amount = mod.tag.split('}')[1], _num(mod.get('val')) / 100000
            if kind in ('lumMod', 'lumOff'):
                h, l, s = colorsys.rgb_to_hls(r, g, b)
                l = l * amount if kind == 'lumMod' else min(1, l + amount)
                r, g, b = colorsys.hls_to_rgb(h, l, s)
            elif kind == 'tint':
                r, g, b = (c + (1 - c) * (1 - amount) for c in (r, g, b))
            elif kind == 'shade':
                r, g, b = (c * amount for c in (r, g, b))
            elif kind == 'alpha':
                alpha = amount
        return '#%02x%02x%02x' % tuple(round(max(0, min(1, c)) * 255) for c in (r, g, b)), alpha


class _Page:
    """One slide drawn as SVG markup."""

    def __init__(self, slide, prefix, media_url):
        self.slide, self.prefix, self.media_url = slide, prefix, media_url
        self.layout = slide.slide_layout
        self.master = self.layout.slide_master
        self.colors = _Colors(self.master)
        self.defs, self.body, self.count = [], [], 0

    def uid(self):
        self.count += 1
        return f'{self.prefix}-{self.count}'

    # ------------------------------------------------------------ fills and lines

    def color_in(self, node):
        if node is None:
            return None
        for child in node:
            found = self.colors.of(child)
            if found:
                return found
        return None

    def image_href(self, part, embed):
        try:
            image = part.related_part(embed)
        except KeyError:
            return None
        name = str(image.partname)
        if part is not self.slide.part and name.startswith('/ppt/media/') and self.media_url:
            return self.media_url(name.rsplit('/', 1)[1])
        ext = name.rsplit('.', 1)[-1].lower()
        if ext not in MIME:
            return None
        return f'data:{MIME[ext]};base64,' + base64.b64encode(image.blob).decode('ascii')

    def paint(self, holder, part, box=None):
        """SVG fill of an spPr / bgPr element: ('none' | colour | url(#gradient), opacity, image href)."""
        if holder is None:
            return None
        for node in holder:
            tag = node.tag.split('}')[1]
            if tag == 'noFill':
                return 'none', 1, None
            if tag == 'solidFill':
                color = self.color_in(node)
                return (color[0], color[1], None) if color else None
            if tag == 'gradFill':
                stops = sorted(((_num(stop.get('pos')) / 1000, self.color_in(stop)) for stop in node.iter(f'{A}gs')),
                               key=lambda item: item[0])
                stops = [(pos, color) for pos, color in stops if color]
                if not stops:
                    return None
                angle = _num(node.find(f'{A}lin').get('ang') if node.find(f'{A}lin') is not None else 5400000) / 60000
                identity = self.uid()
                import math
                dx, dy = math.cos(math.radians(angle)), math.sin(math.radians(angle))
                self.defs.append(f'<linearGradient id="{identity}" x1="{50 - dx * 50:.1f}%" y1="{50 - dy * 50:.1f}%" '
                                 f'x2="{50 + dx * 50:.1f}%" y2="{50 + dy * 50:.1f}%">'
                                 + ''.join(f'<stop offset="{pos:.1f}%" stop-color="{c}" stop-opacity="{o:.2f}"/>'
                                           for pos, (c, o) in stops) + '</linearGradient>')
                return f'url(#{identity})', 1, None
            if tag == 'blipFill':
                blip = node.find(f'{A}blip')
                href = self.image_href(part, blip.get(f'{R}embed')) if blip is not None else None
                return ('none', 1, href) if href else None
        return None

    def style_color(self, shape, ref):
        style = shape.find(f'{P}style')
        return self.color_in(style.find(f'{A}{ref}')) if style is not None and style.find(f'{A}{ref}') is not None else None

    def stroke(self, shape, props):
        line = props.find(f'{A}ln') if props is not None else None
        if line is not None and line.find(f'{A}noFill') is not None:
            return ''
        color = self.color_in(line.find(f'{A}solidFill')) if line is not None and line.find(f'{A}solidFill') is not None else None
        color = color or self.style_color(shape, 'lnRef')
        if not color:
            return ''
        width = _num(line.get('w'), 9525) / EMU if line is not None else 0.75
        dash = line.find(f'{A}prstDash') if line is not None else None
        dashes = DASHES.get(dash.get('val')) if dash is not None else None
        pattern = f' stroke-dasharray="{" ".join(str(round(_num(n) * width, 2)) for n in dashes.split())}"' if dashes else ''
        # A hairline stays one screen pixel wide on a small preview, as PowerPoint draws it.
        thin = ' vector-effect="non-scaling-stroke"' if width < 1.5 else ''
        return (f' stroke="{color[0]}" stroke-opacity="{color[1]:.2f}" stroke-width="{1 if thin else width:.2f}"'
                f'{pattern if not thin else ""}{thin}')

    # ------------------------------------------------------------ shapes

    def background(self):
        for owner in (self.slide, self.layout, self.master):
            bg = owner._element.find(f'.//{P}bg')
            if bg is None:
                continue
            props = bg.find(f'{P}bgPr')
            if props is not None:
                painted = self.paint(props, owner.part)
            else:
                ref = bg.find(f'{P}bgRef')
                color = self.color_in(ref) if ref is not None else None
                painted = (color[0], color[1], None) if color else None
            if painted:
                return painted
        return '#ffffff', 1, None

    def tree(self, root, part, skip_placeholders):
        for node in root:
            tag = node.tag.split('}')[1]
            if tag == 'AlternateContent':
                fallback = node.find(f'{{{NS["mc"]}}}Fallback')
                if fallback is not None:
                    self.tree(fallback, part, skip_placeholders)
            elif tag in ('sp', 'cxnSp', 'pic', 'grpSp'):
                if skip_placeholders and node.find(f'.//{P}nvPr/{P}ph') is not None:
                    continue
                getattr(self, '_' + tag)(node, part, skip_placeholders)

    def xfrm(self, node):
        xfrm = node.find(f'{A}xfrm') if node is not None else None
        if xfrm is None or xfrm.find(f'{A}off') is None:
            return None
        off, ext = xfrm.find(f'{A}off'), xfrm.find(f'{A}ext')
        return dict(x=_num(off.get('x')) / EMU, y=_num(off.get('y')) / EMU,
                    w=_num(ext.get('cx')) / EMU, h=_num(ext.get('cy')) / EMU, rot=_num(xfrm.get('rot')) / 60000,
                    flip_h=xfrm.get('flipH') == '1', flip_v=xfrm.get('flipV') == '1', node=xfrm)

    def transform(self, box):
        parts = []
        if box['rot']:
            parts.append(f'rotate({box["rot"]:.2f} {box["x"] + box["w"] / 2:.2f} {box["y"] + box["h"] / 2:.2f})')
        if box['flip_h'] or box['flip_v']:
            cx, cy = box['x'] + box['w'] / 2, box['y'] + box['h'] / 2
            parts.append(f'translate({cx:.2f} {cy:.2f}) scale({-1 if box["flip_h"] else 1} {-1 if box["flip_v"] else 1}) '
                         f'translate({-cx:.2f} {-cy:.2f})')
        return f' transform="{" ".join(parts)}"' if parts else ''

    def _grpSp(self, node, part, skip):
        box = self.xfrm(node.find(f'{P}grpSpPr'))
        if box is None:
            self.tree(node, part, skip)
            return
        xfrm = box['node']
        ch_off, ch_ext = xfrm.find(f'{A}chOff'), xfrm.find(f'{A}chExt')
        sx = box['w'] / (_num(ch_ext.get('cx'), 1) / EMU or 1) if ch_ext is not None else 1
        sy = box['h'] / (_num(ch_ext.get('cy'), 1) / EMU or 1) if ch_ext is not None else 1
        ox = _num(ch_off.get('x')) / EMU if ch_off is not None else 0
        oy = _num(ch_off.get('y')) / EMU if ch_off is not None else 0
        self.body.append(f'<g transform="translate({box["x"]:.2f} {box["y"]:.2f}) scale({sx:.4f} {sy:.4f}) '
                         f'translate({-ox:.2f} {-oy:.2f})">')
        self.tree(node, part, skip)
        self.body.append('</g>')

    def _pic(self, node, part, skip):
        box = self.xfrm(node.find(f'{P}spPr'))
        blip = node.find(f'.//{A}blip')
        href = self.image_href(part, blip.get(f'{R}embed')) if blip is not None and box else None
        if href:
            self.body.append(f'<image x="{box["x"]:.2f}" y="{box["y"]:.2f}" width="{box["w"]:.2f}" height="{box["h"]:.2f}" '
                             f'preserveAspectRatio="none" href={quoteattr(href)}{self.transform(box)}/>')

    def _cxnSp(self, node, part, skip):
        props = node.find(f'{P}spPr')
        box = self.xfrm(props)
        if box is None:
            return
        x1, y1, x2, y2 = box['x'], box['y'], box['x'] + box['w'], box['y'] + box['h']
        if box['flip_h']:
            x1, x2 = x2, x1
        if box['flip_v']:
            y1, y2 = y2, y1
        stroke = self.stroke(node, props) or ' stroke="#000000" stroke-width="0.75"'
        self.body.append(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}"{stroke}/>')

    def _sp(self, node, part, skip):
        props = node.find(f'{P}spPr')
        box = self.xfrm(props)
        if box is None:
            return
        painted = self.paint(props, part)
        if painted is None:
            color = self.style_color(node, 'fillRef')
            painted = (color[0], color[1], None) if color else ('none', 1, None)
        fill, opacity, href = painted
        stroke = self.stroke(node, props)
        geometry = props.find(f'{A}prstGeom')
        kind = geometry.get('prst') if geometry is not None else ('custom' if props.find(f'{A}custGeom') is not None else 'rect')
        attrs = f' fill="{fill}" fill-opacity="{opacity:.2f}"{stroke}{self.transform(box)}'
        x, y, w, h = box['x'], box['y'], box['w'], box['h']
        if fill != 'none' or stroke:
            if kind == 'ellipse':
                self.body.append(f'<ellipse cx="{x + w / 2:.2f}" cy="{y + h / 2:.2f}" rx="{w / 2:.2f}" ry="{h / 2:.2f}"{attrs}/>')
            elif kind == 'line':
                self.body.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{x + w:.2f}" y2="{y + h:.2f}"{stroke}/>')
            elif kind == 'custom':
                self.body.append(f'<path d="{self.path(props.find(f"{A}custGeom"), box)}"{attrs}/>')
            else:
                radius = 0
                if kind == 'roundRect':
                    guide = geometry.find(f'.//{A}gd')
                    adj = _num(re.sub(r'^val ', '', guide.get('fmla', 'val 16667')), 16667) if guide is not None else 16667
                    radius = min(w, h) * adj / 100000
                self.body.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" rx="{radius:.2f}"{attrs}/>')
        if href:
            self.body.append(f'<image x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" preserveAspectRatio="none" '
                             f'href={quoteattr(href)}/>')
        body = node.find(f'{P}txBody')
        if body is not None:
            self.text(body, box)

    def path(self, geometry, box):
        commands = []
        for path in geometry.iter(f'{A}path'):
            pw, ph = _num(path.get('w'), box['w'] * EMU) or 1, _num(path.get('h'), box['h'] * EMU) or 1

            def point(pt):
                return f'{box["x"] + _num(pt.get("x")) / pw * box["w"]:.2f} {box["y"] + _num(pt.get("y")) / ph * box["h"]:.2f}'
            for step in path:
                tag = step.tag.split('}')[1]
                pts = step.findall(f'{A}pt')
                if tag == 'moveTo' and pts:
                    commands.append('M' + point(pts[0]))
                elif tag == 'lnTo' and pts:
                    commands.append('L' + point(pts[0]))
                elif tag == 'cubicBezTo' and len(pts) == 3:
                    commands.append('C' + ' '.join(point(pt) for pt in pts))
                elif tag == 'quadBezTo' and len(pts) == 2:
                    commands.append('Q' + ' '.join(point(pt) for pt in pts))
                elif tag == 'close':
                    commands.append('Z')
        return ' '.join(commands)

    # ------------------------------------------------------------ text

    def runs(self, paragraph):
        """(text, style) pieces of a paragraph, formula fallbacks included, a:br as a newline."""
        pieces = []

        def walk(node):
            for child in node:
                tag = child.tag.split('}')[1]
                if tag == 'r':
                    props = child.find(f'{A}rPr')
                    text = ''.join(t.text or '' for t in child.iter(f'{A}t'))
                    pieces.append((text, props))
                elif tag == 'br':
                    pieces.append(('\n', child.find(f'{A}rPr')))
                elif tag == 'AlternateContent':
                    fallback = child.find(f'{{{NS["mc"]}}}Fallback')
                    if fallback is not None:
                        walk(fallback)
        walk(paragraph)
        return pieces

    def style(self, props, end):
        """(size, svg attributes) of a run; a formula run is set in Times New Roman."""
        size = _num(props.get('sz'), 0) / 100 if props is not None else 0
        size = size or (_num(end.get('sz'), 1800) / 100 if end is not None else 18)
        attrs = []
        if props is not None:
            if props.get('b') == '1':
                attrs.append('font-weight="700"')
            if props.get('i') == '1':
                attrs.append('font-style="italic"')
            if props.get('u') not in (None, 'none'):
                attrs.append('text-decoration="underline"')
            color = self.color_in(props.find(f'{A}solidFill')) if props.find(f'{A}solidFill') is not None else None
            if color:
                attrs.append(f'fill="{color[0]}"')
            latin = props.find(f'{A}latin')
            if latin is not None and 'Times' in (latin.get('typeface') or ''):
                attrs.append(f'font-family="{MATH}"')   # advance() reads this attribute for the narrower widths
            if props.get('baseline'):
                shift = _num(props.get('baseline')) / 100000
                attrs.append(f'baseline-shift="{round(shift * 100)}%"')
                size *= 0.7
        return size, ' '.join(attrs)

    def text(self, body, box):
        props = body.find(f'{A}bodyPr')
        get = (lambda key, default: _num(props.get(key), default) / EMU) if props is not None else (lambda key, default: default / EMU)
        left, right, top, bottom = get('lIns', 91440), get('rIns', 91440), get('tIns', 45720), get('bIns', 45720)
        wrap = props is None or props.get('wrap') != 'none'
        anchor = props.get('anchor', 't') if props is not None else 't'
        width = max(1.0, box['w'] - left - right)
        lines = []          # (paragraph alignment, pitch, [(text, size, attrs)])
        for paragraph in body.findall(f'{A}p'):
            ppr, end = paragraph.find(f'{A}pPr'), paragraph.find(f'{A}endParaRPr')
            align = ppr.get('algn', 'l') if ppr is not None else 'l'
            pieces = [(text, *self.style(rpr, end)) for text, rpr in self.runs(paragraph)]
            biggest = max([size for _, size, _ in pieces], default=self.style(None, end)[0])
            spacing = ppr.find(f'{A}lnSpc') if ppr is not None else None
            if spacing is not None and spacing.find(f'{A}spcPts') is not None:
                pitch = _num(spacing.find(f'{A}spcPts').get('val')) / 100
            elif spacing is not None and spacing.find(f'{A}spcPct') is not None:
                pitch = biggest * 1.2 * _num(spacing.find(f'{A}spcPct').get('val')) / 100000
            else:
                pitch = biggest * 1.2
            before = ppr.find(f'{A}spcBef/{A}spcPts') if ppr is not None else None
            if before is not None and lines:
                lines.append((align, _num(before.get('val')) / 100, []))
            for line in self.broken(pieces, width if wrap else 1e9):
                lines.append((align, pitch, line))
        total = sum(pitch for _, pitch, _ in lines)
        room = box['h'] - top - bottom
        y = box['y'] + top + {'ctr': (room - total) / 2, 'b': room - total}.get(anchor, 0)
        for align, pitch, line in lines:
            if line:
                size = max(s for _, s, _ in line)
                used = sum(advance(char, s, 'Times' in attrs) for text, s, attrs in line for char in text)
                x = box['x'] + left + {'ctr': (width - used) / 2, 'r': width - used}.get(align, 0)
                baseline = y + pitch / 2 + size * 0.36
                spans = ''.join(f'<tspan font-size="{s:.2f}"{" " + attrs if attrs else ""}>{escape(text)}</tspan>'
                                for text, s, attrs in line if text)
                self.body.append(f'<text x="{x:.2f}" y="{baseline:.2f}" xml:space="preserve">{spans}</text>')
            y += pitch

    @staticmethod
    def broken(pieces, width):
        """The pieces broken into lines at the places slide_quality.wrap breaks them."""
        chars = [(char, size, attrs) for text, size, attrs in pieces for char in text]
        text = ''.join(char for char, _, _ in chars)
        lines, line, used, position = [], [], 0.0, 0
        for segment in re.split(r'(\n)', text):
            if segment == '\n':
                lines.append(line)
                line, used = [], 0.0
                position += 1
                continue
            for token in TOKENS.findall(segment):
                part = chars[position:position + len(token)]
                position += len(token)
                w = sum(advance(c, s, 'Times' in a) for c, s, a in part)
                space = not token.strip(' \t\n')
                if space and not line:
                    continue
                if line and not space and used + w > width + 0.5:
                    lines.append(line)
                    line, used = [], 0.0
                for c, s, attrs in part:
                    cw = advance(c, s, 'Times' in attrs)
                    if line and used + cw > width + 0.5 and not space:
                        lines.append(line)
                        line, used = [], 0.0
                    line.append((c, s, attrs))
                    used += cw
        lines.append(line)
        # Consecutive characters of the same style become one tspan.
        merged = []
        for line in lines:
            out = []
            for char, size, attrs in line:
                if out and out[-1][1] == size and out[-1][2] == attrs:
                    out[-1] = (out[-1][0] + char, size, attrs)
                else:
                    out.append((char, size, attrs))
            merged.append(out)
        return merged

    # ------------------------------------------------------------ whole page

    def draw(self, width, height):
        fill, opacity, href = self.background()
        self.body.append(f'<rect width="{width:.2f}" height="{height:.2f}" fill="{fill if fill != "none" else "#ffffff"}" '
                         f'fill-opacity="{opacity:.2f}"/>')
        if href:
            self.body.append(f'<image width="{width:.2f}" height="{height:.2f}" preserveAspectRatio="none" href={quoteattr(href)}/>')
        if self.layout._element.get('showMasterSp') != '0':
            self.tree(self.master._element.find(f'.//{P}spTree'), self.master.part, True)
        self.tree(self.layout._element.find(f'.//{P}spTree'), self.layout.part, True)
        self.tree(self.slide._element.find(f'.//{P}spTree'), self.slide.part, False)
        defs = f'<defs>{"".join(self.defs)}</defs>' if self.defs else ''
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.2f} {height:.2f}" '
                f'font-family="{FONTS}" fill="#000000" role="img">{defs}{"".join(self.body)}</svg>')


def deck_svgs(data, media_url=None, prefix='s'):
    """Every slide of a saved deck as an SVG string, in points. media_url(name) gives the URL of a picture of the
    template's master (ppt/media/<name>); without it such pictures are embedded too."""
    prs = Presentation(BytesIO(data) if isinstance(data, (bytes, bytearray)) else data)
    width, height = prs.slide_width / EMU, prs.slide_height / EMU
    return [_Page(slide, f'{prefix}{number}', media_url).draw(width, height) for number, slide in enumerate(prs.slides, 1)]
