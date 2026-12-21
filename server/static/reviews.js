(() => {
const categoryLabels = {math:'数学运算或条件', terminology:'术语', citation_support:'引用支持', scope:'目标或范围', structure:'结构或篇幅', other:'其他'};
const supportLabels = {not_applicable:'不适用', unreviewed:'尚未核查', supported:'支持', unsupported:'不支持', unclear:'依据不足或不确定'};
const statusLabels = {unreviewed:'原稿未复核', draft:'草稿', needs_revision:'待修订', reviewed:'已复核'};
let reviewLecture = null, lectureReviewData = null, selectedRevision = 0, reviewSession = 0;
let editorSession = 0, editorBase = 0, editorData = null, saving = false, currentReport = null;
const stamp = iso => new Date(iso).toLocaleString('zh-CN', {month:'numeric', day:'numeric', hour:'2-digit', minute:'2-digit'});
const post = body => ({method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});

function drawQuality(report, origin, version=null) {
  $('quality-panel').hidden=!report;$('quality-jump').hidden=!report;
  currentReport=report;
  window.drawHandoff?.(report);
  if (!report) return;
  const reviewed=version?.status==='reviewed';
  const warnings=report.automatic.filter(c=>c.status==='warning').length;
  // The full panel sits below a long lecture; this line keeps warnings visible above it.
  const labels=report.automatic.filter(c=>c.status==='warning').map(c=>c.label);
  $('quality-jump').className='quality-jump'+(warnings?' has-warning':'');
  $('quality-jump').textContent=warnings?`自动检查：${warnings} 处需要留意（${labels.join('、')}） · 查看 ↓`:'自动检查未发现问题 · 查看 ↓';
  $('quality-details').open=false;
  $('quality-version').textContent=report.version;
  $('quality-summary').textContent=`${origin || '当前文本检查'} · `+(warnings?`${warnings} 处需要留意。`:'未发现问题。')+(reviewed?'这一版已复核。':'自动检查只核对规则，内容是否正确需由教师判断。');
  const checkCard=c=>{
    const box=el('div',undefined,'check-item '+(c.status==='warning'?'check-warning':''));
    box.append(el('strong',c.label),el('p',c.detail,'helper'));return box;
  };
  $('quality-warnings').replaceChildren(...report.automatic.filter(c=>c.status==='warning').map(checkCard));
  if(!warnings)$('quality-warnings').append(el('p','自动检查未发现问题。','helper'));
  $('automatic-checks').replaceChildren(...report.automatic.filter(c=>c.status!=='warning').map(checkCard));
  if(!report.automatic.some(c=>c.status!=='warning'))$('automatic-checks').append(el('p','没有其他自动检查结果。','helper'));
  $('teacher-checks').replaceChildren(...(reviewed?[el('p','这一版已复核。','helper')]:report.teacher_review.map(c=>el('p',c.label,'helper'))));
  $('citation-checks').replaceChildren();
  for (const c of report.citation_locations) {
    const box=el('div',undefined,'history-card');box.append(el('strong',`正文第 ${c.line} 行`),el('p',c.excerpt,'helper'));
    for(const id of new Set(c.material_ids)) {
      const m=reviewLecture?.context.materials.find(m=>String(m.id)===id);
      box.append(el('p',m?`M${id} · ${m.title}\n${m.content}`:`M${id} 不在这份讲义的资料中。`,'current-summary'));
    }
    for(const id of c.visual_ids||[]){const v=reviewLecture?.context.visual_evidence?.find(v=>v.citation_id===id);box.append(el('p',v?id+' · '+v.content:id+' 不在这份讲义的资料中。','current-summary'));}
    $('citation-checks').append(box);
  }
  if(!report.citation_locations.length)$('citation-checks').append(el('p','未检测到引用标记。','helper'));
}
// Problems written down with earlier releases. Nothing adds to them now; they stay readable here.
function drawIssues(version){
  const issues=lectureReviewData?.issues||[];
  $('old-issues').hidden=!issues.length;
  $('old-issues-title').textContent=`此前记录的问题（${issues.length}）`;
  $('lecture-issues').replaceChildren(...issues.map(issue=>{
    const card=el('details',undefined,'history-card');
    const source=issue.target_revision===0?'原稿':`R${issue.target_revision}`;
    card.append(el('summary',`问题 #${issue.id} · ${categoryLabels[issue.category]} · ${source} 第 ${issue.start_line}—${issue.end_line} 行`),el('p',issue.excerpt,'current-summary'),el('p',issue.detail,'helper'));
    const cited=issue.visual_citation_id||(issue.material_id&&`M${issue.material_id}`);
    if(cited)card.append(el('p',`${cited} 引用判断：${supportLabels[issue.support]}`,'helper'));
    const handled=version?.resolutions?.find(r=>r.issue_id===issue.id);
    if(handled)card.append(el('p','处理说明：'+handled.note,'helper'));
    card.append(el('p',`${issue.recorder} · ${new Date(issue.created_at).toLocaleString('zh-CN')}`,'helper'));
    return card;
  }));
}
function currentReviewVersion(){return selectedRevision===0?lectureReviewData?.original:lectureReviewData?.revisions.find(r=>r.revision_number===selectedRevision);}
function reviewError(message){$('review-error').textContent=message||'';$('review-error').hidden=!message;}
// The items the teacher has ticked on the version being read. Ticks written by earlier releases
// (one per item, on a saved version) count too.
function tickedItems(){
  const version=currentReviewVersion();
  const legacy=Object.keys(version?.checklist||{}).filter(code=>version.checklist[code]);
  return new Set([...(lectureReviewData?.ticks?.[selectedRevision]||[]),...legacy]);
}
const pendingItems=()=>(currentReport?.teacher_review||[]).filter(item=>!tickedItems().has(item.code));
let tickQueue=Promise.resolve();
// Rows change at once; the saves go out one after another, and a failed one is undone.
function toggleItems(codes,checked){
  const lecture=reviewLecture,revision=selectedRevision,session=reviewSession;
  if(!lecture||!lectureReviewData)return Promise.resolve();
  const ticks=lectureReviewData.ticks||(lectureReviewData.ticks={});
  const before=[...(ticks[revision]||[])];
  ticks[revision]=checked?[...new Set([...before,...codes])]:before.filter(code=>!codes.includes(code));
  reviewError('');window.syncHandoff?.();drawActions();
  const body=codes.length>1&&checked?[{revision,code:'*',checked}]:codes.map(code=>({revision,code,checked}));
  tickQueue=tickQueue.then(async()=>{
    try{
      let saved=null;
      for(const one of body)saved=(await api(`/api/lectures/${lecture.id}/review-ticks`,post(one))).ticks;
      if(session===reviewSession&&saved)lectureReviewData.ticks=saved;
    }catch(err){
      if(session!==reviewSession)return;
      ticks[revision]=before;reviewError('这一项保存失败：'+err.message);
    }
    if(session===reviewSession){window.syncHandoff?.();drawActions();}
  });
  return tickQueue;
}
window.reviewChecks={
  ready:()=>Boolean(lectureReviewData&&currentReviewVersion()),
  reviewed:()=>currentReviewVersion()?.status==='reviewed',
  ticked:tickedItems,
  toggle:toggleItems,
};
// 「完成复核」and「编辑正文」act on the version being read. 「完成复核」opens once every item is ticked.
function drawActions(locked=busy){
  const version=currentReviewVersion(), done=version?.status==='reviewed', left=version&&!done?pendingItems().length:0;
  const button=$('mark-reviewed');
  button.textContent=done?'已复核':left?`还差 ${left} 项`:'完成复核';
  button.disabled=locked||saving||!version||done||left>0;
  button.classList.toggle('is-ready',Boolean(version)&&!done&&!left&&!locked&&!saving);
  button.classList.toggle('is-done',Boolean(done));
  $('edit-lecture').disabled=locked||saving||!version;
}
function clearLectureReview(){
  reviewSession++;reviewLecture=null;lectureReviewData=null;selectedRevision=0;reviewError('');
  resetLectureEvaluation();
  $('version-controls').hidden=true;$('quality-panel').hidden=true;$('quality-jump').hidden=true;$('result-status').hidden=true;
  drawActions();updateDownloadLabel();
}
function setReviewBusy(value){$('lecture-version').disabled=value;drawActions(value);}
function drawVersionControls(){
  const original=el('option','模型原稿 · 未复核');original.value='0';
  $('lecture-version').replaceChildren(original,...lectureReviewData.revisions.map(r=>{const o=el('option',`R${r.revision_number} · ${statusLabels[r.status]} · ${stamp(r.created_at)}`);o.value=r.revision_number;return o;}));
  $('lecture-version').value=String(selectedRevision);$('version-controls').hidden=false;
  const version=currentReviewVersion();
  // The chip in the bar: which version is being read and its state when it was saved.
  const chip=$('result-status');chip.hidden=false;chip.dataset.status=version?.status||'unreviewed';
  chip.textContent=`${selectedRevision?'R'+selectedRevision:'原稿'} · ${{draft:'草稿',needs_revision:'待修订',reviewed:'已复核'}[version?.status]||'未复核'}`;
  drawLectureEvaluation();
  drawIssues(version);window.syncHandoff?.();drawActions();
}
async function loadLectureReview(result){
  const session=++reviewSession;reviewLecture=result;selectedRevision=0;lectureReviewData=null;reviewError('');
  resetLectureEvaluation();
  $('version-controls').hidden=true;$('result-status').hidden=true;$('old-issues').hidden=true;drawActions();
  drawQuality(result.quality_report || result.citation_check.quality_report,result.quality_report_origin || '生成时留存');
  try{
    const data=await api(`/api/lectures/${result.id}/review`);
    if(session!==reviewSession)return;
    lectureReviewData=data;
    // Open at the newest version: the lecture list shows its state, and 完成复核 marks what is on the page.
    if(data.revisions.length)showReviewVersion(data.revisions[0].revision_number);else drawVersionControls();
  }catch(err){if(session===reviewSession)reviewError(err.message+' 请重新打开讲义。');}
}
function showReviewVersion(number){
  selectedRevision=number;const version=currentReviewVersion();if(!version)return;
  reviewError('');
  const r={...reviewLecture,content:version.content,revision_number:number,review_status:version.status};
  if(number){r.quality_report=version.quality_report;r.quality_report_origin='修订保存时检查';r.citation_check={has_citations:!!version.quality_report.citation_locations.length,quality_report:version.quality_report};}
  showResult(r,false);drawQuality(r.quality_report||r.citation_check.quality_report,r.quality_report_origin||'生成时留存',number?version:null);drawVersionControls();
  updateDownloadLabel();
  if(number){$('lecture-meta').textContent=`教师修订 R${number} · ${statusLabels[version.status]} · ${new Date(version.created_at).toLocaleString('zh-CN')}`;$('review-note').textContent='复核状态由教师标记；自动检查不能证明内容正确。';const trace=$('input-trace-note');trace.textContent+=' 当前正文是教师修订版，生成记录对应的是模型原稿。';}
}
$('lecture-version').onchange=()=>showReviewVersion(Number($('lecture-version').value));

const evaluatingLectures=new Set();
const evaluationLabels={ready:'可直接使用',minor:'小改可用',major:'需大改',unusable:'暂不可用'};
const evaluationFields={accuracy:'内容正确性',coverage:'目标覆盖',citations:'引用支持',
  adaptation:'学情适配',improvements:'整体修改方向'};

function evaluationStatus(message){
  const status=$('lecture-evaluation-status');
  status.textContent=message;
  status.hidden=!message;
}

function resetLectureEvaluation(){
  $('lecture-evaluation').hidden=true;
  $('lecture-evaluation-report').open=false;
  evaluationStatus('');
}

const evaluationPriorities={high:'授课前必查',medium:'建议修改',low:'细节改进'};

function drawEvaluationFindings(report){
  const section=$('lecture-evaluation-findings');
  const findings=report.findings;
  section.hidden=!Array.isArray(findings);
  if(section.hidden){section.replaceChildren();return;}
  if(!findings.length){
    section.replaceChildren(el('p','AI 未列出具体修改项。','helper'));
    return;
  }
  const list=el('ol',undefined,'evaluation-findings');
  for(const finding of findings){
    const item=el('li');
    item.append(el('strong',evaluationPriorities[finding.priority]+' · '+evaluationFields[finding.category]));
    if(finding.location==='matched'){
      item.append(el('p',`原稿第 ${finding.line} 行「${finding.quote}」`,'helper'));
    }else if(finding.location==='unverified'){
      item.append(el('p','引文未能定位，请核查原稿。','helper'));
    }
    item.append(el('p',finding.issue),el('p','建议：'+finding.action));
    list.append(item);
  }
  section.replaceChildren(el('h3','优先修改清单'),list);
}

function drawLectureEvaluation(){
  const record=lectureReviewData.ai_evaluation;
  const button=$('run-lecture-evaluation');
  button.disabled=evaluatingLectures.has(reviewLecture.id);
  button.textContent=button.disabled?'正在评估原稿…':record?'重新评估原稿':'AI 评估原稿';
  $('lecture-evaluation-report').hidden=!record;
  if(record){
    $('lecture-evaluation-summary').textContent='AI 判断 · '+evaluationLabels[record.report.usability];
    drawEvaluationFindings(record.report);
    const items=Object.entries(evaluationFields).flatMap(([key,label])=>[el('dt',label),el('dd',record.report[key])]);
    items.push(el('dt','评估模型'),el('dd',record.evaluator_model));
    $('lecture-evaluation-content').replaceChildren(...items);
  }
  $('lecture-evaluation').hidden=false;
}

$('run-lecture-evaluation').onclick=async()=>{
  const id=reviewLecture?.id;
  if(!lectureReviewData||evaluatingLectures.has(id))return;
  evaluatingLectures.add(id);
  drawLectureEvaluation();
  evaluationStatus('');
  try{
    const result=await api(`/api/lectures/${id}/ai-evaluation`,{method:'POST'});
    if(reviewLecture?.id!==id||!lectureReviewData)return;
    lectureReviewData.ai_evaluation=result.ai_evaluation;
    $('lecture-evaluation-report').open=true;
    evaluationStatus('已保存 AI 评估。');
  }catch(err){
    if(reviewLecture?.id===id&&lectureReviewData)evaluationStatus(err.message);
  }finally{
    evaluatingLectures.delete(id);
    if(reviewLecture?.id===id&&lectureReviewData)drawLectureEvaluation();
  }
};

async function markReviewed(){
  const version=currentReviewVersion();
  if(!reviewLecture||!version||version.status==='reviewed'||busy||saving||pendingItems().length)return;
  const session=reviewSession,lecture=reviewLecture;
  saving=true;drawActions();reviewError('');
  try{
    // No content is sent: the server keeps the text of this version exactly.
    const data=await api(`/api/lectures/${lecture.id}/revisions`,post({expected_revision:lectureReviewData.expected_revision,base_revision:selectedRevision,status:'reviewed',confirmed:true}));
    if(session!==reviewSession)return;
    lectureReviewData=data;showReviewVersion(data.saved_revision);
    window.ui?.celebrate($('mark-reviewed'));window.ui?.toast('复核完成，这一版已确定');
  }catch(err){
    // Saved somewhere else meanwhile: read the versions again so that the next click can work.
    if(err.status===409){
      try{const data=await api(`/api/lectures/${lecture.id}/review`);if(session===reviewSession){lectureReviewData=data;drawVersionControls();}}catch{}
    }
    if(session===reviewSession)reviewError(err.message);
  }finally{saving=false;drawActions();}
}
$('mark-reviewed').onclick=markReviewed;

function editorError(message){$('lecture-editor-error').textContent=message||'';$('lecture-editor-error').hidden=!message;}
const editorBaseVersion=()=>editorBase===0?editorData.original:editorData.revisions.find(r=>r.revision_number===editorBase);
const unixLines=text=>text.replace(/\r\n?/g,'\n');   // what the text box holds
function drawSave(){$('save-revision').disabled=saving||!editorData||$('revision-content').value===unixLines(editorBaseVersion().content);}
function setEditorBusy(value){saving=value;for(const id of ['close-lecture-editor','reload-lecture-review','revision-content'])$(id).disabled=value;drawSave();drawActions();}
function drawEditorHistory(){
  $('revision-history').replaceChildren(...editorData.revisions.map(r=>{
    const card=el('details',undefined,'history-card');
    card.append(el('summary',`R${r.revision_number} · ${statusLabels[r.status]} · 基于 ${r.base_revision?`R${r.base_revision}`:'原稿'} · ${stamp(r.created_at)}`),el('p',`新增 ${r.changes.added_lines} 行，移除或替换 ${r.changes.removed_lines} 行。`,'helper'));
    // Earlier releases asked for these; they are shown where they were filled in.
    const filled=[r.recorder&&'记录者：'+r.recorder,r.reason&&'说明：'+r.reason,r.review_seconds&&`用时 ${r.review_seconds} 秒`].filter(Boolean);
    if(filled.length)card.append(el('p',filled.join(' · '),'helper'));
    const checked=Object.entries(editorData.review_items).filter(([key])=>r.checklist[key]).map(([,label])=>label);
    if(checked.length)card.append(el('p','保存时确认：'+checked.join('；'),'helper'));
    for(const resolution of r.resolutions)card.append(el('p',`问题 #${resolution.issue_id} 处理说明：${resolution.note}`,'helper'));
    for(const c of r.changes.changed_blocks)card.append(el('pre',`原第 ${c.before_start} 行起：\n${c.before.join('\n') || '（空）'}\n\n修订第 ${c.after_start} 行起：\n${c.after.join('\n') || '（空）'}`,'trace-text'));
    return card;
  }));
  $('revision-history-box').hidden=!editorData.revisions.length;
}
function drawEditor(preserve=false){
  $('lecture-editor-base').textContent=`基于 ${editorBase?`R${editorBase}`:'模型原稿'}；保存为新版本，原稿和以前的版本都保留。`;
  if(!preserve)$('revision-content').value=editorBaseVersion().content;
  $('reload-lecture-review').hidden=true;
  drawEditorHistory();drawRevisionPreview();drawSave();$('lecture-editor-content').hidden=false;
}
// Source on the left, the page as it will read on the right (issue #5): the same renderer as the workbench.
let previewTimer=0;
function drawRevisionPreview(){clearTimeout(previewTimer);const text=$('revision-content').value;$('revision-preview').replaceChildren(...(text.trim()?[renderMarkdown(text)]:[el('p','正文为空。','helper')]));}
function followSource(){const source=$('revision-content'),preview=$('revision-preview'),range=source.scrollHeight-source.clientHeight;if(range>0)preview.scrollTop=(preview.scrollHeight-preview.clientHeight)*source.scrollTop/range;}
$('revision-content').addEventListener('input',()=>{drawSave();clearTimeout(previewTimer);previewTimer=setTimeout(()=>{drawRevisionPreview();followSource();},150);});
$('revision-content').addEventListener('scroll',followSource,{passive:true});
// Side by side, the preview is exactly as tall as the source, also after the teacher drags the box taller.
if(typeof ResizeObserver==='function')new ResizeObserver(()=>{const source=$('revision-content');$('revision-preview').style.blockSize=source.offsetHeight&&matchMedia('(min-width: 861px)').matches?source.offsetHeight+'px':'';}).observe($('revision-content'));
async function openLectureEditor(){
  if(!reviewLecture || busy)return;
  const session=++editorSession;editorBase=selectedRevision;editorData=null;editorError('');$('lecture-editor-content').hidden=true;$('reload-lecture-review').hidden=true;$('lecture-editor-status').textContent='正在读取…';$('lecture-editor').showModal();
  try{const data=await api(`/api/lectures/${reviewLecture.id}/review`);if(session!==editorSession||!$('lecture-editor').open)return;editorData=data;drawEditor();$('lecture-editor-status').textContent='';}catch(err){if(session===editorSession)editorError(err.message);}
}
$('edit-lecture').onclick=openLectureEditor;
$('close-lecture-editor').onclick=()=>{if(!saving){editorSession++;$('lecture-editor').close();}};
$('lecture-editor').addEventListener('cancel',e=>{if(saving)e.preventDefault();else editorSession++;});
$('reload-lecture-review').onclick=async()=>{
  if(!reviewLecture||saving)return;setEditorBusy(true);editorError('');
  try{
    editorData=await api(`/api/lectures/${reviewLecture.id}/review`);drawEditor(true);
    const newest=editorData.revisions[0]?.revision_number;
    $('lecture-editor-status').textContent=`已重新读取，你的修改仍保留。当前最新版本是 ${newest?'R'+newest:'原稿'}，点「保存」将另存为新版本。`;
  }catch(err){editorError(err.message);}finally{setEditorBusy(false);}
};
$('revision-form').onsubmit=async e=>{
  e.preventDefault();if(saving||!editorData||$('save-revision').disabled)return;editorError('');setEditorBusy(true);
  try{
    const data=await api(`/api/lectures/${reviewLecture.id}/revisions`,post({expected_revision:editorData.expected_revision,base_revision:editorBase,content:$('revision-content').value,status:'draft',confirmed:true}));
    lectureReviewData=data;editorSession++;$('lecture-editor').close();showReviewVersion(data.saved_revision);window.ui?.toast(`已保存为 R${data.saved_revision}，原稿保留`);
  }catch(err){editorError(err.message);$('reload-lecture-review').hidden=err.status!==409;}
  finally{setEditorBusy(false);}
};

function displaySectionRevision(lecture,bundle){
  if(reviewLecture?.id!==lecture.id)resetLectureEvaluation();
  reviewSession++;reviewLecture=lecture;lectureReviewData=bundle;
  selectedRevision=bundle.saved_revision;showReviewVersion(selectedRevision);
}
Object.assign(window, {loadLectureReview, clearLectureReview, setReviewBusy, displaySectionRevision});
})();
$('quality-jump').onclick=()=>$('quality-panel').scrollIntoView({behavior:'smooth',block:'start'});
