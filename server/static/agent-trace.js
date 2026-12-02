/* The steps an agent took (server/agents/loop.py Outcome.record()), as a folded list beside its result.
   window.agentTrace.render(record, {open, title}) returns a <details> element, or null when there is no record. */
(() => {
  const STATUS = {finished: '已完成', limit: '达到上限，未做完的部分交给你核对', stalled: '重复同一步，已停止',
                  no_tool: '模型没有调用工具，已停止', error: '模型调用失败，已按原流程处理'};
  const node = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text !== undefined) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };

  function render(record, {open = false, title = '处理过程'} = {}) {
    if (!record || !Array.isArray(record.trace) || !record.trace.length) return null;
    const box = node('details', undefined, 'agent-trace');
    box.open = open;
    const steps = new Set(record.trace.map(entry => entry.step)).size;
    const summary = node('summary');
    summary.append(node('span', `${title}（${steps} 步）`), node('span', STATUS[record.status] || record.status, 'agent-trace-status'));
    box.dataset.status = record.status;
    const list = node('ol', undefined, 'agent-trace-steps');
    for (const entry of record.trace) {
      const item = node('li', undefined, entry.error ? 'agent-trace-step has-error' : 'agent-trace-step');
      item.append(node('strong', entry.label || entry.tool || '模型回复'), node('span', entry.summary || ''));
      list.append(item);
    }
    box.append(summary, list);
    if (record.note && record.status !== 'finished') box.append(node('p', record.note, 'agent-trace-note helper'));
    return box;
  }

  window.agentTrace = Object.freeze({render});
})();
