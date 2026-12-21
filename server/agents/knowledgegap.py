"""知识点补全 Agent: a look at the pages knowledge recognition left out.

Recognition ties every point to a page range. Pages no point covers are usually the material's own
furniture, a title page, a roadmap or a summary; sometimes they are a whole subsection the model passed
over, like UDP or TCP connection management in a 150-slide deck. The program finds the runs of
uncovered pages that carry real text and are not contents, roadmap or summary pages. A run made only of
pages that repeat an earlier one (a roadmap slide shown again at every section) it leaves out itself,
naming the page they repeat. The agent is given the start of each page's text of the other runs, a
repeated page among them marked as such instead; it settles each run: it widens the neighbouring point
when the pages go on with it, adds a point when they teach something of their own, or leaves them out
with a reason, several at once.

Every tool works on the draft only. A point it adds or widens is marked in the draft with what it did,
and the teacher reviews the draft as before; nothing enters the library until it is confirmed. Where
the agent is switched off or the model does not call tools, the draft stays as recognition left it.
"""
import json
import re
import time

from agents.loop import Limits, Tool, ToolError, run_agent
from course.classes import name_key
from paths import PROMPTS

VERSION = 'knowledge-gap-agent-v3'
PROMPT = 'agent-knowledge-gap-v3'
MIN_TEXT = 80          # characters a unit needs to count as content
MAX_GAPS = 15          # runs given to the agent, the ones with the most text
READ_UNITS = 6         # units one read returns
READ_CHARS = 1500      # characters of each unit one read returns
PAGE_CHARS = 500       # characters of each gap page given up front
INPUT_CHARS = 12000    # characters of page text given up front, over all gaps
SAME = 0.8             # share of lines two pages hold in common to count as the same page
TITLE_CHARS = 60
REASON_LIMIT = 80
# Pages whose title line says they are an outline, a summary or a list of references hold no point.
FURNITURE = re.compile(r'目录|本章小结|小结|总结|参考文献|致谢|\b(?:contents|roadmap|outline|overview of chapter|summary|'
                       r'references|bibliography|acknowledg\w*)\b', re.I)


def title_of(text):
    return next((line.strip() for line in text.split('\n') if line.strip()), '')[:TITLE_CHARS]


def limits(gap_count):
    """Room for a read and an answer per gap, though a step can settle several: a model that takes them one
    at a time still finishes. Tokens and time are the real bound on what a run costs."""
    return Limits(steps=max(16, 2 * gap_count + 4), tokens=160000, seconds=480)


def _lines(text):
    return {re.sub(r'\d+', '#', line.strip().lower()) for line in text.split('\n') if line.strip()}


def repeats(units, pages):
    """{n: m} for each of pages whose lines are nearly those of an earlier unit m: a roadmap slide shown
    again at every section, a figure repeated in an appendix. Numbers do not count (slide footers)."""
    lines = [_lines(text) for _, text in units]
    found = {}
    for n in pages:
        mine = lines[n - 1]
        if len(mine) < 3:
            continue
        m = next((m for m in range(1, n) if lines[m - 1] and len(mine & lines[m - 1]) / len(mine | lines[m - 1]) >= SAME), None)
        if m is not None:
            found[n] = m
    return found


def settle_repeats(units, runs):
    """(runs left, skip actions): a run whose every content page repeats an earlier unit is left out here,
    with the page it repeats as the reason, so the model neither reads it nor spends a step on it."""
    unit = '页' if units and units[0][0].endswith('页') else '段'
    content = lambda run: [n for n in range(run['units'][0], run['units'][1] + 1) if len(units[n - 1][1].strip()) >= MIN_TEXT]
    same = repeats(units, [n for run in runs for n in content(run)])
    left, actions = [], []
    for run in runs:
        pages = content(run)
        if pages and all(n in same for n in pages):
            earlier = '、'.join(str(m) for m in sorted({same[n] for n in pages}))
            actions.append(dict(kind='skip', units=list(run['units']), reason=f'和第 {earlier} {unit}的内容相同', auto=True))
        else:
            left.append(run)
    return left, actions


def gaps(units, items, toc=()):
    """Runs of units no point covers that carry content: [{'units': [a, b], 'chars': n}], in order.

    units: [(label, text)]. A contents page, or one whose title says roadmap or summary, ends a run and
    is never part of one; a uncovered page with little text (a picture, a section title) neither starts
    a run nor breaks one."""
    covered = set()
    for item in items:
        covered.update(range(item['units'][0], item['units'][1] + 1))
    runs, current = [], None
    for n, (_, text) in enumerate(units, 1):
        if n in covered or n in toc or FURNITURE.search(title_of(text)):
            current = None
            continue
        if len(text.strip()) < MIN_TEXT:
            continue
        if current is None:
            current = {'units': [n, n], 'chars': 0}
            runs.append(current)
        current['units'][1] = n
        current['chars'] += len(text.strip())
    return runs


def _span(arguments, count):
    first, last = arguments.get('first'), arguments.get('last', arguments.get('first'))
    if type(first) is not int or type(last) is not int or not 1 <= first <= last <= count:
        raise ToolError(f'单元范围无效：first、last 须是 1—{count} 之间的整数，且 first ≤ last。')
    return first, last


def _text(arguments, key, label, limit, required=True):
    value = arguments.get(key, '')
    if not isinstance(value, str) or (required and not value.strip()):
        raise ToolError(f'请填写{label}。')
    value = value.strip()
    if len(value) > limit:
        raise ToolError(f'{label}不能超过 {limit} 个字。')
    return value


class Draft:
    """The draft's points while the agent works on them, and the record of what it did."""

    def __init__(self, units, items, runs):
        self.units, self.items, self.runs = units, [dict(item) for item in items], runs
        self.unit = '页' if units and units[0][0].endswith('页') else '段'
        self.open = {n for run in runs for n in range(run['units'][0], run['units'][1] + 1)}
        self.actions, self.warned = [], False

    def where(self, first, last):
        return f'第 {first} {self.unit}' if first == last else f'第 {first}—{last} {self.unit}'

    def owner(self, n, but=None):
        return next((item for item in self.items if item is not but and item['units'][0] <= n <= item['units'][1]), None)

    def brief(self, item):
        return {'name': item['name'], 'units': item['units'], 'summary': item.get('summary', '')[:60]}

    def neighbours(self, first, last):
        """The points ending last before first and starting first after last (the items themselves)."""
        before = [item for item in self.items if item['units'][1] < first]
        after = [item for item in self.items if item['units'][0] > last]
        return (max(before, key=lambda item: item['units'][1]) if before else None,
                min(after, key=lambda item: item['units'][0]) if after else None)

    def settle(self, first, last):
        self.open -= set(range(first, last + 1))

    def unsettled(self):
        left, runs = sorted(self.open), []
        for n in left:
            if runs and runs[-1][1] == n - 1:
                runs[-1][1] = n
            else:
                runs.append([n, n])
        return runs

    def free(self, first, last, but=None):
        """Refuse a range that reaches into the pages of another point."""
        for n in range(first, last + 1):
            other = self.owner(n, but)
            if other is not None:
                raise ToolError(f'{self.where(n, n)}已属于知识点「{other["name"]}」（{self.where(*other["units"])}）；'
                                '范围只能落在没有知识点的页上。',
                                shown=f'{self.where(n, n)}已经属于「{other["name"]}」，没有执行。')

    def touches_gap(self, first, last):
        if not any(run['units'][0] <= last and first <= run['units'][1] for run in self.runs):
            raise ToolError('这个范围不在待检查的空缺页里，请只处理给出的空缺。')

    # Tools.
    def read(self, arguments):
        first, last = _span(arguments, len(self.units))
        if last - first + 1 > READ_UNITS:
            raise ToolError(f'一次最多读 {READ_UNITS} 个单元，请缩小范围。')
        pages = []
        for n in range(first, last + 1):
            label, text = self.units[n - 1]
            owner = self.owner(n)
            pages.append({'n': n, 'label': label, 'point': owner['name'] if owner else None,
                          'text': text[:READ_CHARS] + ('…（后文略）' if len(text) > READ_CHARS else '')})
        return {'units': pages}

    def nearby(self, arguments):
        first, last = _span(arguments, len(self.units))
        found = [self.brief(item) for item in self.items
                 if item['units'][0] <= last + 3 and item['units'][1] >= first - 3]
        return {'points': found, 'note': '' if found else '这个范围附近没有知识点。'}

    def add(self, arguments):
        first, last = _span(arguments, len(self.units))
        name = _text(arguments, 'name', '知识点名称', 40)
        summary = _text(arguments, 'summary', '一句话概括', 60)
        same = next((item for item in self.items if name_key(item['name']) == name_key(name)), None)
        if same is not None:
            raise ToolError(f'已有同名知识点「{same["name"]}」（{self.where(*same["units"])}）。同一个知识点请用 '
                            'extend_point 延伸它的范围；隔着别的知识点时，用 skip_pages 说明这几页是它的再次出现。',
                            shown=f'已经有「{same["name"]}」，没有重复新增。')
        self.touches_gap(first, last)
        self.free(first, last)
        before, after = self.neighbours(first, last)
        near = before or after
        item = dict(name=name, chapter=near['chapter'] if near else '', section=near['section'] if near else '',
                    units=[first, last], summary=summary, source='agent',
                    note=f'知识点补全 Agent 新增：{self.where(first, last)}没有被任何知识点覆盖。')
        self.items.append(item)
        self.items.sort(key=lambda entry: entry['units'][0])
        self.settle(first, last)
        self.actions.append(dict(kind='add', name=name, units=[first, last]))
        return {'added': self.brief(item)}

    def extend(self, arguments):
        first, last = _span(arguments, len(self.units))
        name = _text(arguments, 'name', '知识点名称', 40)
        item = next((entry for entry in self.items if name_key(entry['name']) == name_key(name)), None)
        if item is None:
            raise ToolError(f'没有名为「{name}」的知识点；请先用 list_points 查看附近的知识点名称。')
        self.touches_gap(first, last)
        old = list(item['units'])
        new = [min(old[0], first), max(old[1], last)]
        if new[0] < old[0]:
            self.free(new[0], old[0] - 1, but=item)
        if new[1] > old[1]:
            self.free(old[1] + 1, new[1], but=item)
        item['units'] = new
        if item.get('source') != 'agent':
            item['note'] = f'知识点补全 Agent 把范围从{self.where(*old)}延伸到{self.where(*new)}。'
        self.settle(*new)
        self.actions.append(dict(kind='extend', name=item['name'], units=new, before=old))
        return {'extended': self.brief(item), 'before': old}

    def skip(self, arguments):
        entries = arguments.get('pages')
        if not isinstance(entries, list) or not entries or not all(isinstance(entry, dict) for entry in entries):
            raise ToolError('请在 pages 里列出要跳过的范围，每项含 first、last、reason。')
        checked = []
        for entry in entries:
            first, last = _span(entry, len(self.units))
            self.touches_gap(first, last)
            checked.append((first, last, _text(entry, 'reason', '理由', REASON_LIMIT)))
        for first, last, reason in checked:
            self.settle(first, last)
            self.actions.append(dict(kind='skip', units=[first, last], reason=reason))
        return {'skipped': [[first, last] for first, last, _ in checked],
                'left': [self.where(*run) for run in self.unsettled()][:8]}

    def skipped(self, arguments):
        entries = [entry for entry in arguments.get('pages') or [] if isinstance(entry, dict)]
        return '；'.join(f'{self.where(entry.get("first", 0), entry.get("last", entry.get("first", 0)))}：'
                                f'{entry.get("reason", "")}' for entry in entries)

    def finish(self, arguments):
        note = _text(arguments, 'note', '说明', 200, required=False)
        left = self.unsettled()
        if left and not self.warned:
            self.warned = True
            pages = '、'.join(self.where(*run) for run in left[:8]) + ('等' if len(left) > 8 else '')
            raise ToolError(f'还有空缺没有处理：{pages}。请逐个处理；确实无法判断时，再次调用 finish 并在 note 里说明。',
                            shown=f'还有{pages}没有看，先不结束。')
        return {'note': note, 'left': left}

    def tools(self):
        span = {'first': {'type': 'integer', 'description': '起始单元编号 n'},
                'last': {'type': 'integer', 'description': '结束单元编号 n（含）'}}
        where = lambda a: self.where(a.get('first', 0), a.get('last', a.get('first', 0)))
        return [
            Tool('read_pages', '查看正文', f'读取资料第 first—last 个单元的正文（一次最多 {READ_UNITS} 个）。'
                 'point 是已经覆盖该单元的知识点名称，没有则为 null。',
                 {'type': 'object', 'properties': span, 'required': ['first', 'last']}, self.read,
                 summary=lambda a, r: f'读了{where(a)}'),
            Tool('list_points', '查看附近知识点', '列出与第 first—last 个单元重叠或相距 3 个单元以内的已识别知识点（名称、范围、概括）。',
                 {'type': 'object', 'properties': span, 'required': ['first', 'last']}, self.nearby,
                 summary=lambda a, r: f'{where(a)}附近有 {len(r["points"])} 个知识点'),
            Tool('add_point', '新增知识点', '空缺页讲的是一个独立的知识点时新增它。范围只能落在没有知识点的页上。',
                 {'type': 'object', 'properties': {
                     'name': {'type': 'string', 'description': '知识点名称，与已有知识点同一风格'},
                     **span, 'summary': {'type': 'string', 'description': '一句中文概括资料对它讲了什么，不超过 60 字'}},
                  'required': ['name', 'first', 'last', 'summary']}, self.add,
                 summary=lambda a, r: f'新增「{a.get("name")}」，{where(a)}'),
            Tool('extend_point', '延伸知识点范围', '空缺页接着讲相邻的已有知识点时，把它的范围延伸到这些页。'
                 '延伸后的范围不能包含其他知识点的页。',
                 {'type': 'object', 'properties': {'name': {'type': 'string', 'description': '已有知识点的名称（逐字）'}, **span},
                  'required': ['name', 'first', 'last']}, self.extend,
                 summary=lambda a, r: f'「{a.get("name")}」延伸到{self.where(*r["extended"]["units"])}'),
            Tool('skip_pages', '跳过', '这些页不讲新的知识点（标题页、导览、小结、习题列表、参考资料，或已有知识点在别处的再次出现）时，'
                 '说明理由并跳过。一次可以跳过多处，每处一项。',
                 {'type': 'object', 'properties': {'pages': {'type': 'array', 'minItems': 1, 'items': {
                     'type': 'object', 'properties': {**span, 'reason': {'type': 'string', 'description': f'不超过 {REASON_LIMIT} 字的理由'}},
                     'required': ['first', 'last', 'reason']}}}, 'required': ['pages']}, self.skip,
                 summary=lambda a, r: self.skipped(a)),
            Tool('finish', '结束补全', '所有空缺都处理完后调用，结束补漏。',
                 {'type': 'object', 'properties': {'note': {'type': 'string', 'description': '可选：给教师的一句说明'}}},
                 self.finish, final=True, summary=lambda a, r: a.get('note') or '补全完成'),
        ]


def gap_input(units, draft, runs):
    """What the agent is told about each gap: its neighbours and, per content page, the title and the
    start of the text, or the earlier page it repeats. Text stops at INPUT_CHARS; read_pages reads on."""
    pages = [n for run in runs for n in range(run['units'][0], run['units'][1] + 1) if len(units[n - 1][1].strip()) >= MIN_TEXT]
    same, budget, out = repeats(units, pages), INPUT_CHARS, []
    for run in runs:
        first, last = run['units']
        before, after = draft.neighbours(first, last)
        shown = []
        for n in range(first, last + 1):
            text = units[n - 1][1].strip()
            if len(text) < MIN_TEXT:
                continue
            page = {'n': n, 'title': title_of(text)}
            if n in same:
                owner = draft.owner(same[n])
                page.update(same_as=same[n], same_as_point=owner['name'] if owner else None)
            elif budget > 0:
                cut = text[:min(PAGE_CHARS, budget)]
                page['text'] = cut + ('…（后文略）' if len(cut) < len(text) else '')
                budget -= len(cut)
            shown.append(page)
        out.append(dict(units=[first, last], before=before and draft.brief(before), after=after and draft.brief(after),
                        pages=shown))
    return out


def check(units, items, toc, title, *, call_model, gate, model, ready, clock=time.monotonic):
    """Run the agent over one recognized draft. units: [(label, text)]; items: the draft's points.
    ready() -> (on, reason), asked only when there is something to check. Returns (items, record):
    the points (changed only by the agent's tool calls) and what the draft keeps about the check."""
    runs = gaps(units, items, toc)
    base = dict(version=VERSION, gaps=[run['units'] for run in runs], actions=[])
    if not runs:
        return items, dict(base, status='clean', note='没有未被知识点覆盖的正文页。')
    runs, base['actions'] = settle_repeats(units, runs)
    if not runs:
        return items, dict(base, status='finished', note='', left=[])
    on, reason = ready()
    if not on:
        return items, dict(base, status='skipped', note=reason, left=[run['units'] for run in runs])
    shown = sorted(sorted(runs, key=lambda run: -run['chars'])[:MAX_GAPS], key=lambda run: run['units'][0])
    draft = Draft(units, items, shown)
    user = json.dumps(dict(material=title, unit=draft.unit, units_total=len(units), points_total=len(items),
                           gaps=gap_input(units, draft, shown)), ensure_ascii=False)
    system = (PROMPTS / f'{PROMPT}.md').read_text(encoding='utf-8').strip()
    outcome = run_agent(call_model=call_model, gate=gate, model=model, system=system, user=user,
                        tools=draft.tools(), version=VERSION, limits=limits(len(shown)), clock=clock)
    left = draft.unsettled()
    note = outcome.note
    if len(runs) > len(shown):
        note = '；'.join(filter(None, [note, f'另有 {len(runs) - len(shown)} 处较短的空缺没有交给 Agent']))
    if outcome.finished and outcome.result.get('note'):
        note = '；'.join(filter(None, [outcome.result['note'], note]))
    return draft.items, dict(base, status=outcome.status, note=note, actions=base['actions'] + draft.actions,
                             left=left, record=outcome.record())
