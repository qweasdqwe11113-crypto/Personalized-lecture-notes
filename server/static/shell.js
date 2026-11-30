/* The window's frame: folding the navigation column, back and forward, the colour menu (and the same
   choices in 设置 → 外观) and, in the desktop client, the window buttons and the application menu that
   replace the system's title bar. */
(() => {
  const root = document.documentElement;
  const theme = window.zhiyeTheme;
  const client = window.zhiyeDesktop;
  const byId = id => document.getElementById(id);
  const still = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

  // ---- Navigation column ----
  const sideToggle = byId('side-toggle');
  function drawSide() {
    const open = root.dataset.side === 'open';
    const label = open ? '收起侧栏' : '展开侧栏';
    sideToggle.setAttribute('aria-expanded', String(open));
    sideToggle.setAttribute('aria-label', label);
    sideToggle.title = label;
    sideToggle.querySelector('use').setAttribute('href', `/static/vendor/lucide/icons.svg#panel-left-${open ? 'close' : 'open'}`);
  }
  sideToggle.onclick = () => theme?.setSide(theme.side() === 'open' ? 'closed' : 'open');
  new MutationObserver(drawSide).observe(root, {attributes: true, attributeFilter: ['data-side']});
  drawSide();

  // ---- Back and forward ----
  const back = byId('nav-back'), forward = byId('nav-forward');
  function drawHistory() {
    // Without the Navigation API both stay usable; the browser ignores a step that is not there.
    back.disabled = window.navigation ? !window.navigation.canGoBack : false;
    forward.disabled = window.navigation ? !window.navigation.canGoForward : false;
  }
  back.onclick = () => history.back();
  forward.onclick = () => history.forward();
  window.navigation?.addEventListener('currententrychange', () => setTimeout(drawHistory));
  window.addEventListener('hashchange', drawHistory);
  window.addEventListener('popstate', drawHistory);
  drawHistory();
  // Browsers already have Alt + arrows; the client's frameless window does not.
  if (client) document.addEventListener('keydown', event => {
    if (!event.altKey || event.ctrlKey || event.metaKey || document.querySelector('dialog[open]')) return;
    if (event.key === 'ArrowLeft') { event.preventDefault(); history.back(); }
    if (event.key === 'ArrowRight') { event.preventDefault(); history.forward(); }
  });

  // ---- 主题色 and 明暗 ----
  const radios = name => [...document.querySelectorAll(`input[name="${name}"], input[name="${name}-quick"]`)];
  function drawTheme() {
    if (!theme) return;
    for (const radio of radios('accent')) radio.checked = radio.value === theme.accent();
    for (const radio of radios('theme')) radio.checked = radio.value === theme.get();
  }
  // The client keeps the colour too, so its start-up screen matches.
  const tellClient = () => client?.menu?.appearance?.(theme.accent(), root.dataset.theme);
  function change(apply) {
    const done = () => { apply(); drawTheme(); tellClient(); };
    // A second choice made while the first still fades skips that fade; the change itself still runs.
    if (document.startViewTransition && !still()) document.startViewTransition(done).ready.catch(() => {});
    else done();
  }
  for (const radio of radios('accent')) radio.addEventListener('change', () => { if (radio.checked) change(() => theme?.setAccent(radio.value)); });
  for (const radio of radios('theme')) radio.addEventListener('change', () => { if (radio.checked) change(() => theme?.set(radio.value)); });
  // 文字大小, 讲义正文字体 and 动画 change at once, without the cross-fade.
  const CHOICES = {'text-size': 'text', 'reading-font': 'reading', motion: 'motion'};
  for (const [field, name] of Object.entries(CHOICES)) for (const radio of radios(field)) {
    if (theme) radio.checked = radio.value === theme.choice(name);
    radio.addEventListener('change', () => { if (radio.checked) theme?.setChoice(name, radio.value); });
  }
  drawTheme();
  if (theme) tellClient();

  // ---- 设置 → 数据与备份 and 关于知页: the client's own actions; a browser gets a note instead ----
  const settingsPage = byId('page-settings');
  for (const part of settingsPage?.querySelectorAll('[data-client-only]') || []) part.hidden = !client?.menu;
  for (const part of settingsPage?.querySelectorAll('[data-browser-only]') || []) part.hidden = Boolean(client?.menu);
  if (client?.menu && settingsPage) {
    for (const button of settingsPage.querySelectorAll('button[data-app]')) button.addEventListener('click', () => {
      client.menu.run(button.dataset.app).catch(error => window.ui?.toast(error.message || '操作没有完成', {tone: 'bad'}));
    });
    client.info?.().then(info => {
      byId('data-dir-path').textContent = info?.dataDir || '—';
      byId('about-version').textContent = info?.version ? '版本 ' + info.version : '';
    }, () => {});
    const auto = byId('about-auto-update');
    const readAuto = () => client.menu.state().then(state => { auto.checked = Boolean(state?.autoCheckUpdates); }, () => {});
    // The menu item flips the setting; read it back so the box shows what the client keeps.
    auto.addEventListener('change', () => client.menu.run('auto-update').then(() => setTimeout(readAuto, 150), readAuto));
    readAuto();
    window.addEventListener('hashchange', () => { if (location.hash === '#settings') readAuto(); });
  }

  // ---- Desktop client: our own window buttons and application menu ----
  if (!client?.window) return;
  root.classList.add('desktop');
  byId('window-controls').hidden = false;
  const maximize = byId('win-maximize');
  function drawWindow(state) {
    root.classList.toggle('maximized', Boolean(state?.maximized || state?.fullscreen));
    const label = state?.maximized ? '还原' : '最大化';
    maximize.setAttribute('aria-label', label);
    maximize.title = label;
  }
  byId('win-minimize').onclick = () => client.window.minimize();
  maximize.onclick = () => client.window.toggleMaximize();
  byId('win-close').onclick = () => client.window.close();
  client.window.onState(drawWindow);
  client.window.state().then(drawWindow, () => {});

  const menu = byId('app-menu'), menuButton = byId('app-menu-button');
  if (!client.menu) return;
  menuButton.hidden = false;
  menu.addEventListener('beforetoggle', event => {
    if (event.newState !== 'open') return;
    client.menu.state().then(state => menu.querySelector('[data-app="auto-update"]').setAttribute('aria-checked', String(Boolean(state?.autoCheckUpdates))), () => {});
  });
  for (const button of menu.querySelectorAll('[data-app]')) button.addEventListener('click', () => {
    client.menu.run(button.dataset.app).catch(error => window.ui?.toast(error.message || '操作没有完成', {tone: 'bad'}));
  });
})();
