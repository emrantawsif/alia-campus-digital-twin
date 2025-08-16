/**
 * ui.js - generic UI pieces: toasts, the detail drawer, the map tooltip, popovers and
 * progressive toolbar density.
 */

import { h, clamp } from './util.js';
import { icon } from './icons.js';

/* ------------------------------------------------------------------ toasts */

let toastHost = null;

/**
 * Show a short confirmation at the top of the map (never over the controls in the side column).
 * Toasts are announced politely and ignore the pointer, so they can never block a click.
 * @param {string} title   bold first line
 * @param {string} [detail] second line
 * @param {'ok'|'error'|'info'|'warn'} [kind]
 */
export function toast(title, detail = '', kind = 'ok') {
  if (!toastHost) toastHost = document.getElementById('toasts');
  if (!toastHost) return;
  const glyph = { ok: 'check', error: 'alert', warn: 'alert', info: 'info' }[kind] || 'info';
  const node = h('div', { class: `toast toast-${kind}`, role: kind === 'error' ? 'alert' : 'status' },
    h('span', { class: 'toast-ic' }, icon(glyph)),
    h('div', { class: 'toast-body' },
      h('div', { class: 'toast-title', text: title }),
      detail ? h('div', { class: 'toast-msg', text: detail }) : null));
  toastHost.append(node);
  // keep at most three on screen
  while (toastHost.children.length > 3) toastHost.firstElementChild.remove();
  requestAnimationFrame(() => node.classList.add('in'));
  const ttl = kind === 'error' || kind === 'warn' ? 5200 : 2800;
  setTimeout(() => {
    node.classList.remove('in');
    node.classList.add('out');
    setTimeout(() => node.remove(), 320);
  }, ttl);
}

/* ------------------------------------------------------------------ drawer */

/**
 * The slide-in detail panel (room or robot details). On wide screens it overlays the right edge of the
 * map; on narrow screens app.js moves it over the side column so the plan stays fully visible.
 * open({key, title, subtitle, badge, mount}) where mount(body) builds the content once and
 * returns update(state) which is called on every snapshot while the drawer is open.
 * Focus moves to the close button on open and returns to the trigger on close.
 */
export class Drawer {
  constructor(root) {
    this.root = root;
    this.key = null;
    this.updater = null;
    this.onClose = null;
    this.returnTo = null;
    this.fallbackFocus = null;
    this.head = h('div', { class: 'drawer-head' });
    this.titleEl = h('h2', { class: 'drawer-title', id: 'drawer-title' });
    this.subEl = h('div', { class: 'drawer-sub' });
    this.badgeEl = h('div', { class: 'drawer-badge' });
    this.closeBtn = h('button', { class: 'icon-btn drawer-close', type: 'button', 'aria-label': 'Close details' }, icon('close'));
    this.head.append(h('div', { class: 'drawer-heading' }, this.badgeEl, this.titleEl, this.subEl), this.closeBtn);
    this.body = h('div', { class: 'drawer-body' });
    root.append(this.head, this.body);
    root.setAttribute('role', 'dialog');
    root.setAttribute('aria-labelledby', 'drawer-title');
    this.closeBtn.addEventListener('click', () => this.close());
  }

  open({ key, title, subtitle = '', badge = null, mount, onClose = null }) {
    const wasOpen = this.isOpen();
    if (!wasOpen) {
      // remember where focus came from (a fleet row, an alert's room link, the map stage ...)
      const active = document.activeElement;
      this.returnTo = active && active !== document.body && !this.root.contains(active) ? active : null;
    }
    if (this.onClose && this.key !== key) this.onClose();
    this.key = key;
    this.onClose = onClose;
    this.titleEl.textContent = title;
    this.subEl.textContent = subtitle;
    this.badgeEl.replaceChildren(...(badge ? [badge] : []));
    this.body.replaceChildren();
    this.body.scrollTop = 0;
    this.updater = mount(this.body) || null;
    this.root.classList.add('open');
    this.root.setAttribute('aria-hidden', 'false');
    if (!wasOpen) this.closeBtn.focus({ preventScroll: true });
  }

  update(state) {
    if (this.updater && this.isOpen()) this.updater(state);
  }

  setHeading(title, subtitle) {
    if (title !== undefined && this.titleEl.textContent !== title) this.titleEl.textContent = title;
    if (subtitle !== undefined && this.subEl.textContent !== subtitle) this.subEl.textContent = subtitle;
  }

  close() {
    if (!this.isOpen()) return;
    const hadFocus = this.root.contains(document.activeElement);
    this.root.classList.remove('open');
    this.root.setAttribute('aria-hidden', 'true');
    const cb = this.onClose;
    this.key = null;
    this.updater = null;
    this.onClose = null;
    if (cb) cb();
    // give focus back to the trigger (or the map) instead of dropping it on <body>
    const target = this.returnTo;
    this.returnTo = null;
    if (hadFocus || document.activeElement === document.body) {
      const usable = (el) => el && el.isConnected && !el.disabled && el.getClientRects().length > 0;
      const to = usable(target) ? target : usable(this.fallbackFocus) ? this.fallbackFocus : null;
      if (to) to.focus({ preventScroll: true });
    }
  }

  isOpen(key) {
    return this.root.classList.contains('open') && (key === undefined || this.key === key);
  }
}

/* ------------------------------------------------------------------ tooltip */

/** A floating tooltip that follows the pointer inside a positioned container. */
export class Tooltip {
  constructor(container) {
    this.container = container;
    this.node = h('div', { class: 'map-tip', role: 'tooltip' });
    this.node.hidden = true;
    container.append(this.node);
  }

  show(content, clientX, clientY) {
    this.node.replaceChildren(content);
    this.node.hidden = false;
    this.move(clientX, clientY);
  }

  move(clientX, clientY) {
    if (this.node.hidden) return;
    const box = this.container.getBoundingClientRect();
    const w = this.node.offsetWidth;
    const hgt = this.node.offsetHeight;
    let x = clientX - box.left + 16;
    let y = clientY - box.top + 16;
    if (x + w > box.width - 8) x = clientX - box.left - w - 16;
    if (y + hgt > box.height - 8) y = clientY - box.top - hgt - 16;
    this.node.style.transform = `translate(${clamp(x, 8, Math.max(8, box.width - w - 8))}px, ${clamp(y, 8, Math.max(8, box.height - hgt - 8))}px)`;
  }

  hide() {
    this.node.hidden = true;
  }

  get visible() {
    return !this.node.hidden;
  }
}

/* ------------------------------------------------------------------ popover */

/** Toggle a popover panel from a trigger button; closes on outside click and Escape. */
export function bindPopover(trigger, panel, { onOpen = null } = {}) {
  const setOpen = (open) => {
    panel.hidden = !open;
    trigger.setAttribute('aria-expanded', String(open));
    if (open) {
      if (onOpen) onOpen();
      const first = panel.querySelector('[aria-pressed="true"], input, button');
      if (first) first.focus({ preventScroll: true });
    }
  };
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-expanded', 'false');
  trigger.addEventListener('click', (ev) => {
    ev.stopPropagation();
    setOpen(panel.hidden);
  });
  document.addEventListener('pointerdown', (ev) => {
    if (!panel.hidden && !panel.contains(ev.target) && !trigger.contains(ev.target)) setOpen(false);
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && !panel.hidden) {
      setOpen(false);
      trigger.focus();
    }
  });
  return { close: () => setOpen(false), open: () => setOpen(true), isOpen: () => !panel.hidden };
}

/* ------------------------------------------------------------------ progressive density */

/** True when every visible child of a flex row ends inside the row's content box. */
function rowFits(el) {
  const box = el.getBoundingClientRect();
  const padR = parseFloat(getComputedStyle(el).paddingRight) || 0;
  let right = box.left;
  for (const child of el.children) {
    const r = child.getBoundingClientRect();
    if (r.width > 0) right = Math.max(right, r.right);
  }
  return right <= box.right - padR + 0.5;
}

/**
 * Progressive density for a toolbar row: data-density on `el` is set to the lowest level (0 = roomy)
 * at which its content fits on one line. The stylesheet decides what each level hides or shrinks, so
 * the bar degrades gracefully at any width and never pushes the page wider than the window.
 * Measures only on resize and when `refit()` is called (content width changed), never per snapshot.
 * @returns {function} refit - schedule a re-measure on the next frame
 */
export function autoDensity(el, maxLevel, fits = rowFits) {
  let raf = 0;
  // classes are cumulative (dense-1 ... dense-n), so CSS can say "from level 2 on": .bar.dense-2 ...
  const set = (level) => {
    el.dataset.density = String(level);
    for (let i = 1; i <= maxLevel; i++) el.classList.toggle(`dense-${i}`, i <= level);
  };
  const apply = () => {
    raf = 0;
    let level = 0;
    set(0);
    while (level < maxLevel && !fits(el)) {
      level++;
      set(level);
    }
  };
  const refit = () => {
    if (!raf) raf = requestAnimationFrame(apply);
  };
  window.addEventListener('resize', refit);
  apply();
  return refit;
}
