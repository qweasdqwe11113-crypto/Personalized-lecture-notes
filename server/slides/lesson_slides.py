"""Slides of a lesson written from a lesson design, planned page by page. No model call.

The deck follows the design's segments in classroom order and takes every problem, step,
answer, note and figure from the design, so it shows the same problems, in the same order and
with the same symbols as the student handout and the teacher's book (handouts.py). What goes on
a page is composed from what the segment teaches, on the template's own frame:

- warm-up and practice: the problems (up to four on a page), then each problem again with its answer;
- new material: the handout's fill-in notes with gaps, then the same notes filled in;
- an example: the problem, with the segment's figure beside it when both fit, then the worked solution
  with the problem kept in a strip above it (continued on another page only when long);
- summary and homework; a figure that does not fit beside its text gets a page of its own.

A teacher can ask for fewer pages (deck_edits keeps the number they aim for). fit() then plans the deck again
with more of it said than shown, one step at a time, until it is short enough: DENSER names the steps.

Text is set as large as the page allows, never below lesson_layout.SMALLEST (18 pt on a standard slide)
unless a single problem or step would not fit even then, and a short page sits near the optical centre.
Students see no source markers, AI notices or category labels. Teaching notes and questions with
expected answers go to the speaker notes; how the deck was made is told in the package's record, not
on a slide. Page numbers are fixed here, before drawing, so the teacher's book can print them in its
run sheet.
"""
import re

from lecture import design as D
from slides import lesson_layout as L
from render import mathtext

VERSION = 'lesson-slides-v4'   # v4: composed pages on the template's own frame; v3: no hidden notice page, no AI or source notes
HEADINGS = {'warmup': '课前回顾', 'intro': '导入', 'concept': '新知', 'example': '例题', 'practice': '课堂练习',
            'summary': '课堂小结', 'homework': '课后作业'}
SIZES = dict(cover=(30, 28, 26, 24), points=(36, 32, 30, 28, 26, 24), problems=(36, 32, 30, 28, 26, 24),
             steps=(32, 30, 28, 26, 24), answers=(36, 32, 30, 28, 26, 24), summary=(36, 32, 30, 28, 26, 24),
             homework=(32, 30, 28, 26, 24))
SMALLER = (22, 20)    # only for one problem, step or note that does not fit on a page even at the smallest size
BESIDE = 28           # text next to a figure is not set smaller than this; otherwise the figure gets its own page
PER_PAGE = 4          # practice problems on one page at most
# What a shorter deck leaves to the teacher's voice, in the order fit() tries it; each step keeps the ones before.
DENSER = ('例题不单独放题目页：解答页顶部的题干条就是题目',
          '前测和练习不放答案页：答案在演讲者备注里，讲评时说出或写在黑板上',
          '学案填空不放答案页：答案在演讲者备注里')
_VERB = re.compile(r'^(?:屏幕上?)?(?:展示|显示|呈现|播放|出示|投影|放映|给出)[：:]?\s*')


def _choose(sizes, need, room):
    """The largest size whose text fits the room, or None."""
    return next((size for size in sizes if need(size) <= room), None)


def _split(values, need, room, sizes, limit=None):
    """Greedy pages of consecutive values, each at the largest size that fits it. A value that does not fit
    a page by itself even at the smallest size goes on its own page at one of the SMALLER sizes."""
    pages, current = [], []
    for value in values:
        trial = current + [value]
        if current and (limit and len(trial) > limit or _choose(sizes, lambda s: need(trial, s), room) is None):
            pages.append(current)
            current = [value]
        else:
            current = trial
    if current:
        pages.append(current)
    return [(group, _choose(sizes + SMALLER, lambda s, g=group: need(g, s), room) or SMALLER[-1]) for group in pages]


def _balanced(rows, count, need):
    """rows cut into count consecutive pages whose tallest page is as short as possible; need(group, n)
    is the height of page n."""
    if count == 1:
        return [rows]
    best = None
    cuts = [(a,) for a in range(1, len(rows))] if count == 2 else \
        [(a, b) for a in range(1, len(rows) - 1) for b in range(a + 1, len(rows))]
    for cut in cuts:
        edges = (0, *cut, len(rows))
        groups = [rows[edges[n]:edges[n + 1]] for n in range(count)]
        tallest = max(need(group, n) for n, group in enumerate(groups))
        if best is None or tallest < best[0]:
            best = (tallest, groups)
    return best[1] if best else None


def _even(values, need, room, sizes, limit=None):
    """As few pages as _split needs, but cut so they come out about equally full, at one common size:
    five problems go three and two, not four and one."""
    greedy = _split(values, need, room, sizes, limit)
    if not 2 <= len(greedy) <= 3:
        return greedy
    for size in sizes:
        groups = _balanced(values, len(greedy), lambda group, n: need(group, size))
        if groups and all(need(group, size) <= room and (not limit or len(group) <= limit) for group in groups):
            return [(group, size) for group in groups]
    return greedy


def _composed(values, need, room, sizes, spec, g):
    """(size, place) for text and a figure on one page, or None: the figure beside the text or under it,
    wherever it comes out larger, with the text at BESIDE or more and the figure's labels still readable."""
    best = None
    for place in ('side', 'below'):
        side = place == 'side'
        size = _choose([s for s in sizes if s >= BESIDE], lambda s: need(values, s, side),
                       room if side else room * 0.45)
        if size is None:
            continue
        fit = L.figure_fit(spec, *L.figure_box(g, place, room, need(values, size, side))[2:])
        if fit and fit[1] >= L.FIGURE_TEXT and (best is None or fit[0] > best[0]):
            best = (fit[0], size, place)
    return best and best[1:]


class _Deck:
    def __init__(self, design, frame=L.DEFAULT, dense=0):
        self.design, self.g, self.dense = design, frame, dense
        self.names = D.labels(design)
        self.bank = {item['id']: item for item in design['items']}
        self.slides, self.pages = [], {}

    # ------------------------------------------------------------ text
    def shown(self, text):
        """A string as students see it: display names instead of ids, no source markers."""
        return re.sub(r'[ \t]*\[[MV]\d+\]', '', D.humanize(self.design, text or '')).strip()

    def said(self, text):
        """A string for the speaker notes: plain Unicode, ids replaced, sources kept."""
        return mathtext.plain(D.humanize(self.design, text or '')).strip()

    def notes_of(self, note, filled):
        """A handout note as a slide line: gaps left open, or filled in with the answers in order."""
        text = D.gap_outside(self.shown(note['text']))
        gaps = len(D.BLANK.findall(text))
        if not filled or not gaps:
            return dict(text=text, answers=None)
        answers = [self.shown(answer) for answer in D.note_answers(note)]
        if gaps == len(answers):
            return dict(text=text, answers=answers)
        whole = self.shown(D.as_formula(note['answer']))
        if gaps == 1:
            return dict(text=text, answers=[whole])
        return dict(text=text + '（答：' + whole + '）', answers=None)

    def label(self, item):
        level = f'（{D.LEVELS[item["level"]]}）' if item['role'] in ('practice', 'homework') else ''
        return self.names[item['id']] + level

    # ------------------------------------------------------------ pages
    def position(self, page):
        """Index of this very page (two pages may hold equal content)."""
        return next(index for index, slide in enumerate(self.slides) if slide is page)

    def add(self, segment, layout, title, **fields):
        heading = fields.pop('heading', HEADINGS.get(segment['kind'], '') if segment else '')
        page = dict(layout=layout, segment=segment['id'] if segment else None, heading=heading,
                    title=self.shown(title), **fields)
        self.slides.append(page)
        return page

    def problems(self, segment, items, title, question='', labelled=True, figure=None):
        g = self.g
        room = g.ROOM - L.question_room(question, g)
        entries = [dict(label=self.label(item) if labelled else '', stem=self.shown(item['stem'])) for item in items]
        if figure is not None:
            fit = _composed(entries, lambda values, s, side: L.problems_need(values, s, g, side), room, SIZES['problems'], figure, g)
            if fit:
                return [self.add(segment, 'problems', title, items=entries, size=fit[0], question=question,
                                 figure=figure, place=fit[1])]
        made = []
        for group, size in _even(entries, lambda values, s: L.problems_need(values, s, g), room, SIZES['problems'], PER_PAGE):
            made.append(self.add(segment, 'problems', title, items=group, size=size, question='' if made else question))
        return made

    def answers(self, segment, items, title):
        """Each problem again with its answer under it when that takes no more pages than the answers alone."""
        g = self.g
        need = lambda values, s: L.answers_need(values, s, g)
        bare = [dict(label=self.names[item['id']], answer=self.shown(item['answer'])) for item in items]
        pages = _even(bare, need, g.ROOM, SIZES['answers'])
        posed = _even([dict(row, stem=self.shown(item['stem'])) for row, item in zip(bare, items)], need, g.ROOM, SIZES['answers'])
        if len(posed) <= len(pages) and all(size >= L.SMALLEST for _, size in posed):
            pages = posed
        return [self.add(segment, 'answers', title + ('（续）' if index else ''), rows=group, size=size)
                for index, (group, size) in enumerate(pages)]

    def solution(self, segment, item):
        g, name = self.g, self.names[item['id']]
        rows = [dict(number=n, do=self.shown(step['do']), why=self.shown(step['why']))
                for n, step in enumerate(item['steps'], 1)]
        tails = [line for line in ('答案：' + self.shown(item['answer']),
                                   '检验：' + self.shown(item['check']) if item['check'] else '',
                                   '易错：' + self.shown(item['mistake']) if item['mistake'] else '') if line]
        if not rows:
            row = dict(label=name, answer=self.shown(item['answer']))
            return [self.add(segment, 'answers', f'{name} 解答', rows=[row],
                             size=_choose(SIZES['answers'] + SMALLER, lambda s: L.answers_need([row], s, g), g.ROOM) or SMALLER[-1])]
        stem = self.shown(item['stem'])
        strips = (stem, None) if L.strip_fits(stem, g) else (None,)
        # As few pages as possible; then the answer, check and common mistake on the last page; then the
        # problem kept in a strip above the first page; then the largest size. One page is not bought with
        # text below 26; two or three pages of about equal height share one size.
        for count in range(1, min(3, len(rows)) + 1):
            for keep in (len(tails), 2, 1):
                tail = tails[:keep]
                for strip in strips:
                    sizes = [s for s in SIZES['steps'] if s >= 26] if count == 1 or strip else SIZES['steps']
                    for size in sizes:
                        need = lambda group, n: L.steps_need(group, size, tail if n == count - 1 else (), g, None,
                                                             strip if n == 0 else None)
                        groups = _balanced(rows, count, need)
                        if groups and all(need(group, n) <= g.ROOM for n, group in enumerate(groups)):
                            return [self.add(segment, 'steps', f'{name} 解答' + ('（续）' if n else ''), rows=group,
                                             tail=tail if n == count - 1 else [], size=size, split=L.best_split(group, size, g),
                                             strip=strip if n == 0 else None)
                                    for n, group in enumerate(groups)]
        made, groups = [], _split(rows, lambda values, s: L.steps_need(values, s, g=g), g.ROOM, SIZES['steps'])
        for index, (group, size) in enumerate(groups):
            made.append(self.add(segment, 'steps', f'{name} 解答' + ('（续）' if index else ''), rows=group, tail=[], size=size,
                                 split=L.best_split(group, size, g), strip=None))
        row = dict(label=name, answer=self.shown(item['answer']))
        made.append(self.add(segment, 'answers', f'{name} 答案', rows=[row],
                             size=_choose(SIZES['answers'] + SMALLER, lambda s: L.answers_need([row], s, g), g.ROOM) or SMALLER[-1]))
        return made

    def bullets(self, segment, title, points, question='', layout='points', figure=None):
        g = self.g
        room = g.ROOM - L.question_room(question, g)
        if figure is not None:
            fit = _composed(points, lambda values, s, side: L.points_need(values, s, g, side), room, SIZES['points'], figure, g)
            if fit:
                return [self.add(segment, layout, title, points=points, size=fit[0], question=question,
                                 figure=figure, place=fit[1])]
        made = []
        for group, size in _even(points, lambda values, s: L.points_need(values, s, g), room, SIZES['points']):
            made.append(self.add(segment, layout, title + ('（续）' if made else ''), points=group, size=size,
                                 question='' if made else question))
        return made

    def filled(self, segment, title, blanks, key):
        """The answer pages of fill-in notes: the blank pages again, same notes per page, same question, same size or
        the largest smaller one that fits, figure kept, so only the gaps change. Planned afresh when a filled note is
        too long."""
        g, made, start = self.g, [], 0
        for page in blanks:
            group = key[start:start + len(page['points'])]
            start += len(page['points'])
            place = page.get('figure') and page['place']
            room = g.ROOM - L.question_room(page['question'], g)
            size = _choose([s for s in SIZES['points'] + SMALLER if s <= page['size']],
                           lambda s: L.points_need(group, s, g, place == 'side'), room if place != 'below' else room * 0.45)
            if size is None or (place and size < BESIDE):
                return self.bullets(segment, title, key)
            fields = dict(figure=page['figure'], place=place) if place else {}
            made.append(self.add(segment, 'points', title + ('（续）' if made else ''), points=group, size=size,
                                 question=page['question'], **fields))
        return made

    def homework(self, segment):
        g = self.g
        items = [item for item in self.design['items'] if item['role'] == 'homework']
        if not items:
            return []
        groups = [(name, [dict(label=self.names[item['id']], stem=self.shown(item['stem']), title=self.shown(item['title']))   # the group names the level
                          for item in items if item['level'] == level])
                  for level, name in (('basic', '基础（必做）'), ('advanced', '提高（选做）'))]
        groups = [(name, entries) for name, entries in groups if entries]
        size = _choose(SIZES['homework'], lambda s: L.homework_need(groups, s, g=g), g.ROOM)
        if size:
            return [self.add(segment, 'homework', '课后作业', groups=groups, full=True, size=size)]
        size = _choose(SIZES['homework'] + SMALLER, lambda s: L.homework_need(groups, s, full=False, g=g), g.ROOM - 40) or SMALLER[-1]
        return [self.add(segment, 'homework', '课后作业', groups=groups, full=False, size=size,
                         note='完整题目见学案「课后作业」。')]

    def segment(self, segment):
        g = self.g
        kind, title = segment['kind'], segment['title']
        items = [self.bank[ref] for ref in segment['items'] if self.bank[ref]['role'] != 'homework']
        ask = self.shown(segment['questions'][0]['ask']) if segment['questions'] else ''
        figures = [D.figure_spec(self.design, entry['spec']) for entry in self.design['figures'] if entry['segment'] == segment['id']]
        offer = figures[:1]          # the segment's first figure, for the first page it fits beside
        made = []

        def take(pages):
            if offer and any(page.get('figure') for page in pages):
                offer.clear()
            return pages

        if kind == 'homework':
            return self.homework(segment)
        if kind == 'summary':
            points = [self.shown(point) for point in self.design['summary']]
            for index, (group, size) in enumerate(_even(points, lambda values, s: L.summary_need(values, s, g), g.ROOM, SIZES['summary'])):
                made.append(self.add(segment, 'summary', title + ('（续）' if index else ''), points=group, size=size))
        notes = segment.get('notes') or []
        if notes:
            key = [self.notes_of(note, True) for note in notes]
            blanks = take(self.bullets(segment, title, [self.notes_of(note, False) for note in notes], ask,
                                       figure=offer[0] if offer else None))
            for page in blanks:
                page.update(fill='blank', key=key, answered=self.dense < 3)
            answers = self.filled(segment, title + '（填空答案）', blanks, key) if self.dense < 3 else []
            for page in answers:
                page['fill'] = 'answers'
            made += blanks + answers
            ask = ''
        elif kind in ('intro', 'concept') or (kind not in ('summary',) and not items):
            lines = [self.shown(line) for line in segment['board']] or [_VERB.sub('', self.shown(segment['screen']))]
            lines = [line for line in lines if line]
            if lines:
                made += take(self.bullets(segment, title, lines, ask, figure=offer[0] if offer else None))
                ask = ''
        examples = [item for item in items if item['role'] == 'example']
        others = [item for item in items if item['role'] != 'example']
        for item in examples:
            posed = take(self.problems(segment, [item], f'{self.names[item["id"]]} {item["title"]}', ask, labelled=False,
                                       figure=offer[0] if offer else None))
            solved = self.solution(segment, item)
            if self.dense >= 1 and solved[0].get('strip') and not any(page.get('figure') for page in posed):
                # The strip above the solution is the problem; the question to the class stays in the notes.
                for page in posed:
                    del self.slides[self.position(page)]
                posed = []
            ask = ''
            made += posed + solved
        if others:
            heading = title if kind != 'practice' or '练' in title else f'{HEADINGS[kind]}：{title}'
            made += take(self.problems(segment, others, heading, ask, figure=offer[0] if offer else None))
            if self.dense < 2:
                made += self.answers(segment, others, f'{heading} · 答案')
        rest = figures[1:] if figures and not offer else figures
        for number, spec in enumerate(rest):
            page = dict(layout='figure', segment=segment['id'], heading=HEADINGS[kind],
                        title=self.shown(spec.get('title') or title), figure=spec, question='')
            # Right after the page it illustrates: the first page of the segment.
            position = self.position(made[0]) + 1 + number if made else len(self.slides)
            self.slides.insert(position, page)
            made.insert(number + 1 if made else 0, page)
        return made


def _segment_notes(deck, segment, index):
    if segment['minutes'] is None:
        # Adapted from a lecture by a model: not timed in class, and no teacher's book goes with it.
        lines = [f'第 {index + 1} 环节 · {D.KINDS[segment["kind"]]}']
    else:
        lines = [f'第 {index + 1} 环节 · {D.KINDS[segment["kind"]]} · {segment["minutes"]} 分钟' + ('（重点）' if segment['focus'] else ''),
                 f'教师用书：{D.ORDINALS[index] if index < len(D.ORDINALS) else index + 1}、{D.segment_title(segment)}']
    if segment.get('talk'):
        lines.append('讲解：' + deck.said(segment['talk']))
    if segment['teacher']:
        lines.append('教师活动：' + '；'.join(deck.said(move).rstrip('。；;') for move in segment['teacher']))
    if segment['students']:
        lines.append('学生活动：' + deck.said(segment['students']))
    for question in segment['questions']:
        parts = [f'提问：{deck.said(question["ask"])}']
        parts += [f'{label}：{deck.said(question[key])}' for key, label in
                  (('expect', '预期回答'), ('wrong', '常见错答'), ('follow_up', '追问')) if question.get(key)]
        lines.append('；'.join(parts))
    if segment['board']:
        lines.append('板书：' + '；'.join(deck.said(line) for line in segment['board']))
    if segment['if_short']:
        lines.append('时间不够时：' + deck.said(segment['if_short']))
    return lines


def _page_notes(deck, page):
    bank = {deck.names[item['id']]: item for item in deck.design['items']}
    lines = []
    if page['layout'] in ('problems', 'answers', 'steps'):
        labels = ([page['title'].split(' ')[0]] if page['layout'] == 'steps'
                  else [entry['label'] for entry in page.get('items', page.get('rows', []))])
        for label in labels:
            item = bank.get(re.sub(r'（.*?）$', '', str(label)))
            if not item:
                continue
            parts = [f'{deck.names[item["id"]]} 答案：{deck.said(item["answer"])}']
            if item['check']:
                parts.append('检验：' + deck.said(item['check']))
            if item['mistake']:
                parts.append('易错：' + deck.said(item['mistake']))
            lines.append('；'.join(parts))
    if page.get('fill') == 'answers':
        lines.append('这一页是学案填空的答案。')
    elif page.get('fill') == 'blank':
        lines.append('学生在学案上填空；下一页给出答案：' if page.get('answered', True) else '学生在学案上填空；讲评时说出答案：')
        lines += ['· ' + mathtext.plain(point['text'], point['answers']) for point in page['key']]
    if page['layout'] == 'homework':
        for _, entries in page['groups']:
            for entry in entries:
                item = bank.get(re.sub(r'（.*?）$', '', entry['label']))
                if item:
                    lines.append(f'{entry["label"]} 答案：{deck.said(item["answer"])}')
    return lines


def plan(design, label='', lines=(), frame=L.DEFAULT, dense=0):
    """The deck as data: pages with their content and font size, the speaker notes, and the pages of each segment.

    label: the footer text (the lesson title by default); lines: short facts printed on the cover; frame: the
    template's frame (lesson_layout.frame_for). Pages are cut to fit it, so a deck is drawn on the template it was
    planned for. dense: how many of the DENSER steps to take. A segment marked hidden keeps its pages in the file,
    skipped in the slide show."""
    deck = _Deck(design, frame, dense)
    goals = [deck.shown(o['text']) for o in design['objectives']]
    facts = [deck.shown(line) for line in lines] + ['本课重点：' + '；'.join(deck.shown(t) for t in design['focus']['key_points'])]
    size, line_size, plain = L.cover_sizes(deck.shown(design['title']), facts, goals, SIZES['cover'] + SMALLER, frame)
    if min(size, line_size) < L.SMALLEST:
        # A short frame: the key points leave the cover (they open the speaker notes and the teacher's book).
        fewer = L.cover_sizes(deck.shown(design['title']), facts[:-1], goals, SIZES['cover'] + SMALLER, frame)
        if min(fewer[:2]) > min(size, line_size):
            facts, (size, line_size, plain) = facts[:-1], fewer
    deck.add(None, 'cover', design['title'], heading='课堂讲解', goals=goals, lines=facts, size=size, line_size=line_size,
             plain=plain)
    deck.slides[0]['notes'] = '\n'.join(
        [f'重点：{"；".join(deck.said(t) for t in design["focus"]["key_points"])}'] +
        ([f'难点：{"；".join(deck.said(t) for t in design["focus"]["difficulties"])}'] if design['focus']['difficulties'] else []) +
        ([f'本课不展开：{"；".join(deck.said(t) for t in design["focus"]["not_today"])}'] if design['focus']['not_today'] else []) +
        ([f'学情与对策：{deck.said(design["learner"])}'] if design['learner'] else []) +
        ([design['provenance']] if design.get('provenance') else []))
    homework_placed = False
    for index, segment in enumerate(design['segments']):
        made = deck.segment(segment)
        homework_placed |= segment['kind'] == 'homework' and bool(made)
        if made:
            numbers = [deck.position(page) + 1 for page in made]
            deck.pages[segment['id']] = [min(numbers), max(numbers)]
            head = _segment_notes(deck, segment, index)
            for position, page in enumerate(made):
                own = _page_notes(deck, page)
                page['notes'] = '\n'.join((head if position == 0 else [f'第 {index + 1} 环节（续）'])
                                          + ([''] + own if own else []))
            for page in made:
                page['progress'] = [len(design['segments']), index]
                page['hidden'] = bool(segment.get('hidden'))
    if not homework_placed:
        made = deck.homework(None)
        for page in made:
            page.update(heading='课后作业', progress=[len(design['segments']), len(design['segments'])],
                        notes='\n'.join(['课后作业（布置时说明必做和选做）', ''] + _page_notes(deck, page)),
                        hidden=bool(design.get('homework_hidden')))
        if made:
            deck.pages['homework'] = [len(deck.slides)] * 2
    visible = sum(not page.get('hidden') for page in deck.slides)
    for page in deck.slides:
        page.setdefault('notes', '')
        page.setdefault('progress', [len(design['segments']), -1])
    return dict(version=VERSION, title=deck.shown(design['title']), label=deck.shown(label or design['title']),
                slides=deck.slides, pages=deck.pages, visible=visible, frame=frame.key, dense=dense)


def fit(design, target=None, label='', lines=(), frame=L.DEFAULT, measure=False):
    """The deck planned with as few of the DENSER steps as bring it to target pages shown or fewer (all of them
    when nothing does; none without a target). deck['fit'] = dict(target, dense, steps taken, most: the pages with
    no step, fewest: with all of them, only when measure or when it was planned anyway)."""
    decks = [plan(design, label, lines, frame, 0)]
    while target is not None and decks[-1]['visible'] > target and len(decks) <= len(DENSER):
        decks.append(plan(design, label, lines, frame, len(decks)))
    chosen = decks[-1]
    if measure and len(decks) <= len(DENSER):
        decks.append(plan(design, label, lines, frame, len(DENSER)))
    fewest = decks[-1]['visible'] if decks[-1]['dense'] == len(DENSER) else None
    chosen['fit'] = dict(target=target, dense=chosen['dense'], steps=list(DENSER[:chosen['dense']]),
                         most=decks[0]['visible'], fewest=fewest)
    return chosen


def page_range(deck, segment_id):
    """「第 3—4 页」 / 「第 5 页」 for the run sheet, or '' when the segment has no slide; a segment the slide show
    skips says so."""
    pages = deck['pages'].get(segment_id)
    if not pages:
        return ''
    text = f'第 {pages[0]} 页' if pages[0] == pages[1] else f'第 {pages[0]}—{pages[1]} 页'
    hidden = all(page.get('hidden') for page in deck['slides'][pages[0] - 1:pages[1]])
    return text + ('（放映时跳过）' if hidden else '')


def outline(deck):
    """What each page shows, as plain text, for the web preview and for tests."""
    def flat(value):
        if isinstance(value, list):
            return ''.join(flat(piece) for piece in value)
        if isinstance(value, dict):
            return mathtext.plain(value['text'], value.get('answers'))
        return mathtext.plain(value)
    result = []
    for number, page in enumerate(deck['slides'], 1):
        body = []
        if page['layout'] == 'cover':
            body = [flat(goal) for goal in page['goals']]
        elif page['layout'] in ('points', 'summary'):
            body = [flat(point) for point in page['points']]
        elif page['layout'] == 'problems':
            body = [(f'{entry["label"]}　' if entry['label'] else '') + flat(entry['stem']) for entry in page['items']]
        elif page['layout'] == 'answers':
            body = [f'{row["label"]}　{flat(row["answer"])}' for row in page['rows']]
        elif page['layout'] == 'steps':
            body = [f'{row["number"]}. {flat(row["do"])}' + (f'（{flat(row["why"])}）' if row['why'] else '') for row in page['rows']]
            body += [flat(line) for line in page.get('tail', [])]
        elif page['layout'] == 'homework':
            body = [f'{entry["label"]}　{flat(entry["stem"] if page["full"] else entry["title"])}'
                    for _, entries in page['groups'] for entry in entries]
        elif page['layout'] == 'figure':
            body = ['【图】' + flat(page['title'])]
        if page.get('figure') and page['layout'] != 'figure':
            body.append('【图】' + flat(page['figure'].get('title') or page['title']))
        if page.get('question'):
            body.append('想一想：' + flat(page['question']))
        result.append(dict(number=number, layout=page['layout'], segment=page.get('segment'), heading=page['heading'], title=flat(page['title']),
                           body=body, notes=page['notes'], hidden=bool(page.get('hidden'))))
    return result
