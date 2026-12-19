"""Which agents run, and whether the language model in use calls tools at all.

Each agent can be switched off in 设置 → Agent; all are on by default. An agent also needs a model that
answers with tool calls. That is asked once per service address and model (a one-tool request,
llm/model_settings.probe_tools) and remembered in the workspace settings; the language-model test in
设置 asks it again. Where the model does not call tools, every agent stands aside and its step runs as
it did before agents existed.
"""
from datetime import datetime, timezone
from hashlib import sha256
from threading import Lock

from flask import jsonify, request

KINDS = {'grading': '阅卷复查 Agent', 'retrieval': '学情检索 Agent', 'quiz': '答案核对 Agent',
         'knowledge': '知识点补全 Agent', 'duplicates': '知识点去重 Agent'}
SETTING = 'agents'
REMEMBERED = 4     # tool answers kept, for the models tried most recently


def model_key(channel):
    """Who was asked: the service address and the model, never the key."""
    text = channel.get('base_url', '').rstrip('/') + '\n' + channel.get('model', '')
    return sha256(text.encode('utf-8')).hexdigest()[:16]


class AgentSettings:
    """read() -> the stored value or None; write(value); probe(channel) -> {'supported', 'message'}, raising
    when the service cannot be asked; current() -> the running language model's channel."""

    def __init__(self, read, write, probe, current, unavailable=(Exception,)):
        self.read, self.write, self.probe, self.current = read, write, probe, current
        self.unavailable = unavailable
        self.lock = Lock()

    def _value(self):
        value = self.read()
        return value if isinstance(value, dict) else {}

    def state(self):
        value = self._value()
        switched = value.get('enabled') if isinstance(value.get('enabled'), dict) else {}
        channel = self.current()
        known = (value.get('tools') or {}).get(model_key(channel)) if channel.get('model') else None
        tools = (dict(status='supported' if known['supported'] else 'unsupported', message=known['message'],
                      checked_at=known['checked_at']) if known else
                 dict(status='unknown', message='还没有检测过当前模型是否支持工具调用。', checked_at=None))
        return dict(agents=[dict(key=key, label=label, enabled=switched.get(key, True) is not False)
                            for key, label in KINDS.items()],
                    tools=dict(model=channel.get('model', ''), **tools))

    def set_enabled(self, changes):
        with self.lock:
            value = self._value()
            enabled = dict(value.get('enabled') or {})
            enabled.update(changes)
            value['enabled'] = enabled
            self.write(value)

    def record(self, channel, found):
        """Keep a tool answer for that address and model (also called by the language-model test in 设置)."""
        if not channel.get('model'):
            return
        entry = dict(supported=bool(found['supported']), message=found['message'],
                     checked_at=datetime.now(timezone.utc).isoformat(timespec='seconds'))
        with self.lock:
            value = self._value()
            tools = {k: v for k, v in (value.get('tools') or {}).items() if k != model_key(channel)}
            tools[model_key(channel)] = entry
            value['tools'] = dict(sorted(tools.items(), key=lambda item: item[1]['checked_at'])[-REMEMBERED:])
            self.write(value)

    def check(self):
        """Ask the running model now. Raises what probe raises when the service cannot be asked."""
        channel = self.current()
        self.record(channel, self.probe(channel))
        return self.state()

    def ready(self, kind):
        """(True, '') when this agent should run now, else (False, the reason shown beside the result)."""
        try:
            state = self.state()
            if not next(agent['enabled'] for agent in state['agents'] if agent['key'] == kind):
                return False, f'{KINDS[kind]}已在设置里关闭。'
            if state['tools']['status'] == 'unknown':
                state = self.check()
        except self.unavailable:
            return False, '暂时无法确认当前模型是否支持工具调用，本次未使用 Agent。'
        if state['tools']['status'] != 'supported':
            return False, '当前模型不支持工具调用，本次未使用 Agent。'
        return True, ''


def register_agent_settings(app, settings, unavailable=(Exception,), store_errors=()):
    """unavailable: what the probe raises when the model service cannot be asked; store_errors: what the
    settings store raises when it cannot be read or written."""
    stored = store_errors or (OSError,)

    @app.get('/api/agents')
    def agent_settings():
        try:
            return jsonify(settings.state())
        except stored:
            return jsonify(error='数据库暂不可用，无法读取 Agent 设置。'), 503

    @app.post('/api/agents')
    def change_agents():
        body = request.get_json(silent=True)
        changes = body.get('enabled') if isinstance(body, dict) else None
        if (not isinstance(changes, dict) or not changes or any(key not in KINDS for key in changes)
                or any(type(value) is not bool for value in changes.values())):
            return jsonify(error='Agent 开关无效，请刷新页面后重试。'), 400
        try:
            settings.set_enabled(changes)
            return jsonify(settings.state())
        except stored:
            return jsonify(error='数据库暂不可用，开关没有保存。'), 503

    @app.post('/api/agents/check')
    def check_agents():
        try:
            return jsonify(settings.check())
        except unavailable as exc:
            return jsonify(error=str(exc) or '无法连接语言模型服务。'), 502
        except stored:
            return jsonify(error='数据库暂不可用，检测结果没有保存。'), 503
