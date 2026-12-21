"""Qwen transport. Credentials and raw service errors never enter saved traces."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
import http.client
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from llm.model_runtime import request_timeout


@dataclass
class ModelResult:
    content: str
    usage: dict = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    # The tools the model asked for, as chat/completions spells them: [{id, type, function: {name, arguments}}].
    # Only an agent step (server/agents) sends tools, so every other caller always sees [].
    tool_calls: list = field(default_factory=list)


def _tool_calls(message):
    """The well-formed tool calls of a reply message, or None when it has none; ValueError when malformed."""
    calls = message.get('tool_calls')
    if not calls:
        return None
    if not isinstance(calls, list):
        raise ValueError
    found = []
    for call in calls:
        function = call.get('function') if isinstance(call, dict) else None
        if (not isinstance(function, dict) or not isinstance(function.get('name'), str) or not function['name']
                or not isinstance(call.get('id'), str) or not call['id']):
            raise ValueError
        arguments = function.get('arguments')
        if arguments is None:
            arguments = '{}'
        elif isinstance(arguments, dict):   # a few local servers send the object itself
            arguments = json.dumps(arguments, ensure_ascii=False)
        elif not isinstance(arguments, str):
            raise ValueError
        found.append({'id': call['id'], 'type': 'function', 'function': {'name': function['name'], 'arguments': arguments}})
    return found


class ModelError(ValueError):
    def __init__(self, code, message, stage='model', partial=None, retryable=False):
        super().__init__(message)
        self.code = code
        self.stage = stage
        self.partial = partial or ModelResult('')
        self.retryable = retryable   # nothing of the reply arrived, and the service may answer if asked again


RETRY_STATUS = {429, 500, 502, 503, 504}
RETRY_WAITS = (5, 20, 40)   # seconds before the 1st, 2nd and 3rd retry when the service names no time
RETRY_AFTER_LIMIT = 60


def model_retries():
    """How many times a request that got no reply at all is sent again (MODEL_RETRIES, 0–3, default 2)."""
    try:
        return max(0, min(3, int(os.environ.get('MODEL_RETRIES', '2'))))
    except ValueError:
        return 2


def _retry_after(value):
    """Seconds from a Retry-After header (a number or an HTTP date), or None."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError, OverflowError):
        return None


def config_flags():
    try:
        parsed = urlsplit(os.environ.get('QWEN_BASE_URL', ''))
        valid = (parsed.scheme in ('http', 'https') and bool(parsed.hostname)
                 and not any([parsed.username, parsed.password, parsed.query, parsed.fragment]))
    except ValueError:
        valid = False
    return {'key_present': bool(os.environ.get('QWEN_API_KEY')),
            'endpoint_format_ok': bool(valid), 'model_present': bool(os.environ.get('QWEN_MODEL', 'qwen3.8-27b').strip())}


def clean_content(content):
    if not isinstance(content, str):
        return ''
    content = re.sub(r'<think>.*?</think>', '', content, flags=re.S | re.I).strip()
    # An unfinished reasoning block is not a lecture or a reviewable partial draft.
    return '' if re.search(r'</?think>', content, re.I) else content


_STREAM = threading.local()
_STOP = threading.local()


class StopSignal:
    """Interrupt established model connections and prevent further sends for one job."""

    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.sockets = set()

    def check(self):
        if self.event.is_set():
            raise ModelError('cancelled', '已停止生成，未保存讲义。', 'queue')

    def cancel(self):
        with self.lock:
            self.event.set()
            for connection in self.sockets:
                try:
                    socket.socket.shutdown(connection, socket.SHUT_RDWR)
                except OSError:
                    pass  # The response may have closed its socket already.
                # HTTPResponse keeps a file reference to the socket. Close the handle so
                # Windows wakes a blocked read even while that reference is alive.
                handle = socket.socket.detach(connection)
                if handle != -1:
                    socket.close(handle)


@contextmanager
def stop_with(signal):
    previous = getattr(_STOP, 'signal', None)
    _STOP.signal = signal
    try:
        signal.check()
        yield
    finally:
        _STOP.signal = previous
        signal.check()


@contextmanager
def _open_until_stopped(req, signal):
    connected = []

    class InterruptibleConnection:
        def connect(self):
            signal.check()
            super().connect()
            with signal.lock:
                signal.check()
                connected.append(self.sock)
                signal.sockets.add(self.sock)

    class HTTPConnection(InterruptibleConnection, http.client.HTTPConnection):
        pass

    class HTTPSConnection(InterruptibleConnection, http.client.HTTPSConnection):
        pass

    class HTTPHandler(urllib.request.HTTPHandler):
        def http_open(self, request):
            return self.do_open(HTTPConnection, request)

    class HTTPSHandler(urllib.request.HTTPSHandler):
        def https_open(self, request):
            return self.do_open(HTTPSConnection, request, context=self._context)

    opener = urllib.request.build_opener(HTTPHandler(), HTTPSHandler())
    try:
        with opener.open(req, timeout=request_timeout()) as response:
            signal.check()
            yield response
    finally:
        with signal.lock:
            signal.sockets.difference_update(connected)


@contextmanager
def stream_to(callback):
    """Deliver streamed text pieces of calls made by this thread to callback(piece).

    A thread-local listener keeps call_qwen's two-argument signature, so every caller
    and test double that knows nothing about streaming keeps working unchanged.
    """
    previous = getattr(_STREAM, 'callback', None)
    _STREAM.callback = callback
    try:
        yield
    finally:
        _STREAM.callback = previous


def stream_listener():
    """The current thread's listener, for test doubles that imitate a streaming service."""
    return getattr(_STREAM, 'callback', None)


def visible_text(text):
    """What may be shown while output is still arriving: reasoning blocks never are."""
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.S | re.I)
    start = re.search(r'<think>', text, re.I)
    return (text[:start.start()] if start else text).lstrip()


def _read_stream(response):
    """Collect an OpenAI-style SSE stream into the same shape a plain reply has."""
    parts, usage, model, finish = [], None, None, None
    callback = getattr(_STREAM, 'callback', None)
    deadline = time.monotonic() + request_timeout()

    def partial():
        return ModelResult(clean_content(''.join(parts)), usage if isinstance(usage, dict) else {},
                           {'finish_reason': finish} if isinstance(finish, str) else {})
    try:
        for raw in response:
            if time.monotonic() > deadline:
                raise ModelError('timeout', '模型请求超时，请稍后重试。', partial=partial())
            line = raw.decode('utf-8').strip()
            if not line.startswith('data:'):
                continue
            data = line[5:].strip()
            if data == '[DONE]':
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                raise ModelError('invalid_json', '模型服务返回的内容无法读取，请稍后重试；如持续出现，请检查服务地址。', partial=partial()) from None
            if not isinstance(chunk, dict):
                continue
            if chunk.get('error'):
                raise ModelError('stream_error', '模型服务在输出过程中报告错误，请稍后重试。', partial=partial())
            if isinstance(chunk.get('usage'), dict):
                usage = chunk['usage']
            if isinstance(chunk.get('model'), str):
                model = chunk['model']
            for choice in chunk.get('choices') or []:
                if not isinstance(choice, dict):
                    continue
                piece = (choice.get('delta') or {}).get('content')
                if isinstance(piece, str) and piece:
                    parts.append(piece)
                    if callback:
                        callback(piece)
                if isinstance(choice.get('finish_reason'), str):
                    finish = choice['finish_reason']
    except (UnicodeDecodeError, AttributeError, TypeError):
        raise ModelError('invalid_protocol', '模型返回的格式不符合要求，请确认使用 OpenAI 兼容接口。', partial=partial()) from None
    except TimeoutError:
        raise ModelError('timeout', '模型请求超时，请稍后重试。', partial=partial()) from None
    except OSError:
        raise ModelError('connection_error', '模型连接中断，请稍后重试。', partial=partial()) from None
    return {'choices': [{'message': {'content': ''.join(parts)}, 'finish_reason': finish}],
            'usage': usage, 'model': model}


def call_qwen(prepared, on_attempt):
    signal = getattr(_STOP, 'signal', None)
    key = os.environ.get('QWEN_API_KEY', '')
    base = os.environ.get('QWEN_BASE_URL', '').rstrip('/')
    try:
        parsed = urlsplit(base)
        if (parsed.scheme not in ('http', 'https') or not parsed.hostname or
                parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError
        url = base + '/chat/completions'
        headers = {'Content-Type': 'application/json'}
        if key:
            headers['Authorization'] = 'Bearer ' + key
        req = urllib.request.Request(url, data=prepared.body.encode('utf-8'), headers=headers)
    except ValueError:
        raise ModelError('invalid_endpoint', '服务地址格式不正确，请在「设置 → 语言模型」检查服务地址。', 'configuration') from None
    on_attempt()  # Commit the attempt before network I/O; never recompute the body.
    # A rate limit, a busy service or a dropped connection before any of the reply arrived is waited out and the
    # same bytes are sent again; a timeout is not (the service may still be working), nor is a reply cut short.
    retries = model_retries()
    for attempt in range(retries + 1):
        try:
            if signal:
                signal.check()
            result = _exchange(req)
            break
        except ModelError as exc:
            if signal:
                signal.check()
            if not exc.retryable or attempt == retries:
                raise
            hinted = exc.partial.metadata.get('retry_after')
            wait = min(hinted, RETRY_AFTER_LIMIT) if hinted is not None else RETRY_WAITS[attempt]
            if signal:
                signal.event.wait(wait)
            else:
                time.sleep(wait)
    output = _reply(result)
    if attempt:
        output.metadata['transport_retries'] = attempt
    return output


def _exchange(req):
    """One send of the request: the decoded reply, or a ModelError that says whether sending again may help."""
    try:
        signal = getattr(_STOP, 'signal', None)
        connection = _open_until_stopped(req, signal) if signal else urllib.request.urlopen(req, timeout=request_timeout())
        with connection as response:
            # The frozen body decides the transport; old saved requests stay non-streaming.
            headers = getattr(response, 'headers', None)
            if 'text/event-stream' in ((headers.get('Content-Type') if headers else '') or ''):
                return _read_stream(response)   # its errors are never retried: text may already be on the page
            return json.load(response)
    except ModelError:
        raise
    except urllib.error.HTTPError as exc:
        code = exc.code
        wait = _retry_after(exc.headers.get('Retry-After') if exc.headers else None)
        exc.close()
        metadata = {'http_status': code, **({'retry_after': wait} if wait is not None else {})}
        raise ModelError('http_error', f'模型服务返回 HTTP {code}，请检查服务配置或稍后重试。',
                         partial=ModelResult('', metadata=metadata), retryable=code in RETRY_STATUS) from None
    except urllib.error.URLError as exc:
        timeout = isinstance(exc.reason, TimeoutError)
        raise ModelError('timeout' if timeout else 'unreachable',
                         '模型请求超时，请稍后重试。' if timeout else '无法连接模型服务，请检查网络，并在「设置 → 语言模型」确认服务地址。',
                         retryable=not timeout) from None
    except TimeoutError:
        raise ModelError('timeout', '模型请求超时，请稍后重试。') from None
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ModelError('invalid_json', '模型服务返回的内容无法读取，请稍后重试；如持续出现，请检查服务地址。') from None
    except OSError:
        raise ModelError('connection_error', '模型连接中断，请稍后重试。', retryable=True) from None


def _reply(result):
    """A decoded chat/completions reply as a ModelResult, or the ModelError it amounts to."""
    try:
        choice = result['choices'][0]
        raw_content = choice['message'].get('content')
        usage = result.get('usage')
        metadata = {k: v for k, v in {
            'response_model': result.get('model'), 'finish_reason': choice.get('finish_reason')
        }.items() if isinstance(v, str)}
        output = ModelResult(clean_content(raw_content), usage if isinstance(usage, dict) else {}, metadata)
        try:
            calls = _tool_calls(choice['message'])
        except ValueError:
            raise ModelError('invalid_protocol', '模型返回的工具调用格式不符合要求。', 'output', output) from None
        if calls is not None:
            # An agent step: the reply is the tools to run, and its text (often empty) is only a remark.
            output.tool_calls = calls
            if choice.get('finish_reason') == 'length':
                raise ModelError('truncated', '模型输出达到长度上限，这一步的工具调用不完整。', 'output', output)
            return output
        if choice.get('finish_reason') == 'length':
            raise ModelError('truncated', '模型输出达到长度上限，未保存为完整讲义，请缩短教学目标后重试。',
                             'output', output)
        if not isinstance(raw_content, str) or not raw_content.strip():
            raise ModelError('empty_output', '模型没有返回讲义正文，请重试。', 'output', output)
        if not output.content:
            raise ModelError('unfinished_output', '模型未完成正文输出，请重试。', 'output', output)
        return output
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ModelError('invalid_protocol', '模型返回的格式不符合要求，请确认使用 OpenAI 兼容接口。') from None
