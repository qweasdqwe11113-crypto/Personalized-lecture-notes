/* The review column beside the lecture: what the program checked, and the items the teacher looks
   at one by one. Each item ticks on its own (reviews.js keeps the ticks of the version being read
   and saves them); 「完成复核」 opens once every item is ticked, and 「全部勾选」 ticks the rest at once.
   reviews.js calls drawHandoff when it draws the checks of a version, and syncHandoff when a tick
   or the version's state changes, so a tick never redraws the list. */
(() => {
  const stateLabels = {needs_support: '需要补充', partial: '部分掌握', mastered: '已掌握', unknown: '未诊断'};
  const titles = {goal: '目标与范围', math: '数学正确性', examples: '例题与检验', citations: '资料引用', personalization: '分层安排'};
  const spoken = {ok: '（未见问题）', warn: '（需查看）'};
  const checks = () => window.reviewChecks;
  let drawnFor = '';

  function reveal(node, block = 'center') {
    if (!node) return;
    window.closeHandoff?.();
    window.selectDocTab?.('lecture');
    for (let box = node.closest('details'); box; box = box.parentElement?.closest('details')) box.open = true;
    node.scrollIntoView({block, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
    if (!node.matches('button, a, input, select, textarea')) node.tabIndex = -1;
    node.focus({preventScroll: true});
  }

  function locate(item, title, action) {
    if (!action) return;
    const button = el('button', action[0], 'handoff-locate');
    button.type = 'button';
    button.setAttribute('aria-label', `${action[0]}：${title}`);
    button.onclick = action[1];
    item.append(button);
  }

  function lines(detail) { return [].concat(detail).filter(Boolean); }

  // What the program found: a note to read, not something to tick.
  function notice(state, title, detail, action) {
    const item = el('li', undefined, 'handoff-item handoff-notice');
    item.dataset.state = state;
    const mark = el('span', undefined, 'handoff-mark');
    mark.setAttribute('aria-hidden', 'true');
    const shape = window.ui?.icon(state === 'ok' ? 'circle-check' : 'circle-alert');
    if (shape) mark.append(shape);
    const body = el('div', undefined, 'handoff-text');
    const heading = el('strong', title);
    heading.append(el('span', spoken[state], 'visually-hidden'));
    body.append(heading, ...lines(detail).map(line => el('p', line)));
    item.append(mark, body);
    locate(item, title, action);
    return item;
  }

  // An item for the teacher: the whole row is one checkbox.
  function tickRow(code, title, detail, action, tone = '') {
    const item = el('li', undefined, 'handoff-item handoff-todo');
    if (tone) item.dataset.tone = tone;
    const box = el('button', undefined, 'handoff-check');
    box.type = 'button';
    box.dataset.code = code;
    box.setAttribute('role', 'checkbox');
    box.setAttribute('aria-checked', 'false');
    box.setAttribute('aria-label', [title, ...lines(detail)].join('：'));
    const mark = el('span', undefined, 'handoff-box');
    mark.setAttribute('aria-hidden', 'true');
    mark.innerHTML = '<svg viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7"/></svg>';
    const body = el('span', undefined, 'handoff-text');
    body.append(el('strong', title), ...lines(detail).map(line => el('span', line, 'handoff-line')));
    box.append(mark, body);
    box.onclick = () => toggle([code], box.getAttribute('aria-checked') !== 'true');
    item.append(box);
    locate(item, title, action);
    return item;
  }

  function planLines(plan) {
    const out = plan.slice(0, 4).map(p => `${p.name}：${stateLabels[p.state] || '未诊断'}`);
    if (plan.length > 4) out.push(`另有 ${plan.length - 4} 个知识点`);
    return out;
  }

  // One teacher item: the fixed title, a line that helps to check it, and where to look.
  function teacherItem(item, report) {
    const title = item.code === 'math' && item.label.startsWith('学科') ? '学科正确性' : titles[item.code] || item.label;
    let detail = item.label, action = null, tone = '';
    if (item.code === 'examples') {
      const heading = [...$('lecture').querySelectorAll('h2, h3')].find(h => h.textContent.includes('例'));
      if (heading) action = ['定位', () => reveal(heading, 'start')];
    } else if (item.code === 'citations') {
      const count = report.citation_locations?.length || 0;
      detail = count ? `${count} 处引用，点正文里的编号核对原文` : '没有检测到资料引用，这一项多看一眼';
      if (!count) tone = 'warn';
      const first = $('lecture').querySelector('button.citation');
      if (first) action = ['定位', () => reveal(first)];
    } else if (item.code === 'personalization') {
      const plan = lastResult.context?.personalization_plan || [];
      if (lastResult.context?.personalization_mode === 'none') detail = '无画像对照讲义，没有分层安排';
      else if (plan.length) {
        detail = planLines(plan);
        action = ['安排', () => { const box = $('result-plan'); box.open = true; box.scrollIntoView({block: 'nearest'}); box.querySelector('summary')?.focus({preventScroll: true}); }];
      }
    }
    return tickRow(item.code, title, detail, action, tone);
  }

  function drawOrigin() {
    const result = lastResult, node = $('result-origin');
    if (!result) { node.textContent = ''; return; }
    if (result.revision_number) { node.textContent = `正在读教师修订 R${result.revision_number}。`; return; }
    node.textContent = [
      result.elapsed_seconds != null && `生成用时 ${Number(result.elapsed_seconds).toFixed(0)} 秒`,
      '已自动保存',
    ].filter(Boolean).join(' · ');
  }

  const boxes = () => [...$('handoff-checks').querySelectorAll('.handoff-check')];

  // Tick (or untick) some items. The rows change at once; reviews.js saves and undoes on failure.
  async function toggle(codes, checked) {
    const state = checks();
    if (!state?.ready() || state.reviewed() || !codes.length) return;
    const moving = boxes().filter(b => codes.includes(b.dataset.code));
    moving.forEach((box, i) => {
      box.classList.remove('just-ticked');
      if (checked) { box.style.setProperty('--delay', `${i * 70}ms`); void box.offsetWidth; box.classList.add('just-ticked'); }
    });
    await state.toggle(codes, checked);
  }
  $('tick-all').onclick = () => toggle(boxes().filter(b => b.getAttribute('aria-checked') !== 'true').map(b => b.dataset.code), true);
  $('handoff-checks').addEventListener('animationend', event => {
    const box = event.target.closest?.('.handoff-check');
    if (box && event.animationName === 'tick-pop') { box.classList.remove('just-ticked'); box.style.removeProperty('--delay'); }
  });

  const words = {
    todo: n => [n === 1 ? '还剩最后一项' : '最后一步', '逐项过目', '程序已查过结构、篇幅和引用标记。下面几项，看过一项就点一下。'],
    ready: () => ['准备就绪', '都看过了', '点「完成复核」，这一版就定下来了。'],
    done: () => ['大功告成', '这一版已复核', '还想改，点「编辑正文」，会另存一个新版本，这一版保留。'],
  };

  // Ticks, the ring and the words at the top follow the version's state.
  window.syncHandoff = () => {
    const state = checks(), panel = $('handoff-panel');
    const reviewed = Boolean(state?.reviewed()), ticked = state?.ticked() || new Set(), ready = Boolean(state?.ready());
    const all = boxes();
    let done = 0;
    for (const box of all) {
      const on = reviewed || ticked.has(box.dataset.code);
      done += on;
      box.setAttribute('aria-checked', String(on));
      box.disabled = reviewed || !ready;
    }
    const total = all.length, left = total - done;
    const stage = reviewed ? 'done' : total && !left ? 'ready' : 'todo';
    const before = panel.dataset.stage;
    panel.dataset.stage = stage;
    if (before && before !== stage) { panel.classList.remove('stage-changed'); void panel.offsetWidth; panel.classList.add('stage-changed'); }
    const [eyebrow, heading, intro] = words[stage](left);
    $('handoff-eyebrow').textContent = eyebrow;
    $('handoff-heading').textContent = heading;
    $('handoff-intro').textContent = intro;
    const ring = $('handoff-ring'), count = $('handoff-count');
    ring.hidden = !total;
    ring.style.setProperty('--progress', total ? done / total : 0);
    ring.setAttribute('aria-label', reviewed ? '已复核' : `已看 ${done} / ${total} 项`);
    const shown = `${done}/${total}`;
    if (count.textContent !== shown) {
      if (count.textContent) { count.classList.remove('bump'); void count.offsetWidth; count.classList.add('bump'); }
      count.textContent = shown;
    }
    $('tick-all').hidden = reviewed || !ready || left < 2;
  };

  window.drawHandoff = report => {
    const list = $('handoff-checks');
    drawOrigin();
    if (!lastResult || !report) {
      list.replaceChildren(el('li', '这个版本没有程序检查记录，通读一遍全文就好。', 'helper'));
      window.syncHandoff();
      return;
    }
    const warnings = report.automatic.filter(c => c.status === 'warning');
    const program = ['查看', () => reveal($('quality-panel'), 'start')];
    const rows = [warnings.length
      ? notice('warn', '程序检查', `${warnings.length} 处值得看一下：${warnings.map(c => c.label).join('、')}`, program)
      : notice('ok', '程序检查', '结构、篇幅和引用标记未见问题', program)];
    const warning = lastResult.citation_check?.review_warning;
    if (warning) rows.push(notice('warn', '引用核对提示', warning));
    for (const item of report.teacher_review) rows.push(teacherItem(item, report));
    // The rows rise in one after another when a lecture or version opens, not on every redraw.
    const key = `${lastResult.id}:${lastResult.revision_number || 0}`;
    list.classList.toggle('is-entering', key !== drawnFor);
    drawnFor = key;
    rows.forEach((row, i) => row.style?.setProperty('--i', i));
    list.replaceChildren(...rows);
    window.syncHandoff();
  };
})();
