"""Building physics and IoT sensor model of the campus (standard library only).

Every room is a small lumped model updated in campus time:

* temperature: one-node RC model (envelope losses, ventilation, solar gains through the windows
  depending on the facade orientation and the sun, internal gains from people, radiator power
  from a PI thermostat with day/night set points);
* CO2: mass balance of people's exhaled CO2 against ventilation (infiltration or open window);
* humidity, illuminance (daylight + lamps), occupancy, window contact, blinds;
* automations a building management system would run: open windows on high CO2 unless it rains,
  is cold or stormy; close them in a storm; lower blinds against the sun when it is warm; switch
  lights with presence and daylight.

The campus energy system: rooftop PV (green roof + PV), a battery, a heat pump for heating,
robots charging, elevators, kitchen/laundry/base loads, the grid (or island mode in a power cut).
"""

import math
import random

from . import solar

CO2_OUT = 420.0          # ppm
CO2_PERSON = 0.0052      # l/s exhaled by a resting senior (~18.7 l/h)
HEAT_PERSON = 80.0       # W sensible
U_ENV = 0.8              # W/m2K effective envelope (walls+windows, per m2 floor area of facade)


class Room:
    __slots__ = ('id', 'kind', 'floor', 'zone', 'area', 'volume', 'win_area', 'win_dirs', 'temp', 'rh', 'co2', 'occ',
                 'occ_people', 'lux', 'window', 'blinds', 'light', 'heat_w', 'setpoint', 'integral', 'C', 'UA',
                 'infil_ach', 'smoke', 'fall', 'bed', 'door', 'water_leak', 'name', 'alarm')

    def __init__(self, r, rnd):
        self.id = r['id']
        self.kind = r['kind']
        self.floor = r['floor']
        self.zone = r['zone']
        self.name = r.get('name_en', r['id'])
        self.area = max(6.0, r['area'])
        self.volume = self.area * 2.9
        self.win_area = r.get('window_area', 0.0)
        self.win_dirs = r.get('window_dirs', [])
        self.temp = 21.0 + rnd.uniform(-0.6, 0.6)
        self.rh = 45.0 + rnd.uniform(-4, 4)
        self.co2 = 520.0 + rnd.uniform(0, 120)
        self.occ = 0.0
        self.occ_people = []
        self.lux = 0.0
        self.window = False
        self.blinds = 0.0
        self.light = 0.0
        self.heat_w = 0.0
        self.setpoint = 21.0
        self.integral = 0.0
        # thermal capacity incl. furniture and interior walls; envelope conductance
        self.C = self.area * 160e3                   # J/K (light-medium construction)
        ext = 1.0 if self.win_dirs else 0.25         # rooms without facade lose little
        self.UA = U_ENV * self.area * ext + 1.2 * self.win_area
        self.infil_ach = 0.4
        self.smoke = False
        self.fall = None
        self.bed = None
        self.door = 'closed'
        self.water_leak = False
        self.alarm = None


def _resident_schedule(hour, kind, offset, weather_good):
    """Where an abstract resident is: 'room', 'common', 'hub', 'garden', 'away' (probability-free, offset in h)."""
    h = (hour - offset) % 24
    if kind not in ('care', 'apartment', 'lab_apartment'):
        return None
    if h < 6.8 or h >= 21.8:
        return 'room'
    if 7.3 <= h < 8.6 or 12.0 <= h < 13.0 or 18.0 <= h < 19.0:
        return 'common'
    if 9.5 <= h < 11.5:
        return 'hub'
    if 14.8 <= h < 17.3:
        return 'garden' if weather_good else 'common'
    return 'room'


class BuildingModel:
    def __init__(self, campus, seed=5):
        self.campus = campus
        rnd = random.Random(seed)
        self.rnd = rnd
        self.rooms = {r['id']: Room(r, rnd) for r in campus.data['rooms']}
        self.offsets = {rid: rnd.uniform(-0.4, 0.4) for rid in self.rooms}
        self.common_of = {}
        for r in campus.data['rooms']:
            if r['kind'] == 'common':
                self.common_of[(r['zone'], r['floor'])] = r['id']
        # energy system
        self.pv_kwp = self._pv_capacity()
        self.batt_kwh = 250.0
        self.batt_soc = 0.62
        self.batt_kw_max = 100.0
        self.grid_ok = True
        self.energy = dict(pv_kw=0.0, load_kw=0.0, grid_kw=0.0, batt_kw=0.0, heat_kw=0.0, hp_kw=0.0, cop=3.5,
                           robots_kw=0.0, elevators_kw=0.0, lighting_kw=0.0, kitchen_kw=0.0, base_kw=0.0,
                           pv_kwp=round(self.pv_kwp, 1), batt_kwh=self.batt_kwh)   # plant ratings (dashboard)
        self.today = dict(pv_kwh=0.0, load_kwh=0.0, import_kwh=0.0, export_kwh=0.0, heat_kwh=0.0, co2_kg=0.0)
        self.alerts = []
        self.t_out_24h = None          # smoothed outdoor temperature for the heating limit
        self.heating_on = True

    def _pv_capacity(self):
        n = sum(1 for _ in range(1))
        _ = n
        return 210.0  # kWp on the upper green roofs (about 1,100 m2 of modules)

    # ------------------------------------------------------------------ main update
    def step(self, dt, hour, weather, people_by_room, robots_charging_kw=0.0, elevators_kw=0.0, alarm=None):
        """Advance ``dt`` campus seconds. ``people_by_room``: room id -> list of embodied people ids."""
        if dt < 0:
            return  # dt == 0 (paused clock) still refreshes instantaneous values such as PV power
        t_out = weather['temp_c']
        raining = weather['precip_mm_h'] > 0.1
        windy = weather['wind_ms'] > 9.0
        ghi = weather['ghi_wm2']
        sun_az, sun_el = weather['sun_az'], weather['sun_el']
        good = (not raining) and weather['cloud'] < 0.7 and t_out > 12
        night = hour < 6.5 or hour >= 22.0
        # heating limit temperature (Heizgrenze): no space heating when the 24 h mean is above 15 C
        if self.t_out_24h is None:
            self.t_out_24h = weather.get('temp_day_mean_c', t_out)
        self.t_out_24h += (t_out - self.t_out_24h) * (1 - math.exp(-dt / 86400.0))
        self.heating_on = self.t_out_24h < 15.0
        sun_dir = solar.sun_vector_enu(sun_az, sun_el) if sun_el > 0 else None
        diffuse = ghi * (0.25 + 0.6 * weather['cloud'])
        # abstract residents -> occupancy
        occ = {rid: 0.0 for rid in self.rooms}
        for rid, room in self.rooms.items():
            where = _resident_schedule(hour, room.kind, self.offsets[rid], good)
            if where is None:
                continue
            n = 1.0 if room.kind == 'care' else 1.4
            if where == 'room':
                occ[rid] += n
            elif where == 'common':
                c = self.common_of.get((room.zone, room.floor))
                if c:
                    occ[c] += n
            elif where == 'hub':
                pass
        # staff in nurse stations / kitchen / offices by day
        for rid, room in self.rooms.items():
            if room.kind in ('nurse', 'office', 'kitchen', 'laundry', 'doctor', 'pharmacy', 'control') and 6.5 <= hour < 20:
                occ[rid] += 1.5 if room.kind != 'kitchen' else (4.0 if 9.5 <= hour < 13.5 or 16 <= hour < 18.5 else 1.5)
            if room.kind == 'kiga' and 7.5 <= hour < 16.0:
                occ[rid] += 9.0
            if room.kind == 'daycare' and 8.0 <= hour < 16.5:
                occ[rid] += 6.0
            if room.kind == 'cafe' and 9.0 <= hour < 18.0:
                occ[rid] += 6.0
        for rid, plist in (people_by_room or {}).items():
            if rid in occ:
                occ[rid] += len(plist)
        heat_total = 0.0
        light_total = 0.0
        for rid, room in self.rooms.items():
            room.occ = occ[rid]
            room.occ_people = list((people_by_room or {}).get(rid, []))
            # set point: comfortable for seniors by day, slightly lower at night
            day_sp = 22.0 if room.kind in ('care', 'apartment', 'lab_apartment', 'common', 'daycare') else 21.0
            if room.kind in ('store', 'supply', 'tech', 'robot_hub', 'stairs', 'laundry', 'kitchen'):
                day_sp = 18.0
            room.setpoint = day_sp - (1.5 if night else 0.0)
            # solar gains through the windows
            q_sol = 0.0
            if room.win_area > 0 and ghi > 0:
                direct = max(0.0, ghi - diffuse)
                for a in room.win_dirs:
                    nrm = (math.cos(a), math.sin(a), 0.0)
                    cosi = 0.0
                    if sun_dir:
                        cosi = max(0.0, nrm[0] * sun_dir[0] + nrm[1] * sun_dir[1])
                        cosi = cosi / max(0.15, math.sin(math.radians(max(5.0, sun_el)))) * 0.5
                    q_sol += (room.win_area / max(1, len(room.win_dirs))) * 0.5 * (direct * min(1.5, cosi) + 0.5 * diffuse)
                q_sol *= (1.0 - 0.75 * room.blinds)
            # ventilation: infiltration + demand-controlled mechanical ventilation (80 % heat recovery)
            # + open window
            dcv = 0.5 + 3.0 * max(0.0, min(1.0, (room.co2 - 700.0) / 500.0))
            if room.kind in ('kitchen', 'laundry'):
                dcv += 2.0
            ach = room.infil_ach + dcv + (3.5 if room.window else 0.0)
            vent_wk = (room.infil_ach + dcv * 0.2 + (3.5 if room.window else 0.0)) * room.volume / 3600.0 * 1.2 * 1005.0
            # heating PI
            err = room.setpoint - room.temp
            room.integral = max(-2.0, min(4.0, room.integral + err * dt / 3600.0))
            q_max = 70.0 * room.area
            room.heat_w = max(0.0, min(q_max, (err * 0.9 + room.integral * 0.25) * q_max))
            if not self.heating_on:
                room.heat_w = 0.0
            elif room.window:
                room.heat_w *= 0.3
            q_int = HEAT_PERSON * room.occ + 4.0 * room.area
            dT = (room.UA * (t_out - room.temp) + vent_wk * (t_out - room.temp) + q_sol + q_int + room.heat_w) / room.C
            room.temp += max(-2.0, min(2.0, dT * dt))
            heat_total += room.heat_w
            # CO2 (ppm): generation (l/s -> m3/s) vs ventilation
            gen = CO2_PERSON * room.occ / 1000.0
            vdot = ach * room.volume / 3600.0
            dc = (gen * 1e6 - vdot * (room.co2 - CO2_OUT)) / room.volume
            room.co2 = max(CO2_OUT, room.co2 + max(-400.0, min(400.0, dc * dt)))
            # humidity: drifts to outdoor-derived equilibrium plus moisture from people/kitchens
            target_rh = max(28.0, min(70.0, weather['rh'] * (0.55 if t_out < 10 else 0.8) + 3.0 * room.occ +
                                      (15 if room.kind in ('kitchen', 'laundry') else 0)))
            room.rh += (target_rh - room.rh) * (1 - math.exp(-dt / 5400.0))
            # daylight (lux on the work plane) and lamps
            daylight = 0.0
            if room.win_area > 0:
                daylight = (ghi * 110.0) * (room.win_area / max(room.area, 1.0)) * 0.12 * (1 - 0.7 * room.blinds)
            private = room.kind in ('care', 'apartment', 'lab_apartment')
            want_light = room.occ > 0.2 and daylight < 300 and not (night and private)
            if private and room.occ > 0.2 and 20.0 < hour < 22.5 and daylight < 300:
                want_light = True
            level = 1.0 if want_light else 0.0
            if not want_light and daylight < 120 and room.kind == 'common':
                level = 0.35  # orientation light in the shared kitchens all night
            k_light = 1.0 if dt == 0 else 1 - math.exp(-dt / 30.0)
            room.light += (level - room.light) * k_light
            room.lux = daylight + 450.0 * room.light
            light_total += 9.0 * room.area * room.light
            # automations: windows and blinds
            if room.win_area > 0:
                if room.window:
                    if room.co2 < 650 or raining or windy or t_out < 2 or room.temp < room.setpoint - 2.0:
                        room.window = False
                else:
                    if room.co2 > 1100 and not raining and not windy and t_out > 4 and room.occ > 0:
                        room.window = True
                    if t_out > 20 and room.temp > 25 and not raining and t_out < room.temp:
                        room.window = True
                hot_sun = q_sol > 400 and room.temp > 23.5
                room.blinds += ((1.0 if hot_sun else 0.0) - room.blinds) * (1 - math.exp(-dt / 120.0))
            # smoke detector follows the alarm scenario
            room.smoke = bool(alarm and alarm.get('kind') == 'fire' and alarm.get('room') == rid)
        self._energy(dt, hour, weather, heat_total, light_total, robots_charging_kw, elevators_kw)

    # ------------------------------------------------------------------ energy
    def _energy(self, dt, hour, weather, heat_w, light_w, robots_kw, elevators_kw):
        t_out = weather['temp_c']
        ghi = weather['ghi_wm2']
        snow = weather.get('snow_cm', 0.0)
        t_cell = t_out + ghi / 800.0 * 25.0
        pv = self.pv_kwp * ghi / 1000.0 * 0.84 * (1 - 0.004 * (t_cell - 25.0))
        if snow > 2.0:
            pv *= 0.05
        pv = max(0.0, pv)
        cop = max(2.0, min(5.2, 3.1 + 0.075 * t_out))
        hp = heat_w / 1000.0 / cop
        kitchen = 0.0
        if 9.5 <= hour < 12.2:
            kitchen = 55.0
        elif 16.0 <= hour < 18.2:
            kitchen = 40.0
        elif 6.0 <= hour < 7.8:
            kitchen = 18.0
        laundry = 22.0 if 8.0 <= hour < 15.0 else 0.0
        base = 38.0 + (12.0 if 7 <= hour < 21 else 0.0)
        load = hp + light_w / 1000.0 + kitchen + laundry + base + robots_kw + elevators_kw
        # battery: charge from surplus, discharge to cover the evening peak or in island mode
        surplus = pv - load
        batt = 0.0
        if not self.grid_ok:
            batt = -min(self.batt_kw_max, max(0.0, -surplus))  # discharge to cover the gap
            if surplus > 0:
                batt = min(self.batt_kw_max, surplus)
        elif surplus > 0 and self.batt_soc < 0.97:
            batt = min(self.batt_kw_max, surplus)
        elif surplus < 0 and (17.0 <= hour < 22.5) and self.batt_soc > 0.25:
            batt = -min(self.batt_kw_max, -surplus)
        e = batt * dt / 3600.0
        new_soc = self.batt_soc + (e * 0.95 if e > 0 else e / 0.95) / self.batt_kwh
        if new_soc < 0.05:
            batt = 0.0
            new_soc = self.batt_soc
        self.batt_soc = max(0.0, min(1.0, new_soc))
        grid = load + batt - pv if self.grid_ok else 0.0
        self.energy.update(pv_kw=round(pv, 1), load_kw=round(load, 1), grid_kw=round(grid, 1), batt_kw=round(batt, 1),
                           batt_soc=round(self.batt_soc, 3), heat_kw=round(heat_w / 1000.0, 1), hp_kw=round(hp, 1),
                           cop=round(cop, 2), robots_kw=round(robots_kw, 2), elevators_kw=round(elevators_kw, 2),
                           lighting_kw=round(light_w / 1000.0, 1), kitchen_kw=kitchen, laundry_kw=laundry, base_kw=base,
                           grid_ok=self.grid_ok)
        h = dt / 3600.0
        self.today['pv_kwh'] += pv * h
        self.today['load_kwh'] += load * h
        self.today['heat_kwh'] += heat_w / 1000.0 * h
        if grid > 0:
            self.today['import_kwh'] += grid * h
            self.today['co2_kg'] += grid * h * 0.38
        else:
            self.today['export_kwh'] += -grid * h

    def reset_day(self):
        for k in self.today:
            self.today[k] = 0.0

    # ------------------------------------------------------------------ export
    def room_snapshot(self):
        out = {}
        for rid, r in self.rooms.items():
            out[rid] = [round(r.temp, 1), round(r.rh), int(r.co2), round(r.occ, 1), int(r.lux), int(r.window),
                        round(r.blinds, 2), round(r.light, 2), int(r.heat_w), int(r.smoke)]
        return out

    ROOM_FIELDS = ['temp_c', 'rh', 'co2_ppm', 'occupancy', 'lux', 'window_open', 'blinds', 'light', 'heating_w', 'smoke']

    def summary(self):
        temps = [r.temp for r in self.rooms.values() if r.kind in ('care', 'apartment', 'common')]
        co2 = [r.co2 for r in self.rooms.values() if r.occ > 0.5]
        return dict(rooms=len(self.rooms), avg_temp=round(sum(temps) / max(1, len(temps)), 1),
                    max_co2=int(max(co2) if co2 else 420), windows_open=sum(1 for r in self.rooms.values() if r.window),
                    lights_on=sum(1 for r in self.rooms.values() if r.light > 0.5),
                    occupied=sum(1 for r in self.rooms.values() if r.occ > 0.5),
                    sensors=self.sensor_count())

    def sensor_count(self):
        n = 0
        for r in self.rooms.values():
            n += 6  # temp, rh, co2, presence, lux, smoke
            if r.win_area > 0:
                n += 2  # window contact, blinds
            if r.kind in ('care', 'apartment', 'lab_apartment'):
                n += 2  # fall radar, bed occupancy
            if r.kind in ('kitchen', 'laundry', 'common'):
                n += 1  # water leak
        return n + 24  # + weather station, energy meters, battery, pond, elevators
