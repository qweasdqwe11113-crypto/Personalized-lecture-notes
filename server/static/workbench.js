/* The lecture page around the lecture itself: the output tabs, the settings strip and its drawer,
   the bar's actions, and the side panels that slide over on narrower windows. Reads the same state
   as app.js (lastResult, current, busy, students). */
(() => {
  const page = $('page-workbench');
  if (!page) return;
  const put = (box, nodes) => (window.ui?.morph || ((b, n) => b.replaceChildren(...n)))(box, nodes);
  const versionLabel = number => number ? 'R' + number : '原稿';
  const dateTime = iso => new Date(iso).toLocaleString('zh-CN', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false});

  // ---- 按这些设置生成: what 按新设置再写一份 would use, read from the form and the loaded context ----
  function stripItems() {
    const items = [], who = $('student').value, profiled = $('personalization-mode').value !== 'none';
    if (!profiled) items.push(['无画像对照']);
    else if (who.startsWith('class:')) {
      const count = window.workspaceScope?.klass()?.student_ids.length;
      items.push([count ? `全班 · ${count} 人` : '全班']);
    } else items.push([students.find(s => String(s.id) === who)?.name]);
    const duration = $('lesson-duration').value;
    items.push([[duration && `${duration} 分钟`, $('lesson-type').selectedOptions?.[0]?.textContent].filter(Boolean).join(' · ')]);
    items.push([`例题 ${$('lesson-examples').value || 0} · 练习 ${$('lesson-exercises').value || 0}`]);
    if (current?.materials) items.push([`资料 ${current.materials.length} 条`]);
    const images = typeof selectedVisualAnalyses === 'function' ? selectedVisualAnalyses().length : 0;
    if (images) items.push([`图片 ${images} 张`]);
    const weak = profiled ? (current?.personalization_plan || []).filter(p => p.state === 'needs_support').length : 0;
    if (weak) items.push([`${weak} 个知识点补基础`, 'warn']);
    return items.filter(([label]) => label);
  }
  function drawStrip() {
    put($('strip-pills'), stripItems().map(([label, tone]) => el('span', label, tone ? `pill pill-${tone}` : 'pill')));
  }

  // ---- 讲义 / 配套练习 / 授课课件 ----
  const tabs = $('doc-tabs'), tabButtons = [...tabs.querySelectorAll('[role="tab"]')];
  function selectTab(name) {
    if (page.dataset.tab === name) return;
    page.dataset.tab = name;
    for (const button of tabButtons) {
      const on = button.dataset.tab === name;
      button.setAttribute('aria-selected', String(on));
      button.tabIndex = on ? 0 : -1;
    }
    $('doc-scroll').scrollTo?.({top: 0});
    if (name !== 'lecture') drawOutputs(true);
  }
  for (const button of tabButtons) button.onclick = () => selectTab(button.dataset.tab);
  tabs.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const at = tabButtons.findIndex(button => button.dataset.tab === page.dataset.tab), last = tabButtons.length - 1;
    const next = event.key === 'Home' ? 0 : event.key === 'End' ? last : (at + (event.key === 'ArrowRight' ? 1 : last)) % tabButtons.length;
    selectTab(tabButtons[next].dataset.tab);
    tabButtons[next].focus();
  });
  window.selectDocTab = selectTab;

  // The quizzes and slide decks already made for the open lecture.
  function outputRow(title, note, run) {
    const li = el('li'), button = el('button', undefined, 'output-row');
    button.type = 'button';
    const text = el('span', undefined, 'output-text');
    text.append(el('strong', title), el('span', note, 'output-note'));
    button.append(...[window.ui?.icon('file-text'), text, window.ui?.icon('chevron-right', 'output-go')].filter(Boolean));
    button.onclick = run;
    li.append(button);
    return li;
  }
  const empty = message => el('li', message, 'outputs-empty');
  let outputsKey = '', outputsToken = 0;
  async function drawOutputs(force = false) {
    if (!lastResult) {
      outputsKey = ''; outputsToken++;
      $('tab-quiz-count').textContent = ''; $('tab-slides-count').textContent = '';
      return;
    }
    const id = lastResult.id, key = id + ':' + (lastResult.revision_number || 0);
    if (!force && key === outputsKey) return;
    outputsKey = key;
    const token = ++outputsToken, designed = Boolean(lastResult.context?.lesson_design);
    $('outputs-slides-note').textContent = designed
      ? '这份讲义按课堂设计生成，课件可直接按设计排版，与学案是同一套例题。'
      : '由模型按正在阅读的讲义版本改编；生成后请在 PowerPoint 里核对。';
    try {
      const [options, decks] = await Promise.all([api(`/api/lectures/${id}/package-options`), api(`/api/lectures/${id}/presentations`)]);
      if (token !== outputsToken) return;
      const quizzes = (options.quizzes || []).filter(q => q.lecture_id === id);
      const slides = decks.presentations || [];
      $('tab-quiz-count').textContent = quizzes.length || '';
      $('tab-slides-count').textContent = slides.filter(d => d.status === 'succeeded').length || '';
      put($('outputs-quiz-list'), quizzes.length ? quizzes.map(q => outputRow(`配套练习 · ${q.options.count} 题`,
        `依据${versionLabel(q.lecture_revision)} · ${dateTime(q.created_at)}`, () => window.openQuiz?.(q.id)))
        : [empty('还没有配套练习。')]);
      const states = {queued: '排队中', running: '生成中', failed: '失败', interrupted: '已中断', cancelled: '已取消'};
      put($('outputs-slides-list'), slides.length ? slides.map(d => outputRow(`课件 · ${d.source.slide_count} 页`,
        [`依据${versionLabel(Number(d.source.base_revision))}`, states[d.status], dateTime(d.created_at)].filter(Boolean).join(' · '),
        () => window.watchPresentationJob?.(d.id)))
        : [empty('还没有生成过课件。')]);
    } catch (e) {
      if (token !== outputsToken) return;
      outputsKey = '';
      put($('outputs-quiz-list'), [empty('读取失败：' + e.message)]);
      put($('outputs-slides-list'), [empty('读取失败：' + e.message)]);
    }
  }
  $('outputs-package').onclick = () => $('open-package')?.click();
  $('ppt-dialog').addEventListener('close', () => drawOutputs(true));

  // ---- 修改设置: the generation form as a drawer over the lecture ----
  const drawer = $('settings-column'), edit = $('edit-settings');
  let drawerReturn = null;
  const drawerOpen = () => page.classList.contains('settings-open');
  function openDrawer(opener) {
    closeHandoff(); setPane(false);
    page.classList.add('settings-open');
    edit.setAttribute('aria-expanded', 'true');
    drawerReturn = opener;
    $('close-settings').focus({preventScroll: true});
  }
  function closeDrawer(restore = true) {
    if (!drawerOpen()) return;
    page.classList.remove('settings-open');
    edit.setAttribute('aria-expanded', 'false');
    if (restore && drawerReturn?.isConnected) drawerReturn.focus({preventScroll: true});
    drawerReturn = null;
  }
  edit.onclick = () => drawerOpen() ? closeDrawer() : openDrawer(edit);
  // 编辑备课: the open lecture's lesson in the editor; 回到讲义 or the back button returns here.
  $('edit-lesson').onclick = () => { location.hash = 'lesson/' + ($('topic').value || 'new'); };
  $('close-settings').onclick = () => closeDrawer();
  $('generate-form').addEventListener('submit', () => closeDrawer(false));

  // ---- 按新设置再写一份: another lecture from the settings strip. It reads neither this lecture's text
  // nor its review, so with the settings unchanged it only costs another run: say so before submitting. ----
  const settingsKey = () => {
    const {learner_agent_id, ...payload} = window.generationPayload?.() || {};
    return JSON.stringify([payload, window.lectureTarget?.(), typeof readLecturePlan === 'function' ? readLecturePlan() : {},
                           (current?.materials || []).map(m => m.id)]);
  };
  let baseline = null;   // the settings the open lecture was written with, as the page shows them
  const submit = () => $('generate-form').requestSubmit($('generate'));
  $('regenerate').onclick = () => {
    if (busy) return;
    if ($('generate').disabled) { openDrawer($('regenerate')); return; }
    if (lastResult && baseline === settingsKey()) { $('rewrite-dialog').showModal(); return; }
    submit();
  };
  const closeRewrite = () => $('rewrite-dialog').close();
  $('rewrite-dialog-close').onclick = $('rewrite-dialog-cancel').onclick = closeRewrite;
  $('rewrite-dialog-confirm').onclick = () => { closeRewrite(); if (!busy) submit(); };
  $('rewrite-dialog-settings').onclick = () => { closeRewrite(); openDrawer($('regenerate')); };

  // ---- The lecture bookmarks and the lesson list ----
  const bookmarks = ['review', 'evaluation', 'plan', 'version'];
  let openBookmark = null;
  function setHandoff(name) {
    openBookmark = name;
    page.classList.toggle('handoff-open', Boolean(name));
    const panel = $('handoff-panel');
    panel.hidden = !name;
    for (const bookmark of bookmarks) {
      const expanded = bookmark === name;
      $(`handoff-bookmark-${bookmark}`).setAttribute('aria-expanded', String(expanded));
      $(`handoff-${bookmark}-section`).hidden = !expanded;
    }
    if (name) panel.scrollTo?.({top: 0});
  }
  function closeHandoff(restore = false) {
    if (!openBookmark) return;
    const previous = openBookmark;
    setHandoff(null);
    if (restore) $(`handoff-bookmark-${previous}`).focus({preventScroll: true});
  }
  function openHandoff(name) {
    closeDrawer(false); setPane(false);
    setHandoff(name);
  }
  for (const bookmark of bookmarks) {
    $(`handoff-bookmark-${bookmark}`).onclick = () => openBookmark === bookmark ? closeHandoff() : openHandoff(bookmark);
  }
  $('close-handoff').onclick = () => closeHandoff(true);
  Object.assign(window, {closeHandoff, openHandoff});

  const paneToggle = $('pane-toggle');
  function setPane(open) {
    if (open === document.body.classList.contains('pane-open')) return;
    document.body.classList.toggle('pane-open', open);
    paneToggle.setAttribute('aria-expanded', String(open));
    if (open) ($('pane-lessons').querySelector('[aria-current="true"]') || $('pane-new')).focus({preventScroll: true});
  }
  paneToggle.onclick = () => { closeHandoff(); closeDrawer(false); setPane(!document.body.classList.contains('pane-open')); };
  $('pane-scrim').onclick = () => setPane(false);
  window.closePane = () => setPane(false);

  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || document.querySelector('dialog[open], .menu:popover-open')) return;
    if (drawerOpen()) closeDrawer();
    else if (page.classList.contains('handoff-open')) closeHandoff(true);
    else if (document.body.classList.contains('pane-open')) { setPane(false); paneToggle.focus({preventScroll: true}); }
  });
  window.addEventListener('hashchange', () => {
    closeDrawer(false); closeHandoff(); setPane(false);
    if (document.body.dataset.page === 'workbench') drawOutputs(true);
  });

  // ---- keep all of it in step with the lecture ----
  let shownId = null;
  function sync() {
    $('regenerate').disabled = busy;
    // With a lecture open the next step is reviewing it; writing another one is the lesser action.
    $('regenerate').className = lastResult ? 'secondary' : 'primary';
    $('regenerate-label').textContent = lastResult ? '按新设置再写一份' : '生成讲义';
    drawStrip();
    if ((lastResult?.id ?? null) !== shownId) {
      closeHandoff();
      shownId = lastResult?.id ?? null;
      baseline = lastResult ? settingsKey() : null;
      selectTab('lecture');
    }
    if (!lastResult) { closeDrawer(false); closeHandoff(); }
    drawOutputs();
  }
  // The event comes before the page has finished changing (app.js), so look one step later.
  window.addEventListener('lecture-version-changed', () => queueMicrotask(sync));
  window.addEventListener('workspace-context', () => queueMicrotask(drawStrip));
  document.addEventListener('change', () => queueMicrotask(drawStrip));
  document.addEventListener('input', event => { if (event.target.closest?.('#lesson-teaching-dialog')) drawStrip(); });
  sync();
})();
