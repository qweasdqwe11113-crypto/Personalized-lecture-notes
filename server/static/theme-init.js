/* Runs in <head> before the page draws, so the page never flashes another look: the preset colour
   (界面配色), light or dark (浅色 is the default), and whether the navigation column is open. The
   choices are kept in this browser's storage; the desktop client keeps one origin for it. */
(() => {
  const KEYS = {mode: 'zhiye-theme', accent: 'zhiye-accent', side: 'zhiye-side'};
  const ACCENTS = ['teal', 'blue', 'violet', 'rose', 'amber', 'graphite'];
  const media = matchMedia('(prefers-color-scheme: dark)');
  const read = key => { try { return localStorage.getItem(key); } catch { return null; } };
  const keep = (key, value) => { try { if (value == null) localStorage.removeItem(key); else localStorage.setItem(key, value); } catch { /* private mode: this window only */ } };
  const root = document.documentElement;
  // Kept in memory too, so a choice still shows where storage is not available.
  const chosen = {mode: read(KEYS.mode), accent: read(KEYS.accent), side: read(KEYS.side)};
  const mode = () => ['dark', 'auto'].includes(chosen.mode) ? chosen.mode : 'light';
  const accent = () => ACCENTS.includes(chosen.accent) ? chosen.accent : 'teal';
  // Open on a wide window, icons only on a narrow one, until the teacher chooses.
  const side = () => chosen.side === 'open' || chosen.side === 'closed' ? chosen.side : innerWidth >= 1280 ? 'open' : 'closed';
  const apply = () => {
    root.dataset.theme = mode() === 'dark' || (mode() === 'auto' && media.matches) ? 'dark' : 'light';
    root.dataset.accent = accent();
    root.dataset.side = side();
  };
  apply();
  media.addEventListener('change', apply);
  addEventListener('resize', () => { if (!chosen.side) root.dataset.side = side(); });
  window.zhiyeTheme = Object.freeze({
    accents: ACCENTS,
    get: mode,
    set(value) { chosen.mode = value === 'light' ? null : value; keep(KEYS.mode, chosen.mode); apply(); },
    accent,
    setAccent(value) { chosen.accent = value; keep(KEYS.accent, value); apply(); },
    side,
    setSide(value) { chosen.side = value; keep(KEYS.side, value); apply(); },
  });
})();
