/**
 * fleet.js - "Fleet" card: one row per delivery robot (state, battery, floor, task, ETA)
 * and the two panoramic elevators (cabin position, direction, doors, trips).
 *
 * Every write is guarded (setText / setAttr / setClass / setStyle), so a snapshot that changes nothing
 * visible costs no style or layout work.
 */

import {
  h, byId, setText, setAttr, setClass, setStyle, setHidden, isNum, num, clamp, fmtEta, fmtInt, humanize, floorShort, FLOOR_HEIGHT,
  ensureContrast, robotActivity, robotState,
} from './util.js';
import { icon, taskIcon } from './icons.js';

/**
 * The shaft graphic is 58 px tall (56 px inside its border); the 12 px cabin keeps 2 px clearance at
 * both ends, so it travels 40 px and its centre sits at 8 / 28 / 48 px for EG / 1.OG / 2.OG.
 */
const CABIN_TRAVEL_PX = 40;

export class FleetCard {
  constructor(ctx) {
    this.ctx = ctx;
    this.root = byId('card-fleet');
    this.list = byId('fleet-list');
    this.elevList = byId('elev-list');
    this.summary = byId('fleet-summary');
    this.rows = new Map();
    this.elevs = new Map();
    this.selected = null;
  }

  makeRow(r) {
    const color = ensureContrast(typeof r.color === 'string' ? r.color : '#4fc3f7', '#0e1630', 3.2);
    const el = {};
    el.dot = h('span', { class: 'fr-dot', style: { '--rc': color } }, h('span', { text: r.name.replace(/^ALIA-?/i, '') }));
    el.name = h('b', { class: 'fr-name', text: r.name });
    el.state = h('span', { class: 'badge' });
    el.floor = h('span', { class: 'fr-floor' });
    el.taskIcon = h('span', { class: 'fr-task-ic' });
    el.label = h('span', { class: 'fr-label' });
    el.eta = h('span', { class: 'fr-eta' });
    el.battFill = h('i');
    el.batt = h('span', { class: 'batt' }, el.battFill);
    el.pct = h('span', { class: 'fr-pct' });
    el.bolt = h('span', { class: 'fr-bolt', title: 'Charging' }, icon('bolt'));
    el.row = h('button', { type: 'button', class: 'fleet-row', 'data-name': r.name },
      el.dot,
      h('span', { class: 'fr-main' },
        h('span', { class: 'fr-top' }, el.name, el.state, el.floor),
        h('span', { class: 'fr-task' }, el.taskIcon, el.label, el.eta)),
      h('span', { class: 'fr-batt' }, el.batt, h('span', { class: 'fr-pct-row' }, el.bolt, el.pct)));
    el.row.addEventListener('click', () => this.ctx.selectRobot(r.name, { focus: true }));
    this.list.append(el.row);
    return el;
  }

  update(state) {
    const robots = Array.isArray(state.robots) ? state.robots.filter((r) => r && typeof r.name === 'string') : [];
    const tasks = state.tasks && Array.isArray(state.tasks.active) ? state.tasks.active : [];
    const taskById = new Map(tasks.filter((t) => t && t.id !== undefined).map((t) => [t.id, t]));
    const seen = new Set();
    let busy = 0;
    let charging = 0;
    robots.forEach((r, i) => {
      seen.add(r.name);
      let el = this.rows.get(r.name);
      if (!el) {
        el = this.makeRow(r);
        this.rows.set(r.name, el);
      }
      if (this.list.children[i] !== el.row) this.list.insertBefore(el.row, this.list.children[i] || null);
      const st = robotState(r.state);
      setClass(el.state, `badge tone-${st.tone}`);
      setText(el.state, st.label);
      let where = r.outdoor ? 'Outdoors' : floorShort(r.floor);
      if (r.state === 'riding') {
        const lift = this.ctx.map ? this.ctx.map.riderElevator(r) : null;
        where = `in ${lift || 'lift'} ↕`;
      }
      setText(el.floor, where);
      const task = r.task !== null && r.task !== undefined ? taskById.get(r.task) : null;
      const kind = task ? task.kind : r.payload;
      if (el.kind !== kind) {
        el.kind = kind;
        el.taskIcon.replaceChildren(icon(kind ? taskIcon(kind) : r.charging ? 'bolt' : 'robot'));
      }
      // generic labels ("Idle", "Charging") are spelled out; a real task label is shown as is
      const label = robotActivity(r, this.ctx.rooms);
      setText(el.label, label);
      setAttr(el.label, 'title', label);
      el.row.classList.toggle('no-task', r.task === null || r.task === undefined);
      const eta = task && isNum(task.eta_s) ? task.eta_s : null;
      setText(el.eta, eta !== null ? `ETA ${fmtEta(eta)}` : '');
      // the battery changes by fractions of a percent per update: write whole percents only
      const soc = clamp(num(r.soc, 0), 0, 1);
      const pct = Math.round(soc * 100);
      setStyle(el.battFill, 'width', `${pct}%`);
      setAttr(el.batt, 'data-level', soc < 0.2 ? 'low' : soc < 0.4 ? 'mid' : 'ok');
      setText(el.pct, isNum(r.soc) ? `${pct} %` : '–');
      setHidden(el.bolt, !r.charging);
      el.row.classList.toggle('is-charging', !!r.charging);
      el.row.classList.toggle('is-selected', this.selected === r.name);
      el.row.classList.toggle('is-alarm', st.tone === 'alarm');
      // accessible name: the parts a sighted user reads off the row (ETA rounded to keep it stable)
      setAttr(el.row, 'aria-label', `${r.name}, ${st.label}, ${where}, battery ${pct} percent, ${label}${eta !== null ? `, arrives in about ${Math.max(1, Math.round(eta / 60))} min` : ''}`);
      if (r.charging) charging++;
      else if (r.task !== null && r.task !== undefined) busy++;
    });
    for (const [name, el] of this.rows) {
      if (!seen.has(name)) {
        el.row.remove();
        this.rows.delete(name);
      }
    }
    const kpi = state.kpi || {};
    const nb = num(kpi.robots_busy, busy);
    const nc = num(kpi.robots_charging, charging);
    setText(this.summary, robots.length ? `${nb} busy · ${nc} charging · ${Math.max(0, robots.length - nb - nc)} idle` : 'No robots reported');
    this.updateElevators(state);
  }

  setSelected(name) {
    this.selected = name;
    for (const [n, el] of this.rows) el.row.classList.toggle('is-selected', n === name);
  }

  updateElevators(state) {
    const list = Array.isArray(state.elevators) ? state.elevators.filter((e) => e && e.id) : [];
    const seen = new Set();
    for (const e of list) {
      seen.add(e.id);
      let el = this.elevs.get(e.id);
      if (!el) {
        el = {};
        el.cabin = h('i', { class: 'em-cabin' });
        // floor ticks sit where the 12 px cabin is centred at EG, 1.OG and 2.OG
        el.shaft = h('span', { class: 'em-shaft', 'aria-hidden': 'true' },
          h('b', { style: { bottom: '7.5px' } }), h('b', { style: { bottom: '27.5px' } }), h('b', { style: { bottom: '47.5px' } }), el.cabin);
        el.floor = h('span', { class: 'em-floor' });
        el.dir = h('span', { class: 'em-dir' });
        el.doors = h('span', { class: 'em-doors' });
        el.trips = h('span', { class: 'em-trips' });
        el.riders = h('span', { class: 'em-riders' });
        el.mode = h('span', { class: 'badge tone-alarm em-mode' });
        el.box = h('div', { class: 'elev' }, el.shaft,
          h('div', { class: 'em-info' },
            h('div', { class: 'em-top' }, h('b', { class: 'em-id', text: e.id }), el.floor, el.dir, el.mode),
            h('div', { class: 'em-sub' }, el.doors, el.trips),
            el.riders));
        this.elevList.append(el.box);
        this.elevs.set(e.id, el);
      }
      const zf = isNum(e.z) ? clamp(e.z / FLOOR_HEIGHT, 0, 2) : clamp(num(e.floor, 0), 0, 2);
      // the cabin glides with a compositor-only transform (no layout per animation frame)
      setStyle(el.cabin, 'transform', `translateY(${(-(zf / 2) * CABIN_TRAVEL_PX).toFixed(1)}px)`);
      const floor = Math.round(zf);
      setText(el.floor, floorShort(floor));
      const dir = e.moving && isNum(e.target) ? (e.target > zf + 0.05 ? 1 : e.target < zf - 0.05 ? -1 : 0) : 0;
      if (el.dirKey !== `${dir}|${e.target}`) {
        el.dirKey = `${dir}|${e.target}`;
        el.dir.replaceChildren(...(dir === 0 ? [h('span', { class: 'em-idle', text: 'idle' })]
          : [icon(dir > 0 ? 'arrowUp' : 'arrowDown'), h('span', { text: floorShort(e.target) })]));
      }
      el.box.classList.toggle('is-moving', dir !== 0);
      const open = e.doors === 'open';
      el.box.classList.toggle('doors-open', open);
      setText(el.doors, `Doors ${e.doors || '–'}`);
      setText(el.trips, `${fmtInt(e.trips)} trips`);
      const riders = Array.isArray(e.riders) ? e.riders.filter((x) => typeof x === 'string') : [];
      setText(el.riders, riders.length ? `Riding: ${riders.join(', ')}` : 'No riders');
      el.riders.classList.toggle('has-riders', riders.length > 0);
      const special = e.mode && e.mode !== 'normal';
      setHidden(el.mode, !special);
      if (special) setText(el.mode, humanize(e.mode));
    }
    for (const [id, el] of this.elevs) {
      if (!seen.has(id)) {
        el.box.remove();
        this.elevs.delete(id);
      }
    }
  }
}
