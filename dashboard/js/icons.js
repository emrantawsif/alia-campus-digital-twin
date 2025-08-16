/**
 * icons.js - the dashboard's own icon set (no icon font, no CDN).
 *
 * Every glyph is drawn on a 24 x 24 grid as stroke paths using currentColor, so icons take the
 * colour of the text around them. Weather icons are multi-colour and use CSS classes
 * (.wx-sun, .wx-cloud, .wx-rain, .wx-bolt, .wx-snow, .wx-moon, .wx-fog) defined in styles.css.
 */

import { SVG_NS } from './util.js';

const CLOUD = 'M7 18.5h10.2a4 4 0 0 0 .55-7.96A5.6 5.6 0 0 0 6.9 9.6 4.45 4.45 0 0 0 7 18.5z';
const CLOUD_HIGH = 'M7 15h10.2a3.75 3.75 0 0 0 .52-7.46A5.25 5.25 0 0 0 7.5 6.6 4.2 4.2 0 0 0 7 15z';

const P = {
  // transport / time
  pause: '<rect x="6.5" y="5" width="3.6" height="14" rx="1.1"/><rect x="13.9" y="5" width="3.6" height="14" rx="1.1"/>',
  play: '<path d="M8 5.4v13.2l10.6-6.6z"/>',
  clock: '<circle cx="12" cy="12" r="8.6"/><path d="M12 7.4V12l3.1 2"/>',
  sunrise: '<path d="M3.5 18.5h17M7 15a5 5 0 0 1 10 0"/><path d="M12 3.5v5M9.4 6.1 12 3.5l2.6 2.6"/><path d="m4.6 11 1.5 1M19.4 11l-1.5 1"/>',
  sunset: '<path d="M3.5 18.5h17M7 15a5 5 0 0 1 10 0"/><path d="M12 3.5v5M9.4 5.9 12 8.5l2.6-2.6"/><path d="m4.6 11 1.5 1M19.4 11l-1.5 1"/>',
  live: '<circle cx="12" cy="12" r="2.1"/><path d="M8.3 8.3a5.2 5.2 0 0 0 0 7.4M15.7 8.3a5.2 5.2 0 0 1 0 7.4M5.5 5.5a9.2 9.2 0 0 0 0 13M18.5 5.5a9.2 9.2 0 0 1 0 13"/>',
  breakfast: '<path d="M4.5 10h11.5v3.8a5.2 5.2 0 0 1-5.2 5.2h-1.1a5.2 5.2 0 0 1-5.2-5.2z"/><path d="M16 11h1.4a2.6 2.6 0 0 1 0 5.2H16"/><path d="M8.3 3.6c-.9 1 .9 2.1 0 3.2M11.8 3.6c-.9 1 .9 2.1 0 3.2"/>',
  lunch: '<path d="M3 17.5h18M4.8 17.5a7.2 7.2 0 0 1 14.4 0"/><path d="M12 10.3V8.4M10.3 8.4h3.4"/>',
  dinner: '<path d="M7 3v6.5a2 2 0 0 0 2 2V21M11 3v6.5a2 2 0 0 1-2 2M9 3v5.5"/><path d="M17 21V3c-2.2 1.6-3.2 4.2-3.2 7.4v3.1H17"/>',
  night: '<path d="M19.6 14.6A8.2 8.2 0 1 1 9.4 4.4a6.6 6.6 0 0 0 10.2 10.2z"/>',
  jump: '<path d="M4 12a8 8 0 1 0 2.3-5.7"/><path d="M4 4v4.5h4.5"/><path d="M12 8v4l2.6 1.6"/>',

  // map + overlays
  layers: '<path d="m12 3.5 8.8 4.7L12 13 3.2 8.2z"/><path d="m3.2 12.4 8.8 4.8 8.8-4.8"/><path d="m3.2 16.4 8.8 4.8 8.8-4.8"/>',
  rooms: '<rect x="3.5" y="3.5" width="17" height="17" rx="1.6"/><path d="M3.5 11h8.2M11.7 3.5v4.4M11.7 11v9.5M15.4 11h5.1"/>',
  thermo: '<path d="M14 14.6V5.1a2 2 0 0 0-4 0v9.5a4.1 4.1 0 1 0 4 0z"/><path d="M12 9.2v7.2"/>',
  co2: '<circle cx="12" cy="12" r="3.1"/><circle cx="4.4" cy="12" r="2"/><circle cx="19.6" cy="12" r="2"/><path d="M6.4 10.9h2.5M6.4 13.1h2.5M15.1 10.9h2.5M15.1 13.1h2.5"/>',
  users: '<circle cx="9" cy="8.2" r="3.3"/><path d="M3.2 19.5a5.8 5.8 0 0 1 11.6 0"/><path d="M15.4 5.2a3.1 3.1 0 0 1 0 6M17.6 13.7a5.8 5.8 0 0 1 3.2 5.8"/>',
  bulb: '<path d="M9.2 18.2h5.6M10.2 21h3.6"/><path d="M8.3 14.6a6.2 6.2 0 1 1 7.4 0c-.9.7-1.5 1.7-1.5 2.8v.8H9.8v-.8c0-1.1-.6-2.1-1.5-2.8z"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  minus: '<path d="M5 12h14"/>',
  fit: '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/><rect x="8.5" y="8.5" width="7" height="7" rx="1"/>',
  close: '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
  north: '<path d="M12 3.5 17 19l-5-3.2L7 19z"/>',
  pin: '<path d="M12 21s-6.6-6.1-6.6-11.2a6.6 6.6 0 0 1 13.2 0C18.6 14.9 12 21 12 21z"/><circle cx="12" cy="9.8" r="2.3"/>',
  crosshair: '<circle cx="12" cy="12" r="7"/><path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4"/><circle cx="12" cy="12" r="1.4"/>',
  eye: '<path d="M2.4 12S6 5.6 12 5.6 21.6 12 21.6 12 18 18.4 12 18.4 2.4 12 2.4 12z"/><circle cx="12" cy="12" r="3"/>',

  // fleet
  robot: '<rect x="5" y="8" width="14" height="10.5" rx="3.2"/><path d="M12 4.6V8"/><circle cx="12" cy="3.6" r="1.1"/><circle cx="9.4" cy="13.2" r="1.25"/><circle cx="14.6" cy="13.2" r="1.25"/><path d="M3 12v3.2M21 12v3.2"/>',
  battery: '<rect x="2.5" y="7" width="17" height="10" rx="2.2"/><path d="M21.5 10.4v3.2"/>',
  bolt: '<path d="M13.2 2.6 5.2 13.4h6.1l-1.1 8 8.2-11.1h-6.2z"/>',
  elevator: '<rect x="4.5" y="3" width="15" height="18" rx="2.2"/><path d="m9 9.6 3-3 3 3M9 14.4l3 3 3-3"/>',
  arrowUp: '<path d="M12 19V5.5M6.5 11 12 5.5 17.5 11"/>',
  arrowDown: '<path d="M12 5v13.5M6.5 13 12 18.5 17.5 13"/>',
  door: '<path d="M4 21h16M6.5 21V4.6A1.6 1.6 0 0 1 8.1 3h7.8a1.6 1.6 0 0 1 1.6 1.6V21"/><circle cx="14.6" cy="12.4" r="1"/>',
  doorOpen: '<path d="M3.5 21h17M14 4.2 6 3v18l8-1.2z"/><path d="M14 4h3.6a1 1 0 0 1 1 1v16"/><circle cx="11.4" cy="12.4" r=".9"/>',
  route: '<circle cx="6" cy="18.2" r="2.1"/><circle cx="18" cy="5.8" r="2.1"/><path d="M8.1 18.2h7.6a3.4 3.4 0 0 0 0-6.8H8.3a3.4 3.4 0 0 1 0-6.8H16"/>',
  timer: '<circle cx="12" cy="13.6" r="7.6"/><path d="M12 13.6V9.8M9.4 2.6h5.2M18.6 6.6l1.6-1.6"/>',
  target: '<circle cx="12" cy="12" r="8.6"/><circle cx="12" cy="12" r="4.6"/><circle cx="12" cy="12" r="1.1"/>',
  nurse: '<circle cx="12" cy="7.4" r="3.9"/><path d="M4.6 20.8a7.4 7.4 0 0 1 14.8 0"/><path d="M12 14.8v4.4M9.8 17h4.4"/>',
  check: '<path d="m5 12.6 4.4 4.4L19 7.4"/>',
  info: '<circle cx="12" cy="12" r="8.8"/><path d="M12 11v5.6M12 7.7v.1"/>',
  alert: '<path d="M10.3 4.3 2.7 17.4a2 2 0 0 0 1.7 3h15.2a2 2 0 0 0 1.7-3L13.7 4.3a2 2 0 0 0-3.4 0z"/><path d="M12 9.4v4.4M12 17.1v.1"/>',
  bell: '<path d="M6 16.2V11a6 6 0 0 1 12 0v5.2l1.6 2H4.4z"/><path d="M10 20.6a2.1 2.1 0 0 0 4 0"/>',
  chevron: '<path d="m6.5 9.5 5.5 5.5 5.5-5.5"/>',
  table: '<rect x="3.5" y="4.5" width="17" height="15" rx="1.6"/><path d="M3.5 9.6h17M3.5 14.6h17M10 9.6v9.9"/>',
  chart: '<path d="M4 4v16h16"/><path d="m7.2 15 3.9-5 3.1 3 4.6-6"/>',
  sensor: '<circle cx="12" cy="12" r="2.1"/><path d="M8.4 8.4a5.1 5.1 0 0 0 0 7.2M15.6 8.4a5.1 5.1 0 0 1 0 7.2"/>',
  window: '<rect x="5" y="3.5" width="14" height="17" rx="1.2"/><path d="M12 3.5v17M5 12h14"/>',
  blinds: '<path d="M3.5 4h17M5 4v11.5h14V4M5 7.4h14M5 10.8h14M12 15.5v4"/><circle cx="12" cy="20.2" r=".9"/>',
  heating: '<path d="M6 5.5v13M10 5.5v13M14 5.5v13M18 5.5v13M3.5 18.5h17M3.5 8h2.5M18 8h2.5"/>',
  smoke: '<circle cx="12" cy="7.6" r="4.8"/><circle cx="12" cy="7.6" r="1"/><path d="M6.5 15.4c1.6-1 3.6 1 5.5 0s3.9 1 5.5 0M6.5 19.6c1.6-1 3.6 1 5.5 0s3.9 1 5.5 0"/>',
  radar: '<circle cx="12" cy="12" r="8.6"/><circle cx="12" cy="12" r="4.4"/><path d="M12 12 18 6"/>',
  building: '<path d="M3.5 20.5h17M6 20.5V5.6A1.6 1.6 0 0 1 7.6 4h8.8A1.6 1.6 0 0 1 18 5.6v14.9"/><path d="M9.4 8h1.2M13.4 8h1.2M9.4 11.6h1.2M13.4 11.6h1.2M10.4 20.5v-4.6h3.2v4.6"/>',

  // scenarios
  flame: '<path d="M12 21.4c-3.9 0-6.9-2.7-6.9-6.5 0-3.1 1.9-5.2 3.6-7 .4 1.8 1.4 3 2.4 3.4.2-2.9 1.3-5.9 3.7-8.4.3 3 1.6 4.8 2.9 6.5a8.3 8.3 0 0 1 1.3 5.5c0 3.8-3.1 6.5-7 6.5z"/><path d="M12 21.4c-1.6 0-2.9-1.2-2.9-2.8 0-1.6 1.3-2.7 2.2-3.8.3 1 .9 1.5 1.4 1.7.2-1.1.8-2 1.5-2.6.4 1.5 1.6 2.6 1.6 4.4 0 1.8-1.5 3.1-3.8 3.1z"/>',
  fall: '<circle cx="15.8" cy="4.8" r="2"/><path d="m13.9 8.4-5.2 2.7 2.2 3.6-4.1 4.6"/><path d="m12.4 10.1 3.7 2.4 3.1-1.2"/><path d="M3 21h18"/>',
  rush: '<path d="M7 17.5h14M8.6 17.5a5.8 5.8 0 0 1 11.6 0"/><path d="M14.4 11.4V10M13 10h2.8"/><path d="M2.5 9.6h4M3.5 13h3"/>',
  van: '<path d="M2.6 6.4h11.2v10.2H2.6z"/><path d="M13.8 9.4h4.1l3.1 3.6v3.6h-7.2"/><circle cx="7" cy="17.4" r="1.9"/><circle cx="17.2" cy="17.4" r="1.9"/>',
  power: '<path d="M9 3v4.8M15 3v4.8M6.6 7.8h10.8v3.1a5.4 5.4 0 0 1-10.8 0z"/><path d="M12 16.3V21"/><path d="M3.5 3.5l17 17"/>',
  heatwave: '<path d="M9.4 13.9V5a2 2 0 0 1 4 0v8.9a4 4 0 1 1-4 0z"/><path d="M11.4 9.8v6.2"/><path d="M17.3 5.4c1 .8 1 2.2 0 3s-1 2.2 0 3M20.4 5.4c1 .8 1 2.2 0 3s-1 2.2 0 3"/>',
  visitors: '<circle cx="8.6" cy="7.6" r="3"/><path d="M3.2 19.6a5.4 5.4 0 0 1 10.8 0"/><path d="M17.4 9.4s-2.6-1.9-2.6-3.7a1.6 1.6 0 0 1 2.6-1.3 1.6 1.6 0 0 1 2.6 1.3c0 1.8-2.6 3.7-2.6 3.7z"/><path d="M15.4 13.4a5.4 5.4 0 0 1 5.4 6.2"/>',
  nightRound: '<path d="M16.8 14.6A6.8 6.8 0 1 1 9.4 7.2a5.4 5.4 0 0 0 7.4 7.4z"/><path d="M18.4 2.8v3.6M16.6 4.6h3.6"/>',
  shield: '<path d="M12 3 4.6 6v5.6c0 4.6 3.1 8.4 7.4 9.4 4.3-1 7.4-4.8 7.4-9.4V6z"/><path d="m8.8 12.1 2.3 2.3 4.2-4.6"/>',

  // camera director
  drone: '<rect x="9" y="10" width="6" height="4" rx="1.2"/><path d="M9 11 6.4 8.4M15 11l2.6-2.6M9 13l-2.6 2.6M15 13l2.6 2.6"/><circle cx="5.2" cy="7.2" r="2.2"/><circle cx="18.8" cy="7.2" r="2.2"/><circle cx="5.2" cy="16.8" r="2.2"/><circle cx="18.8" cy="16.8" r="2.2"/>',
  atrium: '<path d="M8.6 3h6.8l5.1 5.1v7.8L15.4 21H8.6l-5.1-5.1V8.1z"/><circle cx="12" cy="12" r="3.4"/>',
  wing: '<path d="M3 20.5h18M4.6 20.5v-9L12 6l7.4 5.5v9"/><path d="M9.6 20.5v-4.8h4.8v4.8M8.4 12.4h.1M15.6 12.4h.1"/>',
  entrance: '<path d="M13 4h5.1a1.5 1.5 0 0 1 1.5 1.5v13a1.5 1.5 0 0 1-1.5 1.5H13"/><path d="M3.8 12h10.4M10.7 8.5l3.5 3.5-3.5 3.5"/>',
  sheep: '<path d="M7.2 15.6a3 3 0 0 1-.5-5.9 3.1 3.1 0 0 1 5.2-2.2 3 3 0 0 1 5.2 1.3 2.9 2.9 0 0 1 .3 5.7 3.2 3.2 0 0 1-3.2 1.8H9.8a3 3 0 0 1-2.6-.7z"/><path d="M9.2 16.4v3.4M14.8 16.4v3.4"/><path d="M18.6 9.7c1.3-.2 2.2.4 2.4 1.5"/>',
  tour: '<circle cx="6" cy="18" r="2.2"/><circle cx="18" cy="6" r="2.2"/><path d="M7.9 16.9c3.6-1.3 1.6-6.5 5.4-7.6 1.6-.5 2.5-1.2 3.1-2"/>',
  camera: '<path d="M4 8h3l1.5-2.5h7L17 8h3a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1z"/><circle cx="12" cy="13" r="3.5"/>',

  // energy
  solar: '<path d="M4 15 6.4 6h11.2L20 15z"/><path d="M5.2 10.5h13.6M10.1 6l-.9 9M13.9 6l.9 9M12 15v4M8.6 20h6.8"/>',
  grid: '<path d="M8 21 12 3l4 18M9.3 15.2h5.4M10.4 10.6h3.2M5 7h14M7.4 7 12 10.6 16.6 7"/>',
  home: '<path d="M3.5 11 12 4l8.5 7"/><path d="M5.5 9.6V20h13V9.6"/><path d="M10 20v-5.4h4V20"/>',
  leaf: '<path d="M5 19.4C5 11.3 10 5.8 20 5.2c-.2 9.6-5.6 15-13.4 14.4z"/><path d="M5 19.4c2.9-4 6-6.6 9.6-8.6"/>',
  heatpump: '<rect x="3" y="5" width="18" height="14" rx="2.2"/><circle cx="10" cy="12" r="4.2"/><path d="M10 7.8v8.4M5.8 12h8.4M16.8 9h1.8M16.8 12h1.8M16.8 15h1.8"/>',
  gauge: '<path d="M4.6 17.4a8.6 8.6 0 1 1 14.8 0"/><path d="m12 13.4 3.6-4.2"/><circle cx="12" cy="13.4" r="1.3"/>',

  // weather metrics
  drop: '<path d="M12 3.6s-6 6.4-6 10.6a6 6 0 0 0 12 0C18 10 12 3.6 12 3.6z"/>',
  wind: '<path d="M3 8.6h10.6a2.6 2.6 0 1 0-2.6-2.6"/><path d="M3 12.6h15a2.6 2.6 0 1 1-2.6 2.6"/><path d="M3 16.6h7"/>',
  umbrella: '<path d="M3 12.4a9 9 0 0 1 18 0z"/><path d="M12 12.4v6.1a2 2 0 0 1-4 0"/><path d="M12 3.4v.6"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2.8v2.1M12 19.1v2.1M2.8 12h2.1M19.1 12h2.1M5.5 5.5 7 7M17 17l1.5 1.5M5.5 18.5 7 17M17 7l1.5-1.5"/>',
  uv: '<circle cx="12" cy="13.5" r="3.6"/><path d="M12 5.6v2M5.6 13.5h-2M20.4 13.5h-2M7.5 9 6.1 7.6M16.5 9l1.4-1.4M3.5 20.5h17"/>',
  particles: '<circle cx="6.2" cy="7.2" r="1.6"/><circle cx="12.4" cy="5" r="1.1"/><circle cx="17.6" cy="8.2" r="2.1"/><circle cx="8.6" cy="13.4" r="2.1"/><circle cx="15.4" cy="14.4" r="1.3"/><circle cx="11" cy="19.2" r="1.6"/><circle cx="18.6" cy="18.6" r="1.1"/><circle cx="4.6" cy="18" r="1"/>',
  cloud: `<path d="${CLOUD}"/>`,
  moon: '<path d="M19.2 14.8A7.8 7.8 0 1 1 9.2 4.8a6.2 6.2 0 0 0 10 10z"/>',
  compass: '<circle cx="12" cy="12" r="8.6"/><path d="m15.4 8.6-2.2 4.6-4.6 2.2 2.2-4.6z"/>',
  flag: '<path d="M5 21V3.6M5 4h11.4l-2.2 4 2.2 4H5"/>',
  bus: '<rect x="4.5" y="3.5" width="15" height="14" rx="2.6"/><path d="M4.5 10.4h15M7.6 20.5v-3M16.4 20.5v-3"/><path d="M8 14.2h.1M16 14.2h.1"/>',
  cart: '<path d="M3 4h2.4l2.1 11h10.3l2.1-7.6H6.4"/><circle cx="9" cy="19" r="1.5"/><circle cx="16.8" cy="19" r="1.5"/>',
  parking: '<rect x="4" y="4" width="16" height="16" rx="3.2"/><path d="M10 16.4V7.6h3.2a2.6 2.6 0 0 1 0 5.2H10"/>',
  swing: '<path d="M4 20.5 8 4h8l4 16.5M9.6 4v9M14.4 4v9M8.4 13h7.2"/>',
  station: '<path d="M12 21V9.5"/><path d="M12 9.5 7.2 6.8M12 9.5l4.8-2.7M12 9.5V4.4"/><circle cx="6.2" cy="6.2" r="1.7"/><circle cx="17.8" cy="6.2" r="1.7"/><circle cx="12" cy="3.4" r="1.3"/><path d="M8.4 21h7.2"/>',
  box: '<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9M8 5.3l8 4.5"/>',
  mail: '<rect x="3.5" y="5.5" width="17" height="13" rx="2"/><path d="m4.2 7 7.8 6 7.8-6"/>',
  sliders: '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2.1"/><circle cx="9" cy="17" r="2.1"/>',
  unlink: '<path d="M9.6 14.4 7.3 16.7a3.3 3.3 0 0 1-4.7-4.7l2.3-2.3M14.4 9.6l2.3-2.3a3.3 3.3 0 0 1 4.7 4.7l-2.3 2.3"/><path d="M8 3.5v2.6M3.5 8h2.6M16 20.5v-2.6M20.5 16h-2.6"/>',
  keyboard: '<rect x="2.5" y="6" width="19" height="12" rx="2"/><path d="M6 10h.1M9.4 10h.1M12.8 10h.1M16.2 10h.1M6.6 14h10.8"/>',

  // task kinds
  meal: '<path d="M3 17.5h18M4.8 17.5a7.2 7.2 0 0 1 14.4 0"/><path d="M12 10.3V8.4M10.3 8.4h3.4"/>',
  meds: '<path d="M10.2 20.2a4.6 4.6 0 0 1-6.4-6.4l6-6a4.6 4.6 0 0 1 6.4 6.4z"/><path d="m6.8 10.8 6.4 6.4"/><path d="M17.6 3.2v4.4M15.4 5.4h4.4"/>',
  linen: '<path d="M8 4h8l4.2 3.6-2.6 3.1-1.6-1.3V20H8V9.4l-1.6 1.3-2.6-3.1z"/><path d="M9.6 4a2.4 2.4 0 0 0 4.8 0"/>',
  parcel: '<path d="m12 3 8 4.5v9L12 21l-8-4.5v-9z"/><path d="m4 7.5 8 4.5 8-4.5M12 12v9M8 5.3l8 4.5"/>',
  lab: '<path d="M9.4 3h5.2M10.4 3v6.1L5.1 18.4A1.7 1.7 0 0 0 6.6 21h10.8a1.7 1.7 0 0 0 1.5-2.6L13.6 9.1V3"/><path d="M7.6 15h8.8"/>',
  water: '<path d="M12 3.6s-6 6.4-6 10.6a6 6 0 0 0 12 0C18 10 12 3.6 12 3.6z"/><path d="M9.2 14.6a2.9 2.9 0 0 0 2.6 2.6"/>',
  supplies: '<rect x="3.5" y="7" width="17" height="13" rx="2.2"/><path d="M9 7V5.6A1.6 1.6 0 0 1 10.6 4h2.8A1.6 1.6 0 0 1 15 5.6V7M12 10.6v6M9 13.6h6"/>',
  kit: '<rect x="3" y="8" width="18" height="12" rx="2.2"/><path d="M9 8V6.1a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1V8M3 13.2h18M10 13.2v2h4v-2"/>',
  waste: '<path d="M4 6.6h16M9.6 6.6V4.6h4.8v2M6 6.6l1 13.6h10l1-13.6M10 10.6v6M14 10.6v6"/>',
  task: '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4.2V3h6v1.2M8.6 10h6.8M8.6 13.6h6.8M8.6 17.2h4"/>',
};

/** Fill-based glyphs (drawn solid rather than outlined). */
const SOLID = new Set(['play', 'bolt', 'north']);

/**
 * Build an inline SVG icon element.
 * @param {string} name   key of the icon set
 * @param {object} [opt]  {size, cls, title}
 */
export function icon(name, opt = {}) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', `ic ic-${name}${opt.cls ? ` ${opt.cls}` : ''}`);
  if (opt.size) {
    svg.setAttribute('width', opt.size);
    svg.setAttribute('height', opt.size);
  }
  if (SOLID.has(name)) svg.classList.add('ic-solid');
  if (opt.title) {
    svg.setAttribute('role', 'img');
    svg.setAttribute('aria-label', opt.title);
  } else {
    svg.setAttribute('aria-hidden', 'true');
  }
  svg.innerHTML = P[name] || P.info;
  return svg;
}

/** Replace the children of `host` with an icon (used for icons that change at runtime). */
export function setIcon(host, name, opt) {
  if (!host || host.dataset.icon === name) return;
  host.dataset.icon = name;
  host.replaceChildren(icon(name, opt));
}

/** Fill every <... data-icon="name"> placeholder in the static HTML. */
export function hydrateIcons(root = document) {
  root.querySelectorAll('[data-icon]').forEach((node) => {
    if (node.querySelector('svg.ic')) return;
    node.prepend(icon(node.dataset.icon));
  });
}

/* ------------------------------------------------------------------ weather icons */

const SUN_RAYS = 'M12 2.6v2.2M12 19.2v2.2M2.6 12h2.2M19.2 12h2.2M5.4 5.4 7 7M17 17l1.6 1.6M5.4 18.6 7 17M17 7l1.6-1.6';
const SMALL_SUN = '<g class="wx-sun"><circle cx="15.4" cy="8.2" r="3.1"/><path d="M15.4 2.6v1.4M21 8.2h-1.4M19.4 4.2l-1 1M11.4 4.2l1 1"/></g>';
const SMALL_MOON = '<path class="wx-moon" d="M20.4 10.4a4.6 4.6 0 1 1-5.9-6 3.7 3.7 0 0 0 5.9 6z"/>';

const WX = {
  clear_day: `<g class="wx-sun"><circle cx="12" cy="12" r="4.3"/><path d="${SUN_RAYS}"/></g>`,
  clear_night: '<path class="wx-moon" d="M18.6 14.8A7.6 7.6 0 1 1 9.2 5.4a6 6 0 0 0 9.4 9.4z"/><path class="wx-star" d="M18.4 3.6v2.4M17.2 4.8h2.4"/>',
  partly_cloudy_day: `${SMALL_SUN}<path class="wx-cloud" d="${CLOUD}"/>`,
  partly_cloudy_night: `${SMALL_MOON}<path class="wx-cloud" d="${CLOUD}"/>`,
  overcast: `<path class="wx-cloud wx-cloud-back" d="M9.6 9.2a5 5 0 0 1 9.6 1.4 3.4 3.4 0 0 1 .2 6.7"/><path class="wx-cloud" d="${CLOUD}"/>`,
  fog: `<path class="wx-cloud" d="${CLOUD_HIGH}"/><path class="wx-fog" d="M4 18h16M6.5 21h11"/>`,
  // drizzle = fine dots, rain = long slanted streaks, snow = six-armed flakes: tell apart at 24 px
  drizzle: `<path class="wx-cloud" d="${CLOUD_HIGH}"/><path class="wx-rain wx-drizzle" d="M8.4 18.3v.1M12.4 18.3v.1M16.4 18.3v.1M10.4 21v.1M14.4 21v.1"/>`,
  rain: `<path class="wx-cloud" d="${CLOUD_HIGH}"/><path class="wx-rain" d="m8.9 17.4-1.8 4.4M12.9 17.4l-1.8 4.4M16.9 17.4l-1.8 4.4"/>`,
  thunderstorm: `<path class="wx-cloud" d="${CLOUD_HIGH}"/><path class="wx-bolt" d="m12.8 14.6-2.6 4h2.8l-1.4 3.6"/><path class="wx-rain" d="m7.8 17.4-.8 2.2M17.2 17.4l-.8 2.2"/>`,
  snow: `<path class="wx-cloud" d="${CLOUD_HIGH}"/><path class="wx-snow" d="M8 17.6v3.4M6.5 18.45l3 1.7M6.5 20.15l3-1.7M16 17.6v3.4M14.5 18.45l3 1.7M14.5 20.15l3-1.7"/>`,
};

export const WEATHER_CONDITIONS = [
  ['clear', 'Clear'], ['partly_cloudy', 'Partly cloudy'], ['overcast', 'Overcast'], ['fog', 'Fog'],
  ['drizzle', 'Drizzle'], ['rain', 'Rain'], ['thunderstorm', 'Thunderstorm'], ['snow', 'Snow'],
];

export function weatherKey(condition, night) {
  if (condition === 'clear') return night ? 'clear_night' : 'clear_day';
  if (condition === 'partly_cloudy') return night ? 'partly_cloudy_night' : 'partly_cloudy_day';
  return WX[condition] ? condition : 'overcast';
}

/** Multi-colour weather icon for a condition ("clear", "rain", ...); night swaps sun for moon. */
export function weatherIcon(condition, night = false, opt = {}) {
  const key = weatherKey(condition, night);
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', `wx-icon wx-${key}${opt.cls ? ` ${opt.cls}` : ''}`);
  svg.setAttribute('aria-hidden', 'true');
  if (opt.size) {
    svg.setAttribute('width', opt.size);
    svg.setAttribute('height', opt.size);
  }
  svg.innerHTML = WX[key];
  return svg;
}

/** Swap a weather icon inside `host` only when the condition actually changed. */
export function setWeatherIcon(host, condition, night, opt) {
  if (!host) return;
  const key = weatherKey(condition, night);
  if (host.dataset.wx === key) return;
  host.dataset.wx = key;
  host.replaceChildren(weatherIcon(condition, night, opt));
}

/**
 * Icon names for task kinds and robot payloads. The fleet manager's meal tasks (kind "meal") carry the
 * payload "breakfast", "lunch", "dinner" or "coffee"; resident requests add "item" and "mail".
 */
export const TASK_ICONS = {
  meal: 'meal', breakfast: 'breakfast', lunch: 'meal', dinner: 'dinner', coffee: 'breakfast',
  meds: 'meds', linen: 'linen', parcel: 'parcel', lab: 'lab', water: 'water',
  supplies: 'supplies', kit: 'kit', waste: 'waste', item: 'box', mail: 'mail',
};
export const taskIcon = (kind) => TASK_ICONS[kind] || 'task';
