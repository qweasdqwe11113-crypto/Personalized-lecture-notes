"""How long the ticked knowledge points take to teach, and which points to start a new lesson with.

A rough estimate for the teacher while choosing what to teach, not a timetable: each point gets the minutes
its lesson type needs, more when its name lists several aspects or the class has not mastered it, less when
it has; the opening, the summary and the worked examples and practice come on top. Examples and practice use
the per-item minimums of the lesson design, so the estimate and the written lesson agree on what fits."""
import math
import re

from lecture.design import MIN_MINUTES

FRAME = 5   # opening and summary
PER_POINT = {'new': 8, 'practice': 4, 'correction': 5, 'review': 3}
DETAIL = {'brief': 0.8, 'standard': 1.0, 'detailed': 1.25}
STATE = {'needs_support': 1.5, 'partial': 1.0, 'unknown': 1.0, 'mastered': 0.5}
SLACK = 3   # minutes over the period that still count as fitting


def aspects(name):
    """条件概率：方向、交集与正分母 lists three aspects; a name without a colon is one."""
    scope = re.search(r'[：:](.+)', name)
    if not scope:
        return 1
    return max(1, len([part for part in re.split(r'[、，,；;]|与|和|及', scope.group(1)) if part.strip()]))


def point_minutes(point, options):
    """Minutes for one point and the words that say why it gets more or less than usual."""
    count = min(aspects(point['name']), 4)
    weight = 1 + 0.25 * (count - 1)
    minutes = PER_POINT[options['lesson_type']] * DETAIL[options['detail']] * weight * STATE[point.get('state') or 'unknown']
    why = []
    if count > 1:
        why.append(f'含 {count} 个方面')
    if point.get('state') == 'needs_support':
        why.append('不少学生还没掌握')
    elif point.get('state') == 'mastered':
        why.append('多数学生已掌握，可以带过')
    return minutes, why


def estimate(points, options):
    """The minutes the points take, item by item, and the verdict against the period."""
    rows = []
    for point in points:
        minutes, why = point_minutes(point, options)
        rows.append({'id': point['id'], 'name': point['name'], 'minutes': round(minutes, 1), 'why': why})
    items = options['examples'] * MIN_MINUTES['example'] + options['exercises'] * MIN_MINUTES['practice']
    total = FRAME + items + sum(row['minutes'] for row in rows) if rows else 0
    duration = options['duration']
    rounded = 5 * max(1, math.floor(total / 5 + 0.5)) if total else 0
    if total <= duration + SLACK:
        rounded = min(rounded, duration)   # within the slack it fits, and says so without a larger number
    if not rows:
        verdict, note = 'empty', ''
    elif total <= duration + SLACK:
        verdict = 'room' if total < duration * 0.6 else 'fits'
        note = (f'预计约 {rounded} 分钟，{duration} 分钟的课时间宽裕，可以再加知识点或多练几道。' if verdict == 'room'
                else f'预计约 {rounded} 分钟，{duration} 分钟的课够用。')
    else:
        room = duration + SLACK - FRAME - items   # what one lesson leaves for the points themselves
        lessons = math.ceil((total - FRAME - items) / room) if room > 0 else 2
        verdict = 'tight' if total <= duration * 1.25 else 'over'
        note = (f'预计约 {rounded} 分钟，{duration} 分钟的课偏紧，可以少讲一两个知识点，或把「讲得多细」调成简明提纲。'
                if verdict == 'tight' else
                f'预计约 {rounded} 分钟，{duration} 分钟的课讲不完，建议分成 {max(2, lessons)} 节，或把课型改成复习。')
    return {'minutes': round(total), 'rounded': rounded, 'duration': duration, 'verdict': verdict, 'note': note, 'points': rows}


def recommend(library, options):
    """Points to start a new lesson with: the first chapter that still has points no lesson teaches, from
    its first such point on, as many as fit the period (at least one). Points already taught are left to
    the teacher; with none left, nothing is recommended."""
    fresh = [p for p in library if not p.get('lessons') and not p.get('archived')]
    if not fresh:
        return [], '知识点库里的知识点都已经备过课了，请按需要勾选。'
    chapter = fresh[0].get('chapter') or ''
    chosen = []
    for point in fresh:
        if (point.get('chapter') or '') != chapter:
            break
        if chosen and estimate(chosen + [point], options)['verdict'] in ('tight', 'over'):
            break
        chosen.append(point)
    where = f'「{chapter}」' if chapter else '知识点库'
    result = estimate(chosen, options)
    note = (f'已按 {options["duration"]} 分钟勾选了{where}里还没备过课的 {len(chosen)} 个知识点'
            f'（预计约 {result["rounded"]} 分钟），可以增减。')
    return [p['id'] for p in chosen], note
