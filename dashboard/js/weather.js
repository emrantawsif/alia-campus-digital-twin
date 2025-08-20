/**
 * weather.js - "Weather & sky" card: current conditions, wind compass, sensor tiles and a sun-path
 * widget computed for Weiherhammer. The weather-engine controls (story / random / live / manual and
 * the eight manual conditions) live in a popover behind the source badge, so the card stays compact.
 *
 * Layout reads are never done during a snapshot update: the sun-path width comes from a ResizeObserver.
 */

import { h, s, byId, setText, setAttr, setClass, setHidden, isNum, num, clamp, fmt, fmtInt, humanize, compass16, parseCampusTime } from './util.js';
import { icon, setWeatherIcon, weatherIcon, WEATHER_CONDITIONS } from './icons.js';
import { bindPopover } from './ui.js';

const MODES = [['story', 'Story'], ['random', 'Random'], ['live', 'Live'], ['manual', 'Manual']];
const MODE_HINT = {
  story: 'Scripted showcase day: fog, sun, afternoon thunderstorm, clear night',
  random: 'Seeded Markov weather with smooth transitions',
  live: 'Current conditions at the real ALIA-Areal (Open-Meteo)',
  manual: 'Holds the condition you pick below',
};
const RAD = Math.PI / 180;

/* sun-path plot: azimuth 30..330 deg across, elevation -14..68 deg up */
const SP = { H: 84, AZ0: 30, AZ1: 330, EL0: -14, EL1: 68, padX: 14, top: 6, bottom: 20 };

function uvCategory(uv) {
  if (!isNum(uv)) return null;
  if (uv < 3) return ['Low', 'ok'];
  if (uv < 6) return ['Moderate', 'info'];
  if (uv < 8) return ['High', 'warn'];
  if (uv < 11) return ['Very high', 'alarm'];
  return ['Extreme', 'alarm'];
}

function pmCategory(pm) {
  if (!isNum(pm)) return null;
  if (pm <= 15) return ['Good', 'ok'];
  if (pm <= 35) return ['Moderate', 'warn'];
  return ['Poor', 'alarm'];
}

function fmtVisibility(m) {
  if (!isNum(m)) return ['–', ''];
  if (m >= 10000) return [fmt(m / 1000, 0), 'km'];
  if (m >= 1000) return [fmt(m / 1000, 1), 'km'];
  return [fmtInt(m), 'm'];
}

/** Sun elevation/azimuth (degrees, azimuth from north) for an hour angle, latitude and declination. */
function sunAt(hourAngleDeg, latDeg, declDeg) {
  const H = hourAngleDeg * RAD;
  const lat = latDeg * RAD;
  const dec = declDeg * RAD;
  const el = Math.asin(Math.sin(lat) * Math.sin(dec) + Math.cos(lat) * Math.cos(dec) * Math.cos(H));
  const az = Math.atan2(Math.sin(H), Math.cos(H) * Math.sin(lat) - Math.tan(dec) * Math.cos(lat));
  return { el: el / RAD, az: (az / RAD + 180 + 360) % 360 };
}

export class WeatherCard {
  constructor(ctx) {
    this.ctx = ctx;
    this.root = byId('card-weather');
    this.body = this.root.querySelector('.card-body');
    this.sourceBtn = byId('wx-source');
    this.flashBadge = byId('wx-lightning');
    this.windAngle = null;
    this.shownAngle = null;
    this.sunW = 0;
    this.build();
    this.buildEngine();
  }

  build() {
    const tile = (key, ic, label) => {
      const v = h('span', { class: 'tile-v' });
      const u = h('span', { class: 'tile-u' });
      const q = h('span', { class: 'tile-q' });
      const node = h('div', { class: 'tile', 'data-key': key },
        h('div', { class: 'tile-k' }, icon(ic), h('span', { text: label })), h('div', { class: 'tile-val' }, v, u), q);
      this.tiles[key] = { v, u, q };
      return node;
    };
    this.tiles = {};
    this.iconHost = h('div', { class: 'wx-big-icon' });
    this.tempV = h('span', { class: 'wx-temp-v', text: '–' });
    this.condEl = h('div', { class: 'wx-cond', text: '–' });
    this.subEl = h('div', { class: 'wx-sub' });

    // wind compass (meteorological: the dot marks where the wind comes FROM, the head where it goes).
    // The arrow is its own <svg> box, so turning it is a compositor-only transform.
    const ticks = [];
    for (let i = 0; i < 16; i++) {
      const a = i * 22.5 * RAD;
      const r0 = i % 4 === 0 ? 27 : 30;
      ticks.push(`M${(Math.sin(a) * r0).toFixed(2)} ${(-Math.cos(a) * r0).toFixed(2)}L${(Math.sin(a) * 33).toFixed(2)} ${(-Math.cos(a) * 33).toFixed(2)}`);
    }
    const letters = [['N', 0, -18.5], ['E', 18.5, 0], ['S', 0, 18.5], ['W', -18.5, 0]]
      .map(([t, x, y]) => s('text', { x, y: y + 3.6, 'text-anchor': 'middle', class: `cmp-letter${t === 'N' ? ' n' : ''}`, text: t }));
    const face = s('svg', { viewBox: '-40 -40 80 80', class: 'compass-face', 'aria-hidden': 'true' },
      s('circle', { r: 34, class: 'cmp-ring' }), s('path', { d: ticks.join(''), class: 'cmp-ticks' }), ...letters);
    this.windArrow = s('svg', { viewBox: '-40 -40 80 80', class: 'compass-arrow', 'aria-hidden': 'true' },
      s('line', { x1: 0, y1: -24, x2: 0, y2: 16, class: 'cmp-shaft' }),
      s('path', { d: 'M0 24 L-6 12 L6 12 Z', class: 'cmp-head' }),
      s('circle', { cx: 0, cy: -27, r: 3.2, class: 'cmp-from' }));
    this.compass = h('div', { class: 'compass', role: 'img', 'aria-label': 'Wind direction' }, face, this.windArrow);
    this.windV = h('b', { text: '–' });
    this.windGust = h('span');
    this.windFrom = h('span');
    this.windS = h('div', { class: 'wx-wind-s' }, this.windGust, this.windFrom);

    const now = h('div', { class: 'wx-now' },
      this.iconHost,
      h('div', { class: 'wx-main' },
        h('div', { class: 'wx-temp' }, this.tempV, h('span', { class: 'wx-temp-u', text: '°C' })),
        this.condEl, this.subEl),
      h('div', { class: 'wx-wind' }, this.compass,
        h('div', { class: 'wx-wind-txt' }, h('div', { class: 'wx-wind-v' }, this.windV, h('span', { text: ' m/s' })), this.windS)));

    const grid = h('div', { class: 'tile-grid wx-grid' },
      tile('rh', 'drop', 'Humidity'), tile('precip', 'umbrella', 'Precip.'), tile('pressure', 'gauge', 'Pressure'),
      tile('ghi', 'sun', 'Irradiance'), tile('uv', 'uv', 'UV index'), tile('pm', 'particles', 'PM2.5'),
      tile('vis', 'eye', 'Visibility'), tile('cloud', 'cloud', 'Cloud cover'));

    // sun path: static layer (rebuilt per width / day) + moving sun and moon (attributes only)
    this.sunSvg = s('svg', { class: 'sunpath-svg', role: 'img', 'aria-label': 'Sun path today' });
    this.sunStatic = s('g');
    this.sunDrop = s('line', { class: 'sp-drop' });
    this.sunGlow = s('circle', { r: 11, class: 'sp-sun-glow' });
    this.sunDot = s('circle', { r: 5.5, class: 'sp-sun' });
    this.sunGroup = s('g', { class: 'sp-sun-g', visibility: 'hidden' }, this.sunDrop, this.sunGlow, this.sunDot);
    this.moonLit = s('path', { class: 'sp-moon-lit' });
    this.moonGroup = s('g', { class: 'sp-moon', visibility: 'hidden' }, s('circle', { r: 5, class: 'sp-moon-disk' }), this.moonLit);
    this.sunSvg.append(this.sunStatic, this.moonGroup, this.sunGroup);
    this.sunReadout = h('div', { class: 'sun-readout' });
    this.sunTxt = h('span');
    this.moonTxt = h('span');
    this.sunReadout.append(h('span', { class: 'sr-item' }, icon('sun'), this.sunTxt), h('span', { class: 'sr-item' }, icon('moon'), this.moonTxt));
    const sun = h('div', { class: 'sunpath' }, this.sunSvg, this.sunReadout);
    this.groundRow = h('div', { class: 'chip-row wx-ground' });

    this.body.append(now, grid, sun, this.groundRow);
    new ResizeObserver((entries) => {
      const w = Math.round(entries[entries.length - 1].contentRect.width);
      if (w !== this.sunW) {
        this.sunW = w;
        this.drawSunPath(true);
      }
    }).observe(this.sunSvg);
  }

  /** Weather-engine popover: mode + manual conditions (each with its name, not icon-only). */
  buildEngine() {
    const pop = byId('wx-pop');
    this.modeSeg = h('div', { class: 'seg seg-sm seg-fill', role: 'group', 'aria-label': 'Weather mode' });
    for (const [mode, label] of MODES) {
      const b = h('button', { type: 'button', 'data-mode': mode, 'aria-pressed': 'false', title: MODE_HINT[mode] }, label);
      b.addEventListener('click', () => {
        const cmd = { cmd: 'weather', mode };
        if (mode === 'manual' && this.lastCondition) cmd.condition = this.lastCondition;
        this.pendingMode = { mode, until: performance.now() + 2500 };
        this.renderMode(mode, this.lastCondition);
        this.ctx.command(cmd, `Weather: ${label}`, MODE_HINT[mode]);
      });
      this.modeSeg.append(b);
    }
    this.modeHint = h('div', { class: 'wx-mode-hint' });
    this.condGrid = h('div', { class: 'wx-cond-grid', role: 'group', 'aria-label': 'Set the weather manually' });
    for (const [key, label] of WEATHER_CONDITIONS) {
      const b = h('button', { type: 'button', class: 'wx-cond-btn', 'data-cond': key, 'aria-pressed': 'false', title: `Hold ${label.toLowerCase()} (manual mode)` },
        weatherIcon(key, false), h('span', { class: 'wx-cond-name', text: label }));
      b.addEventListener('click', () => {
        this.pendingMode = { mode: 'manual', cond: key, until: performance.now() + 2500 };
        this.renderMode('manual', key);
        this.ctx.command({ cmd: 'weather', mode: 'manual', condition: key }, `Weather: ${label}`, 'Manual condition: sky, sensors and energy follow');
      });
      this.condGrid.append(b);
    }
    pop.append(
      h('div', { class: 'pop-title', text: 'Weather engine' }),
      this.modeSeg, this.modeHint,
      h('div', { class: 'pop-title pop-title-2', text: 'Manual condition' }),
      this.condGrid);
    this.popover = bindPopover(this.sourceBtn, pop);
  }

  update(state) {
    const w = state.weather || {};
    const clock = state.clock || {};
    this.weather = w;
    this.clock = clock;
    this.lastCondition = w.condition;
    const night = clock.daylight === false || (isNum(w.sun_el) && w.sun_el < -0.8);
    setWeatherIcon(this.iconHost, w.condition, night);
    setText(this.tempV, isNum(w.temp_c) ? fmt(w.temp_c, 1) : '–');
    setText(this.condEl, humanize(w.condition));
    const feels = [];
    if (isNum(w.rain_today_mm)) feels.push(`Rain today ${fmt(w.rain_today_mm, 1)} mm`);
    if (isNum(w.temp_day_mean_c)) feels.push(`day mean ${fmt(w.temp_day_mean_c, 1)} °C`);
    setText(this.subEl, feels.join(' · '));

    // source badge (opens the engine popover)
    const src = String(w.source || w.mode || 'unknown');
    const srcKey = src.startsWith('live') ? 'live' : src;
    setText(this.sourceBtn.querySelector('.src-text'), src.startsWith('live') ? 'Live · Open-Meteo' : humanize(src));
    setAttr(this.sourceBtn, 'data-src', srcKey);
    setAttr(this.sourceBtn, 'title', w.live_error ? `Live weather unavailable: ${w.live_error} · change the weather engine` : `Weather source: ${src} · change the weather engine`);
    setHidden(this.flashBadge, !w.lightning);

    // wind: unwrap the angle so the arrow always turns the short way; small jitters are not animated
    if (isNum(w.wind_dir)) {
      if (this.windAngle === null) this.windAngle = w.wind_dir;
      else this.windAngle += ((((w.wind_dir - this.windAngle) % 360) + 540) % 360) - 180;
      if (this.shownAngle === null || Math.abs(this.windAngle - this.shownAngle) >= 2) {
        this.shownAngle = this.windAngle;
        this.windArrow.style.transform = `rotate(${this.windAngle.toFixed(1)}deg)`;
      }
      setAttr(this.compass, 'aria-label', `Wind from ${compass16(w.wind_dir)} (${Math.round(w.wind_dir)} degrees)`);
    }
    setText(this.windV, isNum(w.wind_ms) ? fmt(w.wind_ms, 1) : '–');
    setText(this.windGust, `gust ${fmt(w.gust_ms, 1)} m/s`);
    setText(this.windFrom, `from ${compass16(w.wind_dir)}${isNum(w.wind_dir) ? ` ${Math.round(w.wind_dir)}°` : ''}`);

    const t = this.tiles;
    const put = (key, value, unit, q) => {
      setText(t[key].v, value);
      setText(t[key].u, unit);
      setText(t[key].q, q ? q[0] : '');
      setClass(t[key].q, `tile-q${q ? ` q-${q[1]}` : ''}`);
    };
    put('rh', fmt(w.rh, 0), '%');
    put('precip', fmt(w.precip_mm_h, 1), 'mm/h', isNum(w.precip_mm_h) && w.precip_mm_h > 0.05 ? [w.precip_mm_h > 8 ? 'Heavy' : 'Wet', w.precip_mm_h > 8 ? 'warn' : 'info'] : null);
    put('pressure', fmt(w.pressure_hpa, 0), 'hPa');
    put('ghi', fmtInt(w.ghi_wm2), 'W/m²');
    put('uv', fmt(w.uv_index, 1), '', uvCategory(w.uv_index));
    put('pm', fmt(w.pm25, 1), 'µg/m³', pmCategory(w.pm25));
    const [vv, vu] = fmtVisibility(w.visibility_m);
    put('vis', vv, vu, isNum(w.visibility_m) && w.visibility_m < 1000 ? ['Low', 'warn'] : null);
    put('cloud', isNum(w.cloud) ? fmt(w.cloud * 100, 0) : '–', '%');

    // ground state chips (only what is noteworthy)
    const chips = [];
    if (isNum(w.wetness) && w.wetness > 0.05) chips.push(['drop', `Ground wet ${fmt(w.wetness * 100, 0)} %`]);
    if (isNum(w.snow_cm) && w.snow_cm > 0.05) chips.push(['cloud', `Snow ${fmt(w.snow_cm, 1)} cm`]);
    if (isNum(w.pond_level_m) && w.pond_level_m > 0.005) chips.push(['water', `Pond +${fmt(w.pond_level_m * 100, 0)} cm`]);
    if (w.mode === 'live' && w.live_error) chips.push(['alert', 'Live feed offline, using story']);
    const sig = chips.map((c) => c[1]).join('|');
    if (sig !== this.groundSig) {
      this.groundSig = sig;
      this.groundRow.replaceChildren(...chips.map(([ic, text]) => h('span', { class: 'chip-static' }, icon(ic), text)));
      setHidden(this.groundRow, !chips.length);
    }

    let mode = w.mode || 'story';
    let cond = w.condition;
    if (this.pendingMode && performance.now() < this.pendingMode.until && (mode !== this.pendingMode.mode || (this.pendingMode.cond && cond !== this.pendingMode.cond))) {
      mode = this.pendingMode.mode;
      cond = this.pendingMode.cond || cond;
    } else {
      this.pendingMode = null;
    }
    this.renderMode(mode, cond);
    this.drawSunPath(false);
  }

  renderMode(mode, cond) {
    for (const b of this.modeSeg.children) setAttr(b, 'aria-pressed', String(b.dataset.mode === mode));
    for (const b of this.condGrid.children) setAttr(b, 'aria-pressed', String(mode === 'manual' && b.dataset.cond === cond));
    setText(this.modeHint, MODE_HINT[mode] || '');
  }

  /* -------------------------------------------------------------- sun path */

  geometry() {
    const W = this.sunW;
    const x = (az) => SP.padX + ((az - SP.AZ0) / (SP.AZ1 - SP.AZ0)) * (W - 2 * SP.padX);
    const y = (el) => SP.top + ((SP.EL1 - el) / (SP.EL1 - SP.EL0)) * (SP.H - SP.top - SP.bottom);
    return { W, x, y, yH: y(0) };
  }

  /** Today's sun path in azimuth/elevation space; the static part is rebuilt only per width and day. */
  drawSunPath(force) {
    const W = this.sunW;
    if (W < 60) return;
    const w = this.weather || {};
    const clock = this.clock || {};
    const ms = parseCampusTime(clock.local);
    const date = ms !== null ? new Date(ms) : new Date();
    const doy = Math.floor((Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate()) - Date.UTC(date.getUTCFullYear(), 0, 0)) / 86400000);
    const lat = num(this.ctx.campus && this.ctx.campus.geo && this.ctx.campus.geo.lat, 49.63);
    const staticKey = `${W}|${doy}|${clock.sunrise}|${clock.sunset}`;
    const g = this.geometry();
    if (force || staticKey !== this.sunStaticKey) {
      this.sunStaticKey = staticKey;
      this.buildSunStatic(g, lat, 23.44 * Math.sin((2 * Math.PI * (284 + doy)) / 365), clock);
    }
    // moving parts: sun (always) and moon (only above the horizon)
    if (isNum(w.sun_az) && isNum(w.sun_el)) {
      const up = w.sun_el > 0;
      const sx = g.x(clamp(w.sun_az, SP.AZ0, SP.AZ1));
      // below the horizon the sun rests just under the line instead of sinking into the azimuth labels
      const sy = up ? g.y(clamp(w.sun_el, 0, SP.EL1)) : g.yH + 5;
      const key = `${sx.toFixed(1)}|${sy.toFixed(1)}|${up}`;
      if (key !== this.sunPosKey) {
        this.sunPosKey = key;
        setAttr(this.sunGroup, 'visibility', 'visible');
        setAttr(this.sunDrop, 'x1', sx.toFixed(1));
        setAttr(this.sunDrop, 'x2', sx.toFixed(1));
        setAttr(this.sunDrop, 'y1', sy.toFixed(1));
        setAttr(this.sunDrop, 'y2', g.yH.toFixed(1));
        for (const c of [this.sunGlow, this.sunDot]) {
          setAttr(c, 'cx', sx.toFixed(1));
          setAttr(c, 'cy', sy.toFixed(1));
        }
        setAttr(this.sunGlow, 'r', up ? 11 : 7);
        this.sunGroup.classList.toggle('is-down', !up);
      }
    } else {
      setAttr(this.sunGroup, 'visibility', 'hidden');
    }
    const moonUp = isNum(w.moon_az) && isNum(w.moon_el) && w.moon_el > 0 && w.moon_az >= SP.AZ0 && w.moon_az <= SP.AZ1;
    if (moonUp) {
      const f = clamp(num(w.moon_illum, 0.5), 0, 1);
      const r = 5;
      const rx = Math.abs(1 - 2 * f) * r;
      // keep the disc fully above the horizon line
      const my = Math.min(g.y(w.moon_el), g.yH - r - 2);
      setAttr(this.moonLit, 'd', `M0 ${-r} A${r} ${r} 0 0 1 0 ${r} A${rx.toFixed(2)} ${r} 0 0 ${f < 0.5 ? 1 : 0} 0 ${-r} Z`);
      setAttr(this.moonGroup, 'transform', `translate(${g.x(w.moon_az).toFixed(1)},${my.toFixed(1)})`);
    }
    setAttr(this.moonGroup, 'visibility', moonUp ? 'visible' : 'hidden');
    setText(this.sunTxt, isNum(w.sun_el) ? `Sun ${fmt(w.sun_el, 1)}° elevation · ${fmt(w.sun_az, 0)}° azimuth` : 'Sun –');
    setText(this.moonTxt, isNum(w.moon_illum) ? `Moon ${fmt(w.moon_illum * 100, 0)} % lit${isNum(w.moon_el) && w.moon_el <= 0 ? ' · below horizon' : ''}` : 'Moon –');
  }

  buildSunStatic(g, lat, decl, clock) {
    const { W, x, y, yH } = g;
    this.sunSvg.setAttribute('viewBox', `0 0 ${W} ${SP.H}`);
    this.sunSvg.setAttribute('height', SP.H);
    const above = [];
    const runs = [];
    let run = [];
    for (let ha = -180; ha <= 180; ha += 3) {
      const p = sunAt(ha, lat, decl);
      const inside = p.az >= SP.AZ0 && p.az <= SP.AZ1;
      if (inside && p.el >= 0) above.push([x(p.az), y(p.el)]);
      if (!inside || p.el >= 0) {
        if (run.length) runs.push(run);
        run = [];
      } else {
        run.push([x(p.az), y(Math.max(p.el, SP.EL0))]);
      }
    }
    if (run.length) runs.push(run);
    const line = (pts) => (pts.length > 1 ? `M${pts.map((p) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join('L')}` : '');
    const kids = [
      // the sky glows towards the horizon and fades out upwards: no hard top edge
      s('defs', {}, s('linearGradient', { id: 'skyGrad', x1: 0, y1: 1, x2: 0, y2: 0 },
        s('stop', { offset: '0%', 'stop-color': '#4fc3f7', 'stop-opacity': '0.16' }),
        s('stop', { offset: '100%', 'stop-color': '#4fc3f7', 'stop-opacity': '0' }))),
      s('rect', { x: SP.padX, y: 0, width: W - 2 * SP.padX, height: yH, class: 'sp-sky', fill: 'url(#skyGrad)' }),
      s('line', { x1: SP.padX, y1: yH, x2: W - SP.padX, y2: yH, class: 'sp-horizon' }),
    ];
    for (const [az, label] of [[90, 'E'], [135, 'SE'], [180, 'S'], [225, 'SW'], [270, 'W']]) {
      kids.push(s('line', { x1: x(az), y1: yH, x2: x(az), y2: yH + 4, class: 'sp-tick' }),
        s('text', { x: x(az), y: yH + 14, 'text-anchor': 'middle', class: 'sp-label', text: label }));
    }
    runs.forEach((r) => kids.push(s('path', { d: line(r), class: 'sp-path-night' })));
    kids.push(s('path', { d: line(above), class: 'sp-path-day' }));
    if (above.length > 1) {
      // sunrise / sunset times sit outside the arc next to its ends; where the plot edge leaves no
      // room (long summer days) they drop below the horizon line instead of sitting on the curve
      const label = (px, side, text) => {
        const free = side < 0 ? px - 3 : W - px - 3;
        if (free >= 32) return s('text', { x: px + side * 5, y: yH - 4, 'text-anchor': side < 0 ? 'end' : 'start', class: 'sp-time', text });
        return s('text', { x: px, y: yH + 14, 'text-anchor': 'middle', class: 'sp-time', text });
      };
      kids.push(label(above[0][0], -1, clock.sunrise || ''), label(above[above.length - 1][0], 1, clock.sunset || ''));
    }
    this.sunStatic.replaceChildren(...kids);
    this.sunPosKey = '';
  }
}
