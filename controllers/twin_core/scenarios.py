"""Scenarios the twin can play: incidents and events that show the systems working together.

fire_drill    smoke detector in a care room -> alarm, fire doors close, elevators recalled to the
              ground floor, robots park out of the escape routes, people evacuate to the assembly
              point; the dashboard counts the evacuated
fall          a resident falls; the radar sensor in the room detects it, the nurse is alerted and
              walks over, a robot brings the emergency kit (robots fetch and carry, people care);
              nobody falls during a fire evacuation (life would not let them)
lunch_rush    meal deliveries to every shared kitchen at once
parcel_van    the parcel van stops at the parcel station; the rover brings the parcels in, the
              indoor robots take them to the apartments
power_outage  the grid fails: battery island mode, one elevator, robots finish and dock, dim lights;
              the grid comes back after 150 s (or with the all clear)
heatwave      34 C outside: blinds down, windows managed, robots do hydration rounds; the all clear
              ends it and gives the weather back its previous mode
visitors      relatives arrive from the bus stop and visit residents
night_round   23:00, night mode: quiet robots, a resident gets up and walks; night mode ends at 06:00
              (or with a clock jump into the day, or the all clear). Like every clock jump, the jump to
              23:00 skips the scheduled rounds in between, as at the start of a run: the env 'epoch'
              changes and the fleet's schedule starts over (no backlog of the day's meals and medication)

Incidents have a priority (fire > fall > power, see Twin.set_alarm): a fall or a power cut never
replaces a fire alarm, and each scenario closes only the incident it opened.
"""

import random

from aliatwin import protocol

EVACUATING = ('evacuating', 'at the assembly point')     # life's activities during a fire evacuation


def _evacuating(p):
    return p.get('mode') == 'evac' or p.get('activity') in EVACUATING


class Scenarios:
    def __init__(self, twin):
        self.tw = twin
        self.rnd = random.Random(17)
        self.timers = []      # (sim_time, callback)
        self.fall = None
        self.power_alarm = None   # the incident the power cut opened (restore_power closes just that one)
        self.outage = 0           # +1 per outage and per restore: a restore timer of an older outage does nothing
        self.pre_heat = None      # (weather mode, manual condition) before the heatwave
        self.night = False        # night mode sent to the fleet, not yet ended

    def _at(self, t, fn):
        self.timers.append((t, fn))

    def _cmd(self, to, cmd, **kw):
        msg = dict(t='cmd', to=to, cmd=cmd, **kw)
        # the elevators listen on their own channel
        self.tw.send(msg, protocol.ELEV if to == 'elevators' else protocol.TWIN)

    def start(self, name, t):
        tw = self.tw
        now = tw.clock_str()
        if name == 'fire_drill':
            room = self.rnd.choice([r for r in tw.campus.rooms.values() if r['kind'] == 'care' and r['floor'] >= 1])
            a = dict(kind='fire', room=room['id'], zone=room['zone'], floor=room['floor'], since=now,
                     text='Smoke detector %s (%s)' % (tw.room_label(room['id']), room['name_en']), evacuated=0,
                     to_evacuate=0, acknowledged=False, drill=True)
            tw.set_alarm(a)
            for to in ('fleet', 'life', 'elevators'):
                self._cmd(to, 'alarm', kind='fire', room=room['id'], zone=room['zone'], floor=room['floor'])
            tw.alert('alarm', 'FIRE ALARM (drill): smoke in %s - evacuate wing %s' % (tw.room_label(room['id']), room['zone']),
                     room['id'])
            return 'fire drill started in %s' % room['id']
        if name == 'fall':
            # life lets nobody fall during an evacuation (and gets fallen people up when one starts)
            if tw.fire_alarm():
                return 'no fall during the fire evacuation'
            residents = [p for p in tw.people.values() if p.get('role') == 'resident' and p.get('floor') is not None
                         and p.get('activity') not in ('lying', 'falling', 'fallen') and p.get('mode') != 'fallen'
                         and not _evacuating(p)]
            if not residents:
                return 'no resident available'
            p = self.rnd.choice(residents)
            self.fall = dict(human=p['id'], name=p.get('name', p['id']), room=p.get('room'), t=t)
            self._cmd('life', 'fall', human=p['id'])
            self._at(t + 4.0, lambda: self._fall_detected())
            return 'resident %s falls' % p.get('name')
        if name == 'lunch_rush':
            self._cmd('fleet', 'lunch_rush')
            tw.event('task', 'Lunch rush: meals for every shared kitchen')
            return 'lunch rush'
        if name == 'parcel_van':
            self._cmd('life', 'van', action='arrive')
            tw.event('people', 'Parcel van on its way to the parcel station')
            return 'parcel van'
        if name == 'power_outage':
            tw.building.grid_ok = False
            self.power_alarm = dict(kind='power', room=None, zone=None, floor=None, since=now,
                                    text='Grid failure - battery island mode', evacuated=None, to_evacuate=None,
                                    acknowledged=False)
            tw.set_alarm(self.power_alarm)
            for to in ('fleet', 'elevators'):
                self._cmd(to, 'power', grid=False)
            tw.alert('warn', 'Power cut: campus runs on the battery (island mode), one elevator only')
            self.outage += 1
            n = self.outage
            self._at(t + 150.0, lambda: self.outage == n and self.restore_power())
            return 'power outage'
        if name == 'heatwave':
            if self.pre_heat is None:
                self.pre_heat = (tw.weather.mode, tw.weather.manual)
            tw.weather.set_mode('manual', 'clear')
            tw.heat_offset = 12.0
            self._cmd('fleet', 'hydration_round')
            tw.alert('warn', 'Heat warning: 34 C - hydration round started, blinds down')
            return 'heatwave'
        if name == 'visitors':
            self._cmd('life', 'visitors')
            tw.event('people', 'Visitors arriving from the bus stop')
            return 'visitors'
        if name == 'night_round':
            tw.jump_hour(23.0)
            self._cmd('fleet', 'night_mode', on=True)
            self.night = True                     # update() ends it in the morning
            self._at(t + 6.0, lambda: self._cmd('life', 'night_wander'))
            tw.event('task', 'Night mode: quiet robots, night round')
            return 'night round'
        return 'unknown scenario %s' % name

    def _fall_detected(self):
        tw = self.tw
        f = self.fall
        if not f or f.get('alarm'):
            return
        if tw.fire_alarm() or _evacuating(tw.people.get(f['human'], {})):
            # an evacuation started meanwhile: life got the resident up, the radar has nobody to report
            self.fall = None
            tw.event('people', 'Fall radar: %s is evacuating, no fall alarm' % f['name'])
            return
        room = f.get('room') or tw.person_room(f['human'])
        p = tw.people.get(f['human'], {})
        zone = None
        if room in tw.campus.rooms:
            zone = tw.campus.rooms[room]['zone']
        elif p.get('x') is not None and p.get('y') is not None:
            zone = tw.campus.zone_at(p['x'], p['y'], p.get('floor') or 0)
        if room:
            where, sensor = 'in %s' % tw.room_label(room), 'radar'
        elif zone == 'outdoor':
            # no room radar outside: the resident's emergency wearable reports the fall, the rover brings the kit
            where, sensor = 'outside', 'the emergency wearable'
        else:
            where, sensor = 'in %s' % ('the Marktplatz' if zone == 'hub' else
                                       ('the %s corridor' % zone if zone else 'the corridor')), 'radar'
        f['alarm'] = dict(kind='fall', room=room, zone=zone,
                          floor=tw.campus.rooms[room]['floor'] if room in tw.campus.rooms else p.get('floor'),
                          since=tw.clock_str(), text='Fall detected by %s %s (%s)' % (sensor, where, f['name']),
                          evacuated=None, to_evacuate=None, acknowledged=False)
        tw.set_alarm(f['alarm'])
        tw.alert('alarm', 'Fall detected %s: %s - nurse alerted, %s brings the emergency kit'
                 % (where, f['name'], 'the outdoor rover' if zone == 'outdoor' else 'a robot'), room)
        self._cmd('life', 'nurse_to', human=f['human'], room=room)
        # the kit goes to the room, or to the person's spot when the fall happened in a corridor
        self._cmd('fleet', 'kit', room=room, x=p.get('x'), y=p.get('y'), floor=p.get('floor'))

    def on_life_event(self, ev):
        tw = self.tw
        kind = ev.get('event')
        if kind == 'helped_up' and self.fall and ev.get('human') == self.fall['human']:
            if not ev.get('text'):               # life usually reports it itself (read_bus logs its text)
                name = self.fall['name']
                their = 'her' if name.startswith('Frau') else ('his' if name.startswith('Herr') else 'their')
                tw.event('people', '%s is back on %s feet' % (name, their))
            a, self.fall = self.fall.get('alarm'), None
            if a is not None:
                tw.clear_alarm(a)                # this fall's incident only
        elif kind == 'van_arrived':
            self._cmd('fleet', 'parcels', count=ev.get('parcels', 5))
            tw.event('task', 'Parcel van arrived: %d parcels for the rover' % ev.get('parcels', 5))
        elif kind == 'evacuation':
            fire = tw.fire_alarm()
            if fire:
                fire['evacuated'] = ev.get('evacuated', 0)
                fire['to_evacuate'] = ev.get('total', 0)

    def restore_power(self):
        tw = self.tw
        if tw.building.grid_ok:
            return
        self.outage += 1                         # a restore timer still pending for this outage does nothing
        tw.building.grid_ok = True
        for to in ('fleet', 'elevators'):
            self._cmd(to, 'power', grid=True)
        if self.power_alarm is not None:
            tw.clear_alarm(self.power_alarm)     # the power incident only (a fire alarm stays open)
            self.power_alarm = None
        tw.event('energy', 'Grid back - battery recharging')

    def end_night(self, why):
        self.night = False
        self._cmd('fleet', 'night_mode', on=False)
        self.tw.event('task', 'Night mode ends (%s): robots at day speed again' % why)

    def all_clear(self):
        """Back to normal operation. A resident still on the floor is left to the nurse: a pending fall timer
        still raises the fall alarm (life gets nobody up without a nurse)."""
        tw = self.tw
        # night mode first: the fleet then re-broadcasts the robots' mode once, when its alarm ends
        if self.night:
            self.end_night('all clear')
        else:
            self._cmd('fleet', 'night_mode', on=False)
        for to in ('fleet', 'life', 'elevators'):
            self._cmd(to, 'all_clear')
        if not tw.building.grid_ok:
            self.restore_power()
        tw.heat_offset = 0.0
        if self.pre_heat:
            mode, cond = self.pre_heat
            self.pre_heat = None
            if tw.weather.mode == 'manual' and tw.weather.manual == 'clear':   # unless the operator chose since
                tw.weather.manual = cond
                tw.weather.set_mode(mode)    # (set_mode(mode, cond) would switch to manual again)
        tw.clear_alarm()
        tw.event('alarm', 'All clear')

    def update(self, t):
        due = [x for x in self.timers if x[0] <= t]
        if due:
            self.timers = [x for x in self.timers if x[0] > t]
            for _, fn in due:
                try:
                    fn()
                except Exception as e:  # a scenario step must never stop the twin
                    print('scenario step failed:', e, flush=True)
        if self.night:
            n = self.tw.now()
            if 6.0 <= n.hour + n.minute / 60.0 < 22.0:   # the morning, or a clock jump into the day
                self.end_night(n.strftime('%H:%M'))

    _ = protocol
