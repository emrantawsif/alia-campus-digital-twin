/**
 * header.js - the top bar (clock, speed, jump-to, LIVE, attention pills, weather pill, connection),
 * the alarm banner, the offline banner and the bottom control dock (scenarios, camera director, cutaway).
 *
 * The top bar and the dock use progressive density (ui.autoDensity): instead of fixed breakpoints, the
 * roomiest level that fits the window is chosen, so nothing is ever clipped or pushes the page wider.
 */

import {
  h, byId, setText, setAttr, setHidden, isNum, num, clamp, fmt, pad2, parseCampusTime, hhmmToMinutes, MONTHS, humanize,
  roomTitle, floorShort,
} from './util.js';
import { icon, setIcon, setWeatherIcon } from './icons.js';
import { bindPopover, autoDensity } from './ui.js';

const SPEEDS = [0, 1, 10, 30, 60, 120, 300];
const JUMPS = [
  { hour: 7.5, time: '07:30', name: 'Breakfast', icon: 'breakfast' },
  { hour: 12, time: '12:00', name: 'Lunch', icon: 'lunch' },
  { hour: 17.75, time: '17:45', name: 'Dinner', icon: 'dinner' },
  { hour: 22, time: '22:00', name: 'Night', icon: 'night' },
];

/**
 * Remembers an optimistic UI value for a few seconds until the twin confirms it.
 * `expired` is true for exactly one resolve() after the value timed out unconfirmed.
 */
class Pending {
  constructor(ttl = 2500) {
    this.ttl = ttl;
    this.value = undefined;
    this.until = 0;
    this.expired = false;
  }
  set(value) {
    this.value = value;
    this.until = performance.now() + this.ttl;
  }
  /** The value to display: pending (while fresh and unconfirmed) or the server's. */
  resolve(serverValue) {
    this.expired = false;
    if (this.value === undefined) return serverValue;
    if (serverValue === this.value) {
      this.value = undefined;
      return serverValue;
    }
    if (performance.now() > this.until) {
      this.value = undefined;
      this.expired = true;
      return serverValue;
    }
    return this.value;
  }
}

/* ================================================================== top bar */

export class Header {
  constructor(ctx) {
    this.ctx = ctx;
    this.el = {
      bar: document.querySelector('.topbar'),
      hh: byId('clock-hh'), mm: byId('clock-mm'),
      date: byId('clock-date'), sunrise: byId('clock-sunrise'), sunset: byId('clock-sunset'),
      speed: byId('speed'), chips: byId('jump-chips'), live: byId('live-toggle'),
      wxPill: byId('wx-pill'), wxIcon: byId('wx-pill-icon'), wxTemp: byId('wx-pill-temp'), wxCond: byId('wx-pill-cond'),
      conn: byId('conn'), connLabel: byId('conn-label'), clock: byId('clock'),
      attApprovals: byId('att-approvals'), attAlerts: byId('att-alerts'),
    };
    this.speedPending = new Pending();
    this.livePending = new Pending(4000);
    this.base = null; // {ms, at, scale, paused}
    this.buildSpeed();
    this.buildJump();
    this.el.live.addEventListener('click', () => {
      const on = !(this.el.live.getAttribute('aria-pressed') === 'true');
      this.livePending.set(on);
      this.renderLive(on);
      ctx.command({ cmd: 'live', on }, on ? 'LIVE mode requested' : 'LIVE mode off requested',
        on ? 'Real time and real Weiherhammer weather' : 'Back to the simulated campus day', 'info');
    });
    this.el.wxPill.addEventListener('click', () => ctx.revealCard('card-weather'));
    this.el.attApprovals.addEventListener('click', () => ctx.revealCard('card-approvals', '.btn-approve'));
    this.el.attAlerts.addEventListener('click', () => ctx.revealCard('card-log'));
    // the clock is interpolated between snapshots so the minutes tick smoothly at any speed
    setInterval(() => this.tickClock(), 250);
    // levels 0 (roomy) .. 6 (tightest); see "top bar density" in styles.css
    this.refit = autoDensity(this.el.bar, 6);
  }

  buildSpeed() {
    for (const v of SPEEDS) {
      const label = v === 0 ? null : `${v}×`;
      const btn = h('button', {
        type: 'button', 'data-value': v, 'aria-pressed': 'false',
        'aria-label': v === 0 ? 'Pause the campus clock' : `Speed ${v} times real time`,
        title: v === 0 ? 'Pause' : `${v} campus minutes per real minute`,
      }, v === 0 ? icon('pause') : label);
      btn.addEventListener('click', () => {
        this.speedPending.set(v);
        this.renderSpeed(v);
        this.ctx.command({ cmd: 'time_scale', value: v }, v === 0 ? 'Campus clock paused' : `Speed ${v}×`,
          v === 0 ? 'Robots and sensors freeze' : `${v} campus minutes per real minute`);
      });
      this.el.speed.append(btn);
    }
  }

  buildJump() {
    for (const j of JUMPS) {
      const btn = h('button', { type: 'button', class: 'chip', title: `Jump to ${j.time} (${j.name.toLowerCase()})`, 'aria-label': `Jump to ${j.time}, ${j.name}` },
        icon(j.icon), h('span', { class: 'chip-time', text: j.time }), h('span', { class: 'chip-name', text: j.name }));
      btn.addEventListener('click', () => this.jump(j.hour, `${j.time} · ${j.name}`));
      this.el.chips.append(btn);
    }
    const range = byId('jump-range');
    const out = byId('jump-out');
    const show = () => {
      const v = num(+range.value, 12);
      out.textContent = `${pad2(Math.floor(v))}:${pad2(Math.round((v % 1) * 60))}`;
    };
    range.addEventListener('input', show);
    show();
    const pop = bindPopover(byId('jump-more'), byId('jump-pop'));
    byId('jump-go').addEventListener('click', () => {
      this.jump(num(+range.value, 12), out.textContent);
      pop.close();
    });
    // the presets in the popover behave exactly like the header chips: they jump right away
    byId('jump-pop').querySelectorAll('[data-hour]').forEach((b) => {
      b.addEventListener('click', () => {
        range.value = b.dataset.hour;
        show();
        this.jump(+b.dataset.hour, b.textContent.trim());
        pop.close();
      });
    });
  }

  jump(hour, label) {
    this.ctx.command({ cmd: 'jump_time', hour }, `Clock jump to ${label} sent`, 'Lights, sensors and schedules follow');
  }

  update(state) {
    const c = state.clock || {};
    const ms = parseCampusTime(c.local);
    if (ms !== null) {
      this.base = { ms, at: performance.now(), scale: num(c.scale, 1), paused: !!c.paused || num(c.scale, 1) === 0 };
    }
    this.tickClock();
    setText(this.el.sunrise, c.sunrise || '--:--');
    setText(this.el.sunset, c.sunset || '--:--');
    this.el.clock.classList.toggle('is-paused', !!(this.base && this.base.paused));
    // speed
    const serverSpeed = c.paused ? 0 : num(c.scale, null);
    this.renderSpeed(this.speedPending.resolve(serverSpeed));
    const live = this.livePending.resolve(!!c.live);
    if (this.livePending.expired) {
      this.ctx.toast(live ? 'LIVE mode still on' : 'LIVE mode not confirmed', live ? 'The twin kept real time and real weather'
        : 'The twin stays on the simulated campus day (live weather unavailable?)', 'warn');
    }
    this.renderLive(live);
    // weather pill
    const w = state.weather || {};
    const night = c.daylight === false || (isNum(w.sun_el) && w.sun_el < -0.8);
    setWeatherIcon(this.el.wxIcon, w.condition, night);
    setText(this.el.wxTemp, isNum(w.temp_c) ? `${fmt(w.temp_c, 1)}°` : '–');
    const cond = humanize(w.condition);
    if (cond !== this.el.wxCond.textContent) {
      setText(this.el.wxCond, cond);
      this.refit(); // "Thunderstorm" is wider than "Fog"
    }
    setAttr(this.el.wxPill, 'aria-label', `Weather: ${humanize(w.condition)}, ${isNum(w.temp_c) ? `${fmt(w.temp_c, 1)} degrees` : 'no data'}. Show the weather card`);
  }

  /** Header pills for what needs a human: medication approvals and unread alerts. */
  setAttention(approvals, alerts) {
    const changed = this.attSig !== `${approvals}|${alerts}`;
    if (!changed) return;
    const visBefore = `${!this.el.attApprovals.hidden}|${!this.el.attAlerts.hidden}`;
    this.attSig = `${approvals}|${alerts}`;
    this.el.attApprovals.hidden = !(approvals > 0);
    setText(this.el.attApprovals.querySelector('.att-n'), String(approvals));
    setText(this.el.attApprovals.querySelector('.att-t'), approvals === 1 ? 'approval' : 'approvals');
    setAttr(this.el.attApprovals, 'aria-label', `${approvals} medication approval${approvals === 1 ? '' : 's'} waiting. Show them`);
    this.el.attAlerts.hidden = !(alerts > 0);
    setText(this.el.attAlerts.querySelector('.att-n'), String(alerts));
    setText(this.el.attAlerts.querySelector('.att-t'), alerts === 1 ? 'new alert' : 'new alerts');
    setAttr(this.el.attAlerts, 'aria-label', `${alerts} unread alert${alerts === 1 ? '' : 's'}. Show them`);
    if (visBefore !== `${!this.el.attApprovals.hidden}|${!this.el.attAlerts.hidden}`) this.refit();
  }

  /** Campus time now = last snapshot time + elapsed real time x scale (bounded, so a stall never runs away). */
  campusNow() {
    if (!this.base) return null;
    if (this.base.paused) return this.base.ms;
    const elapsed = Math.min(2500, performance.now() - this.base.at);
    return this.base.ms + elapsed * this.base.scale;
  }

  tickClock() {
    const ms = this.campusNow();
    if (ms === null) return;
    const d = new Date(ms);
    setText(this.el.hh, pad2(d.getUTCHours()));
    setText(this.el.mm, pad2(d.getUTCMinutes()));
    const weekday = (this.ctx.state && this.ctx.state.clock && this.ctx.state.clock.weekday) || '';
    const date = `${weekday ? `${weekday}, ` : ''}${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
    if (date !== this.el.date.textContent) {
      setText(this.el.date, date);
      this.refit(); // "Wednesday, 30 September" is wider than "Sunday, 1 June"
    }
  }

  renderSpeed(value) {
    for (const btn of this.el.speed.children) {
      const v = +btn.dataset.value;
      setAttr(btn, 'aria-pressed', String(isNum(value) && Math.abs(v - value) < 0.01));
    }
  }

  renderLive(on) {
    setAttr(this.el.live, 'aria-pressed', String(!!on));
    this.el.live.classList.toggle('is-on', !!on);
  }

  setStatus(status) {
    const labels = {
      connecting: 'Connecting…', live: 'Live', polling: 'Polling', reconnecting: 'Reconnecting…',
      stale: 'No data', offline: 'Offline',
    };
    const titles = {
      live: 'Server-Sent Events stream connected', polling: 'Stream unavailable: polling /api/state every second',
      reconnecting: 'Stream interrupted, reconnecting', stale: 'Connected, but the twin has not published for a few seconds (simulation paused?)',
      offline: 'The twin does not answer', connecting: 'Connecting to the twin',
    };
    this.el.conn.dataset.status = status;
    this.el.conn.title = titles[status] || '';
    setText(this.el.connLabel, labels[status] || status);
  }
}

/* ================================================================== alarm banner */

const ALARM_KIND = {
  fire: { title: 'Fire alarm', icon: 'flame' },
  fall: { title: 'Fall detected', icon: 'fall' },
  power: { title: 'Power outage', icon: 'power' },
};

/**
 * Full-width banner while state.alarm is set. Screen readers get one announcement per incident (a
 * separate live region): the banner itself changes every second ("since ... min ago", evacuation)
 * and must not be re-announced each time.
 */
export class AlarmBanner {
  constructor(ctx) {
    this.ctx = ctx;
    this.root = byId('alarm-banner');
    this.el = {
      icon: byId('ab-icon'), kind: byId('ab-kind'), text: byId('ab-text'), loc: byId('ab-loc'), since: byId('ab-since'),
      evac: byId('ab-evac'), evacNum: byId('ab-evac-num'), evacBar: byId('ab-evac-bar'), evacFill: byId('ab-evac-fill'),
      ack: byId('ab-ack'), clear: byId('ab-clear'), live: byId('ab-live'),
    };
    this.ackKey = null;
    this.currentKey = null;
    this.el.ack.addEventListener('click', () => {
      this.ackKey = this.currentKey;
      this.root.classList.add('is-acknowledged');
      setText(this.el.ack.querySelector('span'), 'Acknowledged');
      this.el.ack.disabled = true;
      // the twin keeps the acknowledgement (alarm.acknowledged), so every console stops pulsing
      ctx.command({ cmd: 'acknowledge' }, 'Alarm acknowledged', 'Banner silenced on every console; the incident stays open', 'info');
    });
    this.el.clear.addEventListener('click', () => {
      ctx.command({ cmd: 'all_clear' }, 'All clear sent', 'The twin ends the incident and restores normal operation', 'info');
    });
    this.el.loc.addEventListener('click', () => {
      if (this.room) ctx.focusRoom(this.room);
    });
  }

  update(state, campusNowMs) {
    const a = state.alarm;
    const show = !!(a && typeof a === 'object');
    if (this.root.hidden === show) {
      this.root.hidden = !show;
      document.body.classList.toggle('has-alarm', show);
    }
    if (!show) {
      if (this.currentKey) setText(this.el.live, '');
      this.currentKey = null;
      return;
    }
    const key = `${a.kind}|${a.room}|${a.since}`;
    const k = ALARM_KIND[a.kind] || { title: humanize(a.kind || 'alarm'), icon: 'alert' };
    // location: room name + number, wing, floor
    this.room = a.room || null;
    const room = a.room ? this.ctx.rooms.get(a.room) : null;
    const wing = a.zone ? this.ctx.wings.get(a.zone) : null;
    const parts = [];
    if (room) parts.push(roomTitle(room));
    else if (a.room) parts.push(a.room);
    if (wing) parts.push(wing.name_en);
    if (isNum(a.floor)) parts.push(floorShort(a.floor));
    const where = parts.join(' · ');
    if (key !== this.currentKey) {
      this.currentKey = key;
      setText(this.el.live, `${k.title}. ${a.text || ''}${where ? `. ${where}` : ''}`);
      this.ctx.onAlarmStart && this.ctx.onAlarmStart(a);
    }
    const acknowledged = !!a.acknowledged || this.ackKey === key;
    this.root.classList.toggle('is-acknowledged', acknowledged);
    this.el.ack.disabled = acknowledged;
    setText(this.el.ack.querySelector('span'), acknowledged ? 'Acknowledged' : 'Acknowledge');
    setAttr(this.root, 'data-kind', a.kind || 'alarm');
    setIcon(this.el.icon, k.icon);
    setText(this.el.kind, k.title);
    setText(this.el.text, a.text || '');
    setText(this.el.loc.querySelector('span'), where || 'Location unknown');
    this.el.loc.disabled = !room;
    // time since (campus minutes, wraps over midnight)
    const sinceMin = hhmmToMinutes(a.since);
    let ago = '';
    if (sinceMin !== null && campusNowMs !== null) {
      const d = new Date(campusNowMs);
      const nowMin = d.getUTCHours() * 60 + d.getUTCMinutes();
      const diff = (nowMin - sinceMin + 1440) % 1440;
      ago = diff < 1 ? 'just now' : diff < 60 ? `${diff} min ago` : `${Math.floor(diff / 60)} h ${pad2(diff % 60)} min ago`;
    }
    setText(this.el.since, a.since ? `since ${a.since}${ago ? ` · ${ago}` : ''}` : '');
    // evacuation progress (a real progressbar with its values)
    const total = num(a.to_evacuate, 0);
    const done = clamp(num(a.evacuated, 0), 0, Math.max(total, 0));
    setHidden(this.el.evac, !(total > 0));
    if (total > 0) {
      setText(this.el.evacNum, `${done} / ${total}`);
      this.el.evacFill.style.transform = `scaleX(${(done / total).toFixed(3)})`;
      this.el.evac.classList.toggle('is-complete', done >= total);
      setAttr(this.el.evacBar, 'aria-valuemax', String(total));
      setAttr(this.el.evacBar, 'aria-valuenow', String(done));
      setAttr(this.el.evacBar, 'aria-valuetext', `${done} of ${total} people evacuated`);
    }
  }
}

/* ================================================================== offline banner */

/**
 * Shown while the twin is unreachable: says since when the screen shows frozen data and that the
 * link keeps retrying. app.js dims the workspace and stops decorative motion at the same time.
 */
export class OfflineBanner {
  constructor() {
    this.root = byId('offline-banner');
    this.title = byId('ob-title');
    this.detail = byId('ob-detail');
    this.since = null;
    this.timer = null;
  }

  show(status, lastCampus, lastAt) {
    this.root.hidden = false;
    setText(this.title, status === 'stale' ? 'The twin stopped publishing' : 'Connection to the twin lost');
    this.since = lastAt;
    this.campus = lastCampus;
    this.render();
    if (!this.timer) this.timer = setInterval(() => this.render(), 1000);
  }

  render() {
    const ago = this.since ? Math.max(0, Math.round((performance.now() - this.since) / 1000)) : null;
    const agoTxt = ago === null ? 'no data received yet' : ago < 60 ? `last update ${ago} s ago` : `last update ${Math.floor(ago / 60)} min ${pad2(ago % 60)} s ago`;
    setText(this.detail, `${this.campus ? `Data frozen at campus time ${this.campus} · ` : ''}${agoTxt} · reconnecting automatically`);
  }

  hide() {
    this.root.hidden = true;
    clearInterval(this.timer);
    this.timer = null;
  }
}

/* ================================================================== bottom dock */

const SCENARIOS = [
  { name: 'fire_drill', label: 'Fire drill', icon: 'flame', tone: 'alarm' },
  { name: 'fall', label: 'Resident fall', icon: 'fall', tone: 'warn' },
  { name: 'lunch_rush', label: 'Lunch rush', icon: 'rush', tone: 'accent' },
  { name: 'parcel_van', label: 'Parcel van', icon: 'van', tone: 'accent' },
  { name: 'power_outage', label: 'Power outage', icon: 'power', tone: 'warn' },
  { name: 'heatwave', label: 'Heatwave', icon: 'heatwave', tone: 'warn' },
  { name: 'visitors', label: 'Visitors', icon: 'visitors', tone: 'accent' },
  { name: 'night_round', label: 'Night round', icon: 'nightRound', tone: 'accent' },
];
const SCENARIO_DETAIL = {
  fire_drill: 'Smoke detector trips, doors and elevators switch to evacuation',
  fall: 'Fall radar alerts the nurse station',
  lunch_rush: 'The kitchen releases a wave of meal deliveries',
  parcel_van: 'A delivery van arrives at the parcel station',
  power_outage: 'Grid lost: the battery carries the campus',
  heatwave: 'Hot afternoon: blinds, ventilation and water rounds',
  visitors: 'A group of visitors arrives at the entrance',
  night_round: 'Quiet night mode with a robot patrol',
};
const CAMERAS = [
  { preset: 'aerial', label: 'Aerial', icon: 'drone' },
  { preset: 'marktplatz', label: 'Marktplatz', icon: 'atrium' },
  { preset: 'elevator', label: 'Elevator', icon: 'elevator' },
  { preset: 'wing', label: 'Wing', icon: 'wing' },
  { preset: 'entrance', label: 'Entrance', icon: 'entrance' },
  { preset: 'pasture', label: 'Pasture', icon: 'sheep' },
];
const CUTAWAY = [
  { floor: 3, label: 'Whole' }, { floor: 2, label: '2.OG' }, { floor: 1, label: '1.OG' }, { floor: 0, label: 'EG' },
];

export class Dock {
  constructor(ctx) {
    this.ctx = ctx;
    this.root = document.querySelector('footer.dock');
    this.camPending = new Pending();
    this.tourPending = new Pending();
    this.cutPending = new Pending();
    const scen = byId('scen-row');
    for (const sc of SCENARIOS) {
      const b = h('button', { type: 'button', class: `dock-btn tone-${sc.tone}`, title: `${sc.label}: ${SCENARIO_DETAIL[sc.name] || ''}` },
        icon(sc.icon), h('span', { text: sc.label }));
      b.addEventListener('click', () => ctx.command({ cmd: 'scenario', name: sc.name }, `Scenario sent: ${sc.label}`, SCENARIO_DETAIL[sc.name]));
      scen.append(b);
    }
    const clear = h('button', { type: 'button', class: 'dock-btn tone-ok all-clear', title: 'All clear: end the current incident' },
      icon('shield'), h('span', { text: 'All clear' }));
    clear.addEventListener('click', () => ctx.command({ cmd: 'all_clear' }, 'All clear sent', 'Normal operation resumes', 'info'));
    scen.append(clear);

    const cam = byId('cam-row');
    this.camButtons = new Map();
    for (const c of CAMERAS) {
      const b = h('button', { type: 'button', class: 'dock-btn cam', 'aria-pressed': 'false', title: `3-D camera: ${c.label}` },
        icon(c.icon), h('span', { text: c.label }));
      b.addEventListener('click', () => {
        this.camPending.set(c.preset);
        this.render();
        ctx.command({ cmd: 'camera', preset: c.preset }, `Camera: ${c.label}`, 'Webots 3-D view moves');
      });
      cam.append(b);
      this.camButtons.set(c.preset, b);
    }
    this.tourBtn = h('button', { type: 'button', class: 'dock-btn cam tour', 'aria-pressed': 'false', title: 'Cinematic camera tour' },
      icon('tour'), h('span', { text: 'Tour' }));
    this.tourBtn.addEventListener('click', () => {
      const on = this.tourBtn.getAttribute('aria-pressed') !== 'true';
      this.tourPending.set(on);
      this.render();
      ctx.command({ cmd: 'tour', on }, on ? 'Camera tour requested' : 'Camera tour stop requested', on ? 'Cinematic flight through the campus' : '');
    });
    cam.append(this.tourBtn);

    const cut = byId('cut-row');
    this.cutButtons = new Map();
    for (const c of CUTAWAY) {
      const b = h('button', { type: 'button', 'aria-pressed': 'false', title: c.floor === 3 ? 'Show the whole building' : `Cut away everything above ${c.label}` }, c.label);
      b.addEventListener('click', () => {
        this.cutPending.set(c.floor);
        this.render();
        ctx.command({ cmd: 'cutaway', floor: c.floor }, c.floor === 3 ? 'Cutaway: whole building' : `Cutaway: ${c.label}`, '3-D view hides the floors above');
      });
      cut.append(b);
      this.cutButtons.set(c.floor, b);
    }
    this.view = {};
    // levels 0 (labels under icons) .. 3 (icon-only, tight); see "dock density" in styles.css
    this.refit = autoDensity(this.root, 3);
  }

  update(state) {
    this.view = state.view || {};
    this.render();
  }

  render() {
    const v = this.view || {};
    const note = byId('cam-note');
    const noteText = v.camera === 'follow' && v.follow ? `following ${v.follow}` : v.tour ? 'tour running' : 'Webots 3-D view';
    if (note && note.textContent !== noteText) {
      setText(note, noteText);
      if (this.refit) this.refit();
    }
    const camera = this.camPending.resolve(v.camera || null);
    for (const [preset, b] of this.camButtons) setAttr(b, 'aria-pressed', String(preset === camera));
    const tour = this.tourPending.resolve(!!v.tour);
    setAttr(this.tourBtn, 'aria-pressed', String(!!tour));
    const cut = this.cutPending.resolve(isNum(v.cutaway) ? v.cutaway : 3);
    for (const [floor, b] of this.cutButtons) setAttr(b, 'aria-pressed', String(floor === cut));
  }
}
