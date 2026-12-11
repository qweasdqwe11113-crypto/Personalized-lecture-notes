// 课程资料依据: the passages retrieval picked for the next lecture, and the teacher's changes to them.
// Only a changed selection is sent (retrieval_chunk_ids); otherwise the server repeats the automatic pick.
// Each kept chunk travels as key@hash (the start of its content hash), so text edited since is refused.
// The anchored mode gives the lesson's own material whole (read-only here) and lets the teacher change
// only the passages retrieved from the rest of the course, or the excerpts of a lesson too long to give whole.
// There the 学情检索 Agent (agents/retrieval.py) also runs in the background for a learner with weak points:
// its picks replace the fixed 针对学情 passages while the teacher has not changed the selection (they are
// added, ticked, once the teacher has), and from then on the selection travels with the run's id, so the
// lecture records each pick's reason and the steps taken. A lecture generated before it is done uses the list as it was.
let retrievalState = null;
const RETRIEVAL_ROLES = [['explain', '讲解依据'], ['practice', '例题练习'], ['learner', '针对学情'],
  ['learner_agent', '学情补充'], ['teacher', '教师保留']];
const LEARNER_POLL_MS = 2000;
const CHUNK_KINDS = {definition: '定义', theorem: '定理', example: '例题', exercise: '练习', text: '正文'};
const EDITABLE_MODES = ['hybrid', 'anchored'];

// The note already says why and that only keywords were used (嵌入模型尚未配置，本次只按关键词排序。).
function retrievalHow(r) {
  return r.vector?.used ? '按关键词和意思相近程度一起排序' : (r.vector?.note || '本次只按关键词排序').replace(/[。.\s]+$/, '');
}

function anchoredOwn(r) {
  const base = r.base || {}, n = (base.materials || []).length;
  return base.kind === 'chunks' ? `本课 ${n} 份资料共 ${base.characters} 字，超过 ${base.budget} 字的上限，按本课目标选取节选`
    : `本课 ${n} 份资料全文提供（${base.characters ?? 0} 字）`;
}

function anchoredMore(r, snapshot) {
  if (!r.queries?.some(q => q.role === 'learner')) return '暂无可用的学情，不从整门课补充资料';
  const later = r.boundary?.later_points ? `，不含后面章节的 ${r.boundary.later_points} 个知识点` : '';
  // The page's own list once the 学情检索 Agent has changed it; a saved lecture's frozen list otherwise.
  const s = retrievalState, live = !snapshot && s?.ctx?.retrieval === r;
  const extra = live ? s.extra.filter(item => s.checked.has(item.key)) : (r.items || []).filter(item => !item.anchor);
  const found = extra.filter(item => item.role === 'learner_agent').length;
  const agent = live && s.agent?.status === 'running' ? '；学情检索 Agent 正在查找补充' : '';
  return `按学情从整门课补充 ${extra.length} 段${found ? `，其中学情检索 Agent 找到 ${found} 段` : ''}（${retrievalHow(r)}${later}）${agent}`;
}

function retrievalModeNote(ctx, snapshot) {
  const r = ctx?.retrieval || {};
  if (r.mode === 'anchored')
    return (snapshot ? '本讲义生成时：' : '本次：') + anchoredOwn(r) + '；' + anchoredMore(r, snapshot) + `。在「课程资料依据」里查看${snapshot ? '' : '和调整'}。`;
  if (r.mode === 'hybrid')
    return (snapshot ? '本讲义生成时' : '本次') + `从整门课 ${r.scope?.materials ?? 0} 份资料中检索，${retrievalHow(r)}。在「课程资料依据」里查看${snapshot ? '' : '和调整'}取到的片段。`;
  if (r.mode === 'vector') return snapshot ? '本讲义按目标检索材料片段；再次生成会检查并更新索引。' : '按目标从所选知识点的资料中选取片段。';
  if (r.mode === 'none') return '本讲义生成时没有提供课程资料（对照条件）；再次生成请选择材料取用方式。';
  return snapshot ? '本讲义直接读取了所选知识点的全部关联材料。' : '直接读取所选知识点的全部资料。';
}

function retrievalChanged(s) {
  return !(s.checked.size === s.automatic.size && [...s.checked].every(key => s.automatic.has(key)));
}

function retrievalSelection() {
  const s = retrievalState;
  if (!s || s.snapshot || !EDITABLE_MODES.includes(s.mode)) return null;
  return s.agentApplied || retrievalChanged(s) ? s.order.filter(key => s.checked.has(key)).map(key => s.ids[key]) : null;
}

// The run whose picks the selection holds; generation sends it so the server can record their reasons.
function learnerAgentId() {
  const s = retrievalState;
  return s && !s.snapshot && s.agentApplied ? s.agent.id : null;
}

// Whether the run is still looking when the teacher submits: waits for the start request's answer only.
async function learnerAgentRunning() {
  const s = retrievalState;
  if (!s || s.snapshot || !s.starting) return false;
  if (s.agent) return s.agent.status === 'running';
  return (await s.starting).status === 'running';
}

function anchoredProblem(s) {
  // What the server would refuse: nothing left, or more than the budget (whole material plus checked passages).
  const own = [...s.checked].filter(key => s.anchors.has(key)).length;
  if (s.cut && !s.checked.size) return '至少保留一段资料，否则无法生成。';
  if (s.cut && !own) return '没有勾选本课资料的节选，讲义将只依据整门课的补充片段。';
  const size = (s.cut ? 0 : s.baseCharacters) + [...s.checked].reduce((sum, key) => sum + (s.sizes[key] || 0), 0);
  return size > s.budget ? `所选资料约 ${size} 字，超过 ${s.budget} 字的上限，生成时会被拒绝，请少选几段。` : '';
}

function retrievalSummary() {
  const s = retrievalState, summary = $('sources-summary');
  if (!summary || !s) return;
  const prefix = s.snapshot ? '生成时 · ' : '';
  if (EDITABLE_MODES.includes(s.mode)) {
    const changed = retrievalChanged(s);
    $('sources-reset').hidden = !changed;
    let warning = '';
    if (s.mode === 'anchored') {
      const own = [...s.checked].filter(key => s.anchors.has(key)).length, extra = s.checked.size - own;
      const found = s.extra.filter(item => item.role === 'learner_agent' && s.checked.has(item.key)).length;
      summary.textContent = `${prefix}${s.cut ? `本课资料节选 ${own} 段` : `本课资料全文 ${s.base} 份`} + 整门课补充 ${extra} 段` +
        `${found ? `（含学情补充 ${found} 段）` : ''}${changed ? ' · 已调整' : ''}`;
      warning = s.snapshot ? '' : anchoredProblem(s);
    } else {
      summary.textContent = `${prefix}整门课检索 · 已选 ${s.checked.size} 段${changed ? ' · 已调整' : ''}`;
      warning = !s.snapshot && s.checked.size === 0 ? '至少保留一段资料，否则无法生成。' : '';
    }
    $('sources-note').textContent = warning || s.note;
    $('sources-note').classList.toggle('check-warning', Boolean(warning));
  } else if (s.mode === 'none') summary.textContent = prefix + '未提供课程资料（对照）';
  else summary.textContent = `${prefix}${s.mode === 'vector' ? '所选知识点内的片段' : '所选知识点的全部材料'} · ${s.count} 份`;
}

function retrievalMeta(item) {
  const parts = [(item.kind || 'text').split(' ').map(kind => CHUNK_KINDS[kind] || kind).join('、')];
  if (item.role === 'learner_agent') parts.unshift('学情检索 Agent 找到');
  if (item.heading) parts.push(item.heading);
  if (item.also?.length) parts.push('也用作' + item.also.map(role => Object.fromEntries(RETRIEVAL_ROLES)[role] || role).join('、'));
  if (item.coverage) parts.push('所选知识点的保底片段');
  if (item.rank_bm25) parts.push('关键词第 ' + item.rank_bm25);
  if (item.rank_vector) parts.push('语义第 ' + item.rank_vector);
  if (item.score != null) parts.push('综合得分 ' + Number(item.score).toFixed(4));
  parts.push(item.selected_point ? '本课知识点' : '本课以外的知识点');
  return parts.join(' · ');
}

function chunkRow(item, editable) {
  const s = retrievalState, row = el('div', undefined, 'retrieval-pick');
  const head = el('label', undefined, 'retrieval-pick-head'), box = el('input');
  box.type = 'checkbox'; box.value = item.key; box.checked = s.checked.has(item.key); box.disabled = !editable || busy;
  box.onchange = () => { if (box.checked) s.checked.add(item.key); else s.checked.delete(item.key); retrievalSummary(); };
  const title = el('span', undefined, 'retrieval-pick-title');
  title.append(el('strong', 'M' + item.material_id), document.createTextNode(' ' + item.title));
  head.append(box, title);
  const text = el('details', undefined, 'retrieval-pick-text');
  text.append(el('summary', `查看片段 · ${item.char_length} 字 · ${item.source_title}`), el('p', item.content));
  row.append(head, el('p', retrievalMeta(item), 'retrieval-pick-meta'));
  if (item.reason) row.append(el('p', '理由：' + item.reason + (item.evidence ? `（针对：${item.evidence}）` : ''), 'retrieval-pick-reason'));
  row.append(text);
  return row;
}

function retrievalGroup(title, rows, hint, lead) {
  const section = el('section', undefined, 'retrieval-group');
  section.append(el('h3', title));
  if (hint) section.append(el('p', hint, 'helper'));
  if (lead) section.append(lead);
  section.append(...rows);
  return section;
}

function retrievalQueries(r) {
  const queries = el('details', undefined, 'retrieval-queries');
  queries.append(el('summary', '本次检索使用的查询词'), ...(r.queries || []).map(q => el('p', `${q.label}：${q.text}`)));
  return queries;
}

// What the 针对学情 group says about the 学情检索 Agent: still looking, what it found, or why nothing.
function learnerAgentNote(s, r) {
  const run = s.snapshot ? r.learner_agent : s.agent;
  if (!run) return null;
  const box = el('div', undefined, 'learner-agent');
  const kept = (run.picks || []).filter(pick => pick.kept !== false).length;
  const text = run.status === 'running' ? '学情检索 Agent 正在按学情查找补充资料，找到后会自动勾选并写明理由；此时生成将使用当前勾选的资料。'
    : run.status === 'found' ? (s.snapshot ? `学情检索 Agent 找到 ${(run.picks || []).length} 段，生成时保留 ${kept} 段。`
      : `学情检索 Agent 找到 ${(run.picks || []).length} 段，已勾选并写明理由${s.replaced ? '；原先自动检索的片段已移到备选' : ''}。`)
    : run.status === 'none' ? `学情检索 Agent 没有找到合适的补充：${run.note || '未说明原因'}`
    : run.note || '学情补充没有完成，本次只用自动检索的结果。';
  box.append(el('p', text, run.status === 'failed' || run.status === 'unfinished' ? 'helper check-warning' : 'helper'));
  const steps = run.agent && window.agentTrace?.render(run.agent);
  if (steps) box.append(steps);
  return box;
}

function drawAnchored(ctx, r, snapshot) {
  const s = retrievalState, base = r.base || {}, items = r.items || [], cut = base.kind === 'chunks', scope = r.scope || {};
  const learner = r.queries?.some(q => q.role === 'learner');
  $('sources-intro').textContent = snapshot ? '生成这份讲义时用的资料（只读）。再次生成会按当前设置重新读取和检索。' :
    (cut ? `本课 ${(base.materials || []).length} 份资料共 ${base.characters} 字，超过 ${base.budget} 字的上限：按本课目标和学情从中选取节选，可以勾选调整。`
      : `本课知识点的 ${(base.materials || []).length} 份资料全文提供给模型，不需要勾选。`) +
    (learner ? `另按学情从整门课 ${scope.materials ?? 0} 份资料中检索补充片段` +
      (r.boundary?.later_points ? `（不含后面章节的 ${r.boundary.later_points} 个知识点）` : '') + '；取消勾选的片段不提供给模型。'
      : '暂无可用的学情，不从整门课补充资料。');
  const groups = [];
  if (!cut) {
    const byId = Object.fromEntries((ctx.materials || []).map(m => [m.id, m])), marked = new Set(r.learner_in_lesson || []);
    groups.push(retrievalGroup('本课知识点的全部资料', (base.materials || []).map(m => {
      const d = el('details', undefined, 'retrieval-pick-text');
      d.append(el('summary', `M${m.id} ${m.title} · ${m.characters} 字${marked.has(m.id) ? ' · 与学情有关' : ''}`), el('p', byId[m.id]?.content || ''));
      return d;
    }), '原文完整提供；「与学情有关」表示针对学情的检索命中了这份资料。'));
  }
  const own = items.filter(item => item.anchor), agent = learnerAgentNote(s, r);
  if (own.length) groups.push(retrievalGroup('本课知识点（节选）', own.map(item => chunkRow(item, !snapshot)),
    '与学情有关的片段和每个知识点最相关的一段在前，其余按本课目标排序，取到上限为止。'));
  if (s.extra.length || agent) {
    groups.push(retrievalGroup('针对学情 · 整门课补充', s.extra.map(item => chunkRow(item, !snapshot)),
      '可能属于本课以外的知识点，例如前面学过的内容。', agent));
  }
  if (s.spare.length) groups.push(retrievalGroup('备选片段', s.spare.map(item => chunkRow(item, true)),
    '排在已选片段之后的片段，默认不提供给模型。'));
  if (r.removed?.length) groups.push(el('p', '教师在生成前移除了：' + r.removed.join('、'), 'helper'));
  if (r.queries?.length) groups.push(retrievalQueries(r));
  return groups;
}

function drawRetrieval(ctx, snapshot = false) {
  const box = $('retrieval-picks');
  if (!box) return;
  const r = ctx.retrieval || {}, mode = r.mode || 'sql', items = r.items || [];
  const alternatives = snapshot ? [] : (r.alternatives || []), all = [...items, ...alternatives];
  retrievalState = {snapshot, mode, count: (ctx.materials || []).length,
    // The panel's intro already says what the anchored mode gave; its note only says how passages were ranked.
    note: mode === 'hybrid' || (mode === 'anchored' && r.ranked) ? retrievalHow(r) + '。'
      : mode === 'anchored' ? '' : retrievalModeNote(ctx, snapshot),
    automatic: new Set(items.map(item => item.key)), checked: new Set(items.map(item => item.key)),
    order: all.map(item => item.key),
    ids: Object.fromEntries(all.map(item => [item.key, `${item.key}@${(item.content_sha256 || '').slice(0, 16)}`])),
    // The anchored mode's budget check on the page: the whole material plus the checked passages.
    cut: r.base?.kind === 'chunks', base: (r.base?.materials || []).length, baseCharacters: r.base?.characters || 0,
    budget: r.base?.budget || Infinity, anchors: new Set(all.filter(item => item.anchor).map(item => item.key)),
    sizes: Object.fromEntries(all.map(item => [item.key, item.char_length || 0])),
    // The anchored mode's 针对学情 group and 备选 group, which the 学情检索 Agent's picks change.
    ctx, extra: items.filter(item => !item.anchor), spare: alternatives, agent: null, agentApplied: false, replaced: false};
  $('sources-reset').hidden = true;
  $('sources-note').textContent = retrievalState.note;
  if (mode === 'anchored') {
    box.replaceChildren(...drawAnchored(ctx, r, snapshot));
    retrievalSummary();
    if (!snapshot) startLearnerAgent(retrievalState);
    return;
  }
  if (mode !== 'hybrid') {
    $('sources-intro').textContent = mode === 'none' ? '生成时没有提供课程资料。' :
      mode === 'vector' ? '按目标从所选知识点的资料中取出的片段，原样提供给模型。' : '所选知识点的全部关联材料，原样提供给模型。';
    box.replaceChildren(...(ctx.materials || []).map(m => {
      const d = el('details', undefined, 'retrieval-pick-text');
      d.append(el('summary', `M${m.id} ${m.title} · ${m.content.length} 字`), el('p', m.content));
      return d;
    }));
    retrievalSummary();
    return;
  }
  const scope = r.scope || {};
  $('sources-intro').textContent = snapshot ? '生成这份讲义时取到的资料片段（只读）。再次生成会按当前设置重新检索。' :
    `从这门课 ${scope.materials ?? 0} 份资料的 ${scope.chunks ?? 0} 个片段中，按本课目标、所选知识点` +
    (r.queries?.some(q => q.role === 'learner') ? '和学情' : '') + '检索。取消勾选的片段不提供给模型，也可以勾选备选片段；更换学生、目标或备课后会重新检索。';
  const groups = RETRIEVAL_ROLES.map(([role, label]) => [label, items.filter(item => item.role === role)])
    .filter(([, rows]) => rows.length)
    .map(([label, rows]) => retrievalGroup(label, rows.map(item => chunkRow(item, !snapshot))));
  if (alternatives.length) groups.push(retrievalGroup('备选片段', alternatives.map(item => chunkRow(item, true)),
    '各查询排在已选片段之后的片段，默认不提供给模型。'));
  if (r.removed?.length) groups.push(el('p', '教师在生成前移除了：' + r.removed.join('、'), 'helper'));
  box.replaceChildren(...groups, retrievalQueries(r));
  retrievalSummary();
}

// Picks arrive once per run. Unchanged selection: they take the fixed 针对学情 passages' place (those move to
// 备选, unticked). Changed: they are added, ticked. Either way 恢复 now goes back to the list with the picks.
function applyLearnerPicks(s, run) {
  const picks = (run.picks || []).map(pick => ({...pick.item, reason: pick.reason, evidence: pick.evidence}));
  if (!picks.length) return;
  const chosen = new Set(picks.map(item => item.key)), untouched = !retrievalChanged(s);
  const replaced = untouched ? s.extra.filter(item => !chosen.has(item.key)) : [];
  for (const [index, item] of picks.entries()) {
    s.ids[item.key] = run.picks[index].id;
    s.sizes[item.key] = item.char_length || 0;
  }
  s.extra = [...picks, ...s.extra.filter(item => !chosen.has(item.key) && !replaced.includes(item))];
  s.spare = [...replaced, ...s.spare.filter(item => !chosen.has(item.key))];
  const anchors = s.order.filter(key => s.anchors.has(key) && !chosen.has(key));
  s.order = [...anchors, ...s.extra.map(item => item.key), ...s.spare.map(item => item.key).filter(key => !anchors.includes(key))];
  for (const item of replaced) { s.checked.delete(item.key); s.automatic.delete(item.key); }
  for (const key of chosen) { s.checked.add(key); s.automatic.add(key); }
  s.agentApplied = true;
  s.replaced = replaced.length > 0;
}

function redrawAnchored(s) {
  const box = $('retrieval-picks');
  if (!box || retrievalState !== s) return;
  box.replaceChildren(...drawAnchored(s.ctx, s.ctx.retrieval || {}, false));
  retrievalSummary();
  // The line under 材料取用方式 says how many passages there are; keep it with the list.
  if ($('retrieval-note') && (typeof hasGenerationBasis !== 'function' || hasGenerationBasis(s.ctx)))
    $('retrieval-note').textContent = retrievalModeNote(s.ctx, false);
}

// The server runs one agent per lecture target, lesson and goal, so drawing the same context again rejoins
// the run already going. Agents turned off in 设置, a target without weak points, or a saved lecture: no run.
async function startLearnerAgent(s) {
  const ctx = s.ctx, r = ctx.retrieval || {};
  if (!['profile', 'class'].includes(ctx.personalization_mode) || !r.queries?.some(q => q.role === 'learner')) return;
  if (typeof window.lectureTarget !== 'function' || typeof api !== 'function') return;
  const failed = e => ({status: 'failed', note: `学情补充没有完成（${e.message.replace(/[。.\s]+$/, '')}），本次只用自动检索的结果。`});
  // Kept so a submission can wait for this answer (not for the run) before saying the run is not done.
  s.starting = api('/api/retrieval/learner-agent', {method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({...window.lectureTarget(), topic: $('topic').value, goal: $('goal').value,
      personalization_mode: $('personalization-mode').value, retrieval_mode: 'anchored'})}).catch(failed);
  let run = await s.starting;
  try {
    while (retrievalState === s && run.status === 'running') {
      if (s.agent?.status !== 'running') { s.agent = run; redrawAnchored(s); }
      await new Promise(resolve => setTimeout(resolve, LEARNER_POLL_MS));
      if (retrievalState !== s) return;
      run = await api('/api/retrieval/learner-agent/' + run.id);
    }
  } catch (e) {
    run = failed(e);
  }
  if (retrievalState !== s || run.status === 'skipped') {
    if (retrievalState === s && s.agent) { s.agent = null; redrawAnchored(s); }
    return;
  }
  s.agent = run;
  if (run.status === 'found') applyLearnerPicks(s, run);
  redrawAnchored(s);
}

function resetRetrievalSelection() {
  const s = retrievalState;
  if (!s || s.snapshot) return;
  s.checked = new Set(s.automatic);
  for (const box of document.querySelectorAll('#retrieval-picks input')) box.checked = s.checked.has(box.value);
  retrievalSummary();
}

function setRetrievalBusy(value) {
  for (const box of document.querySelectorAll('#retrieval-picks input')) box.disabled = value || Boolean(retrievalState?.snapshot);
}

$('sources-reset')?.addEventListener('click', resetRetrievalSelection);
// app.js may have drawn a context before this script ran.
if (typeof current !== 'undefined' && current) drawRetrieval(current, false);
