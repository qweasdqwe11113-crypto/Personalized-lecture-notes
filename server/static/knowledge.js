/* 知识点库 (#materials/knowledge): the course's points grouped by chapter, the recognition drafts of
   its uploads, and the dialog where the teacher renames, merges, deletes and adds points before
   confirming them into the library, and the dialog of suspected duplicates the 知识点去重 Agent finds
   after each confirmation. uploads.js shows each upload's recognition status through
   window.courseKnowledge; the lesson editor (course-manager.js) reads the library from it too. */
(() => {
  const scope = window.workspaceScope;
  if (!scope) return;
  const json = (method, body) => ({method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  const pending = d => d.status === 'queued' || d.status === 'running';
  // A long upload is read in parts and then checked for pages no point covers; progress names the step.
  const pendingText = d => d.status === 'queued' ? '排队等待识别…' : `正在识别知识点${d.progress ? '（' + d.progress + '）' : ''}…`;
  // Same rule as classes.name_key: full- / half-width forms, spaces and case do not make a new point.
  const nameKey = name => name.normalize('NFKC').replace(/\s+/g, '').toLowerCase();
  const empty = () => ({courseId: null, points: [], drafts: [], duplicates: {}});
  let library = empty(), loadVersion = 0, poll = null, editingPoint = null;
  // The duplicate check a confirmation started (watched until it finishes), and whether its pairs wait to be shown.
  let watching = null, offer = false;

  async function load(courseId = scope.courseId()) {
    if (courseId == null) return {points: [], drafts: []};
    const version = ++loadVersion;
    const d = await api(`/api/courses/${courseId}/knowledge`);
    if (version === loadVersion && courseId === scope.courseId()) {
      library = {courseId, points: d.points, drafts: d.drafts, duplicates: d.duplicates || {}};
      schedule();
      if (watching != null && !library.duplicates.checking) { watching = null; checked(); }
    }
    return d;
  }
  // While an upload is being recognized or new points are checked for duplicates, look again every few seconds.
  function schedule() {
    clearTimeout(poll); poll = null;
    if (library.drafts.some(pending) || library.duplicates.checking) poll = setTimeout(() => refresh().catch(() => {}), 4000);
  }
  async function refresh() {
    await load();
    window.dispatchEvent(new Event('knowledge-changed'));
  }
  const onTab = () => location.hash === '#materials/knowledge';
  function say(message, failed = false) {
    const id = onTab() ? 'knowledge-page-status' : 'upload-status';
    $(id).hidden = false; $(id).textContent = message || ''; $(id).dataset.error = String(failed);
    $(id).classList?.toggle('upload-failed', failed && id === 'upload-status');
  }
  const button = (label, action, cls = 'secondary') => { const b = el('button', label, cls); b.type = 'button'; b.onclick = action; return b; };

  async function recognize(uploadId) {
    try {
      await api('/api/knowledge/recognize', json('POST', {upload_id: uploadId}));
      say('正在识别知识点：先按章节标题划分资料，再细分为知识点；较长的资料分几部分识别，最后检查是否有遗漏的页。完成后点「审核并确认」。');
      await refresh();
    } catch (e) { say(e.message, true); }
  }

  const prepare = uploadId => window.prepareLessonFromUpload?.(uploadId);

  // One line under each upload in the course or class resources.
  function uploadStatus(item) {
    if (!item.characters || item.course_id == null) return null;
    const box = el('div', undefined, 'upload-knowledge');
    const draft = library.drafts.find(d => d.upload_id === item.id);
    if (!draft) box.append(el('span', '尚未识别知识点', 'knowledge-badge'), button('识别知识点', () => recognize(item.id)));
    else if (pending(draft)) box.append(el('span', pendingText(draft), 'knowledge-badge running'));
    // A draft from the heading rules alone (model unavailable) can be run again once the model is set up.
    else if (draft.status === 'ready') box.append(el('span', `识别出 ${draft.count} 个知识点，待确认`, 'knowledge-badge ready'), button('审核并确认', () => review(item.id), 'primary'), button('重新识别', () => recognize(item.id)));
    else if (draft.status === 'confirmed') box.append(el('span', `已确认 ${draft.count} 个知识点`, 'knowledge-badge done'), button('用这些知识点备课', () => prepare(item.id), 'primary'), button('查看识别结果', () => review(item.id)), button('重新识别', () => recognize(item.id)));
    else box.append(el('span', '识别未完成：' + (draft.error || '请重试'), 'knowledge-badge failed'), button('重新识别', () => recognize(item.id)));
    return box;
  }

  // Review dialog. Rows keep the draft's unit ranges; merging joins a row into the one above it.
  let review_ = null;
  const dialog = $('knowledge-dialog');
  function rangeText(units, first, last) {
    const unit = units[0]?.label.endsWith('页') ? '页' : '段';
    return first === last ? `第 ${first} ${unit}` : `第 ${first}—${last} ${unit}`;
  }
  function mainChapter(items) {
    const counts = new Map();
    for (const item of items) counts.set(item.chapter || '', (counts.get(item.chapter || '') || 0) + 1);
    return [...counts.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] || '';
  }
  function drawItems() {
    const {items, units, shelf} = review_, max = units.length;
    $('knowledge-dialog-items').replaceChildren(...items.map((item, index) => {
      const row = el('li', undefined, 'knowledge-item');
      const name = el('input'); name.value = item.name; name.maxLength = 40; name.required = true;
      name.setAttribute('aria-label', `第 ${index + 1} 条知识点名称`);
      const known = el('span', '库中已有：合并资料', 'knowledge-badge done'); known.hidden = !shelf.has(nameKey(item.name));
      name.oninput = () => { item.name = name.value; known.hidden = !shelf.has(nameKey(name.value)); summary(); };
      const found = item.note ? el('span', item.source === 'agent' ? '补全新增' : '补全延伸', 'knowledge-badge agent') : null;
      if (found) found.title = item.note;
      const range = el('span', undefined, 'knowledge-range');
      const bound = (value, label, apply) => {
        const input = el('input'); input.type = 'number'; input.min = 1; input.max = max; input.value = value;
        input.setAttribute('aria-label', `第 ${index + 1} 条${label}`);
        input.onchange = () => { const n = Math.max(1, Math.min(max, Math.round(Number(input.value)) || 1)); apply(n); drawItems(); };
        return input;
      };
      const unit = units[0]?.label.endsWith('页') ? '页' : '段';
      range.append(el('span', '第'), bound(item.units[0], '起始' + unit, n => { item.units = [n, Math.max(n, item.units[1])]; }),
        el('span', '—'), bound(item.units[1], '结束' + unit, n => { item.units = [Math.min(n, item.units[0]), n]; }), el('span', unit));
      const first = units[item.units[0] - 1];
      range.title = first ? `${first.label}：${first.preview}` : '';
      const note = el('input'); note.value = item.summary || ''; note.maxLength = 200; note.placeholder = '一句话概括（选填）';
      note.setAttribute('aria-label', `第 ${index + 1} 条概括`); note.oninput = () => { item.summary = note.value; };
      const head = el('div', undefined, 'knowledge-item-head'); head.append(el('span', String(index + 1), 'knowledge-index'), name, known, ...(found ? [found] : []));
      const tail = el('div', undefined, 'knowledge-item-tail');
      const merge = button('并入上一条', () => {
        const above = items[index - 1];
        above.units = [Math.min(above.units[0], item.units[0]), Math.max(above.units[1], item.units[1])];
        above.summary = [above.summary, item.summary].filter(Boolean).join('；').slice(0, 200);
        items.splice(index, 1); drawItems();
      });
      merge.disabled = index === 0;
      const remove = button('删除', () => { items.splice(index, 1); drawItems(); });
      remove.setAttribute('aria-label', `删除第 ${index + 1} 条「${item.name}」`);
      tail.append(range, merge, remove);
      row.append(head, note, tail);
      return row;
    }));
    if (!items.length) $('knowledge-dialog-items').append(el('li', '没有保留的知识点。可点「新增一条」，或关闭窗口稍后再确认。', 'helper'));
    summary();
  }
  function summary() {
    const {items, shelf} = review_;
    const reused = items.filter(i => shelf.has(nameKey(i.name))).length;
    $('knowledge-dialog-summary').textContent = `共 ${items.length} 条：新增 ${items.length - reused}，合并到已有 ${reused}`;
    $('knowledge-dialog-submit').disabled = !items.length;
  }
  // What the 知识点补全 Agent did with the pages no point covered, and its steps.
  function drawAgent(agent, units) {
    const box = $('knowledge-dialog-agent');
    box.replaceChildren(); box.hidden = !agent;
    if (!agent) return;
    const count = kind => agent.actions.filter(a => a.kind === kind).length;
    const where = ([a, b]) => rangeText(units, a, b);
    const some = (runs, shown = 6) => runs.slice(0, shown).map(where).join('、') + (runs.length > shown ? ' 等' : '');
    let text;
    if (agent.status === 'clean') text = '每页正文都有对应的知识点，无需补充。';
    else if (agent.status === 'skipped') {
      const open = agent.left || agent.gaps;   // an older record has no left: every gap is open
      text = `${agent.note}有 ${open.length} 处正文没有对应的知识点（${some(open)}），请核对。`;
    }
    else {
      const done = [count('add') && `新增 ${count('add')} 个知识点`, count('extend') && `${count('extend')} 处并入前后的知识点`,
                    count('skip') && `${count('skip')} 处无需补充`].filter(Boolean);
      text = `有 ${agent.gaps.length} 处正文没有对应的知识点${done.length ? '：' + done.join('，') + '。' : '，没有改动。'}`;
      if (agent.left?.length) text += `另有 ${agent.left.length} 处未处理（${some(agent.left)}），请核对。`;
    }
    box.append(el('p', text, 'helper'));
    // Why each place needs nothing, folded like the steps below it.
    const skipped = agent.actions.filter(a => a.kind === 'skip');
    if (skipped.length) {
      const fold = el('details', undefined, 'agent-trace'), head = el('summary'), list = el('ul', undefined, 'agent-trace-steps');
      head.append(el('span', `无需补充的 ${skipped.length} 处`));
      for (const a of skipped) { const li = el('li', undefined, 'agent-trace-step'); li.append(el('strong', where(a.units)), el('span', a.reason)); list.append(li); }
      fold.append(head, list); box.append(fold);
    }
    const trace = window.agentTrace?.render(agent.record, {title: '知识点补全 Agent 处理过程'});
    if (trace) box.append(trace);
  }
  async function review(uploadId) {
    $('knowledge-dialog-status').textContent = '';
    try {
      const d = await api('/api/knowledge/drafts/' + uploadId);
      const items = d.draft.items.map(i => ({name: i.name, chapter: i.chapter || '', section: i.section || '', summary: i.summary || '', units: [...i.units], source: i.source || '', note: i.note || ''}));
      review_ = {uploadId, version: d.draft.version, units: d.units, items, shelf: new Set(d.library.map(nameKey)), chapter: mainChapter(items)};
      $('knowledge-dialog-title').textContent = (d.draft.status === 'confirmed' ? '知识点识别结果 · ' : '确认知识点 · ') + (d.upload.title || '资料');
      const parts = (d.draft.segments || []).length;
      const method = d.draft.method === 'rules' ? '只按资料中的编号标题切分' : parts > 1 ? `资料较长，分 ${parts} 部分由模型识别后合并` : '按编号标题切分资料，再由模型细分';
      $('knowledge-dialog-meta').textContent = `${method} · 资料共 ${d.units.length} ${d.units[0]?.label.endsWith('页') ? '页' : '段'} · ${d.draft.status === 'confirmed' ? '已确认，可修改后再次确认' : '确认后才会加入知识点库'}`;
      $('knowledge-dialog-notice').hidden = !d.draft.notice; $('knowledge-dialog-notice').textContent = d.draft.notice || '';
      drawAgent(d.draft.agent, d.units);
      $('knowledge-dialog-chapter').value = review_.chapter;
      $('knowledge-dialog-submit').textContent = d.draft.status === 'confirmed' ? '再次确认' : '确认加入知识点库';
      drawItems();
      if (!dialog.open) dialog.showModal();
    } catch (e) { say(e.message, true); }
  }
  $('knowledge-dialog-add').onclick = () => {
    if (!review_) return;
    review_.items.push({name: '', chapter: review_.chapter, section: '', summary: '', units: [1, review_.units.length]});
    drawItems();
    const inputs = $('knowledge-dialog-items').querySelectorAll('.knowledge-item-head input');
    inputs[inputs.length - 1]?.focus();
  };
  $('knowledge-dialog-reset').onclick = () => { if (review_) review(review_.uploadId); };
  $('knowledge-dialog-close').onclick = () => dialog.close();
  $('knowledge-dialog-form').onsubmit = async event => {
    event.preventDefault();
    const submit = $('knowledge-dialog-submit'); if (submit.disabled || !review_) return;
    const chapter = $('knowledge-dialog-chapter').value.trim();
    const items = review_.items.map(i => ({name: i.name.trim(), section: i.section, summary: i.summary.trim(), units: i.units,
      chapter: (i.chapter || '') === review_.chapter ? chapter : i.chapter}));
    const names = items.map(i => i.name);
    if (names.some(n => !n)) { $('knowledge-dialog-status').textContent = '请为每条知识点填写名称，或删除空行。'; return; }
    const repeated = names.find((n, i) => names.indexOf(n) !== i);
    if (repeated) { $('knowledge-dialog-status').textContent = `「${repeated}」重复了，请合并或改名。`; return; }
    submit.disabled = true; $('knowledge-dialog-status').textContent = '正在加入知识点库…';
    const uploadId = review_.uploadId;
    try {
      const d = await api(`/api/knowledge/drafts/${uploadId}/confirm`, json('POST', {items, version: review_.version}));
      if (d.check != null) watching = d.check;
      dialog.close();
      say(`已加入知识点库：新增 ${d.created} 个，合并到已有 ${d.reused} 个。${d.check != null ? '正在后台检查是否重复，完成后会提示。' : ''}`);
      window.ui?.toast(`已加入知识点库：新增 ${d.created} 个，合并 ${d.reused} 个`);
      await refresh();
      // The points just confirmed do not have to be ticked again.
      $(onTab() ? 'knowledge-page-status' : 'upload-status').append(button('用这些知识点备课', () => prepare(uploadId), 'primary knowledge-prepare'));
    } catch (e) { $('knowledge-dialog-status').textContent = e.message; }
    finally { submit.disabled = false; }
  };

  // The library tab.
  function sourceLink(m) {
    const a = el('a', m.section || m.source_title, 'knowledge-source');
    const go = window.ui?.icon('arrow-up-right'); if (go) a.append(go);
    a.href = sourceHref(m.source_url); a.target = '_blank'; a.rel = 'noopener noreferrer';
    return a;
  }
  function pointRow(p) {
    const row = el('div', undefined, 'knowledge-point' + (p.archived ? ' is-archived' : ''));
    if (editingPoint === p.id) {
      const form = el('form', undefined, 'editor-form knowledge-point-edit');
      const field = (label, value, max, list) => {
        const wrap = el('label', label); const input = el('input'); input.value = value; input.maxLength = max;
        if (list) input.setAttribute('list', list);
        wrap.append(input); form.append(wrap); return input;
      };
      const name = field('名称', p.name, 40), chapter = field('章节', p.chapter, 100, 'knowledge-chapters'), note = field('概括', p.summary, 200);
      const actions = el('div', undefined, 'trace-actions');
      const save = el('button', '保存', 'primary'); save.type = 'submit';
      actions.append(save, button('取消', () => { editingPoint = null; drawLibrary(); }));
      form.append(actions);
      form.onsubmit = async event => {
        event.preventDefault(); save.disabled = true;
        try {
          await api('/api/knowledge/' + p.id, json('PUT', {name: name.value, chapter: chapter.value, summary: note.value}));
          editingPoint = null; say(name.value.trim() !== p.name ? '知识点已改名，使用它的备课同步显示新名称。' : '知识点已保存。');
          await refresh();
        } catch (e) { say(e.message, true); save.disabled = false; }
      };
      row.append(form);
      setTimeout(() => name.focus?.(), 0);
      return row;
    }
    const main = el('div', undefined, 'knowledge-point-main');
    main.append(el('strong', p.name));
    if (p.summary) main.append(el('p', p.summary, 'helper'));
    const facts = [p.sources.length ? `资料 ${p.sources.length} 段` : '尚无资料片段', p.lessons.length ? `${p.lessons.length} 份备课使用` : '未用于备课', p.diagnosed ? `${p.diagnosed} 名学生已诊断` : ''];
    main.append(el('p', facts.filter(Boolean).join(' · '), 'knowledge-point-meta'));
    if (p.sources.length) { const list = el('div', undefined, 'knowledge-sources'); list.append(...p.sources.map(sourceLink)); main.append(list); }
    const actions = el('div', undefined, 'knowledge-point-actions');
    actions.append(button('编辑', () => { editingPoint = p.id; drawLibrary(); }));
    actions.append(button(p.archived ? '恢复' : '归档', async () => {
      try {
        await api('/api/knowledge/' + p.id, json('PUT', {archived: !p.archived}));
        say(p.archived ? `「${p.name}」已恢复。` : `「${p.name}」已归档：不再出现在备课的勾选列表中，已使用它的备课和诊断记录不受影响。`);
        await refresh();
      } catch (e) { say(e.message, true); }
    }));
    const remove = el('button', '删除…', 'secondary delete-entry'); remove.type = 'button';
    remove.setAttribute('aria-label', `删除知识点「${p.name}」`);
    remove.onclick = () => removePoint(p);
    actions.append(remove);
    row.append(main, actions);
    return row;
  }
  // Only a point nothing uses can go (deletion.py); a used one says what uses it and to archive it instead.
  async function removePoint(p) {
    try {
      const preview = await api(`/api/knowledge/${p.id}/delete-preview`);
      if (!preview.deletable) { say(preview.reason, true); return; }
      const done = await window.confirmDeletion({title: `删除知识点「${preview.name}」`, lines: [
        `知识点「${preview.name}」${preview.materials ? `和它收录的 ${preview.materials} 段资料` : ''}`,
        preview.materials ? '上传的资料文件保留；再次确认那份资料的识别结果时，不会再加回这个知识点' : ''],
        action: () => window.postDelete(`/api/knowledge/${p.id}/delete`)});
      if (!done) return;
      if (editingPoint === p.id) editingPoint = null;
      say(`已删除知识点「${preview.name}」。`);
      window.ui?.toast(`已删除「${preview.name}」`);
      await refresh();
    } catch (e) { say(e.message, true); }
  }
  function drawLibrary() {
    const course = scope.course();
    if (!course || library.courseId !== course.id) return;
    const visible = library.points.filter(p => !p.archived), archived = library.points.filter(p => p.archived);
    $('knowledge-library-title').textContent = `知识点库 · ${visible.length} 个`;
    const chapters = new Map();
    for (const p of visible) { const key = p.chapter || '未分章节'; if (!chapters.has(key)) chapters.set(key, []); chapters.get(key).push(p); }
    $('knowledge-groups').replaceChildren(...[...chapters.entries()].map(([chapter, points]) => {
      const box = el('details', undefined, 'knowledge-chapter'); box.open = true;
      const head = el('summary'); head.append(el('strong', chapter), el('span', `${points.length} 个`, 'count'));
      box.append(head, ...points.map(pointRow));
      return box;
    }));
    if (!visible.length) $('knowledge-groups').append(el('p', '知识点库还是空的。在「课程资料」上传教材或讲义后会自动识别知识点，确认后出现在这里；也可以点「新增知识点」手动添加。', 'helper'));
    $('knowledge-archived-box').hidden = !archived.length;
    $('knowledge-archived-title').textContent = `已归档 · ${archived.length} 个`;
    $('knowledge-archived').replaceChildren(...archived.map(pointRow));
    $('knowledge-chapters').replaceChildren(...[...new Set(library.points.map(p => p.chapter).filter(Boolean))].map(c => { const o = el('option'); o.value = c; return o; }));
    const waiting = library.drafts.filter(d => d.status !== 'confirmed');
    $('knowledge-drafts').replaceChildren(...duplicateRows(), ...waiting.map(d => {
      const row = el('div', undefined, 'knowledge-draft');
      const text = pending(d) ? `「${d.title}」${pendingText(d)}` : d.status === 'ready' ? `「${d.title}」识别出 ${d.count} 个知识点，待确认` : `「${d.title}」识别未完成：${d.error}`;
      row.append(el('span', text));
      if (d.status === 'ready') row.append(button('审核并确认', () => review(d.upload_id), 'primary'));
      if (d.status === 'failed') row.append(button('重新识别', () => recognize(d.upload_id)));
      return row;
    }));
  }
  $('toggle-new-point').onclick = () => {
    const open = $('new-point-form').hidden;
    $('new-point-form').hidden = !open; $('toggle-new-point').setAttribute('aria-expanded', String(open));
    if (open) $('new-point-name').focus();
  };
  $('new-point-form').onsubmit = async event => {
    event.preventDefault();
    const submit = event.target.querySelector('button[type=submit]'); if (submit.disabled) return; submit.disabled = true;
    try {
      const d = await api(`/api/courses/${scope.courseId()}/knowledge`, json('POST', {name: $('new-point-name').value, chapter: $('new-point-chapter').value, summary: $('new-point-summary').value}));
      $('new-point-form').reset(); $('new-point-form').hidden = true; $('toggle-new-point').setAttribute('aria-expanded', 'false');
      say(`已加入「${d.point.name}」。可在资料行用「收录到备课」补充资料，或直接在备课中勾选。`);
      await refresh();
    } catch (e) { say(e.message, true); }
    finally { submit.disabled = false; }
  };

  // Suspected duplicates (course/duplicates.py). Pairs the agent flagged come ticked; the program's own
  // guesses by name (agent off) come unticked. Merging keeps the name the teacher picks, the existing
  // point's by default; an unticked pair is recorded as two different points and not offered again.
  const repeats = $('duplicates-dialog');
  let pairs_ = null;
  function duplicateRows() {
    const d = library.duplicates, rows = [];
    const row = (text, badge, ...actions) => { const r = el('div', undefined, 'knowledge-draft'); r.append(el('span', text, badge), ...actions); return r; };
    if (d.checking) rows.push(row('正在检查新知识点是否重复…', 'knowledge-badge running'));
    if (d.pending) rows.push(row(`有 ${d.pending} 组疑似重复的知识点`, '', button('处理', () => openPairs(), 'primary')));
    if (d.failed && !d.checking) rows.push(row(`一批新知识点的去重检查未完成：${d.failed.error}`, '', button('重新检查', () => retryCheck(d.failed.id))));
    return rows;
  }
  // A check this page started has finished: say what it found and show the pairs.
  function checked() {
    const d = library.duplicates;
    if (d.pending) { offer = true; window.ui?.toast(`发现 ${d.pending} 组疑似重复的知识点`); offerPairs(); }
    else if (d.failed) window.ui?.toast('知识点去重检查没有完成，可在「知识点库」重新检查');
    else window.ui?.toast('知识点去重检查完成，没有发现重复');
  }
  // Not on top of another open dialog (the next draft under review, say): wait until it closes.
  function offerPairs() {
    if (!offer || document.querySelector('dialog[open]')) return;
    offer = false; openPairs();
  }
  document.addEventListener('close', () => setTimeout(offerPairs), true);
  async function retryCheck(id) {
    try {
      await api(`/api/knowledge/checks/${id}/retry`, {method: 'POST'});
      watching = id; say('已重新开始检查…');
      await refresh();
    } catch (e) { say(e.message, true); }
  }
  function pointCard(p, label, cls) {
    const box = el('div', undefined, 'duplicate-point');
    const head = el('div', undefined, 'duplicate-point-head'); head.append(el('strong', p.name), el('span', label, 'knowledge-badge ' + cls));
    box.append(head);
    if (p.chapter) box.append(el('p', p.chapter, 'knowledge-point-meta'));
    if (p.summary) box.append(el('p', p.summary, 'helper'));
    if (p.sources.length) box.append(el('p', '资料：' + p.sources.map(s => s.section || s.source_title).join('、'), 'knowledge-point-meta'));
    return box;
  }
  function drawPairs() {
    const {items} = pairs_;
    $('duplicates-pairs').replaceChildren(...items.map(item => {
      const row = el('li', undefined, 'duplicate-pair');
      const tick = el('input'); tick.type = 'checkbox'; tick.checked = item.checked;
      tick.setAttribute('aria-label', `合并「${item.point.name}」和「${item.other.name}」`);
      const both = el('div', undefined, 'duplicate-points');
      both.append(pointCard(item.point, '新加入', 'agent'), el('span', '≈', 'duplicate-sign'),
        pointCard(item.other, item.other_new ? '同批新加入' : '库中已有', item.other_new ? 'agent' : 'done'));
      const keep = el('div', undefined, 'duplicate-keep'); keep.append(el('span', '合并后名称'));
      const radios = [['other', item.other], ['point', item.point]].map(([value, p]) => {
        const label = el('label'), radio = el('input'); radio.type = 'radio'; radio.name = `duplicate-keep-${item.id}`;
        radio.value = value; radio.checked = item.keep === value; radio.disabled = !item.checked;
        radio.onchange = () => { item.keep = value; };
        label.append(radio, el('span', p.name)); keep.append(label);
        return radio;
      });
      tick.onchange = () => {
        item.checked = tick.checked; row.classList.toggle('is-off', !tick.checked);
        for (const radio of radios) radio.disabled = !tick.checked;
        pairsSummary();
      };
      row.classList.toggle('is-off', !item.checked);
      const body = el('div', undefined, 'duplicate-pair-body');
      body.append(both, el('p', (item.suggested ? '理由：' : '') + item.reason, 'duplicate-reason'), keep);
      row.append(tick, body);
      return row;
    }));
    pairsSummary();
  }
  function pairsSummary() {
    const {items} = pairs_, n = items.filter(i => i.checked).length;
    $('duplicates-summary').textContent = !n ? (items.length > 1 ? `不合并，${items.length} 组都记为不是重复` : '不合并，记为不是重复') : n === items.length ? `合并全部 ${n} 组` : `合并 ${n} 组，其余 ${items.length - n} 组记为不是重复`;
  }
  // What the latest check did, and its steps.
  function drawCheck(check) {
    const box = $('duplicates-agent'), agent = check?.agent;
    box.replaceChildren(); box.hidden = !agent;
    if (!agent) return;
    if (agent.status === 'skipped') box.append(el('p', agent.note, 'helper'));
    else if (agent.note) box.append(el('p', '知识点去重 Agent：' + agent.note, 'helper'));
    const trace = window.agentTrace?.render(agent.record, {title: '知识点去重 Agent 处理过程'});
    if (trace) box.append(trace);
  }
  async function openPairs() {
    const courseId = scope.courseId();
    if (courseId == null) return;
    try {
      const d = await api(`/api/courses/${courseId}/knowledge/duplicates`);
      if (courseId !== scope.courseId()) return;
      if (!d.pairs.length) { say('没有待处理的疑似重复。'); await refresh(); return; }
      pairs_ = {courseId, items: d.pairs.map(p => ({...p, checked: p.suggested, keep: 'other'}))};
      const flagged = d.pairs.filter(p => p.suggested).length, guessed = d.pairs.length - flagged;
      $('duplicates-meta').textContent = [
        flagged ? `知识点去重 Agent 标出 ${flagged} 组意思相同、名称不同的知识点，默认勾选。` : '',
        guessed ? `${flagged ? '另有' : '共'} ${guessed} 组只是名称相近、没有经过 Agent 判断，默认不勾选。` : '',
        '请逐组核对。'].join('');
      drawCheck(d.check);
      $('duplicates-status').textContent = '';
      drawPairs();
      if (!repeats.open) repeats.showModal();
    } catch (e) { say(e.message, true); }
  }
  async function decide(all) {
    if (!pairs_) return;
    const buttons = ['duplicates-submit', 'duplicates-dismiss', 'duplicates-later'].map(id => $(id));
    if (buttons[0].disabled) return;
    const decisions = pairs_.items.map(i => ({id: i.id, action: !all && i.checked ? 'merge' : 'dismiss', keep: i.keep}));
    for (const b of buttons) b.disabled = true;
    $('duplicates-status').textContent = '正在处理…';
    try {
      const d = await api(`/api/courses/${pairs_.courseId}/knowledge/duplicates`, json('POST', {decisions}));
      repeats.close();
      const text = [d.merged ? `合并了 ${d.merged} 组` : '', d.dismissed ? `${d.dismissed} 组记为不是重复` : ''].filter(Boolean).join('，') || '没有需要处理的';
      say(`疑似重复已处理：${text}。`);
      window.ui?.toast(`疑似重复已处理：${text}`);
      await refresh();
    } catch (e) { $('duplicates-status').textContent = e.message; }
    finally { for (const b of buttons) b.disabled = false; }
  }
  $('duplicates-all').onclick = () => { if (pairs_) { for (const i of pairs_.items) i.checked = true; drawPairs(); } };
  $('duplicates-clear').onclick = () => { if (pairs_) { for (const i of pairs_.items) i.checked = false; drawPairs(); } };
  $('duplicates-submit').onclick = () => decide(false);
  $('duplicates-dismiss').onclick = () => decide(true);
  $('duplicates-later').onclick = () => repeats.close();
  $('duplicates-close').onclick = () => repeats.close();

  window.courseKnowledge = {
    load, refresh, uploadStatus, recognize, review, duplicates: openPairs,
    points: () => library.courseId === scope.courseId() ? library.points : [],
  };
  window.addEventListener('knowledge-changed', drawLibrary);
  window.addEventListener('hashchange', () => { if (onTab()) refresh().catch(e => say(e.message, true)); });
  window.addEventListener('scope-changed', event => {
    if (event.detail === 'refresh') return;
    editingPoint = null; library = empty(); watching = null; offer = false;
    refresh().catch(() => {});
  });
  scope.ready.then(() => refresh()).catch(() => {});
})();
