/* 设置 → Agent: the three switches (saved as soon as one is changed) and whether the language model in use
   calls tools. Without tool calls every agent stands aside and its step runs as it did before. */
(() => {
  const panel = document.querySelector('[data-settings="agents"]');
  if (!panel) return;
  const boxes = [...panel.querySelectorAll('input[data-agent]')];
  const tools = document.getElementById('agents-tools'), status = document.getElementById('agents-status');
  const check = document.getElementById('check-agents');
  const post = (url, body) => api(url, {method: 'POST', headers: {'Content-Type': 'application/json'},
                                        body: JSON.stringify(body || {})});
  const WORDS = {supported: '可以使用 Agent', unsupported: '不使用 Agent，按原流程处理', unknown: '还没有检测'};

  function draw(state) {
    for (const box of boxes) {
      const agent = state.agents.find(a => a.key === box.dataset.agent);
      box.checked = Boolean(agent?.enabled);
      box.disabled = !agent;
    }
    const t = state.tools, model = t.model ? `当前模型 ${t.model}：` : '还没有配置语言模型。';
    const when = t.checked_at ? `（${new Date(t.checked_at).toLocaleString()} 检测）` : '';
    tools.textContent = t.model ? `${model}${t.message || WORDS[t.status]}${when}` : model;
    tools.dataset.status = t.status;
    check.disabled = !t.model;
  }

  async function load() {
    try { draw(await api('/api/agents')); status.textContent = ''; }
    catch (e) { tools.textContent = e.message; }
  }

  for (const box of boxes) box.addEventListener('change', async () => {
    const wanted = box.checked;
    box.disabled = true;
    try {
      draw(await post('/api/agents', {enabled: {[box.dataset.agent]: wanted}}));
      status.textContent = `${box.parentElement.textContent.trim()} 已${wanted ? '开启' : '关闭'}。`;
    } catch (e) {
      box.checked = !wanted; box.disabled = false;
      status.textContent = e.message;
    }
  });

  check.addEventListener('click', async () => {
    check.disabled = true;
    tools.textContent = '正在检测当前模型是否支持工具调用…';
    try { draw(await post('/api/agents/check')); }
    catch (e) { tools.textContent = e.message; check.disabled = false; }
  });

  // A language-model test in 设置 also answers the tool question; show what it found.
  document.getElementById('test-llm')?.addEventListener('click', () => setTimeout(load, 0));
  document.querySelector('[data-section="agents"]')?.addEventListener('click', load);
  load();
})();
