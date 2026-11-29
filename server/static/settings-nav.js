/* 设置: one section at a time, chosen from the list on the left. The model sections share one form,
   so a field that fails validation in a section not on screen brings its section up first. */
(() => {
  const page = document.getElementById('page-settings');
  const list = page?.querySelector('.settings-nav');
  if (!list) return;
  const tabs = [...list.querySelectorAll('[data-section]')];
  const parts = [...page.querySelectorAll('[data-settings]')];

  function show(name, focus = false) {
    if (!tabs.some(tab => tab.dataset.section === name)) return;
    page.dataset.section = name;
    for (const tab of tabs) {
      const on = tab.dataset.section === name;
      tab.setAttribute('aria-selected', String(on));
      tab.tabIndex = on ? 0 : -1;
      if (on && focus) tab.focus();
    }
    for (const part of parts) part.hidden = !part.dataset.settings.split(' ').includes(name);
    document.getElementById('settings-body')?.scrollTo?.({top: 0});
  }
  for (const tab of tabs) tab.addEventListener('click', () => show(tab.dataset.section));
  list.addEventListener('keydown', event => {
    const step = {ArrowUp: -1, ArrowLeft: -1, ArrowDown: 1, ArrowRight: 1}[event.key];
    if (!step) return;
    event.preventDefault();
    const at = tabs.findIndex(tab => tab.dataset.section === page.dataset.section);
    show(tabs[(at + step + tabs.length) % tabs.length].dataset.section, true);
  });
  page.addEventListener('invalid', event => {
    const section = event.target.closest('[data-settings]')?.dataset.settings.split(' ')[0];
    if (section) show(section);
  }, true);

  window.zhiyeSettings = Object.freeze({show});
  show('appearance');
})();
