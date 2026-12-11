// Editing a deck online, segment by segment: move, skip in the slide show, delete, edit the text, ask the model
// to change a segment or the whole deck, aim for a number of pages. Every change is saved as a new version and
// laid out again by the program, so the pages shown here are read back from the file the download returns.
// Text from the deck is always set as text, never as HTML.
(() => {
const KINDS = {warmup:'前测与回顾', intro:'导入', concept:'新授', example:'例题', practice:'当堂练习', summary:'小结', homework:'课后作业'};
const LEVELS = {basic:'基础', advanced:'提高'};
const JOB_LABELS = {queued:'排队中', running:'模型修改中'};
let deck = null, key = null, token = 0, working = false, candidate = null, onState = null;
const root = () => $('ppt-editor');
const copy = value => JSON.parse(JSON.stringify(value));

function status(text) { const node = root().querySelector('.ppt-editor-status'); if(node) node.textContent = text; }
function setBusy(value) {
  working = value;
  root().querySelectorAll('button,select,textarea,input').forEach(node => { if(!node.dataset.keep) node.disabled = value; });
}
function openForm(item, form) {
  item.querySelector('.ppt-editor-form')?.remove(); item.classList.add('is-editing'); item.append(form);
  form.scrollIntoView({block:'start'});
  form.querySelector('input,textarea')?.focus({preventScroll:true});
}
function button(text, onclick, cls = 'secondary') {
  const node = el('button', text, cls); node.type = 'button';
  node.onclick = () => { if(!working) onclick(); };
  return node;
}
function stateUrl() {
  const query = new URLSearchParams();
  if(key.run) query.set('run', key.run);
  if(key.template) query.set('template', key.template);
  return `/api/lectures/${key.lecture}/slide-deck?${query}`;
}

async function open(lecture, run = null, template = null, callback = null) {
  key = {lecture, run, template}; onState = callback; candidate = null;
  const mine = ++token;
  root().hidden = false;
  root().replaceChildren(el('p', '正在排版课件…', 'helper ppt-editor-status'));
  try {
    const data = await api(stateUrl());
    if(mine === token) draw(data);
  } catch(e) { if(mine === token) status(e.message); throw e; }
}
function close() { token++; deck = null; key = null; candidate = null; root().hidden = true; root().replaceChildren(); }
async function reload(message) {
  const mine = ++token;
  const data = await api(stateUrl());
  if(mine !== token) return;
  draw(data); if(message) status(message);
}

// ------------------------------------------------------------ saving
async function save(segments, pages, message, note = '') {
  if(!deck || working) return;
  const mine = ++token;
  setBusy(true); status('正在保存并重新排版…');
  try {
    const data = await api(`/api/lectures/${key.lecture}/slide-deck/versions`, {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({run_id:key.run, base_version:deck.version?.id ?? null, segments, pages, template:key.template, note})});
    if(mine !== token) return;
    draw(data); status(message || '已保存为新版本。');
  } catch(e) {
    if(mine !== token) return;
    setBusy(false); status(e.message);
    if(e.status === 409) reload(e.message).catch(() => {});
  }
}
async function restore(version) {
  if(!deck || working) return;
  const mine = ++token;
  setBusy(true); status('正在恢复…');
  try {
    const data = await api(`/api/lectures/${key.lecture}/slide-deck/versions`, {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({run_id:key.run, base_version:deck.version?.id ?? null, restore:version, template:key.template})});
    if(mine === token) { draw(data); status(version ? '已恢复到所选版本（另存为新版本）。' : '已恢复原稿（另存为新版本，之前的版本还在历史里）。'); }
  } catch(e) { if(mine === token) { setBusy(false); status(e.message); } }
}
const segmentsNow = () => copy(deck.segments);
const pagesNow = () => deck.target ?? null;

function move(index, step) {
  const segments = segmentsNow(); const [entry] = segments.splice(index, 1); segments.splice(index + step, 0, entry);
  save(segments, pagesNow(), `已把「${entry.title}」${step < 0 ? '上移' : '下移'}。`, `${step < 0 ? '上移' : '下移'}「${entry.title}」`);
}
function toggleHidden(index) {
  const segments = segmentsNow(); segments[index].hidden = !segments[index].hidden;
  const name = segments[index].title, skipped = segments[index].hidden;
  save(segments, pagesNow(), skipped ? `「${name}」的页面留在文件里，放映时跳过。` : `「${name}」恢复放映。`,
       skipped ? `「${name}」放映时跳过` : `「${name}」恢复放映`);
}
function remove(index) {
  const segments = segmentsNow(); const [entry] = segments.splice(index, 1);
  save(segments, pagesNow(), `已删除「${entry.title}」，可在下面「已删除的环节」里恢复。`, `删除「${entry.title}」`);
}
function bringBack(entry) {
  const segments = segmentsNow();
  const order = deck.base_order, rank = id => order.indexOf(id);
  const at = segments.findIndex(other => rank(other.id) > rank(entry.id));
  segments.splice(at < 0 ? segments.length : at, 0, copy(entry));
  save(segments, pagesNow(), `已恢复「${entry.title}」（按原来的内容）。`, `恢复「${entry.title}」`);
}

// ------------------------------------------------------------ the model's changes
async function feedback(segment, instruction) {
  if(!deck || working) return;
  if(!instruction.trim()) { status('请先写下修改意见。'); return; }
  setBusy(true); status('正在提交修改意见…');
  try {
    const job = await api(`/api/lectures/${key.lecture}/slide-deck/feedback`, {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({run_id:key.run, base_version:deck.version?.id ?? null, segment, instruction})});
    await watch(job.id);
  } catch(e) { setBusy(false); status(e.message); }
}
async function watch(jobId) {
  const mine = token;
  setBusy(true);
  try {
    while(mine === token) {
      const job = await api('/api/jobs/' + jobId);
      if(mine !== token) return;
      if(job.confirmation_pending) throw new Error('任务状态待确认，请到「记录 → 讲义记录 → 后台任务」核查后恢复。');
      if(job.status === 'succeeded') { await showCandidate(job.run_id); return; }
      if(['failed', 'interrupted', 'cancelled'].includes(job.status)) throw new Error((job.error_message || '这次修改没有完成') + ' 课件保持不变。');
      status(`${JOB_LABELS[job.status] || job.status}${job.status === 'queued' ? ' · 等待位置 ' + job.queue_position : ''}。关闭窗口后可从「记录 → 讲义记录 → 后台任务」恢复。`);
      await new Promise(resolve => setTimeout(resolve, 1200));
    }
  } catch(e) { if(mine === token) { setBusy(false); status(e.message); } }
}
function lines(segment, names) {
  const result = [segment.title];
  segment.points.forEach(point => result.push('· ' + point));
  if(segment.ask) result.push('提问：' + segment.ask);
  segment.notes.forEach(note => result.push('笔记：' + note.text + (note.answer ? `（答：${note.answer}）` : '')));
  segment.items.forEach(item => {
    result.push(`${names[item.id] || '新题'}　${item.stem}`);
    item.steps.forEach((step, n) => result.push(`　${n + 1}. ${step.do}` + (step.why ? `（${step.why}）` : '')));
    result.push('　答案：' + item.answer);
  });
  if(segment.hidden) result.push('（放映时跳过）');
  return result;
}
// Formulas as the lecture page shows them (app.js's inline renderer, KaTeX), plain text where it is not loaded.
function rendered(tag, text) {
  if(typeof inline !== 'function') return el(tag, text);
  const node = el(tag); inline(node, text, 0, false); return node;
}
function sideOf(title, segments, names) {
  const box = el('section'); box.append(el('h4', title));
  const body = el('div', undefined, 'ppt-edit-preview');
  if(!segments.length) body.append(el('p', '（已删除）'));
  segments.forEach(segment => { const part = el('div'); lines(segment, names).forEach((text, n) => part.append(rendered(n ? 'p' : 'h5', text))); body.append(part); });
  box.append(body); return box;
}
async function showCandidate(runId) {
  const mine = token;
  const data = await api('/api/slide-feedback/' + runId);
  if(mine !== token) return;
  if(data.state !== 'pending') { await reload(data.state === 'accepted' ? '这次修改已采用。' : '这次修改已放弃，课件保持不变。'); return; }
  candidate = data;
  const panel = root().querySelector('.ppt-editor-candidate');
  panel.hidden = false;
  const rows = el('div', undefined, 'ppt-editor-compare');
  if(!data.changed.length && !data.moved) rows.append(el('p', '模型没有改动任何内容。', 'helper'));
  data.changed.forEach(id => {
    const before = data.before.filter(entry => entry.id === id), after = data.after.filter(entry => entry.id === id);
    const row = el('div', undefined, 'ppt-editor-compare-row');
    row.append(sideOf('修改前', before, data.names_before), sideOf('修改后', after, data.names_after)); rows.append(row);
  });
  if(data.moved) rows.append(el('p', '环节顺序也有调整。', 'helper'));
  const decisions = el('div', undefined, 'ppt-editor-decisions');
  decisions.append(button('采用并保存新版本', () => decide('accept'), 'primary'), button('放弃这次修改', () => decide('discard')));
  panel.replaceChildren(el('h4', data.segment ? '模型的修改稿（这一段）' : '模型的修改稿（整份课件）'), el('p', '意见：' + data.instruction, 'helper'), rows, decisions);
  setBusy(false);
  status('修改稿已就绪：先对比，再决定是否采用。采用后另存为新版本，现在的版本保留在历史里。');
  panel.scrollIntoView({block:'nearest'});
}
async function decide(action) {
  if(!candidate || working) return;
  const chosen = candidate;
  setBusy(true);
  try {
    await api(`/api/slide-feedback/${chosen.id}/${action}`, {method:'POST'});
    candidate = null;
    await reload(action === 'accept' ? '已采用模型的修改，另存为新版本。' : '已放弃这次修改，课件保持不变。');
    if(action === 'accept') window.ui?.toast('已保存为新版本');
  } catch(e) { setBusy(false); status(e.message); }
}

// ------------------------------------------------------------ editing one segment
function field(label, value, multiline = false, max = 800) {
  const wrap = el('label', undefined, 'ppt-editor-field'); wrap.append(el('span', label));
  const input = el(multiline ? 'textarea' : 'input'); input.value = value || ''; input.maxLength = max;
  if(multiline) input.rows = Math.min(8, Math.max(2, String(value || '').split('\n').length + 1));
  wrap.append(input); wrap.input = input; return wrap;
}
function stepRow(step, list) {
  const row = el('div', undefined, 'ppt-editor-step');
  const doing = el('input'); doing.value = step.do || ''; doing.placeholder = '这一步做什么'; doing.maxLength = deck.limits.do;
  const why = el('input'); why.value = step.why || ''; why.placeholder = '依据（选填）'; why.maxLength = deck.limits.why;
  row.append(doing, why, button('删', () => row.remove()));
  row.read = () => ({do:doing.value, why:why.value});
  list.append(row); return row;
}
function itemBox(item, names, segment) {
  const box = el('fieldset', undefined, 'ppt-editor-item');
  box.append(el('legend', item.id ? (names[item.id] || item.id) : '新增题目'));
  const title = field('题目名（选填）', item.title, false, deck.limits.item_title);
  const stem = field('题干', item.stem, true, deck.limits.stem);
  const steps = el('div', undefined, 'ppt-editor-steps'); steps.append(el('span', '解答步骤' + (item.role === 'example' ? '' : '（选填）')));
  const list = el('div'); steps.append(list);
  item.steps.forEach(step => stepRow(step, list));
  steps.append(button('添加步骤', () => stepRow({}, list)));
  const answer = field('答案', item.answer, false, deck.limits.answer);
  const check = field('检验（选填）', item.check, false, deck.limits.check);
  const mistake = field('易错（选填）', item.mistake, false, deck.limits.mistake);
  const level = el('select'); Object.entries(LEVELS).forEach(([value, name]) => { const option = el('option', name); option.value = value; level.append(option); });
  level.value = item.level || 'basic';
  const levelWrap = el('label', undefined, 'ppt-editor-field'); levelWrap.append(el('span', '难度'), level);
  box.append(title, stem, steps, answer, check, mistake);
  if(['practice', 'homework', 'warmup'].includes(item.role || segment.kind)) box.append(levelWrap);
  box.append(button('删除这道题', () => box.remove()));
  box.read = () => ({id:item.id || '', role:item.role, level:level.value, title:title.input.value, stem:stem.input.value,
    steps:[...list.children].map(row => row.read()).filter(step => step.do.trim()), answer:answer.input.value,
    check:check.input.value, mistake:mistake.input.value});
  return box;
}
function noteBox(note, list) {
  const row = el('div', undefined, 'ppt-editor-note');
  const text = field('笔记（用 ____ 表示学生要填的空）', note.text, true, deck.limits.note);
  const answer = field('空里的答案（几个空用「；」隔开）', note.answer, false, deck.limits.note_answer);
  row.append(text, answer, button('删除这条笔记', () => row.remove()));
  row.read = () => ({text:text.input.value, answer:answer.input.value});
  list.append(row); return row;
}
function editor(segment, index, host) {
  const form = el('form', undefined, 'ppt-editor-form');
  const title = field('标题', segment.title, false, deck.limits.title);
  form.append(title);
  let points = null, ask = null;
  if(segment.screen || segment.kind === 'summary') {
    points = field(segment.kind === 'summary' ? '小结要点（每行一条）' : '屏幕上的要点（每行一条）', segment.points.join('\n'), true, 2400);
    form.append(points);
  }
  if(!['summary', 'homework'].includes(segment.kind)) { ask = field('向全班提的问题（选填）', segment.ask, false, deck.limits.ask); form.append(ask); }
  const notes = el('div', undefined, 'ppt-editor-notes');
  if(segment.notes.length) { notes.append(el('h5', '学案笔记')); segment.notes.forEach(note => noteBox(note, notes)); form.append(notes); }
  const items = el('div', undefined, 'ppt-editor-items');
  segment.items.forEach(item => items.append(itemBox(item, deck.names, segment)));
  form.append(items);
  if(segment.items.length || ['warmup', 'practice', 'homework', 'example'].includes(segment.kind)) {
    const role = segment.items[0]?.role || {warmup:'warmup', example:'example', homework:'homework'}[segment.kind] || 'practice';
    form.append(button('添加题目', () => items.append(itemBox({id:'', role, level:'basic', title:'', stem:'', steps:role === 'example' ? [{do:'', why:''}] : [], answer:'', check:'', mistake:''}, deck.names, segment))));
  }
  form.append(el('p', '公式写在 $…$ 里，例如 $\\frac{1}{2}$、$P(A\\mid B)$。保存后会重新排版，页数可能变化。', 'helper'));
  const actions = el('div', undefined, 'ppt-editor-actions');
  const submit = el('button', '保存这一段', 'primary'); submit.type = 'submit';
  actions.append(submit, button('取消', () => { form.remove(); host.classList.remove('is-editing'); }));
  form.append(actions);
  form.onsubmit = event => {
    event.preventDefault(); if(working) return;
    const segments = segmentsNow();
    segments[index] = {...segments[index], title:title.input.value,
      points:points ? points.input.value.split('\n').map(line => line.trim()).filter(Boolean) : segments[index].points,
      ask:ask ? ask.input.value : segments[index].ask,
      notes:[...notes.querySelectorAll('.ppt-editor-note')].map(row => row.read()),
      items:[...items.children].map(box => box.read())};
    const name = title.input.value || segment.title;
    save(segments, pagesNow(), `已保存「${name}」。`, `修改「${name}」`);
  };
  return form;
}
function askBox(segment, host) {
  const form = el('form', undefined, 'ppt-editor-form');
  const text = field(`对「${segment.title}」的修改意见`, '', true, 1500);
  text.input.placeholder = '例如：换一道数据更简单的练习；把第 2 步的依据写清楚；要点压成三条。';
  const actions = el('div', undefined, 'ppt-editor-actions');
  const submit = el('button', '让模型按意见修改这一段', 'primary'); submit.type = 'submit';
  actions.append(submit, button('取消', () => { form.remove(); host.classList.remove('is-editing'); }));
  form.append(text, el('p', '模型只修改这一段，其他部分不变；修改后先对比，再决定是否采用。', 'helper'), actions);
  form.onsubmit = event => { event.preventDefault(); feedback(segment.id, text.input.value); };
  return form;
}

// ------------------------------------------------------------ drawing
function picture(page) {
  const node = window.slidePicture ? window.slidePicture(page.svg, `第 ${page.number} 页：${page.title}`) : null;
  const frame = el('figure', undefined, 'ppt-editor-page' + (page.hidden ? ' is-hidden' : ''));
  if(node) frame.append(node); else frame.append(el('p', page.title));
  frame.append(el('figcaption', `第 ${page.number} 页` + (page.hidden ? ' · 放映时跳过' : '')));
  return frame;
}
function pagesOf(segment) {
  return deck.pages.filter(page => page.segment === segment.id || (segment.id === 'homework' && !page.segment && page.layout === 'homework'));
}
function fitText() {
  const fit = deck.fit;
  let text = `现在放映 ${deck.visible} 页（共 ${deck.pages.length} 页）。`;
  if(fit.fewest && fit.fewest < fit.most) text += `按内容排 ${fit.most} 页，最少可压缩到 ${fit.fewest} 页。`;
  if(deck.target && deck.visible > deck.target) text += `目标约 ${deck.target} 页仍无法达到，可删除部分环节，或设为放映时跳过。`;
  return text;
}
function draw(data) {
  deck = data; candidate = null;
  const bar = el('div', undefined, 'ppt-editor-bar');
  const target = el('select'); target.setAttribute('aria-label', '目标页数');
  const unlimited = el('option', '页数不限（按内容排）'); unlimited.value = ''; target.append(unlimited);
  const low = Math.max(3, Math.min(data.fit.fewest || data.visible, data.target || 99)), high = Math.max(data.fit.most, data.visible);
  for(let n = low; n <= high; n++) { const option = el('option', `压缩到约 ${n} 页`); option.value = String(n); target.append(option); }
  target.value = data.target ? String(data.target) : '';
  target.onchange = () => save(segmentsNow(), target.value ? Number(target.value) : null,
    target.value ? `已按约 ${target.value} 页重新排版。` : '已按内容重新排版。', target.value ? `压缩到约 ${target.value} 页` : '页数不限');
  const pages = el('label', undefined, 'ppt-editor-target'); pages.append(el('span', '页数'), target);
  bar.append(pages, el('span', fitText(), 'helper ppt-editor-fit'));
  if(data.fit.steps.length) bar.append(el('p', '为压缩页数：' + data.fit.steps.join('；') + '。', 'helper ppt-editor-steps-taken'));
  const history = el('div', undefined, 'ppt-editor-history');
  if(data.versions.length) {
    const versions = el('select'); versions.setAttribute('aria-label', '历史版本');
    data.versions.forEach((entry, n) => {
      const option = el('option', `${n ? '' : '当前 · '}版本 #${entry.id} · ${new Date(entry.created_at).toLocaleString('zh-CN', {hour12:false})}${entry.note ? ' · ' + entry.note : ''}`);
      option.value = String(entry.id); versions.append(option);
    });
    history.append(versions, button('恢复所选版本', () => { if(Number(versions.value) !== data.version?.id) restore(Number(versions.value)); else status('所选的就是当前版本。'); }),
                   button('恢复原稿', () => restore(0)));
  } else history.append(el('span', data.handout ? '尚未修改：课件与学案、教师用书完全一致。' : '尚未修改。', 'helper'));
  const whole = el('form', undefined, 'ppt-editor-whole');
  const text = el('textarea'); text.rows = 2; text.maxLength = 1500; text.setAttribute('aria-label', '对整份课件的修改意见');
  text.placeholder = '对整份课件的意见，例如：练习太多，留两道；导入换成生活中的例子；每页文字再少一些。';
  const ask = el('button', '让模型按意见修改整份课件', 'secondary'); ask.type = 'submit';
  whole.append(text, ask);
  whole.onsubmit = event => { event.preventDefault(); feedback(null, text.value); };
  const candidatePanel = el('section', undefined, 'ppt-editor-candidate'); candidatePanel.hidden = true;
  const list = el('ol', undefined, 'ppt-editor-segments');
  const cover = deck.pages.filter(page => page.layout === 'cover');
  if(cover.length) { const item = el('li', undefined, 'ppt-editor-segment is-cover'); const head = el('div', undefined, 'ppt-editor-head'); head.append(el('strong', '封面')); item.append(head); const row = el('div', undefined, 'ppt-editor-pages'); cover.forEach(page => row.append(picture(page))); item.append(row); list.append(item); }
  data.segments.forEach((segment, index) => {
    const item = el('li', undefined, 'ppt-editor-segment' + (segment.hidden ? ' is-hidden' : ''));
    item.dataset.segment = segment.id;
    const head = el('div', undefined, 'ppt-editor-head');
    head.append(el('span', `${index + 1}. ${KINDS[segment.kind] || segment.kind}`, 'ppt-editor-kind'), el('strong', segment.title));
    const changed = data.changed[segment.id];
    if(changed) { const badge = el('span', data.handout ? '与学案不同' : '已修改', 'ppt-editor-badge is-changed'); badge.title = changed.join('、'); head.append(badge); }
    if(segment.hidden) head.append(el('span', '放映时跳过', 'ppt-editor-badge'));
    const tools = el('div', undefined, 'ppt-editor-tools');
    const up = button('上移', () => move(index, -1)); up.disabled = index === 0; up.dataset.edge = index === 0 ? '1' : '';
    const down = button('下移', () => move(index, 1)); down.disabled = index === data.segments.length - 1; down.dataset.edge = index === data.segments.length - 1 ? '1' : '';
    tools.append(up, down, button(segment.hidden ? '恢复放映' : '放映时跳过', () => toggleHidden(index)),
                 button('删除', () => remove(index)),
                 button('编辑', () => openForm(item, editor(segment, index, item))),
                 button('交给模型修改', () => openForm(item, askBox(segment, item))));
    head.append(tools); item.append(head);
    const row = el('div', undefined, 'ppt-editor-pages');
    const shown = pagesOf(segment);
    if(shown.length) shown.forEach(page => row.append(picture(page)));
    else row.append(el('p', '这一段没有放到页面上的内容。', 'helper'));
    item.append(row);
    if(changed) item.append(el('p', (data.handout ? '与学案不同：' : '已修改：') + changed.join('、'), 'helper ppt-editor-changed'));
    list.append(item);
  });
  const parts = [bar, history, whole, el('p', '', 'helper ppt-editor-status'), candidatePanel, list];
  if(data.removed.length) {
    const gone = el('details', undefined, 'ppt-editor-removed');
    gone.append(el('summary', `已删除的环节（${data.removed.length}）`));
    data.removed.forEach(entry => { const row = el('div'); const kind = KINDS[entry.kind] || entry.kind; row.append(el('span', kind === entry.title ? kind : `${kind} · ${entry.title}`), button('恢复', () => bringBack(entry))); gone.append(row); });
    parts.push(gone);
  }
  root().replaceChildren(...parts);
  setBusy(false);
  root().querySelectorAll('button[data-edge="1"]').forEach(node => { node.disabled = true; });
  onState?.(data);
}
window.slideEditor = {open, close, watch: async (jobId, lecture, run, template, callback) => { await open(lecture, run, template, callback); await watch(jobId); },
                      get state() { return deck; }};
})();
