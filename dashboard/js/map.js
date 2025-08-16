/**
 * map.js - the campus map: SVG floor plans (EG, 1.OG, 2.OG) and the outdoor site plan.
 *
 * Coordinates: campus metres, x = east, y = north, origin = centre of the Marktplatz atrium.
 * SVG user units are metres too, with y flipped (svgY = -y); pan/zoom only changes the viewBox.
 *
 * Performance model
 *   - static layers (footprints, rooms, walls, labels, site features) are built once per floor
 *   - per snapshot (~3/s): heat-map fills of the visible floor, doors, elevators, alarm state
 *   - per animation frame: robots and people are interpolated between snapshots, so they glide
 *   - markers keep a constant on-screen size: their transform carries scale(1/k), k = px per metre
 */

import {
  s, h, setText, setAttr, isNum, num, clamp, lerp, fmt, fmtInt, fmtPct, humanize, roomNumber, floorShort,
  FLOORS, FLOOR_HEIGHT, makeRamp, ensureContrast, pointInPoly, angleDelta, ticker, guard, niceStep, robotActivity,
  robotState,
} from './util.js';
import { icon } from './icons.js';
import { Tooltip } from './ui.js';

const PLAN_BG = '#0b1226';
const DEG = 180 / Math.PI;
const EB_W = 80; // elevator badge width (px)
const LABEL_FONT_PX = 10.5; // robot label text
const CHAR_PX = 6.3; // average glyph advance of the robot label font

/* ------------------------------------------------------------------ palettes
   Categorical colours (room use, people roles) were checked with an OKLab colour-vision-deficiency
   validator against the plan surface #0b1226; heat-map ramps are monotone in lightness. */

/**
 * Room-kind groups for the "Rooms" overlay: three muted hues + a mid neutral, close in lightness
 * (OKLab L 0.36-0.49, chroma <= 0.08) so no group dominates the plan and markers stay on top.
 * Worst-case all-pairs distance (OKLab dE x100) on the plan surface: 8.9 normal vision, 8.4 under
 * deuteranopia / protanopia simulation. Room use is never colour-only: legend, tooltip and labels carry it.
 */
export const KIND_GROUPS = [
  { id: 'living', label: 'Living & care rooms', color: '#2c527a', kinds: ['care', 'apartment', 'lab_apartment', 'guest'] },
  { id: 'health', label: 'Care & health', color: '#2a6b6c', kinds: ['nurse', 'pharmacy', 'doctor', 'therapy', 'physio', 'gym'] },
  {
    id: 'community', label: 'Community & learning', color: '#674e2c',
    kinds: ['common', 'cafe', 'library', 'lounge', 'hall', 'foyer', 'seminar', 'meeting', 'quiet', 'hairdresser', 'kiga', 'daycare'],
  },
  { id: 'service', label: 'Service & technical', color: '#3d3e43', kinds: [] }, // everything else
];
const STAIRS_FILL = '#232a40';
const KIND_TO_GROUP = new Map();
KIND_GROUPS.forEach((g) => g.kinds.forEach((k) => KIND_TO_GROUP.set(k, g)));
const groupOf = (kind) => KIND_TO_GROUP.get(kind) || KIND_GROUPS[3];

const KIND_NAMES = {
  care: 'Care room', apartment: 'Apartment', lab_apartment: 'Smart apartment', daycare: 'Day care', kiga: 'Kindergarten',
  seminar: 'Seminar', common: 'Common room', wing_supply: 'Utility room', robot_hub: 'Robot hub', store: 'Store',
  pharmacy: 'Pharmacy', doctor: 'Doctor', cafe: 'Cafe', hairdresser: 'Hairdresser', physio: 'Physiotherapy', stairs: 'Stairs',
  hall: 'Hall', foyer: 'Foyer', kitchen: 'Kitchen', laundry: 'Laundry', nurse: 'Nurse station', office: 'Office',
  supply: 'Supply', staff: 'Staff room', library: 'Library', therapy: 'Therapy', gym: 'Movement room', meeting: 'Meeting',
  guest: 'Guest apartment', lounge: 'Lounge', control: 'Control room', quiet: 'Quiet room', tech: 'Technical',
};
export const kindName = (kind) => KIND_NAMES[kind] || humanize(kind);

/**
 * Heat-map overlays. Ramps are monotone in lightness; temperature diverges around the 22 C set point.
 * `eps` is the change a room's value must make before its fill is repainted (sensor noise would
 * otherwise restart the fill transition of dozens of rooms on every snapshot).
 */
export const OVERLAYS = {
  kind: { label: 'Rooms', icon: 'rooms', title: 'Room use' },
  temp: {
    label: 'Temperature', icon: 'thermo', field: 'temp_c', unit: '°C', digits: 1, title: 'Room temperature', eps: 0.12,
    ramp: makeRamp([[18, '#458fde'], [20, '#325d8c'], [22, '#2c3038'], [24, '#8b492a'], [26, '#e05b4a']]),
    ticks: [18, 20, 22, 24, 26], note: 'set point 22 °C',
  },
  co2: {
    label: 'CO₂', icon: 'co2', field: 'co2_ppm', unit: 'ppm', digits: 0, title: 'CO₂ concentration', eps: 15,
    ramp: makeRamp([[420, '#10352c'], [800, '#176449'], [1000, '#918a21'], [1400, '#d4771a'], [2000, '#db4241']]),
    ticks: [420, 1000, 1400, 2000], note: '1,000 ppm = Pettenkofer limit',
  },
  occ: {
    label: 'Occupancy', icon: 'users', field: 'occupancy', unit: 'pers.', digits: 1, title: 'Presence (persons)', eps: 0.2,
    ramp: makeRamp([[0, '#1f2733'], [1, '#1e4665'], [3, '#23709b'], [6, '#2ea6d2'], [10, '#92dff2']]),
    ticks: [0, 1, 3, 6, 10],
  },
  light: {
    label: 'Light', icon: 'bulb', field: 'lux', unit: 'lx', digits: 0, title: 'Illuminance', eps: 15,
    ramp: makeRamp([[0, '#1c222b'], [100, '#4c3e1f'], [300, '#846726'], [600, '#bf9e3d'], [1200, '#f0df90']]),
    ticks: [0, 300, 600, 1200], note: '500 lx = office work',
  },
};

/** People: role -> group (colour + shape, so colour is never the only cue). */
export const ROLE_GROUPS = {
  resident: { label: 'Residents', color: '#cb7d34', shape: 'circle' },
  staff: { label: 'Staff', color: '#20a89b', shape: 'diamond' },
  visitor: { label: 'Visitors', color: '#966cd7', shape: 'triangle' },
};
export const roleGroup = (role) => (role === 'resident' ? 'resident' : role === 'visitor' ? 'visitor' : 'staff');

export function co2Quality(ppm) {
  if (!isNum(ppm)) return null;
  if (ppm < 800) return { text: 'Good', cls: 'ok' };
  if (ppm < 1000) return { text: 'Fair', cls: 'info' };
  if (ppm < 1400) return { text: 'Ventilate', cls: 'warn' };
  return { text: 'Poor', cls: 'alarm' };
}

/* ------------------------------------------------------------------ small geometry helpers */

const f2 = (v) => (Math.round(v * 100) / 100).toString();
const ptsAttr = (poly) => poly.map(([x, y]) => `${f2(x)},${f2(-y)}`).join(' ');

function polyBounds(polys) {
  let x0 = Infinity; let y0 = Infinity; let x1 = -Infinity; let y1 = -Infinity;
  for (const poly of polys) {
    for (const p of poly || []) {
      if (!Array.isArray(p) || !isNum(p[0]) || !isNum(p[1])) continue;
      x0 = Math.min(x0, p[0]); x1 = Math.max(x1, p[0]);
      y0 = Math.min(y0, p[1]); y1 = Math.max(y1, p[1]);
    }
  }
  return Number.isFinite(x0) ? { x0, y0, x1, y1 } : { x0: -55, y0: -55, x1: 55, y1: 55 };
}

function polyPerimeter(poly) {
  let p = 0;
  for (let i = 0; i < poly.length; i++) {
    const a = poly[i];
    const b = poly[(i + 1) % poly.length];
    p += Math.hypot(b[0] - a[0], b[1] - a[1]);
  }
  return p;
}

/** Split a wall into solid pieces and window pieces using its openings [t0, t1, kind] (metres along a->b). */
function wallPieces(w) {
  const solid = [];
  const windows = [];
  if (!Array.isArray(w.a) || !Array.isArray(w.b)) return { solid, windows };
  const [ax, ay] = w.a;
  const [bx, by] = w.b;
  const L = Math.hypot(bx - ax, by - ay);
  if (!(L > 0.01)) return { solid, windows };
  const ux = (bx - ax) / L;
  const uy = (by - ay) / L;
  const at = (t) => [ax + ux * t, ay + uy * t];
  const cuts = (w.openings || [])
    .filter((o) => Array.isArray(o) && isNum(o[0]) && isNum(o[1]))
    .map((o) => [clamp(o[0], 0, L), clamp(o[1], 0, L), o[2] || 'door'])
    .sort((p, q) => p[0] - q[0]);
  let t = 0;
  for (const [t0, t1, kind] of cuts) {
    if (t0 > t + 0.01) solid.push([at(t), at(t0)]);
    if (kind === 'window') windows.push([at(t0), at(t1)]);
    t = Math.max(t, t1);
  }
  if (t < L - 0.01) solid.push([at(t), at(L)]);
  return { solid, windows };
}

const segPath = (segs) => segs.map(([a, b]) => `M${f2(a[0])} ${f2(-a[1])}L${f2(b[0])} ${f2(-b[1])}`).join('');

/** A short label that fits inside a room ("03", "Kitchen", "Pharmacy"). */
function shortRoomLabel(room) {
  const m = /^W\d+-\d+-(\d+)$/.exec(room.id || '');
  if (m) return m[1];
  let name = String(room.name_en || room.id || '');
  name = name.split(' & ')[0].replace(/^Central /, '').replace(/^Shared /, '');
  if (room.kind === 'stairs') return 'Stairs';
  name = name.charAt(0).toUpperCase() + name.slice(1);
  return name.length > 18 ? `${name.slice(0, 16)}…` : name;
}

/** Nested <svg> icon usable inside the map SVG. */
function svgIcon(name, size, x, y) {
  const node = icon(name);
  node.setAttribute('width', size);
  node.setAttribute('height', size);
  node.setAttribute('x', x);
  node.setAttribute('y', y);
  return node;
}

/* ------------------------------------------------------------------ the map */

export class CampusMap {
  /**
   * @param {HTMLElement} stage  .map-stage (positioned container holding the <svg>)
   * @param {object} ctx         shared app context (selection callbacks, command sender)
   */
  constructor(stage, ctx) {
    this.stage = stage;
    this.ctx = ctx;
    this.svg = stage.querySelector('svg');
    this.tooltip = new Tooltip(stage);
    this.tab = 0; // 'site' | 0 | 1 | 2
    this.overlay = 'kind';
    this.views = { floor: null, site: null };
    this.k = 8;
    this.cx = 0;
    this.cy = 0;
    this.width = 0;
    this.height = 0;
    this.state = null;
    this.interval = 330; // measured time between snapshots (ms)
    this.lastSnapshotAt = 0;
    this.robots = new Map(); // name -> marker
    this.people = new Map(); // id -> marker
    this.sheep = [];
    this.doors = new Map(); // id -> {g, leafA, leafB, w, floor}
    this.elevators = new Map(); // id -> {badge, cabins: Map(floor -> rect), ...}
    this.floorLayers = new Map();
    this.roomEls = new Map(); // floor -> Map(id -> polygon)
    this.roomLabels = new Map(); // floor -> [{text, inner, chars}]
    this.wallPaths = []; // {el, thick, minPx}
    this.pins = []; // constant-size static markers {el, x, y, rot}
    this.selection = null; // {type: 'robot'|'room', id}
    this.hover = null; // {type, id}
    this.tipSuppressed = null; // {type, id}: just clicked, its tooltip stays hidden until the pointer moves on
    this.trackName = null;
    this.pendingTab = null; // tab requested by the follow mode, applied after the current frame
    this.alarmRoom = null;
    this.anim = null;
    this.drawerReserve = () => 0; // px on the right covered by the detail drawer (set by app.js)
  }

  /* -------------------------------------------------------------- build (once) */

  setCampus(campus) {
    this.campus = campus || {};
    const c = this.campus;
    this.fieldIndex = {};
    (Array.isArray(c.room_fields) ? c.room_fields : ['temp_c', 'rh', 'co2_ppm', 'occupancy', 'lux', 'window_open',
      'blinds', 'light', 'heating_w', 'smoke']).forEach((f, i) => { this.fieldIndex[f] = i; });
    this.rooms = new Map((c.rooms || []).filter((r) => r && r.id).map((r) => [r.id, r]));
    this.wings = new Map((c.wings || []).filter((w) => w && w.id).map((w) => [w.id, w]));
    // floor-0 footprints decide whether a ground-floor person is indoors or outdoors
    const hubOct = (c.hub && Array.isArray(c.hub.octagon)) ? c.hub.octagon : [];
    this.groundPolys = [hubOct];
    for (const w of this.wings.values()) {
      const fp = w.footprints && w.footprints['0'];
      if (Array.isArray(fp)) this.groundPolys.push(fp);
    }
    const allPolys = [hubOct];
    for (const w of this.wings.values()) Object.values(w.footprints || {}).forEach((p) => allPolys.push(p));
    this.buildingBounds = polyBounds(allPolys);
    const site = c.outdoor && Array.isArray(c.outdoor.site) ? c.outdoor.site : null;
    this.siteBounds = site ? polyBounds([site]) : { x0: -200, y0: -200, x1: 200, y1: 170 };

    this.buildSvg();
    this.bindInteraction();
    this.observeSize();
    ticker.add((now) => this.frame(now));
  }

  buildSvg() {
    const svg = this.svg;
    svg.replaceChildren();
    svg.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
    const defs = s('defs');
    // 5 m minor / 25 m major grid that pans and zooms with the plan
    this.gridMinor = s('path', { d: 'M5 0H0V5', class: 'grid-minor' });
    this.gridMajor = s('path', { d: 'M25 0H0V25', class: 'grid-major' });
    defs.append(
      s('pattern', { id: 'grid5', width: 5, height: 5, patternUnits: 'userSpaceOnUse' }, this.gridMinor),
      s('pattern', { id: 'grid25', width: 25, height: 25, patternUnits: 'userSpaceOnUse' }, this.gridMajor),
      s('pattern', { id: 'roofHatch', width: 1.6, height: 1.6, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' },
        s('line', { x1: 0, y1: 0, x2: 0, y2: 1.6, class: 'roof-hatch' })),
      s('radialGradient', { id: 'plazaGrad', cx: '50%', cy: '50%', r: '50%' },
        s('stop', { offset: '0%', 'stop-color': '#24315c' }), s('stop', { offset: '100%', 'stop-color': '#18223f' })),
      s('radialGradient', { id: 'voidGrad', cx: '50%', cy: '50%', r: '50%' },
        s('stop', { offset: '0%', 'stop-color': '#060a16' }), s('stop', { offset: '100%', 'stop-color': '#0b1430' })),
    );
    svg.append(defs);
    this.gridRect = s('rect', { x: -1000, y: -1000, width: 2000, height: 2000, fill: 'url(#grid5)', class: 'grid-rect' });
    this.gridRectMajor = s('rect', { x: -1000, y: -1000, width: 2000, height: 2000, fill: 'url(#grid25)', class: 'grid-rect' });
    svg.append(this.gridRect, this.gridRectMajor);

    this.siteLayer = this.buildSite();
    svg.append(this.siteLayer);
    for (const f of FLOORS) {
      const layer = this.buildFloor(f.index);
      this.floorLayers.set(f.index, layer);
      svg.append(layer);
    }
    // dynamic layers, shared by all tabs. Robots on another floor ("ghosts") live in their own layer
    // under people and current-floor robots, so they can never cover a robot of this floor or take its clicks.
    this.alarmLayer = s('g', { class: 'lyr-alarm' });
    this.elevBadgeLayer = s('g', { class: 'lyr-elev-badges' });
    this.sheepLayer = s('g', { class: 'lyr-sheep' });
    this.ghostLayer = s('g', { class: 'lyr-robots-ghost' });
    this.peopleLayer = s('g', { class: 'lyr-people' });
    this.robotLayer = s('g', { class: 'lyr-robots' });
    this.selRing = s('g', { class: 'sel-ring', visibility: 'hidden' },
      s('circle', { r: 17, class: 'sel-ring-a' }), s('circle', { r: 17, class: 'sel-ring-b' }));
    // elevator badges sit above people (their text stays legible) and below this floor's robots
    svg.append(this.alarmLayer, this.ghostLayer, this.sheepLayer, this.peopleLayer, this.elevBadgeLayer, this.selRing, this.robotLayer);
    this.buildElevatorBadges();
    this.alarmBeacon = s('g', { class: 'alarm-beacon', visibility: 'hidden' },
      s('circle', { r: 11, class: 'beacon-wave' }), s('circle', { r: 11, class: 'beacon-wave beacon-wave-2' }),
      s('circle', { r: 6, class: 'beacon-core' }));
    this.alarmLayer.append(this.alarmBeacon);
  }

  /* ------------------------------ floor plans */

  buildFloor(f) {
    const c = this.campus;
    const key = String(f);
    const layer = s('g', { class: 'floor-layer', 'data-floor': key });
    const roofs = s('g', { class: 'lyr-roof' });
    const foot = s('g', { class: 'lyr-foot' });
    const atrium = s('g', { class: 'lyr-atrium' });
    const corr = s('g', { class: 'lyr-corr' });
    const rooms = s('g', { class: 'lyr-rooms' });
    const walls = s('g', { class: 'lyr-walls' });
    const fixed = s('g', { class: 'lyr-fixed' });
    const doors = s('g', { class: 'lyr-doors' });
    const labels = s('g', { class: 'lyr-labels room-labels' });
    const wingLabels = s('g', { class: 'lyr-wing-labels' });

    // footprints of this floor; roofs (green roof + PV) of wings that end below this floor
    const hub = c.hub || {};
    if (Array.isArray(hub.octagon)) foot.append(s('polygon', { class: 'footprint', points: ptsAttr(hub.octagon) }));
    for (const w of this.wings.values()) {
      const fps = w.footprints || {};
      if (Array.isArray(fps[key])) {
        foot.append(s('polygon', { class: 'footprint', points: ptsAttr(fps[key]) }));
      } else if (f > 0) {
        const lower = [f - 1, f - 2].map(String).find((k) => Array.isArray(fps[k]));
        if (lower) {
          roofs.append(s('polygon', { class: 'roof', points: ptsAttr(fps[lower]) }));
          const tip = this.wingTip(w, lower, 0.55);
          if (tip) {
            const pin = s('g', { class: 'roof-label' }, s('text', { x: 0, y: 4, 'text-anchor': 'middle', text: 'Green roof · PV' }));
            roofs.append(pin);
            this.pins.push({ el: pin, x: tip[0], y: tip[1], floor: f });
          }
        }
      }
    }

    // atrium: Marktplatz floor on EG, gallery ring + open void above
    const voidR = num(hub.void_r, 10);
    const galleryR = num(hub.gallery_r, 13);
    if (f === 0) {
      atrium.append(s('circle', { class: 'plaza', r: galleryR, cx: 0, cy: 0 }),
        s('circle', { class: 'plaza-ring', r: voidR, cx: 0, cy: 0 }));
      const lbl = s('g', { class: 'plaza-label' }, s('text', { x: 0, y: -2, 'text-anchor': 'middle', text: 'MARKTPLATZ' }),
        s('text', { x: 0, y: 11, 'text-anchor': 'middle', class: 'sub', text: 'atrium' }));
      atrium.append(lbl);
      this.pins.push({ el: lbl, x: 0, y: 2.2, floor: f });
    } else {
      atrium.append(s('circle', { class: 'gallery', r: galleryR, cx: 0, cy: 0 }),
        s('circle', { class: 'void', r: voidR, cx: 0, cy: 0 }));
      const lbl = s('g', { class: 'plaza-label void-label' }, s('text', { x: 0, y: 4, 'text-anchor': 'middle', text: 'open atrium' }));
      atrium.append(lbl);
      this.pins.push({ el: lbl, x: 0, y: 2.2, floor: f });
    }

    for (const cr of c.corridors || []) {
      if (cr && cr.floor === f && Array.isArray(cr.poly)) corr.append(s('polygon', { class: 'corridor', points: ptsAttr(cr.poly) }));
    }

    const roomMap = new Map();
    const labelList = [];
    for (const r of this.rooms.values()) {
      if (r.floor !== f || !Array.isArray(r.poly) || r.poly.length < 3) continue;
      const poly = s('polygon', {
        class: `room kind-${r.kind}`, points: ptsAttr(r.poly), 'data-hit': 'room', 'data-id': r.id,
      });
      // start with the room-use colour: the fill transition then only animates real changes (overlay
      // switches, heat-map values), never a fade-in from the SVG default black on load
      poly._fill = r.kind === 'stairs' ? STAIRS_FILL : groupOf(r.kind).color;
      poly.style.fill = poly._fill;
      rooms.append(poly);
      roomMap.set(r.id, poly);
      const [lx, ly] = Array.isArray(r.centroid) ? r.centroid : r.poly[0];
      const text = shortRoomLabel(r);
      const t = s('text', { x: f2(lx), y: f2(-ly), class: 'room-label', 'text-anchor': 'middle', 'dominant-baseline': 'central', text });
      labels.append(t);
      const area = num(r.area, 10);
      labelList.push({ el: t, inner: (1.6 * area) / Math.max(1, polyPerimeter(r.poly)), chars: text.length });
    }
    this.roomEls.set(f, roomMap);
    this.roomLabels.set(f, labelList);

    // walls, grouped by kind and thickness into a handful of paths
    const groups = new Map();
    const windows = [];
    for (const w of c.walls || []) {
      if (!w || w.floor !== f) continue;
      const { solid, windows: win } = wallPieces(w);
      const kind = ['ext', 'int', 'glass', 'rail'].includes(w.kind) ? w.kind : 'int';
      const thick = num(w.thick, kind === 'ext' ? 0.36 : 0.14);
      const gk = `${kind}|${thick}`;
      if (!groups.has(gk)) groups.set(gk, { kind, thick, segs: [] });
      groups.get(gk).segs.push(...solid);
      windows.push(...win);
    }
    const order = ['rail', 'glass', 'int', 'ext'];
    [...groups.values()].sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind)).forEach((g) => {
      if (!g.segs.length) return;
      const el = s('path', { class: `wall wall-${g.kind}`, d: segPath(g.segs) });
      walls.append(el);
      this.wallPaths.push({ el, floor: f, thick: g.thick, minPx: g.kind === 'ext' ? 1.6 : g.kind === 'int' ? 0.9 : 0.8 });
    });
    if (windows.length) {
      const el = s('path', { class: 'wall-window', d: segPath(windows) });
      walls.append(el);
      this.wallPaths.push({ el, floor: f, thick: 0.2, minPx: 1.1 });
    }

    // elevator shafts with a cabin indicator for this floor
    for (const e of c.elevators || []) {
      if (!e || !isNum(e.x) || !isNum(e.y)) continue;
      const rot = -num(e.angle, 0) * DEG;
      const cabin = s('rect', { class: 'elev-cabin', x: -0.78, y: -0.72, width: 1.56, height: 1.44, rx: 0.18 });
      const doorLine = s('line', { class: 'elev-door', x1: 1.0, y1: -0.62, x2: 1.0, y2: 0.62 });
      const g = s('g', { class: 'elev-shaft', transform: `translate(${f2(e.x)},${f2(-e.y)}) rotate(${f2(rot)})`, 'data-hit': 'elevator', 'data-id': e.id },
        s('rect', { class: 'elev-shaft-box', x: -1.0, y: -0.95, width: 2.0, height: 1.9, rx: 0.22 }), cabin, doorLine);
      fixed.append(g);
      const rec = this.elevators.get(e.id) || { def: e, cabins: new Map() };
      rec.cabins.set(f, { cabin, doorLine, g });
      this.elevators.set(e.id, rec);
    }
    if (f === 0) {
      // charging docks: one rail around all docks with a slot divider between neighbours
      const docks = (c.docks || []).filter((d) => d && isNum(d.x) && isNum(d.y));
      if (docks.length) {
        const xs = docks.map((d) => d.x);
        const ys = docks.map((d) => d.y);
        const x0 = Math.min(...xs) - 0.45;
        const x1 = Math.max(...xs) + 0.45;
        const y0 = Math.min(...ys) - 0.5;
        const y1 = Math.max(...ys) + 0.5;
        const rail = s('g', { class: 'dock-rail' }, s('rect', { class: 'charge-dock', x: f2(x0), y: f2(-y1), width: f2(x1 - x0), height: f2(y1 - y0), rx: 0.25 }));
        const sorted = [...docks].sort((a, b) => a.y - b.y);
        for (let i = 1; i < sorted.length; i++) {
          const ym = (sorted[i - 1].y + sorted[i].y) / 2;
          rail.append(s('line', { class: 'dock-slot', x1: f2(x0 + 0.12), x2: f2(x1 - 0.12), y1: f2(-ym), y2: f2(-ym) }));
        }
        fixed.append(rail);
      }
    }

    // smart doors (dynamic state, static geometry)
    for (const d of c.smart_doors || []) {
      if (!d || d.floor !== f || !isNum(d.x) || !isNum(d.y)) continue;
      const w = num(d.width, 2.0);
      const rot = -num(d.angle, 0) * DEG;
      const leafA = s('line', { class: 'sdoor-leaf', x1: f2(-w / 2), y1: 0, x2: 0, y2: 0 });
      const leafB = s('line', { class: 'sdoor-leaf', x1: f2(w / 2), y1: 0, x2: 0, y2: 0 });
      const g = s('g', { class: 'sdoor', transform: `translate(${f2(d.x)},${f2(-d.y)}) rotate(${f2(rot)})`, 'data-hit': 'door', 'data-id': d.id },
        s('line', { class: 'sdoor-frame', x1: f2(-w / 2 - 0.12), y1: 0, x2: f2(-w / 2), y2: 0 }),
        s('line', { class: 'sdoor-frame', x1: f2(w / 2), y1: 0, x2: f2(w / 2 + 0.12), y2: 0 }),
        leafA, leafB,
        s('rect', { class: 'hit', x: f2(-w / 2 - 0.4), y: -0.9, width: f2(w + 0.8), height: 1.8 }));
      doors.append(g);
      this.doors.set(d.id, { g, leafA, leafB, w, floor: f, def: d, open: -1, cls: '' });
    }

    // wing name labels (constant screen size): beyond the tip for N/S and diagonal wings,
    // above the tip for the east/west wings so they never widen the plan
    this.wingLabelPins = this.wingLabelPins || new Map();
    const pinsOfFloor = [];
    for (const w of this.wings.values()) {
      if (!w.footprints || !Array.isArray(w.footprints[key])) continue;
      const a = num(w.angle, 0) / DEG;
      const cos = Math.cos(a);
      const sin = Math.sin(a);
      const horizontal = Math.abs(sin) < 0.35;
      const halfWidth = num(w.width, 12.6) / 2;
      let tip;
      let anchor;
      let dy;
      if (horizontal) {
        const p = this.wingTip(w, key, 1.0, -halfWidth);
        tip = p ? [p[0], p[1] + halfWidth + 1.2] : null;
        anchor = 'middle';
        dy = -18;
      } else {
        tip = this.wingTip(w, key, 1.0, 3.2);
        anchor = cos > 0.35 ? 'start' : cos < -0.35 ? 'end' : 'middle';
        dy = sin > 0 ? -18 : 10;
      }
      if (!tip) continue;
      const num_ = isNum(w.number) ? w.number : w.id;
      const g = s('g', { class: 'wing-label' },
        s('text', { x: 0, y: dy, 'text-anchor': anchor, class: 'wl-num', text: `WING ${num_}` }),
        s('text', { x: 0, y: dy + 14, 'text-anchor': anchor, class: 'wl-name', text: w.name_en || w.id }));
      g.append(s('title', { text: `${w.name_en || ''} · ${w.name_de || ''}` }));
      wingLabels.append(g);
      const pin = { el: g, x: tip[0], y: tip[1], floor: f };
      this.pins.push(pin);
      pinsOfFloor.push(pin);
    }
    this.wingLabelPins.set(f, pinsOfFloor);

    layer.append(roofs, foot, atrium, corr, rooms, walls, fixed, doors, labels, wingLabels);
    return layer;
  }

  /** Point on a wing's axis at `frac` of its length (1 = tip) plus `extra` metres. */
  wingTip(w, floorKey, frac = 1, extra = 0) {
    const fp = w.footprints && w.footprints[floorKey];
    if (!Array.isArray(fp) || !fp.length) return null;
    const a = num(w.angle, 0) / DEG;
    const ux = Math.cos(a);
    const uy = Math.sin(a);
    let rMax = 0;
    let rMin = Infinity;
    for (const [x, y] of fp) {
      const r = x * ux + y * uy;
      rMax = Math.max(rMax, r);
      rMin = Math.min(rMin, r);
    }
    const r = rMin + (rMax - rMin) * frac + extra;
    return [ux * r, uy * r];
  }

  /* ------------------------------ site plan */

  buildSite() {
    const o = (this.campus && this.campus.outdoor) || {};
    const layer = s('g', { class: 'site-layer' });
    const gr = o.ground || { xmin: -200, xmax: 200, ymin: -200, ymax: 170 };
    if ([gr.xmin, gr.xmax, gr.ymin, gr.ymax].every(isNum)) {
      layer.append(s('rect', { class: 'ground', x: gr.xmin, y: -gr.ymax, width: gr.xmax - gr.xmin, height: gr.ymax - gr.ymin, rx: 6 }));
    }
    if (Array.isArray(o.pasture)) layer.append(s('polygon', { class: 'pasture', points: ptsAttr(o.pasture) }));
    for (const rd of o.roads || []) {
      if (!rd || !Array.isArray(rd.pts) || rd.pts.length < 2) continue;
      const pts = ptsAttr(rd.pts);
      const width = num(rd.width, 6);
      layer.append(s('polyline', { class: 'road', points: pts, 'stroke-width': width }),
        s('polyline', { class: 'road-mark', points: pts }));
      const [a, b] = [rd.pts[0], rd.pts[rd.pts.length - 1]];
      let ang = Math.atan2(-(b[1] - a[1]), b[0] - a[0]) * DEG;
      if (ang > 90) ang -= 180;
      if (ang < -90) ang += 180;
      // put the name near the site so it is on screen at the default zoom
      const t = this.closestOnSegment(a, b, [0, -40]);
      const g = s('g', { class: 'road-label' }, s('text', { x: 0, y: -0.5, 'text-anchor': 'middle', text: rd.name || '' }));
      layer.append(g);
      this.pins.push({ el: g, x: t[0], y: t[1], rot: ang, floor: 'site' });
    }
    if (Array.isArray(o.site)) layer.append(s('polygon', { class: 'site-boundary', points: ptsAttr(o.site) }));
    for (const pts of Object.values(o.paths || {})) {
      if (Array.isArray(pts) && pts.length > 1) layer.append(s('polyline', { class: 'path', points: ptsAttr(pts) }));
    }
    const pd = o.pond;
    if (pd && [pd.cx, pd.cy, pd.rx, pd.ry].every(isNum)) {
      this.pondEl = s('ellipse', {
        class: 'pond', cx: pd.cx, cy: -pd.cy, rx: pd.rx, ry: pd.ry,
        transform: `rotate(${f2(-num(pd.angle, 0) * DEG)} ${pd.cx} ${-pd.cy})`,
      });
      this.pond = pd;
      layer.append(this.pondEl);
      this.areaLabel(layer, 'Pond', pd.cx, pd.cy);
    }
    const circ = (key, cls, label) => {
      const v = o[key];
      if (!v || ![v.cx, v.cy, v.r].every(isNum)) return;
      layer.append(s('circle', { class: cls, cx: v.cx, cy: -v.cy, r: v.r }));
      this.areaLabel(layer, label, v.cx, v.cy);
    };
    circ('sensory_garden', 'garden', 'Sensory garden');
    circ('playground', 'playground', 'Playground');
    const rect = (v, w, d, ang, cls) => s('rect', {
      class: cls, x: f2(v.x - w / 2), y: f2(-v.y - d / 2), width: w, height: d,
      transform: `rotate(${f2(-ang * DEG)} ${f2(v.x)} ${f2(-v.y)})`,
    });
    const pk = o.parking;
    if (pk && [pk.cx, pk.cy, pk.w, pk.h].every(isNum)) {
      const ang = num(pk.angle, 0);
      layer.append(rect({ x: pk.cx, y: pk.cy }, pk.w, pk.h, ang, 'parking'));
      // parking bays: lines across the lot every 2.6 m
      const ux = Math.cos(ang); const uy = Math.sin(ang);
      const vx = -uy; const vy = ux;
      const segs = [];
      for (let t = -pk.w / 2 + 2.6; t < pk.w / 2 - 0.5; t += 2.6) {
        for (const side of [-1, 1]) {
          const x0 = pk.cx + ux * t + vx * side * (pk.h / 2);
          const y0 = pk.cy + uy * t + vy * side * (pk.h / 2);
          const x1 = pk.cx + ux * t + vx * side * (pk.h / 2 - 5);
          const y1 = pk.cy + uy * t + vy * side * (pk.h / 2 - 5);
          segs.push([[x0, y0], [x1, y1]]);
        }
      }
      layer.append(s('path', { class: 'parking-bay', d: segPath(segs) }));
      this.areaLabel(layer, 'Parking', pk.cx, pk.cy);
    }
    const sm = o.supermarket;
    if (sm && [sm.x, sm.y, sm.w, sm.d].every(isNum)) {
      layer.append(rect(sm, sm.w, sm.d, num(sm.yaw, 0), 'supermarket'));
      this.areaLabel(layer, 'Supermarket', sm.x, sm.y);
    }
    const sh = o.shelter;
    if (sh && isNum(sh.x) && isNum(sh.y)) layer.append(rect(sh, 7, 4.5, num(sh.yaw, 0), 'shelter'));

    // the building: ground-floor footprints and the glass atrium roof
    const hub = this.campus.hub || {};
    const bldg = s('g', { class: 'site-building' });
    for (const w of this.wings.values()) {
      const fps = w.footprints || {};
      const top = ['2', '1', '0'].find((k) => Array.isArray(fps[k]));
      if (Array.isArray(fps['0'])) bldg.append(s('polygon', { class: 'bldg', points: ptsAttr(fps['0']) }));
      if (top && top !== '0') bldg.append(s('polygon', { class: 'bldg-upper', points: ptsAttr(fps[top]) }));
    }
    if (Array.isArray(hub.octagon)) bldg.append(s('polygon', { class: 'bldg bldg-hub', points: ptsAttr(hub.octagon) }));
    bldg.append(s('circle', { class: 'bldg-atrium', r: num(hub.gallery_r, 13), cx: 0, cy: 0 }));
    layer.append(bldg);
    this.areaLabel(layer, 'ALIA building', 0, 0, 'area-label strong');

    // point features
    const pin = (key, ic, label, cls = '') => {
      const v = o[key];
      if (!v || !isNum(v.x) || !isNum(v.y)) return null;
      const text = s('text', { x: 14, y: 4, text: label });
      const g = s('g', { class: `site-pin ${cls}`, 'data-hit': 'feature', 'data-id': key },
        s('circle', { r: 10, class: 'pin-bg' }), svgIcon(ic, 13, -6.5, -6.5), text);
      layer.append(g);
      this.pins.push({ el: g, x: v.x, y: v.y, floor: 'site' });
      return { g, text };
    };
    pin('parcel_station', 'box', 'Parcel station');
    pin('bus_stop', 'bus', 'Bus stop');
    this.weatherPin = pin('weather_station', 'station', 'Weather station');
    this.assemblyPin = pin('assembly_point', 'flag', 'Assembly point', 'assembly');
    this.shelterPin = pin('shelter', 'sheep', 'Sheep shelter');
    if (Array.isArray(o.pasture) && o.pasture.length) {
      const [px, py] = o.pasture.reduce((acc, p) => [acc[0] + p[0] / o.pasture.length, acc[1] + p[1] / o.pasture.length], [0, 0]);
      this.areaLabel(layer, 'Sheep pasture', px, py + 4);
    }
    return layer;
  }

  closestOnSegment(a, b, p) {
    const dx = b[0] - a[0];
    const dy = b[1] - a[1];
    const t = clamp(((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy || 1), 0.05, 0.95);
    return [a[0] + dx * t, a[1] + dy * t];
  }

  areaLabel(layer, text, x, y, cls = 'area-label') {
    const g = s('g', { class: cls }, s('text', { x: 0, y: 4, 'text-anchor': 'middle', text }));
    layer.append(g);
    this.pins.push({ el: g, x, y, floor: 'site' });
  }

  /**
   * Cabin display next to each shaft: [ E1 | EG ▲ [door] ]. Every part has its own slot (the floor
   * text is left-aligned in a slot wide enough for "EG", the arrow and the door glyph follow), so
   * nothing overlaps. Sits outward of the shaft, away from the atrium centre.
   */
  buildElevatorBadges() {
    for (const [id, rec] of this.elevators) {
      const e = rec.def;
      const r = Math.hypot(e.x, e.y) || 1;
      // layout in px, centred on the anchor; the badge is EB_W x 20
      const floorText = s('text', { x: -13, y: 4.2, class: 'eb-floor', 'text-anchor': 'start', text: '–' });
      const arrow = s('path', { class: 'eb-arrow', d: 'M0 0' });
      // door glyph: two leaves in a frame that slide apart when the cabin doors are open
      const leafL = s('rect', { x: 22, y: -5, width: 5, height: 10, class: 'eb-leaf' });
      const leafR = s('rect', { x: 27, y: -5, width: 5, height: 10, class: 'eb-leaf' });
      const inner = s('g', {},
        s('rect', { x: -EB_W / 2, y: -10, width: EB_W, height: 20, rx: 6, class: 'eb-bg' }),
        s('text', { x: -28, y: 4.2, class: 'eb-id', 'text-anchor': 'middle', text: id }),
        s('line', { x1: -18, y1: -6, x2: -18, y2: 6, class: 'eb-sep' }),
        floorText, arrow,
        s('rect', { x: 21, y: -6, width: 12, height: 12, rx: 1.5, class: 'eb-door' }), leafL, leafR);
      const g = s('g', { class: 'elev-badge', 'data-hit': 'elevator', 'data-id': id }, inner);
      this.elevBadgeLayer.append(g);
      // unit vector from the atrium centre through the shaft, in screen space (y down)
      rec.badge = { g, inner, floorText, arrow, leafL, leafR, x: e.x, y: e.y, ux: e.x / r, uy: -e.y / r, ox: 0, oy: 0 };
    }
  }

  /* -------------------------------------------------------------- interaction */

  bindInteraction() {
    const svg = this.svg;
    let down = null;
    svg.addEventListener('pointerdown', (ev) => {
      if (ev.button !== 0) return;
      down = { x: ev.clientX, y: ev.clientY, cx: this.cx, cy: this.cy, target: ev.target, id: ev.pointerId, drag: false };
      this.stopAnim();
    });
    svg.addEventListener('pointermove', (ev) => {
      if (down && ev.pointerId === down.id) {
        const dx = ev.clientX - down.x;
        const dy = ev.clientY - down.y;
        if (!down.drag && Math.hypot(dx, dy) > 4) {
          down.drag = true;
          this.userMoved = true;
          this.stopTracking();
          try {
            svg.setPointerCapture(ev.pointerId); // keep receiving moves outside the SVG while dragging
          } catch (err) {
            /* the pointer is already gone (released, cancelled): dragging still works inside the SVG */
          }
          svg.classList.add('dragging');
          this.tooltip.hide();
        }
        if (down.drag) {
          this.cx = down.cx - dx / this.k;
          this.cy = down.cy - dy / this.k;
          this.applyView();
        }
        return;
      }
      this.handleHover(ev);
    });
    const end = (ev) => {
      if (!down || ev.pointerId !== down.id) return;
      if (!down.drag && ev.type === 'pointerup') this.handleClick(down.target);
      try {
        if (svg.hasPointerCapture(ev.pointerId)) svg.releasePointerCapture(ev.pointerId);
      } catch (err) {
        /* nothing to release */
      }
      svg.classList.remove('dragging');
      down = null;
    };
    svg.addEventListener('pointerup', end);
    svg.addEventListener('pointercancel', end);
    svg.addEventListener('pointerleave', () => {
      if (!down) this.setHover(null);
    });
    svg.addEventListener('wheel', (ev) => {
      ev.preventDefault();
      this.userMoved = true;
      const factor = Math.exp(-clamp(ev.deltaY, -300, 300) * (ev.deltaMode === 1 ? 0.05 : 0.0018));
      this.zoomAt(ev.clientX, ev.clientY, factor);
    }, { passive: false });
    svg.addEventListener('dblclick', (ev) => {
      ev.preventDefault();
      this.userMoved = true;
      this.zoomAt(ev.clientX, ev.clientY, 1.8, true);
    });
    // keyboard: arrows pan, +/- zoom, F fits; the crosshair in the middle of the plan marks the probe
    // point and Enter / Space opens the room or robot under it (the keyboard path to every room)
    this.stage.addEventListener('keydown', (ev) => {
      if (ev.target !== this.stage && ev.target !== svg) return;
      if (ev.key === 'Enter' || ev.key === ' ') {
        ev.preventDefault();
        const hit = this.probe();
        if (hit && hit.type === 'room') this.ctx.selectRoom(hit.id);
        else if (hit && hit.type === 'robot') this.ctx.selectRobot(hit.id);
        return;
      }
      const step = 60 / this.k;
      const keys = {
        ArrowLeft: () => { this.cx -= step; }, ArrowRight: () => { this.cx += step; },
        ArrowUp: () => { this.cy -= step; }, ArrowDown: () => { this.cy += step; },
        '+': () => this.zoomBy(1.25), '=': () => this.zoomBy(1.25), '-': () => this.zoomBy(0.8),
        0: () => this.fit(), f: () => this.fit(),
      };
      if (keys[ev.key]) {
        ev.preventDefault();
        this.userMoved = true;
        this.stopTracking();
        keys[ev.key]();
        this.applyView();
        this.showProbeTip();
      }
    });
    this.stage.addEventListener('blur', () => {
      if (this.probeTip) {
        this.probeTip = false;
        this.setHover(null);
      }
    });
  }

  /** Stop the follow mode (the user moved the view by hand). */
  stopTracking() {
    if (!this.trackName) return;
    this.trackName = null;
    if (this.ctx.onTrackChange) this.ctx.onTrackChange(null);
  }

  /**
   * Screen point (stage px) of the keyboard crosshair: the centre of the free area, i.e. exactly where
   * focusOn() puts a room or robot it focuses.
   */
  probePoint() {
    const [ox, oy] = this.freeOffset();
    return [this.width / 2 + ox, this.height / 2 + oy];
  }

  /** Keep the crosshair element on the probe point (called whenever the free area changes). */
  positionCursor() {
    const el = this.stage.querySelector('.kbd-cursor');
    if (!el || !this.width) return;
    const [ox, oy] = this.freeOffset();
    el.style.transform = `translate(${Math.round(ox)}px, ${Math.round(oy)}px)`;
  }

  /** What lies under the crosshair: a robot within 1.6 m on this tab, else the room containing the point. */
  probe() {
    if (!this.width) return null;
    const [ox, oy] = this.freeOffset();
    const x = this.cx + ox / this.k;
    const y = -(this.cy + oy / this.k);
    let best = null;
    let bestD = 1.6;
    for (const [name, m] of this.robots) {
      if (!m.visible || m.ghost || m.x === null) continue;
      const d = Math.hypot(m.x - x, m.y - y);
      if (d < bestD) { bestD = d; best = name; }
    }
    if (best) return { type: 'robot', id: best };
    if (this.tab === 'site') return null;
    for (const r of this.rooms.values()) {
      if (r.floor === this.tab && Array.isArray(r.poly) && r.poly.length > 2 && pointInPoly(x, y, r.poly)) return { type: 'room', id: r.id };
    }
    return null;
  }

  /** While panning with the keyboard, show the tooltip of what is under the crosshair. */
  showProbeTip() {
    const hit = this.probe();
    const box = this.stage.getBoundingClientRect();
    const [px, py] = this.probePoint();
    this.probeTip = true;
    if (!hit) {
      this.setHover(null);
      return;
    }
    const el = hit.type === 'room' ? this.roomEl(hit.id) : null;
    this.setHover({ ...hit, el }, box.left + px, box.top + py);
  }

  hitOf(target) {
    const el = target && target.closest ? target.closest('[data-hit]') : null;
    return el ? { type: el.getAttribute('data-hit'), id: el.getAttribute('data-id'), el } : null;
  }

  handleHover(ev) {
    this.probeTip = false;
    const hit = this.hitOf(ev.target);
    this.setHover(hit, ev.clientX, ev.clientY);
  }

  setHover(hit, x, y) {
    const same = hit && this.hover && hit.type === this.hover.type && hit.id === this.hover.id;
    if (!same) {
      if (this.hover && this.hover.type === 'room') this.roomEl(this.hover.id)?.classList.remove('is-hover');
      this.hover = hit ? { type: hit.type, id: hit.id } : null;
      if (hit && hit.type === 'room' && hit.el) hit.el.classList.add('is-hover');
      // moving on to something else lifts the post-click suppression
      if (this.tipSuppressed && !(hit && hit.type === this.tipSuppressed.type && hit.id === this.tipSuppressed.id)) this.tipSuppressed = null;
    }
    if (!hit || this.tipSuppressed) {
      this.tooltip.hide();
      return;
    }
    const content = this.tooltipFor(hit.type, hit.id);
    if (!content) {
      this.tooltip.hide();
      return;
    }
    if (!same || !this.tooltip.visible) this.tooltip.show(content, x, y);
    else this.tooltip.move(x, y);
    this.hoverXY = [x, y];
  }

  /** Refresh the tooltip text when a new snapshot arrives while hovering. */
  refreshTooltip() {
    if (!this.hover || !this.tooltip.visible || this.tipSuppressed) return;
    const content = this.tooltipFor(this.hover.type, this.hover.id);
    if (content) this.tooltip.show(content, ...(this.hoverXY || [0, 0]));
  }

  handleClick(target) {
    const hit = this.hitOf(target);
    if (!hit) return;
    if (hit.type !== 'room' && hit.type !== 'robot') return;
    // the drawer now shows everything the tooltip said: hide it until the pointer moves to something else
    this.tipSuppressed = { type: hit.type, id: hit.id };
    this.tooltip.hide();
    if (hit.type === 'room') this.ctx.selectRoom(hit.id);
    else this.ctx.selectRobot(hit.id);
  }

  /* -------------------------------------------------------------- tooltips */

  roomValues(id) {
    const row = this.state && this.state.rooms ? this.state.rooms[id] : null;
    const fi = this.fieldIndex;
    const get = (f) => (Array.isArray(row) && isNum(row[fi[f]]) ? row[fi[f]] : null);
    return {
      temp: get('temp_c'), rh: get('rh'), co2: get('co2_ppm'), occ: get('occupancy'), lux: get('lux'),
      window: get('window_open'), blinds: get('blinds'), light: get('light'), heat: get('heating_w'), smoke: get('smoke'),
      present: Array.isArray(row),
    };
  }

  tooltipFor(type, id) {
    if (type === 'room') {
      const r = this.rooms.get(id);
      if (!r) return null;
      const v = this.roomValues(id);
      const q = co2Quality(v.co2);
      const flags = [];
      if (v.smoke) flags.push(h('span', { class: 'badge alarm' }, icon('smoke'), 'Smoke'));
      if (v.window) flags.push(h('span', { class: 'badge info' }, icon('window'), 'Window open'));
      if (v.light > 0.5) flags.push(h('span', { class: 'badge' }, icon('bulb'), 'Lights on'));
      return h('div', { class: 'tip-room' },
        h('div', { class: 'tip-title', text: r.name_en || r.id }),
        h('div', { class: 'tip-sub', text: `${roomNumber(r.id)} · ${kindName(r.kind)} · ${floorShort(r.floor)}` }),
        h('div', { class: 'tip-grid' },
          h('span', { class: 'tip-k' }, icon('thermo'), 'Temp'), h('span', { class: 'tip-v', text: isNum(v.temp) ? `${fmt(v.temp, 1)} °C` : '–' }),
          h('span', { class: 'tip-k' }, icon('co2'), 'CO₂'),
          h('span', { class: 'tip-v' }, isNum(v.co2) ? `${fmtInt(v.co2)} ppm ` : '–', q ? h('em', { class: `q q-${q.cls}`, text: q.text }) : null),
          h('span', { class: 'tip-k' }, icon('users'), 'Presence'), h('span', { class: 'tip-v', text: isNum(v.occ) ? `${fmt(v.occ, 1)} pers.` : '–' })),
        flags.length ? h('div', { class: 'tip-flags' }, flags) : null,
        h('div', { class: 'tip-hint', text: this.probeTip ? 'Press Enter for all sensors' : 'Click for all sensors' }));
    }
    if (type === 'robot') {
      const m = this.robots.get(id);
      if (!m || !m.data) return null;
      const r = m.data;
      return h('div', { class: 'tip-robot' },
        h('div', { class: 'tip-title' }, h('i', { class: 'dot', style: { background: m.color } }), r.name),
        h('div', { class: 'tip-sub', text: `${robotState(r.state).label} · ${this.robotWhere(r)}` }),
        h('div', { class: 'tip-line', text: robotActivity(r, this.rooms) }),
        h('div', { class: 'tip-grid' },
          h('span', { class: 'tip-k' }, icon('battery'), 'Battery'), h('span', { class: 'tip-v', text: `${fmtPct(r.soc)}${r.charging ? ' · charging' : ''}` }),
          h('span', { class: 'tip-k' }, icon('route'), 'Speed'), h('span', { class: 'tip-v', text: isNum(r.v) ? `${fmt(r.v, 2)} m/s` : '–' })),
        h('div', { class: 'tip-hint', text: this.probeTip ? 'Press Enter for details' : 'Click for details' }));
    }
    if (type === 'person') {
      const p = (this.state && Array.isArray(this.state.people) ? this.state.people : []).find((q) => q && q.id === id);
      if (!p) return null;
      const g = ROLE_GROUPS[roleGroup(p.role)];
      const room = p.room && this.rooms.get(p.room);
      return h('div', { class: 'tip-person' },
        h('div', { class: 'tip-title' }, h('i', { class: `shape shape-${g.shape}`, style: { color: g.color } }), p.name || p.id),
        h('div', { class: 'tip-sub', text: `${humanize(p.role)} · ${humanize(p.activity)}` }),
        room ? h('div', { class: 'tip-line', text: `${room.name_en} ${roomNumber(room.id)}` }) : null);
    }
    if (type === 'door') {
      const d = this.doors.get(id);
      const open = this.state && this.state.doors ? num(this.state.doors[id]) : null;
      if (!d) return null;
      return h('div', { class: 'tip-door' },
        h('div', { class: 'tip-title', text: `Smart door ${id}` }),
        h('div', { class: 'tip-sub', text: isNum(open) ? (open > 0.05 ? `Open ${fmtPct(open)}` : 'Closed') : 'No data' }),
        h('div', { class: 'tip-line', text: id === 'MAIN' ? 'Main entrance (sliding)' : 'Wing fire & access door' }));
    }
    if (type === 'elevator') {
      const e = this.elevatorState(id);
      if (!e) return h('div', { class: 'tip-title', text: `Elevator ${id}` });
      const dir = this.elevDirection(e);
      return h('div', { class: 'tip-elev' },
        h('div', { class: 'tip-title', text: `Panoramic elevator ${id}` }),
        h('div', { class: 'tip-sub', text: `Cabin at ${floorShort(this.elevFloor(e))} · ${dir === 0 ? 'idle' : dir > 0 ? `up to ${floorShort(e.target)}` : `down to ${floorShort(e.target)}`}` }),
        h('div', { class: 'tip-line', text: `Doors ${e.doors || '–'} · ${fmtInt(e.trips)} trips${Array.isArray(e.riders) && e.riders.length ? ` · riders ${e.riders.join(', ')}` : ''}` }));
    }
    if (type === 'feature') {
      const names = { parcel_station: 'Parcel station', bus_stop: 'Bus stop', weather_station: 'Weather station', assembly_point: 'Assembly point', shelter: 'Sheep shelter' };
      const w = this.state && this.state.weather;
      const extra = id === 'weather_station' && w ? `${fmt(w.temp_c, 1)} °C · ${fmt(w.wind_ms, 1)} m/s · ${fmt(w.rh, 0)} % RH` : '';
      return h('div', {}, h('div', { class: 'tip-title', text: names[id] || humanize(id) }), extra ? h('div', { class: 'tip-sub', text: extra }) : null);
    }
    return null;
  }

  /* -------------------------------------------------------------- view (pan / zoom) */

  observeSize() {
    const ro = new ResizeObserver(() => {
      const w = this.stage.clientWidth;
      const hgt = this.stage.clientHeight;
      if (!w || !hgt) return;
      const first = !this.width;
      this.width = w;
      this.height = hgt;
      this.invalidateFree();
      this.updateCompact();
      if (first || !this.userMoved) this.fit(false);
      else this.applyView();
    });
    ro.observe(this.stage);
  }

  limits() {
    return this.tab === 'site' ? [0.7, 40] : [2.5, 90];
  }

  fitBox() {
    if (this.tab === 'site') {
      const b = this.siteBounds;
      return { x0: b.x0 - 6, x1: b.x1 + 6, y0: b.y0 - 6, y1: b.y1 + 6 };
    }
    const b = this.buildingBounds;
    return { x0: b.x0 - 3, x1: b.x1 + 3, y0: b.y0 - 5, y1: b.y1 + 5 };
  }

  /** Pixels on the left kept free for the HUD column (title, live chips, legend) on wide stages. */
  hudReserve() {
    if (this.width < 640) return 0;
    let w = 0;
    for (const el of (this.ctx.hud && this.ctx.hud.left) || []) {
      if (el && el.offsetParent !== null) w = Math.max(w, el.offsetWidth);
    }
    return Math.min(w + 14, this.width * 0.28);
  }

  /** Wing-label boxes of a floor: world anchor + measured pixel extents around it. */
  labelExtents(floor) {
    const pins = (this.wingLabelPins && this.wingLabelPins.get(floor)) || [];
    const mode = this.compact ? 'compact' : 'full';
    return pins.map((p) => {
      p.bboxes = p.bboxes || {};
      let bb = p.bboxes[mode];
      if (!bb) {
        try {
          const r = p.el.getBBox();
          if (r.width > 0) {
            bb = { x0: r.x, x1: r.x + r.width, y0: r.y, y1: r.y + r.height };
            p.bboxes[mode] = bb;
          }
        } catch (err) {
          bb = null;
        }
      }
      bb = bb || { x0: -60, x1: 60, y0: -20, y1: 10 };
      return { x: p.x, y: p.y, ...bb };
    });
  }

  /** Narrow stages show compact wing labels ("WING 5", full name on hover) so the plan can stay large. */
  updateCompact() {
    this.compact = this.width < 900;
    this.svg.classList.toggle('compact-labels', this.compact);
  }

  /** Content extent in screen pixels (relative to the world origin) at zoom k. */
  contentBox(b, labels, k) {
    let x0 = b.x0 * k;
    let x1 = b.x1 * k;
    let y0 = -b.y1 * k;
    let y1 = -b.y0 * k;
    for (const L of labels) {
      const px = L.x * k;
      const py = -L.y * k;
      x0 = Math.min(x0, px + L.x0);
      x1 = Math.max(x1, px + L.x1);
      y0 = Math.min(y0, py + L.y0);
      y1 = Math.max(y1, py + L.y1);
    }
    return { x0, x1, y0, y1 };
  }

  /**
   * The default view: the largest zoom at which the plan and its wing labels fit the stage
   * without running under the HUD column on the left or the zoom buttons on the right.
   */
  fitView() {
    const b = this.fitBox();
    const W = Math.max(1, this.width);
    const H = Math.max(1, this.height);
    const m = 14;
    const avail = { x0: this.hudReserve() + m, x1: W - m - (W >= 900 ? 46 : 0), y0: m, y1: H - m };
    const aw = Math.max(40, avail.x1 - avail.x0);
    const ah = Math.max(40, avail.y1 - avail.y0);
    const labels = this.tab === 'site' ? [] : this.labelExtents(this.tab);
    const [kmin, kmax] = this.limits();
    let k = clamp(Math.min(aw / (b.x1 - b.x0), ah / (b.y1 - b.y0)), kmin, kmax);
    let box = this.contentBox(b, labels, k);
    for (let i = 0; i < 60 && k > kmin; i++) {
      if (box.x1 - box.x0 <= aw && box.y1 - box.y0 <= ah) break;
      k = Math.max(kmin, k * 0.975);
      box = this.contentBox(b, labels, k);
    }
    // put the content centre on the centre of the free area
    const offX = (avail.x0 + avail.x1) / 2 - W / 2;
    const offY = (avail.y0 + avail.y1) / 2 - H / 2;
    return { cx: ((box.x0 + box.x1) / 2 - offX) / k, cy: ((box.y0 + box.y1) / 2 - offY) / k, k };
  }

  fit(animate = true) {
    this.stopTracking();
    this.userMoved = false;
    this.animateTo(this.fitView(), animate);
  }

  /** Re-fit after the HUD got its content, unless the user already panned or zoomed. */
  autoFit() {
    if (!this.userMoved && this.width) this.animateTo(this.fitView(), false);
  }

  zoomBy(factor) {
    this.userMoved = true;
    const box = this.svg.getBoundingClientRect();
    this.zoomAt(box.left + box.width / 2, box.top + box.height / 2, factor, true);
  }

  zoomAt(clientX, clientY, factor, animate = false) {
    const box = this.svg.getBoundingClientRect();
    const px = this.cx + (clientX - box.left - box.width / 2) / this.k;
    const py = this.cy + (clientY - box.top - box.height / 2) / this.k;
    const k2 = clamp(this.k * factor, ...this.limits());
    const target = { cx: px - ((px - this.cx) * this.k) / k2, cy: py - ((py - this.cy) * this.k) / k2, k: k2 };
    if (animate) this.animateTo(target, true);
    else {
      this.stopAnim();
      Object.assign(this, target);
      this.applyView();
    }
  }

  animateTo(target, animate) {
    this.stopAnim();
    if (!animate || !this.width) {
      Object.assign(this, target);
      this.applyView();
      return;
    }
    const from = { cx: this.cx, cy: this.cy, k: this.k };
    const t0 = performance.now();
    const dur = 420;
    this.anim = ticker.add((now) => {
      const t = clamp((now - t0) / dur, 0, 1);
      const e = 1 - (1 - t) ** 3;
      this.cx = lerp(from.cx, target.cx, e);
      this.cy = lerp(from.cy, target.cy, e);
      this.k = Math.exp(lerp(Math.log(from.k), Math.log(target.k), e));
      this.applyView();
      if (t >= 1) this.stopAnim();
    });
  }

  stopAnim() {
    if (this.anim) {
      this.anim();
      this.anim = null;
    }
  }

  applyView() {
    if (!this.width) return;
    const w = this.width / this.k;
    const hgt = this.height / this.k;
    this.svg.setAttribute('viewBox', `${f2(this.cx - w / 2)} ${f2(this.cy - hgt / 2)} ${f2(w)} ${f2(hgt)}`);
    if (this.lastK !== this.k) {
      this.lastK = this.k;
      this.onZoom();
    }
    this.saveView();
  }

  saveView() {
    this.views[this.tab === 'site' ? 'site' : 'floor'] = { cx: this.cx, cy: this.cy, k: this.k };
  }

  /**
   * Everything that depends on the zoom level: constant-size markers, wall widths, labels, grid.
   * Only the visible tab is updated (setTab calls this again for the tab it switches to), so a zoom
   * gesture touches one floor's elements instead of all three floors and the site.
   */
  onZoom() {
    const k = this.k;
    const inv = 1 / k;
    const invS = inv.toFixed(4);
    const tab = this.tab;
    const layer = tab === 'site' ? this.siteLayer : this.floorLayers.get(tab);
    for (const wp of this.wallPaths) if (wp.floor === tab) wp.el.setAttribute('stroke-width', f2(Math.max(wp.thick, wp.minPx * inv)));
    // one screen pixel in metres, for CSS minimum stroke widths (doors, shafts), scoped to the visible layer
    if (layer) layer.style.setProperty('--px', invS);
    this.gridMinor.setAttribute('stroke-width', (0.8 * inv).toFixed(4));
    this.gridMajor.setAttribute('stroke-width', (1.1 * inv).toFixed(4));
    this.svg.classList.toggle('zoom-far', k < 4.2);
    // the atrium name only when the Marktplatz is wide enough on screen to hold it
    const plazaPx = 2 * num(this.campus && this.campus.hub && this.campus.hub.gallery_r, 13) * k;
    this.svg.classList.toggle('hide-plaza', plazaPx < 150);
    this.gridRect.style.display = k < 3 ? 'none' : '';
    for (const p of this.pins) {
      if (p.floor !== tab) continue;
      p.el.setAttribute('transform', `translate(${f2(p.x)},${f2(-p.y)})${p.rot ? ` rotate(${f2(p.rot)})` : ''} scale(${invS})`);
    }
    if (tab !== 'site') {
      // elevator badges: pushed outward by the shaft's on-screen half-diagonal plus the badge's own
      // half-extent along that direction (badge is EB_W x 20 px), so badge and shaft never overlap
      for (const rec of this.elevators.values()) {
        if (!rec.badge) continue;
        const b = rec.badge;
        const off = 1.4 * k + (EB_W / 2) * Math.abs(b.ux) + 10 * Math.abs(b.uy) + 6;
        b.ox = b.ux * off;
        b.oy = b.uy * off;
        b.g.setAttribute('transform', `translate(${f2(b.x)},${f2(-b.y)}) scale(${invS})`);
        b.inner.setAttribute('transform', `translate(${f2(b.ox)},${f2(b.oy)})`);
      }
      // room labels: constant 10.5 px text, shown only where it fits inside the room
      const fontPx = 10.5;
      const grp = layer && layer.querySelector('.room-labels');
      if (grp) {
        grp.setAttribute('font-size', (fontPx * inv).toFixed(3));
        grp.setAttribute('stroke-width', (2.6 * inv).toFixed(3)); // thin dark halo behind the text
      }
      for (const lb of this.roomLabels.get(tab) || []) {
        // labels appear from a "reading" zoom on, and only where they fit inside the room
        const fits = k > 9.5 && lb.chars * fontPx * 0.6 + 6 < lb.inner * k;
        if (lb.shown !== fits) {
          lb.shown = fits;
          lb.el.style.display = fits ? '' : 'none';
        }
      }
    }
    this.updateScaleBar();
    this.layoutLabels();
    this.frame(performance.now(), true);
  }

  updateScaleBar() {
    const bar = this.ctx.hud && this.ctx.hud.scaleBar;
    const label = this.ctx.hud && this.ctx.hud.scaleLabel;
    if (!bar || !label) return;
    const targetPx = 90;
    const metres = niceStep(targetPx / this.k, 1);
    bar.style.width = `${Math.round(metres * this.k)}px`;
    setText(label, `${metres >= 1 ? fmtInt(metres) : fmt(metres, 1)} m`);
  }

  /* -------------------------------------------------------------- tabs and overlays */

  setTab(tab) {
    const next = tab === 'site' ? 'site' : clamp(Math.round(num(+tab, 0)), 0, 2);
    const wasSite = this.tab === 'site';
    const isSite = next === 'site';
    if (this.width) this.saveView();
    this.tab = next;
    this.siteLayer.style.display = isSite ? '' : 'none';
    for (const [f, layer] of this.floorLayers) layer.style.display = f === next ? '' : 'none';
    this.svg.classList.toggle('is-site', isSite);
    this.elevBadgeLayer.style.display = isSite ? 'none' : '';
    this.invalidateFree();
    // floors share one view, the site has its own
    if (wasSite !== isSite && this.width) {
      this.stopAnim();
      const v = this.views[isSite ? 'site' : 'floor'];
      Object.assign(this, v || this.fitView());
      this.applyView();
    }
    this.setHover(null);
    this.updateRooms();
    this.updateDynamic(performance.now(), true);
    this.onZoom();
  }

  setOverlay(name) {
    if (!OVERLAYS[name]) return;
    this.overlay = name;
    this.svg.dataset.overlay = name;
    this.updateRooms();
  }

  roomEl(id) {
    const r = this.rooms && this.rooms.get(id);
    if (!r) return null;
    const m = this.roomEls.get(r.floor);
    return m ? m.get(id) : null;
  }

  /* -------------------------------------------------------------- snapshots */

  update(state) {
    const now = performance.now();
    if (this.lastSnapshotAt) {
      const gap = now - this.lastSnapshotAt;
      if (gap > 60 && gap < 3000) this.interval = clamp(this.interval * 0.8 + gap * 0.2, 150, 1200);
    }
    this.lastSnapshotAt = now;
    this.state = state || {};
    guard('map.rooms', () => this.updateRooms());
    guard('map.doors', () => this.updateDoors());
    guard('map.elevators', () => this.updateElevators());
    guard('map.alarm', () => this.updateAlarm());
    guard('map.site', () => this.updateSite());
    guard('map.dynamic', () => this.updateDynamic(now, false));
    this.refreshTooltip();
  }

  /** Heat-map colouring of the visible floor (or room-use colours). */
  updateRooms() {
    if (this.tab === 'site' || !this.rooms) return;
    const map = this.roomEls.get(this.tab);
    if (!map) return;
    const ov = OVERLAYS[this.overlay];
    const rows = (this.state && this.state.rooms) || {};
    const fi = this.fieldIndex;
    const smokeIdx = fi.smoke;
    const alarm = this.state && this.state.alarm;
    for (const [id, el] of map) {
      const r = this.rooms.get(id);
      let fill;
      if (r.kind === 'stairs') fill = STAIRS_FILL;
      else if (this.overlay === 'kind' || !ov.ramp) fill = groupOf(r.kind).color;
      else {
        const row = rows[id];
        const v = Array.isArray(row) ? row[fi[ov.field]] : null;
        if (!isNum(v)) fill = '#161d2e';
        else if (el._ov === this.overlay && isNum(el._v) && Math.abs(v - el._v) < ov.eps) fill = el._fill; // noise: keep
        else {
          el._v = v;
          fill = ov.ramp(v);
        }
      }
      el._ov = this.overlay;
      if (el._fill !== fill) {
        el.style.fill = fill;
        el._fill = fill;
      }
      const row = rows[id];
      const smoke = Array.isArray(row) && row[smokeIdx] > 0;
      const isAlarm = smoke || (alarm && alarm.room === id);
      if (el._alarm !== isAlarm) {
        el._alarm = isAlarm;
        el.classList.toggle('is-alarm', !!isAlarm);
      }
      const sel = this.selection && this.selection.type === 'room' && this.selection.id === id;
      if (el._sel !== sel) {
        el._sel = sel;
        el.classList.toggle('is-selected', !!sel);
      }
    }
  }

  updateDoors() {
    const doors = (this.state && this.state.doors) || {};
    const alarm = this.state && this.state.alarm;
    for (const [id, d] of this.doors) {
      if (this.tab !== d.floor) continue;
      const open = clamp(num(doors[id], 0), 0, 1);
      const len = (1 - open) * (d.w / 2);
      if (Math.abs(open - d.open) > 0.005) {
        d.open = open;
        d.leafA.setAttribute('x2', f2(-d.w / 2 + len));
        d.leafB.setAttribute('x2', f2(d.w / 2 - len));
      }
      // only a fire alarm drives the doors (twin_core: doors.update(fire_alarm=...)): the fire doors of
      // the affected wing floor close and the main entrance opens for the evacuation. A fall or a
      // power cut does not change any door, so the plan must not paint them red either.
      const fire = alarm && alarm.kind === 'fire';
      const inAlarm = fire && (
        (alarm.zone && id.startsWith(`${alarm.zone}-`) && (!isNum(alarm.floor) || d.floor === alarm.floor)) || id === 'MAIN');
      const cls = inAlarm ? 'is-alarm' : open > 0.05 ? 'is-open' : 'is-closed';
      if (cls !== d.cls) {
        d.g.classList.remove('is-alarm', 'is-open', 'is-closed');
        d.g.classList.add(cls);
        d.cls = cls;
      }
    }
  }

  elevatorState(id) {
    const list = this.state && Array.isArray(this.state.elevators) ? this.state.elevators : [];
    return list.find((e) => e && e.id === id) || null;
  }

  elevFloor(e) {
    if (isNum(e.z)) return clamp(Math.round(e.z / FLOOR_HEIGHT), 0, 2);
    return num(e.floor, 0);
  }

  elevDirection(e) {
    if (!e.moving || !isNum(e.target)) return 0;
    const pos = isNum(e.z) ? e.z / FLOOR_HEIGHT : num(e.floor, 0);
    return e.target > pos + 0.05 ? 1 : e.target < pos - 0.05 ? -1 : 0;
  }

  updateElevators() {
    for (const [id, rec] of this.elevators) {
      const e = this.elevatorState(id);
      const cabinFloor = e ? this.elevFloor(e) : null;
      const zf = e && isNum(e.z) ? e.z / FLOOR_HEIGHT : cabinFloor;
      for (const [f, parts] of rec.cabins) {
        if (f !== this.tab) continue;
        const near = e && isNum(zf) && Math.abs(zf - f) < 0.12;
        const passing = e && isNum(zf) && Math.abs(zf - f) < 0.6 && !near;
        parts.g.classList.toggle('cabin-here', !!near);
        parts.g.classList.toggle('cabin-passing', !!passing);
        parts.g.classList.toggle('doors-open', !!(near && e.doors === 'open'));
        parts.g.classList.toggle('is-fire', !!(e && e.mode && e.mode !== 'normal'));
      }
      if (rec.badge) {
        setText(rec.badge.floorText, e ? floorShort(cabinFloor).replace('.OG', '') : '–');
        const dir = e ? this.elevDirection(e) : 0;
        setAttr(rec.badge.arrow, 'd', dir > 0 ? 'M10 -4.2 L13.6 2.6 H6.4 Z' : dir < 0 ? 'M10 4.2 L13.6 -2.6 H6.4 Z' : 'M7.4 0 H12.6');
        rec.badge.g.classList.toggle('moving', dir !== 0);
        const open = !!(e && e.doors === 'open');
        rec.badge.g.classList.toggle('open', open);
        rec.badge.g.classList.toggle('here', !!(e && cabinFloor === this.tab));
        setAttr(rec.badge.leafL, 'width', open ? '1.6' : '5');
        setAttr(rec.badge.leafR, 'x', open ? '30.4' : '27');
        setAttr(rec.badge.leafR, 'width', open ? '1.6' : '5');
      }
    }
  }

  updateAlarm() {
    const alarm = this.state && this.state.alarm;
    const r = alarm && alarm.room ? this.rooms.get(alarm.room) : null;
    this.alarmRoom = r || null;
    const show = !!(r && this.tab === r.floor && Array.isArray(r.centroid));
    this.alarmBeacon.setAttribute('visibility', show ? 'visible' : 'hidden');
    if (show) this.alarmBeaconPos = r.centroid;
    if (this.assemblyPin) this.assemblyPin.g.classList.toggle('is-active', !!(alarm && alarm.kind === 'fire'));
  }

  updateSite() {
    if (this.tab !== 'site') return;
    const w = this.state && this.state.weather;
    if (this.pondEl && this.pond && w) {
      // decimetre steps: the 2 s CSS transition only runs when the water level really moved
      const grow = 1 + clamp(num(w.pond_level_m, 0), 0, 0.5) * 0.9;
      setAttr(this.pondEl, 'rx', (Math.round(this.pond.rx * grow * 10) / 10).toString());
      setAttr(this.pondEl, 'ry', (Math.round(this.pond.ry * grow * 10) / 10).toString());
    }
    if (this.weatherPin && w) {
      setText(this.weatherPin.text, `Weather station · ${fmt(w.temp_c, 1)} °C`);
    }
    const an = this.state && this.state.animals;
    if (this.shelterPin) {
      const n = an ? num(an.sheltered, 0) : 0;
      setText(this.shelterPin.text, n > 0 ? `Sheep shelter · ${n} inside` : 'Sheep shelter');
    }
  }

  /* -------------------------------------------------------------- robots, people, sheep */

  robotWhere(r) {
    if (r.outdoor) return 'outdoors';
    if (r.state === 'riding') {
      const e = this.riderElevator(r);
      return `riding ${e || 'elevator'}`;
    }
    return floorShort(r.floor);
  }

  riderElevator(r) {
    const list = this.state && Array.isArray(this.state.elevators) ? this.state.elevators : [];
    const byRider = list.find((e) => e && Array.isArray(e.riders) && e.riders.includes(r.name));
    if (byRider) return byRider.id;
    // fallback: nearest shaft
    let best = null;
    let bestD = 4;
    for (const [id, rec] of this.elevators) {
      const d = Math.hypot(rec.def.x - num(r.x, 0), rec.def.y - num(r.y, 0));
      if (d < bestD) { bestD = d; best = id; }
    }
    return best;
  }

  createRobotMarker(r) {
    const color = ensureContrast(typeof r.color === 'string' ? r.color : '#4fc3f7', PLAN_BG, 3.2);
    const cone = s('path', { class: 'r-cone', d: 'M2 0 L19 -8.5 A19 19 0 0 1 19 8.5 Z' });
    const dir = s('g', { class: 'r-dir' }, cone, s('path', { class: 'r-nose', d: 'M7.6 -3.2 L11.6 0 L7.6 3.2 Z' }));
    const labelText = s('text', { x: 14, y: 4, class: 'r-label-text', text: '' });
    const labelBg = s('rect', { x: 9.5, y: -9, width: 30, height: 18, rx: 5, class: 'r-label-bg' });
    const labelBolt = s('path', { class: 'r-label-bolt', d: 'M1 -5.5 L-3 0.8 H0 L-1 5.5 L3 -0.8 H0 Z' });
    const label = s('g', { class: 'r-label' }, labelBg, labelText, labelBolt);
    const g = s('g', { class: 'robot', 'data-hit': 'robot', 'data-id': r.name, style: { '--rc': color } },
      s('circle', { r: 13, class: 'r-halo' }), dir,
      s('circle', { r: 6.6, class: 'r-body' }), s('circle', { r: 2.1, class: 'r-core' }),
      label, s('circle', { r: 15, class: 'hit' }));
    this.robotLayer.append(g);
    return { g, dir, label, labelText, labelBg, labelBolt, color, x: null, y: null, yaw: 0, labelStr: '' };
  }

  createPersonMarker(p) {
    const grp = roleGroup(p.role);
    const shape = ROLE_GROUPS[grp].shape;
    const glyph = shape === 'circle' ? s('circle', { r: 3.9, class: 'p-shape' })
      : shape === 'diamond' ? s('rect', { x: -3.3, y: -3.3, width: 6.6, height: 6.6, transform: 'rotate(45)', class: 'p-shape' })
        : s('path', { d: 'M0 -4.8 L4.4 3.4 L-4.4 3.4 Z', class: 'p-shape' });
    const g = s('g', { class: `person role-${grp}`, 'data-hit': 'person', 'data-id': p.id }, glyph, s('circle', { r: 8, class: 'hit' }));
    this.peopleLayer.append(g);
    return { g, x: null, y: null, grp };
  }

  /** Ground-floor people outside every building footprint are shown on the site plan instead. */
  isOutdoorPerson(p) {
    if (p.floor && p.floor !== 0) return false;
    return !this.groundPolys.some((poly) => poly.length > 2 && pointInPoly(p.x, p.y, poly));
  }

  /** Take the new snapshot's positions as interpolation targets. */
  updateDynamic(now, tabChanged) {
    const st = this.state || {};
    const dur = this.interval * 1.05;
    const seenR = new Set();
    for (const r of Array.isArray(st.robots) ? st.robots : []) {
      if (!r || typeof r.name !== 'string' || !isNum(r.x) || !isNum(r.y)) continue;
      seenR.add(r.name);
      let m = this.robots.get(r.name);
      if (!m) {
        m = this.createRobotMarker(r);
        this.robots.set(r.name, m);
      }
      m.data = r;
      this.retarget(m, r.x, r.y, num(r.yaw, m.yaw || 0), now, dur);
      // visibility rules: indoor robots on the floor tabs, outdoor ones on the site. Indoor robots on
      // another floor become small unlabelled rings in the ghost layer below this floor's markers.
      const site = this.tab === 'site';
      const visible = site ? !!r.outdoor : !r.outdoor;
      const zFloor = isNum(r.z) ? r.z / FLOOR_HEIGHT : num(r.floor, 0);
      const onFloor = !site && (r.state === 'riding' ? Math.abs(zFloor - this.tab) < 0.6 : r.floor === this.tab);
      const ghost = visible && !site && !onFloor;
      m.visible = visible;
      if (m.ghost !== ghost) {
        m.ghost = ghost;
        (ghost ? this.ghostLayer : this.robotLayer).append(m.g);
        m.g.classList.toggle('other-floor', ghost);
      }
      if (m.shown !== visible) {
        m.shown = visible;
        m.g.style.display = visible ? '' : 'none';
      }
      m.g.classList.toggle('is-moving', isNum(r.v) && r.v > 0.05);
      m.g.classList.toggle('is-charging', !!r.charging);
      m.g.classList.toggle('is-alarm', robotState(r.state).tone === 'alarm');
      m.g.classList.toggle('is-selected', !!(this.selection && this.selection.type === 'robot' && this.selection.id === r.name));
      const short = r.name.replace(/^ALIA-?/i, '');
      let text = short;
      if (r.state === 'riding') {
        const e = this.riderElevator(r);
        text = `${short} · riding ${e || 'lift'}`;
      }
      const bolt = !!r.charging && r.state !== 'riding';
      const key = `${text}|${bolt}`;
      if (key !== m.labelStr) {
        m.labelStr = key;
        m.labelText.textContent = text;
        const textW = text.length * CHAR_PX;
        m.labelW = Math.max(20, textW + 10 + (bolt ? 9 : 0));
        m.labelBg.setAttribute('width', f2(m.labelW));
        m.labelBolt.style.display = bolt ? '' : 'none';
        m.labelBolt.setAttribute('transform', `translate(${f2(14 + textW + 4.5)},0)`);
        m.labelSide = undefined; // re-place
      }
    }
    for (const [name, m] of this.robots) {
      if (!seenR.has(name)) {
        m.g.remove();
        this.robots.delete(name);
      }
    }

    const seenP = new Set();
    for (const p of Array.isArray(st.people) ? st.people : []) {
      if (!p || p.id === undefined || !isNum(p.x) || !isNum(p.y)) continue;
      seenP.add(p.id);
      let m = this.people.get(p.id);
      if (!m) {
        m = this.createPersonMarker(p);
        this.people.set(p.id, m);
      }
      this.retarget(m, p.x, p.y, 0, now, dur);
      const outdoor = this.isOutdoorPerson(p);
      const visible = this.tab === 'site' ? outdoor : (!outdoor && num(p.floor, 0) === this.tab);
      m.visible = visible;
      m.g.style.display = visible ? '' : 'none';
    }
    for (const [id, m] of this.people) {
      if (!seenP.has(id)) {
        m.g.remove();
        this.people.delete(id);
      }
    }

    const sheep = st.animals && Array.isArray(st.animals.sheep) ? st.animals.sheep : [];
    while (this.sheep.length < sheep.length) {
      const g = s('g', { class: 'sheep' }, s('circle', { r: 3.2 }));
      this.sheepLayer.append(g);
      this.sheep.push({ g, x: null, y: null });
    }
    while (this.sheep.length > sheep.length) this.sheep.pop().g.remove();
    sheep.forEach((p, i) => {
      if (Array.isArray(p) && isNum(p[0]) && isNum(p[1])) this.retarget(this.sheep[i], p[0], p[1], 0, now, dur);
    });
    this.sheepLayer.style.display = this.tab === 'site' ? '' : 'none';
    this.layoutLabels();
    if (tabChanged) this.frame(now, true);
  }

  retarget(m, x, y, yaw, now, dur) {
    if (m.x === null || Math.hypot(x - m.x, y - m.y) > 15) {
      m.x = m.fx = m.tx = x;
      m.y = m.fy = m.ty = y;
      m.yaw = m.fyaw = m.tyaw = yaw;
    } else {
      m.fx = m.x; m.fy = m.y; m.fyaw = m.yaw;
      m.tx = x; m.ty = y; m.tyaw = yaw;
    }
    m.t0 = now;
    m.dur = dur;
  }

  /**
   * Place robot name labels (screen px around each marker): right of the robot, or left of it when the
   * right side is taken, or hidden when both are. Obstacles are the elevator badges, the wing labels,
   * every robot marker and the labels already placed; the selected robot is placed first and always shown.
   */
  layoutLabels() {
    if (!this.width) return;
    const k = this.k;
    const boxes = [];
    const taken = (b) => boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
    if (this.tab !== 'site') {
      for (const rec of this.elevators.values()) {
        const b = rec.badge;
        if (!b) continue;
        const cx = b.x * k + b.ox;
        const cy = -b.y * k + b.oy;
        boxes.push([cx - EB_W / 2 - 2, cy - 12, cx + EB_W / 2 + 2, cy + 12]);
      }
      for (const L of this.labelExtents(this.tab)) {
        const px = L.x * k;
        const py = -L.y * k;
        boxes.push([px + L.x0, py + L.y0, px + L.x1, py + L.y1]);
      }
    }
    const list = [...this.robots.values()].filter((m) => m.visible && !m.ghost && m.tx !== undefined);
    for (const m of list) {
      const x = m.tx * k;
      const y = -m.ty * k;
      boxes.push([x - 8, y - 8, x + 8, y + 8]);
    }
    const isSel = (m) => !!(this.selection && this.selection.type === 'robot' && m.data && this.selection.id === m.data.name);
    list.sort((a, b) => isSel(b) - isSel(a));
    for (const m of list) {
      const x = m.tx * k;
      const y = -m.ty * k;
      const w = m.labelW || 30;
      const right = [x + 9.5, y - 9, x + 9.5 + w, y + 9];
      const left = [x - 9.5 - w, y - 9, x - 9.5, y + 9];
      let side = 'right';
      if (taken(right)) side = !taken(left) ? 'left' : isSel(m) ? 'right' : 'none';
      if (side !== 'none') boxes.push(side === 'left' ? left : right);
      if (side !== m.labelSide) {
        m.labelSide = side;
        m.label.style.display = side === 'none' ? 'none' : '';
        m.label.setAttribute('transform', side === 'left' ? `translate(${f2(-(w + 19))},0)` : '');
      }
    }
  }

  /** Per animation frame: interpolate markers and keep them at constant screen size. */
  frame(now, force = false) {
    if (!this.width) return;
    const inv = (1 / this.k).toFixed(4);
    const step = (m) => {
      if (m.x === null) return false;
      const a = clamp((now - m.t0) / (m.dur || 1), 0, 1);
      const moving = a < 1 || force;
      if (a < 1) {
        m.x = lerp(m.fx, m.tx, a);
        m.y = lerp(m.fy, m.ty, a);
        m.yaw = m.fyaw + angleDelta(m.fyaw, m.tyaw) * a;
      } else {
        m.x = m.tx; m.y = m.ty; m.yaw = m.tyaw;
      }
      return moving || m.lastK !== this.k;
    };
    for (const m of this.robots.values()) {
      if (!step(m) && !m.dirty) continue;
      m.lastK = this.k;
      m.g.setAttribute('transform', `translate(${f2(m.x)},${f2(-m.y)}) scale(${inv})`);
      m.dir.setAttribute('transform', `rotate(${f2(-m.yaw * DEG)})`);
    }
    for (const m of this.people.values()) {
      const changed = step(m); // positions advance even while hidden, so nobody glides in on a tab switch
      if (!m.visible || (!changed && m.lastK === this.k)) continue;
      m.lastK = this.k;
      m.g.setAttribute('transform', `translate(${f2(m.x)},${f2(-m.y)}) scale(${inv})`);
    }
    if (this.tab === 'site') {
      for (const m of this.sheep) {
        if (!step(m) && m.lastK === this.k) continue;
        m.lastK = this.k;
        m.g.setAttribute('transform', `translate(${f2(m.x)},${f2(-m.y)}) scale(${inv})`);
      }
    }
    // selection ring follows the selected robot
    const sel = this.selection && this.selection.type === 'robot' ? this.robots.get(this.selection.id) : null;
    if (sel && sel.visible && sel.x !== null) {
      this.selRing.setAttribute('visibility', 'visible');
      this.selRing.setAttribute('transform', `translate(${f2(sel.x)},${f2(-sel.y)}) scale(${inv})`);
    } else {
      this.selRing.setAttribute('visibility', 'hidden');
    }
    if (this.alarmBeaconPos) {
      const [x, y] = this.alarmBeaconPos;
      this.alarmBeacon.setAttribute('transform', `translate(${f2(x)},${f2(-y)}) scale(${inv})`);
    }
    // follow mode: keep the tracked robot centred in the free part of the stage, and on its floor.
    // A floor change is only requested here and applied after this frame (never re-entrantly from
    // inside a tab switch, which is what desynchronised the tab buttons from the plan).
    if (this.trackName && !this.anim) {
      const m = this.robots.get(this.trackName);
      if (m && m.x !== null && m.data) {
        const r = m.data;
        if (!r.outdoor && r.state !== 'riding' && isNum(r.floor) && r.floor !== this.tab) this.requestTab(r.floor);
        else if (r.outdoor && this.tab !== 'site') this.requestTab('site');
        else {
          const [ox, oy] = this.freeOffset();
          const dx = m.x - ox / this.k - this.cx;
          const dy = -m.y - oy / this.k - this.cy;
          if (Math.abs(dx) > 0.01 || Math.abs(dy) > 0.01) {
            this.cx += dx * 0.12;
            this.cy += dy * 0.12;
            this.applyView();
          }
        }
      }
    }
  }

  /** Ask app.js for a tab change on behalf of the follow mode, after the current frame has finished. */
  requestTab(tab) {
    if (this.pendingTab === tab) return;
    this.pendingTab = tab;
    queueMicrotask(() => {
      const next = this.pendingTab;
      this.pendingTab = null;
      if (next !== null && next !== this.tab && this.trackName) this.ctx.setTab(next, { follow: true });
    });
  }

  /* -------------------------------------------------------------- selection API (used by app.js) */

  select(sel) {
    this.selection = sel;
    this.updateRooms();
    for (const [name, m] of this.robots) m.g.classList.toggle('is-selected', !!(sel && sel.type === 'robot' && sel.id === name));
    this.layoutLabels();
  }

  /* -------------------------------------------------------------- free area (not under HUD or drawer) */

  /** Forget the cached free area (stage resized, drawer opened or closed, HUD changed). */
  invalidateFree() {
    this.free = null;
    if (!this.cursorRaf) {
      // re-place the keyboard crosshair after the layout settled (one measurement, not one per call)
      this.cursorRaf = requestAnimationFrame(() => {
        this.cursorRaf = 0;
        this.positionCursor();
      });
    }
  }

  /**
   * The part of the stage that is not covered: the HUD column on the left and an open detail drawer on
   * the right. Cached, because it needs layout reads; never measured inside an animation frame.
   */
  freeArea(margin = 0) {
    if (!this.free) {
      const right = this.drawerReserve() || 0;
      const hud = this.hudReserve();
      // with a drawer open the plan is narrow: let the target sit partly under the translucent HUD scrim
      this.free = { left: right ? Math.min(hud, this.width * 0.16) : hud, right };
    }
    return { x0: this.free.left + margin, x1: this.width - this.free.right - margin, y0: margin, y1: this.height - margin };
  }

  /** Offset (px) of the free area's centre from the stage centre. */
  freeOffset() {
    const a = this.freeArea();
    return [(a.x0 + a.x1) / 2 - this.width / 2, (a.y0 + a.y1) / 2 - this.height / 2];
  }

  /** Pan to a world point only if it is outside the free part of the stage (keeps the user's view otherwise). */
  ensureVisible(x, y, marginPx = 60) {
    if (!this.width || !isNum(x) || !isNum(y)) return;
    const sx = (x - this.cx) * this.k + this.width / 2;
    const sy = (-y - this.cy) * this.k + this.height / 2;
    const a = this.freeArea(marginPx);
    const inside = sx > a.x0 && sx < a.x1 && sy > a.y0 && sy < a.y1;
    if (!inside) this.focusOn(x, y);
  }

  /** Centre a world point in the free area; optionally zoom in to at least kMin. */
  focusOn(x, y, kMin = null) {
    this.userMoved = true;
    const k = clamp(kMin ? Math.max(this.k, kMin) : this.k, ...this.limits());
    const [ox, oy] = this.freeOffset();
    this.animateTo({ cx: x - ox / k, cy: -y - oy / k, k }, true);
  }

  focusRoom(id, zoom = true) {
    const r = this.rooms.get(id);
    if (!r) return;
    if (this.tab !== r.floor) this.ctx.setTab(r.floor);
    const [x, y] = Array.isArray(r.centroid) ? r.centroid : r.poly[0];
    this.focusOn(x, y, zoom ? 14 : null);
  }

  /** The floor (or 'site') on which a robot is drawn as a full marker. */
  robotTab(r) {
    if (r.outdoor) return 'site';
    if (r.state === 'riding' && isNum(r.z)) return clamp(Math.round(r.z / FLOOR_HEIGHT), 0, 2);
    return isNum(r.floor) ? r.floor : this.tab;
  }

  focusRobot(name, track = false) {
    const m = this.robots.get(name);
    if (!m || !m.data) return;
    const tab = this.robotTab(m.data);
    if (tab !== this.tab) this.ctx.setTab(tab);
    this.trackName = track ? name : null;
    this.focusOn(m.tx, m.ty, this.tab === 'site' ? 6 : 12);
  }
}
