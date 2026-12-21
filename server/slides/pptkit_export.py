"""Classroom adapter for the project-local ppt-kit layout engine.

The validated classroom contract remains the source of truth. Do not run the
kit's business-story quotas or let model content control geometry or paths.
"""
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import re
import sys

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.oxml.ns import qn
from pptx.util import Length, Pt

from paths import REPO
from slides.pptx_export import source_notes
from slides.ppt_templates import template_record
from slides.ppt_story import DESIGN_VERSION, visual_texts

KIT_PATH = REPO / 'tools' / 'ppt-kit' / 'pptkit'
KIT_NAME = '_lecture_pptkit'
if KIT_NAME not in sys.modules:
    spec = spec_from_file_location(KIT_NAME, KIT_PATH / '__init__.py',
                                  submodule_search_locations=[str(KIT_PATH)])
    kit = module_from_spec(spec)
    sys.modules[KIT_NAME] = kit
    spec.loader.exec_module(kit)

from _lecture_pptkit.layouts import cover_split, split_title_body
from _lecture_pptkit.theme import (CANVAS_W, CANVAS_H, Theme, add_text,
                                  blank_slide, set_slide_bg)
from _lecture_pptkit.check import check
from _lecture_pptkit import classroom as classroom_layouts

EXPORT_VERSION = 'pptkit-classroom-v1'
KINDS = dict(cover='课程导入', concept='概念讲解', example='例题讲解',
             question='课堂练习', summary='本课回顾')


def plain(value):
    # Source snapshots may contain characters forbidden in XML 1.0.
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', str(value))


def _scale_text(frames, scale):
    for frame in frames:
        for paragraph in frame.paragraphs:
            # Spacing set in points does not follow the font size: scale it too, or lines of a
            # shrunken font stay as far apart as before and run into the next box.
            if isinstance(paragraph.line_spacing, Length):
                paragraph.line_spacing = Pt(paragraph.line_spacing.pt * scale)
            for name in ('space_before', 'space_after'):
                if getattr(paragraph, name) is not None:
                    setattr(paragraph, name, Pt(getattr(paragraph, name).pt * scale))
            # Every run, also those under mc:AlternateContent (a formula object and its fallback text).
            for properties in paragraph._p.iter(qn('a:rPr')):
                if properties.get('sz'):
                    properties.set('sz', str(max(100, round(int(properties.get('sz')) * scale))))


def _scale_shape(shape, scale, left, top):
    """One shape scaled by scale and placed at (left, top) points; text, tables and spacing scale with it."""
    shape.left, shape.top = Pt(left), Pt(top)
    shape.width = Pt(shape.width / 12700 * scale)
    shape.height = Pt(shape.height / 12700 * scale)
    frames = [shape.text_frame] if shape.has_text_frame else []
    if shape.has_table:
        table = shape.table
        for column in table.columns:
            column.width = round(column.width * scale)
        for row in table.rows:
            row.height = round(row.height * scale)
        for cell in table.iter_cells():
            for margin in ('margin_left', 'margin_right', 'margin_top', 'margin_bottom'):
                setattr(cell, margin, round(getattr(cell, margin) * scale))
            frames.append(cell.text_frame)
    _scale_text(frames, scale)


def scale_shapes(slide, scale):
    """A page drawn in layout units (lesson_layout) converted to the slide's points: everything times scale,
    with no offset, because the page was already laid out on this slide's own frame."""
    if abs(scale - 1) < 1e-9:
        return
    for shape in slide.shapes:
        _scale_shape(shape, scale, shape.left / 12700 * scale, shape.top / 12700 * scale)


def fit_template_shapes(slide, width, height, region, *, zones=False):
    """Uniformly fit toolkit geometry into a native template's safe region (model-adapted decks)."""
    x, y, w, h = region
    scale = min(width * w / CANVAS_W, height * h / CANVAS_H)
    ox = width * x + (width * w - CANVAS_W * scale) / 2
    oy = height * y + (height * h - CANVAS_H * scale) / 2
    for shape in slide.shapes:
        original_top = shape.top / 12700
        if zones:
            # Technical-office's pencil separates the title area from the body;
            # keep the full page width instead of shrinking below the artwork.
            top = (92 + (original_top - 674) * scale if original_top >= 674 else
                   154 + (original_top - 164) * scale if original_top >= 164 else original_top * scale)
        else:
            top = oy + original_top * scale
        _scale_shape(shape, scale, ox + shape.left / 12700 * scale, top)


LESSON_TEMPLATE_ERROR = '课件模板不可用，请换一个模板。'


def build_lesson_pptx(deck, template_id):
    """Slides planned by lesson_slides.plan() drawn on a semantic template. No model content controls geometry."""
    from slides import lesson_layout
    try:
        template = template_record(template_id)
    except ValueError as exc:
        raise ValueError(LESSON_TEMPLATE_ERROR) from exc
    if not template['semantic']:
        raise ValueError(LESSON_TEMPLATE_ERROR)
    native = template['asset_kind'] == 'pptx'
    prs = Presentation(template['path']) if native else Presentation()
    if native:
        for entry in list(prs.slides._sldIdLst):
            prs.part.drop_rel(entry.rId)
            prs.slides._sldIdLst.remove(entry)
    else:
        prs.slide_width, prs.slide_height = Pt(CANVAS_W), Pt(CANVAS_H)
    prs.core_properties.title = plain(deck['title'])
    profile = template['profile']
    skin = profile.get('skin')
    theme = Theme.from_dict(profile['palette'] if skin else template['theme']['palette'])
    frame = lesson_layout.frame_for(template)
    if deck.get('frame', lesson_layout.DEFAULT.key) != frame.key:
        raise ValueError(f'课件是按「{deck.get("frame")}」的版面排的，不能画到「{frame.key}」上。')
    unit = lesson_layout.unit_of(template)
    pages = deck['slides']
    for index, page in enumerate(pages, 1):
        if native:
            slide = prs.slides.add_slide(prs.slide_masters[profile['masters'][0 if index == 1 else 1]].slide_layouts[6])
            for shape in list(slide.shapes):
                if shape.is_placeholder:
                    shape.element.getparent().remove(shape.element)
        else:
            slide = blank_slide(prs)
            set_slide_bg(slide, RGBColor(255, 255, 255))
        slide.name = plain(page['title'])
        if page.get('hidden'):
            slide._element.set('show', '0')
        lesson_layout.draw(slide, theme, page, page['progress'], plain(deck['label']), index, len(pages),
                           skin=skin, g=frame)
        scale_shapes(slide, unit)
        slide.notes_slide.notes_text_frame.text = plain(page['notes'])
    output = BytesIO()
    prs.save(output)
    output.seek(0)
    errors = [message for level, message in check(output) if level == 'error']
    if errors:
        raise ValueError('课件排版检查未通过：' + '；'.join(errors))
    return output.getvalue()


def build_pptx(deck, source, context, *, classroom=False):
    template = None
    if source.get('template_id'):
        try:
            template = template_record(source['template_id'], mapping_version=source.get('template_mapping_version'))
            if (source.get('template_sha256') != template['sha256']
                    or source.get('template_mapping_version') != template['mapping_version']):
                raise ValueError('课件模板与提交任务时的版本不一致，请重新生成课件。')
        except ValueError as exc:
            from lecture.reviews import ReviewError
            raise ReviewError(str(exc), 409) from exc
    native_template = template and template['asset_kind'] == 'pptx'
    if template and template['asset_kind'] == 'design' and not classroom:
        from lecture.reviews import ReviewError
        raise ReviewError('课件设计与排版版本不一致，请重新生成课件。', 409)
    prs = Presentation(template['path']) if native_template else Presentation()
    if native_template:
        # Remove sample slides and their relationships, preserving all masters,
        # artwork, themes and media from the actual selected PowerPoint file.
        for entry in list(prs.slides._sldIdLst):
            prs.part.drop_rel(entry.rId)
            prs.slides._sldIdLst.remove(entry)
    else:
        prs.slide_width, prs.slide_height = Pt(CANVAS_W), Pt(CANVAS_H)
    prs.core_properties.title = plain(deck['title'])
    dark = template and template['profile'].get('dark')
    theme_data = template['theme']['palette'] if template and template['asset_kind'] == 'design' else None
    skin = template['profile'].get('skin') if classroom and template else None
    if skin:
        theme_data = template['profile']['palette']
    theme = Theme.from_dict(dict(primary='#FFFFFF', accent='#B7E8FF', text='#FFFFFF',
                                 muted='#F2F6FA', hint='#D1E0E9') if dark else theme_data)
    revision = f'R{source["base_revision"]}' if source['base_revision'] else '原稿'
    for index, content in enumerate(deck['slides'], 1):
        if native_template:
            master = template['profile']['masters'][0 if index == 1 else 1]
            slide = prs.slides.add_slide(prs.slide_masters[master].slide_layouts[6])
            for shape in list(slide.shapes):
                if shape.is_placeholder:
                    shape.element.getparent().remove(shape.element)
        else:
            slide = blank_slide(prs)
        slide.name = plain(content['title'])
        if not native_template:
            set_slide_bg(slide, RGBColor(255, 255, 255))
        spec = dict(title=plain(content['title']), eyebrow=KINDS[content['kind']],
                    bullets=[plain(b) for b in content['bullets']],
                    body=[plain(b) for b in content['bullets']])
        layout_used, repaired = '', False
        if classroom:
            visual = content['visual']
            layout_used = visual['type']
            try:
                classroom_layouts.render(slide, theme, content, visual, KINDS[content['kind']], skin=skin)
            except classroom_layouts.LayoutOverflow:
                # One deterministic repair, preserving every semantic string.
                for shape in list(slide.shapes):
                    shape.element.getparent().remove(shape.element)
                repaired = True
                try:
                    classroom_layouts.render(slide, theme, content, visual, KINDS[content['kind']],
                                             repair=True, lines=[s for s in visual_texts(visual) if s], skin=skin)
                except classroom_layouts.LayoutOverflow as exc:
                    from llm.qwen import ModelError
                    raise ModelError('invalid_ppt', f'第{index}页两次排版仍放不下，请精简本页或重新安排内容。', 'output') from exc
            classroom_layouts.footer(slide, theme,
                f'讲义 #{source["lecture_id"]} · {revision} · AI 改编稿，待教师核查', index, len(deck['slides']))
        elif content['kind'] == 'cover':
            cover_split(slide, spec, theme, body_size=26, decorate=not template)
        else:
            if content['question']:
                spec['subtitle'] = '课堂提问：' + plain(content['question'])
            split_title_body(slide, spec, theme, body_size=26,
                             body_spacing=1.35, subtitle_size=22)
        if not classroom:
            add_text(slide, 76, 650, 930, 24,
                 f'讲义 #{source["lecture_id"]} · {revision} · AI 改编稿，待教师核查',
                 size=14, color=theme.muted, theme=theme, line_spacing=1.2)
            add_text(slide, 1040, 650, 164, 24, f'{index:02d} / {len(deck["slides"]):02d}',
                 size=14, color=theme.muted, theme=theme, align='right', line_spacing=1.2)
        if native_template:
            profile = template['profile']
            region = profile.get('cover_region', profile['region']) if index == 1 else profile['region']
            fit_template_shapes(slide, prs.slide_width / 12700, prs.slide_height / 12700, region,
                                zones=classroom and profile.get('zones', False))
        notes = (content['notes'] + '\n\n本页资料依据（只自动核对了编号是否有效，是否支持表述需教师核对）：\n'
                 + source_notes(content, context)
                 + f'\n\n讲义 #{source["lecture_id"]} / {revision}；源版本保存时状态：{source["source_status"]}'
                 + '\n课件为单独的 AI 改编稿，讲义的复核状态不代表课件已复核。'
                 + f'\n源正文 SHA-256：{source["content_sha256"]}'
                 + f'\n生成记录：{source.get("run_id", "见知页中的生成记录")}'
                 + f'\n渲染器：{DESIGN_VERSION if classroom else EXPORT_VERSION}')
        if classroom:
            actual_layout = 'reading' if repaired and layout_used != 'table' else layout_used
            notes += (f'\n页面结构：{layout_used}\n实际版式：{actual_layout}'
                      + f'\n自动布局修正：{int(repaired)} 次')
        if template:
            notes += (f'\n模板：{template["name"]} / {template["id"]}'
                      + f'\n模板 SHA-256：{template["sha256"]}\n母版映射：{template["mapping_version"]}')
        slide.notes_slide.notes_text_frame.text = plain(notes)
    output = BytesIO()
    prs.save(output)
    # Geometry errors fail the queued run before it is advertised as usable.
    output.seek(0)
    errors = [message for level, message in check(output) if level == 'error']
    if errors:
        from llm.qwen import ModelError
        raise ModelError('invalid_ppt', '课件排版检查未通过：' + '；'.join(errors), 'output')
    return output.getvalue()
