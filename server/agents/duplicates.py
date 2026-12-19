"""知识点去重 Agent: after a batch of points is confirmed into a course library, find the new points that
mean the same as another point under a different name — 「因特网校验和」 in the transport chapter and
「检验和（Internet Checksum）」 in the link-layer chapter.

Same names never get this far: confirmation files a point under the library point of the same name.
The agent only flags pairs, each with a reason; nothing is merged until the teacher ticks it. A pair
of names the teacher once said differ is not offered again. Where the agent is switched off or the
model does not call tools, the program's own guesses by name are listed instead, unticked.
"""
import json
import re
import time
import unicodedata

from agents.loop import Limits, Tool, ToolError, run_agent
from course.classes import name_key
from paths import PROMPTS

VERSION = 'knowledge-duplicate-agent-v1'
PROMPT = 'agent-knowledge-duplicates-v1'
LIMITS = Limits(steps=10, tokens=150000, seconds=300)
MAX_OTHERS = 600       # library points shown to the agent besides the new batch
SUMMARY_CHARS = 60
READ_POINTS = 6        # points one read returns
READ_CHARS = 600       # characters of each source passage one read returns
REASON_LIMIT = 80
MAX_GUESSES = 30       # pairs the program lists on its own
# Words that say what kind of thing a point is, not which one: two names sharing only these are not alike.
GENERIC = {'协议', '概述', '原理', '机制', '方法', '分析', '基本', '概念', '简介', '介绍', '定义', '应用', '结构',
           '算法', '过程', '特点', '比较', '总结', '示例', '实例', '问题', 'tcp', 'udp', 'ip', 'the', 'and', 'of'}


def pair_key(a, b):
    """The same two names in either order, as confirm compares names."""
    return tuple(sorted((name_key(a), name_key(b))))


def _terms(name):
    text = unicodedata.normalize('NFKC', name).lower()
    words = set(re.findall(r'[a-z][a-z0-9]+', text))
    grams = set()
    for run in re.findall(r'[一-鿿]+', text):
        grams |= {run[i:i + 2] for i in range(len(run) - 1)} if len(run) > 1 else {run}
    return (words | grams) - GENERIC


def _gloss(name):
    """The words in brackets, often the English term: 「检验和（Internet Checksum）」 -> 'internet checksum'."""
    found = re.findall(r'[（(]([^（）()]+)[）)]', unicodedata.normalize('NFKC', name))
    return {' '.join(g.lower().split()) for g in found if len(g.strip()) >= 4}


def _numbers(name):
    return set(re.findall(r'\d+(?:\.\d+)*', unicodedata.normalize('NFKC', name)))


def likeness(a, b):
    """0—1: how alike two point names look. Names carrying different numbers are different versions or
    sections (「HTTP/1.1」 and 「HTTP/2」, 「IPv4数据报」 and 「IPv6数据报」). The same bracketed term counts as the
    same name; a shared English word of five letters or more counts for 0.6; otherwise the overlap of
    words and character pairs, generic words left out."""
    numbers = _numbers(a), _numbers(b)
    if all(numbers) and numbers[0] != numbers[1]:
        return 0.0
    if _gloss(a) & _gloss(b):
        return 1.0
    ta, tb = _terms(a), _terms(b)
    if not ta or not tb:
        return 0.0
    score = 2 * len(ta & tb) / (len(ta) + len(tb))
    if any(len(t) >= 5 and t.isascii() for t in ta & tb):
        score = max(score, 0.6)
    return score


def guesses(new, others, dismissed=frozenset(), threshold=0.6):
    """The program's own candidates: for each new point, the other point whose name is most alike, when
    alike enough. new, others: [{'id', 'name', ...}]; a new point is also compared with the new points
    before it. Returns [{'point_id', 'other_id', 'reason'}], at most MAX_GUESSES."""
    found = []
    for index, point in enumerate(new):
        best, score = None, threshold
        for other in [*others, *new[:index]]:
            if pair_key(point['name'], other['name']) in dismissed:
                continue
            value = likeness(point['name'], other['name'])
            if value >= score:
                best, score = other, value
        if best is not None:
            found.append(dict(point_id=point['id'], other_id=best['id'], reason='名称相近'))
    return found[:MAX_GUESSES]


def _brief(point):
    return {'id': point['id'], 'name': point['name'], 'chapter': point.get('chapter', ''),
            'summary': (point.get('summary') or '')[:SUMMARY_CHARS]}


class Review:
    """The pairs the agent flags while it works."""

    def __init__(self, new, others, dismissed, read):
        self.new = {p['id']: p for p in new}
        self.all = {**{p['id']: p for p in others}, **self.new}
        self.dismissed, self.read_sources = dismissed, read
        self.flags = {}

    def read(self, arguments):
        ids = arguments.get('ids')
        if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
            raise ToolError('请在 ids 里给出要查看的知识点编号（整数）。')
        if len(ids) > READ_POINTS:
            raise ToolError(f'一次最多查看 {READ_POINTS} 个知识点。')
        unknown = [i for i in ids if i not in self.all]
        if unknown:
            raise ToolError(f'没有编号为 {"、".join(map(str, unknown))} 的知识点。')
        sources = self.read_sources(ids)
        return {'points': [{**_brief(self.all[i]), 'sources': [
            {'section': s['section'], 'text': s['content'][:READ_CHARS] + ('…（后文略）' if len(s['content']) > READ_CHARS else '')}
            for s in sources.get(i, [])[:2]]} for i in ids]}

    def flag(self, arguments):
        entries = arguments.get('pairs')
        if not isinstance(entries, list) or not entries or not all(isinstance(e, dict) for e in entries):
            raise ToolError('请在 pairs 里列出疑似重复的知识点，每项含 point_id、other_id、reason。')
        checked, seen = [], set(self.flags)
        for entry in entries:
            point, other = entry.get('point_id'), entry.get('other_id')
            if type(point) is not int or point not in self.new:
                raise ToolError(f'point_id {point} 不是这次新加入的知识点；point_id 填新加入的，other_id 填它可能重复的那条。')
            if type(other) is not int or other not in self.all or other == point:
                raise ToolError(f'other_id {other} 不是知识点库里的另一个知识点。')
            if point in seen:
                raise ToolError(f'「{self.all[point]["name"]}」已经标过了；每个新知识点只标一条最相近的。')
            if self.flags.get(other, (None,))[0] == point:
                raise ToolError(f'「{self.all[point]["name"]}」和「{self.all[other]["name"]}」已经作为一组标过了。')
            if pair_key(self.all[point]['name'], self.all[other]['name']) in self.dismissed:
                raise ToolError(f'教师已确认「{self.all[point]["name"]}」和「{self.all[other]["name"]}」不是重复，不要再标。',
                                shown=f'「{self.all[point]["name"]}」和「{self.all[other]["name"]}」你已确认不是重复，没有再标。')
            reason = entry.get('reason')
            if not isinstance(reason, str) or not reason.strip() or len(reason.strip()) > REASON_LIMIT:
                raise ToolError(f'请为每一组写明理由（不超过 {REASON_LIMIT} 字）。')
            checked.append((point, other, reason.strip()))
            seen.add(point)
        for point, other, reason in checked:
            self.flags[point] = (other, reason)
        return {'flagged': [[point, other] for point, other, _ in checked], 'total': len(self.flags)}

    def flagged(self, arguments):
        names = []
        for entry in arguments.get('pairs') or []:
            if isinstance(entry, dict):
                a, b = self.all.get(entry.get('point_id')), self.all.get(entry.get('other_id'))
                names.append(f'「{a["name"] if a else "?"}」与「{b["name"] if b else "?"}」')
        return '标出疑似重复：' + '；'.join(names)

    def finish(self, arguments):
        note = arguments.get('note', '')
        if not isinstance(note, str) or len(note.strip()) > 200:
            raise ToolError('说明不能超过 200 个字。')
        return {'note': note.strip(), 'flagged': len(self.flags)}

    def pairs(self):
        return [dict(point_id=point, other_id=other, reason=reason) for point, (other, reason) in self.flags.items()]

    def tools(self):
        return [
            Tool('read_points', '查看知识点资料', f'查看知识点对应的资料原文（每个知识点最多 2 段，每段开头 {READ_CHARS} 字），'
                 f'一次最多 {READ_POINTS} 个。名称和概括看不出是不是同一个知识点时用。',
                 {'type': 'object', 'properties': {'ids': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 1}},
                  'required': ['ids']}, self.read,
                 summary=lambda a, r: '查看了' + '、'.join(f'「{p["name"]}」' for p in r['points'])),
            Tool('flag_duplicates', '标出疑似重复', '标出与知识点库中另一条讲同一个知识点的新知识点。一次可以标多组；'
                 '每个新知识点只标一条最相近的。',
                 {'type': 'object', 'properties': {'pairs': {'type': 'array', 'minItems': 1, 'items': {
                     'type': 'object', 'properties': {
                         'point_id': {'type': 'integer', 'description': '新加入的知识点编号（new 里的 id）'},
                         'other_id': {'type': 'integer', 'description': '它可能重复的那条（library 或 new 里的 id）'},
                         'reason': {'type': 'string', 'description': f'不超过 {REASON_LIMIT} 字：为什么是同一个知识点（写名称，不写编号）'}},
                     'required': ['point_id', 'other_id', 'reason']}}}, 'required': ['pairs']}, self.flag,
                 summary=lambda a, r: self.flagged(a)),
            Tool('finish', '完成去重检查', '所有新知识点都看过后调用，结束查重。',
                 {'type': 'object', 'properties': {'note': {'type': 'string', 'description': '可选：给教师的一句说明'}}},
                 self.finish, final=True, summary=lambda a, r: a.get('note') or f'去重检查完成，标出 {r["flagged"]} 组'),
        ]


def check(new, others, dismissed, read, course, *, call_model, gate, model, ready, clock=time.monotonic):
    """Look for repeats of the new points. new, others: [{'id', 'name', 'chapter', 'summary'}];
    dismissed: pair_key()s the teacher said differ; read(ids) -> {id: [{'section', 'content'}]}.
    ready() -> (on, reason), asked only when there is something to compare. Returns (pairs, record):
    pairs [{'point_id', 'other_id', 'reason', 'suggested'}], record what the check keeps about itself."""
    base = dict(version=VERSION, points=len(new))
    if not new or len(new) + len(others) < 2:
        return [], dict(base, status='clean', note='没有可以比较的知识点。')
    on, reason = ready()
    if on:
        review = Review(new, others, dismissed, read)
        shown = others[:MAX_OTHERS]
        user = json.dumps(dict(course=course, new=[_brief(p) for p in new], library=[_brief(p) for p in shown],
                               library_total=len(others)), ensure_ascii=False)
        system = (PROMPTS / f'{PROMPT}.md').read_text(encoding='utf-8').strip()
        outcome = run_agent(call_model=call_model, gate=gate, model=model, system=system, user=user,
                            tools=review.tools(), version=VERSION, limits=LIMITS, clock=clock)
        pairs = [dict(p, suggested=True) for p in review.pairs()]
        note = outcome.result.get('note', '') if outcome.finished else outcome.note
        record = dict(base, status=outcome.status, note=note, record=outcome.record())
        if outcome.finished or pairs:
            return pairs, record
        reason = f'知识点去重 Agent 没有完成（{outcome.note}）。'
    found = guesses(new, others, dismissed)
    note = reason + ('' if found else '按名称也没有找到相近的知识点。')   # the dialog says the guesses come unticked
    return [dict(p, suggested=False) for p in found], dict(base, status='skipped', note=note, guesses=len(found),
                                                             **({'record': record['record']} if on else {}))
