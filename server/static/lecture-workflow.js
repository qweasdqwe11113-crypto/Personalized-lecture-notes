/* Teacher-visible plans and citations always read the saved lecture snapshot. */
function drawLecturePlan(ctx,snapshot=false){
 const box=$('lecture-plan');box.replaceChildren();
 for(const p of ctx.personalization_plan||[]){
  const item=el('div',undefined,'plan-item');item.append(el('strong',p.name),el('p','依据：'+p.evidence,'helper'));
  for(const warning of p.warnings||[])item.append(el('p',warning,'check-warning'));
  const label=el('label','本次怎么讲');const input=el('textarea');input.rows=2;input.maxLength=400;input.value=p.action;input.dataset.knowledgeId=p.knowledge_id;input.dataset.initialAction=p.action;input.dataset.teacherModified=String(p.teacher_modified);input.disabled=busy;label.append(input);item.append(label);box.append(item);
 }
 if(!box.children.length)box.append(el('p',ctx.personalization_mode==='none'?'无画像讲义采用通用讲解，不含针对个人的安排。':'这份讲义生成时未保存讲解安排。','helper'));
 $('input-budget-note').textContent=(snapshot?'这里显示生成时保存的安排。再次生成会使用最新资料；如需按原输入重试，请在失败记录里操作。 ':'')+(ctx.input_budget?`本次材料约 ${ctx.input_budget.material_characters} 字符。`+' '+(ctx.input_budget.notes||[]).join(' ')+(ctx.input_budget.omitted_material_ids?.length?' 未纳入本次：'+ctx.input_budget.omitted_material_ids.map(i=>'M'+i).join('、')+'。':''):'');
}
function readLecturePlan(){return Object.fromEntries(Array.from($('lecture-plan').querySelectorAll('textarea')).filter(n=>n.value!==n.dataset.initialAction||n.dataset.teacherModified==='true').map(n=>[n.dataset.knowledgeId,n.value]));}
function setLecturePlanBusy(value){$('lecture-plan').querySelectorAll('textarea').forEach(n=>n.disabled=value);}
function drawResultPlan(row){
 const plans=row.context.personalization_plan||[],timing=row.arrangement||[];const box=$('result-plan-content');box.replaceChildren();$('result-plan').hidden=!plans.length&&!timing.length;
 // The suggested timing lives here, not in the lecture: the lecture is what the teacher teaches from.
 if(timing.length){
  for(const t of timing){const item=el('div',undefined,'plan-item plan-time');item.append(el('strong',`${t.start}—${t.end} 分钟　${t.title}${t.focus?'（重点）':''}`));
   if(t.students)item.append(el('p','学生：'+t.students,'helper'));if(t.items)item.append(el('p','题目：'+t.items,'helper'));if(t.if_short)item.append(el('p','时间不够时：'+t.if_short,'helper'));box.append(item);}
  box.append(el('p','时间按题量估算，是建议，不是计时。','helper'));
  if(plans.length)box.append(el('h3','知识点讲解安排','plan-heading'));}
 for(const p of plans){const item=el('div',undefined,'plan-item');item.append(el('strong',p.name),el('p','依据：'+p.evidence,'helper'),el('p','安排：'+p.action));
  const button=el('button','查看对应讲解','secondary');button.type='button';button.onclick=()=>{const mark=$('lecture').querySelector(`[data-plan-id="${p.knowledge_id}"]`);if(mark){mark.scrollIntoView({block:'center',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});mark.tabIndex=-1;mark.focus({preventScroll:true});}else{button.textContent='本版本未标记对应位置，请人工核对。';}};item.append(button);box.append(item);
 }
 if(plans.length)box.append(el('p','定位标记只表示正文中有对应内容，是否落实、是否适合学生，仍需教师判断。','helper'));
}
function openCitationSource(id){
 if(!lastResult)return;
 const ctx=lastResult.context;
 const material=id.startsWith('M')?ctx.materials.find(m=>'M'+m.id===id):null;
 const visual=id.startsWith('V')?(ctx.visual_evidence||[]).find(v=>v.citation_id===id):null;
 $('source-title').textContent='核查来源 ['+id+']';$('source-content').replaceChildren();
 $('source-status').textContent=`${lastResult.revision_number?'R'+lastResult.revision_number:'原稿'} 的资料原文；编号有效不代表原文支持这一结论。`;
 if(material){$('source-content').append(el('h3',material.title),el('p',material.content,'source-excerpt'),el('p',material.source_title+' · '+material.section,'helper'));
  if(material.selection)$('source-content').append(el('p',`这是原文的节选，原文共 ${material.selection.original_characters} 字。`,'helper'));
  const url=sourceHref(material.source_url);
  if(/^https?:\/\//i.test(url)||url.startsWith('/api/uploads/')){const link=el('a','打开原始资料');link.href=url;link.target='_blank';link.rel='noopener noreferrer';$('source-content').append(link);}
 }else if(visual){const image=el('img');image.src='/api/vision/images/'+encodeURIComponent(visual.image_id);image.alt=visual.label;image.className='source-image';$('source-content').append(image,el('p',visual.content,'source-excerpt'),el('p','由视觉模型 '+visual.model+' 识读。','helper'));
 }else $('source-content').append(el('p','此编号不在这份讲义的资料中，请更正正文。','check-warning'));
 if(!$('source-dialog').open)$('source-dialog').showModal();
}
$('close-source').onclick=()=>$('source-dialog').close();
