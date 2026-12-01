/* Lesson design review. The design is a finished run, not a lecture: the teacher reads it, changes
   times, focus or problems, or asks for another attempt; confirming starts the writing job. */
(() => {
let state = null, working = false;
const dialog = $('design-dialog');
const lines = value => value.split('\n').map(line => line.trim()).filter(Boolean);
function message(text, problems) {
  $('design-error').replaceChildren(document.createTextNode(text || ''), ...((problems || []).length ? [el('ul')] : []));
  for (const problem of problems || []) $('design-error').lastChild.append(el('li', problem));
  $('design-error').hidden = !text;
}
function lock(value) {
  working = value;
  for (const node of dialog.querySelectorAll('button, input, textarea')) node.disabled = value;
}
function total() {
  const sum = [...$('design-minutes').querySelectorAll('input')].reduce((n, input) => n + (Number(input.value) || 0), 0);
  const off = state.duration && sum !== state.duration;
  $('design-total').textContent = `合计 ${sum} 分钟` + (state.duration ? `，授课时长 ${state.duration} 分钟` + (off ? '，两者不一致' : '') : '');
  $('design-total').classList.toggle('design-total-off', Boolean(off));
}
// What came of the design once it was confirmed or redone. The design then only reads: confirming it again
// would write the same lecture a second time.
const FOLLOWED = {
  confirmed: {done: ['这份课堂设计已确认，教师详案已写好。', '打开讲义'], live: ['这份课堂设计已确认，正在按它写教师详案。', '查看进度']},
  revised: {done: ['这份课堂设计已按意见重做，请在新版上确认或修改。', '打开新版设计'], live: ['正在按意见重做这份课堂设计。', '查看进度']},
};
function drawDone(done) {
  $('design-done').hidden = !done;
  $('design-title').textContent = done ? '课堂设计' : '确认课堂设计';
  for (const node of [$('design-check'), $('design-redo'), $('design-confirm')]) node.hidden = Boolean(done);
  for (const node of dialog.querySelectorAll('.design-edit input, .design-edit textarea')) node.readOnly = Boolean(done);
  if (!done) return;
  const [text, label] = FOLLOWED[done.kind][done.status === 'succeeded' ? 'done' : 'live'];
  const button = el('button', label, 'primary');
  button.type = 'button';
  button.onclick = () => {
    if (done.status !== 'succeeded') return follow({id: done.job_id});
    if (done.kind === 'revised') return open(done.run_id).catch(e => message(e.message));
    dialog.close();
    if (typeof openWorkspacePage === 'function') openWorkspacePage('workbench');
    window.openLecture?.(done.lecture_id);
  };
  $('design-done').replaceChildren(el('p', text), button);
}
function draw(data) {
  state = data;
  const design = data.design;
  $('design-note').textContent = `${data.topic} · ${data.warning}`;
  $('design-preview').replaceChildren(renderMarkdown(data.preview));
  $('design-reminders').replaceChildren(...data.reminders.map(text => el('li', text)));
  $('design-reminders').hidden = !data.reminders.length;
  $('design-minutes').replaceChildren(...design.segments.map(segment => {
    const row = el('label', undefined, 'design-minutes-row'), input = el('input');
    input.type = 'number'; input.min = 1; input.max = 180; input.step = 1; input.value = segment.minutes;
    input.oninput = total;
    row.append(el('span', `${data.kinds[segment.kind]}：${segment.title}` + (segment.focus ? '（重点）' : '')), input);
    return row;
  }));
  $('design-key').value = design.focus.key_points.join('\n');
  $('design-hard').value = design.focus.difficulties.join('\n');
  $('design-skip').value = design.focus.not_today.join('\n');
  $('design-items').replaceChildren(...design.items.map(item => {
    const box = el('div', undefined, 'design-item'), stem = el('textarea'), answer = el('textarea');
    stem.rows = 3; stem.value = item.stem; stem.dataset.field = 'stem';
    answer.rows = 2; answer.value = item.answer; answer.dataset.field = 'answer';
    box.dataset.item = item.id;
    box.append(el('label', `${data.labels[item.id]} 题干`), stem, el('label', `${data.labels[item.id]} 答案`), answer);
    return box;
  }));
  total();
  drawDone(data.follow_up);
}
// The design as edited in the form; everything the form does not show is kept as it was.
function collect() {
  const design = structuredClone(state.design);
  [...$('design-minutes').querySelectorAll('input')].forEach((input, index) => { design.segments[index].minutes = Number(input.value); });
  design.focus.key_points = lines($('design-key').value);
  design.focus.difficulties = lines($('design-hard').value);
  design.focus.not_today = lines($('design-skip').value);
  for (const box of $('design-items').children) {
    const item = design.items.find(entry => entry.id === box.dataset.item);
    item.stem = box.querySelector('[data-field=stem]').value;
    item.answer = box.querySelector('[data-field=answer]').value;
  }
  return design;
}
const post = (path, body) => api(`/api/lesson-designs/${state.id}/${path}`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
async function open(runId) {
  message(''); $('design-progress').textContent = ''; $('design-feedback').value = '';
  const data = await api('/api/lesson-designs/' + runId);
  draw(data);
  if (!dialog.open) dialog.showModal();
  dialog.querySelector('.dialog-body').scrollTop = 0;
}
async function act(label, work) {
  if (working || !state) return;
  message(''); lock(true); $('design-progress').textContent = label;
  try { await work(); }
  catch (e) {
    // Confirmed or redone meanwhile (another window, an older list): show what came of it instead.
    if (e.status === 409) await open(state.id).catch(() => {});
    message(e.message, e.problems); $('design-progress').textContent = '';
  }
  finally { lock(false); }
}
async function follow(job) {
  dialog.close();
  await refreshWorkspaceJobs().catch(() => {});
  await window.watchLectureJob(job.id);
}
$('design-check').onclick = () => act('正在检查修改…', async () => {
  draw(await post('check', {design: collect()}));
  $('design-progress').textContent = state.reminders.length ? '修改已应用，仍有提醒，见上方。' : '修改已应用，未发现结构问题；内容仍需教师判断。';
});
$('design-confirm').onclick = () => act('正在提交…', async () => follow(await post('expand', {design: collect()})));
$('design-revise').onclick = () => act('正在提交…', async () => {
  const note = $('design-feedback').value.trim();
  if (!note) throw new Error('请先填写修改意见。');
  await follow(await post('revise', {note, design: collect()}));
});
$('close-design').onclick = () => { if (!working) dialog.close(); };
dialog.addEventListener('cancel', event => { if (working) event.preventDefault(); });
// The home page and the lecture page point at designs left open; closing the dialog may change that.
dialog.addEventListener('close', () => window.dispatchEvent(new Event('designs-changed')));
// Designed lessons always use LaTeX and program-drawn figures; the review switch only applies to them.
function syncMode() {
  const designed = $('generation-mode').value === 'designed-v1';
  $('lecture-format').disabled = designed;
  if (designed) $('lecture-format').value = 'rich-v1';
  $('design-review').disabled = !designed;
}
$('generation-mode').addEventListener('change', syncMode);
window.addEventListener('lecture-version-changed', syncMode);
syncMode();
window.openDesignReview = open;
})();
