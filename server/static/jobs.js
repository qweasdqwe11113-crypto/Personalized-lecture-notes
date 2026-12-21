(() => {
const labels={queued:'排队中',running:'生成中',succeeded:'已保存',failed:'失败',interrupted:'进程中断',cancelled:'已取消'};
// A design waits for the teacher until it is confirmed (its lecture is being written or is written) or redone.
const designWords={confirmed:'已确认',revised:'已按意见重做'},designWord=job=>designWords[job.design_follow_up]||'待确认';
let watchSession=0;
const stopButton=$('stop-generation');
const isActive=job=>['queued','running'].includes(job.status);
const canStop=job=>job.status==='queued'||(job.status==='running'&&!job.ppt_generation&&!job.section_rewrite);
const stopJob=id=>api('/api/jobs/'+encodeURIComponent(id)+'/cancel',{method:'POST'});
// A note a submission adds to its own job's progress line, e.g. that the 学情补充 was not found yet.
const jobNotes={};
let jobsRequest=0, renderedJobsRequest=0, jobsTimer;
async function refreshJobs(){
 const request=++jobsRequest;
 const data=await api('/api/jobs?active=1');
 if(request<renderedJobsRequest)return;
 renderedJobsRequest=request;
 const rows=data.jobs.map(job=>{
  const kind=job.ppt_generation?'授课 PPT':job.section_rewrite?'章节调整':job.design_review?'课堂设计':'';
  const label=job.status==='running'?'进行中':labels[job.status];
  const b=el('button',[kind,label,job.name,job.topic].filter(Boolean).join(' · '));
  const date=new Date(job.created_at).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit'});
  b.append(el('span',date,'history-date'));
  b.type='button';
  b.onclick=()=>{if(!busy)watchJob(job.id);};
  const row=el('div',undefined,'job-row');
  row.dataset.jobId=job.id;
  row.append(b);
  if(canStop(job)){
   const cancel=el('button',job.status==='queued'?'取消排队':'停止生成','secondary');
   cancel.type='button';
   cancel.onclick=async()=>{
    cancel.disabled=true;
    try{await stopJob(job.id);}
    catch(e){error(e.message);cancel.disabled=false;}
    await refreshJobs().catch(()=>{});
   };
   row.append(cancel);
  }
  return row;
 });
 (window.ui?.morph||((box,nodes)=>box.replaceChildren(...nodes)))($('jobs-list'),rows);
 $('jobs-panel').hidden=rows.length===0;
}
const onLectureRecords=()=>/^#(?:records(?:\/lectures)?|support-modules)$/.test(window.location?.hash||'');
function watchJobsPanel(){
 clearTimeout(jobsTimer);
 if(!onLectureRecords())return;
 refreshJobs().catch(()=>{});
 jobsTimer=setTimeout(watchJobsPanel,3000);
}
async function checkHealth(){
 try{
  const h=await api('/api/health');
  // A short checklist a teacher can read: what is set up on this computer. No model is called.
  $('health-summary').textContent=[[h.database_ok,'课程和讲义数据','正常','无法读取'],[h.endpoint_format_ok,'模型服务地址','已填写','未填写'],[h.model_present,'语言模型名称','已填写','未填写'],[h.key_present,'访问密钥','已填写','未填写（本机模型可以不填）']]
    .map(([ok,name,yes,no])=>`${ok?'✓':'○'}  ${name}：${ok?yes:no}`).join('\n')+'\n\n这里检查设置是否齐全。要验证连接，请到「设置 → 语言模型」点「测试文本生成」。';
  modelConfigured=h.database_ok&&h.endpoint_format_ok&&h.model_present;
  if(!busy)$('generate').disabled=!modelConfigured||!hasGenerationBasis(current);
 }catch(e){$('health-summary').textContent=e.message;}
}
// One place builds the lesson settings, so a single job and a class batch freeze the same choices.
window.generationPayload=()=>({topic:$('topic').value,goal:$('goal').value,personalization_mode:$('personalization-mode').value,retrieval_mode:$('retrieval-mode').value,teaching_options:readTeachingOptions(),visual_analysis_ids:typeof selectedVisualAnalyses==='function'?selectedVisualAnalyses():[],generation_mode:$('generation-mode').value||'designed-v1',lecture_format:$('lecture-format').value||'rich-v1',design_review:$('design-review').checked,...(typeof retrievalSelection==='function'&&retrievalSelection()?{retrieval_chunk_ids:retrievalSelection()}:{}),...(typeof learnerAgentId==='function'&&learnerAgentId()?{learner_agent_id:learnerAgentId()}:{})});
async function watchJob(id){
 if(typeof openWorkspacePage==="function")openWorkspacePage("workbench");
 const session=++watchSession;let saved=0;
 let stopping=false;
 stopButton.hidden=true;stopButton.disabled=false;
 stopButton.onclick=async()=>{
   stopping=true;stopButton.disabled=true;
   stopButton.textContent='正在停止…';
   try { await stopJob(id); }
   catch(e){if(session===watchSession&&!stopButton.hidden){error(e.message);stopping=false;stopButton.disabled=false;}}
 };
 setBusy(true);error('');clearResult();$('empty').hidden=true;$('loading').hidden=false;
 window.liveLecture?.start(id);
 try{
  while(session===watchSession){
   const job=await api('/api/jobs/'+id);
   if(session!==watchSession)break;
   stopButton.hidden=!canStop(job);
   stopButton.textContent=stopping?'正在停止…':job.status==='queued'?'取消排队':'停止生成';
   if(job.ppt_generation){$('loading').hidden=true;setBusy(false);await window.watchPresentationJob(id);break;}
   if(job.section_rewrite){$('loading').hidden=true;setBusy(false);await window.watchSectionJob(id);break;}
   const wait=Math.max(0,Math.floor((Date.now()-new Date(job.created_at).getTime())/1000));
   $('progress').textContent=`${labels[job.status]} · 已等待 ${wait} 秒`+(job.status==='queued'?` · 等待位置 ${job.queue_position}`:'');
   if(job.status==='running')$('progress').textContent+=window.liveLecture?.active()?' · 以下为实时预览，保存前会自动检查':' · 正在等待模型响应';
   if(jobNotes[id]&&isActive(job))$('progress').textContent+=jobNotes[id];
   if(job.confirmation_pending)throw new Error('任务结束状态未能确认，请到「记录 → 讲义记录 → 生成历史」查看，必要时重启知页。');
   if(job.status==='succeeded'&&job.design_review){
     // A design is not a lecture yet: the teacher confirms or edits it, and that starts the writing job.
     window.liveLecture?.stop();$('loading').hidden=true;$('empty').hidden=false;
     if(job.design_follow_up)$('progress').textContent=`这份课堂设计${designWord(job)}`;
     else{$('progress').textContent=`课堂设计已生成 · 确认后再写教师详案`;window.zhiyeDesktop?.notify?.('课堂设计已生成',`${job.topic} · 确认后再写教师详案`);}
     await window.openDesignReview(job.run_id);break;
   }
   if(job.status==='succeeded'){
     const r=await api('/api/lectures/'+job.lecture_id);
     // The page shows how long it took; 查看生成输入 keeps the raw usage object.
     const usage=job.usage||{};r.job_usage=usage;
     restoreLectureSettings(r);showResult(r,true,false);
     saved=r.id;$('progress').textContent=`讲义已保存 · 用时 ${Number(job.elapsed_seconds).toFixed(0)} 秒`;
     window.zhiyeDesktop?.notify?.('讲义已生成',job.topic);
     await refreshHistory();break;
   }
   if(job.status==='cancelled'){
     $('progress').textContent=job.error_message||'已停止生成。';$('empty').hidden=false;
     refreshRuns().catch(()=>{});break;
   }
   if(['failed','interrupted'].includes(job.status)){
     error(job.error_message||'任务未完成，请到「记录 → 讲义记录 → 生成历史」查看。');$('empty').hidden=false;window.zhiyeDesktop?.notify?.('讲义没有生成完成',job.error_message||'请到「记录 → 讲义记录 → 生成历史」查看。');
     showFailedTrace(job.run_id);await refreshRuns();break;
   }
   await new Promise(resolve=>setTimeout(resolve,1000));
  }
 }catch(e){error(e.message+' 可到「记录 → 讲义记录」查看任务进度或生成历史。');$('empty').hidden=false;}
 finally{delete jobNotes[id];if(session===watchSession){stopButton.hidden=true;stopButton.onclick=null;window.liveLecture?.stop();$('loading').hidden=true;setBusy(false);if(saved)window.ui?.done($('generate'),'已保存');refreshJobs().catch(()=>{});}}
}
$('generate-form').onsubmit=async e=>{
 e.preventDefault();if(busy||!current)return;
 setBusy(true);error('');$('progress').textContent='正在提交…';
 const early=typeof learnerAgentRunning==='function'&&await learnerAgentRunning()?' · 学情补充尚未完成，本次使用已勾选的资料':'';
 try{
  const job=await api('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...window.generationPayload(),...(typeof window.lectureTarget==='function'?window.lectureTarget():{student_id:Number($('student').value)}),plan_overrides:typeof readLecturePlan==='function'?readLecturePlan():{}})});
  if(early)jobNotes[job.id]=early;
  await refreshJobs().catch(()=>{});await watchJob(job.id);
 }catch(e){error(e.message);setBusy(false);}
};
$('retry-run').onclick=async()=>{
 if(busy){traceError('当前页面正在查看另一个任务，请等待完成。');return;}
 const button=$('retry-run');button.disabled=true;
 try{
   const job=await api(`/api/generation-runs/${button.dataset.runId}/retry`,{method:'POST'});
   $('trace-dialog').close();await refreshJobs().catch(()=>{});await watchJob(job.id);
 }catch(e){traceError(e.message);}finally{button.disabled=false;}
};
window.refreshWorkspaceJobs=refreshJobs;window.watchLectureJob=watchJob;
$('check-health').onclick=checkHealth;
$('refresh-jobs').onclick=()=>refreshJobs().catch(e=>error(e.message));
window.addEventListener('hashchange',watchJobsPanel);
if(onLectureRecords())watchJobsPanel();
else refreshJobs().catch(()=>{});
checkHealth();
})();
