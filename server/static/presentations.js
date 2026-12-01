// Model content is always displayed as text, never HTML.
(() => {
const dialog = $('ppt-dialog');
const openButton = el('button', '生成授课 PPT', 'secondary');
openButton.id = 'open-ppt'; openButton.type = 'button'; openButton.disabled = true;
$('outputs-slides-actions').append(openButton);
const labels = {queued:'排队中', running:'生成中', succeeded:'课件已生成', failed:'失败', interrupted:'已中断', cancelled:'已取消'};
const kinds = {cover:'封面', concept:'概念讲解', example:'例题', question:'课堂练习', summary:'总结'};
let source = null, working = false, session = 0;
let templates = [];
let currentDeck = null, editWorking = false, editToken = 0, pendingEdit = null;
let designFor = null;   // the designed lecture whose slides the dialog shows, built from the design without a model
const editStatus = text => { $('ppt-edit-status').textContent = text; };
function editBusy(value) {
  editWorking = value;
  for(const id of ['ppt-edit-page','ppt-edit-instruction','ppt-edit-generate']) $(id).disabled = value;
  $('ppt-submit').disabled = value || working || !source;
  document.querySelectorAll('.ppt-page-tools button').forEach(button => { button.disabled = value; });
}
function clearCandidate() {
  pendingEdit = null;
  $('ppt-edit-comparison').hidden = true; $('ppt-edit-decisions').hidden = true;
  $('ppt-edit-before').replaceChildren(); $('ppt-edit-after').replaceChildren();
}
// A deck written as teaching beats (v4) is edited one beat at a time; an older deck one page at a time.
const byBeat = () => Boolean(currentDeck?.deck?.beats);
const partName = number => byBeat() ? `第 ${number} 段` : `第 ${number} 页`;
function selectEditPage(page) {
  $('ppt-edit-page').value = String(page);
  document.querySelectorAll('#ppt-preview .ppt-page').forEach(node => node.classList.toggle('is-edit-target', Number(node.dataset.part) === page));
}
function showTemplate() {
  const item = templates.find(t => t.id === $('ppt-template').value);
  const preview = $('ppt-template-preview');
  preview.hidden = !item;
  if(item) {
    preview.src = item.preview_url;
    preview.alt = item.name + '样例预览';
    $('ppt-template-hint').textContent = item.semantic
      ? `${item.description}。按内容安排概念、推导、对比、表格和练习。最终排版请查看下载文件。`
      : `传统母版，原始比例 ${(item.width/item.height).toFixed(2)}:1。网页为内容预览，下载文件应用此母版。`;
  }
}
async function loadTemplates(selected) {
  if(!templates.length) {
    const data = await api('/api/presentation-templates');
    templates = data.templates;
    $('ppt-template').replaceChildren(...templates.map(item => {
      const option = el('option', item.name); option.value = item.id; return option;
    }));
  }
  if(selected && templates.some(t => t.id === selected)) $('ppt-template').value = selected;
  showTemplate();
}
$('ppt-template').onchange = showTemplate;
// A lecture written from a lesson design gets its slides laid out from the same design; the model form stays one click away.
function designLink() {
  if(designFor) $('ppt-design-download').href = `/api/lectures/${designFor}/lesson-slides/download?` + new URLSearchParams({template:$('ppt-design-template').value});
}
function showDesign(lectureId) {
  designFor = lectureId;
  $('ppt-design').hidden = !lectureId; $('ppt-form').hidden = Boolean(lectureId);
  $('ppt-design-model').textContent = '改用模型改编';
  if(!lectureId) $('ppt-design-outline').replaceChildren();
}
// A page picture the server read back from the downloaded file. Parsed as SVG, never as HTML; scripts, event
// handlers and links other than the template's own pictures are dropped before it reaches the page.
function svgNode(markup, label) {
  if(typeof markup !== 'string') return null;
  const doc = new DOMParser().parseFromString(markup, 'image/svg+xml');
  const root = doc.documentElement;
  if(root.nodeName !== 'svg' || doc.querySelector('parsererror')) return null;
  root.querySelectorAll('script,foreignObject,iframe,a').forEach(node => node.remove());
  for(const node of [root, ...root.querySelectorAll('*')]) {
    for(const attr of [...node.attributes]) {
      const link = /href$/i.test(attr.name), safe = /^(data:image\/(png|jpeg|gif);base64,|\/api\/presentation-templates\/[\w-]+\/media\/)/.test(attr.value);
      if(/^on/i.test(attr.name) || (link && !safe)) node.removeAttribute(attr.name);
    }
  }
  const node = document.importNode(root, true);
  node.setAttribute('class', 'ppt-svg'); node.setAttribute('aria-label', label);
  return node;
}
function drawOutline(data) {
  $('ppt-design-outline').replaceChildren(...data.pages.map(page => {
    const item = el('li', undefined, page.hidden ? 'is-hidden' : '');
    item.append(el('span', page.hidden ? '最后一页 · 放映时隐藏' : `第 ${page.number} 页 · ${page.heading}`, 'ppt-design-page'));
    const picture = svgNode(page.svg, `第 ${page.number} 页：${page.title}`);
    if(picture) item.append(picture);
    else {
      item.append(el('strong', page.title));
      page.body.slice(0, 6).forEach(text => item.append(el('p', text)));
      if(page.body.length > 6) item.append(el('p', `……另 ${page.body.length - 6} 行`, 'helper'));
    }
    if(page.notes) { const notes = el('details'); notes.append(el('summary', '演讲者备注'), el('p', page.notes)); item.append(notes); }
    return item;
  }));
}
async function loadDesign(lectureId, token) {
  $('ppt-design-status').textContent = '正在按课堂设计排版…';
  const designTemplates = templates.filter(item => item.semantic);
  const chosen = $('ppt-design-template').value;
  $('ppt-design-template').replaceChildren(...designTemplates.map(item => { const option = el('option', item.name); option.value = item.id; return option; }));
  // Pages are cut to the chosen template's frame, so the outline is asked for that template.
  const query = designTemplates.some(t => t.id === chosen) ? '?' + new URLSearchParams({template:chosen}) : '';
  const data = await api(`/api/lectures/${lectureId}/lesson-slides${query}`);
  if(token !== session) return;
  $('ppt-design-template').value = data.template;
  designLink(); drawOutline(data);
  $('ppt-design-status').textContent = `共 ${data.visible} 页。教师用书的课堂流程表标出了每个环节用第几页。`;
}
$('ppt-design-template').onchange = () => {
  designLink();
  if(designFor) loadDesign(designFor, session).catch(e => { $('ppt-design-status').textContent = e.message; });
};
$('ppt-design-model').onclick = () => {
  $('ppt-form').hidden = !$('ppt-form').hidden;
  $('ppt-design-model').textContent = $('ppt-form').hidden ? '改用模型改编' : '收起模型改编';
  if(!$('ppt-form').hidden) message('模型改编会另存一份课件记录，例题和顺序可能与学案不同。');
};
const version = number => number ? 'R' + number : '原稿';
function message(text) { $('ppt-status').textContent = text; }
function syncButton() { openButton.disabled = !lastResult || busy; }
function resetPreview() {
  $('ppt-preview').replaceChildren(); $('ppt-download').hidden = true; $('ppt-trace').hidden = true;
  editToken++; currentDeck = null; clearCandidate(); editBusy(false); $('ppt-edit-panel').hidden = true;
  $('ppt-edit-instruction').value = '';
}
function sourceLabel(item) {
  return `依据${version(item.base_revision)}；源版本保存时状态：${item.source_status}；模板：${item.template_name || '旧版简洁版式'}。`;
}
async function refreshList(lectureId, token) {
  const data = await api(`/api/lectures/${lectureId}/presentations`);
  if(token !== session) return;
  $('ppt-history').replaceChildren(...data.presentations.map(item => {
    const pages = item.source.export_version === 'lesson-beats-v1' ? `约 ${item.source.slide_count} 页` : `${item.source.slide_count} 页`;
    const b = el('button', `${version(item.source.base_revision)} · ${pages} · ${labels[item.status]}`, 'secondary');
    b.type = 'button'; b.onclick = () => watchPresentationJob(item.id); return b;
  }));
  if(!data.presentations.length) $('ppt-history').append(el('p', '这份讲义尚无课件记录。', 'helper'));
}
function drawVisual(visual) {
  const root = el('div', undefined, 'ppt-visual ppt-visual-' + visual.type);
  const paragraph = value => el('p', value);
  const list = items => { const node = el('div'); items.forEach(value => node.append(paragraph(value))); return node; };
  const section = (title, items) => { const node = el('div', undefined, 'ppt-visual-section'); node.append(el('h4', title), list(items)); return node; };
  switch(visual.type) {
    case 'cover': root.append(paragraph(visual.subtitle), list(visual.goals)); break;
    case 'definition':
      root.append(el('h4', visual.term), paragraph(visual.definition));
      if(visual.formula) root.append(el('p', visual.formula, 'ppt-formula'));
      root.append(list(visual.conditions)); break;
    case 'steps':
      root.append(el('p', visual.problem, 'ppt-problem'));
      visual.steps.forEach((step, i) => { const row = el('div', undefined, 'ppt-step'); row.append(el('strong', String(i+1)), paragraph(step.expression), el('span', step.reason)); root.append(row); });
      if(visual.check) root.append(paragraph('检验：' + visual.check)); break;
    case 'comparison': root.append(section(visual.left.title, visual.left.items), section(visual.right.title, visual.right.items)); break;
    case 'table': {
      const table = el('table'), head = el('tr'); visual.headers.forEach(value => head.append(el('th', value))); table.append(head);
      visual.rows.forEach(values => { const row = el('tr'); values.forEach(value => row.append(el('td', value))); table.append(row); }); root.append(table); break;
    }
    case 'process': visual.nodes.forEach((node, i) => root.append(section(`${i+1}. ${node.title}`, [node.detail]))); break;
    case 'metrics': visual.items.forEach(item => root.append(section(item.value + ' ' + item.unit, [item.label, item.context]))); break;
    case 'practice': root.append(el('p', visual.problem, 'ppt-problem'), list(visual.prompts), el('div', '作答区域', 'ppt-answer-space')); break;
    case 'recap': visual.items.forEach(item => root.append(section(item.title, [item.detail]))); break;
    default: root.append(el('p', visual.lead, 'ppt-lead'), list(visual.items));
  }
  return root;
}
function renderSlide(slide, index, total) {
    const item = el('section', undefined, 'ppt-page');
    const tools = el('div', undefined, 'ppt-page-tools');
    const choose = el('button', '修改这一页', 'secondary'); choose.type = 'button'; choose.disabled = editWorking;
    choose.onclick = () => {
      if(editWorking) return;
      selectEditPage(index+1);
      $('ppt-edit-instruction').focus();
    };
    tools.append(el('span', `第 ${index+1} 页`), choose);
    item.dataset.part = String(index+1);
    const canvas = el('div', undefined, 'ppt-canvas' + (slide.visual ? ' ppt-semantic' : index === 0 ? ' ppt-cover' : ''));
    applyPreviewTheme(canvas);
    canvas.append(el('h3', slide.title));
    const body = el('div', undefined, 'ppt-body');
    if(slide.visual) body.append(drawVisual(slide.visual));
    else slide.bullets.forEach(text => body.append(el('p', text)));
    canvas.append(body);
    if(slide.question && slide.question !== slide.visual?.problem) canvas.append(el('p', '课堂提问：' + slide.question, 'ppt-question'));
    canvas.append(el('p', `${index+1} / ${total} · ${kinds[slide.kind]} · AI 改编稿，待教师核查`, 'ppt-footer'));
    const notes = el('details', undefined, 'ppt-notes');
    notes.append(el('summary', '教师讲稿与来源'), el('p', slide.notes), el('p', '材料编号：' + (slide.sources.join('、') || '本页未标注，请核查'), 'helper'));
    item.append(tools, canvas, notes);
    return item;
}
// A page of a v4 deck, as the planner cut it for the record's template: the same text the download shows.
function renderPage(page, total) {
  const item = el('section', undefined, 'ppt-page');
  const tools = el('div', undefined, 'ppt-page-tools');
  tools.append(el('span', `第 ${page.number} 页 · ${page.heading}`));
  const beat = /^beat-(\d+)$/.exec(page.segment || '');
  if(beat) {
    item.dataset.part = beat[1];
    const choose = el('button', '修改这一段', 'secondary'); choose.type = 'button'; choose.disabled = editWorking;
    choose.onclick = () => { if(editWorking) return; selectEditPage(Number(beat[1])); $('ppt-edit-instruction').focus(); };
    tools.append(choose);
  }
  const picture = svgNode(page.svg, `第 ${page.number} 页：${page.title}`);
  if(picture) item.append(tools, picture);
  else {
    const canvas = el('div', undefined, 'ppt-canvas ppt-semantic' + (page.layout === 'cover' ? ' ppt-cover' : ''));
    applyPreviewTheme(canvas);
    canvas.append(el('h3', page.title));
    const body = el('div', undefined, 'ppt-body');
    page.body.forEach(text => body.append(el('p', text)));
    canvas.append(body, el('p', `${page.number} / ${total}`, 'ppt-footer'));
    item.append(tools, canvas);
  }
  if(page.notes) { const notes = el('details', undefined, 'ppt-notes'); notes.append(el('summary', '演讲者备注'), el('p', page.notes)); item.append(notes); }
  return item;
}
function drawDeck(data, changedPage = null) {
  currentDeck = data; editToken++; clearCandidate(); editBusy(false);
  $('ppt-source').textContent = sourceLabel(data.source);
  const part = data.pages ? '段' : '页';
  $('ppt-edit-title').textContent = `只修改这一${part}`;
  $('ppt-edit-page-label').textContent = data.pages ? '选择教学段' : '选择页面';
  $('ppt-edit-help').textContent = data.pages ? '仅调整所选的一段，其他段保持不变；改完由程序重新排版。先看修改效果，再决定是否采用。'
    : '仅调整所选页面。先看修改效果，再决定是否采用。';
  $('ppt-edit-generate').textContent = `生成这一${part}的修改稿`;
  if(data.pages) {
    $('ppt-preview').replaceChildren(...data.pages.map(page => renderPage(page, data.pages.length)));
    $('ppt-edit-panel').hidden = false;
    $('ppt-edit-version').textContent = data.edit ? `当前课件 · 微调过第 ${data.edit.page} 段` : '当前课件';
    $('ppt-edit-page').replaceChildren(...data.deck.beats.map((beat, index) => { const option = el('option', `第 ${index+1} 段 · ${beat.title}`); option.value = String(index+1); return option; }));
    selectEditPage(changedPage || 1); editStatus('选择一段，填写要求后生成修改稿；版面和分页由程序重新排。');
    $('ppt-download').hidden = false;
    $('ppt-download').href = `/api/presentations/${data.id}/download`;
    $('ppt-trace').hidden = false; $('ppt-trace').onclick = () => openTrace(data.id);
    message(`${data.deck.title} · ${data.visible} 页（按所选模板排版）。${data.warning}`);
    return;
  }
  if(changedPage && $('ppt-preview').children.length === data.deck.slides.length) {
    $('ppt-preview').children[changedPage-1].replaceWith(renderSlide(data.deck.slides[changedPage-1], changedPage-1, data.deck.slides.length));
  } else $('ppt-preview').replaceChildren(...data.deck.slides.map((slide, index) => renderSlide(slide, index, data.deck.slides.length)));
  $('ppt-edit-panel').hidden = false;
  $('ppt-edit-version').textContent = data.edit ? `当前课件 · 微调过第 ${data.edit.page} 页` : '当前课件';
  $('ppt-edit-page').replaceChildren(...data.deck.slides.map((slide, index) => { const option = el('option', `第 ${index+1} 页 · ${slide.title}`); option.value = String(index+1); return option; }));
  selectEditPage(changedPage || 1); editStatus('选择一页，填写要求后生成修改稿。');
  $('ppt-download').hidden = false;
  $('ppt-download').href = `/api/presentations/${data.id}/download`;
  $('ppt-trace').hidden = false; $('ppt-trace').onclick = () => openTrace(data.id);
  message(`${data.deck.title} · ${data.deck.slides.length} 页。${data.warning}`);
}
async function watchPresentationJob(id) {
  const token = ++session;
  working = true; $('ppt-submit').disabled = true; resetPreview();
  if(!dialog.open) dialog.showModal();
  message('正在读取课件任务…');
  try {
    let job = await api('/api/jobs/' + id);
    if(!job.ppt_generation) throw new Error('该任务不是 PPT 课件。');
    const run = await api('/api/generation-runs/' + job.run_id);
    if(token !== session) return;
    const saved = run.context.ppt_export;
    await loadTemplates(saved.template_id);
    if(token !== session) return;
    source = {id:saved.lecture_id, revision_number:saved.base_revision};
    if(designFor !== saved.lecture_id) showDesign(null);
    else { $('ppt-form').hidden = false; $('ppt-design-model').textContent = '收起模型改编'; }
    $('ppt-source').textContent = sourceLabel(saved);
    $('ppt-count').value = saved.slide_count; $('ppt-instruction').value = saved.instruction;
    $('ppt-trace').hidden = false; $('ppt-trace').onclick = () => openTrace(job.run_id);
    if(run.context.ppt_slide_edit && run.response_metadata?.edit_state !== 'accepted') {
      const parent = await api('/api/presentations/' + run.context.ppt_slide_edit.parent_run_id);
      if(token !== session) return;
      drawDeck(parent);
      selectEditPage(run.context.ppt_slide_edit.page);
      $('ppt-edit-instruction').value = run.context.ppt_slide_edit.instruction;
      await watchEditJob(id);
      return;
    }
    while(token === session) {
      message(`${labels[job.status]}` + (job.status === 'queued' ? ` · 等待位置 ${job.queue_position}` : '') + '。关闭窗口后可从「记录 → 讲义记录 → 后台任务」恢复。');
      if(job.confirmation_pending) throw new Error('任务结束状态尚未确认，请到「记录 → 讲义记录 → 生成历史」核查并重启本地服务。');
      if(job.status === 'succeeded') {
        const data = await api('/api/presentations/' + job.run_id);
        if(token === session) drawDeck(data);
        break;
      }
      if(['failed', 'interrupted', 'cancelled'].includes(job.status)) throw new Error(job.error_message || '课件未完成，可查看输入记录并按原输入重试。');
      await new Promise(resolve => setTimeout(resolve, 1000));
      if(token !== session) return;
      job = await api('/api/jobs/' + id);
    }
  } catch(e) { if(token === session) message(e.message + ' 已提交任务可在「记录 → 讲义记录 → 后台任务」查看。'); }
  finally {
    if(token === session) {
      working = false; $('ppt-submit').disabled = !source || editWorking;
      if(source) refreshList(source.id, token).catch(e => message(e.message));
      refreshWorkspaceJobs().catch(() => {}); refreshRuns().catch(() => {});
    }
  }
}
openButton.onclick = async () => {
  if(!lastResult || busy) return;
  const token = ++session;
  source = {id:lastResult.id, revision_number:lastResult.revision_number || 0};
  working = false; $('ppt-submit').disabled = false; resetPreview();
  $('ppt-source').textContent = `依据当前阅读的版本：${version(source.revision_number)}。`;
  message('先设置大致页数，再生成课件。程序按所选模板排版，实际页数可能相差两三页。');
  $('ppt-history').replaceChildren();
  const designed = Boolean(lastResult.context?.lesson_design);
  showDesign(designed ? source.id : null);
  if(designed) message('');
  dialog.showModal();
  try {
    await loadTemplates();
    if(designed && token === session) await loadDesign(source.id, token).catch(e => { $('ppt-design-status').textContent = e.message; });
    if(token === session) await refreshList(source.id, token);
  } catch(e) { if(token === session) message(e.message); }
};
$('ppt-form').onsubmit = async e => {
  e.preventDefault(); if(working || !source) return;
  working = true; $('ppt-submit').disabled = true; resetPreview();
  const token = ++session, frozen = {...source};
  message('正在固定讲义版本并提交课件任务…');
  try {
    const job = await api(`/api/lectures/${frozen.id}/presentations`, {method:'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify({base_revision:frozen.revision_number, slide_count:Number($('ppt-count').value), instruction:$('ppt-instruction').value, template_id:$('ppt-template').value})});
    if(token === session) await watchPresentationJob(job.id);
    else refreshWorkspaceJobs().catch(() => {});
  } catch(e) { if(token === session) { message(e.message); working = false; $('ppt-submit').disabled = false; } }
};
$('close-ppt').onclick = () => dialog.close();
dialog.addEventListener('close', () => { session++; editToken++; working = false; editWorking = false; });

// One teaching beat of a v4 deck, before or after an edit.
function comparisonBeat(beat) {
  const node = el('div', undefined, 'ppt-comparison-slide');
  applyPreviewTheme(node);
  node.append(el('h5', beat.title));
  const lines = beat.kind === 'example'
    ? ['题目：' + beat.stem, ...beat.steps.map((step, n) => `${n+1}. ${step.do}` + (step.why ? `（${step.why}）` : '')), '答案：' + beat.answer,
       ...(beat.check ? ['检验：' + beat.check] : []), ...(beat.mistake ? ['易错：' + beat.mistake] : [])]
    : beat.kind === 'practice' ? beat.items.map((item, n) => `${n+1}. ${item.stem}　答案：${item.answer}`) : beat.points;
  lines.forEach(text => node.append(el('p', text)));
  if(beat.ask) node.append(el('p', '课堂提问：' + beat.ask));
  if(beat.talk) { const notes = el('details'); notes.append(el('summary', '教师讲稿与来源'), el('p', beat.talk), el('p', beat.sources.join('、'))); node.append(notes); }
  return node;
}
function comparisonSlide(slide) {
  if(slide.kind && !slide.bullets) return comparisonBeat(slide);
  const node = el('div', undefined, 'ppt-comparison-slide');
  applyPreviewTheme(node);
  node.append(el('h5', slide.title));
  if(slide.visual) node.append(drawVisual(slide.visual));
  else slide.bullets.forEach(text => node.append(el('p', text)));
  if(slide.question && slide.question !== slide.visual?.problem) node.append(el('p', '课堂提问：' + slide.question));
  const notes = el('details'); notes.append(el('summary', '教师讲稿与来源'), el('p', slide.notes), el('p', slide.sources.join('、'))); node.append(notes);
  return node;
}
function applyPreviewTheme(node) {
  // Use the saved deck, so changing the new-task selector cannot recolor history.
  const saved = currentDeck?.source;
  if(saved?.template_id) node.dataset.template = saved.template_id;
}
async function watchEditJob(id) {
  const token = ++editToken, baseId = currentDeck?.id;
  editBusy(true); clearCandidate();
  try {
    while(token === editToken && dialog.open) {
      const job = await api('/api/jobs/' + id);
      if(token !== editToken || currentDeck?.id !== baseId) return;
      $('ppt-trace').hidden = false; $('ppt-trace').onclick = () => openTrace(job.run_id);
      if(job.confirmation_pending) throw new Error('任务状态待确认，请到「记录 → 讲义记录 → 后台任务」核查后恢复。');
      if(job.status === 'succeeded') {
        const candidate = await api('/api/presentation-edits/' + job.run_id);
        if(token !== editToken || currentDeck?.id !== baseId) return;
        if(candidate.state !== 'pending') { editStatus(candidate.state === 'discarded' ? '这次修改已放弃，原课件保持不变。' : '这次修改已采用，可从课件记录打开新版本。'); return; }
        if(candidate.parent_run_id !== baseId) throw new Error('修改稿与当前课件不一致，请重新打开。');
        pendingEdit = candidate;
        $('ppt-edit-before').replaceChildren(comparisonSlide(candidate.shown?.before || candidate.before));
        $('ppt-edit-after').replaceChildren(comparisonSlide(candidate.shown?.after || candidate.after));
        $('ppt-edit-comparison').hidden = false; $('ppt-edit-decisions').hidden = false;
        editStatus(`${partName(candidate.page)}修改稿已就绪。采用后保存为新课件，原版保留。`);
        return;
      }
      if(['failed','interrupted','cancelled'].includes(job.status)) throw new Error(job.error_message || '这次修改未完成，原课件保持不变。');
      editStatus(`${labels[job.status]} · 仅处理选中的${byBeat() ? '段' : '页面'}。关闭后可从「记录 → 讲义记录 → 后台任务」恢复。`);
      await new Promise(resolve => setTimeout(resolve, 1200));
    }
  } catch(e) { if(token === editToken) editStatus(e.message); }
  finally { if(token === editToken) { editBusy(false); refreshWorkspaceJobs().catch(() => {}); refreshRuns().catch(() => {}); } }
}
$('ppt-edit-page').onchange = () => selectEditPage(Number($('ppt-edit-page').value));
$('ppt-edit-form').onsubmit = async event => {
  event.preventDefault(); if(!currentDeck || editWorking) return;
  const base = currentDeck, token = ++editToken;
  editBusy(true); clearCandidate(); editStatus(`正在提交${partName(Number($('ppt-edit-page').value))}的修改…`);
  try {
    const job = await api(`/api/presentations/${base.id}/slide-edits`, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({page:Number($('ppt-edit-page').value), instruction:$('ppt-edit-instruction').value, base_sha256:base.deck_sha256})});
    if(token === editToken && currentDeck?.id === base.id) await watchEditJob(job.id);
  } catch(e) { if(token === editToken) { editStatus(e.message); editBusy(false); } }
};
async function decideEdit(action) {
  if(!pendingEdit || editWorking) return;
  const candidate = pendingEdit, token = ++editToken;
  editBusy(true); $('ppt-edit-accept').disabled = true; $('ppt-edit-discard').disabled = true;
  try {
    await api(`/api/presentation-edits/${candidate.id}/${action}`, {method:'POST'});
    if(token !== editToken) return;
    if(action === 'accept') {
      const data = await api('/api/presentations/' + candidate.id);
      if(token !== editToken) return;
      drawDeck(data, candidate.page); $('ppt-edit-instruction').value = '';
      editStatus(`已另存为新课件，仅${partName(candidate.page)}更新，原版保留。`);
      window.ui?.toast('已保存为新课件');
      refreshList(source.id, session).catch(() => {});
    } else { clearCandidate(); $('ppt-trace').onclick = () => openTrace(currentDeck.id); editStatus('已放弃这次修改，原课件保持不变。'); }
  } catch(e) { if(token === editToken) editStatus(e.message); }
  finally { $('ppt-edit-accept').disabled = false; $('ppt-edit-discard').disabled = false; if(token === editToken || currentDeck?.id === candidate.id) editBusy(false); }
}
$('ppt-edit-accept').onclick = () => decideEdit('accept');
$('ppt-edit-discard').onclick = () => decideEdit('discard');
window.addEventListener('lecture-version-changed', syncButton);
window.watchPresentationJob = watchPresentationJob;
syncButton();
})();
