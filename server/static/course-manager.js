/* The lesson editor in the middle of the 备课 page: what to teach and for whom; 生成讲义 saves the
   lesson and starts writing in the same place. It shows for #lesson/new and #lesson/<key>, and on
   #workbench whenever no lecture is open or being written (then for the lesson chosen on the left).
   Chapter, name and goal follow the ticked points until the teacher writes their own. */
(() => {
  const LIMIT = 60;   // the most knowledge points one lesson holds (catalog.MAX_POINTS)
  let catalog = {}, pointNames = new Map(), editing = null, saving = false, catalogLoaded = false, referenceVersion = 0;
  // Knowledge picker: ticked point ids, the lesson's own names, and the course library (knowledge.js).
  let picked = [], own = new Map(), shelf = [], shelfVersion = 0, pickerInputs = [], chapterBoxes = [];
  let auto = {}, dirty = false, pendingUpload = null;
  // 预计用时 (see askPacing): the last answer's note, and whether the teacher has ticked or unticked anything.
  let pacingTimer = 0, pacingVersion = 0, recommendedNote = '', teacherChose = false;
  const option = (value, label) => {const n = el('option', label); n.value = value; return n;};
  function status(id, message, failed = false) {$(id).textContent = message; $(id).dataset.error = String(failed);}
  const scope = window.workspaceScope;
  // Lessons belong to one course; the list shows the current course only.
  const inCourse = t => !scope?.course() || t.course_id === scope.courseId();
  function courseText(t){
    const c=scope?.courses.find(x=>x.id===(t?t.course_id:scope.courseId()));
    $('course-editor-course').textContent=c?'所属课程：'+scope.courseLabel(c):t&&(t.stage||t.course)?'所属课程：'+[t.stage,t.course].filter(Boolean).join(' · '):'';
  }
  async function drawReferences(key) {
    const token=++referenceVersion;$('course-reference-list').replaceChildren();
    status('course-reference-status','正在读取参考资料…');
    try {
      const d=await api('/api/course-tasks/'+encodeURIComponent(key)+'/materials');if(token!==referenceVersion)return;
      status('course-reference-status',d.materials.length+' 条参考资料');
      $('course-reference-list').replaceChildren(...d.materials.map(m=>{
        const box=el('details',undefined,'source');box.append(el('summary','M'+m.id+' · '+m.title),el('p',m.content));
        const link=el('a',m.source_title+' · 查看原始资料');const go=window.ui?.icon('arrow-up-right');if(go)link.append(go);link.href=sourceHref(m.source_url);link.target='_blank';link.rel='noopener noreferrer';box.append(link);return box;
      }));
      if(!d.materials.length)$('course-reference-list').append(el('p','尚未添加参考资料。也可以直接根据教学目标和教案生成讲义。','helper'));
    }catch(e){if(token===referenceVersion)status('course-reference-status',e.message,true);}
  }
  const page = $('page-workbench');
  const hashKey = () => /^#lesson\/([\w-]+)$/.exec(location.hash)?.[1];
  // The editor or the lecture: #lesson/… always shows the editor; #workbench shows it while there is
  // no lecture to read and none being written.
  function lessonView() {
    return hashKey() !== undefined || (location.hash === '#workbench' && !lastResult && !busy);
  }
  // The lesson the editor should hold: '' for a new one, a key, or null to leave it as it is.
  function wantedKey() {
    const fromHash = hashKey();
    if (fromHash !== undefined) return fromHash === 'new' ? '' : fromHash;
    if (location.hash !== '#workbench' || !lessonView()) return null;
    const topic = $('topic').value;
    if (!topic || catalog[topic]) return topic;
    // A lesson made elsewhere (一键备课, another window) that this list has not read yet: read it once.
    if (catalogLoaded && !askedFor.has(topic)) { askedFor.add(topic); refreshCatalog().catch(() => {}); }
    return null;
  }
  const askedFor = new Set();
  let shown = null;   // the key the editor was last filled for
  let modeChosen = false;   // 材料取用方式 picked by hand while this lesson is in the editor
  $('retrieval-mode').addEventListener('change', event => { if (event.isTrusted && page?.dataset.view === 'lesson') modeChosen = true; });
  function syncView() {
    if (!page) return;
    page.dataset.view = lessonView() ? 'lesson' : 'lecture';
    $('lesson-back').hidden = !(hashKey() !== undefined && lastResult);
    route();
  }
  function route() {
    const key = wantedKey();
    // A new lesson waits for the list too: by then the current course is known and its library can load.
    if (key === null || !catalogLoaded || key === shown) return;
    shown = key; modeChosen = false;
    $('course-reference-panel').hidden=true;referenceVersion++;
    status('course-manager-status','');status('course-material-status','');
    if(!key){fillTask();$('course-editor-heading').textContent='新建一节课';return;}
    if(!catalog[key]){fillTask();$('course-task-form').hidden=true;$('course-editor-heading').textContent='备课';status('course-manager-status','找不到这份备课，请在左侧重新选择。',true);return;}
    $('course-task-form').hidden=false;fillTask(key);$('course-editor-heading').textContent=catalog[key].title||'未命名备课';
    refreshUploads().catch(e=>status('course-material-status',e.message,true));
    $('attach-topic').value=key;drawKnowledge();$('course-reference-panel').hidden=false;
    $('course-attach-details').hidden=!catalog[key].custom;drawReferences(key);
    // The list on the left marks the lesson being edited, and 修改设置 then speaks about it too.
    const listed=[...($('topic').options||[])].some(o=>o.value===key);
    if(listed&&$('topic').value!==key&&!busy){$('topic').value=key;$('topic').dispatchEvent(new Event('change'));}
  }
  const isSample = () => Boolean(editing && !editing.custom);
  const nameOf = id => shelf.find(p => p.id === id)?.name || own.get(id);
  const newNames = () => $('course-knowledge').value.split('\n').map(x => x.trim()).filter(Boolean);
  const chosenCount = () => picked.length + newNames().length;
  // A point's name often says its scope after a colon (条件概率：方向、交集与正分母); a title or goal names the
  // topics only, so they read as one phrase: 条件概率、全概率与贝叶斯.
  const topicsOf = names => [...new Set(names.map(name => name.split(/[：:]/)[0].trim() || name))];
  const phrase = list => list.length <= 1 ? list.join('') : `${list.slice(0, -1).join('、')}与${list[list.length - 1]}`;
  const briefly = list => list.length <= 3 ? phrase(list) : `${list.slice(0, 3).join('、')}等`;
  function suggestions() {
    const names = topicsOf([...picked.map(nameOf).filter(Boolean), ...newNames()]);
    const chapters = new Set(picked.map(id => shelf.find(p => p.id === id)?.chapter || ''));
    const goal = names.length ? '理解并掌握' + phrase(names) : '';
    return {'course-chapter': chapters.size === 1 ? [...chapters][0] : '', 'course-task-title': briefly(names).slice(0, 120),
      'course-goal': goal.length <= 400 ? goal : '理解并掌握' + briefly(names)};
  }
  // A field the teacher has not written themselves follows the ticked points.
  function autofill() {
    for (const [id, value] of Object.entries(suggestions())) {
      const field = $(id);
      if (!field.value || field.value === auto[id]) field.value = value;
      auto[id] = value;
    }
  }
  function fillTask(key = '') {
    $('course-task-form').hidden=false;
    editing = key ? {key, ...catalog[key]} : null;
    $('duplicate-course-task').hidden=!editing;
    $('managed-course-task').value = key;
    const values = editing || {};
    courseText(editing);
    for (const [id, field] of Object.entries({'course-chapter':'chapter', 'course-task-title':'title', 'course-task-level':'task_level', 'course-goal':'goal', 'course-lesson-plan':'lesson_plan'})) $(id).value = values[field] || '';
    picked = [...(values.knowledge_ids || [])];
    own = new Map(picked.map((id, i) => [id, values.knowledge_names?.[i] || pointNames.get(id) || '知识点 ' + id]));
    $('course-knowledge').value = ''; $('course-knowledge-filter').value = ''; $('course-requirements').value = '';
    $('course-more').open = false;
    for (const id of ['course-chapter', 'course-task-title', 'course-task-level', 'course-goal', 'course-lesson-plan', 'course-knowledge']) $(id).readOnly = isSample();
    $('save-course-task').textContent = editing ? '只保存修改' : '只保存备课';
    $('duplicate-course-task').disabled = !editing || saving;
    if(isSample())status('course-manager-status','这是预设示例。点击「复制为新备课」后可独立编辑，用于本课程的班级和学生。');
    dirty = false; auto = suggestions(); teacherChose = false; recommendedNote = '';
    drawAudience(); drawPicker(); loadShelf();
  }
  // 讲给谁: each class of the lesson's course as a whole, then its students. It shows the lecture's
  // target (#student, app.js) whenever it offers it, so 生成讲义 writes for the one the page has loaded.
  function drawAudience() {
    const select = $('course-audience'), chosen = select.value, courseId = editing?.course_id ?? scope?.courseId();
    const known = new Map(students.map(s => [s.id, s])), values = [];
    const offer = (value, label) => { values.push(value); return option(value, label); };
    const groups = (scope?.courses.find(c => c.id === courseId)?.classes || []).filter(k => k.student_ids.length).map(k => {
      const group = el('optgroup'); group.label = k.name;
      group.append(offer('class:' + k.id, `全班 · ${k.name}（${k.student_ids.length} 人）`),
        ...k.student_ids.filter(id => known.has(id)).map(id => offer(String(id), known.get(id).name + ' · ' + known.get(id).subtitle)));
      return group;
    });
    select.replaceChildren(...(groups.length ? groups : [option('', '还没有可选学生')]));
    const preferred = [$('student').value, chosen, 'class:' + scope?.classId()].find(value => value && values.includes(value));
    select.value = preferred || values[0] || '';
  }
  async function loadShelf() {
    const course=editing?.course_id??scope?.courseId(),token=++shelfVersion;
    if(course==null||!window.courseKnowledge){shelf=[];drawPicker();return;}
    try{
      const d=await window.courseKnowledge.load(course);if(token!==shelfVersion)return;
      shelf=d.points.filter(p=>!p.archived);if(!dirty)auto=suggestions();drawPicker();schedulePacing(true);
      if(pendingUpload&&location.hash==='#lesson/new'){
        if(!bringIn(pendingUpload))status('course-manager-status','这份资料的知识点不在当前课程的知识点库中。',true);
        pendingUpload=null;
      }
    }catch(e){if(token===shelfVersion)status('course-manager-status',e.message,true);}
  }
  // The uploads whose confirmed points are in the library, for 按资料带入.
  function uploadsOnShelf() {
    const found = new Map();
    for (const p of shelf) for (const m of p.sources || []) {
      const id = /^upload:([^#]+)/.exec(m.source_url || '')?.[1];
      if (!id) continue;
      if (!found.has(id)) found.set(id, {title: m.source_title, ids: new Set()});
      found.get(id).ids.add(p.id);
    }
    return found;
  }
  function bringIn(uploadId) {
    const upload = uploadsOnShelf().get(uploadId);
    if (!upload || isSample()) return false;
    tick(shelf.filter(p => upload.ids.has(p.id)).map(p => p.id), true);
    status('course-manager-status', `已按「${upload.title}」勾选 ${upload.ids.size} 个知识点。`);
    return true;
  }
  // Library points grouped by chapter, then the lesson's own points that are not in the library.
  function drawPicker() {
    const query=$('course-knowledge-filter').value.trim(),inShelf=new Set(shelf.map(p=>p.id));
    const groups=new Map();
    for(const p of shelf){const key=p.chapter||'未分章节';if(!groups.has(key))groups.set(key,[]);groups.get(key).push(p);}
    const extra=picked.filter(id=>!inShelf.has(id)).map(id=>({id,name:own.get(id),summary:'不在知识点库中（例如示例或复制的备课自带的知识点），保留在本备课中。'}));
    if(extra.length)groups.set('本备课已有',extra);
    pickerInputs=[];chapterBoxes=[];
    $('course-knowledge-groups').replaceChildren(...[...groups.entries()].map(([chapter,points])=>{
      const row=el('div',undefined,'knowledge-picker-chapter'),all=el('input');all.type='checkbox';all.setAttribute('aria-label',`整章勾选：${chapter}`);
      const box=el('details',undefined,'knowledge-picker-group'),count=el('span','','count'),head=el('summary');
      const already=points.filter(p=>picked.includes(p.id)).length;
      box.open=Boolean(query)||groups.size<=2||(already>0&&already<points.length);head.append(el('span',chapter),count);box.append(head);
      const shown=[];
      for(const p of points){
        const label=el('label',undefined,'knowledge-pick'),input=el('input');input.type='checkbox';input.dataset.id=String(p.id);
        input.onchange=()=>tick([p.id],input.checked);
        label.append(input,el('span',p.name));if(p.summary)label.title=p.summary;
        label.hidden=Boolean(query)&&!p.name.includes(query)&&!(p.summary||'').includes(query);if(!label.hidden)shown.push(p.id);
        pickerInputs.push({input,id:p.id});box.append(label);
      }
      // A chapter's box ticks what is listed under it (the filtered points while filtering).
      all.onchange=()=>tick(shown,all.checked);
      chapterBoxes.push({all,count,points,shown});row.append(all,box);row.hidden=!shown.length;return row;
    }));
    if(!groups.size)$('course-knowledge-groups').append(el('p',scope?.course()?'知识点库还是空的：在「课程资料」上传教材或讲义并确认识别结果后，可在这里勾选；也可以在「更多设置」里新增。':'没有课程知识点库，请在「更多设置」里逐行填写知识点。','helper'));
    const uploads=uploadsOnShelf();
    // Only uploaded files the points were recognised from can tick their points; with none, the picker is not shown.
    $('course-knowledge-source').replaceChildren(option('','按上传的资料勾选…'),...[...uploads].map(([id,u])=>option(id,`${u.title}（${u.ids.size} 个知识点）`)));
    $('course-knowledge-source').hidden=!uploads.size;
    syncPicker();
  }
  // An unsaved change: generating saves first, and only a saved lesson is offered for copying.
  function markDirty() { dirty = true; $('duplicate-course-task').disabled = true; }
  // The note under the buttons spoke about the earlier choice of points.
  function chooseAgain() { markDirty(); status('course-manager-status', ''); autofill(); syncPicker(); recommendedNote = ''; teacherChose = true; schedulePacing(); }
  // 预计用时: how long the ticked points take this class, asked of the server a moment after each change.
  // An empty new lesson starts with the points the server recommends, and they follow the lesson's length
  // until the teacher changes the ticks; the teacher's own ticks are never replaced.
  const untouched = () => !editing && !teacherChose && !newNames().length;
  function schedulePacing(recommend = false) { clearTimeout(pacingTimer); pacingTimer = setTimeout(() => askPacing(recommend), recommend ? 0 : 250); }
  async function askPacing(recommend) {
    const course = editing?.course_id ?? scope?.courseId(), token = ++pacingVersion, box = $('course-pacing');
    const options = typeof readTeachingOptions === 'function' ? readTeachingOptions() : undefined;
    if (course == null || isSample() || (!shelf.length && !picked.length)) { box.hidden = true; return; }
    const offer = recommend && untouched();
    try {
      const d = await api(`/api/courses/${course}/lesson-pacing`, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({audience: $('course-audience').value, knowledge_ids: offer ? [] : picked, teaching_options: options, recommend: offer})});
      if (token !== pacingVersion) return;
      if (offer && d.recommend_note) recommendedNote = d.recommend_note;
      if (offer && untouched()) { picked = [...d.recommended]; autofill(); drawPicker(); }
      drawPacing(d);
    } catch { if (token === pacingVersion) box.hidden = true; }
  }
  function drawPacing(d) {
    const box = $('course-pacing'), reasons = d.points.filter(p => p.why.length).slice(0, 3).map(p => `${p.name.split(/[：:]/)[0]}：${p.why.join('，')}`);
    box.hidden = d.verdict === 'empty' && !recommendedNote;
    box.dataset.verdict = d.verdict;
    $('course-pacing-note').textContent = d.note || '';
    $('course-pacing-detail').textContent = recommendedNote || reasons.join('；');
  }
  for (const id of ['lesson-duration', 'lesson-type', 'lesson-detail', 'lesson-examples', 'lesson-exercises']) $(id).addEventListener('change', () => schedulePacing(true));
  function tick(ids, on) {
    picked = on ? [...picked, ...ids.filter(id => !picked.includes(id))] : picked.filter(id => !ids.includes(id));
    chooseAgain();
  }
  function syncPicker() {
    const sample=isSample();
    for(const {input,id} of pickerInputs){input.checked=picked.includes(id);input.disabled=sample;}
    for(const {all,count,points,shown} of chapterBoxes){
      const visible=shown.filter(id=>picked.includes(id)).length;
      all.checked=shown.length>0&&visible===shown.length;all.indeterminate=visible>0&&visible<shown.length;all.disabled=sample;
      count.textContent=`${points.filter(p=>picked.includes(p.id)).length} / ${points.length}`;
    }
    for(const id of ['course-knowledge-all','course-knowledge-none','course-knowledge-source'])$(id).disabled=sample;
    $('course-knowledge-count').textContent=`已选 ${chosenCount()} / ${LIMIT}`;
    $('course-knowledge-count').dataset.over=String(chosenCount()>LIMIT);
    syncGenerate();
  }
  // Nothing is cut off silently: over the limit, the buttons wait until the teacher has chosen.
  function syncGenerate() {
    const over=chosenCount()-LIMIT,nobody=!$('course-audience').value;
    const empty=!picked.length&&!newNames().length&&!$('course-goal').value.trim();
    $('course-generate-note').textContent=over>0?`一节课最多 ${LIMIT} 个知识点，请再取消 ${over} 个。`
      :nobody?'这门课还没有学生：到「班级」添加后才能生成。'
      :empty?'先勾选讲哪些内容，或写下本次目标。':!editing||dirty?'生成时会自动保存这节课。':'';
    $('course-generate-note').dataset.error=String(over>0);
    $('use-course-task').disabled=saving||over>0||nobody||(empty&&!isSample());
    $('save-course-task').disabled=saving||over>0||isSample();
  }
  function drawKnowledge() {
    const task = catalog[$('attach-topic').value];
    $('attach-knowledge').replaceChildren(...(task?.knowledge_ids || []).map((id,i)=>option(id,task.knowledge_names?.[i]||pointNames.get(id)||'知识点 '+id)));
  }
  async function refreshCatalog(preferred) {
    const d = await api('/api/course-tasks'); catalog = d.topics; pointNames = new Map(d.knowledge_points.map(k=>[k.id,k.name]));
    const attach = preferred || $('attach-topic').value;
    const label=t=>`${t.custom?'':'示例 · '}${[t.stage,t.course,t.title].filter(Boolean).join(' / ')||'未命名备课'}`;
    $('managed-course-task').replaceChildren(option('', '新建备课'), ...Object.entries(catalog).map(([k,t])=>option(k,label(t))));
    $('attach-topic').replaceChildren(...Object.entries(catalog).map(([k,t])=>option(k,label(t))));
    if(catalog[attach])$('attach-topic').value=attach;
    catalogLoaded=true;
    if(preferred&&location.hash!=='#lesson/'+preferred){location.hash='lesson/'+preferred;}
    syncView();
    return d;
  }
  async function refreshUploads() {
    // The lesson's course resources and its classes' resources; class ones are marked.
    const course=editing?.course_id??scope?.courseId();if(course==null)return;
    const d=await api('/api/uploads?scope=course_all&course_id='+course);const selected=$('attach-upload').value;
    const classes=new Map((scope?.courses.find(c=>c.id===course)?.classes||[]).map(k=>[k.id,k.name]));
    $('attach-upload').replaceChildren(option('', d.uploads.length?'请选择课程或班级资料':'本课程还没有资料，请先在「课程资料」上传'),...d.uploads.map(u=>option(u.id,`${u.class_id?'['+(classes.get(u.class_id)||'班级')+'专用] ':''}${u.title} · ${u.characters} 字符`)));
    if(d.uploads.some(u=>u.id===selected))$('attach-upload').value=selected;
  }
  window.refreshCourseReferenceUploads=()=>refreshUploads().catch(()=>{});
  function freezeForm(value){
    saving=value;
    for(const id of ['managed-course-task','new-course-task','duplicate-course-task','use-course-task','save-course-task'])$(id).disabled=value;
    if(!value)fillTask(editing?.key||'');
  }
  $('new-course-task').onclick=()=>{if(!saving)location.hash='lesson/new';};
  $('managed-course-task').onchange=()=>{status('course-manager-status','');fillTask($('managed-course-task').value);};
  $('course-task-form').addEventListener('input',event=>{
    const id=event.target.id;
    // The picker's boxes act in their own `change` handlers. `input` comes first, so redrawing them
    // here would put the old state back before the handler reads it.
    if(event.target.type==='checkbox'||id==='course-knowledge-filter'||id==='course-knowledge-source')return;
    // 讲给谁 and 备注 belong to this one lecture, not to the saved lesson.
    if(id!=='course-audience'&&id!=='course-requirements')markDirty();
    if(id==='course-knowledge')autofill();
    if(id==='course-audience')schedulePacing(true);
    syncPicker();
  });
  $('course-knowledge-all').onclick=()=>tick(chapterBoxes.flatMap(group=>group.shown),true);
  $('course-knowledge-none').onclick=()=>{picked=[];chooseAgain();};
  $('course-knowledge-source').onchange=()=>{const id=$('course-knowledge-source').value;$('course-knowledge-source').value='';if(id)bringIn(id);};
  // 知识点库's 用这些知识点备课: a new lesson with that upload's points already ticked.
  window.prepareLessonFromUpload=uploadId=>{pendingUpload=uploadId;if(location.hash==='#lesson/new'){shown=null;route();}else location.hash='lesson/new';};
  $('attach-topic').onchange=drawKnowledge;
  $('course-knowledge-filter').oninput=drawPicker;
  $('refresh-course-uploads').onclick=async()=>{try{await refreshUploads();status('course-material-status','资料列表已更新。');}catch(e){status('course-material-status',e.message,true);}};
  // Saves the lesson as the page shows it and returns its key, or nothing when it could not be saved.
  async function save() {
    if(saving||busy){status('course-manager-status','请等待当前生成或保存结束。',true);return null;}
    if(!$('course-goal').value.trim())autofill();
    const course=editing?editing.course_id??scope?.courseId():scope?.courseId();
    // Ticked points in library order; new lines join the library (same name reuses the library point).
    const order=new Map(shelf.map((p,i)=>[p.id,i])),ids=[...picked].sort((a,b)=>(order.get(a)??1e9)-(order.get(b)??1e9));
    const lines=newNames();
    const body={preparation_copy:true,...(course!=null?{course_id:course,knowledge_ids:ids,knowledge_names:lines}:{knowledge_names:[...ids.map(id=>own.get(id)),...lines]}),
      chapter:$('course-chapter').value,title:$('course-task-title').value,goal:$('course-goal').value,task_level:$('course-task-level').value,lesson_plan:$('course-lesson-plan').value};
    if(editing)body.revision=editing.revision;
    freezeForm(true);
    let saved=null;
    try{
      const d=await api('/api/course-tasks'+(editing?'/'+editing.key:''),{method:editing?'PUT':'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
      editing={key:d.key,...d.task};saved=d.key;await refreshCatalog(d.key);await refreshWorkspaceCatalog();
      if(scope)await scope.refresh();
      if(lines.length)window.courseKnowledge?.refresh().catch(()=>{});
      status('course-manager-status',d.notice||'备课已保存。');
    }catch(e){status('course-manager-status',e.message,true);}
    finally{
      saving=false;$('managed-course-task').disabled=false;$('new-course-task').disabled=false;
      if(saved)fillTask(editing.key);else syncGenerate();
    }
    return saved;
  }
  // The class an audience belongs to: 'class:<id>' itself, or the student's class in the course.
  const classOfAudience = (audience, course) => audience.startsWith('class:') ? Number(audience.slice(6)) : scope?.classOf(Number(audience), course);
  // Save the lesson if it changed and point the generation form at it, as the editor holds it.
  // Returns the key, or nothing when saving failed. leave: go over to the lecture side as well.
  async function useLesson(leave) {
    // Read before saving: saving a new lesson moves the editor to its key, which clears the choice.
    const audience=$('course-audience').value,requirements=$('course-requirements').value,keepMode=modeChosen;
    const key=isSample()||(editing&&!dirty)?editing.key:await save();
    if(!key)return null;
    const course=editing.course_id??scope?.courseId();
    scope?.set(course,classOfAudience(audience,course),'courses');
    await refreshWorkspaceCatalog(key,audience);
    // The lesson default, unless the teacher chose another way in 写作方式与材料取用 for this lesson.
    if(!keepMode)$('retrieval-mode').value='anchored';
    $('goal').value=editing.goal;$('teaching-requirements').value=requirements;
    if(typeof restoreVisualSelection==='function')restoreVisualSelection([]);
    if(leave)openWorkspacePage('workbench');
    await loadContext();
    return key;
  }
  async function generateLesson() {
    if(saving||busy)return;
    if(!modelConfigured){status('course-manager-status','请先在「设置」里连接语言模型，再生成讲义。',true);return;}
    const audience=$('course-audience').value;
    try{
      const key=await useLesson(true);
      // The lecture side takes over: the same request its own 生成讲义 button sends.
      if(key&&$('topic').value===key&&$('student').value===audience&&!$('generate').disabled)$('generate-form').requestSubmit();
    }catch(e){status('course-manager-status',e.message,true);}
  }
  // 为班内学生逐个生成: the batch window for this lesson, before any lecture of it is open.
  $('lesson-batch').onclick=async()=>{
    if(saving||busy)return;
    if(!modelConfigured){status('course-manager-status','请先在「设置」里连接语言模型，再生成讲义。',true);return;}
    try{if(await useLesson(false))$('batch-open').click();}
    catch(e){status('course-manager-status',e.message,true);}
  };
  $('course-task-form').onsubmit=event=>{event.preventDefault();save();};
  $('duplicate-course-task').onclick=async()=>{
    if(!editing||saving||busy)return;freezeForm(true);
    try{const d=await api('/api/course-tasks/'+editing.key+'/copy',{method:'POST'});editing={key:d.key,...d.task};await refreshCatalog(d.key);await refreshWorkspaceCatalog();if(scope)await scope.refresh();status('course-manager-status','已复制教案、目标和参考资料，可独立修改。');window.ui?.toast('已复制备课');}
    catch(e){status('course-manager-status',e.message,true);}
    finally{freezeForm(false);}
  };
  $('use-course-task').onclick=generateLesson;
  // 讲给谁 belongs to this one lecture, not to the saved lesson: choosing there points the lecture side
  // at it and reloads what the lecture is written from (课程资料依据), as 生成讲义 would.
  $('course-audience').onchange=()=>{
    const audience=$('course-audience').value;
    if(!audience||busy||audience===$('student').value)return;
    if(typeof restoreVisualSelection==='function')restoreVisualSelection([]);
    // The target first, so moving to its class keeps it; that move reloads the lecture side itself.
    filterStudents(audience);
    const course=editing?.course_id??scope?.courseId();
    if(scope?.set(course,classOfAudience(audience,course),'courses')&&$('student').value===audience)return;
    if($('student').value!==audience)filterStudents(audience);
    loadContext();
  };
  // The lecture side moved to another target (为该学生备课, a saved lecture, another class): show it here too.
  window.addEventListener('lecture-target-changed',()=>{drawAudience();syncGenerate();});
  $('course-material-form').onsubmit=async event=>{
    event.preventDefault();if(busy){status('course-material-status','请等待当前生成结束。',true);return;}
    const button=$('attach-course-material');if(button.disabled)return;button.disabled=true;
    try{
      const key=$('attach-topic').value;
      const d=await api('/api/course-tasks/'+key+'/materials',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({upload_id:$('attach-upload').value,knowledge_id:Number($('attach-knowledge').value)})});
      status('course-material-status',`已收录为 ${d.citation_id}，可在讲义中引用。`);
      await drawReferences(key);
      if($('topic').value===key)await loadContext();
    }catch(e){status('course-material-status',e.message,true);}finally{button.disabled=false;}
  };
  window.addEventListener('hashchange',syncView);
  // A lecture opened, closed, started or finished: app.js tells before it has finished changing.
  window.addEventListener('lecture-version-changed',()=>queueMicrotask(syncView));
  $('topic').addEventListener('change',()=>queueMicrotask(syncView));
  $('lesson-back').onclick=()=>{location.hash='workbench';};
  syncView();
  window.addEventListener('scope-changed',event=>{
    if(!catalogLoaded)return;
    // Switching course while a lesson of another course is open goes back to the 备课 page.
    const open=hashKey();
    if(event.detail!=='refresh'&&open&&catalog[open]&&catalog[open].course_id!==scope.courseId())location.hash='workbench';
    else if(open==='new'||(shown===''&&page?.dataset.view==='lesson')){courseText(null);drawAudience();loadShelf();}
  });
  // Students arrive with the workspace data; redraw the choice when that changes.
  window.addEventListener('workspace-context',()=>{if(page?.dataset.view==='lesson'){drawAudience();syncGenerate();}});
  window.refreshCourseCatalog=()=>refreshCatalog();
  (scope?scope.ready.catch(()=>{}):Promise.resolve()).then(()=>refreshCatalog()).catch(e=>status('course-manager-status',e.message,true));
})();
