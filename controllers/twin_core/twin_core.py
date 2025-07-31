"""twin_core: the supervisor at the heart of the ALIA Campus Digital Twin.

* campus clock (time scale, jumps, live mode) and the real sun/moon position for Weiherhammer;
* weather engine (story / random / live from Open-Meteo / manual) and the environment renderer;
* building physics and ~1,550 virtual IoT sensors, energy system;
* smart doors, camera director (presets, tour, follow, cut-away, screenshots), HUD;
* data bus monitor: hears every radio channel (robots, fleet manager, elevators, life);
* scenarios (fire drill, fall, power cut, ...);
* web dashboard + JSON API + Server-Sent Events on http://127.0.0.1:8765.

controllerArgs: --start=2026-06-21T06:30|now --scale=30 --weather=story|random|live|manual[:<condition>]
                --port=8765 --test-seconds=N (quit after N simulated seconds, write a report)
Environment variables with the same names (ALIA_START, ALIA_SCALE, ALIA_WEATHER, ALIA_PORT,
ALIA_TEST_SECONDS) override the arguments. ``live`` weather runs the campus clock in real time
(start and scale are then ignored); an unknown weather value falls back to the story with a warning.
"""

import argparse
import datetime as dt
import json
import math
import os
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))
sys.path.insert(0, HERE)

from controller import Supervisor  # noqa: E402
from aliatwin import building, campus as campus_mod, clock as clock_mod, protocol, solar, weather as weather_mod  # noqa: E402
from aliatwin.mqtt import MqttBridge  # noqa: E402
from aliatwin.webapi import WebAPI, campus_for_web, validate_command  # noqa: E402
from director import Director  # noqa: E402
from doors import DoorSystem  # noqa: E402
from hud import HUD  # noqa: E402
from renderer import Renderer  # noqa: E402
from scenarios import Scenarios  # noqa: E402

COLORS = {'ALIA-01': '#27347f', 'ALIA-02': '#1a8c8c', 'ALIA-03': '#d96b1a', 'ALIA-04': '#8c40a6',
          'ALIA-05': '#338c40', 'ALIA-06': '#cc334d', 'ALIA-R1': '#f5bf1a'}
DEFAULT_START = '2026-06-21T06:30'
DEFAULT_SCALE = 30.0
ALARM_PRIORITY = {'fire': 0, 'fall': 1, 'power': 2}    # open incidents: the most urgent one is shown and broadcast
_ALL = object()


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default=DEFAULT_START)
    ap.add_argument('--scale', type=float, default=DEFAULT_SCALE)
    ap.add_argument('--weather', default='story')
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--test-seconds', type=float, default=0.0)
    args, _ = ap.parse_known_args()
    env = os.environ
    args.start = env.get('ALIA_START', args.start)
    args.scale = float(env.get('ALIA_SCALE', args.scale))
    args.weather = env.get('ALIA_WEATHER', args.weather)
    args.port = int(env.get('ALIA_PORT', args.port))
    args.test_seconds = float(env.get('ALIA_TEST_SECONDS', args.test_seconds))
    return args


MQTT_ROOT = os.environ.get('ALIA_MQTT_ROOT', 'alia/campus')
ROOM_FIELDS = ('temp_c', 'rh', 'co2_ppm', 'occupancy', 'lux', 'window_open', 'blinds', 'light', 'heat_w', 'smoke')
# The safety layer checks at most ~3.7 m ahead (0.9 m/s); the gate is updated every 4 steps (128 ms), in
# which a robot and a walking person close in by < 0.3 m: 6.5 m leaves more than 2 m of margin.
GATE_ON = 6.5     # m: a robot's lidar runs when something that moves is this close (same floor)
GATE_OFF = 8.5    # m: ... and stops again beyond this distance


def _pos(node):
    """World position from the tracked pose (see enablePoseTracking in Twin.__init__)."""
    p = node.getPose()
    return [p[3], p[7], p[11]]


class Twin:
    def __init__(self, sup=None):
        self.args = parse_args()
        self.sup = sup or Supervisor()
        self.ts = int(self.sup.getBasicTimeStep())
        self.dt = self.ts / 1000.0
        self.campus = campus_mod.load()
        geo = self.campus.geo
        if self.args.start == 'now':
            start = clock_mod.utc_to_local(dt.datetime.now(dt.timezone.utc).replace(tzinfo=None))
        else:
            start = dt.datetime.fromisoformat(self.args.start)
        self.clock = clock_mod.CampusClock(start, scale=self.args.scale)
        # ALIA_WEATHER: story | random | live | manual[:<condition>]; unknown values fall back with a warning
        mode, cond, problems = weather_mod.parse_mode(self.args.weather)
        for p in problems:
            print('weather %r: %s' % (self.args.weather, p), flush=True)
        self.weather = weather_mod.WeatherEngine(geo['lat'], geo['lon'], mode=mode, condition=cond)
        if mode == 'live':
            # live weather is today's weather at the ALIA-Areal: the campus clock runs in real time with it
            self.clock.set_live(True, 0.0)
            if self.args.start not in (DEFAULT_START, 'now') or self.args.scale != DEFAULT_SCALE:
                print('weather live: the campus clock runs in real time, start %s and scale x%g are ignored'
                      % (self.args.start, self.args.scale), flush=True)
        self.building = building.BuildingModel(self.campus)
        self.renderer = Renderer(self.sup, self.campus)
        self.director = Director(self.sup, self.campus, os.path.join(ROOT, 'docs', 'img'))
        self.doors = DoorSystem(self.sup, self.campus)
        self.hud = HUD(self.sup)
        self.scen = Scenarios(self)
        self.receiver = self.sup.getDevice('receiver')
        self.receiver.enable(self.ts)
        self.emitter = self.sup.getDevice('emitter')
        # nodes
        self.robot_nodes = {}
        for spec in self.campus.robots:
            n = self.sup.getFromDef(spec['def_name'])
            if n:
                self.robot_nodes[spec['name']] = n
        rover = self.sup.getFromDef('ALIA_R1')
        if rover:
            self.robot_nodes['ALIA-R1'] = rover
        self.human_nodes = {}
        for h in self.campus.humans:
            n = self.sup.getFromDef(h['def_name'])
            if n:
                self.human_nodes[h['id']] = n
        # the visible body of each robot (DEF ALIA_LOOK in AliaBot.proto): the cut-away hides that, never the Robot
        self.robot_looks = {id(n): n.getFromProtoDef('ALIA_LOOK') for n in self.robot_nodes.values()}
        self.cabins = []
        for eid in self.campus.elevators:
            e = self.sup.getFromDef(eid)
            cab = e.getFromProtoDef('CABIN') if e else None
            if cab:
                self.cabins.append(cab)
        # Positions are read every step: getPosition() is a blocking round trip to Webots (~0.4 ms each, a third
        # of this controller's time when profiled), a tracked pose arrives with the step data for free.
        for n in list(self.robot_nodes.values()) + list(self.human_nodes.values()) + self.cabins:
            n.enablePoseTracking(self.ts)
        self.lidar_gate = os.environ.get('ALIA_LIDAR_GATE', '1') != '0'
        self.gates = {}
        # the gate hint in each robot's customData is cleared once at start, in both gate modes: a value saved
        # in the world by an earlier run must never keep a lidar off (see update_lidar_gates)
        self.gate_fields = {}
        for name, n in self.robot_nodes.items():
            f = n.getField('customData')
            if f is not None:
                f.setSFString('')
                self.gate_fields[name] = f
        # live data from the bus
        self.robots = {}
        self.elevators = {}
        self.fleet = dict(tasks=dict(active=[], queue=[], done=[]), kpi={})
        self.people = {h['id']: dict(id=h['id'], name=h['name'], role=h['role'], x=h['start']['x'], y=h['start']['y'],
                                     floor=h['floor'], activity='resting', room=h.get('home')) for h in self.campus.humans}
        self.sheep = dict(sheep=[[s['x'], s['y']] for s in self.campus.outdoor.get('sheep', [])], sheltered=0)
        self.alarm = None              # the most urgent open incident (set_alarm / clear_alarm)
        self.incidents = []
        self.alerts = []
        self.events = []
        self.alert_id = 0
        self.heat_offset = 0.0
        self.history = {k: [] for k in ('t', 'temp_out', 'pv_kw', 'load_kw', 'grid_kw', 'batt_soc', 'avg_temp',
                                        'max_co2', 'deliveries', 'ghi')}
        self.last_hist_key = None
        self.snap = None
        self.last_campus_update = 0.0
        self.last_day = None
        self.room_label_cache = {}
        self.api = WebAPI(os.path.join(ROOT, 'dashboard'), campus=campus_for_web(self.campus.data), port=self.args.port)
        try:
            self.url = self.api.start()
            print('ALIA twin dashboard: %s' % self.url, flush=True)
        except OSError as e:
            self.url = None
            print('dashboard server not started: %s' % e, flush=True)
        # optional MQTT link (ALIA_MQTT=host[:port]): state, rooms, robots, doors and events out, commands in
        self.mqtt = MqttBridge.from_env(client_id='alia-twin-%d' % os.getpid(),
                                        subscribe=[MQTT_ROOT + '/cmd', MQTT_ROOT + '/door/+/set'])
        self.mqtt_doors = {}
        self._mqtt_session = 0
        if self.mqtt:
            print('MQTT bridge to %s:%d (topics %s/...)' % (self.mqtt.host, self.mqtt.port, MQTT_ROOT), flush=True)
        w = self.weather
        self.event('twin', 'Digital twin started - campus clock %s, %s, weather %s'
                   % (self.now().strftime('%Y-%m-%d %H:%M'), 'live' if self.clock.live else 'x%g' % self.clock.scale,
                      w.mode + (' (%s)' % w.manual if w.mode == 'manual' else '')))

    # ------------------------------------------------------------------ helpers
    def send(self, msg, channel=protocol.TWIN):
        protocol.send(self.emitter, msg, channel)

    def now(self):
        return self.clock.now(self.sup.getTime())

    def clock_str(self):
        return self.now().strftime('%H:%M')

    def room_label(self, rid):
        if rid is None:
            return '-'
        if rid not in self.room_label_cache:
            parts = rid.split('-')
            if parts[0].startswith('W'):
                lab = '%s.%s.%s' % (parts[0][1:], parts[1], parts[2])
            else:
                lab = rid
            self.room_label_cache[rid] = lab
        return self.room_label_cache[rid]

    def event(self, kind, text):
        ev = dict(time=self.clock_str(), kind=kind, text=text)
        self.events.append(ev)
        del self.events[:-120]
        if getattr(self, 'mqtt', None):
            self.mqtt.publish(MQTT_ROOT + '/event', ev)

    def mqtt_update(self, t, step):
        """Publish to MQTT: campus state (retained) and robots at 1 Hz, rooms every 10 s, doors on change;
        take commands from <root>/cmd (the dashboard's JSON) and <root>/door/<id>/set (open|close|auto)."""
        m = self.mqtt
        if m.sessions != self._mqtt_session:
            # a new broker connection (maybe a restarted broker that lost the retained door states): send them again
            self._mqtt_session = m.sessions
            self.mqtt_doors.clear()
        for topic, payload in m.incoming():
            if topic.endswith('/set') and '/door/' in topic:
                c = dict(cmd='door', id=topic.split('/')[-2], mode=payload.strip().strip('"'))
            else:
                try:
                    c = json.loads(payload)
                except ValueError as e:
                    self.event('command', 'MQTT: bad command on %s (%s)' % (topic, e))
                    continue
            self.command(c, 'MQTT')
        if step % 8 == 0:
            for did, v in self.doors.snapshot().items():
                state = 'open' if v > 0.99 else ('closed' if v < 0.01 else 'moving')
                if self.mqtt_doors.get(did) != state:
                    self.mqtt_doors[did] = state
                    m.publish('%s/door/%s' % (MQTT_ROOT, did), dict(state=state, open=v), retain=True)
        if t - getattr(self, '_mqtt_1hz', -1.0) >= 1.0:
            self._mqtt_1hz = t
            w = self.snap
            m.publish(MQTT_ROOT + '/state', dict(
                clock=self.now().isoformat(timespec='seconds'), scale=self.clock.scale,
                weather={k: w.get(k) for k in ('condition', 'temp_c', 'rh', 'wind_ms', 'precip_mm_h', 'ghi_wm2', 'cloud')},
                energy=self.building.energy, building=self.building.summary(), kpi=self.fleet.get('kpi', {}),
                alarm=self.alarm), retain=True)
            for name, r in self.robots.items():
                m.publish('%s/robot/%s' % (MQTT_ROOT, name), {k: r.get(k) for k in (
                    'x', 'y', 'floor', 'state', 'soc', 'v', 'label', 'job', 'payload', 'payload_temp', 'charging')})
        if t - getattr(self, '_mqtt_rooms', -10.0) >= 10.0:
            self._mqtt_rooms = t
            for rid, snap in self.building.room_snapshot().items():
                m.publish('%s/room/%s' % (MQTT_ROOT, rid), dict(zip(ROOM_FIELDS, snap)))

    def alert(self, level, text, room=None):
        self.alert_id += 1
        self.alerts.append(dict(id=self.alert_id, time=self.clock_str(), level=level, text=text, room=room))
        del self.alerts[:-40]
        self.event('alarm' if level == 'alarm' else 'sensor', text)

    def set_alarm(self, a):
        """Open incident ``a`` (it replaces an open one of the same kind). A fall or a power cut never hides a
        fire alarm: the most urgent open incident (fire > fall > power) is the one shown and broadcast."""
        self.incidents = [x for x in self.incidents if x.get('kind') != a.get('kind')] + [a]
        self._top_alarm()

    def clear_alarm(self, a=_ALL):
        """Close the incident ``a``, the very object its scenario opened (identity, not kind: a later incident of
        another scenario stays open), or every incident when called without one (all clear)."""
        self.incidents = [] if a is _ALL else [x for x in self.incidents if x is not a]
        self._top_alarm()

    def _top_alarm(self):
        self.alarm = min(self.incidents, key=lambda x: ALARM_PRIORITY.get(x.get('kind'), 9)) if self.incidents else None

    def fire_alarm(self):
        """The open fire incident or None: the fire doors and the smoke detector follow this, not ``self.alarm``."""
        return next((x for x in self.incidents if x.get('kind') == 'fire'), None)

    def jump_hour(self, hour):
        n = self.now()
        h = int(hour) % 24
        m = int(round((hour - int(hour)) * 60)) % 60
        target = n.replace(hour=h, minute=m, second=0, microsecond=0)
        if target < n:
            target += dt.timedelta(days=1)
        self.clock.jump(target, self.sup.getTime())
        self.weather.force_snap = True
        self.event('twin', 'Clock jumped to %s' % target.strftime('%a %H:%M'))

    def update_lidar_gates(self, movers):
        """Sensor level of detail. Webots renders each 240 deg lidar with three GPU sub-cameras ten times a
        second, the largest cost of the simulation. The paths keep clear of every wall, so a scan can only
        change what a robot does when something that moves is near: each indoor robot is told whether
        another robot, a person or a door that is not open is within GATE_ON m on its floor, with hysteresis.
        A closed gate is written to the robot's customData as ``sense=0;t=<sim time>`` on every update (every
        4 steps), an open one as '' once. alia_bot only stops scanning while that stamp is at most 0.5 s old,
        so a frozen or crashed twin (or a world saved after a run) can never keep a lidar off.
        ``movers``: robots first (in robot_nodes order), then the tracked people."""
        if not self.lidar_gate:
            return
        now = self.sup.getTime()
        names = list(self.robot_nodes)
        others = [(m[0], m[1], m[2]) for m in movers]
        # people that life animates beyond the tracked specs: their 1 Hz positions, with a wider margin
        tracked = set(self.human_nodes)
        loose = [(p['x'], p['y'], 3.2 * p.get('floor', 0) + 0.1) for hid, p in self.people.items()
                 if hid not in tracked and p.get('x') is not None]
        # a smart door that is not fully open (closing, held closed, fire-locked) counts as moving too
        shut = [(d.x, d.y, d.z) for d in self.doors.doors if d.open < 0.95]
        for i, name in enumerate(names):
            if name == 'ALIA-R1':
                continue                                   # outdoors (cars, animals): always scanning
            x, y, z = others[i]
            d2 = min([(ox - x) ** 2 + (oy - y) ** 2 for j, (ox, oy, oz) in enumerate(others)
                      if j != i and abs(oz - z) < 1.6] or [1e9])
            d2_loose = min([(ox - x) ** 2 + (oy - y) ** 2 for (ox, oy, oz) in loose if abs(oz - z) < 1.6] or [1e9])
            d2_door = min([(ox - x) ** 2 + (oy - y) ** 2 for (ox, oy, oz) in shut if abs(oz - z) < 1.6] or [1e9])
            # loose people move up to ~2 m between their 1 Hz updates; a door counts from 5 m (it opens at 4.5 m)
            d = min(math.sqrt(d2), math.sqrt(d2_loose) - 3.0, math.sqrt(d2_door) + GATE_ON - 5.0)
            on = self.gates.get(name, True)
            if on and d > GATE_OFF:
                on = False
            elif not on and d < GATE_ON:
                on = True
            changed = on != self.gates.get(name)
            self.gates[name] = on
            f = self.gate_fields.get(name)
            if f is not None and (changed or not on):
                f.setSFString('' if on else 'sense=0;t=%.3f' % now)

    def person_room(self, hid):
        p = self.people.get(hid)
        return p.get('room') if p else None

    # ------------------------------------------------------------------ bus
    def read_bus(self):
        for m in protocol.drain(self.receiver):
            t = m.get('t')
            if t == 'status' and m.get('from'):
                self.robots[m['from']] = m
            elif t == 'elevator' and m.get('from'):
                self.elevators[m['from']] = m
            elif t == 'fleet':
                self.fleet = m
            elif t == 'task':
                task = m.get('task', {})
                st = task.get('state')
                if st in ('done', 'failed', 'awaiting_approval', 'assigned'):
                    self.event('task', '#%s %s - %s%s' % (task.get('id'), task.get('label', ''), st.replace('_', ' '),
                                                          (' (%s)' % task['robot']) if task.get('robot') else ''))
            elif t == 'fleet_event':
                self.event(m.get('kind', 'task'), m.get('text', ''))
            elif t == 'people':
                for p in m.get('people', []):
                    if p.get('id'):
                        # life may add people beyond the specs in campus.json (visitors, extras)
                        self.people.setdefault(p['id'], {}).update(p)
                if 'sheep' in m:
                    self.sheep['sheep'] = m['sheep']
                if 'sheep_sheltered' in m:
                    self.sheep['sheltered'] = m['sheep_sheltered']
            elif t == 'life_event':
                if m.get('text'):
                    self.event('people', m['text'])
                self.scen.on_life_event(m)

    # ------------------------------------------------------------------ commands from the dashboard
    def command(self, c, source='Dashboard'):
        """Run one command (web API or MQTT). A malformed or failing one becomes a 'command' event and never
        stops the step or the commands queued behind it."""
        try:
            self.handle(c, source)
        except Exception as e:
            if not isinstance(e, ValueError):
                traceback.print_exc()
            k = c.get('cmd') if isinstance(c, dict) else None
            why = str(e) if isinstance(e, ValueError) else '%s: %s' % (type(e).__name__, e)
            self.event('command', '%s: command %s failed (%s)' % (source, k, why))

    def handle(self, c, source='Dashboard'):
        # names, fields and value ranges first (as the HTTP handler does): nothing changes for a bad command
        err = validate_command(c, self.campus.rooms, self.campus.smart_doors)
        if err:
            raise ValueError(err)
        k = c.get('cmd')
        t = self.sup.getTime()

        def arg(name, default):          # a field that is missing or null takes its default
            v = c.get(name)
            return default if v is None else v

        def file_name():
            return ''.join(ch for ch in str(arg('name', '')) if ch.isalnum() or ch in '_-') or None

        msg = 'ok'
        if k == 'time_scale':
            v = float(arg('value', 30))
            self.clock.set_live(False, t)
            self.clock.set_scale(v, t)
            msg = 'time scale x%g' % v
        elif k == 'jump_time':
            if c.get('date') is not None:
                d = dt.date.fromisoformat(c['date'])
                before = n = self.now()
                if c.get('hour') is not None:
                    # date and hour together: exactly that moment (jump_hour alone always moves forward)
                    h = float(c['hour'])
                    n = dt.datetime.combine(d, dt.time(int(h) % 24, int(round((h - int(h)) * 60)) % 60))
                    self.clock.jump(n, t)
                    self.event('twin', 'Clock jumped to %s' % n.strftime('%a %Y-%m-%d %H:%M'))
                else:
                    self.clock.jump(dt.datetime.combine(d, n.time()), t)
                self.weather.force_snap = True
                if abs((self.now() - before).total_seconds()) > 36 * 3600:
                    # another date or season: the ground starts over (no January snow on a June evening)
                    self.weather.ground_reset()
            else:
                self.jump_hour(float(c['hour']))
            msg = 'clock %s' % self.now().strftime('%Y-%m-%d %H:%M')
        elif k == 'live':
            on = bool(arg('on', True))
            self.clock.set_live(on, t)
            self.weather.set_mode('live' if on else 'story')
            msg = 'live mode %s' % ('on' if on else 'off')
        elif k == 'weather':
            self.weather.set_mode(arg('mode', 'manual'), c.get('condition'))
            msg = 'weather %s %s' % (self.weather.mode, c.get('condition') or '')
        elif k == 'scenario':
            msg = self.scen.start(c['name'], t)
        elif k == 'all_clear':
            self.scen.all_clear()
            msg = 'all clear'
        elif k in ('approve', 'deny'):
            task = int(c['task'])            # the fleet's task ids are integers ("17" would never match)
            self.send(dict(t='cmd', to='fleet', cmd=k, task=task))
            msg = '%s task %d' % (k, task)
        elif k == 'request':
            kind = arg('kind', 'water')
            self.send(dict(t='cmd', to='fleet', cmd='request', kind=kind, room=c['room']))
            msg = 'request %s for %s' % (kind, c['room'])
        elif k == 'camera':
            p = arg('preset', 'aerial')
            if p == 'follow':
                msg = ('camera follows %s' % c['target']) if self.director.follow_robot(c['target']) \
                    else 'camera: no robot %s' % c['target']
            elif p == 'custom':
                # free camera: {"cmd": "camera", "preset": "custom", "eye": [x, y, z], "look": [x, y, z]}
                eye, look = [float(v) for v in c['eye']], [float(v) for v in c['look']]
                dur = float(arg('duration', 2.0))
                self.director.preset = 'custom'
                self.director.tour = None
                self.director.fly_to(eye, look, t, dur)
                msg = 'camera custom'
            else:
                msg = ('camera %s' % p) if self.director.preset_view(p, t) else 'camera: unknown preset %s' % p
        elif k == 'tour':
            on = bool(arg('on', True))
            self.director.start_tour(t, on)
            msg = 'camera tour %s' % ('on' if on else 'off')
        elif k == 'cutaway':
            self.director.set_cutaway(int(arg('floor', 3)))
            msg = 'cut-away %d' % self.director.cutaway
        elif k == 'screenshot':
            msg = self.director.screenshot(file_name())
        elif k == 'acknowledge':
            # an operator has seen the alarm: the banner stops pulsing on every console, the incident stays open
            if self.alarm:
                self.alarm['acknowledged'] = True
                msg = 'alarm acknowledged (%s)' % self.alarm.get('kind')
            else:
                msg = 'no alarm to acknowledge'
        elif k == 'record':
            # {"cmd": "record", "on": true, "name": "tour", "width": 1280, "height": 720}
            msg = self.director.record(bool(arg('on', True)), file_name(), arg('width', 1280), arg('height', 720))
        elif k == 'door':
            # {"cmd": "door", "id": "W1-0", "mode": "open|close|auto"}: what the original project did over MQTT
            msg = self.doors.set_override(str(c['id']), str(arg('mode', 'auto')))
        self.event('command', '%s: %s' % (source, msg))

    # ------------------------------------------------------------------ state for the API
    def build_state(self, loc):
        w = self.snap
        rise, noon, sset = solar.sun_times(loc.date(), self.campus.geo['lat'], self.campus.geo['lon'])
        robots = []
        for name, m in sorted(self.robots.items()):
            robots.append(dict(name=name, x=m.get('x'), y=m.get('y'), z=m.get('z'), yaw=m.get('yaw'), floor=m.get('floor'),
                               state=m.get('state'), soc=m.get('soc'), v=m.get('v'), task=m.get('job'),
                               label=m.get('label') or m.get('state'), payload=m.get('payload'),
                               payload_temp=m.get('payload_temp'), charging=m.get('charging', False),
                               odo_km=round((m.get('odo') or 0.0) / 1000.0, 2), color=COLORS.get(name, '#888888'),
                               outdoor=name == 'ALIA-R1'))
        # riders: robots boarding, riding or alighting, in the lift the fleet gave them or in the cabin they stand in
        owners = {lf.get('owner'): eid for eid, lf in (self.fleet.get('lifts') or {}).items()
                  if isinstance(lf, dict) and lf.get('owner')}
        riders = {eid: [] for eid in self.elevators}
        for name, m in sorted(self.robots.items()):
            if m.get('state') not in ('boarding', 'riding', 'alighting'):
                continue
            eid = owners.get(name)
            if eid is None and m.get('x') is not None and m.get('y') is not None:
                d, eid = min(((math.hypot(m['x'] - e['x'], m['y'] - e['y']), k) for k, e in self.campus.elevators.items()),
                             default=(1e9, None))
                eid = eid if d < 1.3 else None
            if eid in riders:
                riders[eid].append(name)
        elevators = []
        for eid, m in sorted(self.elevators.items()):
            e = {k: m.get(k) for k in ('z', 'floor', 'nearest', 'target', 'moving', 'doors', 'mode', 'trips')}
            # on the radio 'floor' is the levelled floor, None while the cabin travels (the fleet relies on that);
            # the API shows a display floor: the nearest one on the way
            if e['floor'] is None:
                e['floor'] = e['nearest'] if e['nearest'] is not None else (
                    int(round(e['z'] / self.campus.floor_height)) if e['z'] is not None else None)
            e['id'] = eid
            e['riders'] = riders[eid]
            elevators.append(e)
        kpi = dict(self.fleet.get('kpi', {}))
        kpi.setdefault('deliveries_today', 0)
        kpi.setdefault('robots_busy', sum(1 for r in robots if r.get('task')))
        kpi.setdefault('robots_charging', sum(1 for r in robots if r.get('charging')))
        kpi.setdefault('elevator_trips', sum((e.get('trips') or 0) for e in elevators))
        kpi.setdefault('approvals_pending', sum(1 for tsk in self.fleet.get('tasks', {}).get('queue', [])
                                                if tsk.get('needs_approval')))
        return dict(
            sim_time=round(self.sup.getTime(), 2),
            clock=dict(local=loc.isoformat(timespec='seconds'), hour=round(loc.hour + loc.minute / 60.0, 3),
                       scale=self.clock.scale, live=self.clock.live, weekday=loc.strftime('%A'),
                       sunrise=clock_mod.utc_to_local(rise).strftime('%H:%M') if rise else None,
                       sunset=clock_mod.utc_to_local(sset).strftime('%H:%M') if sset else None,
                       daylight=w['sun_el'] > -0.8, paused=self.clock.scale == 0 and not self.clock.live),
            weather=w, energy=self.building.energy, today={k: round(v, 1) for k, v in self.building.today.items()},
            building=self.building.summary(), rooms=self.building.room_snapshot(),
            robots=robots, elevators=elevators, doors=self.doors.snapshot(),
            people=list(self.people.values()), animals=self.sheep,
            tasks=self.fleet.get('tasks', dict(active=[], queue=[], done=[])), kpi=kpi,
            alarm=self.alarm, alerts=self.alerts[-20:], events=self.events[-60:],
            view=dict(cutaway=self.director.cutaway, camera=self.director.preset, follow=self.director.following,
                      tour=self.director.tour is not None))

    # ------------------------------------------------------------------ main loop
    def run(self):
        sup = self.sup
        step = 0
        last_pub = 0.0
        last_hud = -1.0
        last_env = -1.0
        last_building = 0.0
        last_vis = -1.0
        env_epoch = self.clock.epoch
        t_wall0 = time.time()
        loc = self.now()
        self.snap = self.weather.update(loc, clock_mod.local_to_utc(loc), 0.0)
        while sup.step(self.ts) != -1:
            t = sup.getTime()
            step += 1
            try:
                self.read_bus()
                for c in self.api.commands():
                    self.command(c)
                loc = self.now()
                utc = clock_mod.local_to_utc(loc)
                if self.last_day != loc.date():
                    if self.last_day is not None:
                        self.building.reset_day()
                    self.last_day = loc.date()
                # weather (every 4 steps, and in the step of a clock jump) with the heatwave offset
                if step % 4 == 0 or step == 1 or self.clock.epoch != env_epoch:
                    dtc = self.clock.campus_seconds(t - self.last_campus_update)
                    self.last_campus_update = t
                    self.snap = self.weather.update(loc, utc, dtc)
                    if self.heat_offset:
                        self.snap['temp_c'] = round(self.snap['temp_c'] + self.heat_offset, 1)
                self.renderer.lightning(t, self.weather.lightning_strike(t))
                # building physics once per simulated second
                if t - last_building >= 1.0:
                    dtc_b = self.clock.campus_seconds(t - last_building)
                    last_building = t
                    by_room = {}
                    for p in self.people.values():
                        if p.get('room'):
                            by_room.setdefault(p['room'], []).append(p['id'])
                    charging = sum(1 for m in self.robots.values() if m.get('charging')) * 0.45
                    moving = sum(1 for e in self.elevators.values() if e.get('moving')) * 7.5
                    # the smoke detector follows the open fire incident (whatever else is shown)
                    self.building.step(dtc_b, loc.hour + loc.minute / 60.0, self.snap, by_room, charging,
                                       moving + 0.6, self.fire_alarm())
                # doors every step (positions straight from the supervisor)
                movers = [tuple(_pos(n)) + ('robot',) for n in self.robot_nodes.values()]
                for n in self.human_nodes.values():
                    p = _pos(n)
                    movers.append((p[0], p[1], p[2] - 1.27, 'person'))
                self.doors.update(t, self.dt, movers, fire_alarm=self.fire_alarm() is not None)
                if step % 4 == 0:
                    self.update_lidar_gates(movers)
                for kind, text in self.doors.drain_events():
                    # door cycles are counted, only fire-door changes and the main entrance are logged (and on MQTT)
                    if 'Fire' in text or 'MAIN' in text:
                        self.event(kind, text)
                # visuals
                self.director.update(t)
                if step % 8 == 0 or step == 1:
                    self._view = self.director.view_position()   # a field read is a round trip: 4 Hz is plenty
                if step % 2 == 0:
                    self.renderer.close_up = self.director.following is not None
                    lit = {}
                    for rid, r in self.building.rooms.items():
                        if r.light > 0.3:
                            lit['WIN_' + rid.replace('-', '_')] = r.light
                    self.renderer.update(t, self.dt * 2, self.snap, self._view, lit, self.alarm,
                                         loc.hour + loc.minute / 60.0, self.building.grid_ok, self.director.cutaway)
                self.renderer.wind(self.dt, self.snap)
                # cut-away: robots, people and cabins above the cut are hidden. At 3 (whole building) the same pass
                # shows them again; hide_above writes only on change and the poses are tracked, so it costs a few
                # dozen lookups every 0.5 s. A robot is hidden by its body (ALIA_LOOK), never by the Robot node: a
                # Robot hidden from the viewpoint got lidar returns that were not there and stopped for good
                # (docs/ARCHITECTURE.md, integration lessons)
                if t - last_vis > 0.5:
                    last_vis = t
                    nodes = [(self.robot_looks[id(n)], _pos(n)[2]) for n in self.robot_nodes.values()
                             if self.robot_looks.get(id(n)) is not None]
                    # people by the floor life reports: a resident lying or sitting upstairs has their root well
                    # below standing height and would otherwise count as one floor down (visible through the cut)
                    for hid, n in self.human_nodes.items():
                        f = self.people.get(hid, {}).get('floor')
                        nodes.append((n, 3.2 * f + 0.1 if isinstance(f, int) else _pos(n)[2] - 1.27))
                    nodes += [(c, _pos(c)[2]) for c in self.cabins]
                    self.director.hide_above(nodes)
                self.scen.update(t)
                # environment broadcast to the other controllers: 1 Hz, and at once after a clock jump. epoch: +1 at
                # every jump; the fleet's schedule then starts over from the hour of this env, the jump's own time
                # (one second later is 5 campus minutes on at x300, and a round due just before it would be skipped)
                if t - last_env >= 1.0 or self.clock.epoch != env_epoch:
                    last_env, env_epoch = t, self.clock.epoch
                    self.send(dict(t='env', clock=loc.isoformat(timespec='seconds'), hour=round(loc.hour + loc.minute / 60.0, 3),
                                   scale=self.clock.scale, epoch=self.clock.epoch, day=self.snap['sun_el'] > -3,
                                   weather={k: self.snap[k] for k in ('condition', 'precip_mm_h', 'temp_c', 'wind_ms',
                                                                      'snow_cm', 'cloud', 'visibility_m', 'lightning')},
                                   alarm=self.alarm, power='grid' if self.building.grid_ok else 'island'))
                if self.mqtt:
                    self.mqtt_update(t, step)
                # history every 5 campus minutes
                key = (loc.date(), (loc.hour * 60 + loc.minute) // 5)
                if key != self.last_hist_key:
                    self.last_hist_key = key
                    h = self.history
                    h['t'].append(loc.strftime('%H:%M'))
                    h['temp_out'].append(self.snap['temp_c'])
                    h['pv_kw'].append(self.building.energy['pv_kw'])
                    h['load_kw'].append(self.building.energy['load_kw'])
                    h['grid_kw'].append(self.building.energy['grid_kw'])
                    h['batt_soc'].append(self.building.energy.get('batt_soc', 0))
                    s = self.building.summary()
                    h['avg_temp'].append(s['avg_temp'])
                    h['max_co2'].append(s['max_co2'])
                    h['deliveries'].append(self.fleet.get('kpi', {}).get('deliveries_today', 0))
                    h['ghi'].append(self.snap['ghi_wm2'])
                    for k in h:
                        del h[k][:-288]
                    self.api.publish_history(h)
                # publish to the dashboard ~3x per wall-clock second, HUD twice per sim second
                now_w = time.time()
                if now_w - last_pub > 0.3:
                    last_pub = now_w
                    state = self.build_state(loc)
                    self.api.publish(state)
                    if t - last_hud > 0.5:
                        last_hud = t
                        self.hud.update(state, self.url)
                if self.args.test_seconds and t >= self.args.test_seconds:
                    self.finish(t, time.time() - t_wall0)
                    break
            except Exception:
                traceback.print_exc()
                time.sleep(0.01)
        self.api.stop()
        if self.mqtt:
            self.mqtt.stop()

    def finish(self, t, wall):
        state = self.build_state(self.now())
        report = dict(sim_seconds=round(t, 1), wall_seconds=round(wall, 1), realtime_factor=round(t / max(wall, 1e-6), 3),
                      clock=state['clock'], kpi=state['kpi'], robots=state['robots'], elevators=state['elevators'],
                      tasks=state['tasks'], energy=state['energy'], today=state['today'], building=state['building'],
                      weather=state['weather'], alarm=state['alarm'], events=self.events[-80:])
        out = os.path.join(ROOT, 'data', 'test_report.json')
        with open(out, 'w', encoding='utf-8') as fh:
            json.dump(report, fh, indent=1, default=str)
        print('TEST REPORT written to %s (sim %.0f s in %.0f s wall, x%.2f)' % (out, t, wall, t / max(wall, 1e-6)),
              flush=True)
        self.api.stop()
        self.sup.simulationQuit(0)


def main():
    from aliatwin.profiling import run_profiled
    sup = Supervisor()
    try:
        run_profiled('twin_core', Twin(sup).run)
    except Exception:
        traceback.print_exc()
        sys.stdout.flush()
        if os.environ.get('ALIA_TEST_SECONDS'):
            # a headless test run must end when the twin cannot start, not hang until it is killed
            sup.simulationQuit(1)
            sup.step(int(sup.getBasicTimeStep()))
        raise


if __name__ == '__main__':
    main()
