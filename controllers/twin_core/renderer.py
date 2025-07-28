"""Environment renderer: turns sun, moon and weather into what the 3-D view shows.

Sun light (direction, colour, intensity, ambient), sky cube maps (day / overcast / storm / dusk /
starry night), fog, rain and snow volumes that follow the camera, lightning, wet and snowy ground,
the pond level, street lamps, glowing windows of occupied rooms, the rainbow fins at night, the
anemometer, wind vane and flags. Field handles are fetched once; values are only written when
they change noticeably, because every write costs a message to Webots.
"""

import math

from aliatwin import solar

CUBIC = 'https://raw.githubusercontent.com/cyberbotics/webots/R2025a/projects/default/worlds/textures/cubic/'
FACES = ('back', 'bottom', 'front', 'left', 'right', 'top')
HDR_SKIES = {'dusk', 'noon_building_overcast', 'noon_cloudy_countryside', 'noon_park_empty', 'mountains'}

FIN_COLORS = [(0.91, 0.22, 0.22), (0.97, 0.52, 0.18), (0.98, 0.80, 0.20), (0.55, 0.78, 0.25),
              (0.18, 0.66, 0.55), (0.20, 0.55, 0.85), (0.40, 0.36, 0.80), (0.78, 0.32, 0.70)]


def _lerp(a, b, t):
    return a + (b - a) * t


def _lerp3(a, b, t):
    return [a[i] + (b[i] - a[i]) * t for i in range(3)]


def _smooth(e0, e1, x):
    t = max(0.0, min(1.0, (x - e0) / (e1 - e0)))
    return t * t * (3 - 2 * t)


class _Cached:
    """A field with write-on-change."""

    def __init__(self, field, kind, eps=1e-3):
        self.f, self.kind, self.eps, self.last = field, kind, eps, None

    def set(self, v):
        if self.f is None:
            return
        if self.last is not None:
            if self.kind in ('vec3', 'color', 'rot'):
                if max(abs(a - b) for a, b in zip(v, self.last)) < self.eps:
                    return
            elif self.kind == 'float' and abs(v - self.last) < self.eps:
                return
            elif self.kind in ('bool', 'mfstring') and v == self.last:
                return
        self.last = list(v) if isinstance(v, (list, tuple)) else v
        if self.kind == 'vec3':
            self.f.setSFVec3f(list(v))
        elif self.kind == 'color':
            self.f.setSFColor([max(0.0, min(1.0, c)) for c in v])
        elif self.kind == 'rot':
            self.f.setSFRotation(list(v))
        elif self.kind == 'float':
            self.f.setSFFloat(float(v))
        elif self.kind == 'bool':
            self.f.setSFBool(bool(v))
        elif self.kind == 'vec2':
            self.f.setSFVec2f(list(v))


def _field(node, name):
    if node is None:
        return None
    try:
        return node.getField(name)
    except Exception:
        return None


class Renderer:
    def __init__(self, sup, campus, tex_dir_rel='textures'):
        self.sup = sup
        self.campus = campus
        g = sup.getFromDef
        self.sun = g('SUN')
        self.sky = g('SKY')
        self.fog = g('FOG')
        self.sun_dir = _Cached(_field(self.sun, 'direction'), 'vec3', 2e-3)
        self.sun_int = _Cached(_field(self.sun, 'intensity'), 'float', 5e-3)
        self.sun_col = _Cached(_field(self.sun, 'color'), 'color', 3e-3)
        self.sun_amb = _Cached(_field(self.sun, 'ambientIntensity'), 'float', 5e-3)
        self.sun_shadow = _Cached(_field(self.sun, 'castShadows'), 'bool')
        self.sky_lum = _Cached(_field(self.sky, 'luminosity'), 'float', 5e-3)
        self.fog_range = _Cached(_field(self.fog, 'visibilityRange'), 'float', 2.0)
        self.fog_col = _Cached(_field(self.fog, 'color'), 'color', 5e-3)
        self.sky_set = None
        self.tex_dir_rel = tex_dir_rel
        # rain / snow volumes
        self.rain = g('RAIN')
        self.snow = g('SNOW')
        self.rain_pos = _Cached(_field(self.rain, 'translation'), 'vec3', 0.05)
        self.snow_pos = _Cached(_field(self.snow, 'translation'), 'vec3', 0.05)
        self.rain_tt = [_field(g('RAIN_TT_%d' % i), 'translation') for i in range(3)]
        self.snow_tt = [_field(g('SNOW_TT_%d' % i), 'translation') for i in range(3)]
        self.rain_mat = [_Cached(_field(g('MAT_RAIN_%d' % i), 'transparency'), 'float', 0.02) for i in range(3)]
        self.snow_mat = [_Cached(_field(g('MAT_SNOW_%d' % i), 'transparency'), 'float', 0.02) for i in range(3)]
        self.rain_phase = 0.0
        self.snow_phase = 0.0
        # moon
        self.moon_pos = _Cached(_field(g('MOON'), 'translation'), 'vec3', 0.5)
        # materials restyled by weather and time
        self.mat = {}
        for key in ('GRASS', 'GREEN_ROOF', 'MEADOW', 'PATH', 'PAVING', 'ASPHALT', 'DECK', 'HOUSE_ROOF', 'LAMP_HEAD',
                    'WATER', 'CANOPY'):
            n = g('MAT_' + key)
            if n is not None:
                self.mat[key] = dict(color=_Cached(_field(n, 'baseColor'), 'color', 4e-3),
                                     rough=_Cached(_field(n, 'roughness'), 'float', 0.01),
                                     emis=_Cached(_field(n, 'emissiveColor'), 'color', 4e-3),
                                     base=list(_field(n, 'baseColor').getSFColor()) if _field(n, 'baseColor') else [1, 1, 1],
                                     base_rough=_field(n, 'roughness').getSFFloat() if _field(n, 'roughness') else 0.8)
        # snow cover swaps the texture of grass and green roofs (white tint cannot brighten a texture)
        self.snow_tex = False
        self.tex_swap = []
        for key in ('GRASS', 'GREEN_ROOF', 'MEADOW'):
            n = g('MAT_' + key)
            if n is None:
                continue
            tex = _field(n, 'baseColorMap')
            tex_node = tex.getSFNode() if tex else None
            url = _field(tex_node, 'url') if tex_node else None
            if url is not None and url.getCount() > 0:
                self.tex_swap.append((key, url, url.getMFString(0)))
        self.fins = []
        for i in range(8):
            n = g('MAT_FIN%d' % i)
            self.fins.append(_Cached(_field(n, 'emissiveColor'), 'color', 4e-3))
        self.pond = _Cached(_field(g('POND_WATER'), 'translation'), 'vec3', 0.002)
        self.light_atrium = (_Cached(_field(g('LIGHT_ATRIUM'), 'on'), 'bool'),
                             _Cached(_field(g('LIGHT_ATRIUM'), 'intensity'), 'float', 0.02))
        self.light_entrance = (_Cached(_field(g('LIGHT_ENTRANCE'), 'on'), 'bool'),
                               _Cached(_field(g('LIGHT_ENTRANCE'), 'intensity'), 'float', 0.02))
        # windows (per room glow)
        self.windows = {}
        for d in campus.data.get('window_defs', []):
            n = g(d)
            if n is not None:
                rid = d[4:].replace('_', '-', 2) if False else None
                self.windows[d] = _Cached(_field(n, 'emissiveColor'), 'color', 0.02)
        # wind toys
        self.anem = _field(g('ANEMOMETER'), 'rotation')
        self.vane = _Cached(_field(g('WIND_VANE'), 'rotation'), 'rot', 0.01)
        self.flags = [_field(g('FLAG_%d' % k), 'rotation') for k in range(3)]
        self.anem_angle = 0.0
        self.flash_until = -1.0
        self.flash2_at = -1.0
        self.alarm_phase = 0.0
        self.boost_ambient = 0.0
        self.close_up = False        # set by twin_core while the camera follows a robot

    # ------------------------------------------------------------------ sky set
    def _sky_vrml(self, name, lum, color):
        lines = ['DEF SKY Background {', '  skyColor [', '    %.3f %.3f %.3f' % tuple(color), '  ]']
        if name != 'plain':  # 'plain' (dense fog): a uniform sky in the fog colour, the sky box ignores Fog
            for face in FACES:
                url = ('%s/night_%s.png' % (self.tex_dir_rel, face) if name == 'night'
                       else CUBIC + '%s_%s.jpg' % (name, face))
                lines.append('  %sUrl [ "%s" ]' % (face, url))
            if name != 'night':  # no image-based lighting at night: moon, lamps and windows light the scene
                # only some Webots skies ship .hdr irradiance maps: light the scene with the closest one
                hdr = name if name in HDR_SKIES else ('dusk' if name in ('twilight_cloudy_empty', 'dawn_cloudy_empty')
                                                      else 'noon_cloudy_countryside')
                for face in FACES:
                    lines.append('  %sIrradianceUrl [ "%s%s_%s.hdr" ]' % (face, CUBIC, hdr, face))
        lines.append('  luminosity %.3f' % lum)
        lines.append('}')
        return '\n'.join(lines)

    def _set_sky(self, name, lum, color):
        """Swap the sky box. The whole Background node is replaced: one scene change (~0.25 s), where rewriting
        its twelve URL fields reloads the cube map at every write (1-2 s, measured in the rendering spike)."""
        if name == self.sky_set or self.sky is None:
            return
        self.sky_set = name
        root = self.sup.getRoot().getField('children')
        sky_id = self.sky.getId()
        index = next((i for i in range(root.getCount()) if root.getMFNode(i).getId() == sky_id), None)
        if index is None:
            return
        self.sky.remove()
        root.importMFNodeFromString(index, self._sky_vrml(name, lum, color))
        self.sky = self.sup.getFromDef('SKY')
        self.sky_lum = _Cached(_field(self.sky, 'luminosity'), 'float', 5e-3)
        self.sky_lum.last = lum

    # ------------------------------------------------------------------ per frame
    def update(self, t, dt, w, view_pos, rooms_lit, alarm=None, hour=12.0, power_ok=True, cutaway=3):
        """``w``: weather snapshot; ``view_pos``: viewpoint position; ``rooms_lit``: {WIN_def: 0..1}."""
        el = w['sun_el']
        az = w['sun_az']
        cloud = w['cloud']
        cond = w['condition']
        day = _smooth(-6.0, 10.0, el)                 # 0 night .. 1 day
        low = 1.0 - _smooth(2.0, 28.0, el)            # golden hour factor
        # ---- sun / moon light
        if el > -4.0:
            v = solar.sun_vector_enu(az, max(el, 1.0))
            direction = [-v[0], -v[1], -v[2]]
            inten = 2.6 * _smooth(-3.0, 12.0, el) * (1.0 - 0.72 * cloud ** 1.5)
            col = _lerp3([1.0, 0.96, 0.90], [1.0, 0.62, 0.36], low * (1 - 0.6 * cloud))
            # no sun shadows in robot close-ups: the shadow map streaks across the small robot bodies
            shadows = el > 2.0 and cloud < 0.85 and not self.close_up
        else:
            m_el, m_az = w['moon_el'], w['moon_az']
            v = solar.sun_vector_enu(m_az, max(m_el, 5.0))
            direction = [-v[0], -v[1], -v[2]]
            inten = 0.35 * max(0.15, w['moon_illum']) * (1.0 - 0.8 * cloud) if m_el > 0 else 0.08
            col = [0.62, 0.72, 1.0]
            shadows = False
        amb = 0.04 + 0.38 * day + 0.12 * cloud * day
        if not power_ok and day < 0.3:
            amb *= 0.7
        amb += self.boost_ambient
        if cutaway < 3:
            amb = max(amb, 0.55 if day > 0.3 else 0.42)
        # lightning
        if t < self.flash_until or (0 <= self.flash2_at <= t < self.flash2_at + 0.07):
            inten, amb, col = 5.5, 1.2, [0.85, 0.9, 1.0]
        self.sun_dir.set(direction)
        self.sun_int.set(inten)
        self.sun_col.set(col)
        self.sun_amb.set(amb)
        self.sun_shadow.set(shadows)
        # ---- sky
        if cond == 'fog' and el > -4.0:
            sky = 'plain'
        elif el < -7.0:
            sky = 'night'
        elif el < 3.0:
            sky = 'dusk' if hour >= 12 else 'dawn_cloudy_empty'
        elif cond in ('thunderstorm', 'rain'):
            sky = 'noon_stormy_empty'
        elif cond in ('overcast', 'drizzle', 'fog', 'snow'):
            sky = 'noon_cloudy_empty'
        elif cond == 'partly_cloudy':
            sky = 'noon_cloudy_countryside'
        elif el < 14.0:
            sky = 'morning_cloudy_empty' if hour < 12 else 'twilight_cloudy_empty'
        else:
            sky = 'noon_sunny_empty'
        lum = (0.32 + 0.68 * day) * (1.0 - 0.35 * cloud * day)
        if sky == 'night':
            lum = 0.6
        if t < self.flash_until:
            lum = 2.5
        self._set_sky(sky, lum, self.fog_col.last or [0.6, 0.72, 0.85])
        self.sky_lum.set(lum)
        # ---- fog: Webots' visibilityRange is where objects vanish completely; derive it from the
        # meteorological visibility (fog: the real value, precipitation: about a third of it)
        V = w['visibility_m']
        if cond == 'fog':
            vis = max(60.0, V)
        elif w['precip_mm_h'] > 0.05:
            vis = max(160.0, min(1800.0, V * 0.35))
        else:
            vis = max(400.0, min(1800.0, V * 0.12))
        fog_day = _lerp3([0.78, 0.84, 0.90], [0.70, 0.72, 0.75], cloud)
        if cond == 'fog':
            fog_day = [0.84, 0.85, 0.86]
        elif cond in ('thunderstorm', 'rain'):
            fog_day = [0.46, 0.50, 0.55]
        elif cond == 'snow':
            fog_day = [0.82, 0.84, 0.87]
        fog_dusk = [0.86, 0.62, 0.48]
        fog_night = [0.05, 0.06, 0.10]
        fcol = _lerp3(fog_night, _lerp3(fog_day, fog_dusk, low * (1 - cloud) * 0.7), day)
        self.fog_range.set(vis)
        self.fog_col.set(fcol)
        if self.sky_set == 'plain' and self.sky is not None:
            sc = self.sky.getField('skyColor')
            if sc and sc.getCount() > 0:
                sc.setMFColor(0, [max(0.0, min(1.0, c)) for c in fcol])
        # ---- precipitation volumes around the camera
        rate = w['precip_mm_h']
        snowing = cond == 'snow' and rate > 0.05
        raining = rate > 0.05 and not snowing
        vx, vy, vz = view_pos
        if raining:
            intensity = max(0.25, min(1.0, rate / 8.0))
            self.rain_pos.set([vx, vy, vz - 4.0])
            self.rain_phase = (self.rain_phase + dt * (2.8 + rate * 0.08)) % 1000.0
            for i, f in enumerate(self.rain_tt):
                if f:
                    f.setSFVec2f([0.0, self.rain_phase * (1.0 + 0.35 * i)])
            for i, m in enumerate(self.rain_mat):
                m.set(max(0.0, min(0.95, 1.0 - intensity * (1.0 - 0.25 * i))))
        else:
            self.rain_pos.set([0.0, 0.0, -300.0])
        if snowing:
            intensity = max(0.3, min(1.0, rate / 2.0))
            self.snow_pos.set([vx, vy, vz - 4.0])
            self.snow_phase = (self.snow_phase + dt * 0.22) % 1000.0
            for i, f in enumerate(self.snow_tt):
                if f:
                    f.setSFVec2f([0.03 * math.sin(t * 0.7 + i), self.snow_phase * (1.0 + 0.3 * i)])
            for i, m in enumerate(self.snow_mat):
                m.set(max(0.0, min(0.95, 1.0 - intensity * (1.0 - 0.2 * i))))
        else:
            self.snow_pos.set([0.0, 0.0, -300.0])
        # ---- ground: wet look, snow cover, pond level
        wet = w['wetness']
        snow = min(1.0, w['snow_cm'] / 4.0)
        if w['snow_cm'] > 1.0 and not self.snow_tex:
            self.snow_tex = True
            for key, url, orig in self.tex_swap:
                url.setMFString(0, self.tex_dir_rel + '/snow_ground.png')
        elif w['snow_cm'] < 0.5 and self.snow_tex:
            self.snow_tex = False
            for key, url, orig in self.tex_swap:
                url.setMFString(0, orig)
        white = [0.95, 0.96, 0.98]
        for key, wet_dark, snowy in (('PATH', 0.72, 0.8), ('PAVING', 0.7, 0.85), ('ASPHALT', 0.6, 0.6),
                                     ('GRASS', 0.85, 1.0), ('MEADOW', 0.85, 1.0), ('GREEN_ROOF', 0.85, 1.0),
                                     ('DECK', 0.75, 0.9), ('HOUSE_ROOF', 1.0, 1.0)):
            m = self.mat.get(key)
            if not m:
                continue
            base = m['base']
            c = [b * _lerp(1.0, wet_dark, wet) for b in base]
            c = _lerp3(c, white, snow * snowy)
            m['color'].set(c)
            if key in ('PATH', 'PAVING', 'ASPHALT', 'DECK'):
                m['rough'].set(_lerp(m['base_rough'], 0.18, wet * (1 - snow)))
        self.pond.set([0.0, 0.0, 0.03 + w['pond_level_m']])
        # ---- lights: street lamps, atrium, entrance, fins, windows
        night = 1.0 - _smooth(-4.0, 4.0, el + (6.0 if cloud > 0.8 else 0.0) * 0.5)
        lamp = self.mat.get('LAMP_HEAD')
        if lamp:
            if alarm:
                self.alarm_phase += dt
                pulse = 0.5 + 0.5 * math.sin(self.alarm_phase * 6.0)
                lamp['emis'].set([1.0 * pulse, 0.1 * pulse, 0.05 * pulse])
            else:
                # warm 2 800 K: the Bebauungsplan asks for insect-friendly outdoor lighting of at most 2 800 K
                lamp['emis'].set([1.0 * night, 0.78 * night, 0.52 * night] if power_ok else [0.4 * night, 0.4 * night, 0.4 * night])
        on = night > 0.3
        self.light_atrium[0].set(on)
        self.light_atrium[1].set(1.6 * night if power_ok else 0.4 * night)
        self.light_entrance[0].set(on)
        self.light_entrance[1].set(1.4 * night if power_ok else 0.0)
        for i, fin in enumerate(self.fins):
            if alarm:
                pulse = 0.5 + 0.5 * math.sin(self.alarm_phase * 6.0)
                fin.set([0.9 * pulse, 0.05, 0.05])
            else:
                c = FIN_COLORS[i]
                k = 0.55 * night if power_ok else 0.0
                fin.set([c[0] * k, c[1] * k, c[2] * k])
        glow_scale = 1.0 if power_ok else 0.25
        for d, cache in self.windows.items():
            lvl = rooms_lit.get(d, 0.0) * night * glow_scale
            cache.set([1.0 * lvl, 0.80 * lvl, 0.52 * lvl])

    def wind(self, dt, w):
        """Spin the anemometer, turn the vane and the flags (direction the wind blows towards)."""
        speed = w['wind_ms']
        self.anem_angle = (self.anem_angle + dt * speed * 2.4) % (2 * math.pi)
        if self.anem:
            self.anem.setSFRotation([0, 0, 1, self.anem_angle])
        to = math.radians(90.0 - (w['wind_dir'] + 180.0))
        self.vane.set([0, 0, 1, to])
        flutter = 0.12 * math.sin(self.anem_angle * 3.0) * min(1.0, speed / 8.0)
        for f in self.flags:
            if f:
                f.setSFRotation([0, 0, 1, to + flutter])

    def lightning(self, t, strike):
        if strike:
            self.flash_until = t + 0.12
            self.flash2_at = t + 0.28
