/* Small shared interface pieces: icons from the Lucide sprite, a toast for finished actions, a
   short "done" state on a button, skeleton rows while a list loads, and the sliding highlight
   under tab lists. Loaded before the other scripts; they call it as window.ui?.name(...), so they
   still run where this file is absent (the script tests load files one by one). */
(() => {
const SPRITE = '/static/vendor/lucide/icons.svg';
const SVG = 'http://www.w3.org/2000/svg';

function icon(name, extra = '') {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('class', `icon ${extra}`.trim());
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const use = document.createElementNS(SVG, 'use');
  use.setAttribute('href', `${SPRITE}#${name}`);
  svg.append(use);
  return svg;
}

// One toast at a time, in the top layer so it also shows above an open dialog.
let host = null, timer = 0;
function toast(message, {tone = 'ok', action = '', onAction = null, duration = 3600} = {}) {
  if (!host) {
    host = document.createElement('div');
    host.className = 'toast';
    host.setAttribute('role', 'status');
    host.setAttribute('aria-live', 'polite');
    host.popover = 'manual';
    document.body.append(host);
  }
  const text = document.createElement('span');
  text.className = 'toast-text';
  text.textContent = message;
  const parts = [icon(tone === 'ok' ? 'circle-check' : 'circle-alert', 'toast-icon'), text];
  if (action && onAction) {
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'toast-action'; button.textContent = action;
    button.onclick = () => { hide(); onAction(); };
    parts.push(button);
  }
  host.dataset.tone = tone;
  host.replaceChildren(...parts);
  // Shown again each time, so it moves above a dialog opened since the last one.
  if (host.matches(':popover-open')) host.hidePopover();
  host.showPopover();
  clearTimeout(timer);
  timer = setTimeout(hide, duration);
}
function hide() {
  clearTimeout(timer);
  if (host?.matches(':popover-open')) host.hidePopover();
}

// A finished action shows a tick and a short result on its own button, then the label returns.
function done(button, text, ms = 2000) {
  if (!button) return;
  const before = [...button.childNodes];
  const mark = icon('check', 'icon-pop');
  button.replaceChildren(mark, document.createTextNode(text));
  button.classList.add('is-done');
  setTimeout(() => {
    button.classList.remove('is-done');
    // Someone redrew the button meanwhile (a new job started): keep theirs.
    if (button.contains(mark)) button.replaceChildren(...before);
  }, ms);
}

// Grey bars in the shape of the content that is on its way; the text is for screen readers.
function skeleton(lines = 3, label = '正在读取…') {
  const box = document.createElement('div');
  box.className = 'skeleton';
  box.setAttribute('role', 'status');
  const text = document.createElement('span');
  text.className = 'visually-hidden';
  text.textContent = label;
  box.append(text);
  for (let i = 0; i < lines; i++) {
    const line = document.createElement('span');
    line.className = 'skeleton-line';
    box.append(line);
  }
  return box;
}

// Tab lists (and the page navigation) get one highlight that slides to the selected item instead of
// jumping. `current` picks the selected item among the list's children.
function tabIndicator(list, current = '[role="tab"][aria-selected="true"]') {
  if (list.querySelector(':scope > .tab-indicator')) return;
  const thumb = document.createElement('span');
  thumb.className = 'tab-indicator';
  thumb.setAttribute('aria-hidden', 'true');
  list.prepend(thumb);
  list.classList.add('has-indicator');
  let placed = false;
  const place = () => {
    const tab = list.querySelector(`:scope > ${current}`);
    if (!tab || !list.getClientRects().length) { placed = false; return; }
    // The first placement after being hidden jumps; later ones slide.
    thumb.classList.toggle('instant', !placed);
    thumb.style.setProperty('--x', `${tab.offsetLeft}px`);
    thumb.style.setProperty('--y', `${tab.offsetTop}px`);
    thumb.style.setProperty('--w', `${tab.offsetWidth}px`);
    thumb.style.setProperty('--h', `${tab.offsetHeight}px`);
    if (!placed) { thumb.getBoundingClientRect(); requestAnimationFrame(() => thumb.classList.remove('instant')); }
    placed = true;
  };
  new MutationObserver(place).observe(list, {subtree: true, attributes: true, attributeFilter: ['aria-selected', 'aria-current']});
  // Items that change size on their own (the folding navigation column) move the highlight too.
  const sizes = new ResizeObserver(place);
  for (const node of [list, ...list.children]) if (node !== thumb) sizes.observe(node);
  document.fonts?.ready.then(place);
  place();
}

// Redraw a list but keep the rows that did not change, so the list animation (lists.js) moves the
// rows that stay, fades in the new ones and folds away the removed ones, instead of redrawing all.
// Rows already in their place are not touched at all: taking a node out and putting it back would
// restart its CSS animations.
function morph(box, nodes) {
  const old = [...box.children];
  const wanted = nodes.map(node => {
    const i = old.findIndex(row => row.isEqualNode(node));
    return i < 0 ? node : old.splice(i, 1)[0];
  });
  const keep = new Set(wanted);
  for (const node of [...box.childNodes]) if (!keep.has(node)) node.remove();
  wanted.forEach((node, i) => { if (box.children[i] !== node) box.insertBefore(node, box.children[i] || null); });
}

// A short burst of confetti from an element, for a moment worth marking (a model service that
// works). The canvas sits in the top layer, so it also shows over a dialog opened just before; it
// takes no clicks and is gone after about two seconds. Nothing plays when motion is turned down.
const reducedMotion = () => document.documentElement.dataset.motion === 'reduce' || matchMedia('(prefers-reduced-motion: reduce)').matches;
// Resolves once the confetti has fallen (at once when motion is reduced), so what follows waits for it.
function celebrate(from) {
  if (reducedMotion()) return Promise.resolve();
  const canvas = document.createElement('canvas');
  canvas.className = 'confetti';
  canvas.setAttribute('aria-hidden', 'true');
  canvas.popover = 'manual';
  document.body.append(canvas);
  canvas.showPopover?.();
  const w = innerWidth, h = innerHeight, ratio = devicePixelRatio || 1;
  canvas.width = w * ratio; canvas.height = h * ratio;
  const pen = canvas.getContext('2d');
  if (!pen) { canvas.remove(); return Promise.resolve(); }
  pen.scale(ratio, ratio);
  // The chosen colour (any preset) as an rgb() a canvas reads, with a few festive ones beside it.
  const probe = document.createElement('i');
  document.body.append(probe);
  const resolve = value => { probe.style.color = value; return getComputedStyle(probe).color; };
  const colours = [resolve('var(--brand-500)'), resolve('var(--brand-300)'), '#f5b83d', '#ef6f6c', '#5fb8f0', '#7cd992', '#b48cf2'];
  probe.remove();
  const box = from?.getBoundingClientRect?.() || {left: w / 2, top: h / 3, width: 0};
  const pieces = Array.from({length: 140}, (_, i) => {
    // Two fountains, from the left and right thirds of the element, leaning outwards.
    const side = i % 2 ? 1 : -1, angle = -Math.PI / 2 + side * (0.15 + Math.random() * 0.75), speed = 7 + Math.random() * 9;
    return {x: box.left + box.width * (side > 0 ? 0.7 : 0.3), y: box.top + 8, vx: Math.cos(angle) * speed, vy: Math.sin(angle) * speed,
      size: 5 + Math.random() * 6, turn: Math.random() * Math.PI, spin: (Math.random() - 0.5) * 0.4,
      wobble: Math.random() * 6, colour: colours[i % colours.length], round: i % 5 === 0};
  });
  const start = performance.now(), length = 2200;
  const frame = now => {
    const t = now - start;
    pen.clearRect(0, 0, w, h);
    pen.globalAlpha = Math.max(0, Math.min(1, (length - t) / 600));
    for (const p of pieces) {
      p.vx *= 0.985; p.vy = p.vy * 0.985 + 0.32; p.x += p.vx; p.y += p.vy; p.turn += p.spin; p.wobble += 0.12;
      pen.save();
      pen.translate(p.x + Math.sin(p.wobble) * 2, p.y);
      pen.rotate(p.turn);
      pen.fillStyle = p.colour;
      if (p.round) { pen.beginPath(); pen.arc(0, 0, p.size / 2.4, 0, Math.PI * 2); pen.fill(); }
      else pen.fillRect(-p.size / 2, -p.size / 4, p.size, p.size / 2 * (0.6 + Math.abs(Math.cos(p.turn)) * 0.8));
      pen.restore();
    }
    if (t < length) requestAnimationFrame(frame); else { canvas.remove(); finished(); }
  };
  let finished;
  const over = new Promise(resolve => { finished = resolve; });
  requestAnimationFrame(frame);
  return over;
}

// A menu (a popover of actions) closes once one of its actions is chosen.
document.addEventListener('click', event => {
  const item = event.target.closest?.('.menu button, .menu a');
  if (item) item.closest('[popover]')?.hidePopover();
});

window.ui = {icon, toast, done, skeleton, tabIndicator, morph, celebrate};
document.addEventListener('DOMContentLoaded', () => {
  // The entry sequence (motion.css) plays once; after it, pages that appear later come in plainly.
  setTimeout(() => document.documentElement.classList.add('entered'), 900);
  document.querySelectorAll('.record-tabs, .upload-tabs, .doc-tabs, .settings-nav').forEach(list => tabIndicator(list));
  document.querySelectorAll('.app-nav').forEach(nav => tabIndicator(nav, 'a[aria-current="page"]'));
});
})();
