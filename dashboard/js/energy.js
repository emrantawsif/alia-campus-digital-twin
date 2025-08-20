/**
 * energy.js - "Energy" card: an animated single-line power diagram (PV, grid, battery and campus load on
 * one busbar), today's totals with the heat pump, a load breakdown bar and a 24 h PV-vs-load chart.
 *
 * Sign conventions (docs/API.md): grid_kw > 0 = import, < 0 = export; batt_kw > 0 = charging.
 * Layout is never read during a snapshot: widths come from ResizeObservers.
 */

import {
  h, s, byId, setText, setAttr, setStyle, setHidden, isNum, num, clamp, fmt, fmtInt, fmtSigned, niceStep, hhmmToMinutes, pad2,
} from './util.js';
import { icon } from './icons.js';

/* Chart + flow colours: PV/load validated as a pair (CVD dE 24.8, normal 28.0) on the card surface. */
const C = { pv: '#c48400', load: '#3093db', batt: '#2fa465', grid: '#8b97b5' };

/** Plant ratings used when the twin does not report them (energy.pv_kwp / energy.batt_kwh, optional). */
export const PLANT_DEFAULTS = { pvKwp: 210, battKwh: 250 };

/* Load breakdown parts in a fixed order; hues are the documented dark categorical slots 1..7. */
const PARTS = [
  { key: 'base', label: 'Base load', color: '#3987e5', get: (e) => e.base_kw },
  { key: 'kitchen', label: 'Kitchen', color: '#d95926', get: (e) => e.kitchen_kw },
  { key: 'laundry', label: 'Laundry', color: '#199e70', get: (e) => e.laundry_kw },
  { key: 'hp', label: 'Heat pump', color: '#c98500', get: (e) => e.hp_kw },
  { key: 'light', label: 'Lighting', color: '#d55181', get: (e) => e.lighting_kw },
  { key: 'mobility', label: 'Robots & lifts', color: '#0ca30c', get: (e) => num(e.robots_kw, 0) + num(e.elevators_kw, 0) },
];
const OTHER = { key: 'other', label: 'Other', color: '#9085e9' };

/* single-line diagram geometry (px) */
const FLOW = { H: 148, labelY: 13, valueY: 33, subY: 48, nodeY: 84, R: 19, busY: 134 };
/** Spacing of the moving power dots along a feeder (px); the CSS keyframes move one period. */
const DOT_PERIOD = 11;
/** History samples are 5 campus minutes apart: a longer gap (jump_time, pause) breaks the line. */
const MAX_GAP_MIN = 11;

export class EnergyCard {
  constructor(ctx) {
    this.ctx = ctx;
    this.root = byId('card-energy');
    this.body = this.root.querySelector('.card-body');
    this.gridBadge = byId('en-grid-badge');
    this.note = byId('en-note');
    this.links = {};
    this.history = null;
    this.flowW = 0;
    this.chartW = 0;
    this.build();
  }

  /** Ratings of the plant: from the snapshot when present, else the documented defaults. */
  plant(e) {
    return { pvKwp: num(e && e.pv_kwp, PLANT_DEFAULTS.pvKwp), battKwh: num(e && e.batt_kwh, PLANT_DEFAULTS.battKwh) };
  }

  build() {
    // power flow diagram: static SVG + moving dots as HTML strips (see layoutFlow)
    this.flowSvg = s('svg', { class: 'flow-svg', role: 'img', 'aria-label': 'Campus power flows' });
    this.flowBox = h('div', { class: 'flow' }, this.flowSvg);

    // today's totals + the heat pump
    const tile = (key, ic, label) => {
      const v = h('span', { class: 'tile-v' });
      const u = h('span', { class: 'tile-u' });
      const sub = h('div', { class: 'tile-sub' });
      this.tiles[key] = { v, u, sub };
      return h('div', { class: 'tile' }, h('div', { class: 'tile-k' }, icon(ic), h('span', { text: label })),
        h('div', { class: 'tile-val' }, v, u), sub);
    };
    this.tiles = {};
    // self-sufficiency (Autarkiegrad) as a meter: share of today's consumption not imported from the grid
    this.autarkyFill = h('i');
    this.autarkyVal = h('b', { class: 'au-v', text: '–' });
    this.autarkyBar = h('span', { class: 'au-bar', role: 'meter', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-label': 'Self-sufficiency today' }, this.autarkyFill);
    const autarky = h('div', { class: 'autarky' },
      h('span', { class: 'au-k' }, icon('leaf'), 'Self-sufficiency today'), this.autarkyBar, this.autarkyVal);
    const today = h('div', { class: 'tile-grid en-today' },
      tile('pv', 'solar', 'PV today'), tile('load', 'home', 'Used today'), tile('co2', 'co2', 'Grid CO₂'),
      tile('hp', 'heatpump', 'Heat pump'));

    // load breakdown (thin segmented bar + legend)
    this.breakBar = h('div', { class: 'seg-bar', role: 'img' });
    this.breakLegend = h('div', { class: 'seg-legend' });
    this.breakParts = new Map();
    for (const p of [...PARTS, OTHER]) {
      const seg = h('i', { style: { background: p.color } });
      const val = h('b');
      const item = h('span', { class: 'seg-item' }, h('i', { class: 'sw', style: { background: p.color } }), h('span', { text: p.label }), val);
      this.breakBar.append(seg);
      this.breakLegend.append(item);
      this.breakParts.set(p.key, { seg, val, item, share: -1 });
    }
    this.breakTitle = h('span', { class: 'sub-title-v' });
    const breakdown = h('div', { class: 'en-break' },
      h('div', { class: 'sub-title' }, h('span', { text: 'Where the power goes' }), this.breakTitle),
      this.breakBar, this.breakLegend);

    // 24 h chart
    this.chartSvg = s('svg', { class: 'chart-svg', role: 'img', 'aria-label': 'PV generation and campus load over the last 24 hours', tabindex: '0' });
    this.chartTip = h('div', { class: 'chart-tip', hidden: true });
    this.chartTable = h('div', { class: 'chart-table', hidden: true });
    this.tableBtn = h('button', { type: 'button', class: 'icon-btn sm', 'aria-pressed': 'false', 'aria-label': 'Show the 24 h data as a table', title: 'Table view' }, icon('table'));
    this.tableBtn.addEventListener('click', () => {
      const on = this.tableBtn.getAttribute('aria-pressed') !== 'true';
      this.tableBtn.setAttribute('aria-pressed', String(on));
      this.chartTable.hidden = !on;
      this.chartSvg.style.display = on ? 'none' : '';
      this.renderChart(true);
    });
    const legend = h('div', { class: 'chart-legend' },
      h('span', {}, h('i', { class: 'lk', style: { background: C.pv } }), 'PV'),
      h('span', {}, h('i', { class: 'lk', style: { background: C.load } }), 'Load'));
    this.chartWrap = h('div', { class: 'chart-wrap' }, this.chartSvg, this.chartTip, this.chartTable);
    const chart = h('div', { class: 'chart' },
      h('div', { class: 'sub-title' }, h('span', { text: 'Last 24 h · kW' }), legend, this.tableBtn),
      this.chartWrap);

    this.body.append(this.flowBox, autarky, today, breakdown, chart);
    // widths arrive from the observers (after layout), never from reads inside update()
    new ResizeObserver((entries) => {
      const w = Math.round(entries[entries.length - 1].contentRect.width);
      if (w !== this.flowW) {
        this.flowW = w;
        this.layoutFlow();
      }
    }).observe(this.flowBox);
    new ResizeObserver((entries) => {
      const w = Math.round(entries[entries.length - 1].contentRect.width);
      if (w !== this.chartW) {
        this.chartW = w;
        this.renderChart(true);
      }
    }).observe(this.chartWrap);
    this.bindChartHover();
  }

  /* -------------------------------------------------------------- single-line power diagram */

  /**
   * Four columns hang off one busbar: sources on the left (PV, grid), storage and consumption on the
   * right (battery, campus load). Every column reads the same way: name, value, detail, node, feeder.
   * Dots run down a feeder into the bus when it supplies power and up out of it when it draws power.
   *
   * The moving dots are HTML strips animated with a CSS transform (compositor-only): the diagram is not
   * repainted on every animation frame. Their speed and size only change when the power changes enough.
   */
  layoutFlow() {
    const W = this.flowW;
    if (W < 160) return;
    const svg = this.flowSvg;
    svg.setAttribute('viewBox', `0 0 ${W} ${FLOW.H}`);
    svg.setAttribute('height', FLOW.H);
    const cols = ['pv', 'grid', 'batt', 'load'];
    const meta = {
      pv: { color: C.pv, icon: 'solar', label: 'Solar PV' },
      grid: { color: C.grid, icon: 'grid', label: 'Grid' },
      batt: { color: C.batt, icon: 'battery', label: 'Battery' },
      load: { color: C.load, icon: 'home', label: 'Campus load' },
    };
    const colX = (i) => (W * (i + 0.5)) / cols.length;
    const kids = [];
    const x0 = colX(0);
    const x1 = colX(cols.length - 1);
    kids.push(s('line', { x1: x0 - 14, x2: x1 + 14, y1: FLOW.busY, y2: FLOW.busY, class: 'fl-bus' }));
    this.nodeEls = {};
    for (const f of this.flowBox.querySelectorAll('.fl-feed')) f.remove();
    cols.forEach((key, i) => {
      const n = meta[key];
      const x = colX(i);
      const top = FLOW.nodeY + FLOW.R + (key === 'batt' ? 7 : 3);
      const track = s('line', { x1: x, y1: top, x2: x, y2: FLOW.busY - 2, class: 'fl-track', stroke: n.color });
      kids.push(track, s('circle', { cx: x, cy: FLOW.busY, r: 3.2, class: 'fl-tap', fill: n.color }));
      // the feeder window clips a dotted strip one period taller than itself, which slides by one period
      const strip = h('i', { style: { '--c': n.color } });
      const feed = h('span', { class: 'fl-feed', 'aria-hidden': 'true', style: { left: `${(x - 6).toFixed(1)}px`, top: `${top}px`, height: `${FLOW.busY - 2 - top}px` } }, strip);
      this.flowBox.append(feed);
      this.links[key] = { track, feed, strip, width: -1, dur: -1, dir: 0 };
      const g = s('g', { class: `fl-node fl-${key}`, transform: `translate(${x.toFixed(1)},0)` });
      const label = s('text', { x: 0, y: FLOW.labelY, 'text-anchor': 'middle', class: 'fl-label', text: n.label });
      const value = s('text', { x: 0, y: FLOW.valueY, 'text-anchor': 'middle', class: 'fl-value', text: '–' });
      const sub = s('text', { x: 0, y: FLOW.subY, 'text-anchor': 'middle', class: 'fl-sub', text: '' });
      g.append(label, value, sub);
      const node = s('g', { transform: `translate(0,${FLOW.nodeY})` });
      if (key === 'batt') {
        const circ = 2 * Math.PI * (FLOW.R + 4.5);
        this.battArc = s('circle', { r: FLOW.R + 4.5, class: 'fl-soc', transform: 'rotate(-90)', 'stroke-dasharray': `0 ${circ.toFixed(1)}` });
        this.battCirc = circ;
        this.battSocShown = -1;
        node.append(s('circle', { r: FLOW.R + 4.5, class: 'fl-soc-track' }), this.battArc);
      }
      node.append(s('circle', { r: FLOW.R, class: 'fl-disc', stroke: n.color }));
      const ic = icon(n.icon);
      ic.setAttribute('width', 20);
      ic.setAttribute('height', 20);
      ic.setAttribute('x', -10);
      ic.setAttribute('y', -10);
      ic.style.color = n.color;
      node.append(ic);
      g.append(node);
      kids.push(g);
      this.nodeEls[key] = { g, value, sub, label };
    });
    svg.replaceChildren(...kids);
    if (this.energy) this.updateFlow(this.energy);
  }

  /** Set feeder widths, speeds and directions from the current power values. */
  updateFlow(e) {
    if (!this.nodeEls) return;
    const plant = this.plant(e);
    const pv = Math.max(0, num(e.pv_kw, 0));
    const load = Math.max(0, num(e.load_kw, 0));
    const grid = num(e.grid_kw, 0);
    const batt = num(e.batt_kw, 0);
    const soc = clamp(num(e.batt_soc, 0), 0, 1);
    // dir +1: towards the bus (supplying), -1: away from it (consuming)
    const flows = { pv: [pv, 1], load: [load, -1], grid: [Math.abs(grid), grid >= 0 ? 1 : -1], batt: [Math.abs(batt), batt <= 0 ? 1 : -1] };
    for (const [key, [kw, dir]] of Object.entries(flows)) {
      const l = this.links[key];
      if (!l) continue;
      const active = kw > 0.3;
      const level = Math.sqrt(clamp(kw / 160, 0, 1));
      // widths in 0.5 px steps: a value that wobbles every snapshot does not repaint the diagram
      const width = active ? Math.round((1.6 + 5.4 * level) * 2) / 2 : 1.2;
      if (width !== l.width) {
        l.width = width;
        l.track.setAttribute('stroke-width', (width + 1.5).toFixed(1));
        setStyle(l.strip, '--d', `${Math.max(2.5, width + 1).toFixed(1)}px`);
      }
      setStyle(l.feed, 'display', active ? '' : 'none');
      l.track.classList.toggle('is-idle', !active);
      if (active) {
        // speed 14..84 px/s; the duration is one dot period. Only notable changes restart the animation.
        const dur = DOT_PERIOD / (14 + 70 * level);
        if (l.dur < 0 || Math.abs(dur - l.dur) / l.dur > 0.12) {
          l.dur = dur;
          setStyle(l.strip, 'animationDuration', `${dur.toFixed(3)}s`);
        }
        if (dir !== l.dir) {
          l.dir = dir;
          setStyle(l.strip, 'animationDirection', dir > 0 ? 'normal' : 'reverse');
        }
      }
    }
    const n = this.nodeEls;
    setText(n.pv.value, `${fmt(pv, 1)} kW`);
    setText(n.pv.sub, `${fmt((pv / plant.pvKwp) * 100, 0)} % of peak`);
    setText(n.load.value, `${fmt(load, 1)} kW`);
    setText(n.load.sub, load > 0.5 ? `${fmt((Math.min(pv, load) / load) * 100, 0)} % from solar` : 'campus demand');
    const islanded = e.grid_ok === false;
    setText(n.grid.value, islanded ? 'offline' : `${fmtSigned(grid, 1)} kW`);
    setText(n.grid.sub, islanded ? 'island mode' : grid > 0.3 ? 'import' : grid < -0.3 ? 'export' : 'balanced');
    n.grid.g.classList.toggle('is-down', islanded);
    setText(n.batt.value, `${fmtSigned(batt, 1)} kW`);
    setText(n.batt.sub, `${fmt(soc * 100, 0)} % · ${batt > 0.3 ? 'charging' : batt < -0.3 ? 'discharging' : 'standby'}`);
    if (this.battArc) {
      const shown = Math.round(soc * 200) / 200; // half-percent steps
      if (shown !== this.battSocShown) {
        this.battSocShown = shown;
        this.battArc.setAttribute('stroke-dasharray', `${(this.battCirc * shown).toFixed(1)} ${this.battCirc.toFixed(1)}`);
      }
      this.battArc.classList.toggle('is-low', soc < 0.2);
    }
    setAttr(this.flowSvg, 'aria-label', `Campus power flows: PV ${fmt(pv, 1)} kW, load ${fmt(load, 1)} kW, grid ${islanded ? 'offline' : `${fmtSigned(grid, 1)} kW`}, battery ${fmtSigned(batt, 1)} kW at ${fmt(soc * 100, 0)} %`);
  }

  /* -------------------------------------------------------------- snapshot */

  update(state) {
    const e = state.energy || {};
    const t = state.today || {};
    this.energy = e;
    this.updateFlow(e);
    setHidden(this.gridBadge, e.grid_ok !== false);
    const plant = this.plant(e);
    setText(this.note, `${fmtInt(plant.pvKwp)} kWp PV · ${fmtInt(plant.battKwh)} kWh battery`);

    const loadKwh = num(t.load_kwh, null);
    const imp = num(t.import_kwh, null);
    const autarky = isNum(loadKwh) && loadKwh > 0.5 && isNum(imp) ? clamp(1 - imp / loadKwh, 0, 1) : null;
    const tl = this.tiles;
    setText(this.autarkyVal, isNum(autarky) ? `${fmt(autarky * 100, 0)} %` : '–');
    // a scaleX transform animates on the compositor (no layout per frame)
    setStyle(this.autarkyFill, 'transform', `scaleX(${isNum(autarky) ? (Math.round(autarky * 200) / 200).toFixed(3) : 0})`);
    setAttr(this.autarkyBar, 'aria-valuenow', isNum(autarky) ? String(Math.round(autarky * 100)) : '0');
    setText(tl.pv.v, fmtInt(t.pv_kwh));
    setText(tl.pv.u, 'kWh');
    setText(tl.pv.sub, `export ${fmtInt(t.export_kwh)} kWh`);
    setText(tl.load.v, fmtInt(t.load_kwh));
    setText(tl.load.u, 'kWh');
    setText(tl.load.sub, `import ${fmtInt(t.import_kwh)} kWh`);
    setText(tl.co2.v, fmtInt(t.co2_kg));
    setText(tl.co2.u, 'kg');
    setText(tl.co2.sub, '0.38 kg/kWh');
    setAttr(tl.co2.sub, 'title', 'Grid emission factor 0.38 kg CO₂ per kWh imported');
    const hpOn = isNum(e.hp_kw) && e.hp_kw > 0.05;
    setText(tl.hp.v, isNum(e.hp_kw) ? fmt(e.hp_kw, 1) : '–');
    setText(tl.hp.u, 'kW');
    setText(tl.hp.sub, `COP ${fmt(e.cop, 1)} · ${hpOn ? `heat ${fmt(e.heat_kw, 0)} kW` : 'idle'}`);

    // load breakdown: shares are written only when they move by more than 0.4 % (no per-snapshot layout)
    const load = Math.max(0, num(e.load_kw, 0));
    let known = 0;
    const values = PARTS.map((p) => {
      const v = Math.max(0, num(p.get(e), 0));
      known += v;
      return [p.key, v];
    });
    values.push(['other', Math.max(0, load - known)]);
    const total = Math.max(load, known, 0.001);
    const aria = [];
    for (const [key, v] of values) {
      const part = this.breakParts.get(key);
      const share = v / total;
      if (Math.abs(share - part.share) > 0.004) {
        part.share = share;
        part.seg.style.flexGrow = share > 0.004 ? share.toFixed(4) : '0';
        part.seg.style.display = share > 0.004 ? '' : 'none';
      }
      setText(part.val, v >= 0.05 ? `${fmt(v, v >= 10 ? 0 : 1)} kW` : '0 kW');
      part.item.classList.toggle('is-zero', v < 0.05);
      aria.push(`${key} ${fmt(v, 1)} kW`);
    }
    setAttr(this.breakBar, 'aria-label', `Load breakdown: ${aria.join(', ')}`);
    setText(this.breakTitle, `${fmt(load, 1)} kW total`);

    this.live = { pv: num(e.pv_kw), load: num(e.load_kw), grid: num(e.grid_kw), local: state.clock && state.clock.local };
    if (!this.lastLiveDraw || performance.now() - this.lastLiveDraw > 2000) {
      this.lastLiveDraw = performance.now();
      this.renderChart(false);
    }
  }

  setHistory(history) {
    this.history = history && typeof history === 'object' ? history : null;
    this.renderChart(true);
  }

  /* -------------------------------------------------------------- 24 h chart */

  /** Build the plotted series: minutes since the first sample (unwrapped across midnight). */
  series() {
    const hst = this.history || {};
    const t = Array.isArray(hst.t) ? hst.t : [];
    const pv = Array.isArray(hst.pv_kw) ? hst.pv_kw : [];
    const load = Array.isArray(hst.load_kw) ? hst.load_kw : [];
    const grid = Array.isArray(hst.grid_kw) ? hst.grid_kw : [];
    const pts = [];
    let offset = 0;
    let prev = null;
    for (let i = 0; i < t.length; i++) {
      let m = hhmmToMinutes(t[i]);
      if (m === null) continue;
      if (prev !== null && m + offset < prev - 1) offset += 1440;
      m += offset;
      prev = m;
      pts.push({ m, label: t[i], pv: num(pv[i]), load: num(load[i]), grid: num(grid[i]) });
    }
    // live tail from the stream
    const live = this.live;
    if (live && pts.length && typeof live.local === 'string') {
      const mm = /T(\d{2}):(\d{2})/.exec(live.local);
      if (mm) {
        let m = +mm[1] * 60 + +mm[2] + offset;
        if (m < prev - 1) m += 1440;
        if (m > prev && m - prev <= 30) pts.push({ m, label: `${mm[1]}:${mm[2]}`, pv: live.pv, load: live.load, grid: live.grid, live: true });
      }
    }
    return pts;
  }

  /** Split a series into runs of consecutive samples (numeric value, no gap longer than MAX_GAP_MIN). */
  static runs(vis, key) {
    const out = [];
    let run = [];
    let last = null;
    for (const p of vis) {
      const ok = isNum(p[key]);
      if (!ok || (last && p.m - last.m > MAX_GAP_MIN)) {
        if (run.length) out.push(run);
        run = [];
      }
      if (ok) {
        run.push(p);
        last = p;
      } else {
        last = null;
      }
    }
    if (run.length) out.push(run);
    return out;
  }

  renderChart(force) {
    const W = this.chartW;
    if (W < 120) return;
    const H = 128;
    const pts = this.series();
    if (!this.chartTable.hidden) {
      this.renderTable(pts);
      return;
    }
    const sig = `${W}|${pts.length}|${pts.length ? pts[pts.length - 1].m : 0}|${pts.length ? pts[pts.length - 1].pv : 0}`;
    if (!force && sig === this.chartSig) return;
    this.chartSig = sig;
    const svg = this.chartSvg;
    svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    svg.setAttribute('height', H);
    const m = { l: 34, r: 58, t: 10, b: 22 };
    const pw = W - m.l - m.r;
    const ph = H - m.t - m.b;
    if (pts.length < 2) {
      svg.replaceChildren(s('text', { x: W / 2, y: H / 2, 'text-anchor': 'middle', class: 'chart-empty', text: 'Collecting data · one sample every 5 campus minutes' }));
      this.plot = null;
      return;
    }
    const last = pts[pts.length - 1].m;
    const x1 = Math.max(pts[0].m + 1440, last);
    const x0 = x1 - 1440;
    const vis = pts.filter((p) => p.m >= x0);
    let ymax = 10;
    for (const p of vis) ymax = Math.max(ymax, num(p.pv, 0), num(p.load, 0));
    const step = niceStep(ymax, 3);
    const yTop = Math.ceil((ymax * 1.05) / step) * step;
    const X = (mm) => m.l + ((mm - x0) / (x1 - x0)) * pw;
    const Y = (v) => m.t + ph - (clamp(v, 0, yTop) / yTop) * ph;
    const kids = [];
    // grid lines + y ticks
    for (let v = 0; v <= yTop + 1e-6; v += step) {
      kids.push(s('line', { x1: m.l, x2: m.l + pw, y1: Y(v), y2: Y(v), class: v === 0 ? 'ax-base' : 'ax-grid' }),
        s('text', { x: m.l - 6, y: Y(v) + 3.5, 'text-anchor': 'end', class: 'ax-label', text: fmtInt(v) }));
    }
    // x ticks every 3 h (labels every 6 h when narrow)
    const every = pw < 260 ? 360 : 180;
    for (let t = Math.ceil(x0 / every) * every; t <= x1; t += every) {
      const hh = ((t / 60) % 24 + 24) % 24;
      kids.push(s('line', { x1: X(t), x2: X(t), y1: m.t + ph, y2: m.t + ph + 4, class: 'ax-tick' }),
        s('text', { x: X(t), y: H - 6, 'text-anchor': 'middle', class: 'ax-label', text: `${pad2(Math.round(hh))}:00` }));
    }
    // lines (and the PV area) break where samples are missing: never bridge a jump in time
    const linePath = (run, key) => run.map((p, i) => `${i ? 'L' : 'M'}${X(p.m).toFixed(1)} ${Y(p[key]).toFixed(1)}`).join('');
    const pvRuns = EnergyCard.runs(vis, 'pv');
    const loadRuns = EnergyCard.runs(vis, 'load');
    for (const run of pvRuns) {
      if (run.length < 2) continue;
      const a = run[0];
      const b = run[run.length - 1];
      kids.push(s('path', { d: `${linePath(run, 'pv')}L${X(b.m).toFixed(1)} ${Y(0)}L${X(a.m).toFixed(1)} ${Y(0)}Z`, class: 'ln-area', fill: C.pv }));
    }
    const dPv = pvRuns.map((r) => linePath(r, 'pv')).join('');
    const dLoad = loadRuns.map((r) => linePath(r, 'load')).join('');
    kids.push(s('path', { d: dPv, class: 'ln', stroke: C.pv }), s('path', { d: dLoad, class: 'ln', stroke: C.load }));
    // single isolated samples still show as dots
    for (const [runs, color, key] of [[pvRuns, C.pv, 'pv'], [loadRuns, C.load, 'load']]) {
      for (const r of runs) if (r.length === 1) kids.push(s('circle', { cx: X(r[0].m), cy: Y(r[0][key]), r: 1.8, fill: color }));
    }
    // end dots + direct labels (nudged apart if they would collide)
    const end = vis[vis.length - 1];
    const ends = [];
    if (isNum(end.pv)) ends.push({ y: Y(end.pv), color: C.pv, text: `PV ${fmt(end.pv, 0)}` });
    if (isNum(end.load)) ends.push({ y: Y(end.load), color: C.load, text: `Load ${fmt(end.load, 0)}` });
    const ex = X(end.m);
    kids.push(s('line', { x1: ex, x2: ex, y1: m.t, y2: m.t + ph, class: 'ax-now' }));
    const collide = ends.length === 2 && Math.abs(ends[0].y - ends[1].y) < 13;
    if (collide) {
      const mid = (ends[0].y + ends[1].y) / 2;
      const up = ends[0].y <= ends[1].y ? 0 : 1;
      ends[up].ly = mid - 7;
      ends[1 - up].ly = mid + 7;
    }
    for (const e2 of ends) {
      const ly = clamp(e2.ly !== undefined ? e2.ly : e2.y, m.t + 4, m.t + ph);
      if (e2.ly !== undefined) kids.push(s('line', { x1: ex + 5, y1: e2.y, x2: ex + 9, y2: ly, class: 'leader' }));
      kids.push(s('circle', { cx: ex, cy: e2.y, r: 4, class: 'ln-dot', fill: e2.color }),
        s('text', { x: ex + 10, y: ly + 3.5, class: 'ln-end', text: e2.text }));
    }
    this.hoverLine = s('line', { x1: 0, x2: 0, y1: m.t, y2: m.t + ph, class: 'ax-cross', visibility: 'hidden' });
    this.hoverDots = [s('circle', { r: 4, class: 'ln-dot', fill: C.pv, visibility: 'hidden' }), s('circle', { r: 4, class: 'ln-dot', fill: C.load, visibility: 'hidden' })];
    kids.push(this.hoverLine, ...this.hoverDots);
    svg.replaceChildren(...kids);
    this.plot = { vis, X, Y, x0, x1, m, pw, ph };
    // a redraw while the reader is hovering keeps the crosshair where it was
    if (this.hoverIdx !== null && this.hoverIdx !== undefined && this.showHover) this.showHover(this.hoverIdx);
  }

  renderTable(pts) {
    const hourly = pts.filter((p, i) => i === pts.length - 1 || /:00$/.test(p.label));
    const sig = hourly.map((p) => p.label + p.pv).join('|');
    if (sig === this.tableSig) return;
    this.tableSig = sig;
    const rows = hourly.slice(-24).reverse().map((p) => h('tr', {},
      h('td', { text: p.label }), h('td', { text: fmt(p.pv, 1) }), h('td', { text: fmt(p.load, 1) }), h('td', { text: fmtSigned(p.grid, 1) })));
    this.chartTable.replaceChildren(h('table', {},
      h('thead', {}, h('tr', {}, h('th', { text: 'Time' }), h('th', { text: 'PV kW' }), h('th', { text: 'Load kW' }), h('th', { text: 'Grid kW' }))),
      h('tbody', {}, rows.length ? rows : h('tr', {}, h('td', { colspan: 4, text: 'No samples yet' })))));
  }

  bindChartHover() {
    const svg = this.chartSvg;
    this.hoverIdx = null;
    const show = (i) => {
      const p = this.plot;
      if (!p || !p.vis.length) return;
      const idx = clamp(i, 0, p.vis.length - 1);
      this.hoverIdx = idx;
      const pt = p.vis[idx];
      const x = p.X(pt.m);
      this.hoverLine.setAttribute('x1', x);
      this.hoverLine.setAttribute('x2', x);
      this.hoverLine.setAttribute('visibility', 'visible');
      [['pv', 0], ['load', 1]].forEach(([key, k]) => {
        const dot = this.hoverDots[k];
        if (isNum(pt[key])) {
          dot.setAttribute('cx', x);
          dot.setAttribute('cy', p.Y(pt[key]));
          dot.setAttribute('visibility', 'visible');
        } else dot.setAttribute('visibility', 'hidden');
      });
      this.chartTip.replaceChildren(
        h('div', { class: 'ct-time', text: pt.live ? `${pt.label} (now)` : pt.label }),
        h('div', { class: 'ct-row' }, h('i', { class: 'lk', style: { background: C.pv } }), h('b', { text: `${fmt(pt.pv, 1)} kW` }), h('span', { text: 'PV' })),
        h('div', { class: 'ct-row' }, h('i', { class: 'lk', style: { background: C.load } }), h('b', { text: `${fmt(pt.load, 1)} kW` }), h('span', { text: 'Load' })),
        h('div', { class: 'ct-row' }, h('i', { class: 'lk lk-muted' }), h('b', { text: `${fmtSigned(pt.grid, 1)} kW` }), h('span', { text: 'Grid' })));
      this.chartTip.hidden = false;
      const tw = this.chartTip.offsetWidth;
      const left = x + 12 + tw > this.chartW ? x - tw - 12 : x + 12;
      this.chartTip.style.transform = `translate(${Math.max(0, left)}px, 6px)`;
    };
    this.showHover = show;
    const hide = () => {
      this.hoverIdx = null;
      this.chartTip.hidden = true;
      if (this.hoverLine) this.hoverLine.setAttribute('visibility', 'hidden');
      (this.hoverDots || []).forEach((d) => d.setAttribute('visibility', 'hidden'));
    };
    svg.addEventListener('pointermove', (ev) => {
      const p = this.plot;
      if (!p) return;
      const box = svg.getBoundingClientRect();
      const px = ((ev.clientX - box.left) / box.width) * (svg.viewBox.baseVal.width || box.width);
      const mm = p.x0 + ((px - p.m.l) / p.pw) * (p.x1 - p.x0);
      let best = 0;
      let bd = Infinity;
      p.vis.forEach((pt, i) => {
        const d = Math.abs(pt.m - mm);
        if (d < bd) { bd = d; best = i; }
      });
      show(best);
    });
    svg.addEventListener('pointerleave', hide);
    svg.addEventListener('blur', hide);
    svg.addEventListener('keydown', (ev) => {
      const p = this.plot;
      if (!p) return;
      if (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') {
        ev.preventDefault();
        show((this.hoverIdx === null ? p.vis.length - 1 : this.hoverIdx) + (ev.key === 'ArrowLeft' ? -1 : 1));
      } else if (ev.key === 'Escape') hide();
    });
    svg.addEventListener('focus', () => {
      if (this.plot) show(this.plot.vis.length - 1);
    });
  }
}
