"""Head-up display in the Webots 3-D view (supervisor labels)."""

FONT = 'Arial'
WHITE = 0xFFFFFF
SOFT = 0xDDE6F0
SHADOW = 0x0B1020
AMBER = 0xFFC857
RED = 0xFF3B30
ACCENT = 0x4FC3F7

ARROWS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']


def compass(deg):
    return ARROWS[int(((deg % 360) + 22.5) // 45) % 8]


class HUD:
    def __init__(self, sup):
        self.sup = sup
        self.last = {}

    def _label(self, i, text, x, y, size, color, shadow=True, transparency=0.0):
        key = (i, text, color)
        if self.last.get(i) == key:
            return
        self.last[i] = key
        if shadow:
            self.sup.setLabel(40 + i, text, x + 0.0012, y + 0.002, size, SHADOW, 0.25, FONT)
        self.sup.setLabel(i, text, x, y, size, color, transparency, FONT)

    def clear(self, i):
        if i in self.last:
            self.sup.setLabel(i, '', 0, 0, 0.01, WHITE, 1.0, FONT)
            self.sup.setLabel(40 + i, '', 0, 0, 0.01, WHITE, 1.0, FONT)
            del self.last[i]

    def update(self, s, url=None):
        c, w, e, k = s['clock'], s['weather'], s['energy'], s['kpi']
        self._label(0, 'ALIA  Digital Twin', 0.012, 0.010, 0.075, WHITE)
        self._label(1, 'Agil leben im Alter - Weiherhammer, Oberpfalz', 0.012, 0.050, 0.05, SOFT)
        hhmm = c['local'][11:16]
        speed = 'live' if c.get('live') else ('paused' if c.get('paused') else 'x%g' % c['scale'])
        self._label(2, '%s   %s %s   (%s)' % (hhmm, c['weekday'][:3], c['local'][:10], speed), 0.012, 0.085, 0.07, ACCENT)
        cond = w['condition'].replace('_', ' ')
        self._label(3, '%s  %.1f C   wind %.0f m/s %s   %s W/m2   %s' % (
            cond, w['temp_c'], w['wind_ms'], compass(w['wind_dir']), int(w['ghi_wm2']),
            ('rain %.1f mm/h' % w['precip_mm_h']) if w['precip_mm_h'] > 0.05 and w['condition'] != 'snow' else
            (('snow %.0f cm' % w['snow_cm']) if w['snow_cm'] > 0.2 else 'sun %+.0f deg' % w['sun_el'])),
            0.012, 0.122, 0.05, SOFT)
        busy = k.get('robots_busy', 0)
        self._label(4, 'Fleet %d/6 busy   %d deliveries today   %d elevator trips   %d approvals pending' % (
            busy, k.get('deliveries_today', 0), k.get('elevator_trips', 0), k.get('approvals_pending', 0)),
            0.012, 0.152, 0.05, SOFT)
        self._label(5, 'PV %.0f kW   load %.0f kW   battery %.0f %%   %s' % (
            e['pv_kw'], e['load_kw'], e.get('batt_soc', 0) * 100,
            ('export %.0f kW' % -e['grid_kw']) if e['grid_kw'] < 0 else ('grid %.0f kW' % e['grid_kw'])
            if e.get('grid_ok', True) else 'ISLAND MODE (power cut)'),
            0.012, 0.182, 0.05, SOFT if e.get('grid_ok', True) else AMBER)
        ev = s['events'][-1]['text'] if s.get('events') else ''
        self._label(6, ev[:110], 0.012, 0.955, 0.05, SOFT)
        if s.get('alarm'):
            a = s['alarm']
            # only a fire evacuation has counts (falls and power cuts carry None), and none before life's first report
            ev, tot = a.get('evacuated'), a.get('to_evacuate')
            evac = ('  evacuated %s/%s' % (ev, tot)) if ev is not None and tot else ''
            self._label(7, '!!  %s  -  %s  (since %s)%s' % (a['kind'].upper(), a.get('text', ''), a.get('since', ''), evac),
                        0.30, 0.012, 0.075, RED)
        else:
            self.clear(7)
        if url:
            self._label(8, 'Dashboard: ' + url, 0.75, 0.955, 0.05, ACCENT)
