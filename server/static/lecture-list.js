/* The 备课列表 bookmark: the current course's lessons by chapter, and the saved
   lectures of the open lesson. A lesson opens its newest lecture, or its editor when it has none
   (course-manager.js). Reads the same state as app.js (topics, lastResult, busy). */
(() => {
  const lessons = $('pane-lessons'), lectures = $('pane-lectures');
  if (!lessons || !lectures) return;
  const statusLabels = {unreviewed: '未复核', draft: '草稿', needs_revision: '待修订', reviewed: '已复核'};
  let saved = [], timer = 0, token = 0, failed = false;
  const put = (box, nodes) => (window.ui?.morph || ((b, n) => b.replaceChildren(...n)))(box, nodes);

  function when(iso) {
    const date = new Date(iso), day = d => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
    const days = Math.round((day(new Date()) - day(date)) / 864e5);
    if (days === 0) return '今天 ' + date.toLocaleTimeString('zh-CN', {hour: '2-digit', minute: '2-digit', hour12: false});
    return days === 1 ? '昨天' : `${date.getMonth() + 1}月${date.getDate()}日`;
  }
  // The lectures of the current class: its whole-class lectures and those of its students.
  function inScope(row) {
    const klass = window.workspaceScope?.klass();
    if (!klass) return true;
    return row.student_id == null ? row.class_id === klass.id : klass.student_ids.includes(row.student_id);
  }
  const lecturesOf = key => saved.filter(row => row.topic_key === key && inScope(row));
  function lectureTitle(row) {
    if (row.mode === 'none') return '无画像对照讲义';
    return row.student_id == null ? row.name || '全班讲义' : row.name + '的讲义';   // 概率论1班（全班）
  }
  function item(cls, current, ...parts) {
    const button = el('button', undefined, 'pane-item ' + cls);
    button.type = 'button';
    button.disabled = busy;
    button.setAttribute('aria-current', String(current));
    button.append(...parts);
    return button;
  }
  function text(title, note) {
    const box = el('span', undefined, 'pane-item-text');
    box.append(el('strong', title), el('span', note, 'pane-item-note'));
    return box;
  }

  function drawLessons() {
    // The lesson in the editor (#lesson/…) is the one marked; otherwise the lesson chosen for generating.
    const fromHash = /^#lesson\/([\w-]+)$/.exec(location.hash)?.[1];
    const keys = scopedTopicKeys(), chosen = fromHash !== undefined ? fromHash : $('topic').value;
    if (!keys.length) {
      put(lessons, [el('p', '本课程还没有备课。点上面的「新建」开始。', 'pane-empty')]);
      return;
    }
    const groups = new Map();
    for (const key of keys) {
      const topic = topics[key], chapter = topic.custom ? topic.chapter || '未分章节' : '示例备课';
      if (!groups.has(chapter)) groups.set(chapter, []);
      groups.get(chapter).push(key);
    }
    const nodes = [];
    for (const [chapter, members] of groups) {
      nodes.push(el('p', chapter, 'pane-group'));
      for (const key of members) {
        const topic = topics[key], count = lecturesOf(key).length, points = topic.knowledge_ids?.length;
        const note = [points && `${points} 个知识点`, count ? `已有 ${count} 份讲义` : '还没有讲义'].filter(Boolean).join(' · ');
        const button = item('pane-lesson', key === chosen, text(topic.title || '未命名备课', note));
        button.dataset.lessonKey = key;
        nodes.push(button);
      }
    }
    put(lessons, nodes);
  }

  function drawLectures() {
    const rows = lecturesOf($('topic').value);
    // The open lecture stays listed even when it belongs to another class.
    if (lastResult && !rows.some(row => row.id === lastResult.id)) {
      const open = saved.find(row => row.id === lastResult.id);
      if (open) rows.unshift(open);
    }
    if (!rows.length) {
      put(lectures, [el('p', failed ? '讲义列表读取失败，请刷新页面。' : '还没有讲义。确认生成设置后点「生成讲义」。', 'pane-empty')]);
      return;
    }
    put(lectures, rows.map(row => {
      const parts = [window.ui?.icon('file-text'), text(lectureTitle(row), `${when(row.created_at)} · ${statusLabels[row.status] || '未复核'}`)].filter(Boolean);
      const button = item('pane-lecture', lastResult?.id === row.id, ...parts);
      button.dataset.lectureId = row.id;
      return button;
    }));
  }

  function draw() {
    drawLessons();
    drawLectures();
    $('pane-new-lecture').disabled = busy || !topics[$('topic').value];
  }

  async function refresh() {
    const current = ++token;
    try {
      const data = await api('/api/lectures');
      if (current !== token) return;
      saved = data.lectures; failed = false;
    } catch { failed = true; }
    draw();
  }
  const schedule = () => { clearTimeout(timer); timer = setTimeout(refresh, 250); };

  function chooseLesson(key) {
    if (busy) return;
    window.closeHandoff?.(true);
    const latest = lecturesOf(key)[0];
    if (latest) { window.openLecture(latest.id); return; }
    location.hash = 'lesson/' + key;
  }
  // One listener per list: morph() keeps unchanged rows, so the rows carry their key or id.
  lessons.addEventListener('click', event => {
    const button = event.target.closest?.('button[data-lesson-key]');
    if (button) chooseLesson(button.dataset.lessonKey);
  });
  lectures.addEventListener('click', event => {
    const button = event.target.closest?.('button[data-lecture-id]');
    if (!button || busy) return;
    window.closeHandoff?.(true);
    window.openLecture(Number(button.dataset.lectureId));
  });
  // 新讲义: back to this lesson's editor, where 生成讲义 makes another one.
  $('pane-new-lecture').onclick = () => {
    if (busy) return;
    window.closeHandoff?.(true);
    location.hash = 'lesson/' + ($('topic').value || 'new');
    $('doc-scroll').scrollTo?.({top: 0});
  };

  // A saved, revised or deleted lecture changes the version being read; the pages can also be
  // changed from the records page, so returning to the lecture page reads the list again.
  window.addEventListener('lecture-version-changed', () => { queueMicrotask(draw); schedule(); });
  window.addEventListener('lectures-changed', schedule);
  window.addEventListener('hashchange', () => { if (document.body.dataset.page === 'workbench') { queueMicrotask(draw); schedule(); } });
  window.addEventListener('workspace-context', () => queueMicrotask(draw));
  window.addEventListener('scope-changed', () => queueMicrotask(draw));
  $('topic').addEventListener('change', () => queueMicrotask(draw));
  refresh();
})();
