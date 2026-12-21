// Every value below is displayed as text. Model/user input is never HTML.
let lectureTraceId = null, dialogTraceId = null, traceSession = 0;
const runLabels = {running: '未完成', succeeded: '讲义已保存', failed: '生成失败'};
const runLabel = run => run.error_code === 'cancelled' ? '已取消' : runLabels[run.status];
function clearLectureTrace() {
  lectureTraceId = null;
  $('view-input').disabled = true;
  $('input-trace-note').hidden = true;
}
function showLectureTrace(result) {
  lectureTraceId = result.generation_run_id || null;
  $('view-input').disabled = !lectureTraceId;
  $('input-trace-note').hidden = false;
  $('input-trace-note').textContent = lectureTraceId
    ? '已保存本次生成的输入'
    : '这份较早的讲义没有保存完整的提示词和参数，无法还原当时的生成过程；学生信息和资料仍可查看。';
}
function showFailedTrace(runId) {
  if (!runId) return;
  lectureTraceId = runId;
  $('view-input').disabled = false;
  $('input-trace-note').hidden = false;
  $('input-trace-note').textContent = '本次未生成完整讲义，可在「记录」里查看状态并重试。';
}
async function refreshRuns() {
  const data = await api('/api/generation-runs');
  const rows = data.runs.map(run => {
    const button = el('button', undefined, 'run-history-item');
    button.type = 'button';
    button.append(el('span', `${run.name} · ${run.ppt_generation?(run.status==='succeeded'?'PPT 已生成':'PPT · '+runLabel(run)):run.section_rewrite?(run.status==='succeeded'?'章节候选已生成':runLabel(run)):run.design_review?(run.status==='succeeded'?'课堂设计'+({confirmed:'已确认',revised:'已按意见重做'}[run.design_follow_up]||'待确认'):'课堂设计 · '+runLabel(run)):runLabel(run)}`, 'run-' + run.status),
                  el('span', run.topic, 'helper'));
    button.onclick = () => openTrace(run.id);
    return button;
  });
  if (!rows.length) rows.push(el('p', '暂无生成记录。已有讲义可在「最近生成」查看。', 'helper'));
  (window.ui?.morph || ((box, nodes) => box.replaceChildren(...nodes)))($('generation-runs'), rows);
  $('retry-interrupted').hidden = !data.interrupted;
  $('retry-interrupted').textContent = `重试全部中断的任务（${data.interrupted || 0}）`;
}
$('retry-interrupted').onclick = async () => {
  const button = $('retry-interrupted'), note = $('retry-interrupted-note');
  button.disabled = true;
  try {
    const data = await api('/api/jobs/retry-interrupted', {method: 'POST'});
    note.textContent = `已按原输入重新排队 ${data.queued} 份，在「后台任务」查看进度。`
      + (data.skipped.length ? `另有 ${data.skipped.length} 份没有排上：${data.skipped[0].error}` : '');
  } catch (err) { note.textContent = err.message; }
  finally {
    note.hidden = false; button.disabled = false;
    refreshRuns().catch(() => {});
    if (typeof window.refreshWorkspaceJobs === 'function') window.refreshWorkspaceJobs().catch(() => {});
  }
};
const lessonTypes = {new: '新授', practice: '巩固', correction: '纠错', review: '复习'};
const lessonDetails = {brief: '简明提纲', standard: '常规讲解', detailed: '详细讲解'};
function teachingText(o) {
  if (!o) return '历史输入未设置';
  return [`${o.duration} 分钟`, lessonTypes[o.lesson_type] || o.lesson_type, lessonDetails[o.detail] || o.detail,
    `例题 ${o.examples} 道`, `练习 ${o.exercises} 道`, o.target_characters ? `约 ${o.target_characters} 字` : ''].filter(Boolean).join('，');
}
function traceError(message) {
  $('trace-dialog-error').textContent = message || '';
  $('trace-dialog-error').hidden = !message;
}
function drawTrace(run) {
  const payload = run.request_payload || {};
  const edit=run.context.section_edit;const saved=run.response_metadata.saved_revision;
  const ppt=run.context.ppt_export;
  const messages = Array.isArray(payload.messages) ? payload.messages : [];
  $('trace-title').textContent = `生成记录 · ${edit&&run.status==='succeeded'?'章节候选已生成':runLabel(run)}`;
  $('trace-status').textContent = run.status === 'running'
    ? '记录尚未结束，可能仍在处理或曾中断，请刷新核查。'
    : run.status === 'succeeded' ? '已生成讲义。' : '此记录没有进入成功讲义历史。';
  if(run.response_metadata?.operation==='lesson_design'){$('trace-title').textContent=`生成记录 · 课堂设计已生成`;$('trace-status').textContent='这是一份等待教师确认的课堂设计，还不是讲义；确认后另建一条记录写教师详案。可从“后台任务”重新打开确认窗口。';}
  if(edit&&run.status==='succeeded')$('trace-status').textContent=saved?`本次章节修改已另存为 R${saved} 草稿。`:`章节候选尚未采用，可从后台任务恢复预览；原讲义未修改。`;
  if(ppt){$('trace-title').textContent=`PPT 生成记录 · ${run.status==='succeeded'?'课件已生成':runLabel(run)}`;$('trace-status').textContent=`来源：${ppt.base_revision?'R'+ppt.base_revision:'原稿'} · ${ppt.slide_count} 页；课件需单独教师复核，可从后台任务恢复预览。`;}
  traceError(!run.integrity_valid ? '这条记录的内容与保存时不一致，可能已被改动。' : run.error_message);
  $('trace-call-note').textContent = run.attempted_at
    ? `已尝试调用模型 · ${new Date(run.attempted_at).toLocaleString('zh-CN')}`
    : '输入已准备好，尚未调用模型。即使设置或资料检查未通过，也可在这里查看输入。';
  $('trace-metadata').replaceChildren();
  // Prompt versions, fingerprints and error codes are for development; the release client leaves them out.
  const dev = document.body.dataset.release !== 'true';
  const usage = run.usage?.total_tokens ? `${run.usage.total_tokens} tokens` : '未记录';
  for (const [label, value] of [
    ...(dev ? [['提示词版本', run.prompt_version], ['输入格式版本', run.input_version]] : []),
    ['所选模型', payload.model || '未记录'], ['实际响应的模型', run.response_metadata.response_model || '未记录'],
    ['记录时间', new Date(run.created_at).toLocaleString('zh-CN')],
    ['结束时间', run.finished_at ? new Date(run.finished_at).toLocaleString('zh-CN') : '尚未确认'],
    ['耗时', run.elapsed_seconds === null ? '未记录' : `${Number(run.elapsed_seconds).toFixed(2)} 秒`],
    ...(dev ? [['输入 SHA-256', run.request_sha256]] : []), ['模型用量', usage],
    ...(run.response_metadata.stages ? [['分阶段调用记录', (!dev ? '' : run.response_metadata.generation_mode === 'designed-v1'
        ? '下面是课堂设计阶段的请求；各环节的请求在此基础上结合课堂设计生成。'
        : '下面是大纲阶段的请求；各章节的请求在此基础上结合大纲生成。')
      + (run.response_metadata.stages.length ? '' : '\n没有完成的模型调用。')
      + run.response_metadata.stages.map(s => `\n${({outline: '大纲', design: '课堂设计', 'design-patch': '课堂设计（局部修正）'})[s.stage] || s.stage} · 第 ${s.attempt} 次 · ${s.characters} 汉字 · ${s.seconds} 秒`
        + (s.total_tokens ? ` · ${s.total_tokens} tokens` : '')
        + (s.problems.length ? ' · 未通过：' + s.problems.slice(0, 3).join('；') + (s.problems.length > 3 ? `；另有 ${s.problems.length - 3} 条` : '') : '')
        + (dev ? ' · 请求 SHA-256 ' + s.request_sha256.slice(0, 12) : '')).join('').replace(/^\n/, '')]] : []),
    ...(dev ? [['失败分类', run.error_code ? `${run.error_stage} / ${run.error_code}` : '无已记录失败']] : [])
  ]) $('trace-metadata').append(el('dt', label), el('dd', value));
  const context = run.context;
  $('trace-context-summary').textContent = [
    `学生：${context.student.name}`, `备课副本 / 主题：${run.topic}`,
    `本次目标：${run.goal}`, `主题默认目标：${context.topic.goal}`,
    `学习特点：${context.student.profile}`,
    `备注：${context.teaching_options?.requirements || '无'}`,
    ...(context.learner_note ? [`历史学生观察：${context.learner_note}`] : []),
    `授课设置：${teachingText(context.teaching_options)}`,
    ...(edit ? [`章节调整：${edit.base_revision?'R'+edit.base_revision:'原稿'} / ${edit.title}；要求：${edit.instruction||edit.action}`] : []),
    `副本教案：${context.topic.lesson_plan || '未填写教案正文。'}`,
    '知识状态：' + context.states.map(s => `${s.name}：${s.label}`).join('；'),
    '课程材料：' + context.materials.map(m => `M${m.id} ${m.title}`).join('；')
  ].join('\n\n');
  $('trace-system').textContent = messages.find(m => m.role === 'system')?.content || '记录中缺少系统提示词。';
  $('trace-user').textContent = messages.find(m => m.role === 'user')?.content || '记录中缺少用户输入。';
  $('trace-parameters').textContent = JSON.stringify(Object.fromEntries(Object.entries(payload).filter(([key]) => key !== 'messages')), null, 2);
  $('trace-body').textContent = run.request_body;
  $('trace-output-section').hidden = !run.content;
  $('trace-output-title').textContent = run.status === 'succeeded' ? '输出正文（仍需教师审核）' : '部分输出（生成失败，不能当作完整讲义）';
  $('trace-output').textContent = run.content;
  $('download-input').hidden = !run.integrity_valid || !run.request_payload;
  $('download-input').href = `/api/generation-runs/${run.id}/input`;
  $('download-input').download = `generation-${run.id}-input.json`;
  $('retry-run').hidden = run.status !== 'failed' || !run.integrity_valid || !run.request_payload;
  $('retry-run').dataset.runId = run.id;
  $('trace-content').hidden = false;
}
async function openTrace(runId) {
  dialogTraceId = runId;
  const session = ++traceSession;
  traceError('');
  $('trace-content').hidden = true;
  $('download-input').hidden = true;
  $('retry-run').hidden = true;
  $('trace-title').textContent = '生成记录';
  $('trace-status').textContent = '正在读取保存的输入…';
  if (!$('trace-dialog').open) $('trace-dialog').showModal();
  try {
    const run = await api(`/api/generation-runs/${runId}`);
    if (session === traceSession && $('trace-dialog').open) drawTrace(run);
  } catch (err) {
    if (session === traceSession) { traceError(err.message); $('trace-status').textContent = '记录暂时无法读取。'; }
  }
}
$('view-input').onclick = () => { if (lectureTraceId) openTrace(lectureTraceId); };
$('reload-trace').onclick = () => { if (dialogTraceId) openTrace(dialogTraceId); };
$('close-trace').onclick = () => { traceSession++; $('trace-dialog').close(); };
$('trace-dialog').addEventListener('cancel', () => { traceSession++; });
$('refresh-runs').onclick = () => refreshRuns().catch(err => error(err.message));
refreshRuns().catch(() => { $('generation-runs').replaceChildren(el('p', '记录暂时无法读取，请刷新。', 'helper')); });
