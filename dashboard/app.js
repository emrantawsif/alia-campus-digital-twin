/**
 * app.js - entry point of the ALIA Digital Twin control room.
 *
 * Boot sequence
 *   1. GET /api/campus once (retried until the twin is up) and build the static map layers
 *   2. open the SSE stream (/api/stream), falling back to 1 s polling of /api/state
 *   3. poll /api/history every 20 s for the energy chart
 * Every snapshot is rendered once per animation frame (coalesced), each widget guarded so a
 * malformed field can never take down the rest of the screen.
 */

import { h, byId, setText, setAttr, setHidden, isNum, fmt, fmtInt, guard, FLOORS, floorShort, roomNumber } from './js/util.js';
import { hydrateIcons, icon } from './js/icons.js';
import { TwinLink } from './js/api.js';
import { toast, Drawer, autoDensity } from './js/ui.js';
import { CampusMap, OVERLAYS, KIND_GROUPS, ROLE_GROUPS } from './js/map.js';
import { Header, AlarmBanner, OfflineBanner, Dock } from './js/header.js';
import { WeatherCard } from './js/weather.js';
import { EnergyCard } from './js/energy.js';
import { FleetCard } from './js/fleet.js';
import { TasksCard } from './js/tasks.js';
import { LogCard } from './js/log.js';
import { mountRoom, mountRobot, roomBadge, robotBadge, robotColor, robotKind } from './js/details.js';

const link = new TwinLink();

/** Per-viewer conveniences (last tab / overlay). Storage may be unavailable: never required. */
const prefs = {
  get(key, fallback) {
    try {
      const v = window.localStorage.getItem(`alia.${key}`);
      return v === null ? fallback : JSON.parse(v);
    } catch (err) {
      return fallback;
    }
  },
  set(key, value) {
    try {
      window.localStorage.setItem(`alia.${key}`, JSON.stringify(value));
    } catch (err) {
      /* private mode or blocked storage: ignore */
    }
  },
};

/** Below this width the detail drawer covers the side column instead of a third of the map. */
const drawerOverSide = window.matchMedia('(max-width: 1599px)');

/* ------------------------------------------------------------------ shared context */

const ctx = {
  campus: null,
  rooms: new Map(),
  wings: new Map(),
  state: null,
  map: null,
  hud: {},
  toast,

  /**
   * POST a command and toast what was sent. The twin only queues commands ("queued"): the toast says
   * what was requested, the next snapshots show the outcome. Resolves to true/false (never rejects).
   */
  async command(cmd, title, detail = '', kind = 'ok') {
    try {
      const reply = await link.send(cmd);
      const msg = reply && reply.msg && reply.msg !== 'queued' ? reply.msg : detail;
      toast(title || 'Command sent', msg, kind);
      return true;
    } catch (err) {
      toast('Command not accepted', `${cmd.cmd}: ${err.message || err}`, 'error');
      return false;
    }
  },

  /** Programmatic tab change; {follow: true} is the robot follow mode moving with its robot. */
  setTab(tab, opts) {
    setTab(tab, opts);
  },
  selectRobot(name, opt) {
    selectRobot(name, opt);
  },
  selectRoom(id, opt) {
    selectRoom(id, opt);
  },
  focusRoom(id, select = true) {
    if (!ctx.rooms.has(id)) return;
    if (select) selectRoom(id, { focus: true });
    else ctx.map.focusRoom(id);
  },
  toggleTrack(name) {
    const on = ctx.map.trackName !== name;
    if (on) ctx.map.focusRobot(name, true);
    else ctx.map.trackName = null;
    renderTrackPill();
    drawer.update(ctx.state || {});
  },
  onTrackChange() {
    renderTrackPill();
    if (drawer) drawer.update(ctx.state || {});
  },
  /** Scroll a side card into view, flash it, and optionally focus a control inside it. */
  revealCard(id, focusSelector = null) {
    const card = byId(id);
    if (!card || card.hidden) return;
    card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    card.classList.remove('flash');
    void card.offsetWidth; // restart the highlight animation
    card.classList.add('flash');
    const target = focusSelector ? card.querySelector(focusSelector) : null;
    if (target && !target.disabled) target.focus({ preventScroll: true });
  },
  onAlarmStart(alarm) {
    // show the incident floor once, when the alarm starts (this ends a robot follow mode); pan only if
    // the room is off-screen
    if (alarm && alarm.room && ctx.rooms.has(alarm.room)) {
      const room = ctx.rooms.get(alarm.room);
      stopTracking();
      if (map.tab !== room.floor) setTab(room.floor);
      if (Array.isArray(room.centroid)) map.ensureVisible(room.centroid[0], room.centroid[1]);
    }
  },
};

let map;
let drawer;
let header;
let banner;
let offline;
let dock;
let cards;

/* ------------------------------------------------------------------ map toolbar, HUD and legend */

function stopTracking() {
  if (!map || !map.trackName) return;
  map.trackName = null;
  renderTrackPill();
  if (drawer) drawer.update(ctx.state || {});
}

/**
 * Switch the map to a floor or the site. The tab buttons are always written from map.tab afterwards,
 * so they can never disagree with the plan. Any change that is not the follow mode itself (a click,
 * the alarm, focusing a room) ends the follow mode first; only user choices are remembered.
 */
function setTab(tab, { follow = false, persist = false } = {}) {
  const next = tab === 'site' ? 'site' : Math.min(2, Math.max(0, Math.round(Number(tab)) || 0));
  if (!follow) stopTracking();
  map.setTab(next);
  syncTabButtons();
  if (persist) prefs.set('tab', map.tab);
  renderLegend();
  renderHud();
}

function syncTabButtons() {
  const current = String(map.tab);
  document.querySelectorAll('#map-tabs [data-tab]').forEach((b) => {
    const on = String(b.dataset.tab) === current;
    setAttr(b, 'aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
  });
  const onSite = map.tab === 'site';
  document.querySelectorAll('#map-overlays [data-overlay]').forEach((b) => {
    b.disabled = onSite;
  });
  byId('map-overlays').classList.toggle('is-disabled', onSite);
}

function setOverlay(name) {
  if (!OVERLAYS[name]) return;
  map.setOverlay(name);
  document.querySelectorAll('#map-overlays [data-overlay]').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.overlay === name)));
  prefs.set('overlay', name);
  renderLegend();
}

function renderLegend() {
  const host = byId('map-legend');
  const parts = [];
  if (map.tab === 'site') {
    parts.push(h('div', { class: 'lg-title', text: 'Site plan' }),
      h('div', { class: 'lg-swatches' },
        ...[['bldg', 'Building'], ['pasture', 'Pasture'], ['pond', 'Pond'], ['road', 'Road'], ['path', 'Footpath']]
          .map(([cls, label]) => h('span', { class: 'lg-sw' }, h('i', { class: `sw sw-${cls}` }), label))));
  } else {
    const ov = OVERLAYS[map.overlay];
    if (map.overlay === 'kind') {
      parts.push(h('div', { class: 'lg-title', text: ov.title }),
        h('div', { class: 'lg-swatches' }, ...KIND_GROUPS.map((g) => h('span', { class: 'lg-sw' }, h('i', { class: 'sw', style: { background: g.color } }), g.label))));
    } else {
      const [lo, hi] = ov.ramp.domain;
      const ticks = ov.ticks.map((t) => h('span', { class: 'lg-tick', style: { left: `${((t - lo) / (hi - lo)) * 100}%` }, text: fmtInt(t) }));
      parts.push(h('div', { class: 'lg-title' }, ov.title, h('span', { class: 'lg-unit', text: ov.unit })),
        h('div', { class: 'lg-ramp', style: { background: ov.ramp.gradient(16) } }),
        h('div', { class: 'lg-ticks' }, ...ticks),
        ov.note ? h('div', { class: 'lg-note', text: ov.note }) : null);
    }
  }
  parts.push(h('div', { class: 'lg-people' },
    ...Object.values(ROLE_GROUPS).map((g) => h('span', { class: 'lg-sw' }, h('i', { class: `shape shape-${g.shape}`, style: { color: g.color } }), g.label)),
    h('span', { class: 'lg-sw' }, h('i', { class: 'lg-robot' }), 'Robots'),
    map.tab !== 'site' ? h('span', { class: 'lg-sw' }, h('i', { class: 'lg-ghost' }), 'Robot on other floor') : null));
  host.replaceChildren(...parts.filter(Boolean));
}

/** Floor title + live floor statistics computed from the room sensors. */
function renderHud() {
  const st = ctx.state || {};
  const title = byId('map-title');
  const sub = byId('map-sub');
  const chips = byId('map-chips');
  const items = [];
  if (map.tab === 'site') {
    setText(title, 'Site');
    const geo = (ctx.campus && ctx.campus.geo) || {};
    setText(sub, `ALIA-Areal Weiherhammer · ${fmt(geo.lat, 3)}° N, ${fmt(geo.lon, 3)}° E`);
    const w = st.weather || {};
    const outdoorsPeople = [...map.people.values()].filter((m) => m.visible).length;
    const outdoorRobots = (Array.isArray(st.robots) ? st.robots : []).filter((r) => r && r.outdoor).length;
    const sheep = st.animals && Array.isArray(st.animals.sheep) ? st.animals.sheep.length : 0;
    items.push(['thermo', `${fmt(w.temp_c, 1)} °C outside`], ['wind', `${fmt(w.wind_ms, 1)} m/s`],
      ['users', `${outdoorsPeople} people outdoors`], ['robot', `${outdoorRobots} rover${outdoorRobots === 1 ? '' : 's'} outside`],
      ['sheep', `${sheep} sheep`]);
  } else {
    const f = FLOORS[map.tab];
    setText(title, f.short);
    setText(sub, `${f.en} · ${f.de}`);
    const fi = map.fieldIndex || {};
    let n = 0;
    let tSum = 0;
    let co2Max = null;
    let occupied = 0;
    let windows = 0;
    let lights = 0;
    let roomsOnFloor = 0;
    for (const r of ctx.rooms.values()) {
      if (r.floor !== map.tab) continue;
      roomsOnFloor++;
      const row = st.rooms ? st.rooms[r.id] : null;
      if (!Array.isArray(row)) continue;
      if (isNum(row[fi.temp_c]) && r.kind !== 'stairs') {
        tSum += row[fi.temp_c];
        n++;
      }
      if (isNum(row[fi.co2_ppm]) && row[fi.occupancy] > 0.5) co2Max = Math.max(co2Max || 0, row[fi.co2_ppm]);
      if (row[fi.occupancy] > 0.5) occupied++;
      if (row[fi.window_open] > 0) windows++;
      if (row[fi.light] > 0.5) lights++;
    }
    items.push(['thermo', n ? `Ø ${fmt(tSum / n, 1)} °C` : 'Ø –'],
      ['co2', co2Max !== null ? `max ${fmtInt(co2Max)} ppm` : 'CO₂ –'],
      ['users', `${occupied}/${roomsOnFloor} rooms occupied`],
      ['window', `${windows} window${windows === 1 ? '' : 's'} open`],
      ['bulb', `${lights} room${lights === 1 ? '' : 's'} lit`]);
  }
  const b = st.building || {};
  if (isNum(b.sensors)) items.push(['sensor', `${fmtInt(b.sensors)} sensors live`]);
  const sig = items.map((i) => i[1]).join('|');
  if (sig !== chips._sig) {
    chips._sig = sig;
    chips.replaceChildren(...items.map(([ic, text]) => h('span', { class: 'hud-chip' }, icon(ic), text)));
  }
}

/** Robot count and alarm marker on each floor tab. */
function renderTabBadges() {
  const st = ctx.state || {};
  const robots = Array.isArray(st.robots) ? st.robots : [];
  const alarm = st.alarm;
  const alarmFloor = alarm && isNum(alarm.floor) ? alarm.floor : alarm && alarm.room && ctx.rooms.get(alarm.room) ? ctx.rooms.get(alarm.room).floor : null;
  document.querySelectorAll('#map-tabs [data-tab]').forEach((btn) => {
    const tab = btn.dataset.tab;
    const count = tab === 'site' ? robots.filter((r) => r && r.outdoor).length
      : robots.filter((r) => r && !r.outdoor && r.floor === Number(tab) && r.state !== 'riding').length;
    const badge = btn.querySelector('.tab-count');
    setText(badge, count ? String(count) : '');
    setHidden(badge, !count);
    const hasAlarm = tab !== 'site' && alarmFloor === Number(tab);
    setAttr(btn, 'title', `${count} robot${count === 1 ? '' : 's'}${hasAlarm ? ' · ALARM on this floor' : ''}`);
    btn.classList.toggle('has-alarm', hasAlarm);
  });
}

function renderTrackPill() {
  const pill = byId('track-pill');
  const name = map && map.trackName;
  pill.hidden = !name;
  if (name) setText(byId('track-name'), name);
}

/* ------------------------------------------------------------------ selection + drawer */

/** Put the drawer over the map (wide screens) or over the side column (narrow screens). */
function placeDrawer() {
  const side = drawerOverSide.matches;
  const host = side ? byId('workspace') : byId('map-stage');
  if (drawer.root.parentElement !== host) host.append(drawer.root);
  drawer.root.classList.toggle('drawer-side', side);
  map.invalidateFree();
}

/** Width the open drawer covers on the map (0 when closed or when it sits over the side column). */
function drawerReserve() {
  if (!drawer || !drawer.isOpen() || drawerOverSide.matches) return 0;
  return drawer.root.offsetWidth + 24;
}

function clearSelection() {
  map.select(null);
  cards.fleet.setSelected(null);
  map.invalidateFree();
}

function selectRobot(name, { focus = false } = {}) {
  const r = (ctx.state && Array.isArray(ctx.state.robots) ? ctx.state.robots : []).find((x) => x && x.name === name);
  const dot = h('i', { class: 'dot dot-lg', style: { background: r ? robotColor(r) : '#4fc3f7' } });
  // open first: replacing an open drawer runs the previous onClose, which clears the old selection
  drawer.open({
    key: `robot:${name}`,
    title: name,
    subtitle: robotKind(r).long,
    badge: h('span', { class: 'd-badge-row' }, dot, robotBadge(r)),
    mount: (body) => mountRobot(body, name, ctx),
    onClose: () => {
      if (map.trackName === name) map.trackName = null;
      renderTrackPill();
      clearSelection();
    },
  });
  map.select({ type: 'robot', id: name });
  cards.fleet.setSelected(name);
  drawer.update(ctx.state || {});
  map.invalidateFree();
  // keep the selected robot out from under the drawer
  if (focus) map.focusRobot(name, false);
  else {
    const m = map.robots.get(name);
    if (m && m.visible && !m.ghost) map.ensureVisible(m.tx, m.ty);
  }
}

function selectRoom(id, { focus = false } = {}) {
  const room = ctx.rooms.get(id);
  if (!room) return;
  drawer.open({
    key: `room:${id}`,
    title: room.name_en || id,
    subtitle: `${room.name_de || ''}${room.name_de ? ' · ' : ''}${roomNumber(id)} · ${floorShort(room.floor)}`,
    badge: roomBadge(room, ctx),
    mount: (body) => mountRoom(body, room, ctx),
    onClose: clearSelection,
  });
  map.select({ type: 'room', id });
  cards.fleet.setSelected(null);
  drawer.update(ctx.state || {});
  map.invalidateFree();
  // keep the selected room out from under the drawer
  if (focus) map.focusRoom(id);
  else if (room.floor === map.tab && Array.isArray(room.centroid)) map.ensureVisible(room.centroid[0], room.centroid[1]);
}

/* ------------------------------------------------------------------ connection: frozen data */

let lastStateAt = 0;
let freezeTimer = null;

function campusTimeOf(st) {
  const local = st && st.clock && st.clock.local;
  const m = typeof local === 'string' ? /T(\d{2}:\d{2}(?::\d{2})?)/.exec(local) : null;
  return m ? m[1] : null;
}

/**
 * While the twin is unreachable the workspace is dimmed and every decorative animation is paused
 * (body.is-frozen in styles.css), and a banner says since when the data is frozen.
 */
function setFrozen(on, status) {
  document.body.classList.toggle('is-frozen', on);
  if (on) offline.show(status, campusTimeOf(ctx.state), lastStateAt || null);
  else offline.hide();
}

/** Live / polling: normal. Offline / stale: frozen at once. Reconnecting: frozen after 2.5 s. */
function onStatus(status) {
  header.setStatus(status);
  clearTimeout(freezeTimer);
  if (status === 'offline' || status === 'stale') setFrozen(true, status);
  else if (status === 'reconnecting') freezeTimer = setTimeout(() => setFrozen(true, 'offline'), 2500);
  else if (status === 'live' || status === 'polling') setFrozen(false);
}

/* ------------------------------------------------------------------ rendering */

let frameRequested = false;

function render() {
  frameRequested = false;
  const st = ctx.state;
  if (!st) return;
  guard('header', () => header.update(st));
  guard('alarm', () => banner.update(st, header.campusNow()));
  guard('map', () => map.update(st));
  guard('hud', () => renderHud());
  guard('tabs', () => renderTabBadges());
  guard('weather', () => cards.weather.update(st));
  guard('energy', () => cards.energy.update(st));
  guard('fleet', () => cards.fleet.update(st));
  guard('tasks', () => cards.tasks.update(st));
  guard('log', () => cards.log.update(st));
  guard('dock', () => dock.update(st));
  guard('drawer', () => drawer.update(st));
  guard('attention', () => header.setAttention(cards.tasks.pending, cards.log.unread));
  if (document.body.classList.contains('is-booting')) {
    document.body.classList.remove('is-booting');
    // the HUD column now has its real size: fit the plan around it (unless the user moved already)
    requestAnimationFrame(() => {
      map.invalidateFree();
      map.autoFit();
    });
  }
}

function schedule() {
  if (frameRequested) return;
  frameRequested = true;
  requestAnimationFrame(render);
}

/* ------------------------------------------------------------------ boot */

async function boot() {
  hydrateIcons();
  header = new Header(ctx);
  offline = new OfflineBanner();
  header.setStatus('connecting');
  link.on('status', (status) => onStatus(status));

  const campus = await link.loadCampus();
  ctx.campus = campus;
  for (const r of Array.isArray(campus.rooms) ? campus.rooms : []) if (r && r.id) ctx.rooms.set(r.id, r);
  for (const w of Array.isArray(campus.wings) ? campus.wings : []) if (w && w.id) ctx.wings.set(w.id, w);

  const stage = byId('map-stage');
  ctx.hud = { scaleBar: byId('scale-bar'), scaleLabel: byId('scale-label'), left: [byId('hud-left'), byId('hud-bottom')] };
  map = new CampusMap(stage, ctx);
  ctx.map = map;
  map.drawerReserve = drawerReserve;
  map.setCampus(campus);
  drawer = new Drawer(byId('drawer'));
  drawer.fallbackFocus = stage;
  placeDrawer();
  drawerOverSide.addEventListener('change', placeDrawer);
  banner = new AlarmBanner(ctx);
  dock = new Dock(ctx);
  cards = {
    weather: new WeatherCard(ctx),
    energy: new EnergyCard(ctx),
    fleet: new FleetCard(ctx),
    tasks: new TasksCard(ctx),
    log: new LogCard(ctx),
  };
  cards.log.onUnreadChange = () => header.setAttention(cards.tasks.pending, cards.log.unread);

  // map toolbar
  document.querySelectorAll('#map-tabs [data-tab]').forEach((b) => b.addEventListener('click', () => setTab(b.dataset.tab, { persist: true })));
  byId('map-tabs').addEventListener('keydown', (ev) => {
    if (ev.key !== 'ArrowRight' && ev.key !== 'ArrowLeft') return;
    const tabs = [...document.querySelectorAll('#map-tabs [data-tab]')];
    const i = tabs.findIndex((t) => t.getAttribute('aria-selected') === 'true');
    const next = tabs[(i + (ev.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
    setTab(next.dataset.tab, { persist: true });
    next.focus();
  });
  document.querySelectorAll('#map-overlays [data-overlay]').forEach((b) => b.addEventListener('click', () => setOverlay(b.dataset.overlay)));
  byId('zoom-in').addEventListener('click', () => map.zoomBy(1.4));
  byId('zoom-out').addEventListener('click', () => map.zoomBy(1 / 1.4));
  byId('zoom-fit').addEventListener('click', () => map.fit());
  byId('track-stop').addEventListener('click', () => stopTracking());
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && drawer.isOpen() && !document.querySelector('.popover:not([hidden])')) drawer.close();
  });

  const savedTab = prefs.get('tab', 0);
  setOverlay(prefs.get('overlay', 'kind'));
  setTab(savedTab === 'site' || [0, 1, 2].includes(savedTab) ? savedTab : 0);
  // overlay names collapse to icons when the map card is narrow (re-measured when the overlay changes)
  const refitToolbar = autoDensity(document.querySelector('.map-toolbar'), 3);
  document.querySelectorAll('#map-overlays [data-overlay]').forEach((b) => b.addEventListener('click', refitToolbar));

  link.on('state', (st) => {
    ctx.state = st;
    lastStateAt = performance.now();
    schedule();
  });
  link.on('history', (hst) => guard('history', () => cards.energy.setHistory(hst)));
  link.start();
  // expose for debugging in the browser console (read-only use)
  window.aliaTwin = { ctx, link };
}

boot().catch((err) => {
  console.error('[dashboard] boot failed', err);
  toast('Dashboard failed to start', String(err && err.message ? err.message : err), 'error');
});
