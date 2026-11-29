/* A dialog opens scrolled to its top. Presentation only. */
(() => {
  for (const dialog of document.querySelectorAll('dialog')) {
    const body = dialog.querySelector('.dialog-body');
    if (!body) continue;  // e.g. the zoom view, which has no scrolling body
    const content = dialog.querySelector('#trace-content') || body;
    const resetScroll = () => {
      if (dialog.open && !content.hidden) {
        const header = dialog.querySelector('.editor-top, .lesson-dialog-header');
        if (header) header.scrollTop = 0;
        body.scrollTop = 0;
      }
    };
    // A hidden dialog has no scroll box. Reset only after opening / loading,
    // rather than on close; resizing an already open editor keeps its position.
    const observer = new MutationObserver(() => {
      resetScroll();
      requestAnimationFrame(resetScroll);
    });
    observer.observe(dialog, {attributes: true, attributeFilter: ['open']});
    observer.observe(content, {attributes: true, attributeFilter: ['hidden']});
  }
})();
