"use strict";
(() => {
  const labels = {reading:'正在提取题目与作答…', grading:'正在逐题批改…', checking:'正在逐题核对…', completed:'阅卷完成 · 建议评分需教师复核', failed:'阅卷失败'};
  const BUSY = ['reading', 'grading', 'checking'];
  // What the 阅卷复查 Agent did with one question (agents/grading.py ACTIONS), in the words of the 处理 line.
  function reviewText(review, q) {
    const points = value => value === null ? '待核对' : `${value} 分`;
    switch (review.action) {
      case 'first_pass': return '沿用第一遍';
      case 'confirmed': return 'Agent 已核对，分数不变';
      case 'changed': return `已改分（原 ${points(review.from_score)} → ${points(q.score)}）`;
      case 'escalated': return '交教师核对' + (review.note ? `：${review.note}` : '');
      case 'unfinished': return '未核对完，沿用第一遍' + (review.note ? `：${review.note}` : '');
      default: return review.action;
    }
  }
  function agentLine(agent) {
    if (!agent) return '';
    if (!agent.ran) return agent.reason || '';
    const done = agent.questions || [], count = action => done.filter(e => e.action === action).length;
    // Records from before the whole-paper read have no triage.
    if (!agent.selected?.length) return agent.triage ? '阅卷复查 Agent 通读了整份，没有需要复查的题。' : '阅卷复查 Agent：第一遍没有需要复查的题。';
    const parts = [['changed', '题已改分'], ['escalated', '题交教师'], ['unfinished', '题未核对完']]
      .filter(([action]) => count(action)).map(([action, words]) => count(action) + ' ' + words);
    const added = agent.selected.filter(s => s.by === 'agent').length;
    const program = agent.selected.length - added;
    const who = !agent.triage ? '' : !added ? '（均由自动检查挑出，Agent 通读后未另行增加）'
      : !program ? '（均为 Agent 通读后挑出）' : `（自动检查挑出 ${program} 题，Agent 通读后另挑 ${added} 题）`;
    return `阅卷复查 Agent 核对了 ${agent.selected.length} 题${who}` + (parts.length ? `：${parts.join('，')}。` : '，分数都不变。')
      + (agent.triage?.note ? agent.triage.note : '') + (agent.note ? agent.note : '');
  }
  let activeId, timer;
  const message = text => { $('grading-error').textContent = text || ''; $('grading-error').hidden = !text; };
  const historyError = text => { $('grading-history-error').textContent = text || ''; $('grading-history-error').hidden = !text; };
  function render(row) {
    window.dispatchEvent(new CustomEvent('grading-record-shown', {detail: row}));
    const total = row.agent?.selected?.length, done = row.agent?.questions?.length || 0;
    const reading = row.status === 'checking' && row.agent?.ran && row.agent.triage === null;
    $('grading-status').textContent = reading ? '正在通读整份…'
      : row.status === 'checking' && total ? `正在逐题核对（${Math.min(done + 1, total)}/${total}）…`
      : labels[row.status] || row.status;
    $('grading-status').dataset.status = row.status;
    $('grading-extraction').hidden = !row.extracted;
    $('grading-extracted').textContent = row.extracted || '';
    $('grading-reference-text').textContent = row.reference_text || '未另传参考答案';
    if (row.quiz_reference) $('grading-reference-text').textContent = `使用题组「${row.quiz_reference.title}」的教师版答案。\n\n` + (row.reference_text || '');
    $('grading-download').hidden = row.status !== 'completed';
    $('grading-results').replaceChildren();
    if (row.status === 'failed') message(row.error);
    const result = row.result;
    if (!result) { $('grading-summary').textContent = row.filename + ' · ' + labels[row.status]; return; }
    $('grading-download').href = '/api/grading/' + row.id + '/download';
    $('grading-summary').textContent = `${row.filename} · 共 ${result.questions.length} 题 · 已评得分 ${result.score} / 全卷 ${result.max_score} 分 · 待核对 ${result.pending} 题。所有分数均为建议评分。`;
    if (agentLine(row.agent)) $('grading-results').append(el('p', agentLine(row.agent), 'helper grading-agent-note'));
    const read = row.agent?.triage?.agent && window.agentTrace?.render(row.agent.triage.agent, {title: '通读过程'});
    if (read) $('grading-results').append(read);
    if (row.objectives?.length) {
      // A quiz written for a designed lesson: how each learning objective went, from the same suggested scores.
      const box = el('section', undefined, 'grading-objectives');
      box.append(el('h3', '按学习目标（建议分，需复核）'));
      for (const g of row.objectives) box.append(el('p', `目标 ${g.text}：第 ${g.numbers.join('、')} 题 · ${g.score} / ${g.max_score} 分` + (g.pending ? ` · ${g.pending} 题待核对未计分` : '')));
      $('grading-results').append(box);
    }
    for (const q of result.questions) {
      const state = q.status === 'needs_review' ? 'pending' : q.score === q.max_score ? 'correct' : 'incorrect';
      const card = el('article', undefined, 'grading-question grading-' + state);
      const heading = el('h3', `第 ${q.number} 题`);
      heading.append(el('span', q.score === null ? `待核对 / ${q.max_score} 分` : `${q.score} / ${q.max_score} 分`, 'grading-score'));
      card.append(heading);
      for (const [title, text] of [['题目',q.stem],['学生作答',q.student_answer]]) {
        const p = el('p'); p.append(el('strong', title + '：'), document.createTextNode(text)); card.append(p);
      }
      if (q.cause) {
        const p = el('p', undefined, 'grading-cause');
        p.append(el('strong', '错因：'), document.createTextNode(q.cause + (q.cause_detail ? ` · ${q.cause_detail}` : '') + (q.history_note ? `（${q.history_note}）` : '')));
        card.append(p);
      }
      if (q.review) {
        const p = el('p', undefined, 'grading-review'); p.dataset.action = q.review.action;
        const pick = row.agent?.selected?.find(s => s.number === q.number && s.by === 'agent');
        p.append(el('strong', '处理：'), document.createTextNode(reviewText(q.review, q) + (pick ? `（${pick.reasons[0]}）` : '')));
        card.append(p);
        const entry = row.agent?.questions?.find(e => e.number === q.number);
        const trace = entry?.agent && window.agentTrace?.render(entry.agent);
        if (trace) card.append(trace);
      }
      const details = el('details'); details.open = state !== 'correct';
      details.append(el('summary', '参考答案与评分解析'));
      for (const [title, text] of [['参考答案',q.reference_answer],['评分解析与错因',q.feedback]]) {
        const p = el('p'); p.append(el('strong', title + '：'), document.createTextNode(text)); details.append(p);
      }
      const provided = row.quiz_reference ? `答案依据：题组「${row.quiz_reference.title}」的教师版答案（请核对题号对应）` : '答案依据：材料提供的参考答案（需核对对应关系）';
      details.append(el('p', q.basis === 'provided' ? provided : '答案依据：模型推导，请重点核对。', 'grading-basis'));
      card.append(details);
      $('grading-results').append(card);
    }
  }
  async function history() {
    try {
      const data = await api('/api/grading');
      historyError('');
      $('grading-history').replaceChildren();
      if (!data.records.length) $('grading-history').append(el('p','还没有阅卷记录。','helper'));
      for (const row of data.records) {
        const button = el('button', `${row.filename} · ${labels[row.status]} · ${new Date(row.created_at).toLocaleString('zh-CN')}`);
        button.type = 'button'; button.onclick = () => {
          openWorkspacePage('grading');
          open(row.id).catch(e => message(e.message));
        };
        const remove = el('button', '删除…', 'secondary delete-entry'); remove.type = 'button';
        remove.disabled = BUSY.includes(row.status);
        remove.onclick = async () => {
          try {
            const done = await confirmDeletion({title: `删除阅卷记录「${row.filename}」`,
              lines: ['上传的答卷、识读出的答卷文字和评分结果', '保存的答卷页面图片和逐题核对的处理过程'], action: () => postDelete(`/api/grading/${row.id}/delete`)});
            if (done) history();
          } catch (e) { historyError(e.message); }
        };
        const item = el('div', undefined, 'grading-history-row'); item.append(button, remove);
        $('grading-history').append(item);
      }
    } catch(e) { historyError(e.message); }
  }
  async function poll(id) {
    const row = await api('/api/grading/' + id);
    if (activeId !== id) return;
    render(row);
    const pending = BUSY.includes(row.status);
    if (pending) timer = setTimeout(() => poll(id).catch(e => message(e.message)), 1800);
    else await history();
  }
  async function open(id) {
    clearTimeout(timer); activeId = id; message('');
    try { localStorage.setItem('grading-last-id',id); } catch (_) {}
    await poll(id);
  }
  $('grading-form').onsubmit = async event => {
    event.preventDefault(); message('');
    const mode = answerMode(), paper = $('grading-paper').files[0];
    const reference = mode === 'file' ? $('grading-reference').files[0] : null, quiz = mode === 'quiz' ? $('grading-quiz').value : '';
    if (!paper) return message('请选择学生作答材料。');
    if (mode === 'quiz' && !quiz) return message('请选择学生作答对应的题组，或改选其他答案来源。');
    if (mode === 'file' && !reference) return message('请选择参考答案文件；没有答案时可改选「由模型推导」。');
    if (paper.size + (reference?.size || 0) > 10 * 1024 * 1024) return message('上传文件总大小不能超过10 MB。');
    const body = new FormData(); body.append('paper',paper);
    if (reference) body.append('reference',reference);
    body.append('requirements',$('grading-requirements').value);
    if (quiz) body.append('quiz_id', quiz);
    if ($('grading-student').value) body.append('student_id', $('grading-student').value);
    $('grading-submit').disabled = true;
    try {
      const response = await fetch('/api/grading',{method:'POST',body});
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || '上传失败。');
      await open(data.id); await history();
    } catch(e) { message(e.message); }
    finally { $('grading-submit').disabled = false; }
  };
  function answerMode() { return document.querySelector('input[name=grading-answer]:checked')?.value || 'file'; }
  function syncAnswerMode() {
    $('grading-answer-quiz').hidden = answerMode() !== 'quiz';
    $('grading-answer-file').hidden = answerMode() !== 'file';
  }
  for (const input of document.querySelectorAll('input[name=grading-answer]')) input.onchange = syncAnswerMode;
  async function quizzes() {
    const select = $('grading-quiz'), selected = select.value;
    const data = await api('/api/quizzes');
    select.replaceChildren(el('option', '请选择题组'));select.firstChild.value = '';
    for (const q of data.quizzes.filter(q => q.status === 'succeeded')) {
      const option = el('option', `${q.title} · ${q.options.count} 题${q.lecture_id ? ' · 讲义配套题' : ''} · ${new Date(q.created_at).toLocaleString('zh-CN')}`);
      option.value = q.id; select.append(option);
    }
    if (Array.from(select.options).some(o => o.value === selected)) select.value = selected;
    // With finished quizzes available, grading against them is the default: it keeps the point mapping.
    if (!quizzesLoaded && select.options.length > 1) document.querySelector('input[name=grading-answer][value=quiz]').checked = true;
    quizzesLoaded = true; syncAnswerMode();
  }
  let quizzesLoaded = false;
  // 这是谁的作答: students of the current class first; none chosen by default.
  async function students() {
    const select = $('grading-student'), selected = select.value;
    const data = await api('/api/course-tasks'), scope = window.workspaceScope;
    const members = new Set(scope?.classStudents() || []), cls = scope?.klass();
    const option = s => { const o = el('option', `${s.name} · ${s.subtitle}`); o.value = s.id; return o; };
    const group = (label, list) => { const g = el('optgroup'); g.label = label; g.append(...list.map(option)); return g; };
    const inClass = data.students.filter(s => members.has(s.id)), others = data.students.filter(s => !members.has(s.id));
    select.replaceChildren(el('option', '不选择'), ...(cls && inClass.length
      ? [group(cls.name, inClass), ...(others.length ? [group('其他学生', others)] : [])] : data.students.map(option)));
    select.firstChild.value = '';
    if (Array.from(select.options).some(o => o.value === selected)) select.value = selected;
  }
  window.addEventListener('hashchange', () => { if (location.hash === '#grading') { quizzes().catch(() => {}); students().catch(() => {}); } });
  window.addEventListener('scope-changed', () => students().catch(() => {}));
  quizzes().catch(() => {});
  students().catch(() => {});
  $('grading-refresh').onclick = history;
  window.addEventListener('grading-history-open', history);
  history();
  try { const id = localStorage.getItem('grading-last-id'); if (id) open(id).catch(e => message(e.message)); } catch (_) {}
})();
