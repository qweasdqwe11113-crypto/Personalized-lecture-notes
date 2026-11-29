/* The opening screen: the mark plays while the workspace is read, then it fades into the page. It
   stays long enough to be seen and never longer than a few seconds. */
(() => {
  const splash = document.getElementById('splash');
  if (!splash) return;
  const started = performance.now(), SHOW = 1100, LIMIT = 5000;
  let gone = false;
  function leave() {
    if (gone) return;
    gone = true;
    splash.classList.add('is-done');
    setTimeout(() => splash.remove(), 600);
  }
  const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const soon = () => setTimeout(leave, Math.max(0, (reduced ? 0 : SHOW) - (performance.now() - started)));
  addEventListener('DOMContentLoaded', () => (window.workspaceScope?.ready || Promise.resolve()).then(soon, soon), {once: true});
  setTimeout(leave, LIMIT);
})();
