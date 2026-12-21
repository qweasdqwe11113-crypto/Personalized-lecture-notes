'use strict';
/* Small decisions the window makes, kept free of Electron so they can be tested. */

function origin(url) {
  try { return new URL(url).origin; } catch { return null; }
}

/** The service page, on the exact local origin the client started. */
function isAppUrl(url, appOrigin) {
  return Boolean(appOrigin) && origin(url) === appOrigin;
}

function isLauncherUrl(url, launcherUrl) {
  return typeof url === 'string' && url.split(/[?#]/)[0] === launcherUrl;
}

/** Links that leave the workspace open in the system browser; anything else is dropped. */
function externalTarget(url) {
  try {
    const target = new URL(url);
    return ['http:', 'https:', 'mailto:'].includes(target.protocol) ? target.href : null;
  } catch {
    return null;
  }
}

/** True when tag (e.g. "v1.2.0") names a newer version than current ("1.1.3"). */
function isNewer(tag, current) {
  const parse = v => String(v || '').replace(/^v/i, '').split(/[.+-]/).slice(0, 3).map(n => Number.parseInt(n, 10) || 0);
  const [a, b] = [parse(tag), parse(current)];
  for (let i = 0; i < 3; i += 1) if (a[i] !== b[i]) return a[i] > b[i];
  return false;
}

/** Whether to tell the user about a release: it must be newer than this client, and the check made
    at start-up also stays quiet about the version the user chose to skip and anything older. */
function offerRelease(tag, current, {automatic = false, skipped = null} = {}) {
  if (!isNewer(tag, current)) return false;
  return !(automatic && skipped && !isNewer(tag, skipped));
}

const ALLOWED_PERMISSIONS = new Set(['clipboard-sanitized-write', 'fullscreen']);

/** The entries of the workspace page's application menu (data-app in the page template). */
const MENU_ACTIONS = Object.freeze(['backup', 'restore', 'open-data', 'change-data', 'zoom-out', 'zoom-reset', 'zoom-in',
  'fullscreen', 'reload', 'restart', 'browser', 'logs', 'guide', 'feedback', 'updates', 'auto-update', 'about', 'quit']);

const ACCENTS = Object.freeze(['teal', 'blue', 'violet', 'rose', 'amber', 'graphite', 'pine', 'olive', 'ochre', 'vermilion', 'plum', 'navy']);

/** A page's colour choice, or null when it is not one the client knows. */
function look(accent, theme) {
  return ACCENTS.includes(accent) && (theme === 'light' || theme === 'dark') ? {accent, theme} : null;
}

module.exports = {origin, isAppUrl, isLauncherUrl, externalTarget, isNewer, offerRelease, look, ALLOWED_PERMISSIONS, MENU_ACTIONS, ACCENTS};
