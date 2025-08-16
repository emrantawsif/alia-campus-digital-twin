/**
 * util.js - small shared helpers for the ALIA Digital Twin dashboard.
 *
 *  - DOM builders (h for HTML, s for SVG) that never interpret untrusted text as markup
 *  - null-safe number formatting (the API may omit or null any field)
 *  - campus vocabulary (floor names, room labels, compass points)
 *  - colour maths in OKLab (ramps for the heat maps, contrast-safe robot colours)
 *  - one shared requestAnimationFrame ticker for all animations
 */

export const SVG_NS = 'http://www.w3.org/2000/svg';

/* ------------------------------------------------------------------ DOM */

function applyProps(node, props, isSvg) {
  if (!props) return;
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') {
      if (isSvg) node.setAttribute('class', value); else node.className = value;
    } else if (key === 'text') {
      node.textContent = value;
    } else if (key === 'html') {
      node.innerHTML = value; // only ever used with static, trusted markup (icons)
    } else if (key === 'dataset') {
      Object.assign(node.dataset, value);
    } else if (key === 'style' && typeof value === 'object') {
      for (const [prop, v] of Object.entries(value)) {
        // custom properties (--rc) need setProperty; plain assignment would be silently ignored
        if (prop.startsWith('--')) node.style.setProperty(prop, v);
        else node.style[prop] = v;
      }
    } else if (key.startsWith('on') && typeof value === 'function') {
      node.addEventListener(key.slice(2), value);
    } else if (value === true) {
      node.setAttribute(key, '');
    } else {
      node.setAttribute(key, value);
    }
  }
}

function appendChildren(node, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

/** Create an HTML element: h('div', {class: 'x', onclick: fn}, 'text', childNode). */
export function h(tag, props, ...children) {
  const node = document.createElement(tag);
  applyProps(node, props, false);
  appendChildren(node, children);
  return node;
}

/** Create an SVG element in the SVG namespace. */
export function s(tag, props, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  applyProps(node, props, true);
  appendChildren(node, children);
  return node;
}

/** Set textContent only when it changed (avoids layout work at 3 updates per second). */
export function setText(node, value) {
  if (!node) return;
  const text = value === null || value === undefined ? '' : String(value);
  if (node.textContent !== text) node.textContent = text;
}

/** Set an attribute only when it changed. */
export function setAttr(node, name, value) {
  if (!node) return;
  const v = String(value);
  if (node.getAttribute(name) !== v) node.setAttribute(name, v);
}

/** Show or hide via the hidden attribute, writing only on change (re-setting it is still a DOM mutation). */
export function setHidden(node, hidden) {
  if (node && node.hidden !== !!hidden) node.hidden = !!hidden;
}

/** Set the whole class attribute only when it changed (HTML and SVG). */
export function setClass(node, cls) {
  if (node && node.getAttribute('class') !== cls) node.setAttribute('class', cls);
}

/**
 * Set one inline style property only when it changed. The last written value is cached on the node,
 * so a snapshot that repeats a value causes no style invalidation at all.
 */
export function setStyle(node, prop, value) {
  if (!node) return;
  const v = String(value);
  const cache = node._styleCache || (node._styleCache = {});
  if (cache[prop] === v) return;
  cache[prop] = v;
  if (prop.startsWith('--')) node.style.setProperty(prop, v);
  else node.style[prop] = v;
}

export function byId(id) {
  return document.getElementById(id);
}

/* ------------------------------------------------------------------ numbers */

export const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
export const num = (v, fallback = null) => (isNum(v) ? v : fallback);
export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
export const lerp = (a, b, t) => a + (b - a) * t;
export const DASH = '–'; // shown for missing values

/** Fixed-digit number with thousands separators, or a dash when missing. */
export function fmt(v, digits = 1) {
  if (!isNum(v)) return DASH;
  return v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function fmtInt(v) {
  return isNum(v) ? Math.round(v).toLocaleString('en-US') : DASH;
}

/** 0..1 fraction to "74 %". */
export function fmtPct(v, digits = 0) {
  return isNum(v) ? `${fmt(v * 100, digits)} %` : DASH;
}

/** Seconds to "1:35" (or "1 h 05 min" for long durations). */
export function fmtEta(sec) {
  if (!isNum(sec) || sec < 0) return DASH;
  const total = Math.round(sec);
  if (total >= 3600) {
    const hours = Math.floor(total / 3600);
    const minutes = Math.round((total % 3600) / 60);
    return `${hours} h ${String(minutes).padStart(2, '0')} min`;
  }
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
}

/** A signed power value: "+12.3 kW" / "-4.0 kW". */
export function fmtSigned(v, digits = 1) {
  if (!isNum(v)) return DASH;
  const sign = v > 0.05 ? '+' : v < -0.05 ? '−' : '';
  return sign + fmt(Math.abs(v), digits);
}

/** Pick a "nice" round step for an axis that should show about `count` ticks. */
export function niceStep(range, count = 4) {
  if (!(range > 0)) return 1;
  const raw = range / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  const nice = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 2.5 ? 2.5 : norm <= 5 ? 5 : 10;
  return nice * mag;
}

/* ------------------------------------------------------------------ campus vocabulary */

export const FLOORS = [
  { index: 0, short: 'EG', en: 'Ground floor', de: 'Erdgeschoss' },
  { index: 1, short: '1.OG', en: 'First floor', de: '1. Obergeschoss' },
  { index: 2, short: '2.OG', en: 'Second floor', de: '2. Obergeschoss' },
];
export const FLOOR_HEIGHT = 3.2; // metres between storeys (campus.json floors[].z)

export function floorShort(index) {
  if (!isNum(index)) return DASH;
  const f = FLOORS[Math.round(index)];
  return f ? f.short : `F${index}`;
}

/**
 * Robot states as reported by alia_bot (and the mock), with a short label and a badge tone.
 * One map for the fleet list, the drawer and the tooltips; unknown states get a neutral badge.
 */
export const ROBOT_STATES = {
  idle: ['Idle', 'muted'],
  driving: ['Driving', 'accent'],
  arrived: ['Arrived', 'teal'],
  loading: ['Loading', 'teal'],
  unloading: ['Unloading', 'teal'],
  waiting_elevator: ['Elevator queue', 'info'],
  boarding: ['Boarding', 'violet'],
  riding: ['Riding', 'violet'],
  alighting: ['Alighting', 'violet'],
  charging: ['Charging', 'ok'],
  docking: ['Docking', 'ok'],
  blocked: ['Blocked', 'warn'],
  held: ['Held', 'warn'],
  waiting: ['Waiting', 'warn'],
  paused: ['Paused', 'muted'],
  parked: ['Parked · alarm', 'alarm'],
  evacuating: ['Evacuating', 'alarm'],
  error: ['Error', 'alarm'],
  fault: ['Fault', 'alarm'],
};

/** {label, tone} of a robot state. */
export function robotState(state) {
  const key = String(state || 'unknown');
  const known = ROBOT_STATES[key];
  return known ? { label: known[0], tone: known[1] } : { label: humanize(key), tone: 'muted' };
}

/** Meal payloads: the fleet manager loads "breakfast", "lunch", "dinner" or "coffee" for task kind "meal". */
export const MEAL_PAYLOADS = new Set(['meal', 'breakfast', 'lunch', 'dinner', 'coffee']);

/** States in which a robot without a task is not doing anything worth its (possibly stale) label. */
const RESTING = new Set(['idle', 'charging', 'arrived', 'parked', 'docking']);

/** What a robot is doing, in words: its task label, or a friendly text instead of a bare "Idle". */
export function robotActivity(r, rooms) {
  if (!r) return DASH;
  const hasTask = r.task !== null && r.task !== undefined;
  const label = typeof r.label === 'string' ? r.label.trim() : '';
  if (!hasTask && (RESTING.has(r.state) || !label || label === r.state || /^(idle|charging|bereit)$/i.test(label))) {
    if (r.state === 'parked') return 'Parked out of the escape routes';
    return r.charging || r.state === 'charging' ? 'Charging at the robot hub' : 'Waiting for a task';
  }
  if (!label) return hasTask ? `Task #${r.task}` : robotState(r.state).label;
  return prettyLabel(label, rooms);
}

/** "partly_cloudy" -> "Partly cloudy". */
export function humanize(str) {
  if (!str || typeof str !== 'string') return DASH;
  const t = str.replace(/_/g, ' ').trim();
  return t.charAt(0).toUpperCase() + t.slice(1);
}

/** "W5-1-03" -> "5.1.03" (the label printed on the door sign); hub rooms keep their id. */
export function roomNumber(id) {
  if (typeof id !== 'string') return DASH;
  const m = /^W(\d+)-(\d+)-(.+)$/.exec(id);
  return m ? `${m[1]}.${m[2]}.${m[3]}` : id;
}

/**
 * A room as people say it: "Apartment 2.2.02", "Shared kitchen 5.1" (the wing kitchens, "WK"),
 * "Central Kitchen" for hub rooms. Falls back to the id for unknown rooms.
 */
export function roomTitle(room) {
  if (!room) return DASH;
  const base = String(room.name_en || room.id || '').split(' & ')[0];
  const m = /^W(\d+)-(\d+)-(.+)$/.exec(room.id || '');
  if (m && m[3] === 'WK') return `${base} ${m[1]}.${m[2]}`;
  if (m) return `${base} ${m[1]}.${m[2]}.${m[3]}`;
  return base;
}

const ROOM_ID_RE = /\b(?:W\d+-\d+-[A-Z0-9]+|H-\d+-[A-Z0-9_]+)\b/g;

/** Replace raw room ids inside a text ("Medication to W2-2-02") with readable room titles. */
export function prettyLabel(text, rooms) {
  const str = text === null || text === undefined ? '' : String(text);
  if (!rooms || typeof rooms.get !== 'function') return str;
  return str.replace(ROOM_ID_RE, (id) => (rooms.has(id) ? roomTitle(rooms.get(id)) : id));
}

const COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
export function compass16(deg) {
  if (!isNum(deg)) return DASH;
  return COMPASS[Math.round((((deg % 360) + 360) % 360) / 22.5) % 16];
}

/** Parse the campus clock "2026-06-21T14:03:20" into a timezone-neutral epoch (ms, treated as UTC). */
export function parseCampusTime(str) {
  if (typeof str !== 'string') return null;
  const m = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?/.exec(str);
  if (!m) return null;
  return Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
}

/** "14:05" -> minutes since midnight. */
export function hhmmToMinutes(str) {
  if (typeof str !== 'string') return null;
  const m = /^(\d{1,2}):(\d{2})/.exec(str);
  if (!m || +m[1] > 24 || +m[2] > 59) return null;
  return +m[1] * 60 + +m[2];
}

export function pad2(n) {
  return String(n).padStart(2, '0');
}

export const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September',
  'October', 'November', 'December'];

/* ------------------------------------------------------------------ geometry */

/** Ray-casting point-in-polygon test (poly: [[x, y], ...]). */
export function pointInPoly(x, y, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i];
    const [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

/** Shortest signed difference between two angles in radians. */
export function angleDelta(a, b) {
  let d = (b - a) % (Math.PI * 2);
  if (d > Math.PI) d -= Math.PI * 2;
  if (d < -Math.PI) d += Math.PI * 2;
  return d;
}

/* ------------------------------------------------------------------ colour (OKLab) */

export function hexToRgb(hex) {
  let v = String(hex || '').trim().replace('#', '');
  if (v.length === 3) v = v.split('').map((c) => c + c).join('');
  if (!/^[0-9a-f]{6}$/i.test(v)) return [128, 128, 128];
  return [0, 2, 4].map((i) => parseInt(v.slice(i, i + 2), 16));
}

export function rgbToHex(rgb) {
  return `#${rgb.map((c) => clamp(Math.round(c), 0, 255).toString(16).padStart(2, '0')).join('')}`;
}

const toLinear = (c) => {
  const x = c / 255;
  return x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
};
const fromLinear = (x) => 255 * (x <= 0.0031308 ? 12.92 * x : 1.055 * Math.max(0, x) ** (1 / 2.4) - 0.055);

export function hexToOklab(hex) {
  const [r, g, b] = hexToRgb(hex).map(toLinear);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const q = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  return [
    0.2104542553 * l + 0.793617785 * m - 0.0040720468 * q,
    1.9779984951 * l - 2.428592205 * m + 0.4505937099 * q,
    0.0259040371 * l + 0.7827717662 * m - 0.808675766 * q,
  ];
}

export function oklabToHex([L, A, B]) {
  const l = (L + 0.3963377774 * A + 0.2158037573 * B) ** 3;
  const m = (L - 0.1055613458 * A - 0.0638541728 * B) ** 3;
  const q = (L - 0.0894841775 * A - 1.291485548 * B) ** 3;
  return rgbToHex([
    fromLinear(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * q),
    fromLinear(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * q),
    fromLinear(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * q),
  ]);
}

/**
 * A continuous colour ramp interpolated in OKLab between [value, hex] stops.
 * Values outside the range clamp to the end colours. Results are cached per quantised value.
 */
export function makeRamp(stops) {
  const pts = stops.map(([v, hex]) => [v, hexToOklab(hex)]).sort((a, b) => a[0] - b[0]);
  const lo = pts[0][0];
  const hi = pts[pts.length - 1][0];
  const cache = new Map();
  const ramp = (value) => {
    if (!isNum(value)) return null;
    const v = clamp(value, lo, hi);
    const key = Math.round(((v - lo) / (hi - lo || 1)) * 255);
    let out = cache.get(key);
    if (out) return out;
    let i = 1;
    while (i < pts.length - 1 && v > pts[i][0]) i++;
    const [v0, c0] = pts[i - 1];
    const [v1, c1] = pts[i];
    const t = v1 === v0 ? 0 : (v - v0) / (v1 - v0);
    out = oklabToHex([lerp(c0[0], c1[0], t), lerp(c0[1], c1[1], t), lerp(c0[2], c1[2], t)]);
    cache.set(key, out);
    return out;
  };
  ramp.domain = [lo, hi];
  ramp.stops = stops;
  /** CSS linear-gradient for a legend bar. */
  ramp.gradient = (steps = 12) => {
    const parts = [];
    for (let k = 0; k <= steps; k++) {
      const v = lo + ((hi - lo) * k) / steps;
      parts.push(`${ramp(v)} ${((k / steps) * 100).toFixed(1)}%`);
    }
    return `linear-gradient(90deg, ${parts.join(', ')})`;
  };
  return ramp;
}

export function relLuminance(hex) {
  const [r, g, b] = hexToRgb(hex).map(toLinear);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(a, b) {
  const la = relLuminance(a);
  const lb = relLuminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

/** Lighten a colour (keeping its hue) until it reaches `min` contrast on the background. */
export function ensureContrast(hex, bg, min = 3) {
  let lab = hexToOklab(hex);
  let out = oklabToHex(lab);
  for (let i = 0; i < 24 && contrastRatio(out, bg) < min; i++) {
    lab = [Math.min(0.98, lab[0] + 0.03), lab[1], lab[2]];
    out = oklabToHex(lab);
  }
  return out;
}

export function rgba(hex, alpha) {
  const [r, g, b] = hexToRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

/* ------------------------------------------------------------------ animation ticker */

/** One requestAnimationFrame loop shared by every animated widget (map, flows, clock). */
export const ticker = {
  subs: new Set(),
  running: false,
  last: 0,
  add(fn) {
    this.subs.add(fn);
    if (!this.running) {
      this.running = true;
      this.last = performance.now();
      requestAnimationFrame((t) => this.loop(t));
    }
    return () => this.subs.delete(fn);
  },
  loop(now) {
    const dt = Math.min(0.1, (now - this.last) / 1000);
    this.last = now;
    for (const fn of this.subs) {
      try {
        fn(now, dt);
      } catch (err) {
        console.error('[ticker]', err);
        this.subs.delete(fn);
      }
    }
    if (this.subs.size) requestAnimationFrame((t) => this.loop(t));
    else this.running = false;
  },
};

/**
 * Run fn so that a broken widget never stops the others. Every distinct failure of a widget is logged
 * once with its stack; a failure that keeps repeating is summarised at most every 10 s instead of
 * flooding the console (3 snapshots per second) or going silent after the first report.
 */
const failures = new Map(); // widget name -> {msg, repeats, at}
export function guard(name, fn) {
  try {
    return fn();
  } catch (err) {
    const msg = String((err && err.message) || err);
    const now = performance.now();
    const rec = failures.get(name);
    if (!rec || rec.msg !== msg) {
      failures.set(name, { msg, repeats: 0, at: now });
      console.error(`[dashboard] ${name} failed to update:`, err);
    } else {
      rec.repeats++;
      if (now - rec.at > 10000) {
        console.warn(`[dashboard] ${name} is still failing (${rec.repeats} more times): ${msg}`);
        rec.repeats = 0;
        rec.at = now;
      }
    }
    return undefined;
  }
}
