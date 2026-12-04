"""Model-adapted slides, version 4: the model writes teaching beats, the program lays them out.

A beat is one stretch of the lesson: an introduction or a concept (points on the screen), one worked example
(problem, steps, answer, check, mistake), a set of practice problems, or the summary. The beats are turned into the
structure of a lesson design, so a model-adapted deck is planned and drawn by the same code as the slides of a
designed lecture (lesson_slides, lesson_layout), on the frame of the template the teacher chose. The model never
decides layouts, font sizes or page breaks, and the page count it is given is a target, not a contract."""
import copy
import json
import re

from lecture import design as D
from llm.qwen import ModelError
from render import figures, mathtext
from slides import lesson_layout, lesson_slides
from slides.ppt_templates import template_record

VERSION = 'lesson-beats-v1'          # export_version of the records written this way
PROMPT_VERSION = 'lecture-ppt-v4'
EDIT_VERSION = 'ppt-beat-edit-v1'
KINDS = ('intro', 'concept', 'example', 'practice', 'summary')
SCREEN = ('title', 'points', 'stem', 'steps', 'answer', 'ask')   # what students see; source markers are left out
LIMIT = 90000
BEATS = (2, 16)
FIGURES = 3
_MARKER = re.compile(r'\[([MV]\d+)\]')
_WIDE = re.compile(r'([\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]+)')
_LATEX = re.compile(r'\\[A-Za-z]+|[_^]')


def delimited(text):
    """Formulas a model wrote without their $ ("P(A_1)\\times P(D\\mid A_1)") put between $, so they are drawn as
    formulas and not as backslash commands. Only stretches outside $...$ and between Chinese text are touched."""
    def wrap(stretch):
        core = stretch.strip()
        if not core or not _LATEX.search(core):
            return stretch
        lead, trail = stretch[:len(stretch) - len(stretch.lstrip())], stretch[len(stretch.rstrip()):]
        return f'{lead}${core}${trail}'
    parts = D._FORMULA.split(text)
    return ''.join(part if index % 2 else ''.join(piece if n % 2 else wrap(piece) for n, piece in enumerate(_WIDE.split(part)))
                   for index, part in enumerate(parts))


# The problems are written for the model, which reads them back in the one retry, and name its fields;
# for_teacher(exc) puts the failure that ends a run in the page's words.
SLIDE_WORDS = {'cover': '封面', 'intro': '导入', 'concept': '新授', 'example': '例题', 'practice': '练习', 'question': '提问',
               'summary': '小结', 'talk': '讲稿', 'items': '练习题', 'steps': '解答步骤', 'homework': '课后作业'}


def plain(message):
    """「讲稿（talk）」 → 「讲稿」, 「类型 kind」 → 「类型」, cover → 封面."""
    for old, new in (('模型未返回有效 JSON', '模型返回的内容格式不对'), ('输出不是 JSON 对象', '模型返回的内容格式不对'),
                     ('缺少教学段列表 beats', '缺少教学段'), ('缺少页面列表 slides', '缺少页面')):
        message = message.replace(old, new)
    message = re.sub(r'（[a-z_]+）', '', message)
    message = re.sub(r'(类型|来源|小结) (kind|sources|summary)(?![A-Za-z_]) ?', r'\1', message)
    message = re.sub(r'(?<![A-Za-z_])[a-z]+(?![A-Za-z_])', lambda m: SLIDE_WORDS.get(m.group(), m.group()), message)
    return re.sub(r'(?<=[段页]) (?=小结)', '', message)


def for_teacher(exc):
    """A courseware failure no retry follows, reworded for the page; the same ModelError is returned."""
    if exc.code == 'invalid_ppt':
        exc.args = (plain(str(exc)),)
    return exc


def invalid(message):
    raise ModelError('invalid_ppt', '课件输出未通过检查：' + message + '。请按原输入重试。', 'output')


def loads(content, limit=LIMIT):
    """The model's JSON with backslash commands that JSON escapes swallowed (\\frac read as form feed) restored."""
    if not isinstance(content, str) or len(content) > limit:
        invalid('输出长度异常')
    text = content.strip()
    if text.startswith('```'):
        text = re.sub(r'^```(?:json)?\s*|\s*```$', '', text).strip()
    try:
        value = json.loads(text)
    except (ValueError, TypeError):
        invalid('模型未返回有效 JSON')
    return D._restore(value)


class _Reader(D._Reader):
    def line(self, obj, key, limit, where, required=True, label=None):
        """A text shown on a slide: one line."""
        return delimited(re.sub(r'\s*\n\s*', ' ', self.text(obj, key, limit, where, required, label)))

    def talk(self, obj, where):
        value = obj.get('talk') if isinstance(obj, dict) else None
        if value is None:
            return ''
        if not isinstance(value, str):
            self.hard.append(f'{where}的讲稿（talk）应为文字')
            return ''
        value = re.sub(r'[ \t\r]+', ' ', value).strip()
        if len(value) > 2000:
            self.hard.append(f'{where}的讲稿（talk）超过 2000 字，请精简')
        return delimited(value[:2000])

    def points(self, obj, key, low, high, where, label):
        value = obj.get(key) if isinstance(obj, dict) else None
        if isinstance(value, str):
            value = [value]
        if not isinstance(value, list):
            self.hard.append(f'{where}的{label}（{key}）应为列表')
            return []
        result = [self.line({'item': item}, 'item', 240, f'{where}的{label}', label=f'第 {n} 条')
                  for n, item in enumerate(value, 1) if not (isinstance(item, str) and not item.strip())]
        result = [item for item in result if item]
        if not low <= len(result) <= high:
            self.hard.append(f'{where}的{label}（{key}）应有 {low}—{high} 条，现在 {len(result)} 条')
        return result[:high]


def _title(reader, obj, where, limit=30, label='标题'):
    return D._TITLE_PREFIX.sub('', reader.line(obj, 'title', limit, where, label=label))


def _problem(reader, obj, where):
    level = obj.get('level', 'basic')
    return dict(title=_title(reader, obj, where, label='题目名'),
                stem=D.without_note(reader.line(obj, 'stem', 800, where, label='题干')),
                answer=reader.line(obj, 'answer', 600, where, label='答案'),
                level=level if isinstance(level, str) and level in D.LEVELS else 'basic')


def _figure(reader, beat, where):
    """The beat's figure when the drawing code can draw it; a figure that cannot be drawn is left out, not retried."""
    spec = beat.get('figure')
    if not isinstance(spec, dict) or not figures.render(json.dumps(spec, ensure_ascii=False))['ok']:
        return None
    return spec


def _beat(reader, raw, number, allowed):
    where = f'第 {number} 段'
    if not isinstance(raw, dict):
        reader.hard.append(f'{where}应为对象')
        return None
    kind = raw.get('kind').strip().lower() if isinstance(raw.get('kind'), str) else ''
    if kind not in KINDS:
        reader.hard.append(f'{where}的类型 kind 写成了「{kind}」，只能是 ' + '、'.join(KINDS) if kind else f'{where}缺少类型 kind')
        return None
    beat = dict(kind=kind, title=_title(reader, raw, where, label='段标题') or D.KINDS[kind])
    if kind in ('intro', 'concept', 'summary'):
        beat['points'] = reader.points(raw, 'points', 1, 8 if kind != 'summary' else 6, where,
                                       '小结要点' if kind == 'summary' else '投屏要点')
    if kind == 'example':
        beat.update(stem=D.without_note(reader.line(raw, 'stem', 800, where, label='题干')), steps=[])
        steps = raw.get('steps')
        if not isinstance(steps, list) or not 1 <= len(steps) <= 8 or any(not isinstance(s, dict) for s in steps):
            reader.hard.append(f'{where}的解答步骤（steps）应为 1—8 项的对象列表')
            steps = []
        for n, step in enumerate(steps, 1):
            do = reader.line(step, 'do', 300, f'{where}第 {n} 步', label='步骤内容')
            if do:
                beat['steps'].append(dict(do=do, why=reader.line(step, 'why', 160, f'{where}第 {n} 步', False, '依据')))
        beat.update(answer=reader.line(raw, 'answer', 600, where, label='答案'),
                    check=D.without_note(reader.line(raw, 'check', 300, where, False, '检验'), sentence=True),
                    mistake=reader.line(raw, 'mistake', 200, where, False, '易错'))
    if kind == 'practice':
        entries = raw.get('items')
        if not isinstance(entries, list) or not 1 <= len(entries) <= 6 or any(not isinstance(e, dict) for e in entries):
            reader.hard.append(f'{where}的练习题（items）应为 1—6 项的对象列表')
            entries = []
        beat['items'] = [_problem(reader, entry, f'{where}第 {n} 题') for n, entry in enumerate(entries, 1)]
    if kind != 'summary':
        beat.update(ask=reader.line(raw, 'ask', 200, where, False, '提问'),
                    expect=delimited(reader.text(raw, 'expect', 300, where, False, '预期回答')))
    beat.update(talk=reader.talk(raw, where), sources=D._sources(reader, raw, where, allowed))
    if kind != 'summary':
        figure = _figure(reader, raw, where)
        if figure:
            beat['figure'] = figure
    cited = set(_MARKER.findall(json.dumps({k: v for k, v in beat.items() if k != 'figure'}, ensure_ascii=False)))
    if cited - allowed:
        reader.hard.append(f'{where}引用了不存在的来源编号 ' + '、'.join(sorted(cited - allowed)[:5]))
    beat['sources'] = sorted(set(beat['sources']) | (cited & allowed))
    return beat


def parse(content, context):
    """The model's beats, checked and normalized; ModelError (invalid_ppt) names what is wrong.

    Parsing a parsed deck again gives the same deck, so a stored record can be read back with this function."""
    raw = loads(content)
    if not isinstance(raw, dict):
        invalid('输出不是 JSON 对象')
    reader, allowed = _Reader(), D._allowed_sources(context)
    deck = dict(title=reader.line(raw, 'title', 60, '课件', label='课程标题'),
                goals=reader.points(raw, 'goals', 1, 4, '课件', '学习目标'),
                key_points=reader.points(raw, 'key_points', 1, 3, '课件', '本课重点'), beats=[], homework=[])
    beats = raw.get('beats')
    if not isinstance(beats, list):
        invalid('缺少教学段列表 beats')
    if not BEATS[0] <= len(beats) <= BEATS[1]:
        invalid(f'教学段应有 {BEATS[0]}—{BEATS[1]} 段，现在 {len(beats)} 段')
    deck['beats'] = [beat for number, raw_beat in enumerate(beats, 1)
                     if (beat := _beat(reader, raw_beat, number, allowed))]
    homework = raw.get('homework') or []
    if not isinstance(homework, list) or len(homework) > 4 or any(not isinstance(e, dict) for e in homework):
        reader.hard.append('课后作业（homework）应为 0—4 项的对象列表')
        homework = []
    deck['homework'] = [_problem(reader, entry, f'第 {n} 道作业') for n, entry in enumerate(homework, 1)]
    kinds = [beat['kind'] for beat in deck['beats']]
    if not reader.hard:
        if kinds.count('summary') != 1 or kinds[-1] != 'summary':
            reader.hard.append(f'最后一段应是全课唯一的小结 summary（现在有 {kinds.count("summary")} 段 summary，'
                               f'最后一段是 {kinds[-1]}）')
        drawn = [beat for beat in deck['beats'] if beat.get('figure')]
        for beat in drawn[FIGURES:]:
            beat.pop('figure')
    if reader.hard:
        invalid('；'.join(dict.fromkeys(reader.hard[:6])))
    return deck


def replace(content, deck, number, context):
    """The deck with beat `number` (1-based) replaced by the model's single beat; the other beats are kept exactly."""
    try:
        value = loads(content, 18000)
        if not isinstance(value, dict) or 'beats' in value:
            raise ValueError
    except (ValueError, ModelError):
        raise ModelError('invalid_ppt', '模型返回的内容格式不对，原课件未修改，请重试。', 'output') from None
    candidate = copy.deepcopy(deck)
    candidate['beats'][number - 1] = value
    checked = parse(json.dumps(candidate, ensure_ascii=False), context)
    candidate['beats'][number - 1] = checked['beats'][number - 1]
    return candidate


def readable(beat):
    """A beat with its formulas written as the slides show them (a/c, not \\frac{a}{c}), for the edit comparison."""
    if isinstance(beat, str):
        return mathtext.plain(beat)
    if isinstance(beat, list):
        return [readable(value) for value in beat]
    if isinstance(beat, dict):
        return {key: value if key in ('kind', 'level', 'sources', 'figure') else readable(value) for key, value in beat.items()}
    return beat


def design_of(deck, provenance=''):
    """The beats as a lesson design, with only the fields lesson_slides.plan reads.

    Ids are internal ("beat-2", "item-3"), so the id-to-name replacement of the design code (E1 -> 例1) cannot
    touch the model's own text. A segment has no minutes: it was not timed in class."""
    items, segments, drawn = [], [], []

    def problem(role, entry, **more):
        items.append(dict(id=f'item-{len(items) + 1}', role=role, level=entry.get('level', 'basic'), knowledge_id=None,
                          title=entry['title'], stem=entry['stem'], steps=more.get('steps', []), answer=entry['answer'],
                          check=more.get('check', ''), mistake=more.get('mistake', ''), sources=[]))
        return items[-1]['id']

    for number, beat in enumerate(deck['beats'], 1):
        identity, kind = f'beat-{number}', beat['kind']
        refs = ([problem('example', beat, steps=beat['steps'], check=beat['check'], mistake=beat['mistake'])]
                if kind == 'example' else [problem('practice', entry) for entry in beat['items']] if kind == 'practice'
                else [])
        segments.append(dict(
            id=identity, kind=kind, minutes=None, title=beat['title'], focus=False, knowledge_ids=[], screen='',
            board=beat['points'] if kind in ('intro', 'concept') else [], teacher=[], students='',
            questions=[dict(ask=beat['ask'], expect=beat['expect'], wrong='', follow_up='', level='basic')]
            if beat.get('ask') else [], notes=[], items=refs, if_short='', sources=beat['sources'],
            talk=beat['talk'] + (('\n来源：' + '、'.join(beat['sources'])) if beat['sources'] else '')))
        if beat.get('figure'):
            drawn.append(dict(segment=identity, spec=beat['figure']))
    for entry in deck['homework']:
        problem('homework', entry)
    summary = next(beat['points'] for beat in deck['beats'] if beat['kind'] == 'summary')
    return dict(version=VERSION, title=deck['title'], objectives=[dict(text=goal, checked_by=[]) for goal in deck['goals']],
                focus=dict(key_points=deck['key_points'], difficulties=[], not_today=[]), learner='', notation=[],
                segments=segments, items=items, plan_links=[], figures=drawn, board_plan=dict(main=[], side=[]),
                summary=summary, provenance=provenance)


def provenance(context):
    """The one line of where the slides came from, for the cover's speaker notes (never on a slide)."""
    source = context['ppt_export']
    revision = '原稿' if source['base_revision'] == 0 else f'修订稿 R{source["base_revision"]}'
    return (f'来源：讲义 #{source["lecture_id"]} {revision}（{source.get("source_status", "")}）。'
            '这份课件由模型改编，请核对公式、答案和来源。')


def plan(deck, context, template=None, edits=None):
    """The deck's pages on a template's frame (the record's template by default), as lesson_slides.plan returns them,
    with the teacher's edits (slides.deck_edits) when there are any."""
    from slides import deck_edits
    template = template or template_record(context['ppt_export']['template_id'])
    topic = context.get('topic') or {}
    course = ' · '.join(filter(None, [topic.get('stage'), topic.get('course'), topic.get('chapter')]))
    design = design_of(deck, provenance(context))
    if edits:
        design = deck_edits.apply(design, edits)
    return lesson_slides.fit(design, (edits or {}).get('pages'), label=deck['title'], lines=[course] if course else [],
                             frame=lesson_layout.frame_for(template))


def build(deck, source, context, edits=None):
    """The .pptx bytes of a v4 record."""
    from slides.pptkit_export import build_lesson_pptx
    planned = plan(deck, context, template_record(source['template_id']), edits)
    return planned, build_lesson_pptx(planned, source['template_id'])
