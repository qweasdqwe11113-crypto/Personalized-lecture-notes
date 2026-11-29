(() => {
const categoryLabels = {math:'数学运算或条件', terminology:'术语', citation_support:'引用支持', scope:'目标或范围', structure:'结构或篇幅', other:'其他'};
const supportLabels = {not_applicable:'不适用', unreviewed:'尚未核查', supported:'支持', unsupported:'不支持', unclear:'依据不足或不确定'};
const statusLabels = {unreviewed:'原稿未审核', draft:'草稿', needs_revision:'待修订', reviewed:'教师已审核'};
let reviewLecture = null, lectureReviewData = null, selectedRevision = 0, reviewSession = 0;
let editorSession = 0, editorBase = 0, editorData = null, editorSaving = false;

function drawQuality(report, origin, teacherRecord=null) {
  $('quality-panel').hidden=!report;$('quality-jump').hidden=!report;
  window.drawHandoff?.(report, teacherRecord);
  if (!report) return;
  const warnings=report.automatic.filter(c=>c.status==='warning').length;
  // The full panel sits below a long lecture; this line keeps warnings visible above it.
  const labels=report.automatic.filter(c=>c.status==='warning').map(c=>c.label);
  $('quality-jump').className='quality-jump'+(warnings?' has-warning':'');
  $('quality-jump').textContent=warnings?`程序检查：${warnings} 项需查看（${labels.join('、')}） · 查看详情 ↓`:'程序检查未发现需提醒的问题；数学、来源与教学调整仍需教师复核 · 查看 ↓';
  $('quality-details').open=false;
  $('quality-version').textContent=report.version;
  $('quality-summary').textContent=`${origin || '当前文本检查'} · 程序提示 ${warnings} 项；`+(teacherRecord?.status==='reviewed'?'该版本保存了教师审核判断，程序结果不替代该判断。':'数学、来源支持与教学调整仍待教师复核。');
  const checkCard=c=>{
    const box=el('div',undefined,'check-item '+(c.status==='warning'?'check-warning':''));
    box.append(el('strong',(c.status==='pass'?'已检查 · ':'需查看 · ')+c.label),el('p',c.detail,'helper'));return box;
  };
  $('quality-warnings').replaceChildren(...report.automatic.filter(c=>c.status==='warning').map(checkCard));
  if(!warnings)$('quality-warnings').append(el('p','程序暂未发现需提醒的问题。','helper'));
  $('automatic-checks').replaceChildren(...report.automatic.filter(c=>c.status!=='warning').map(checkCard));
  if(!report.automatic.some(c=>c.status!=='warning'))$('automatic-checks').append(el('p','暂无其余程序检查结果。','helper'));
  const confirmed=c=>!!teacherRecord?.checklist?.[c.code];
  const pending=report.teacher_review.filter(c=>!confirmed(c));
  $('teacher-checks-title').textContent='待确认事项';
  $('teacher-checks').replaceChildren(...pending.map(c=>el('p',c.label,'helper')));
  if(!pending.length)$('teacher-checks').append(el('p','该版本保存时已确认全部复核事项。','helper'));
  $('confirmed-teacher-checks').replaceChildren(...report.teacher_review.filter(confirmed).map(c=>el('p','保存时已确认 · '+c.label,'helper')));
  if(!report.teacher_review.some(confirmed))$('confirmed-teacher-checks').append(el('p','尚无已确认的复核事项。','helper'));
  $('citation-checks').replaceChildren();
  for (const c of report.citation_locations) {
    const box=el('div',undefined,'history-card');box.append(el('strong',`正文第 ${c.line} 行`),el('p',c.excerpt,'helper'));
    for(const id of new Set(c.material_ids)) {
      const m=reviewLecture?.context.materials.find(m=>String(m.id)===id);
      box.append(el('p',m?`M${id} · ${m.title}\n${m.content}`:`M${id} 不在材料快照中。`,'current-summary'));
    }
    for(const id of c.visual_ids||[]){const v=reviewLecture?.context.visual_evidence?.find(v=>v.citation_id===id);box.append(el('p',v?id+' · '+v.content:id+' 不在来源快照中。','current-summary'));}
    $('citation-checks').append(box);
  }
  if(!report.citation_locations.length)$('citation-checks').append(el('p','未检测到引用标记。','helper'));
}
function issueCards(issues, resolutions, container) {
  container.replaceChildren();
  for(const issue of issues){
    const card=el('details',undefined,'history-card');
    const source=issue.target_revision===0?'原稿':`R${issue.target_revision}`;
    card.append(el('summary',`问题 #${issue.id} · ${categoryLabels[issue.category]} · ${source} 第 ${issue.start_line}—${issue.end_line} 行`),el('p',issue.excerpt,'current-summary'),el('p',issue.detail,'helper'));
    if(issue.visual_citation_id)card.append(el('p',`${issue.visual_citation_id} 引用判断：${supportLabels[issue.support]}（记录者判断）`,'helper'));
    if(issue.material_id)card.append(el('p',`M${issue.material_id} 引用判断：${supportLabels[issue.support]}（记录者判断）`,'helper'));
    const handled=resolutions?.find(r=>r.issue_id===issue.id);
    card.append(el('p',handled?'此版本的处理说明：'+handled.note:'此版本没有记录该问题的处理说明。','helper'),el('p',`${issue.source==='feedback'?'回复稿问题核对':'教师记录'} · ${issue.recorder} · ${new Date(issue.created_at).toLocaleString('zh-CN')}`,'helper'));
    container.append(card);
  }
  if(!issues.length)container.append(el('p','尚无具体问题记录；不表示讲义已通过审核。','helper'));
}
function clearLectureReview(){
  reviewSession++;reviewLecture=null;lectureReviewData=null;selectedRevision=0;
  $('edit-lecture').disabled=true;$('version-controls').hidden=true;$('quality-panel').hidden=true;$('quality-jump').hidden=true;$('result-status').hidden=true;
  updateDownloadLabel();
}
function setReviewBusy(value){$('edit-lecture').disabled=value||!lectureReviewData;$('lecture-version').disabled=value;}
function currentReviewVersion(){return selectedRevision===0?lectureReviewData?.original:lectureReviewData?.revisions.find(r=>r.revision_number===selectedRevision);}
function drawVersionControls(){
  const original=el('option','模型原稿 · 未审核');original.value='0';
  $('lecture-version').replaceChildren(original,...lectureReviewData.revisions.map(r=>{const o=el('option',`R${r.revision_number} · ${statusLabels[r.status]} · ${r.recorder}`);o.value=r.revision_number;return o;}));
  $('lecture-version').value=String(selectedRevision);$('version-controls').hidden=false;
  const version=currentReviewVersion();
  // The chip in the bar: which version is being read and its state when it was saved.
  const chip=$('result-status');chip.hidden=false;chip.dataset.status=version?.status||'unreviewed';
  chip.textContent=`${selectedRevision?'R'+selectedRevision:'原稿'} · ${{draft:'草稿',needs_revision:'待修订',reviewed:'已审核'}[version?.status]||'未审核'}`;
  const pending=lectureReviewData.issues.filter(i=>!version?.resolutions?.some(r=>r.issue_id===i.id)).length;
  // Which version and its state are named by the picker above and the chip in the bar.
  $('version-status').textContent=pending?`${pending} 条问题还没写处理说明`:'';
  const handled=issue=>version?.resolutions?.some(r=>r.issue_id===issue.id);
  issueCards(lectureReviewData.issues.filter(issue=>!handled(issue)),version?.resolutions,$('lecture-issues'));
  issueCards(lectureReviewData.issues.filter(handled),version?.resolutions,$('resolved-lecture-issues'));
  if(!pending)$('lecture-issues').replaceChildren();
  if(!lectureReviewData.issues.some(handled))$('resolved-lecture-issues').replaceChildren(el('p','此版本尚无问题处理说明。','helper'));
}
async function loadLectureReview(result){
  const session=++reviewSession;reviewLecture=result;selectedRevision=0;lectureReviewData=null;
  $('edit-lecture').disabled=true;$('version-controls').hidden=true;$('result-status').hidden=true;$('lecture-issues').replaceChildren(window.ui?.skeleton(3,'正在读取问题与版本…')||el('p','正在读取问题与版本…','helper'));
  drawQuality(result.quality_report || result.citation_check.quality_report,result.quality_report_origin || '生成时留存');
  try{
    const data=await api(`/api/lectures/${result.id}/review`);
    if(session!==reviewSession)return;
    lectureReviewData=data;drawVersionControls();$('edit-lecture').disabled=busy;
  }catch(err){if(session===reviewSession)$('lecture-issues').replaceChildren(el('p',err.message+' 请重新打开讲义。','check-warning'));}
}
function showReviewVersion(number){
  selectedRevision=number;const version=currentReviewVersion();if(!version)return;
  const r={...reviewLecture,content:version.content,revision_number:number,review_status:version.status};
  if(number){r.quality_report=version.quality_report;r.quality_report_origin='修订保存时检查';r.citation_check={has_citations:!!version.quality_report.citation_locations.length,quality_report:version.quality_report};}
  showResult(r,false);drawQuality(r.quality_report||r.citation_check.quality_report,r.quality_report_origin||'生成时留存',number?version:null);drawVersionControls();
  updateDownloadLabel();
  if(number){$('lecture-meta').textContent=`教师修订 R${number} · ${statusLabels[version.status]} · ${version.recorder} · ${new Date(version.created_at).toLocaleString('zh-CN')}`;$('review-note').textContent='审核状态和问题处理是记录者在该版本保存时的判断；程序检查不能证明内容正确，新增问题另行显示。';const trace=$('input-trace-note');trace.textContent+=' 当前正文为教师修订，生成输入对应模型原稿。';}
}
$('lecture-version').onchange=()=>showReviewVersion(Number($('lecture-version').value));

function editorError(message){$('lecture-editor-error').textContent=message||'';$('lecture-editor-error').hidden=!message;}
function setEditorBusy(value){editorSaving=value;for(const id of ['save-revision','save-issue','close-lecture-editor','reload-lecture-review'])$(id).disabled=value;}
function drawEditorHistory(){
  $('revision-history').replaceChildren();
  for(const r of editorData.revisions){
    const card=el('details',undefined,'history-card');card.append(el('summary',`R${r.revision_number} · ${statusLabels[r.status]} · 基于 ${r.base_revision?`R${r.base_revision}`:'原稿'}`),el('p',`${r.recorder} · ${new Date(r.created_at).toLocaleString('zh-CN')} · 自报用时 ${r.review_seconds===0?'未记录':r.review_seconds+' 秒'}`,'helper'),el('p','理由：'+r.reason,'helper'),el('p',`新增 ${r.changes.added_lines} 行，移除或替换 ${r.changes.removed_lines} 行。`,'helper'));
    for(const c of r.changes.changed_blocks)card.append(el('pre',`原第 ${c.before_start} 行起：\n${c.before.join('\n') || '（空）'}\n\n修订第 ${c.after_start} 行起：\n${c.after.join('\n') || '（空）'}`,'trace-text'));
    const checked=Object.entries(editorData.review_items).filter(([key])=>r.checklist[key]).map(([,label])=>label);
    card.append(el('p','保存时确认：'+(checked.join('；')||'尚未确认检查项'),'helper'));
    for(const resolution of r.resolutions)card.append(el('p',`问题 #${resolution.issue_id} 处理说明：${resolution.note}`,'helper'));
    $('revision-history').append(card);
  }
  if(!editorData.revisions.length)$('revision-history').append(el('p','尚无修订。原稿另行保留。','helper'));
}
function drawResolutions(preserve=false){
  const previous=new Map();
  if(preserve)for(const box of $('revision-resolutions').querySelectorAll('.resolution-row'))previous.set(Number(box.dataset.issueId),{checked:box.querySelector('input').checked,note:box.querySelector('textarea').value});
  const base=editorBase===0?editorData.original:editorData.revisions.find(r=>r.revision_number===editorBase);
  $('revision-resolutions').replaceChildren();
  for(const issue of editorData.issues){
    const old=previous.get(issue.id), saved=base.resolutions?.find(r=>r.issue_id===issue.id);
    const box=el('div',undefined,'resolution-row history-card');box.dataset.issueId=issue.id;
    const label=el('label',undefined,'check-row');const checkbox=el('input');checkbox.type='checkbox';checkbox.checked=old?old.checked:false;
    label.append(checkbox,document.createTextNode(`已处理问题 #${issue.id} · ${categoryLabels[issue.category]}（对应 ${issue.target_revision?`R${issue.target_revision}`:'原稿'}）`));
    const note=el('textarea');note.rows=2;note.maxLength=800;note.value=old?old.note:saved?.note||'';note.setAttribute('aria-label',`问题 ${issue.id} 的处理理由`);
    box.append(label,el('p',issue.excerpt+'\n'+issue.detail,'helper'),note);$('revision-resolutions').append(box);
  }
  if(!editorData.issues.length)$('revision-resolutions').append(el('p','尚无具体问题记录。','helper'));
}
function drawEditor(preserve=false){
  const base=editorBase===0?editorData.original:editorData.revisions.find(r=>r.revision_number===editorBase);
  const newest=editorData.revisions[0]?.revision_number||0;
  $('lecture-editor-title').textContent='编辑与审核';
  $('lecture-editor-base').textContent=`本次基于 ${editorBase?`R${editorBase}`:'模型原稿'}；当前最新修订 ${newest?`R${newest}`:'尚无'}。另存新版本，保留原文与历史。`;
  $('issue-base-note').textContent=`问题位置对应已保存的 ${editorBase?`R${editorBase}`:'原稿'}；未保存的正文修改不能作为问题锚点。`;
  if(!preserve){
    $('revision-content').value=base.content;$('revision-status').value='draft';$('revision-recorder').value='';$('revision-reason').value='';$('revision-seconds').value='0';
    $('revision-checklist').replaceChildren(...Object.entries(editorData.review_items).map(([key,text])=>{const label=el('label',undefined,'check-row');const input=el('input');input.type='checkbox';input.dataset.checkKey=key;input.checked=false;label.append(input,document.createTextNode(text));return label;}));
    $('issue-form').reset();$('issue-material').replaceChildren(...reviewLecture.context.materials.map(m=>{const o=el('option',`M${m.id} · ${m.title}`);o.value='M'+m.id;return o;}),...(reviewLecture.context.visual_evidence||[]).map(v=>{const o=el('option',v.citation_id+' · '+v.label);o.value=v.citation_id;return o;}));
  }
  $('revision-confirmed').checked=false;$('issue-confirmed').checked=false;drawResolutions(preserve);drawEditorHistory();drawIssueMaterial();drawRevisionPreview();$('lecture-editor-content').hidden=false;
}
function drawIssueMaterial(){
  $('issue-source-fields').hidden=$('issue-category').value!=='citation_support';
  const m=reviewLecture?.context.materials.find(m=>'M'+m.id===$('issue-material').value);
  const v=(reviewLecture?.context.visual_evidence||[]).find(v=>v.citation_id===$('issue-material').value);
  $('issue-material-content').textContent=m?m.content+'\n来源：'+m.source_title+' · '+m.section:v?v.content+'\n识读模型：'+v.model:'没有对应来源。';
}
$('issue-category').onchange=drawIssueMaterial;$('issue-material').onchange=drawIssueMaterial;
// Source on the left, the page as it will read on the right (issue #5): the same renderer as the workbench.
let previewTimer=0;
function drawRevisionPreview(){clearTimeout(previewTimer);const text=$('revision-content').value;$('revision-preview').replaceChildren(...(text.trim()?[renderMarkdown(text)]:[el('p','正文为空。','helper')]));}
function followSource(){const source=$('revision-content'),preview=$('revision-preview'),range=source.scrollHeight-source.clientHeight;if(range>0)preview.scrollTop=(preview.scrollHeight-preview.clientHeight)*source.scrollTop/range;}
$('revision-content').addEventListener('input',()=>{for(const c of $('revision-checklist').querySelectorAll('input'))c.checked=false;$('revision-confirmed').checked=false;clearTimeout(previewTimer);previewTimer=setTimeout(()=>{drawRevisionPreview();followSource();},150);});
$('revision-content').addEventListener('scroll',followSource,{passive:true});
// Side by side, the preview is exactly as tall as the source, also after the teacher drags the box taller.
if(typeof ResizeObserver==='function')new ResizeObserver(()=>{const source=$('revision-content');$('revision-preview').style.blockSize=source.offsetHeight&&matchMedia('(min-width: 861px)').matches?source.offsetHeight+'px':'';}).observe($('revision-content'));
async function openLectureEditor(){
  if(!reviewLecture || busy)return;
  const session=++editorSession;editorBase=selectedRevision;editorData=null;editorError('');$('lecture-editor-content').hidden=true;$('lecture-editor-status').textContent='正在读取审核与问题记录…';$('lecture-editor').showModal();
  try{const data=await api(`/api/lectures/${reviewLecture.id}/review`);if(session!==editorSession||!$('lecture-editor').open)return;editorData=data;drawEditor();$('lecture-editor-status').textContent='填写修改理由与用时后另存。记录者为本地手填，尚无身份认证。';}catch(err){if(session===editorSession)editorError(err.message);}
}
$('edit-lecture').onclick=openLectureEditor;
$('close-lecture-editor').onclick=()=>{if(!editorSaving){editorSession++;$('lecture-editor').close();}};
$('lecture-editor').addEventListener('cancel',e=>{if(editorSaving)e.preventDefault();else editorSession++;});
$('reload-lecture-review').onclick=async()=>{if(!reviewLecture||editorSaving)return;setEditorBusy(true);editorError('');try{editorData=await api(`/api/lectures/${reviewLecture.id}/review`);drawEditor(true);$('lecture-editor-status').textContent='已重新读取，正文和填写内容保留；请核对新增记录，并重新确认。';}catch(err){editorError(err.message);}finally{setEditorBusy(false);}};
$('revision-form').onsubmit=async e=>{
  e.preventDefault();if(editorSaving||!editorData)return;editorError('');setEditorBusy(true);
  const checklist=Object.fromEntries([...$('revision-checklist').querySelectorAll('input')].map(c=>[c.dataset.checkKey,c.checked]));
  const resolutions=[...$('revision-resolutions').querySelectorAll('.resolution-row')].filter(c=>c.querySelector('input').checked).map(c=>({issue_id:Number(c.dataset.issueId),note:c.querySelector('textarea').value}));
  try{
    const data=await api(`/api/lectures/${reviewLecture.id}/revisions`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:editorData.expected_revision,base_revision:editorBase,content:$('revision-content').value,status:$('revision-status').value,recorder:$('revision-recorder').value,reason:$('revision-reason').value,review_seconds:Number($('revision-seconds').value),checklist,resolutions,confirmed:$('revision-confirmed').checked})});
    lectureReviewData=data;editorData=data;editorBase=data.saved_revision;showReviewVersion(editorBase);drawEditor(true);$('lecture-editor-status').textContent=`已另存 R${editorBase}，原稿未改动；检查与修改位置已留存。`;window.ui?.toast(`已另存为 R${editorBase}，原稿未改动`);
  }catch(err){editorError(err.message);$('revision-confirmed').checked=false;}finally{setEditorBusy(false);}
};
$('issue-form').onsubmit=async e=>{
  e.preventDefault();if(editorSaving||!editorData)return;editorError('');setEditorBusy(true);
  const citation=$('issue-category').value==='citation_support';
  try{
    const data=await api(`/api/lectures/${reviewLecture.id}/issues`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({expected_revision:editorData.expected_revision,target_revision:editorBase,category:$('issue-category').value,excerpt:$('issue-excerpt').value,detail:$('issue-detail').value,material_id:citation&&$('issue-material').value.startsWith('M')?Number($('issue-material').value.slice(1)):null,visual_citation_id:citation&&$('issue-material').value.startsWith('V')?$('issue-material').value:null,support:citation?$('issue-support').value:'not_applicable',recorder:$('issue-recorder').value,confirmed:$('issue-confirmed').checked})});
    lectureReviewData=data;editorData=data;drawVersionControls();drawEditor(true);$('lecture-editor-status').textContent='问题已保存，原文位置与引用判断已留存；正文输入保持不变。';
  }catch(err){editorError(err.message);$('issue-confirmed').checked=false;}finally{setEditorBusy(false);}
};

function displaySectionRevision(lecture,bundle){reviewSession++;reviewLecture=lecture;lectureReviewData=bundle;selectedRevision=bundle.saved_revision;showReviewVersion(selectedRevision);$('edit-lecture').disabled=busy;}
async function prefillCitationReview(sourceId,lineNumber,support){
 await openLectureEditor();if(!editorData||!$('lecture-editor').open)return;
 const version=currentReviewVersion();const lines=version.content.split('\n');
 let start=Math.max(0,lineNumber),end=Math.min(lines.length,start+1),excerpt=lines.slice(start,end).join('\n');
 if(lineNumber<0){const found=lines.findIndex(line=>line.includes('['+sourceId+']'));start=Math.max(0,found);end=start+1;excerpt=lines.slice(start,end).join('\n');}
 while(excerpt&&version.content.indexOf(excerpt)!==version.content.lastIndexOf(excerpt)&&(start>0||end<lines.length)){start=Math.max(0,start-1);end=Math.min(lines.length,end+1);excerpt=lines.slice(start,end).join('\n');if(excerpt.length>1200){excerpt='';break;}}
 $('issue-category').value='citation_support';$('issue-material').value=sourceId;$('issue-support').value=support;$('issue-excerpt').value=excerpt.length<=1200?excerpt:'';
 $('issue-confirmed').checked=false;drawIssueMaterial();$('issue-detail').focus();
 $('lecture-editor-status').textContent='已定位来源与保存版本，请核对原文、填写判断依据和记录者后确认保存。';
}
window.prefillCitationReview=prefillCitationReview;
Object.assign(window, {loadLectureReview, clearLectureReview, setReviewBusy, displaySectionRevision});
})();
$('quality-jump').onclick=()=>$('quality-panel').scrollIntoView({behavior:'smooth',block:'start'});
