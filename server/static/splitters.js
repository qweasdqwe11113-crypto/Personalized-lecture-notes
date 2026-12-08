/* Lines between columns that the teacher can drag: point at the gap between two columns, drag it left
   or right, and the column beside it grows or shrinks within its limits while the other column takes
   the rest and never gets narrower than it needs. A double click puts the default width back. Each
   line can also be reached with Tab and moved with the arrow keys. The widths are kept in this
   browser's storage, so they are the same after the client restarts. Where a column turns into a
   drawer over the page, or the columns stack in a narrow window, there is no line. */
(() => {
  // name: kept as zhiye-split-<name>. column: the column that changes width. edge: the side of the
  // column the line is on. neighbor: the column on the other side (default: the next column shown
  // on that side). variable: the CSS width the column follows. rest: the narrowest the neighbor may
  // become. collapse: below this width the navigation column folds to icons.
  const SPLITS = [
    {name: 'side', container: 'body', column: '#sidebar', neighbor: '#main', edge: 'end', variable: '--side-open', host: 'root',
     min: 160, max: 300, rest: 640, collapse: 120, label: '调整导航栏宽度'},
    {name: 'lessons', container: '#page-workbench', column: '#list-pane', neighbor: '#page-workbench > .doc', edge: 'end',
     variable: '--pane-w', min: 200, max: 440, rest: 480, label: '调整备课列表宽度'},
    {name: 'handoff', container: '#page-workbench', column: '#handoff-panel', neighbor: '#page-workbench > .doc', edge: 'start',
     variable: '--panel-w', min: 260, max: 520, rest: 480, label: '调整复核栏宽度'},
    {name: 'quiz', container: '#page-quizzes .quiz-layout', column: '.quiz-settings', neighbor: '.quiz-main', edge: 'end', variable: '--split-w',
     min: 280, max: 640, rest: 420, label: '调整出题设置栏宽度'},
    {name: 'grading', container: '#page-grading .grading-layout', column: '.grading-entry', neighbor: '.grading-main', edge: 'end', variable: '--split-w',
     min: 280, max: 640, rest: 420, label: '调整阅卷录入栏宽度'},
    {name: 'resources', container: '#resource-workspace', column: '.upload-grid', neighbor: '.upload-library', edge: 'end',
     min: 280, max: 640, rest: 360, label: '调整资料上传栏宽度'},
    {name: 'settings', container: '#page-settings .settings-layout', column: '.settings-nav', neighbor: '.settings-body', edge: 'end',
     min: 150, max: 320, rest: 420, label: '调整设置目录宽度'},
    {name: 'class', container: '#class-panel-profile', column: ':scope > .panel:nth-of-type(2)', neighbor: ':scope > .panel:first-of-type',
     edge: 'start', min: 250, max: 640, rest: 360, label: '调整班级画像右栏宽度'},
    {name: 'records-a', container: '#page-records .records-columns', column: ':scope > .panel:first-of-type', edge: 'end',
     min: 220, max: 900, rest: 240, label: '调整记录左栏宽度'},
    {name: 'records-b', container: '#page-records .records-columns', column: ':scope > .panel:last-of-type', neighbor: '#jobs-panel',
     edge: 'start', min: 220, max: 700, rest: 240, label: '调整记录右栏宽度'},
    {name: 'ppt', container: '.ppt-workspace', column: '#ppt-edit-panel', neighbor: '#ppt-preview', edge: 'start',
     min: 280, max: 560, rest: 360, label: '调整课件编辑栏宽度'},
  ];
  const STEP = 16, BIG_STEP = 64;

  const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));
  // The widest the column may become: its own limit, and what the neighbor can still give up.
  const widest = (split, width, neighborWidth) => Math.min(split.max, width + Math.max(0, neighborWidth - split.rest));
  // Width after the line moved dx pixels to the right (a column on the right grows as the line goes left).
  function dragWidth(split, startWidth, dx, neighborStart) {
    return Math.round(clamp(startWidth + (split.edge === 'end' ? dx : -dx), split.min, widest(split, startWidth, neighborStart)));
  }
  // Width after a key; null for a key the line does not use. Left and right move the line itself.
  function keyWidth(split, width, key, shift, neighborWidth) {
    const step = shift ? BIG_STEP : STEP;
    const grow = split.edge === 'end' ? 'ArrowRight' : 'ArrowLeft', shrink = split.edge === 'end' ? 'ArrowLeft' : 'ArrowRight';
    const high = widest(split, width, neighborWidth);
    if (key === grow) return Math.round(clamp(width + step, split.min, high));
    if (key === shrink) return Math.round(clamp(width - step, split.min, high));
    if (key === 'Home') return split.min;
    if (key === 'End') return Math.round(clamp(high, split.min, high));
    return null;
  }
  // Width to show for a kept width when the window changes: the kept width if the neighbor has room,
  // else as much as the neighbor can spare, never under the column's own minimum.
  function fitWidth(split, kept, width, neighborWidth) {
    return Math.round(clamp(Math.min(kept, width + neighborWidth - split.rest), split.min, split.max));
  }

  const storeKey = split => 'zhiye-split-' + split.name;
  function readWidth(split) {
    let value = null;
    try { value = Number.parseInt(localStorage.getItem(storeKey(split)), 10); } catch { /* storage off */ }
    return Number.isFinite(value) ? clamp(value, split.min, split.max) : null;
  }
  function keepWidth(split, width) {
    try { if (width == null) localStorage.removeItem(storeKey(split)); else localStorage.setItem(storeKey(split), String(width)); } catch { /* this window only */ }
  }

  const root = document.documentElement;
  const theme = () => window.zhiyeTheme;
  const shown = node => !!node && node.getClientRects().length > 0 && node.getBoundingClientRect().width > 0;
  const floating = node => ['fixed', 'absolute'].includes(getComputedStyle(node).position);

  function mount(split) {
    const container = split.container === 'body' ? document.body : document.querySelector(split.container);
    if (!container) return null;
    const viewport = container === document.body;
    const host = split.host === 'root' ? root : container;
    const variable = split.variable || '--split-' + split.name;
    const column = () => container.querySelector(split.column);
    const neighbor = () => {
      if (split.neighbor) return container.querySelector(split.neighbor);
      let node = column();
      do node = split.edge === 'end' ? node?.nextElementSibling : node?.previousElementSibling;
      while (node && (node.classList.contains('splitter') || !shown(node)));
      return node;
    };
    if (!viewport) container.dataset.splitHost = '';
    const line = document.createElement('div');
    line.className = 'splitter';
    line.dataset.split = split.name;
    line.tabIndex = 0;
    line.hidden = true;
    line.setAttribute('role', 'separator');
    line.setAttribute('aria-orientation', 'vertical');
    line.setAttribute('aria-label', split.label);
    line.setAttribute('aria-valuemin', String(split.min));
    line.setAttribute('aria-valuemax', String(split.max));
    line.title = '拖动调整宽度，双击恢复默认';
    if (column()?.id) line.setAttribute('aria-controls', column().id);
    if (viewport) line.classList.add('splitter-fixed');
    container.append(line);

    let kept = readWidth(split), dragging = null, frame = 0;
    const collapsed = () => split.collapse && theme()?.side() === 'closed';
    const setWidth = width => { if (width == null) host.style.removeProperty(variable); else host.style.setProperty(variable, width + 'px'); };
    if (kept != null) setWidth(kept);

    function place() {
      frame = 0;
      const col = column(), other = neighbor();
      const on = shown(container) && shown(col) && shown(other) && !floating(col) && !floating(other);
      const a = on && col.getBoundingClientRect(), b = on && other.getBoundingClientRect();
      const beside = on && a.top < b.bottom && b.top < a.bottom && (split.edge === 'end' ? a.right <= b.left + 2 : a.left >= b.right - 2);
      line.hidden = !beside;
      if (!beside) return;
      const x = split.edge === 'end' ? (a.right + b.left) / 2 : (b.right + a.left) / 2;
      const top = Math.min(a.top, b.top), bottom = Math.max(a.bottom, b.bottom);
      const box = viewport ? {left: 0, top: 0} : container.getBoundingClientRect();
      const dx = viewport ? 0 : container.clientLeft - container.scrollLeft, dy = viewport ? 0 : container.clientTop - container.scrollTop;
      line.style.left = `${x - box.left - dx}px`;
      line.style.top = `${top - box.top - dy}px`;
      line.style.height = `${bottom - top}px`;
      line.setAttribute('aria-valuenow', String(Math.round(a.width)));
      // A kept width gives way when the window gets narrower, and comes back when it widens again.
      if (kept != null && !dragging && !collapsed()) {
        const width = fitWidth(split, kept, a.width, b.width);
        if (Math.abs(width - a.width) >= 1) setWidth(width);
      }
    }
    const schedule = () => { if (!frame) frame = requestAnimationFrame(place); };

    function resize(width, save) {
      if (split.collapse && width < split.collapse) {
        if (theme()?.side() !== 'closed') theme()?.setSide('closed');
        schedule();
        return;
      }
      if (split.collapse && theme()?.side() === 'closed') theme()?.setSide('open');
      setWidth(width);
      if (save) { kept = width; keepWidth(split, width); }
      place();
    }

    line.addEventListener('pointerdown', event => {
      if (event.button !== 0 || line.hidden) return;
      event.preventDefault();
      const col = column().getBoundingClientRect(), other = neighbor().getBoundingClientRect();
      dragging = {x: event.clientX, width: col.width, neighbor: other.width, last: null};
      line.setPointerCapture(event.pointerId);
      line.focus({preventScroll: true});
      line.classList.add('is-dragging');
      root.classList.add('is-splitting');
    });
    line.addEventListener('pointermove', event => {
      if (!dragging) return;
      const dx = event.clientX - dragging.x;
      // The navigation column folds when dragged past its narrowest width, and opens again when dragged out.
      if (split.collapse && dragging.width + (split.edge === 'end' ? dx : -dx) < split.collapse) { dragging.last = null; resize(0, false); return; }
      dragging.last = dragWidth(split, dragging.width, dx, dragging.neighbor);
      resize(dragging.last, false);
    });
    const stop = () => {
      if (!dragging) return;
      const width = dragging.last;
      dragging = null;
      line.classList.remove('is-dragging');
      root.classList.remove('is-splitting');
      if (width != null) { kept = width; keepWidth(split, width); }
      schedule();
    };
    line.addEventListener('pointerup', stop);
    line.addEventListener('pointercancel', stop);
    line.addEventListener('lostpointercapture', stop);
    line.addEventListener('dblclick', () => {
      kept = null;
      keepWidth(split, null);
      setWidth(null);
      if (split.collapse && theme()?.side() === 'closed') theme()?.setSide('open');
      schedule();
    });
    line.addEventListener('keydown', event => {
      if (event.key === 'Enter') { line.dispatchEvent(new MouseEvent('dblclick')); event.preventDefault(); return; }
      if (collapsed()) {
        if (event.key === (split.edge === 'end' ? 'ArrowRight' : 'ArrowLeft') || event.key === 'End') {
          theme()?.setSide('open'); event.preventDefault(); schedule();
        }
        return;
      }
      const col = column(), other = neighbor();
      if (!col || !other) return;
      const width = col.getBoundingClientRect().width;
      const next = keyWidth(split, width, event.key, event.shiftKey, other.getBoundingClientRect().width);
      if (next == null) return;
      event.preventDefault();
      // The narrowest navigation column folds on one more step to the left.
      const shrink = split.edge === 'end' ? 'ArrowLeft' : 'ArrowRight';
      if (split.collapse && event.key === shrink && Math.round(width) <= split.min) { resize(0, false); return; }
      resize(next, true);
    });

    const watch = new ResizeObserver(schedule);
    for (const node of [container, column(), neighbor()]) if (node) watch.observe(node);
    // Columns that appear later (a panel shown, a page opened) and the folded navigation column.
    new MutationObserver(() => { for (const node of [column(), neighbor()]) if (node) watch.observe(node); schedule(); })
      .observe(container, {attributes: true, subtree: true, attributeFilter: ['hidden', 'class', 'data-view', 'data-shown', 'open']});
    if (split.collapse) new MutationObserver(schedule).observe(root, {attributes: true, attributeFilter: ['data-side']});
    addEventListener('resize', schedule);
    schedule();
    return {split, line, place};
  }

  window.zhiyeSplitters = Object.freeze({SPLITS, dragWidth, keyWidth, fitWidth, readWidth, keepWidth, mount,
    mounted: typeof ResizeObserver === 'function' ? SPLITS.map(mount).filter(Boolean) : []});
})();
