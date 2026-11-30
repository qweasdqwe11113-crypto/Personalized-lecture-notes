(() => {
 const channels=['llm','vlm','embedding'];
 const LABELS={llm:'语言模型',vlm:'视觉模型',embedding:'嵌入模型'};
 const KINDS={chat:'文字',vision:'视觉',embedding:'嵌入',other:'其他'};
 const FITS={llm:['chat','vision'],vlm:['vision'],embedding:['embedding']};
 const form=document.getElementById('model-settings-form');
 if(!form)return;
 const status=document.getElementById('model-settings-status');
 const failure=document.getElementById('model-settings-error');
 const save=document.getElementById('save-model-settings');
 const versions={llm:0,vlm:0,embedding:0};
 const keyPresent={llm:false,vlm:false,embedding:false};
 const savedUrl={llm:'',vlm:'',embedding:''};
 const loaded={};   // each card as last read from or written to the server
 let testing=0,saving=false;
 // A saved key goes only to the service it was saved for (same scheme, host and port). The server
 // applies the same rule; this line tells the teacher before a test comes back refused.
 const origin=url=>{try{return new URL(url).origin;}catch{return '';}};
 function keyHint(name){
  const now=origin(document.getElementById(name+'-base-url').value.trim());
  const kept=keyPresent[name]&&now!==''&&now===origin(savedUrl[name]);
  document.getElementById(name+'-api-key').placeholder=kept?'已配置 · 留空保留原密钥':keyPresent[name]?'服务地址已更换 · 请重新填写密钥，无鉴权的服务可留空':'未配置 · 可填写新密钥';
 }
 // Inside the desktop client the saved settings can take effect at once: it restarts the service
 // and reloads this window. A save that changes anything asks for that in a dialog; after
 // 「稍后重启」 the banner above the form keeps the button in sight. A browser cannot restart it.
 const desktop=window.zhiyeDesktop,restartRow=document.querySelector('.model-restart-row');
 const restartButton=document.getElementById('model-restart');
 const restartDialog=document.getElementById('restart-dialog');
 const restartConfirm=document.getElementById('restart-dialog-confirm');
 const restartLater=document.getElementById('restart-dialog-later');
 const offerRestart=needed=>{if(restartRow)restartRow.hidden=!(needed&&desktop?.restartBackend);};
 async function restart(){
  restartButton.disabled=true;status.textContent='正在重启服务…';
  try{await desktop.restartBackend();}
  catch(e){restartButton.disabled=false;failure.textContent=e.message||'重启失败。';failure.hidden=false;}
 }
 function askRestart(){
  if(!restartDialog||restartDialog.open)return;
  const can=Boolean(desktop?.restartBackend);
  document.getElementById('restart-dialog-text').textContent=can?'现在重启吗？大约几秒，正在运行的生成任务会中断。':'请重启教学服务后生效。使用客户端时，在客户端右上角「应用菜单」里点「重启服务」。';
  restartConfirm.hidden=!can;
  restartLater.textContent=can?'稍后重启':'知道了';
  restartDialog.showModal();
  restartLater.focus();
 }
 restartButton?.addEventListener('click',restart);
 restartConfirm?.addEventListener('click',()=>{restartDialog.close();restart();});
 const input=(name,field)=>document.getElementById(name+'-'+field);
 const controls=()=>Array.from(form.querySelectorAll('input,button,select,textarea'));
 function channel(name){return {base_url:input(name,'base-url').value.trim(),model:input(name,'model').value.trim(),api_key:input(name,'api-key').value,clear_key:input(name,'clear-key').checked};}
 function render(data){
  for(const name of channels){
   const c=data.channels[name];
   loaded[name]={base_url:c.base_url,model:c.model};
   input(name,'base-url').value=c.base_url;
   input(name,'model').value=c.model;
   input(name,'api-key').value='';
   input(name,'clear-key').checked=false;
   keyPresent[name]=Boolean(c.key_present);savedUrl[name]=c.base_url;
   keyHint(name);
  }
 }
 async function request(url,payload){
  const response=await fetch(url,payload?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)}:undefined);
  let data;try{data=await response.json();}catch{throw new Error('服务未返回有效响应，请确认本地服务仍在运行。');}
  if(!response.ok)throw new Error(data.error||'操作失败，请重试。');
  return data;
 }
 // Fill one card as if the teacher had typed it, so the usual "changed, test again" state follows.
 function setChannel(name,values){
  if(values.base_url!==undefined)input(name,'base-url').value=values.base_url;
  if(values.model!==undefined)input(name,'model').value=values.model;
  if(values.api_key)input(name,'api-key').value=values.api_key;
  if('clear_key' in values||values.api_key)input(name,'clear-key').checked=Boolean(values.clear_key&&!values.api_key);
  input(name,'base-url').dispatchEvent(new Event('input'));
 }
 // The models a service offers, the ones that fit this card first, as choices under the model field.
 function fillModels(name,models){
  const list=document.getElementById(name+'-models');
  if(!list||!Array.isArray(models))return;
  const fits=FITS[name];
  const sorted=models.filter(m=>m.kind!=='other').sort((a,b)=>(fits.includes(b.kind)-fits.includes(a.kind))||(fits.indexOf(a.kind)-fits.indexOf(b.kind)));
  list.replaceChildren(...sorted.map(m=>{const option=document.createElement('option');option.value=m.id;option.label=KINDS[m.kind]+(m.size?` · ${m.size}`:'');return option;}));
 }
 const count=models=>{const n={chat:0,vision:0,embedding:0};for(const m of models||[])if(m.kind in n)n[m.kind]++;return n;};
 // One real call to a card's model. 'stale': the card was edited or tested again meanwhile.
 async function runTest(name){
  const button=document.getElementById('test-'+name),result=document.getElementById(name+'-test-status');
  const version=++versions[name];button.disabled=true;testing++;save.disabled=true;result.dataset.state='pending';
  result.textContent=name==='vlm'?'正在发送测试图片并核对识别结果…':'正在实际调用模型，请稍候…';
  try{
   const data=await request('/api/model-settings/test',{channel:name,config:channel(name)});
   if(version!==versions[name])return 'stale';
   result.textContent=data.message;
   return result.dataset.state=data.vision_verified===false?'warning':'success';
  }catch(e){
   if(version!==versions[name])return 'stale';
   result.textContent=e.message;return result.dataset.state='error';
  }finally{button.disabled=false;testing--;save.disabled=saving||testing>0;}
 }
 // After a quick setup: test what was filled and, when every test passes, save without another
 // click. Anything else that was changed or failed leaves saving to the teacher.
 let setups=0;
 const snapshot=()=>JSON.stringify(channels.map(channel));
 const edited=name=>{const now=channel(name);return now.base_url!==loaded[name].base_url||now.model!==loaded[name].model||now.api_key!==''||now.clear_key;};
 const labels=names=>names.map(name=>LABELS[name]).join('、');
 async function testThenSave(names){
  const setup=++setups,before=snapshot();
  const tested=names.filter(name=>input(name,'model').value.trim());
  if(!tested.length)return;
  tested.forEach(name=>rowState(name,'pending'));
  const outcomes=await Promise.all(tested.map(name=>runTest(name).then(state=>{if(setup===setups)rowState(name,state);return state;})));
  if(setup!==setups)return;   // a newer setup takes over
  const heading=card.querySelector('.quick-result-title')?.textContent||'';
  const hold=(reason,state='warning',title=heading)=>{const text=reason+'配置还没有保存，确认后点「保存配置」。';status.textContent=text;cardState(state,title,text);};
  if(outcomes.includes('stale')||snapshot()!==before)return hold('测试期间有改动或重新测试，');
  const failed=tested.filter((name,i)=>outcomes[i]!=='success');
  if(failed.length){
   const why=failed.map(name=>`${LABELS[name]}：${document.getElementById(name+'-test-status').textContent.replace(/[。.]$/,'')}`).join('；');
   return hold(why+'。','error',`${labels(failed)}没有通过测试`);
  }
  if(!input('llm','model').value.trim())return hold('语言模型还没有填好，');
  const untested=channels.filter(name=>!tested.includes(name)&&edited(name));
  if(untested.length)return hold(`${labels(untested)}有还没测试的改动，`);
  if(testing||saving)return hold('还有连接测试没有结束，');
  const saved=await saveSettings(true);
  if(!saved)return cardState('error','测试通过，但没有保存成功',failure.textContent);
  cardState('success','连接成功，已保存');
  // The card is the news: bring it into sight and let the confetti fall before asking to restart.
  card.scrollIntoView({block:'nearest'});
  await window.ui?.celebrate(card);
  if(saved.restart)askRestart();
 }
 for(const name of channels){
  const result=document.getElementById(name+'-test-status');
  for(const field of ['base-url','model','api-key','clear-key'])input(name,field).addEventListener('input',()=>{
   versions[name]++;keyHint(name);result.textContent='配置已修改，请重新测试。';delete result.dataset.state;rowState(name,'stale');
   status.textContent='有未保存的修改。测试成功后点「保存配置」。';
  });
  document.getElementById('test-'+name).addEventListener('click',()=>runTest(name));
  const lister=input(name,'list-models');
  lister?.addEventListener('click',async()=>{
   lister.disabled=true;result.dataset.state='pending';result.textContent='正在读取模型列表…';
   try{
    const data=await request('/api/model-settings/models',{channel:name,config:channel(name)});
    fillModels(name,data.models);
    const values={};
    if(data.base_url!==channel(name).base_url)values.base_url=data.base_url;
    if(!channel(name).model&&data.suggested?.[name])values.model=data.suggested[name];
    if(Object.keys(values).length)setChannel(name,values);
    const n=count(data.models),fit=FITS[name].reduce((sum,kind)=>sum+n[kind],0);
    result.textContent=`读到 ${data.models.length} 个模型，其中适合${LABELS[name]}的 ${fit} 个，可在「模型名称」里选择。`+(values.base_url?`服务地址已改为 ${data.base_url}。`:'');
    result.dataset.state=fit?'success':'warning';
   }catch(e){result.textContent=e.message;result.dataset.state='error';}
   finally{lister.disabled=false;}
  });
 }

 // ---------------------------------------------------------------- quick setup
 const detect=document.getElementById('model-detect'),detected=document.getElementById('model-detect-result');
 const provider=document.getElementById('model-provider'),pasted=document.getElementById('model-import-text');
 const importAll=document.getElementById('model-import-all'),importer=document.getElementById('model-import');
 const importStatus=document.getElementById('model-import-status');
 // What a quick setup found and filled, one row per model with how its test went, and at the top
 // whether it all worked and was saved.
 const card=document.getElementById('model-quick-result');
 const make=(tag,text,cls)=>{const node=document.createElement(tag);if(text!=null)node.textContent=text;if(cls)node.className=cls;return node;};
 const MARKS={pending:['loader-circle','spin'],success:['circle-check'],warning:['circle-alert'],error:['circle-alert']};
 const ROW_STATES={pending:'测试中…',success:'通过',warning:'有提示',error:'未通过',stale:'已改动，未测试'};
 let cardRows={};
 function cardState(state,title,note=''){
  if(!card.firstChild)return;
  card.dataset.state=state;
  const mark=card.querySelector('.quick-result-mark'),icon=window.ui?.icon(...MARKS[state]);
  mark.replaceChildren(...(icon?[icon]:[]));
  card.querySelector('.quick-result-title').textContent=title;
  const foot=card.querySelector('.quick-result-note');foot.textContent=note;foot.hidden=!note;
 }
 function drawCard({title,subtitle,address,plan,notes=[]}){
  cardRows={};
  const head=make('div',null,'quick-result-head'),words=make('div',null,'quick-result-words');
  words.append(make('strong',null,'quick-result-title'),make('span',subtitle,'quick-result-sub'));
  head.append(make('span',null,'quick-result-mark'),words);
  const rows=make('dl',null,'quick-result-rows');
  const row=(label,value)=>{const line=make('div',null,'quick-result-row'),dd=make('dd');dd.append(make('span',value,'quick-result-value'));line.append(make('dt',label),dd);rows.append(line);return line;};
  if(address)row('服务地址',address).classList.add('is-address');
  for(const name of channels)if(plan[name]){const line=row(LABELS[name],plan[name]);line.querySelector('dd').append(make('span','','quick-result-state'));cardRows[name]=line;}
  const extra=make('ul',null,'quick-result-notes');extra.append(...notes.map(note=>make('li',note)));extra.hidden=!notes.length;
  card.replaceChildren(head,rows,extra,make('p',null,'quick-result-note'));
  card.hidden=false;
  cardState('pending',title);
 }
 function rowState(name,state){
  const line=cardRows[name];if(!line)return;
  line.dataset.state=state;line.querySelector('.quick-result-state').textContent=ROW_STATES[state]||'';
 }
 function describeFill(plan){return channels.filter(name=>plan[name]).map(name=>`${LABELS[name]} ${plan[name]}`).join('，');}
 function useService(service){
  const plan={};
  for(const name of channels){
   const model=service.suggested?.[name];
   if(!model)continue;
   plan[name]=model;
   setChannel(name,{base_url:service.base_url,model,clear_key:keyPresent[name]});
   fillModels(name,service.models);
  }
  const missing=channels.filter(name=>!plan[name]).map(name=>LABELS[name]);
  drawCard({title:`已选择 ${service.name}`,subtitle:`本机 · 端口 ${service.port} · ${service.models.length} 个模型`,address:service.base_url,plan,
   notes:missing.length?[`没有找到${missing.join('、')}，这几项保持原样。`]:[]});
  if(!Object.keys(plan).length){cardState('warning',`${service.name} 里没有可用的模型`);status.textContent=`${service.name} 里没有可用的模型。`;return;}
  status.textContent=`已填入 ${service.name}：${describeFill(plan)}。正在测试连接，全部通过后自动保存。`;
  cardState('pending',`已选择 ${service.name}`,'正在测试连接，全部通过后自动保存。');
  testThenSave(Object.keys(plan));
 }
 function renderServices(services){
  detected.replaceChildren();
  if(!services.length){detected.textContent='没有找到正在运行的本机模型服务。请先启动 Ollama、LM Studio 等，再点一次检测；服务在别的电脑上时，请在右侧粘贴它的地址。';return;}
  for(const service of services){
   const row=document.createElement('div');row.className='model-service';
   const text=document.createElement('div'),title=document.createElement('strong'),meta=document.createElement('span');
   title.textContent=`${service.name} · 端口 ${service.port}`;meta.className='helper';
   const n=count(service.models);
   meta.textContent=service.needs_key?'需要密钥：请在右侧粘贴地址和密钥':`${service.models.length} 个模型（文字 ${n.chat}、视觉 ${n.vision}、嵌入 ${n.embedding}）`;
   text.append(title,meta);
   const use=document.createElement('button');use.type='button';use.className='secondary';
   use.textContent=service.needs_key?'填入地址':'使用这个服务';
   use.addEventListener('click',()=>{
    if(service.needs_key){pasted.value=service.base_url;pasted.focus();importStatus.textContent='已填入地址，请在后面接着粘贴密钥，再点「识别并填入」。';return;}
    useService(service);
   });
   row.append(text,use);detected.append(row);
  }
 }
 detect.addEventListener('click',async()=>{
  detect.disabled=true;detected.textContent='正在检测本机常用端口（11434、1234、8000、8080 等）…';
  try{renderServices((await request('/api/model-settings/detect',{})).services);}
  catch(e){detected.textContent=e.message;}
  finally{detect.disabled=false;}
 });
 importer.addEventListener('click',async()=>{
  importer.disabled=true;importStatus.dataset.state='pending';importStatus.textContent='正在识别，并读取模型列表…';
  try{
   const data=await request('/api/model-settings/import',{text:pasted.value,provider:provider.value});
   const found=data.found,models=data.models,suggested=data.suggested||{},plan={};
   const noKey=found.local&&!found.api_key;
   plan.llm=found.model||suggested.llm||'';
   setChannel('llm',{base_url:found.base_url,model:plan.llm,api_key:found.api_key,clear_key:noKey&&keyPresent.llm});
   fillModels('llm',models);
   for(const name of ['vlm','embedding']){
    const own=found.channels?.[name];
    if(own){plan[name]=own.model;setChannel(name,{base_url:own.base_url,model:own.model,api_key:own.api_key,clear_key:found.local&&!own.api_key&&keyPresent[name]});fillModels(name,models);continue;}
    if(importAll.checked&&suggested[name]){plan[name]=suggested[name];setChannel(name,{base_url:found.base_url,model:suggested[name],api_key:found.api_key,clear_key:noKey&&keyPresent[name]});fillModels(name,models);}
   }
   pasted.value='';   // it held a key
   importStatus.textContent='';delete importStatus.dataset.state;
   const title=`已识别 ${found.provider||'模型服务'}`;
   drawCard({title,subtitle:[`从${found.source}读到`,models&&`${models.length} 个可用模型`].filter(Boolean).join(' · '),address:found.base_url,plan,notes:found.notes||[]});
   if(!plan.llm){
    const next=models?'请在「语言模型」的「模型名称」里选择一个模型，再测试并点「保存配置」。':'请在「语言模型」里填写模型名称（按服务商文档），再测试并点「保存配置」。';
    cardState('warning',title,next);status.textContent=next;return;
   }
   cardState('pending',title,'正在测试连接，全部通过后自动保存。');
   status.textContent=`已填入：${describeFill(plan)}。正在测试连接，全部通过后自动保存。`;
   testThenSave(Object.keys(plan).filter(name=>plan[name]));
  }catch(e){importStatus.textContent=e.message;importStatus.dataset.state='error';}
  finally{importer.disabled=false;}
 });

 // A quick setup shows its own card and asks about restarting itself, after the celebration.
 async function saveSettings(quick=false){
  if(testing||saving)return;saving=true;failure.hidden=true;
  const payload={channels:Object.fromEntries(channels.map(name=>[name,channel(name)]))};
  const all=controls();
  const previous=all.map(c=>c.disabled);all.forEach(c=>c.disabled=true);
  status.textContent='正在保存配置…';
  let restartNeeded=false,saved=false;
  try{
   const data=await request('/api/model-settings',payload);render(data);
   restartNeeded=data.restart_required;saved=true;
   status.textContent=restartNeeded&&desktop?.restartBackend?'已保存。':data.message;
   if(!quick)window.ui?.toast('模型设置已保存');offerRestart(restartNeeded);
  }catch(e){failure.textContent=e.message;failure.hidden=false;status.textContent='保存失败，修改尚未生效。';}
  finally{saving=false;all.forEach((c,i)=>c.disabled=previous[i]);save.disabled=false;}
  if(restartNeeded&&!quick)askRestart();
  return saved&&{restart:restartNeeded};
 }
 form.addEventListener('submit',event=>{event.preventDefault();saveSettings();});
 request('/api/model-settings').then(data=>{
  render(data);
  for(const p of data.providers||[]){const option=document.createElement('option');option.value=p.id;option.textContent=`${p.name}（${p.base_url}）`;provider.append(option);}
  controls().forEach(c=>c.disabled=false);
  status.textContent=!data.restart_required?'配置已加载。用「快速配置」自动填写并保存，或切换到相应分栏手动填写。':desktop?.restartBackend?'配置已加载。':'检测到已保存配置与运行配置不同，请重启服务后生效。';offerRestart(data.restart_required);
 }).catch(e=>{status.textContent='模型配置读取失败，请刷新页面重试。';failure.textContent=e.message;failure.hidden=false;});
})();
