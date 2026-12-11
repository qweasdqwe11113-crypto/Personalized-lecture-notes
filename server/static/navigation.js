/* Hash navigation preserves form inputs and background tasks across pages. */
(() => {
  const pages = {
    home: ['首页', '备课流程和下一步。'],
    workbench: ['备课', '左栏是这门课的备课和讲义；在中间新建或编辑备课，生成的讲义也在这里阅读和复核。'],
    quizzes: ['出题', '按课程目标与班级或学生水平生成练习题。'],
    grading: ['阅卷', '上传学生作答与参考答案，自动提取并逐题批改。'],
    profiles: ['班级', '班级画像汇总班内学生的诊断；学生档案在各课程间共享。'],
    materials: ['课程', '每门课程有自己的课程资料、知识点库和班级。'],
    records: ['记录', '已保存的讲义、后台任务和生成历史。'],
    settings: ['设置', '外观、模型服务、数据与隐私。'],
  };
  const aliases = {'lecture-results': 'workbench', 'support-modules': 'records'};
  // Old bookmarks: the upload page now lives inside the course, and lessons are edited on the 备课 page.
  const redirects = {uploads: 'materials/resources', materials: 'materials/resources', 'materials/new': 'lesson/new'};
  const oldLesson = /^materials\/(?!(?:resources|knowledge|classes)$)([\w-]+)$/;
  const subTitles = {courses: '全部课程', 'materials/resources': '课程资料', 'materials/knowledge': '知识点库', 'materials/classes': '班级', 'lesson/new': '新建备课',
    'profiles/students': '学生名单', 'profiles/resources': '班级资料', 'profiles/new': '新建学生', 'profiles/import': '批量导入学生资料'};
  // The desktop release has no fixed-experiment tab.
  const recordTypes = ['lectures', 'quizzes', 'grading', 'experiments'].filter(key => $('record-tab-' + key));
  let active, shown;
  // A page leaves display: none when it is shown again, which would start every entry animation in
  // it over and look like a reload. On a change of page, what has played once and the tab panels'
  // fade jump to their end; the page's own short rise (motion.css, page-arrive) is all that moves.
  const played = new WeakSet();
  for (const type of ['animationend', 'animationcancel']) document.addEventListener(type, event => played.add(event.target));
  function settle() {
    for (const animation of document.getAnimations?.() || []) {
      const {animationName: name, effect} = animation;
      if (!name || name === 'page-arrive' || effect.getComputedTiming().endTime === Infinity) continue;
      if (name === 'fade-in' || played.has(effect.target)) animation.finish();
    }
  }
  function navigate(focus = false) {
    let hash = location.hash.slice(1);
    // No hash is the home page.
    if (!hash) hash = 'home';
    if (redirects[hash] || oldLesson.test(hash)) { hash = redirects[hash] || hash.replace(oldLesson, 'lesson/$1'); history.replaceState(null, '', '#' + hash); }
    const lessonRoute = /^lesson\/[\w-]+$/.test(hash);
    const profileRoute = /^profiles\/(new|import|students|resources|[1-9]\d*)$/.test(hash);
    const materialRoute = hash === 'courses' || /^materials\/[\w-]+$/.test(hash);
    const recordsRoute = /^records\/(lectures|quizzes|grading|experiments)$/.test(hash);
    const page = recordsRoute ? 'records' : materialRoute ? 'materials' : profileRoute ? 'profiles' : lessonRoute ? 'workbench' : pages[hash] ? hash : aliases[hash] || 'home';
    if (!pages[hash] && !profileRoute && !materialRoute && !recordsRoute && !lessonRoute) history.replaceState(null, '', '#' + page);
    if (active === hash) return;
    const changed = shown !== undefined && shown !== page;
    active = hash; shown = page;
    for (const key of Object.keys(pages)) $('page-' + key).hidden = key !== page;
    for (const link of document.querySelectorAll('a[data-page]')) {
      if (link.dataset.page === page) { link.setAttribute('aria-current', 'page'); if (link.scrollIntoView && link.parentElement.scrollWidth > link.parentElement.clientWidth) link.scrollIntoView({block: 'nearest', inline: 'nearest'}); }
      else link.removeAttribute('aria-current');
    }
    const title = subTitles[hash] || (profileRoute ? '学生档案' : pages[page][0]);
    $('page-title').textContent = title;
    document.body.dataset.page = page;
    const recordsTab = recordsRoute && recordTypes.includes(hash.split('/')[1]) ? hash.split('/')[1] : 'lectures';
    for (const key of recordTypes) {
      const selected = key === recordsTab;
      $('record-tab-' + key).setAttribute('aria-selected', String(selected));
      $('record-tab-' + key).tabIndex = selected ? 0 : -1;
      $('record-panel-' + key).hidden = !selected;
    }
    if (page === 'records' && recordsTab === 'quizzes') window.dispatchEvent(new Event('quiz-history-open'));
    if (page === 'records' && recordsTab === 'experiments') window.dispatchEvent(new Event('experiment-history-open'));
    if (page === 'records' && recordsTab === 'grading') window.dispatchEvent(new Event('grading-history-open'));
    // The window itself does not scroll; each page scrolls inside its own parts.
    for (const id of ['doc-scroll', 'page-' + page]) $(id)?.scrollTo?.({top: 0});
    window.scrollTo?.({top: 0});
    if (focus) (recordsRoute ? $('record-tab-' + recordsTab) : $('page-title')).focus({preventScroll: true});
    if (changed) settle();
  }
  window.addEventListener('hashchange', () => navigate(true));
  for (const key of recordTypes) {
    $('record-tab-' + key).addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
      event.preventDefault();
      const index = recordTypes.indexOf(key);
      const next = event.key === 'Home' ? recordTypes[0] : event.key === 'End' ? recordTypes[recordTypes.length - 1] : recordTypes[(index + (event.key === 'ArrowRight' ? 1 : -1) + recordTypes.length) % recordTypes.length];
      location.hash = 'records/' + next;
      $('record-tab-' + next).focus();
    });
  }
  window.openWorkspacePage = page => {
    if (pages[page] && active !== page) location.hash = page;
  };
  // Mirror the existing selectors, retaining their course filtering and requests.
  function syncSelector(sourceId, targetId) {
    const source = $(sourceId), target = $(targetId);
    const sync = () => {
      target.replaceChildren(...Array.from(source.options, option => option.cloneNode(true)));
      target.value = source.value;
      target.disabled = source.disabled;
    };
    new MutationObserver(sync).observe(source, {childList: true, attributes: true, attributeFilter: ['disabled']});
    source.addEventListener('change', sync);
    target.addEventListener('change', () => {
      source.value = target.value;
      source.dispatchEvent(new Event('change'));
    });
    sync();
    return sync;
  }
  const syncs = [syncSelector('topic', 'material-topic-select')];
  window.addEventListener('workspace-context', () => syncs.forEach(sync => sync()));
  navigate();
})();
