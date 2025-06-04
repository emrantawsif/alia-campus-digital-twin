"""Weather engine of the twin.

Modes
    story   a scripted showcase day: morning fog, sunny morning, clouds building, a thunderstorm in
            the afternoon, rain, clearing evening, clear night (rain turns to snow below 1 C)
    random  a seeded Markov chain over conditions with smooth transitions
    live    current conditions at the real ALIA-Areal from Open-Meteo (falls back to ``story``)
    manual  a condition chosen in the dashboard

``WeatherEngine.update(local_dt, utc_dt, dt_campus_s)`` returns a dict snapshot used by the renderer
(sky, fog, rain/snow, lightning), the sensors (temperature, humidity, irradiance...) and the
behaviour of robots, people and animals.
"""

import json
import math
import random
import threading
import time
import urllib.request

from . import solar

CONDITIONS = ('clear', 'partly_cloudy', 'overcast', 'fog', 'drizzle', 'rain', 'thunderstorm', 'snow')
MODES = ('story', 'random', 'live', 'manual')

# per condition: cloud cover, precipitation mm/h, visibility m, wind m/s, humidity %, lightning
PRESETS = {
    'clear': dict(cloud=0.05, precip=0.0, vis=25000, wind=2.5, rh=55, lightning=False),
    'partly_cloudy': dict(cloud=0.45, precip=0.0, vis=20000, wind=3.5, rh=62, lightning=False),
    'overcast': dict(cloud=0.95, precip=0.0, vis=12000, wind=4.5, rh=75, lightning=False),
    'fog': dict(cloud=0.9, precip=0.0, vis=140, wind=0.8, rh=99, lightning=False),
    'drizzle': dict(cloud=0.95, precip=0.6, vis=4000, wind=3.0, rh=92, lightning=False),
    'rain': dict(cloud=1.0, precip=4.5, vis=2500, wind=5.5, rh=95, lightning=False),
    'thunderstorm': dict(cloud=1.0, precip=18.0, vis=900, wind=13.0, rh=96, lightning=True),
    'snow': dict(cloud=1.0, precip=1.5, vis=900, wind=3.5, rh=93, lightning=False),
}

# showcase day: (hour, condition)
STORY = [(0.0, 'clear'), (4.5, 'fog'), (8.5, 'partly_cloudy'), (10.0, 'clear'), (13.0, 'partly_cloudy'),
         (14.3, 'overcast'), (15.2, 'thunderstorm'), (16.4, 'rain'), (17.6, 'drizzle'), (18.4, 'partly_cloudy'),
         (19.5, 'clear')]

WMO = {0: 'clear', 1: 'clear', 2: 'partly_cloudy', 3: 'overcast', 45: 'fog', 48: 'fog', 51: 'drizzle', 53: 'drizzle',
       55: 'drizzle', 56: 'drizzle', 57: 'drizzle', 61: 'rain', 63: 'rain', 65: 'rain', 66: 'rain', 67: 'rain',
       71: 'snow', 73: 'snow', 75: 'snow', 77: 'snow', 80: 'rain', 81: 'rain', 82: 'thunderstorm', 85: 'snow',
       86: 'snow', 95: 'thunderstorm', 96: 'thunderstorm', 99: 'thunderstorm'}

LIVE_URL = ('https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m,'
            'relative_humidity_2m,precipitation,rain,snowfall,weather_code,cloud_cover,wind_speed_10m,'
            'wind_direction_10m,surface_pressure,shortwave_radiation,is_day&timezone=Europe%2FBerlin&wind_speed_unit=ms')


def parse_mode(spec):
    """``ALIA_WEATHER`` / ``--weather``: ``mode`` or ``manual:<condition>`` -> (mode, condition or None, problems).
    Unknown values fall back to the story (mode) or to clear (condition); ``problems`` says what was ignored."""
    mode, _, cond = str(spec or '').strip().lower().partition(':')
    mode, cond = mode.strip() or 'story', cond.strip() or None
    problems = []
    if mode not in MODES:
        problems.append('unknown weather mode %r (%s): using story' % (mode, ', '.join(MODES)))
        mode = 'story'
    if cond is not None and mode != 'manual':
        problems.append('a condition only goes with manual (manual:%s): %r ignored' % (cond, cond))
        cond = None
    elif cond is not None and cond not in CONDITIONS:
        problems.append('unknown weather condition %r (%s): using clear' % (cond, ', '.join(CONDITIONS)))
        cond = None
    return mode, cond, problems


def seasonal_temperature(day_of_year, hour):
    """Typical air temperature at Weiherhammer (Oberpfalz): annual mean ~8.5 C."""
    mean = 8.5 + 9.5 * math.sin(2 * math.pi * (day_of_year - 110) / 365.0)
    amp = 4.0 + 2.5 * math.sin(2 * math.pi * (day_of_year - 80) / 365.0)
    daily = math.cos(2 * math.pi * (hour - 15.0) / 24.0)
    return mean + amp * daily


class LiveWeather:
    """Background fetch of Open-Meteo current conditions (never blocks the simulation)."""

    def __init__(self, lat, lon, period_s=600):
        self.lat, self.lon, self.period = lat, lon, period_s
        self.data = None
        self.error = None
        self.updated = 0.0
        self._lock = threading.Lock()
        self._thread = None

    def poll(self):
        if self._thread and self._thread.is_alive():
            return
        if time.time() - self.updated < self.period and (self.data or self.error):
            return
        self._thread = threading.Thread(target=self._fetch, daemon=True)
        self._thread.start()

    _ssl_ctx = None

    def _fetch(self):
        try:
            # build the SSL context once: urlopen() without one reloads the Windows certificate store
            # on every call and holds the GIL for 7-18 ms (measured), which stutters the simulation
            if LiveWeather._ssl_ctx is None:
                import ssl
                LiveWeather._ssl_ctx = ssl.create_default_context()
            url = LIVE_URL.format(lat=self.lat, lon=self.lon)
            req = urllib.request.Request(url, headers={'User-Agent': 'alia-digital-twin/1.0'})
            with urllib.request.urlopen(req, timeout=8, context=LiveWeather._ssl_ctx) as r:
                cur = json.loads(r.read().decode('utf-8'))['current']
            with self._lock:
                self.data = cur
                self.error = None
                self.updated = time.time()
        except Exception as e:  # offline, timeout, API change
            with self._lock:
                self.error = str(e)
                self.updated = time.time()

    def snapshot(self):
        with self._lock:
            return dict(self.data) if self.data else None


class WeatherEngine:
    def __init__(self, lat, lon, mode='story', seed=7, condition=None):
        self.lat, self.lon = lat, lon
        self.mode = 'story'            # set_mode below: an unknown mode string never reaches the snapshot
        self.manual = 'clear'
        self.rnd = random.Random(seed)
        self.live = LiveWeather(lat, lon)
        # smoothed state
        self.cloud = 0.3
        self.precip = 0.0
        self.vis = 20000.0
        self.wind = 3.0
        self.wind_dir = 250.0
        self.rh = 65.0
        self.temp = 12.0
        self.pressure = 1016.0
        self.lightning = False
        self.condition = 'clear'
        self.snow_depth = 0.0          # cm on the ground
        self.wetness = 0.0             # 0 dry .. 1 soaked
        self.pond_level = 0.0          # m above normal
        self.rain_today_mm = 0.0
        self._markov = 'partly_cloudy'
        self._markov_next = 0.0
        self.source = 'story'
        self.flash = 0.0               # lightning flash intensity (decays)
        self._next_flash = 0.0
        self.sun = dict(azimuth=180.0, elevation=30.0)
        self.moon = dict(azimuth=0.0, elevation=-10.0, illumination=0.5)
        self.ghi = 0.0
        self.uv = 0.0
        self.pm25 = 8.0
        self.set_mode(mode, condition)
        self.force_snap = False        # the start eases in as before; commands later snap

    def set_mode(self, mode, condition=None):
        if mode in MODES:
            self.mode = mode
        if condition in CONDITIONS:
            self.manual = condition
            self.mode = 'manual'
            if condition == 'snow':
                self.snow_depth = max(self.snow_depth, 6.0)   # as if it had been snowing for a while
            elif condition in ('rain', 'thunderstorm'):
                self.wetness = max(self.wetness, 0.6)
        self.force_snap = True

    force_snap = False

    def ground_reset(self):
        """After a clock jump to another date or season: the snow cover, the wet ground and the pond level of
        the old time do not carry over (a June evening after a January snow scene stayed white for an hour of
        campus time). A manual snow or rain condition starts with its usual ground again."""
        manual = self.manual if self.mode == 'manual' else None
        self.snow_depth = 6.0 if manual == 'snow' else 0.0
        self.wetness = 0.6 if manual in ('rain', 'thunderstorm') else 0.0
        self.pond_level = 0.0
        self.rain_today_mm = 0.0

    def _target(self, local_dt):
        hour = local_dt.hour + local_dt.minute / 60.0
        doy = local_dt.timetuple().tm_yday
        base_t = seasonal_temperature(doy, hour)
        cond = self.condition
        live = None
        if self.mode == 'live':
            self.live.poll()
            live = self.live.snapshot()
        if self.mode == 'live' and live:
            cond = WMO.get(int(live.get('weather_code', 0)), 'partly_cloudy')
            tgt = dict(PRESETS[cond])
            tgt['cloud'] = live.get('cloud_cover', tgt['cloud'] * 100) / 100.0
            tgt['precip'] = float(live.get('precipitation', tgt['precip']) or 0.0)
            tgt['wind'] = float(live.get('wind_speed_10m', tgt['wind']))
            tgt['rh'] = float(live.get('relative_humidity_2m', tgt['rh']))
            tgt['temp'] = float(live.get('temperature_2m', base_t))
            tgt['pressure'] = float(live.get('surface_pressure', 1013))
            tgt['wind_dir'] = float(live.get('wind_direction_10m', self.wind_dir))
            self.source = 'live (Open-Meteo)'
            return cond, tgt
        if self.mode == 'manual':
            cond = self.manual
            self.source = 'manual'
        elif self.mode == 'random':
            if hour >= self._markov_next or abs(hour - self._markov_next) > 12:
                self._markov = self._markov_step(self._markov)
                self._markov_next = (hour + self.rnd.uniform(0.8, 2.5)) % 24
            cond = self._markov
            self.source = 'random'
        else:
            cond = STORY[0][1]
            for h, c in STORY:
                if hour >= h:
                    cond = c
            self.source = 'story'
        tgt = dict(PRESETS[cond])
        # weather modulates the daily temperature curve
        t = base_t
        if cond in ('overcast', 'rain', 'drizzle'):
            t -= 2.0
        elif cond == 'thunderstorm':
            t -= 4.0
        elif cond == 'fog':
            t -= 1.5
        elif cond == 'snow':
            t = min(t, 0.5)          # snow chosen by hand in summer: it is a cold day then, not +12 C
        tgt['temp'] = t
        tgt['pressure'] = 1016 - 10 * tgt['cloud'] - (6 if cond == 'thunderstorm' else 0)
        tgt['wind_dir'] = 250.0 if cond != 'thunderstorm' else 280.0
        if cond in ('rain', 'drizzle', 'thunderstorm') and t < 0.8:
            cond = 'snow'
            tgt = dict(PRESETS['snow'], temp=t, pressure=tgt['pressure'], wind_dir=tgt['wind_dir'])
        return cond, tgt

    def _markov_step(self, c):
        nxt = {'clear': ['clear', 'partly_cloudy', 'fog'], 'partly_cloudy': ['clear', 'overcast', 'partly_cloudy'],
               'overcast': ['partly_cloudy', 'drizzle', 'rain', 'overcast'], 'fog': ['partly_cloudy', 'overcast'],
               'drizzle': ['overcast', 'rain'], 'rain': ['overcast', 'drizzle', 'thunderstorm'],
               'thunderstorm': ['rain'], 'snow': ['overcast', 'snow']}[c]
        return self.rnd.choice(nxt)

    def update(self, local_dt, utc_dt, dt_campus):
        """Advance by ``dt_campus`` campus seconds and return the snapshot."""
        cond, tgt = self._target(local_dt)
        self.condition = cond
        doy = local_dt.timetuple().tm_yday
        self.temp_day_mean = 8.5 + 9.5 * math.sin(2 * math.pi * (doy - 110) / 365.0)
        # exponential smoothing with a time constant of ~12 campus minutes; a dashboard command or a
        # clock jump snaps straight to the target (otherwise nothing would change while paused)
        k = 1.0 - math.exp(-max(0.0, dt_campus) / 720.0)
        kp = 1.0 - math.exp(-max(0.0, dt_campus) / 360.0)
        kt = 1.0 - math.exp(-max(0.0, dt_campus) / 1800.0)
        if self.force_snap:
            k = kp = kt = 1.0
            self.force_snap = False
        self.cloud += (tgt['cloud'] - self.cloud) * k
        self.precip += (tgt['precip'] - self.precip) * kp
        self.vis += (tgt['vis'] - self.vis) * kp
        self.wind += (tgt['wind'] - self.wind) * k
        self.rh += (tgt['rh'] - self.rh) * k
        self.temp += (tgt['temp'] - self.temp) * kt
        self.pressure += (tgt['pressure'] - self.pressure) * k
        dd = ((tgt['wind_dir'] - self.wind_dir + 180) % 360) - 180
        self.wind_dir = (self.wind_dir + dd * k + self.rnd.uniform(-2, 2) * min(1.0, dt_campus / 60)) % 360
        self.lightning = tgt['lightning']
        # gusts: 1.1 to 1.4 times the mean wind (a gust is never weaker than the mean)
        gust = self.wind * (1.25 + 0.15 * math.sin(time.time() * 0.9))
        # sun / moon / irradiance
        self.sun = solar.sun_position(utc_dt, self.lat, self.lon)
        self.moon = solar.moon_position(utc_dt, self.lat, self.lon)
        clear = solar.clear_sky_ghi(self.sun['elevation'])
        self.ghi = clear * (1.0 - 0.75 * self.cloud ** 3.4)
        self.uv = max(0.0, self.ghi / 100.0 * 0.9 * (1 - 0.5 * self.cloud))
        # ground state
        hours = dt_campus / 3600.0
        snowing = cond == 'snow' and self.precip > 0.05
        raining = self.precip > 0.05 and not snowing
        if raining:
            self.wetness = min(1.0, self.wetness + hours * (0.6 + self.precip * 0.25))
            self.rain_today_mm += self.precip * hours
            self.pond_level = min(0.35, self.pond_level + self.precip * hours * 0.004)
        else:
            dry = 0.12 + 0.0012 * self.ghi + 0.03 * self.wind
            self.wetness = max(0.0, self.wetness - hours * dry)
            self.pond_level = max(0.0, self.pond_level - hours * 0.01)
        if snowing and self.temp < 1.5:
            self.snow_depth = min(30.0, self.snow_depth + self.precip * hours * 1.0)
        elif self.snow_depth > 0:
            melt = max(0.0, self.temp) * 0.25 + self.ghi * 0.002 + (self.precip * 0.5 if raining else 0)
            self.snow_depth = max(0.0, self.snow_depth - melt * hours)
        if local_dt.hour == 0 and local_dt.minute < 2:
            self.rain_today_mm = 0.0
        # lightning flashes
        self.flash *= math.exp(-dt_campus / 3.0) if dt_campus > 0 else 1.0
        self.pm25 = max(2.0, 6.0 + 10 * (1 - self.wind / 15.0) - 4 * self.precip / 5.0)
        return self.snapshot(gust)

    def lightning_strike(self, now_s):
        """Call every frame with wall-clock-ish seconds; returns True when a flash starts."""
        if not self.lightning:
            return False
        if now_s >= self._next_flash:
            self._next_flash = now_s + self.rnd.uniform(3.0, 11.0)
            self.flash = 1.0
            return True
        return False

    def snapshot(self, gust=None):
        return dict(condition=self.condition, source=self.source, mode=self.mode, cloud=round(self.cloud, 3),
                    precip_mm_h=round(self.precip, 2), visibility_m=round(self.vis), wind_ms=round(self.wind, 1),
                    gust_ms=round(gust if gust is not None else self.wind * 1.3, 1), wind_dir=round(self.wind_dir),
                    rh=round(self.rh, 1), temp_c=round(self.temp, 1), pressure_hpa=round(self.pressure, 1),
                    ghi_wm2=round(self.ghi), uv_index=round(self.uv, 1), pm25=round(self.pm25, 1),
                    sun_az=round(self.sun['azimuth'], 2), sun_el=round(self.sun['elevation'], 2),
                    moon_az=round(self.moon['azimuth'], 1), moon_el=round(self.moon['elevation'], 1),
                    moon_illum=round(self.moon['illumination'], 2), snow_cm=round(self.snow_depth, 1),
                    wetness=round(self.wetness, 2), pond_level_m=round(self.pond_level, 3),
                    rain_today_mm=round(self.rain_today_mm, 1), lightning=self.lightning,
                    temp_day_mean_c=round(getattr(self, 'temp_day_mean', self.temp), 1),
                    live_error=self.live.error if self.mode == 'live' else None)
