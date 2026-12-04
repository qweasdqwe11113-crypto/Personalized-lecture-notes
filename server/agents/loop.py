"""The agent loop the grading, learner-retrieval and quiz-check agents share.

The program keeps the outer order of the teaching loop. Inside one of its steps an agent lets the model
choose which of a few tools to call next, reads what the tool returns, and goes on until it calls a
finishing tool or a limit is reached. Three rules hold for every agent:

- Each step's request is serialized once and its SHA-256 recorded before the same bytes are sent, like
  every other model request in this program; the bodies are returned so the host can keep them.
- The tools are the program's own functions. None writes a profile or changes saved work: an agent's
  outcome is a draft the host checks and a teacher confirms.
- The concurrency gate is taken for each model call, not for the whole loop, so lectures and other
  jobs keep their turn while an agent is reading tool results.
"""
from dataclasses import dataclass, field
from hashlib import sha256
import json
import logging
import time
from typing import Any, Callable, Optional

from lecture.prompts import PreparedRequest
from llm.qwen import ModelError

log = logging.getLogger(__name__)

RESULT_LIMIT = 6000    # characters of one tool result the model reads back
SUMMARY_LIMIT = 300    # characters of one step kept for the page
ARGUMENT_LIMIT = 600
NUDGE = '请调用一个工具继续；完成时调用 {final}。不要只回复文字。'
LAST_STEP = '只剩最后一步：请现在调用 {final} 结束，不要再调用别的工具。'


# The trace is read by the teacher, so a call that did not run says so in plain words there; the message
# the model gets back (written for the model, naming fields and tools) stays out of the page.
NOT_RUN = {'ended': '已经结束，这一步没有执行。', 'not_offered': '步数用完了，这一步没有执行。',
           'unknown_tool': '调用了不存在的工具，没有执行。', 'invalid_arguments': '参数格式不对，没有执行。',
           'refused': '没有通过程序检查，没有执行。', 'tool_failed': '程序出错，这一步没有执行。'}


class ToolError(ValueError):
    """A tool refused its arguments; the message goes back to the model, which may try again.
    shown: what the trace on the page says instead, when the teacher should know why; else NOT_RUN['refused'].
    The message itself is kept in the trace entry as `detail`, which the page does not show."""

    def __init__(self, message, shown=''):
        super().__init__(message)
        self.shown = shown


@dataclass(frozen=True)
class Tool:
    name: str
    label: str                      # Chinese name shown in the trace on the page
    description: str
    parameters: dict                # JSON Schema of the arguments
    run: Callable[[dict], Any]      # the program's function; returns something JSON can hold
    final: bool = False             # a successful call ends the loop, and its return value is the outcome
    summary: Optional[Callable[[dict, Any], str]] = None   # one line for the page from (arguments, result)

    def spec(self):
        return {'type': 'function', 'function': {'name': self.name, 'description': self.description,
                                                 'parameters': self.parameters}}


@dataclass(frozen=True)
class Limits:
    steps: int = 6          # model calls
    tokens: int = 60000     # total tokens over all calls
    seconds: float = 240


@dataclass
class Outcome:
    """status: finished (a final tool succeeded), limit, stalled (the same call twice in a row),
    no_tool (the model kept answering in words), error (a model call failed)."""
    status: str
    result: Any = None
    final_tool: Optional[str] = None
    trace: list = field(default_factory=list)
    requests: list = field(default_factory=list)   # [{'sha256', 'body'}] in the order sent
    usage: dict = field(default_factory=dict)
    note: str = ''

    @property
    def finished(self):
        return self.status == 'finished'

    def record(self):
        """What a host stores beside its own record: everything but the request bodies."""
        return dict(status=self.status, final_tool=self.final_tool, note=self.note, usage=self.usage,
                    trace=self.trace, request_sha256=[r['sha256'] for r in self.requests])


def _clip(text, limit):
    return text if len(text) <= limit else text[:limit - 1] + '…'


def _duration(seconds):
    return f'{int(seconds // 60)} 分钟' if seconds >= 60 and seconds % 60 == 0 else f'{int(seconds)} 秒'


def _amount(n):
    return f'{n / 10000:g} 万' if n >= 10000 else str(n)


def _dump(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)


def _add_usage(total, usage):
    for key in ('prompt_tokens', 'completion_tokens', 'total_tokens'):
        if isinstance(usage.get(key), int):
            total[key] = total.get(key, 0) + usage[key]


def run_agent(*, call_model, gate, model, system, user, tools, version, limits=Limits(),
              temperature=0, max_tokens=4000, scrub=None, clock=time.monotonic):
    """Run one agent to its end and return an Outcome; never raises for what the model or a tool does.

    call_model(prepared, on_attempt) -> ModelResult, as every caller in this program uses it.
    gate: the shared model gate (a context manager). version: prompt version recorded with each request.
    scrub(text) -> text: applied to every tool result before the model reads it (for example the
    no-names rule), so a tool cannot leak what the first message left out.
    """
    by_name = {tool.name: tool for tool in tools}
    finals = '、'.join(tool.name for tool in tools if tool.final) or '结束工具'
    messages = [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}]
    outcome = Outcome('limit')
    started, last_call, nudged = clock(), None, False

    def stop(status, note=''):
        outcome.status, outcome.note = status, note
        return outcome

    last, step = limits.steps, 0
    while step < last:
        step += 1
        if clock() - started > limits.seconds:
            return stop('limit', f'用时超过 {_duration(limits.seconds)}')
        if outcome.usage.get('total_tokens', 0) >= limits.tokens:
            return stop('limit', f'用量超过 {_amount(limits.tokens)} tokens')
        offered = tools
        if step >= limits.steps > 1 and messages[-1]['role'] == 'tool':
            # Without this a model that keeps searching never learns it is out of steps; and told alone it
            # may search once more anyway, so the last step offers only the tools that end the run.
            messages.append({'role': 'user', 'content': LAST_STEP.format(final=finals)})
            offered = [tool for tool in tools if tool.final] or tools
        body = json.dumps(dict(model=model, temperature=temperature, max_tokens=max_tokens,
                               chat_template_kwargs={'enable_thinking': False}, messages=messages,
                               tools=[tool.spec() for tool in offered], tool_choice='auto'),
                          ensure_ascii=False, separators=(',', ':'))
        digest = sha256(body.encode('utf-8')).hexdigest()
        outcome.requests.append({'sha256': digest, 'body': body})
        began = clock()
        try:
            with gate:
                reply = call_model(PreparedRequest(body, digest, version, version), lambda: None)
        except ModelError as exc:
            outcome.trace.append(dict(step=step, request_sha256=digest, tool=None, label='模型调用',
                                      summary=_clip(str(exc), SUMMARY_LIMIT), error=exc.code,
                                      ms=int((clock() - began) * 1000)))
            return stop('error', str(exc))
        _add_usage(outcome.usage, reply.usage or {})
        tokens, ms = (reply.usage or {}).get('total_tokens'), int((clock() - began) * 1000)

        if not reply.tool_calls:
            outcome.trace.append(dict(step=step, request_sha256=digest, tool=None, label='模型回复',
                                      summary=_clip(reply.content or '（空）', SUMMARY_LIMIT), tokens=tokens, ms=ms))
            if nudged:
                return stop('no_tool', '模型没有调用工具')
            nudged = True
            messages.append({'role': 'assistant', 'content': reply.content or ''})
            messages.append({'role': 'user', 'content': NUDGE.format(final=finals)})
            continue

        messages.append({'role': 'assistant', 'content': reply.content or '', 'tool_calls': reply.tool_calls})
        ended = False
        for call in reply.tool_calls:
            name, raw = call['function']['name'], call['function']['arguments']
            entry = dict(step=step, request_sha256=digest, tool=name, tokens=tokens, ms=ms)
            tokens = None   # one model call's tokens are counted once, on its first tool
            tool = by_name.get(name)
            if ended:
                result = {'error': '已经结束，这个调用没有执行。'}
                entry['summary'] = NOT_RUN['ended']
            elif tool is not None and tool not in offered:
                # The model called a tool it saw earlier but was not offered now: not run, and one more step
                # (once per run) to call a finishing tool instead.
                result = {'error': LAST_STEP.format(final=finals)}
                entry.update(label=tool.label, error='not_offered', summary=NOT_RUN['not_offered'])
                if last == limits.steps:
                    last += 1
            elif tool is None:
                result = {'error': f'没有名为 {name} 的工具。'}
                entry.update(label=name, error='unknown_tool', summary=NOT_RUN['unknown_tool'])
            else:
                entry['label'] = tool.label
                try:
                    arguments = json.loads(raw or '{}')
                    if not isinstance(arguments, dict):
                        raise ValueError
                except ValueError:
                    arguments, result = None, {'error': '参数不是有效的 JSON 对象，请重新调用。'}
                    entry.update(error='invalid_arguments', summary=NOT_RUN['invalid_arguments'])
                if arguments is not None:
                    entry['arguments'] = _clip(_dump(arguments), ARGUMENT_LIMIT)
                    same = (name, json.dumps(arguments, sort_keys=True, ensure_ascii=False))
                    if same == last_call and not tool.final:
                        outcome.trace.append({**entry, 'summary': '和上一步完全相同，已停止。', 'error': 'stalled'})
                        return stop('stalled', f'连续两次「{tool.label}」完全相同')
                    last_call = same
                    try:
                        result = tool.run(arguments)
                        if tool.final:
                            outcome.result, outcome.final_tool, ended = result, name, True
                    except ToolError as exc:
                        result = {'error': str(exc)}
                        entry.update(error='refused', detail=_clip(str(exc), SUMMARY_LIMIT),
                                     summary=_clip(exc.shown, SUMMARY_LIMIT) or NOT_RUN['refused'])
                    except Exception:
                        log.exception('Agent tool %s failed', name)
                        result = {'error': '工具执行失败，请换一种做法或结束。'}
                        entry.update(error='tool_failed', summary=NOT_RUN['tool_failed'])
                    if 'error' not in entry:
                        entry['summary'] = _clip(tool.summary(arguments, result) if tool.summary else _dump(result),
                                                 SUMMARY_LIMIT)
            entry.setdefault('label', name)
            entry.setdefault('summary', _clip(_dump(result.get('error', result)) if isinstance(result, dict)
                                              else _dump(result), SUMMARY_LIMIT))
            outcome.trace.append(entry)
            text = _clip(_dump(result), RESULT_LIMIT)
            messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': scrub(text) if scrub else text})
        if ended:
            return stop('finished')
    return stop('limit', f'用完了 {limits.steps} 步')
