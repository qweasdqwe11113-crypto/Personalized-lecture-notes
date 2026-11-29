/* 交给学生前: what the program checked and what the teacher still has to look at, beside the
   lecture. reviews.js calls drawHandoff whenever it draws the checks of the version being read;
   marking a version as reviewed ticks the items. Display only. */
(() => {
  const stateLabels = {needs_support: '需要补充', partial: '部分掌握', mastered: '已掌握', unknown: '未诊断'};
  const titles = {goal: '目标与范围', math: '数学正确性', examples: '例题与检验', citations: '资料引用', personalization: '分层安排'};
  const spoken = {ok: '（已确认）', warn: '（需查看）', todo: '（待你查看）'};

  function reveal(node, block = 'center') {
    if (!node) return;
    window.closeHandoff?.();
    window.selectDocTab?.('lecture');
    for (let box = node.closest('details'); box; box = box.parentElement?.closest('details')) box.open = true;
    node.scrollIntoView({block, behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth'});
    if (!node.matches('button, a, input, select, textarea')) node.tabIndex = -1;
    node.focus({preventScroll: true});
  }

  function row(state, title, detail, action) {
    const item = el('li', undefined, 'handoff-item');
    item.dataset.state = state;
    const mark = el('span', undefined, 'handoff-mark');
    mark.setAttribute('aria-hidden', 'true');
    const shape = state === 'ok' ? window.ui?.icon('circle-check') : state === 'warn' ? window.ui?.icon('circle-alert') : null;
    if (shape) mark.append(shape);
    const body = el('div', undefined, 'handoff-text');
    const heading = el('strong', title);
    heading.append(el('span', state === 'ok' && title === '程序检查' ? '（未见问题）' : spoken[state], 'visually-hidden'));
    body.append(heading, ...[].concat(detail).filter(Boolean).map(line => el('p', line)));
    item.append(mark, body);
    if (action) {
      const button = el('button', action[0], 'handoff-locate');
      button.type = 'button';
      button.setAttribute('aria-label', `${action[0]}：${title}`);
      button.onclick = action[1];
      item.append(button);
    }
    return item;
  }

  function planLines(plan) {
    const lines = plan.slice(0, 4).map(p => `${p.name}：${stateLabels[p.state] || '未诊断'}`);
    if (plan.length > 4) lines.push(`另有 ${plan.length - 4} 个知识点`);
    return lines;
  }

  // One teacher item: the fixed title, a line that helps to check it, and where to look.
  function teacherItem(item, report, confirmed) {
    const state = confirmed ? 'ok' : 'todo';
    const title = item.code === 'math' && item.label.startsWith('学科') ? '学科正确性' : titles[item.code] || item.label;
    let detail = item.label, action = null;
    if (item.code === 'examples') {
      const heading = [...$('lecture').querySelectorAll('h2, h3')].find(h => h.textContent.includes('例'));
      if (heading) action = ['定位', () => reveal(heading, 'start')];
    } else if (item.code === 'citations') {
      const count = report.citation_locations?.length || 0;
      detail = count ? `${count} 处引用，点正文里的编号核对原文` : '本次没有检测到资料引用，请重点检查';
      const first = $('lecture').querySelector('button.citation');
      if (first) action = ['定位', () => reveal(first)];
      return row(confirmed ? 'ok' : count ? 'todo' : 'warn', title, detail, action);
    } else if (item.code === 'personalization') {
      const plan = lastResult.context?.personalization_plan || [];
      if (lastResult.context?.personalization_mode === 'none') detail = '无画像对照讲义，没有分层安排';
      else if (plan.length) {
        detail = planLines(plan);
        action = ['安排', () => { const box = $('result-plan'); box.open = true; box.scrollIntoView({block: 'nearest'}); box.querySelector('summary')?.focus({preventScroll: true}); }];
      }
    }
    return row(state, title, detail, action);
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

  window.drawHandoff = (report, teacherRecord = null) => {
    const list = $('handoff-checks');
    drawOrigin();
    if (!lastResult || !report) {
      list.replaceChildren(el('li', '这个版本没有程序检查记录，请通读全文后再交给学生。', 'helper'));
      return;
    }
    const warnings = report.automatic.filter(c => c.status === 'warning');
    const program = ['查看', () => reveal($('quality-panel'), 'start')];
    const rows = [warnings.length
      ? row('warn', '程序检查', `${warnings.length} 项需查看：${warnings.map(c => c.label).join('、')}`, program)
      : row('ok', '程序检查', '结构、篇幅和引用标记未见问题', program)];
    const warning = lastResult.citation_check?.review_warning;
    if (warning) rows.push(row('warn', '引用核对提示', warning));
    // Earlier releases saved one tick per item; a version marked reviewed has them all.
    const reviewed = teacherRecord?.status === 'reviewed';
    for (const item of report.teacher_review) rows.push(teacherItem(item, report, reviewed || Boolean(teacherRecord?.checklist?.[item.code])));
    list.replaceChildren(...rows);
  };
})();
