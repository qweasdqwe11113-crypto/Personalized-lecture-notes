"""What a teacher changes in a deck: segments moved, hidden or deleted, text edited, problems added or removed,
and the number of pages to aim for. No model call.

The edits are kept on the lesson-design structure that lesson_slides.plan lays out, never on a text box, so the
program lays the pages out again and the preview and the download stay the same file. Both kinds of deck are
edited the same way: a deck built from a lecture's lesson design (its handout and teacher's book keep the design
as it was) and a deck a model adapted as teaching beats (lesson_beats.design_of).

The teacher and the model both see a segment as a view: its title, the points on the screen, the question to the
class, the handout notes and its problems with their steps and answers. A saved version keeps only what differs
from the deck it came from, so a change written back to the original wording is no change, and every changed
segment can be marked as differing from the handout.
"""
import copy
import json
import re

from lecture import design as D
from slides import lesson_beats

VERSION = 'slide-edits-v1'
HOMEWORK = 'homework'        # the homework of a deck without a homework segment, listed as a segment of its own
NEW = re.compile(r'new-\d{1,3}')
ITEM_FIELDS = ('title', 'level', 'stem', 'steps', 'answer', 'check', 'mistake')
LIMITS = dict(title=40, item_title=30, point=240, points=10, ask=200, note=240, note_answer=200, notes=6, stem=800,
              do=300, why=160, steps=12, answer=600, check=300, mistake=200, items=10, segments=24)
KIND_NAMES = {**D.KINDS, 'homework': '课后作业'}


class EditError(ValueError):
    """What is wrong with a submitted state, in words for the teacher."""


# ---------------------------------------------------------------- views

def _homework_items(design):
    return [item for item in design['items'] if item['role'] == 'homework']


def _item_view(item):
    return dict(id=item['id'], role=item['role'], level=item['level'], title=item['title'], stem=item['stem'],
                steps=[dict(do=step['do'], why=step.get('why', '')) for step in item['steps']], answer=item['answer'],
                check=item.get('check', ''), mistake=item.get('mistake', ''))


def _segment_view(design, segment, bank):
    kind = segment['kind']
    if kind == 'homework':
        items = _homework_items(design)
    else:
        items = [bank[ref] for ref in segment['items'] if ref in bank and bank[ref]['role'] != 'homework']
    points = (list(design['summary']) if kind == 'summary'
              else list(segment['board']) or ([segment['screen']] if segment.get('screen') else []))
    figure = next((entry['spec'].get('title') or '图' for entry in design['figures'] if entry['segment'] == segment['id']), '')
    # Whether lesson_slides puts the points on a slide: notes take their place, and a segment with problems shows those.
    screen = kind == 'summary' or (not segment.get('notes') and (kind in ('intro', 'concept') or not items))
    return dict(id=segment['id'], kind=kind, title=segment['title'], hidden=bool(segment.get('hidden')), points=points,
                screen=screen and kind != 'homework',
                ask=segment['questions'][0]['ask'] if segment['questions'] else '',
                notes=[dict(text=note['text'], answer=note.get('answer', '')) for note in segment.get('notes') or []],
                items=[_item_view(item) for item in items], figure=figure)


def view(design):
    """The segments of a deck as the editor shows them, in deck order."""
    bank = {item['id']: item for item in design['items']}
    segments = [_segment_view(design, segment, bank) for segment in design['segments']]
    if _homework_items(design) and not any(segment['kind'] == 'homework' for segment in design['segments']):
        segments.append(dict(id=HOMEWORK, kind='homework', title='课后作业', hidden=bool(design.get('homework_hidden')),
                             points=[], screen=False, ask='', notes=[], items=[_item_view(item) for item in _homework_items(design)],
                             figure=''))
    return segments


def names(design):
    """{item id: 例1} of the deck, for the editor's labels."""
    return D.labels(design)


# ---------------------------------------------------------------- reading a submitted state

class _Reader(D._Reader):
    """Text as a slide can show it: one line, a formula without $ put between $, no unknown source marker."""
    def __init__(self, allowed):
        super().__init__()
        self.allowed = allowed      # None: any marker (the deck as it was made)

    def line(self, obj, key, limit, where, label, required=False, multiline=False):
        value = self.text(obj, key, limit, where, required=required, label=label)
        if not multiline:
            value = re.sub(r'\s*\n\s*', ' ', value)
        value = lesson_beats.delimited(value)
        unknown = sorted(set(re.findall(r'\[([MV]\d+)\]', value)) - self.allowed) if self.allowed is not None else []
        if unknown:
            self.hard.append(f'{where}的{label}里有不存在的来源编号 {"、".join(unknown)}，请删掉')
        return value

    def many(self, obj, key, limit, high, where, label):
        value = obj.get(key) if isinstance(obj, dict) else None
        if value is None:
            return []
        if not isinstance(value, list):
            self.hard.append(f'{where}的{label}应为列表')
            return []
        lines = [self.line({'v': entry}, 'v', limit, where, f'{label}第 {n} 条') for n, entry in enumerate(value, 1)
                 if not (isinstance(entry, str) and not entry.strip())]
        lines = [line for line in lines if line]
        if len(lines) > high:
            self.hard.append(f'{where}的{label}最多 {high} 条，现在 {len(lines)} 条')
        return lines[:high]


def _read_item(reader, entry, where, role):
    if not isinstance(entry, dict):
        reader.hard.append(f'{where}应为对象')
        return None
    level = entry.get('level', 'basic')
    steps = []
    raw = entry.get('steps') or []
    if not isinstance(raw, list):
        reader.hard.append(f'{where}的解答步骤应为列表')
        raw = []
    for number, step in enumerate(raw, 1):
        if not isinstance(step, dict):
            reader.hard.append(f'{where}的第 {number} 步应为对象')
            continue
        do = reader.line(step, 'do', LIMITS['do'], where, f'第 {number} 步')
        if do:
            steps.append(dict(do=do, why=reader.line(step, 'why', LIMITS['why'], where, f'第 {number} 步的依据')))
    if len(steps) > LIMITS['steps']:
        reader.hard.append(f'{where}最多 {LIMITS["steps"]} 步，现在 {len(steps)} 步')
    if role == 'example' and not steps:
        reader.hard.append(f'{where}是例题，至少要有一步解答')
    return dict(id=str(entry.get('id') or ''), role=role, level=level if level in D.LEVELS else 'basic',
                title=reader.line(entry, 'title', LIMITS['item_title'], where, '标题'),
                stem=reader.line(entry, 'stem', LIMITS['stem'], where, '题干', required=True, multiline=True),
                steps=steps[:LIMITS['steps']],
                answer=reader.line(entry, 'answer', LIMITS['answer'], where, '答案', required=True),
                check=reader.line(entry, 'check', LIMITS['check'], where, '检验'),
                mistake=reader.line(entry, 'mistake', LIMITS['mistake'], where, '易错'))


def _role(segment_kind, base_items):
    """The role of a problem a teacher adds to a segment: the role its other problems have."""
    if base_items:
        return base_items[0]['role']
    return {'homework': 'homework', 'example': 'example', 'warmup': 'warmup'}.get(segment_kind, 'practice')


def read_state(base, state, allowed=frozenset()):
    """The deck a teacher (or a model) submitted, as segment views checked and cleaned, against the base design.

    state: dict(segments=[views in deck order; a segment left out is deleted], pages=int or None).
    Returns (segments, pages). EditError lists every problem found."""
    # A marker the deck already has may stay where the teacher moves it.
    known = set(allowed) | set(re.findall(r'\[([MV]\d+)\]', json.dumps(base, ensure_ascii=False)))
    segments, pages, problems = _read(base, state, known)
    if problems:
        raise EditError('；'.join(dict.fromkeys(problems)) + '。')
    return segments, pages


def normalized(base):
    """The base deck's segments read the way a submitted state is read, so text nobody touched compares equal
    to what comes back (a bare formula of the design put between $ the same way on both sides)."""
    return _read(base, dict(segments=view(base)), None)[0]


def _read(base, state, allowed):
    if not isinstance(state, dict) or not isinstance(state.get('segments'), list):
        raise EditError('课件内容应为带 segments 列表的对象。')
    reader = _Reader(allowed)
    original = {entry['id']: entry for entry in view(base)}
    seen, result, used = set(), [], set()
    for number, entry in enumerate(state['segments'][:LIMITS['segments'] + 1], 1):
        identity = entry.get('id') if isinstance(entry, dict) else None
        if identity not in original or identity in seen:
            raise EditError(f'第 {number} 个环节的编号无效或重复，请重新打开课件。')
        seen.add(identity)
        before = original[identity]
        where = f'「{before["title"]}」'
        segment = dict(id=identity, kind=before['kind'], hidden=entry.get('hidden') is True, figure=before['figure'],
                       screen=before['screen'], title=D._TITLE_PREFIX.sub('', reader.line(entry, 'title', LIMITS['title'], where, '标题'))
                       or KIND_NAMES[before['kind']],
                       points=reader.many(entry, 'points', LIMITS['point'], LIMITS['points'], where, '屏幕要点'),
                       ask=reader.line(entry, 'ask', LIMITS['ask'], where, '课堂提问'), notes=[], items=[])
        if before['kind'] == 'summary' and before['points'] and not segment['points']:
            reader.hard.append(f'{where}是小结，至少写一条要点')
        notes = entry.get('notes') or []
        for count, note in enumerate(notes if isinstance(notes, list) else [], 1):
            if not isinstance(note, dict):
                continue
            text = reader.line(note, 'text', LIMITS['note'], where, f'学案笔记第 {count} 条')
            answer = reader.line(note, 'answer', LIMITS['note_answer'], where, f'学案笔记第 {count} 条的答案')
            if text:
                if D.BLANK.search(text) and not answer:
                    reader.hard.append(f'{where}的学案笔记第 {count} 条留了空（____），要写答案')
                segment['notes'].append(dict(text=text, answer=answer if D.BLANK.search(text) else ''))
        if len(segment['notes']) > LIMITS['notes']:
            reader.hard.append(f'{where}的学案笔记最多 {LIMITS["notes"]} 条')
        role = _role(before['kind'], before['items'])
        mine = {item['id'] for item in before['items']}
        items = entry.get('items') or []
        if not isinstance(items, list):
            reader.hard.append(f'{where}的题目应为列表')
            items = []
        for count, raw in enumerate(items, 1):
            identity_of = str(raw.get('id') or '') if isinstance(raw, dict) else ''
            known = next((item for item in before['items'] if item['id'] == identity_of), None)
            item = _read_item(reader, raw, f'{where}的第 {count} 道题', known['role'] if known else role)
            if item is None:
                continue
            if item['id'] and item['id'] not in mine and not NEW.fullmatch(item['id']):
                raise EditError(f'{where}的第 {count} 道题编号无效，请重新打开课件。')
            if item['id'] in used:
                raise EditError(f'题目 {item["id"]} 出现了两次，请重新打开课件。')
            used.add(item['id'])
            segment['items'].append(item)
        if len(segment['items']) > LIMITS['items']:
            reader.hard.append(f'{where}最多 {LIMITS["items"]} 道题')
        if before['kind'] == 'example' and before['items'] and not segment['items']:
            reader.hard.append(f'{where}是例题，至少保留一道题；不要这一段可以删掉整个环节')
        result.append(segment)
    if len(state['segments']) > LIMITS['segments']:
        raise EditError(f'课件最多 {LIMITS["segments"]} 个环节。')
    if not result:
        raise EditError('课件至少要保留一个环节。')
    pages = state.get('pages')
    if pages is not None and (type(pages) is not int or not 3 <= pages <= 60):
        raise EditError('目标页数应为 3—60 的整数，或者不限。')
    # New problems get ids that stay the same from version to version.
    taken = {item['id'] for segment in result for item in segment['items'] if item['id']}
    number = max([int(ref[4:]) for ref in taken if NEW.fullmatch(ref)], default=0)
    for segment in result:
        for item in segment['items']:
            if not item['id']:
                number += 1
                item['id'] = f'new-{number}'
    return result, pages, reader.hard


# ---------------------------------------------------------------- edits: a submitted state against the base

def _same_item(a, b):
    return all(a[key] == b[key] for key in ITEM_FIELDS)


def diff(base, segments, pages=None):
    """The edits that turn the base design into the submitted deck (segments from read_state)."""
    original = {entry['id']: entry for entry in normalized(base)}
    edits = dict(version=VERSION, order=[segment['id'] for segment in segments],
                 hidden=[segment['id'] for segment in segments if segment['hidden']],
                 segments={}, items={}, added=[], removed_items=[], pages=pages)
    kept = set()
    for segment in segments:
        before = original[segment['id']]
        change = {key: segment[key] for key in ('title', 'points', 'ask', 'notes') if segment[key] != before[key]}
        refs = [item['id'] for item in segment['items']]
        if refs != [item['id'] for item in before['items']]:
            change['items'] = refs
        if change:
            edits['segments'][segment['id']] = change
        old = {item['id']: item for item in before['items']}
        for item in segment['items']:
            kept.add(item['id'])
            if item['id'] in old:
                if not _same_item(item, old[item['id']]):
                    edits['items'][item['id']] = {key: item[key] for key in ITEM_FIELDS if item[key] != old[item['id']][key]}
            else:
                edits['added'].append(dict(item, segment=segment['id']))
    present = {segment['id'] for segment in segments}
    edits['removed_items'] = [item['id'] for entry in original.values() if entry['id'] in present
                              for item in entry['items'] if item['id'] not in kept]
    return edits


def empty(base, edits):
    """True when the edits leave every segment as it was (the number of pages to aim for aside)."""
    return not edits or (not edits['segments'] and not edits['items'] and not edits['added'] and not edits['removed_items']
                         and not edits['hidden'] and edits['order'] == [entry['id'] for entry in view(base)])


def original(base):
    """The edits of a deck left as it was made."""
    return diff(base, normalized(base))


def removed(base, edits):
    """The ids of the segments the edits delete."""
    return [entry['id'] for entry in view(base) if entry['id'] not in edits['order']]


def changes(base, edits):
    """What differs from the base, for the marks in the editor and the note in the teacher's book:
    dict(segments={id: [what changed]}, removed=[ids], moved=bool, hidden=[ids])."""
    original = view(base)
    titles = {entry['id']: entry['title'] for entry in original}
    found = {}
    words = dict(title='标题', points='屏幕要点', ask='课堂提问', notes='学案笔记', items='题目顺序')
    before = {entry['id']: [item['id'] for item in entry['items']] for entry in original}
    for identity, change in edits['segments'].items():
        for key in change:
            # Added and deleted problems are named below; the order counts only when the kept ones were reordered.
            if key == 'items':
                kept = [item for item in change['items'] if item in before.get(identity, ())]
                if kept == [item for item in before.get(identity, ()) if item in kept]:
                    continue
            found.setdefault(identity, []).append(words[key])
    owner = {item['id']: entry['id'] for entry in original for item in entry['items']}
    label = D.labels(base)
    for identity in edits['items']:
        found.setdefault(owner[identity], []).append(f'{label.get(identity, identity)} 的文字')
    for item in edits['added']:
        found.setdefault(item['segment'], []).append('新增题目')
    for identity in edits['removed_items']:
        found.setdefault(owner[identity], []).append('删除的题目')
    kept = [identity for identity in (entry['id'] for entry in original) if identity in edits['order']]
    return dict(segments={identity: list(dict.fromkeys(values)) for identity, values in found.items()},
                titles=titles, removed=removed(base, edits), moved=kept != edits['order'], hidden=list(edits['hidden']))


# ---------------------------------------------------------------- applying edits

def apply(base, edits, keep_names=False):
    """The base design with the edits applied, ready for lesson_slides.plan. keep_names: problems keep the names
    the handout gives them (练2 stays 练2 when 练1 is deleted), for a deck that goes with a handout."""
    design = copy.deepcopy(base)
    if not edits:
        return design
    fixed = D.labels(base) if keep_names else None
    bank = {item['id']: item for item in design['items']}
    for identity, change in edits['items'].items():
        if identity in bank:
            bank[identity].update(copy.deepcopy(change))
    dropped = set(edits['removed_items'])
    for item in edits['added']:
        entry = {key: copy.deepcopy(item[key]) for key in ('id', 'role', 'level', 'title', 'stem', 'steps', 'answer',
                                                            'check', 'mistake')}
        entry.update(knowledge_id=None, sources=[])
        design['items'].append(entry)
        bank[entry['id']] = entry
    segments = {segment['id']: segment for segment in design['segments']}
    for identity, change in edits['segments'].items():
        if identity == HOMEWORK:
            continue
        segment = segments.get(identity)
        if segment is None:
            continue
        if 'title' in change:
            segment['title'] = change['title']
        if 'points' in change:
            if segment['kind'] == 'summary':
                design['summary'] = list(change['points'])
            else:
                segment['board'], segment['screen'] = list(change['points']), ''
        if 'ask' in change:
            if segment['questions']:
                segment['questions'][0] = dict(segment['questions'][0], ask=change['ask'])
            elif change['ask']:
                segment['questions'] = [dict(ask=change['ask'], expect='', wrong='', follow_up='', level='basic')]
            if not change['ask'] and segment['questions']:
                segment['questions'] = segment['questions'][1:]
        if 'notes' in change:
            segment['notes'] = copy.deepcopy(change['notes'])
        if 'items' in change and segment['kind'] != 'homework':
            segment['items'] = [ref for ref in change['items'] if ref in bank]
    for item in edits['added']:
        segment = segments.get(item['segment'])
        if segment is not None and segment['kind'] != 'homework' and item['id'] not in segment['items']:
            segment['items'].append(item['id'])
    order = [identity for identity in edits['order'] if identity in segments]
    gone = set(segments) - set(order)
    if HOMEWORK not in edits['order'] and HOMEWORK in {entry['id'] for entry in view(base)}:
        dropped |= {item['id'] for item in _homework_items(design)}
    if any(segments[identity]['kind'] == 'homework' for identity in gone):
        dropped |= {item['id'] for item in _homework_items(design)}
    for identity in gone:
        dropped |= set(segments[identity]['items'])
    # Homework items are kept in the order the teacher left them.
    homework = next((change.get('items') for identity, change in edits['segments'].items()
                     if identity == HOMEWORK or segments.get(identity, {}).get('kind') == 'homework'), None)
    if homework is not None:
        rank = {ref: n for n, ref in enumerate(homework)}
        design['items'].sort(key=lambda item: (item['role'] == 'homework', rank.get(item['id'], 0)))
    design['items'] = [item for item in design['items'] if item['id'] not in dropped]
    for segment in segments.values():
        segment['items'] = [ref for ref in segment['items'] if ref not in dropped]
    design['segments'] = [segments[identity] for identity in order]
    for segment in design['segments']:
        segment['hidden'] = segment['id'] in edits['hidden']
    design['homework_hidden'] = HOMEWORK in edits['hidden']
    design['figures'] = [entry for entry in design['figures'] if entry['segment'] in order]
    for objective in design['objectives']:
        objective['checked_by'] = [ref for ref in objective.get('checked_by', []) if ref not in dropped]
    if fixed:
        design['fixed_names'] = {ref: name for ref, name in fixed.items() if ref in bank and ref not in dropped}
    return design


def fingerprint(edits):
    import hashlib
    return hashlib.sha256(json.dumps(edits, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
