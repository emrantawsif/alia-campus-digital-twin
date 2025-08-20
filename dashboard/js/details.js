/**
 * details.js - content of the detail drawer: all sensors of a room, or the telemetry of a robot.
 * Each mount function builds the DOM once and returns an update(state) function.
 */

import {
  h, s, setText, setAttr, setClass, setStyle, setHidden, isNum, num, clamp, fmt, fmtInt, fmtPct, fmtEta, humanize, roomNumber,
  roomTitle, floorShort, ensureContrast, robotActivity, robotState, MEAL_PAYLOADS,
} from './util.js';
import { icon, taskIcon } from './icons.js';
import { kindName, co2Quality, ROLE_GROUPS, roleGroup } from './map.js';

const REQUESTS = [
  ['water', 'Water', 'water'], ['meal', 'Meal', 'meal'], ['linen', 'Linen', 'linen'], ['supplies', 'Supplies', 'supplies'],
];
const RESIDENTIAL = new Set(['care', 'apartment', 'lab_apartment', 'guest', 'common', 'daycare']);
const FALL_RADAR = new Set(['care', 'apartment', 'lab_apartment']);

/** A small one-series sparkline (its own axis; two measures never share one). */
function sparkline(values, { w = 128, hgt = 34, color = '#4fc3f7' } = {}) {
  const pts = values.filter(isNum);
  const svg = s('svg', { viewBox: `0 0 ${w} ${hgt}`, width: w, height: hgt, class: 'spark', 'aria-hidden': 'true' });
  if (pts.length < 2) {
    svg.append(s('line', { x1: 0, x2: w, y1: hgt / 2, y2: hgt / 2, class: 'spark-empty' }));
    return svg;
  }
  let lo = Math.min(...pts);
  let hi = Math.max(...pts);
  if (hi - lo < 1e-6) {
    lo -= 1;
    hi += 1;
  }
  const X = (i) => 2 + (i / (pts.length - 1)) * (w - 8);
  const Y = (v) => 3 + (1 - (v - lo) / (hi - lo)) * (hgt - 6);
  const d = pts.map((v, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`).join('');
  svg.append(s('path', { d, class: 'spark-line', stroke: color }),
    s('circle', { cx: X(pts.length - 1), cy: Y(pts[pts.length - 1]), r: 2.8, class: 'spark-dot', fill: color }));
  return svg;
}

function sensorTile(ic, label) {
  const v = h('span', { class: 'tile-v' });
  const u = h('span', { class: 'tile-u' });
  const q = h('span', { class: 'tile-q' });
  const node = h('div', { class: 'tile' }, h('div', { class: 'tile-k' }, icon(ic), h('span', { text: label })), h('div', { class: 'tile-val' }, v, u), q);
  return { node, v, u, q };
}

function putTile(t, value, unit = '', badge = null) {
  setText(t.v, value);
  setText(t.u, unit);
  setText(t.q, badge ? badge[0] : '');
  setClass(t.q, `tile-q${badge ? ` q-${badge[1]}` : ''}`);
}

/* ================================================================== room */

export function roomBadge(room, ctx) {
  const wing = room.zone && ctx.wings.get(room.zone);
  return h('span', { class: 'badge tone-accent' }, wing ? `Wing ${wing.number} · ${wing.name_en}` : 'Hub · Marktplatz');
}

export function mountRoom(body, room, ctx) {
  const fi = ctx.map.fieldIndex;
  const tiles = {
    temp: sensorTile('thermo', 'Temperature'), rh: sensorTile('drop', 'Humidity'),
    co2: sensorTile('co2', 'CO₂'), occ: sensorTile('users', 'Presence'),
    lux: sensorTile('bulb', 'Illuminance'), heat: sensorTile('heating', 'Heating'),
  };
  const status = h('div', { class: 'status-row' });
  const people = h('ul', { class: 'people-list' });
  const peopleWrap = h('div', { class: 'd-section' }, h('div', { class: 'd-title', text: 'People here' }), people);
  const trendT = h('div', { class: 'trend' });
  const trendC = h('div', { class: 'trend' });
  const facts = h('div', { class: 'd-facts' });
  const reqRow = h('div', { class: 'req-row' });
  for (const [kind, label, ic] of REQUESTS) {
    const b = h('button', { type: 'button', class: 'btn btn-soft', title: `Ask a robot to bring ${label.toLowerCase()} to ${roomNumber(room.id)}` }, icon(ic), h('span', { text: label }));
    b.addEventListener('click', () => ctx.command({ cmd: 'request', kind, room: room.id }, `Request sent: ${label} to ${roomNumber(room.id)}`, 'The fleet manager queues a delivery'));
    reqRow.append(b);
  }
  setText(facts, `${roomNumber(room.id)} · ${kindName(room.kind)} · ${floorShort(room.floor)}${isNum(room.area) ? ` · ${fmt(room.area, 1)} m²` : ''}`);
  body.append(
    facts,
    h('div', { class: 'tile-grid d-grid' }, ...Object.values(tiles).map((t) => t.node)),
    h('div', { class: 'd-section' }, h('div', { class: 'd-title', text: 'Building automation' }), status),
    h('div', { class: 'd-section' }, h('div', { class: 'd-title', text: 'Live trend (since opened)' }),
      h('div', { class: 'trend-row' }, trendT, trendC)),
    peopleWrap,
    RESIDENTIAL.has(room.kind) ? h('div', { class: 'd-section' }, h('div', { class: 'd-title', text: 'Request a delivery' }), reqRow) : null,
  );
  const hist = { temp: [], co2: [] };
  let lastSig = '';
  return (state) => {
    const row = state.rooms ? state.rooms[room.id] : null;
    const get = (f) => (Array.isArray(row) && isNum(row[fi[f]]) ? row[fi[f]] : null);
    const temp = get('temp_c');
    const co2 = get('co2_ppm');
    putTile(tiles.temp, fmt(temp, 1), '°C', isNum(temp) ? (temp < 19 ? ['Cool', 'info'] : temp > 25 ? ['Warm', 'warn'] : ['Comfort', 'ok']) : null);
    putTile(tiles.rh, fmt(get('rh'), 0), '%', isNum(get('rh')) && (get('rh') < 30 || get('rh') > 65) ? ['Check', 'warn'] : null);
    const q = co2Quality(co2);
    putTile(tiles.co2, fmtInt(co2), 'ppm', q ? [q.text, q.cls] : null);
    const occ = get('occupancy');
    putTile(tiles.occ, fmt(occ, 1), occ === 1 ? 'person' : 'pers.', isNum(occ) && occ > 0.2 ? ['Occupied', 'accent'] : ['Empty', 'muted']);
    putTile(tiles.lux, fmtInt(get('lux')), 'lx');
    putTile(tiles.heat, fmtInt(get('heating_w')), 'W', isNum(get('heating_w')) && get('heating_w') > 5 ? ['On', 'warn'] : null);
    // status chips: window, blinds, lights, smoke, fall radar
    const win = get('window_open');
    const blinds = get('blinds');
    const light = get('light');
    const smoke = get('smoke');
    const chips = [
      [win ? 'info' : 'muted', 'window', win ? 'Window open' : 'Window closed'],
      [blinds > 0.05 ? 'info' : 'muted', 'blinds', isNum(blinds) ? `Blinds ${fmtPct(blinds)}` : 'Blinds –'],
      [light > 0.5 ? 'warm' : 'muted', 'bulb', isNum(light) ? (light > 0.05 ? `Lights ${fmtPct(light)}` : 'Lights off') : 'Lights –'],
      [smoke ? 'alarm' : 'ok', 'smoke', smoke ? 'SMOKE DETECTED' : 'Smoke clear'],
    ];
    if (FALL_RADAR.has(room.kind)) {
      const a = state.alarm;
      const fall = !!(a && a.kind === 'fall' && a.room === room.id);
      chips.push(fall ? ['alarm', 'radar', 'FALL DETECTED'] : ['ok', 'radar', 'Fall radar armed']);
    }
    const sig = chips.map((c) => c.join(':')).join('|');
    if (sig !== lastSig) {
      lastSig = sig;
      status.replaceChildren(...chips.map(([tone, ic, text]) => h('span', { class: `badge tone-${tone}${tone === 'alarm' ? ' pulse' : ''}` }, icon(ic), text)));
    }
    // trends
    if (isNum(temp)) hist.temp.push(temp);
    if (isNum(co2)) hist.co2.push(co2);
    if (hist.temp.length > 150) hist.temp.shift();
    if (hist.co2.length > 150) hist.co2.shift();
    trendT.replaceChildren(h('span', { class: 'trend-k', text: 'Temperature' }), sparkline(hist.temp, { color: '#f0a05a' }),
      h('span', { class: 'trend-v', text: isNum(temp) ? `${fmt(temp, 1)} °C` : '–' }));
    trendC.replaceChildren(h('span', { class: 'trend-k', text: 'CO₂' }), sparkline(hist.co2, { color: '#4fc3f7' }),
      h('span', { class: 'trend-v', text: isNum(co2) ? `${fmtInt(co2)} ppm` : '–' }));
    // people currently in the room
    const here = (Array.isArray(state.people) ? state.people : []).filter((p) => p && p.room === room.id);
    setHidden(peopleWrap, here.length === 0);
    const pSig = here.map((p) => `${p.id}${p.activity}`).join('|');
    if (pSig !== peopleWrap._sig) {
      peopleWrap._sig = pSig;
      people.replaceChildren(...here.map((p) => {
        const g = ROLE_GROUPS[roleGroup(p.role)];
        return h('li', {}, h('i', { class: `shape shape-${g.shape}`, style: { color: g.color } }),
          h('b', { text: p.name || p.id }), h('span', { text: `${humanize(p.role)} · ${humanize(p.activity)}` }));
      }));
    }
  };
}

/* ================================================================== robot */

/** "Delivery robot" for the six indoor ALIAs, "Parcel rover" for the outdoor ALIA-R1. */
export function robotKind(r) {
  return r && r.outdoor ? { short: 'Parcel rover', long: 'Outdoor parcel rover · ALIA fleet' }
    : { short: 'Delivery robot', long: 'Indoor delivery robot · ALIA fleet' };
}

export function robotBadge(r) {
  return h('span', { class: 'badge tone-accent' }, icon(r && r.outdoor ? 'van' : 'robot'), robotKind(r).short);
}

export function mountRobot(body, name, ctx) {
  const el = {};
  el.state = h('span', { class: 'badge' });
  el.where = h('span', { class: 'd-where' });
  el.battFill = h('i');
  el.batt = h('div', { class: 'meter' }, el.battFill);
  el.battTxt = h('span', { class: 'meter-v' });
  el.battSub = h('span', { class: 'meter-sub' });
  el.taskIc = h('span', { class: 'dt-ic' });
  el.taskLabel = h('div', { class: 'dt-label' });
  el.taskMeta = h('div', { class: 'dt-meta' });
  el.eta = h('div', { class: 'dt-eta' });
  el.payload = h('div', { class: 'dt-payload' });
  const tiles = {
    speed: sensorTile('route', 'Speed'), heading: sensorTile('compass', 'Heading'),
    odo: sensorTile('route', 'Odometer'), pos: sensorTile('pin', 'Position'),
  };
  el.follow = h('button', { type: 'button', class: 'btn btn-primary' }, icon('camera'), h('span', { text: 'Follow in 3D' }));
  el.track = h('button', { type: 'button', class: 'btn btn-soft', 'aria-pressed': 'false' }, icon('crosshair'), h('span', { text: 'Track on map' }));
  el.dest = h('button', { type: 'button', class: 'btn btn-soft' }, icon('pin'), h('span', { text: 'Destination' }));
  el.follow.addEventListener('click', () => ctx.command({ cmd: 'camera', preset: 'follow', target: name }, `3-D camera follows ${name}`, 'Webots view locks onto the robot'));
  el.track.addEventListener('click', () => ctx.toggleTrack(name));
  el.dest.addEventListener('click', () => {
    if (el.destRoom) ctx.focusRoom(el.destRoom, true);
  });
  body.append(
    h('div', { class: 'd-head-row' }, el.state, el.where),
    h('div', { class: 'd-section' }, h('div', { class: 'd-title' }, icon('battery'), 'Battery'),
      h('div', { class: 'meter-row' }, el.batt, el.battTxt), el.battSub),
    h('div', { class: 'd-section d-task' }, h('div', { class: 'd-title', text: 'Current task' }),
      h('div', { class: 'dt-row' }, el.taskIc, h('div', { class: 'dt-main' }, el.taskLabel, el.taskMeta), el.eta), el.payload),
    h('div', { class: 'tile-grid d-grid' }, ...Object.values(tiles).map((t) => t.node)),
    h('div', { class: 'd-actions' }, el.follow, el.track, el.dest));
  return (state) => {
    const r = (Array.isArray(state.robots) ? state.robots : []).find((x) => x && x.name === name);
    if (!r) {
      setText(el.where, 'No longer reported');
      return;
    }
    const st = robotState(r.state);
    setClass(el.state, `badge tone-${st.tone}`);
    setText(el.state, st.label);
    setText(el.where, ctx.map.robotWhere(r));
    const soc = clamp(num(r.soc, 0), 0, 1);
    setStyle(el.battFill, 'width', `${Math.round(soc * 100)}%`);
    setAttr(el.batt, 'data-level', soc < 0.2 ? 'low' : soc < 0.4 ? 'mid' : 'ok');
    setText(el.battTxt, fmtPct(r.soc));
    setText(el.battSub, r.charging ? 'Charging at the robot hub dock'
      : soc < 0.2 ? 'Low: the fleet manager sends it to a dock'
        : soc < 0.4 ? 'Will dock after the current task' : 'Healthy, available for tasks');
    const tasks = state.tasks && Array.isArray(state.tasks.active) ? state.tasks.active : [];
    const task = r.task !== null && r.task !== undefined ? tasks.find((t) => t && t.id === r.task) : null;
    const kind = (task && task.kind) || r.payload;
    if (el.kind !== kind) {
      el.kind = kind;
      el.taskIc.replaceChildren(icon(kind ? taskIcon(kind) : 'robot'));
    }
    setText(el.taskLabel, robotActivity(r, ctx.rooms));
    el.destRoom = task ? task.dest : null;
    el.dest.disabled = !el.destRoom || !ctx.rooms.has(el.destRoom);
    const destRoom = el.destRoom ? ctx.rooms.get(el.destRoom) : null;
    setText(el.taskMeta, task ? `#${task.id} · ${humanize(task.state)}${destRoom ? ` · ${roomTitle(destRoom)} · ${floorShort(destRoom.floor)}` : ''}` : 'No task assigned');
    setText(el.eta, task && isNum(task.eta_s) ? `ETA ${fmtEta(task.eta_s)}` : '');
    // payload, with the hot-chain check for meals (HACCP: hot food >= 60 C). The fleet manager loads
    // "breakfast" / "lunch" / "dinner" / "coffee" for a meal task, so test the task kind and the payload.
    if (r.payload) {
      const t = num(r.payload_temp);
      const isMeal = (task && task.kind === 'meal') || MEAL_PAYLOADS.has(r.payload);
      let status = '';
      let toneP = 'muted';
      if (isMeal && isNum(t)) {
        status = t >= 60 ? 'Hot chain OK' : 'Below 60 °C';
        toneP = t >= 60 ? 'ok' : 'warn';
      } else if (r.payload === 'meds') {
        status = 'Sealed drawer';
        toneP = 'ok';
      }
      const sig = `${r.payload}|${fmt(t, 1)}|${status}`;
      if (sig !== el.payloadSig) {
        el.payloadSig = sig;
        el.payload.replaceChildren(...[h('span', { class: 'dp-k', text: 'Payload' }), h('b', { text: humanize(r.payload) }),
          isNum(t) ? h('span', { class: 'dp-t', text: `${fmt(t, 1)} °C` }) : null,
          status ? h('span', { class: `badge tone-${toneP}`, text: status }) : null].filter(Boolean));
      }
      setHidden(el.payload, false);
    } else {
      setHidden(el.payload, true);
      el.payloadSig = '';
    }
    putTile(tiles.speed, fmt(r.v, 2), 'm/s', isNum(r.v) && r.v > 0.05 ? ['Moving', 'accent'] : ['Stopped', 'muted']);
    const hdg = isNum(r.yaw) ? (((90 - (r.yaw * 180) / Math.PI) % 360) + 360) % 360 : null;
    putTile(tiles.heading, isNum(hdg) ? fmt(hdg, 0) : '–', '°');
    putTile(tiles.odo, fmt(r.odo_km, 2), 'km');
    putTile(tiles.pos, isNum(r.x) ? `${fmt(r.x, 1)}, ${fmt(r.y, 1)}` : '–', 'm');
    const tracking = ctx.map.trackName === name;
    setAttr(el.track, 'aria-pressed', String(tracking));
    setText(el.track.querySelector('span'), tracking ? 'Tracking' : 'Track on map');
  };
}

export function robotColor(r) {
  return ensureContrast(typeof r.color === 'string' ? r.color : '#4fc3f7', '#0b1226', 3.2);
}
