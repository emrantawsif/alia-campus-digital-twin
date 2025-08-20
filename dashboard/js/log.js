/**
 * log.js - "Alerts & events" card: alerts (info / warn / alarm) and the event log, newest first,
 * colour-coded and icon-coded by level and kind, with kind filters.
 *
 * Unread model: the twin keeps its last 20 alerts, so "how many warn/alarm alerts are in the list" would
 * never drop to zero. The badge (and the header attention pill) instead counts urgent alerts the operator
 * has not seen yet. An alert counts as seen once the alert list has been on screen for a moment, when the
 * operator presses "Mark read", or when the incident it belongs to is over (alarm cleared).
 */

import { h, byId, setText, setHidden, humanize, roomTitle, prettyLabel } from './util.js';
import { icon } from './icons.js';

const LEVEL = {
  info: { icon: 'info', label: 'Info' },
  warn: { icon: 'alert', label: 'Warning' },
  alarm: { icon: 'flame', label: 'Alarm' },
};
const KINDS = {
  alarm: { icon: 'alert', label: 'Alarms' },
  task: { icon: 'task', label: 'Tasks' },
  elevator: { icon: 'elevator', label: 'Elevators' },
  door: { icon: 'door', label: 'Doors' },
  sensor: { icon: 'sensor', label: 'Sensors' },
  people: { icon: 'users', label: 'People' },
  weather: { icon: 'cloud', label: 'Weather' },
  energy: { icon: 'bolt', label: 'Energy' },
  command: { icon: 'live', label: 'Commands' },
};
const KIND_ORDER = Object.keys(KINDS);
const URGENT = new Set(['warn', 'alarm']);
/** Visible this long (ms) before the shown alerts count as read. */
const READ_AFTER_MS = 2500;

const alertKey = (a) => (a.id !== undefined && a.id !== null ? `id:${a.id}` : `${a.time}|${a.level}|${a.text}`);

export class LogCard {
  constructor(ctx) {
    this.ctx = ctx;
    this.root = byId('card-log');
    this.alertList = byId('alert-list');
    this.evList = byId('ev-list');
    this.filters = byId('ev-filters');
    this.badge = byId('log-count');
    this.markBtn = byId('log-mark-read');
    this.filter = 'all';
    this.alertSig = '';
    this.evSig = '';
    this.seenEvents = new Set();
    this.firstRender = true;
    this.read = new Set(); // keys of alerts the operator has seen
    this.alerts = [];
    this.unread = 0;
    this.onUnreadChange = null;
    this.hadAlarm = false;
    this.markBtn.addEventListener('click', () => this.markAllRead());
    this.watchVisibility();
  }

  /** Alerts that are on screen for READ_AFTER_MS while the page is visible become read. */
  watchVisibility() {
    this.listVisible = false;
    this.readTimer = null;
    if (typeof IntersectionObserver !== 'function') return;
    const io = new IntersectionObserver((entries) => {
      for (const e of entries) this.listVisible = e.isIntersecting && e.intersectionRatio >= 0.5;
      this.scheduleRead();
    }, { threshold: [0, 0.5, 1] });
    io.observe(this.alertList);
  }

  scheduleRead() {
    if (!this.listVisible) {
      clearTimeout(this.readTimer);
      this.readTimer = null;
      return;
    }
    if (this.readTimer || !this.unread) return;
    this.readTimer = setTimeout(() => {
      this.readTimer = null;
      if (this.listVisible && !document.hidden) this.markAllRead();
    }, READ_AFTER_MS);
  }

  markAllRead() {
    for (const a of this.alerts) this.read.add(alertKey(a));
    this.alertSig = '';
    this.renderAlerts(this.alerts);
  }

  update(state) {
    const alerts = Array.isArray(state.alerts) ? state.alerts.filter((a) => a && typeof a === 'object') : [];
    const alarmActive = !!(state.alarm && typeof state.alarm === 'object');
    if (this.firstRender) {
      // history from before this page was opened is not news: only an incident still running is
      for (const a of alerts) if (!(alarmActive && a.level === 'alarm')) this.read.add(alertKey(a));
    }
    if (this.hadAlarm && !alarmActive) {
      // the incident is over (all clear): its alerts no longer need attention
      for (const a of alerts) this.read.add(alertKey(a));
      this.alertSig = '';
    }
    this.hadAlarm = alarmActive;
    this.alerts = alerts;
    this.renderAlerts(alerts);
    this.renderEvents(Array.isArray(state.events) ? state.events.filter((e) => e && typeof e === 'object') : []);
  }

  renderAlerts(alerts) {
    const unread = alerts.filter((a) => URGENT.has(a.level) && !this.read.has(alertKey(a)));
    const sig = `${alerts.map((a) => `${alertKey(a)}|${a.level}|${a.text}`).join('\n')}#${unread.length}`;
    if (sig === this.alertSig) return;
    this.alertSig = sig;
    const unreadKeys = new Set(unread.map(alertKey));
    const items = [...alerts].reverse().slice(0, 6).map((a) => {
      const lv = LEVEL[a.level] || LEVEL.info;
      const room = a.room ? this.ctx.rooms.get(a.room) : null;
      const roomBtn = room ? h('button', { type: 'button', class: 'link-btn', title: 'Show on the map' }, icon('pin'), roomTitle(room)) : null;
      if (roomBtn) roomBtn.addEventListener('click', () => this.ctx.focusRoom(a.room));
      const isUnread = unreadKeys.has(alertKey(a));
      return h('li', { class: `alert-item lv-${LEVEL[a.level] ? a.level : 'info'}${isUnread ? ' is-unread' : ''}` },
        h('span', { class: 'al-ic', title: lv.label }, icon(lv.icon)),
        h('span', { class: 'al-main' },
          h('span', { class: 'al-text', text: prettyLabel(a.text || '', this.ctx.rooms) }),
          h('span', { class: 'al-meta' }, h('span', { class: 'al-level', text: isUnread ? `${lv.label} · new` : lv.label }),
            a.time ? h('time', { text: a.time }) : null, roomBtn)));
    });
    this.alertList.replaceChildren(...items);
    setHidden(this.alertList, items.length === 0);
    setHidden(this.badge, unread.length === 0);
    setHidden(this.markBtn, unread.length === 0);
    setText(this.badge, `${unread.length} new`);
    this.badge.setAttribute('aria-label', `${unread.length} unread alert${unread.length === 1 ? '' : 's'}`);
    if (unread.length !== this.unread) {
      this.unread = unread.length;
      if (this.onUnreadChange) this.onUnreadChange(this.unread);
    }
    this.scheduleRead();
  }

  renderEvents(events) {
    const kinds = new Set(events.map((e) => (KINDS[e.kind] ? e.kind : 'other')));
    const kindSig = [...kinds].sort().join(',');
    if (kindSig !== this.kindSig) {
      this.kindSig = kindSig;
      this.renderFilters(kinds);
    }
    const shown = this.filter === 'all' ? events : events.filter((e) => (KINDS[e.kind] ? e.kind : 'other') === this.filter);
    const sig = `${this.filter}|${shown.length}|${shown.length ? JSON.stringify(shown[shown.length - 1]) : ''}|${events.length}`;
    if (sig === this.evSig) return;
    this.evSig = sig;
    const occurrences = new Map();
    const rows = [];
    for (let i = shown.length - 1; i >= 0 && rows.length < 60; i--) {
      const e = shown[i];
      const base = `${e.time}|${e.kind}|${e.text}`;
      const n = (occurrences.get(base) || 0) + 1;
      occurrences.set(base, n);
      const key = `${base}|${n}`;
      const isNew = !this.firstRender && !this.seenEvents.has(key);
      this.seenEvents.add(key);
      const k = KINDS[e.kind] || { icon: 'info', label: humanize(e.kind || 'event') };
      rows.push(h('li', { class: `ev-item kind-${KINDS[e.kind] ? e.kind : 'other'}${isNew ? ' is-new' : ''}` },
        h('time', { text: e.time || '' }),
        h('span', { class: 'ev-ic', title: k.label }, icon(k.icon)),
        h('span', { class: 'ev-text', text: this.cleanText(e) })));
    }
    if (this.seenEvents.size > 600) this.seenEvents = new Set([...this.seenEvents].slice(-300));
    this.firstRender = false;
    this.evList.replaceChildren(...rows);
    this.evList.dataset.empty = rows.length ? '' : 'No events yet';
  }

  /** Make the mock's "Dashboard: {'cmd': ...}" command echoes readable. */
  cleanText(e) {
    const t = prettyLabel(String(e.text || ''), this.ctx.rooms);
    const m = /^Dashboard:\s*\{(.*)\}$/.exec(t);
    if (!m) return t;
    const pairs = m[1].split(',').map((p) => p.split(':').map((x) => x.trim().replace(/^'|'$/g, '')));
    const cmd = pairs.find((p) => p[0] === 'cmd');
    const rest = pairs.filter((p) => p[0] !== 'cmd' && p.length === 2).map((p) => `${p[0]}=${p[1]}`).join(', ');
    return `Dashboard command ${cmd ? cmd[1] : ''}${rest ? ` (${rest})` : ''}`;
  }

  renderFilters(kinds) {
    const make = (key, label, ic) => {
      const b = h('button', { type: 'button', class: 'chip chip-sm', 'aria-pressed': String(this.filter === key), 'data-kind': key },
        ic ? icon(ic) : null, h('span', { text: label }));
      b.addEventListener('click', () => {
        this.filter = key;
        for (const c of this.filters.children) c.setAttribute('aria-pressed', String(c.dataset.kind === key));
        this.evSig = '';
        if (this.ctx.state) this.renderEvents(Array.isArray(this.ctx.state.events) ? this.ctx.state.events : []);
      });
      return b;
    };
    const chips = [make('all', 'All', null)];
    for (const k of KIND_ORDER) if (kinds.has(k)) chips.push(make(k, KINDS[k].label, KINDS[k].icon));
    if (kinds.has('other')) chips.push(make('other', 'Other', 'info'));
    if (this.filter !== 'all' && !kinds.has(this.filter)) this.filter = 'all';
    this.filters.replaceChildren(...chips);
    for (const c of this.filters.children) c.setAttribute('aria-pressed', String(c.dataset.kind === this.filter));
  }
}
