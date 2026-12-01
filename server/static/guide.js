/* Where the teacher stands and what comes next. One list of steps, read from the live workspace,
   drives the home page (the whole flow and the next step), the 下一步 pill in the title bar on the
   other pages, the note above an empty lecture page and the small step markers on the 出题 and 阅卷
   pages. It only reads; every button takes the teacher to the place where the step is done. */
(() => {
  const byId = id => document.getElementById(id);
  const scope = window.workspaceScope;
  if (!byId('home-flow') || !scope) return;

  const icon = (name, extra) => window.ui?.icon(name, extra);
  const go = hash => () => { location.hash = hash; };
  const settle = work => setTimeout(work, 80);   // after the page the hash names is showing

  function newCourse() {
    location.hash = 'courses';
    // The course list keeps its 新建课程 form folded; unfold it once the page is showing.
    settle(() => {
      if (byId('new-course-form')?.hidden) byId('toggle-new-course')?.click();
      byId('new-course-name')?.focus();
    });
  }
  function openSettings(section) {
    location.hash = 'settings';
    window.zhiyeSettings?.show(section);
  }
  function openLecture(id) {
    location.hash = 'workbench';
    settle(() => window.openLecture?.(id));
  }
  function openDesign(id) {
    location.hash = 'workbench';
    settle(() => window.openDesignReview?.(id).catch(e => error(e.message)));
  }

  // ---- What is there ----
  async function facts() {
    const read = (url, fallback) => api(url).then(value => value, () => fallback);
    const [health, listing, lectures, quizzes, waiting] = await Promise.all([
      read('/api/health', null), read('/api/courses', null), read('/api/lectures', {lectures: []}),
      read('/api/quizzes', {quizzes: []}), read('/api/lesson-designs/pending', {designs: []}),
    ]);
    if (!listing) throw new Error('课程读取失败');
    const courses = listing.courses;
    const course = courses.find(c => c.id === scope.courseId()) || courses[0] || null;
    const points = course ? (await read(`/api/courses/${course.id}/knowledge`, {points: []})).points.filter(p => !p.archived) : [];
    const keys = new Set(course?.lesson_keys || []);
    const own = lectures.lectures.filter(row => keys.has(row.topic_key));
    const decks = own[0] ? (await read(`/api/lectures/${own[0].id}/presentations`, {presentations: []})).presentations || [] : [];
    // Only this course's work counts.
    const made = (quizzes.quizzes || []).filter(row => keys.has(row.topic_key));
    // Designs made and left open: the dialog was closed without confirming. Newest first.
    const designs = (waiting.designs || []).filter(row => keys.has(row.topic_key));
    return {health, courses, course, points, lectures: own, quizzes: made, decks, designs};
  }

  // ---- The flow ----
  // One lesson from start to class. Marking papers comes after the class and has its own page (阅卷).
  const PHASES = [['prepare', '准备'], ['write', '备课'], ['class', '课堂']];

  function steps(data) {
    const {health, courses, course, points, lectures, quizzes, decks, designs} = data;
    const design = designs[0];
    const classes = course?.classes || [];
    const seated = classes.some(c => c.student_ids.length);
    const lessons = course?.lesson_keys.length || 0;
    const reviewed = lectures.some(row => row.status === 'reviewed');
    const pending = lectures.find(row => row.status !== 'reviewed');
    return [
      {key: 'model', phase: 'prepare', title: '连接语言模型', done: !health || (health.endpoint_format_ok && health.model_present),
       why: '讲义、出题和阅卷都要用到模型。填写服务地址、模型名称和密钥，测试通过后保存。',
       action: '去设置模型', run: () => openSettings('quick'), page: 'settings'},
      {key: 'course', phase: 'prepare', title: '新建课程', done: courses.length > 0,
       why: '课程是备课、资料和班级的归属，例如「高等数学」。', action: '新建课程', run: newCourse, page: 'courses'},
      {key: 'knowledge', phase: 'prepare', title: '建立知识点库', done: points.length > 0 || lessons > 0,
       why: '上传教材或讲义让模型识别知识点，或逐条添加。备课时直接勾选。',
       action: '添加知识点', run: go('materials/knowledge'), page: 'materials/knowledge',
       alt: {label: '先上传资料', run: go('materials/resources')}},
      {key: 'students', phase: 'prepare', title: '添加班级和学生', done: seated,
       why: '讲义会按学生的特点和掌握情况来写。可以逐个添加，也可以下载模板批量导入。',
       action: classes.length ? '添加学生' : '新建班级', run: go(classes.length ? 'profiles/import' : 'materials/classes'),
       page: classes.length ? 'profiles/import' : 'materials/classes'},
      {key: 'lesson', phase: 'write', title: '新建备课', done: lessons > 0,
       why: '勾选这次讲的内容，选好讲给谁，直接点「生成讲义」；也可以用「一键备课」，只写本课重点。',
       action: '新建备课', run: go('lesson/new'), page: 'lesson/new',
       alt: {label: '一键备课', run: () => document.querySelector('[data-setting-dialog="quick-start-dialog"]')?.click()}},
      // Only while a design waits: it is a step of a designed lesson, not of every lesson.
      ...(design ? [{key: 'design', phase: 'write', title: '确认课堂设计', done: false,
       why: `${design.name}的「${design.topic}」课堂设计已生成，确认后才写教师详案。` + (designs.length > 1 ? `另有 ${designs.length - 1} 份也在等待，在「记录 → 讲义记录 → 后台任务」里。` : ''),
       action: '打开课堂设计', run: () => openDesign(design.id), page: 'workbench'}] : []),
      {key: 'lecture', phase: 'write', title: '生成讲义', done: lectures.length > 0,
       why: '在「备课」页打开这节课，点「生成讲义」；本次目标已按知识点填好，可以改。',
       action: '去生成讲义', run: go('workbench'), page: 'workbench'},
      {key: 'review', phase: 'write', title: '复核讲义', done: reviewed,
       why: '对照资料看一眼内容和例题，点「标记为已复核」，再发给学生。',
       action: '打开待复核讲义', run: () => openLecture(pending?.id ?? lectures[0]?.id), page: 'workbench'},
      {key: 'quiz', phase: 'class', title: '配套练习', done: quizzes.some(q => q.status === 'succeeded'),
       why: '按本节内容出一套练习，学生版不含答案。', action: '去出题', run: go('quizzes'), page: 'quizzes'},
      {key: 'slides', phase: 'class', title: '授课课件', optional: true, done: decks.some(d => d.status === 'succeeded'),
       why: '需要投屏时，打开讲义，在「授课课件」里生成。', action: '打开讲义', run: () => lectures[0] ? openLecture(lectures[0].id) : (location.hash = 'workbench'), page: 'workbench'},
    ];
  }

  const finished = {key: 'done', title: '这节课的流程走完了', why: '课后可以在「阅卷」上传学生作答；也可以接着准备下一节课。', action: '新建下一节备课', run: go('lesson/new'), page: 'lesson/new',
    alt: {label: '去阅卷', run: go('grading')}};
  const nextOf = list => list.find(step => !step.done && !step.optional) || finished;

  // ---- Home ----
  const greeting = (hour = new Date().getHours()) => hour < 5 ? '夜深了' : hour < 11 ? '早上好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好';

  function drawHero(next) {
    byId('home-hello').textContent = greeting();
    byId('home-next-title').textContent = next.key === 'done' ? next.title : `下一步：${next.title}`;
    byId('home-next-text').textContent = next.why;
    const action = byId('home-next-action'), alt = byId('home-next-alt');
    action.hidden = false;
    action.replaceChildren(...[document.createTextNode(next.action), icon('arrow-right')].filter(Boolean));
    action.onclick = next.run;
    alt.hidden = !next.alt;
    alt.textContent = next.alt?.label || '';
    alt.onclick = next.alt?.run || null;
  }

  function drawFlow(list, next, course) {
    byId('home-flow').replaceChildren(...PHASES.map(([phase, name], index) => {
      const mine = list.filter(step => step.phase === phase);
      const done = mine.every(step => step.done || step.optional);
      const current = mine.includes(next);
      const item = el('li', undefined, 'phase' + (done ? ' is-done' : '') + (current ? ' is-current' : ''));
      const mark = el('span', undefined, 'phase-mark');
      mark.setAttribute('aria-hidden', 'true');
      mark.append((done && icon('check')) || document.createTextNode(String(index + 1)));
      const rows = el('ul', undefined, 'phase-steps');
      // Once the course is set up, 准备 is one quiet line: those steps are done once, not per lesson.
      if (phase === 'prepare' && done) {
        const row = el('li'), ready = el('span', undefined, 'flow-step is-done is-summary');
        const tick = el('span', undefined, 'flow-dot');
        tick.setAttribute('aria-hidden', 'true');
        if (icon('check')) tick.append(icon('check'));
        ready.append(tick, el('span', '已就绪'));
        ready.title = mine.map(step => step.title).join('、') + '都已完成';
        row.append(ready);
        rows.append(row);
        item.classList.add('is-folded');
        item.append(mark, el('h3', name), rows);
        return item;
      }
      rows.append(...mine.map(step => {
        const row = el('li'), button = el('button', undefined, 'flow-step' + (step.done ? ' is-done' : '') + (step === next ? ' is-current' : ''));
        button.type = 'button';
        const tick = el('span', undefined, 'flow-dot');
        tick.setAttribute('aria-hidden', 'true');
        if (step.done && icon('check')) tick.append(icon('check'));
        button.append(tick, el('span', step.title));
        if (step.optional) button.append(el('small', '可选'));
        button.setAttribute('aria-label', `${step.title}${step.done ? '，已完成' : step === next ? '，下一步' : ''}`);
        if (step === next) button.setAttribute('aria-current', 'step');
        button.title = step.why;
        button.onclick = step.run;
        row.append(button);
        return row;
      }));
      item.append(mark, el('h3', name), rows);
      return item;
    }));
    const required = list.filter(step => !step.optional);
    byId('home-flow-scope').textContent = [course && scope.courseLabel(course), `已完成 ${required.filter(s => s.done).length} / ${required.length}`].filter(Boolean).join(' · ');
  }

  const statuses = {unreviewed: '未复核', draft: '草稿', needs_revision: '待修订', reviewed: '已复核'};
  function drawRecent(data) {
    const rows = data.lectures.slice(0, 5);
    if (!rows.length) {
      byId('home-recent').replaceChildren(el('li', `${data.course ? '这门课' : ''}还没有讲义。按上面的步骤做到「生成讲义」，这里就会出现。`, 'home-empty'));
      return;
    }
    byId('home-recent').replaceChildren(...rows.map(row => {
      const item = el('li'), button = el('button', undefined, 'recent-row');
      button.type = 'button';
      const text = el('span', undefined, 'recent-text');
      const lesson = typeof topics === 'object' && topics[row.topic_key] ? topics[row.topic_key].title : '讲义';
      const who = row.mode === 'none' ? '通用讲义' : row.name;
      text.append(el('strong', lesson), el('small', `${who} · ${new Date(row.created_at).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false})}`));
      button.append(...[icon('file-text'), text, el('span', statuses[row.status] || '未复核', 'status-chip')].filter(Boolean));
      button.lastChild.dataset.status = row.status;
      button.onclick = () => openLecture(row.id);
      item.append(button);
      return item;
    }));
  }

  // ---- The other places that show the next step ----
  let latest = null;
  const here = () => location.hash.slice(1) || 'home';

  function drawPill() {
    const pill = byId('next-pill');
    const page = document.body.dataset.page;
    const next = latest?.next;
    // Not on the home page (it says it in full), and not where the step is already being done.
    const nextPage = next?.page.startsWith('lesson/') ? 'workbench' : next?.page;
    const show = Boolean(next) && next.key !== 'done' && page !== 'home' && here() !== next.page
      && !(page === 'workbench' && nextPage === 'workbench') && !(next.page === page && !next.page.includes('/'));
    if (!show) { pill.hidden = true; return; }
    const changed = byId('next-pill-text').textContent !== next.title;
    byId('next-pill-text').textContent = next.title;
    pill.title = `下一步：${next.title}。${next.why}`;
    pill.onclick = next.run;
    if (pill.hidden || changed) {
      pill.hidden = false;
      pill.classList.remove('is-new');
      void pill.offsetWidth;
      pill.classList.add('is-new');
    }
  }

  // Above an empty lecture page and the 出题 form: what is still missing before 生成 can work.
  function need(id, lead, wanted) {
    const box = byId(id);
    if (!box) return;
    const missing = latest?.list.find(step => step.phase === 'prepare' && !step.done && wanted(step.key));
    box.hidden = !missing;
    if (!missing) return;
    const text = el('div');
    text.append(el('strong', `${lead}：${missing.title}`), el('p', missing.why));
    const button = el('button', missing.action, 'primary');
    button.type = 'button';
    button.onclick = missing.run;
    box.replaceChildren(...[icon('circle-alert'), text, button].filter(Boolean));
  }
  function drawNeed() {
    need('composer-need', '生成前还差一步', () => true);
    need('quiz-need', '出题前还差一步', key => key !== 'students');   // 通用水平 needs no class
    // In the lesson editor and on the lecture page under the empty-page note (hidden with it by CSS while a
    // lecture shows): the teacher closed the design dialog and lands on one of the two.
    const step = latest?.list.find(item => item.key === 'design');
    for (const box of [byId('lesson-design-need'), byId('design-need')].filter(Boolean)) {
      box.hidden = !step;
      if (!step) continue;
      const text = el('div'), button = el('button', step.action, 'primary');
      text.append(el('strong', '有课堂设计待确认'), el('p', step.why));
      button.type = 'button';
      button.onclick = step.run;
      box.replaceChildren(...[icon('circle-alert'), text, button].filter(Boolean));
    }
  }

  // The markers on 出题 and 阅卷 follow what the page already shows.
  function drawMarks() {
    const mark = (flow, at) => document.querySelectorAll(`.mini-steps[data-flow="${flow}"] li`).forEach((li, i) => {
      li.className = i === at ? 'is-current' : i < at ? 'is-done' : '';
    });
    mark('quiz', byId('quiz-questions')?.childElementCount ? 2 : byId('quiz-topic')?.value ? 1 : 0);
    const graded = byId('grading-results')?.childElementCount;
    mark('grading', graded ? (byId('grading-evidence') && !byId('grading-evidence').hidden ? 3 : 2) : byId('grading-paper')?.files?.length ? 1 : 0);
  }

  let version = 0, timer = 0;
  async function refresh() {
    const token = ++version;
    try {
      const data = await facts();
      if (token !== version) return;
      const list = steps(data), next = nextOf(list);
      latest = {list, next};
      drawHero(next);
      drawFlow(list, next, data.course);
      drawRecent(data);
    } catch (error) {
      if (token !== version) return;
      latest = null;
      byId('home-next-title').textContent = '暂时读不到备课进度';
      byId('home-next-text').textContent = error.message;
    }
    drawPill();
    drawNeed();
    drawMarks();
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(refresh, 300); };

  for (const name of ['scope-changed', 'hashchange', 'lectures-changed', 'lecture-version-changed', 'knowledge-changed', 'workspace-context', 'designs-changed']) {
    window.addEventListener(name, schedule);
  }
  window.addEventListener('hashchange', () => { drawPill(); drawMarks(); });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) schedule(); });
  document.addEventListener('change', () => queueMicrotask(drawMarks));
  const watch = new MutationObserver(drawMarks);
  for (const id of ['quiz-questions', 'grading-results', 'grading-evidence']) {
    if (byId(id)) watch.observe(byId(id), {childList: true, attributes: true, attributeFilter: ['hidden']});
  }
  byId('home-hello').textContent = greeting();
  (scope.ready || Promise.resolve()).then(schedule, schedule);
})();
