"""life: the supervisor that brings the ALIA campus to life.

* animates the 22 Pedestrian PROTOs (HUMAN_01..12 residents, HUMAN_S01..07 staff, HUMAN_V01..03
  visitors) from this one controller through their 13 hidden joint fields (alialife.humans), with
  daily routines by role driven by the campus clock of twin_core's 1 Hz ``env`` broadcast;
* people walk on their own keep-right lanes of the walking graph (walkgraph.py), change floors by
  the stair cores, never ride the robots' elevators, and keep out of the robots' way (steer(),
  16 Hz): they step aside and wait for a robot coming at them, walk round a robot standing on their
  path where there is room, and in a narrow passage (door, spur) they wait ~1.5 m before a robot
  that stands or comes at them, re-plan round it after 6 s and only squeeze past after 30 s;
* people keep apart from each other: they follow a slower walker at ~0.9 m (fast walkers overtake
  on the left where there is room), step to their right for people coming at them, walk round
  people standing still; walking speeds vary by +-8 % and groups (evacuation, all clear, visitors)
  set off with random 0-4 s delays; standing spots and seats are reserved;
* nobody sits or stands within 0.9 m of the robots' driving band (walkgraph.robot_clearance): seats
  that close to it are left out, the assembly grid lies east of the path;
* animals (sheep in the pasture, shelter in rain and at night; the dog with the caretaker) and road
  vehicles (Hauptstrasse traffic, the bus at the bus stop, the parcel van on demand), outdoor.py;
  vehicles brake for robots and people in their lane;
* incidents from the twin (``cmd`` to life on channel 3): ``alarm`` (evacuation to the assembly
  point with ``life_event evacuation`` counts every second), ``all_clear``, ``fall``, ``nurse_to``
  (``nurse_arrived``, 15 s later ``helped_up``), ``van`` (``van_arrived``), ``visitors`` (they get
  off the bus when it is at the stop), ``night_wander``;
* publishes ``people`` at 1 Hz on channel 3 (people, sheep, sheep_sheltered, ...).

Performance: every Webots field write costs ~25-60 us, so the writes are budgeted: change
thresholds (seated / lying / idle people are nearly free), level of detail by the distance to the
Viewpoint (joints every step < 14 m, every 2nd < 32 m, every 4th < 65 m, every 8th < 110 m, frozen
beyond), slow motions (sitting, idling) at a third of the rate, and a hard cap per step.  Statistics:
data/logs/life_<ALIA_PORT>.log every 10 s (ms per step, writes per step, activities) and
data/logs/life_stats_<ALIA_PORT>.json every 60 s and at the end (plain life.log / life_stats.json
without ALIA_PORT).

Environment: ALIA_LIFE_OFF=1 disables everything (baseline for the real-time factor);
ALIA_LIFE_JOINTS=0 test hook: root writes only (no joint writes), to measure their cost;
ALIA_START / ALIA_SCALE (same as twin_core) seed the clock until the first env message;
ALIA_LIFE_SHOTS=<json> test hook: camera shots taken by life (see update_shots).
"""

import json
import math
import os
import random
import sys
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))
sys.path.insert(0, HERE)

from controller import Supervisor  # noqa: E402
from aliatwin import campus as campus_mod, protocol  # noqa: E402
from alialife import humans as H  # noqa: E402
import actions as A  # noqa: E402
import outdoor as OD  # noqa: E402
import people as PE  # noqa: E402
import places as PL  # noqa: E402
import routines as RT  # noqa: E402
import walkgraph as WG  # noqa: E402

LOG_DIR = os.path.join(ROOT, 'data', 'logs')
ROBOT_DEFS = ['ALIA_01', 'ALIA_02', 'ALIA_03', 'ALIA_04', 'ALIA_05', 'ALIA_06', 'ALIA_R1']
WRITE_CAP = 240            # people field writes per step (animals + vehicles come on top, ~10-30)
LOD = (14.0, 32.0, 65.0, 110.0)   # m from the Viewpoint: joints every step / 2nd / 4th / 8th / frozen
SLOW_ACTIONS = ('Sit', 'Idle', 'LieStill', 'Hold', 'Hidden')
BAD_WEATHER = ('drizzle', 'rain', 'thunderstorm', 'snow')
# steering (m, s)
ROBOT_PASS_CLEAR = 0.75    # person path to robot centre when walking past it (robot r 0.28 + lidar margin + body)
ROBOT_STOP_GAP = 1.5       # wait this far (along the walk) before a robot in a narrow passage
REROUTE_AFTER = 6.0        # waiting for a robot in a narrow passage: then look for another way
SQUEEZE_AFTER = 30.0       # ... and only after this long squeeze past it (no other way, robot stuck)
FOLLOW_GAP = 0.95          # gap kept to a slower walker ahead
PASS_PERSON = 0.7          # lateral clearance when walking past a person standing still
GROUP_DELAY = 4.0          # group departures start within 0..GROUP_DELAY s
ASSEMBLY_COLS = 6
ASSEMBLY_DX, ASSEMBLY_DY = 1.1, 1.2
VIEW_HALF_MAX = 1.2        # rad: people further off the camera axis (and > VIEW_NEAR m away) get no joint writes
VIEW_NEAR = 5.0


class Robot:
    __slots__ = ('name', 'node', 'x', 'y', 'z', 'yaw', 'v', 'still_since', 'ok')

    def __init__(self, name, node):
        self.name, self.node = name, node
        self.x = self.y = self.z = self.yaw = self.v = 0.0
        self.still_since = 0.0
        self.ok = False


class Life:
    def __init__(self):
        self.sup = Supervisor()
        self.ts = int(self.sup.getBasicTimeStep())
        self.dt = self.ts / 1000.0
        self.t = 0.0
        self.k = 0
        os.makedirs(LOG_DIR, exist_ok=True)
        # one log per twin port: several simulations may run on the same machine
        port = os.environ.get('ALIA_PORT', '').strip()
        self.tag = ('_' + ''.join(ch for ch in port if ch.isalnum())) if port else ''
        self.log_path = os.path.join(LOG_DIR, 'life%s.log' % self.tag)
        with open(self.log_path, 'w', encoding='utf-8') as fh:
            fh.write('life controller log %s\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
        self.disabled = os.environ.get('ALIA_LIFE_OFF', '') == '1'
        self.receiver = self.sup.getDevice('receiver')
        self.receiver.enable(self.ts)
        self.emitter = self.sup.getDevice('emitter')
        self.err_count = {}
        if self.disabled:
            self.log('ALIA_LIFE_OFF=1: life is disabled (baseline run)')
            self.win = dict(ms=0.0, ms_max=0.0, w=0, w_max=0, n=0, walking=0)
            return
        t0 = time.perf_counter()
        self.joints_on = os.environ.get('ALIA_LIFE_JOINTS', '1') != '0'
        self.campus = campus_mod.load()
        self.wg = WG.WalkGraph(self.campus)
        self.places = PL.Places(self.campus, has_node=lambda d: self.sup.getFromDef(d) is not None,
                                lane_clear=self.wg.robot_clearance)
        if self.places.dropped:
            self.log('seats left out (closer than %.1f m to the robots\' band): %s' % (PL.MIN_LANE_CLEAR,
                                                                                    self.places.dropped))
        self.taken = {}
        # clock and environment (seeded from the same variables as twin_core until the first env)
        start = os.environ.get('ALIA_START', '2026-06-21T06:30')
        try:
            hh, mm = start.split('T')[1].split(':')[:2]
            self.minute0 = int(hh) * 60 + int(mm)
        except (IndexError, ValueError):
            self.minute0 = 6 * 60 + 30
        try:
            self.scale = float(os.environ.get('ALIA_SCALE', '30'))
        except ValueError:
            self.scale = 30.0
        self.env_minute = float(self.minute0)
        self.env_t = 0.0
        self.minute = float(self.minute0)
        self.day_index = 0
        self.got_env = False
        self.weather = dict(condition='clear', precip_mm_h=0.0, temp_c=18.0, wind_ms=2.0)
        self.daylight = 6 * 60 <= self.minute0 <= 21 * 60
        self.alarm = None
        # nodes
        self.crowd = H.Crowd(self.sup, joint_every=1, joint_eps=0.002, pos_eps=0.0005, fast=True)
        self.people = {}
        self.plist = []
        for i, spec in enumerate(self.campus.humans):
            node = self.sup.getFromDef(spec['def_name'])
            if node is None:
                self.log('no node %s' % spec['def_name'])
                continue
            try:
                h = self.crowd.add(spec['def_name'])
            except Exception as e:
                self.log('cannot animate %s: %r' % (spec['def_name'], e))
                continue
            p = PE.Person(self, spec, h, len(self.plist))
            prop = self.sup.getFromDef('ROLLATOR_%s' % spec['id'])
            if prop is not None:
                h.prop = H.Prop(prop, forward=0.28)
            p.written_hidden = False
            self.people[p.id] = p
            self.plist.append(p)
        self.robots = []
        for d in ROBOT_DEFS:
            n = self.sup.getFromDef(d)
            if n is not None:
                try:
                    n.enablePoseTracking(self.ts)
                except Exception:
                    pass
                self.robots.append(Robot(d, n))
        self.vp_pos = None
        self.vp_ori = None
        self.view_cos = math.cos(VIEW_HALF_MAX)
        vp = self.sup.getFromDef('VIEWPOINT')
        if vp is not None:
            self.vp_pos = vp.getField('position')
            self.vp_ori = vp.getField('orientation')
            try:
                self.vp_pos.enableSFTracking(self.ts)
                self.vp_ori.enableSFTracking(self.ts)
            except Exception:
                pass
            try:
                fov = vp.getField('fieldOfView').getSFFloat()
                # half the diagonal of a 16:9 view plus a margin for the body and quick camera turns
                self.view_cos = math.cos(min(VIEW_HALF_MAX, math.atan(math.tan(0.5 * fov) * 1.15) + 0.45))
            except Exception:
                pass
        # test hook: ALIA_LIFE_SHOTS=<json file> [{"t": s, "name": n, "eye": [..], "target": [..]} |
        #                                        {"t": s, "name": n, "follow": "H02", "dist": 4, "height": 2}]
        #   or event-triggered {"on": "nurse_arrived", "delay": 2, "name": n, "follow": "$human"}
        self.shots = []
        self.event_shots = []
        self.shot_pending = None
        sp = os.environ.get('ALIA_LIFE_SHOTS')
        if sp and os.path.exists(sp):
            try:
                with open(sp, encoding='utf-8-sig') as fh:
                    allshots = json.load(fh)
                self.event_shots = [s for s in allshots if 'on' in s]
                self.shots = sorted([s for s in allshots if 'on' not in s], key=lambda s: s['t'])
            except (OSError, ValueError, KeyError) as e:
                self.log('shots file: %r' % e)
        self.routines = RT.Routines(self)
        self.animals = OD.Animals(self.sup, self.campus, log=self.log)
        self.traffic = OD.Traffic(self.sup, self.campus, log=self.log)
        ap = self.campus.outdoor.get('assembly_point', dict(x=-6.0, y=-82.0))
        self.assembly = (ap['x'], ap['y'])
        self.assembly_spots = self.assembly_grid(len(self.plist))
        self.evac = None
        self.falls = {}
        self.visit = None
        self.wander = None
        self.kitchen_slots = [self.campus.nav.nodes[n] for n in self.campus.pois.get('kitchen_slots', [])
                              if n in self.campus.nav.nodes]
        ent = self.campus.nav.nodes.get('F0:ENTRANCE:OUT')
        self.entrance_dog = (ent['x'] - 2.5, ent['y'] - 1.0) if ent else None
        self.rng = random.Random(23)
        # statistics
        self.stats = dict(steps=0, ms=[], writes=[], people_writes=[], walking=[])
        self.win = dict(ms=0.0, ms_max=0.0, w=0, w_max=0, n=0, walking=0)
        self.last_pub = -1.0
        self.last_evac_pub = -1.0
        self.last_stats_file = 0.0
        self.started = False
        self.log('life ready: %d people, %d robots, graph %d nodes, %d seats, %d beds, %d sheep, %d goats, '
                 '%d vehicles (%.0f ms)' % (len(self.plist), len(self.robots), len(self.wg.nodes),
                                           len(self.places.seats), len(self.places.beds), len(self.animals.sheep),
                                           len(self.animals.goats), len(self.traffic.vehicles),
                                           (time.perf_counter() - t0) * 1000))

    # ------------------------------------------------------------------ utilities
    def log(self, msg):
        line = '%8.2f %s' % (self.t, msg)
        try:
            with open(self.log_path, 'a', encoding='utf-8') as fh:
                fh.write(line + '\n')
        except OSError:
            pass

    def error(self, where, exc):
        n = self.err_count.get(where, 0) + 1
        self.err_count[where] = n
        if n <= 5 or n % 200 == 0:
            self.log('ERROR in %s (#%d): %r\n%s' % (where, n, exc, traceback.format_exc()))
            if n <= 2:
                print('life: error in %s: %r' % (where, exc), flush=True)

    def send(self, msg):
        msg.setdefault('from', 'life')
        try:
            protocol.send(self.emitter, msg)
        except Exception as e:
            self.error('send', e)

    def event(self, kind, text=None, **kw):
        msg = dict(t='life_event', event=kind, **kw)
        if text:
            msg['text'] = text
            self.log('EVENT %s: %s' % (kind, text))
        self.send(msg)
        for s in list(getattr(self, 'event_shots', [])):
            if s.get('on') == kind:
                ns = dict(s)
                ns['t'] = self.t + s.get('delay', 2.0)
                if str(ns.get('follow', '')).startswith('$'):
                    ns['follow'] = kw.get(ns['follow'][1:])
                self.shots.append(ns)
                self.shots.sort(key=lambda q: q['t'])
                self.event_shots.remove(s)

    def where(self, p, rid):
        """Human-readable place of a person: room label, 'outside' or 'the corridor'."""
        if rid:
            return self.room_label(rid)
        f = p.floor()
        if f == 0 and self.campus.zone_at(p.h.x, p.h.y, 0) == 'outdoor':
            return 'outside'
        if f is not None and self.campus.zone_at(p.h.x, p.h.y, f) == 'hub':
            return 'the Marktplatz' if f == 0 else 'the gallery'
        return 'the corridor'

    def room_label(self, rid):
        if not rid:
            return 'the corridor'
        parts = rid.split('-')
        if parts[0].startswith('W') and len(parts) >= 3:
            return '%s.%s.%s' % (parts[0][1:], parts[1], parts[2])
        r = self.campus.rooms.get(rid)
        return r['name_en'] if r else rid

    # ------------------------------------------------------------------ seats and spots
    def seat_free(self, seat, p):
        who = self.taken.get(seat.id)
        return who is None or who == p.id

    def reserve(self, seat, p):
        if not self.seat_free(seat, p):
            return False
        self.taken[seat.id] = p.id
        return True

    def release(self, seat, p):
        if self.taken.get(seat.id) == p.id:
            del self.taken[seat.id]

    def spot_taken(self, x, y, f, p, r=0.9):
        """True when another person stands (or is about to stand) within r m of (x, y) on floor f:
        their reserved spot (Person.spot), or where they stand still now; people lying on the floor
        need more room."""
        for q in self.plist:
            if q is p or q.hidden():
                continue
            s = q.spot
            if s is not None and s[2] == f and math.hypot(s[0] - x, s[1] - y) < r:
                return True
            if q.floor() != f or q.walking():
                continue
            post = q.posture()
            if post in ('sit', 'bed'):
                lim = 0.7
            elif post == 'floor':
                lim = r + 0.8
            else:
                lim = r
            if math.hypot(q.h.x - x, q.h.y - y) < lim:
                return True
        return False

    def room_spot(self, rid, p, mode):
        """A free standing spot in a room for `mode` 'read' (at a table, facing it), 'view' (at the outer
        windows, facing out) or 'gym' (by the equipment): (x, y, yaw) or None."""
        room = self.campus.rooms.get(rid)
        spots = self.places.stand_spots(rid) if room else []
        if not spots:
            return None
        f = room['floor']
        obs = PL.room_obstacles(room)
        tables = [o for o in obs if o[0] == 'circle']

        def score(s):
            x, y, wc, oc = s
            if mode == 'read':
                v = -abs(oc - 0.6) * 3.0 if tables else -abs(wc - 1.2)
            elif mode == 'view':
                v = 0.6 * math.hypot(x, y) - max(0.0, wc - 1.2)
            else:
                v = -abs(oc - 1.0) - 0.3 * max(0.0, 1.0 - wc)
            return v + p.rng.uniform(0.0, 0.25)

        r = 1.2 if mode == 'gym' else 0.95
        for s in sorted(spots, key=score, reverse=True):
            if self.spot_taken(s[0], s[1], f, p, r):
                continue
            x, y = s[0], s[1]
            if mode == 'read' and tables:
                tb = min(tables, key=lambda o: math.hypot(o[1] - x, o[2] - y))
                yaw = math.atan2(tb[2] - y, tb[1] - x)
            elif mode == 'view':
                yaw = math.atan2(y, x)
            else:
                yaw = math.atan2(room['centroid'][1] - y, room['centroid'][0] - x) + p.rng.uniform(-0.6, 0.6)
            return x, y, yaw
        return None

    def claim_spot(self, kind, p, room, centre=None, along=None):
        """A free spot at the pasture fence (one of five, 1.1 m apart along it)."""
        if kind == 'fence' and centre is not None:
            ks = sorted(range(-2, 3), key=lambda k: (abs(k - ((p.index % 5) - 2)), k))
            for k in ks:
                x, y = centre[0] + 1.1 * k * math.cos(along), centre[1] + 1.1 * k * math.sin(along)
                if not self.spot_taken(x, y, 0, p, 0.95) and self.wg.robot_clearance(x, y, 0) >= PL.MIN_LANE_CLEAR:
                    return x, y
            return centre[0] + 3.3 * math.cos(along), centre[1] + 3.3 * math.sin(along)
        return centre if centre else (0.0, 0.0)

    def assembly_grid(self, n):
        """Standing spots at the assembly point: rows of ASSEMBLY_COLS facing the building, the whole block
        >= 1.9 m from the robots' band (the rover's entrance path runs just west of the point)."""
        ax, ay = self.assembly
        cols = ASSEMBLY_COLS
        out = []
        # shift the block east (away from the path) until every spot is clear of the robots' band
        for shift in [0.25 * k for k in range(0, 41)]:
            out = []
            ok = True
            for i in range(max(n, 1)):
                r, c = divmod(i, cols)
                x = ax + shift + (c - (cols - 1) / 2.0) * ASSEMBLY_DX
                y = ay + 1.2 - r * ASSEMBLY_DY
                if self.wg.robot_clearance(x, y, 0) < 1.9:
                    ok = False
                    break
                out.append((x, y))
            if ok:
                break
        return out

    def appear_point(self, p):
        """(x, y, floor) where the person enters the site (or the building part they belong to)."""
        if p.data.get('appear'):
            return p.data['appear']
        wg = self.wg
        if p.role in ('visitor', 'reception') and 'bus' in wg.special:
            n = wg.nodes[wg.special['bus']]
            return (n['x'], n['y'], 0)
        if p.role in ('caretaker', 'cook') and 'parking' in wg.special:
            # staff with a car: they come and go by the parking (the kitchen has no outside door)
            n = wg.nodes[wg.special['parking']]
            return (n['x'], n['y'], 0)
        room = self.campus.rooms.get(p.home) if p.home else None
        if room is not None:
            bed = self.places.bed_of(p.home)
            if bed is not None:
                x, y = bed.approach(bed.side)
                return (x, y, room['floor'])
            c = room['centroid']
            return (c[0], c[1], room['floor'])
        s = p.spec['start']
        return (s['x'], s['y'], p.spec.get('floor', 0))

    def offsite_xy(self, p):
        x, y, f = self.appear_point(p)
        return (x, y)

    # ------------------------------------------------------------------ environment
    def weather_ok_outside(self):
        w = self.weather
        return (self.daylight and w.get('temp_c', 15.0) > 12.0 and w.get('precip_mm_h', 0.0) < 0.05
                and w.get('condition') not in BAD_WEATHER + ('fog',) and w.get('wind_ms', 0.0) < 11.0)

    def raining(self):
        w = self.weather
        return w.get('precip_mm_h', 0.0) >= 0.05 or w.get('condition') in BAD_WEATHER

    def on_env(self, m):
        hour = m.get('hour')
        if not isinstance(hour, (int, float)):
            return
        minute = float(hour) * 60.0
        scale = float(m.get('scale') or self.scale or 30.0)
        jump = False
        if self.got_env:
            expected = self.env_minute + (self.t - self.env_t) * self.scale / 60.0
            diff = (minute - expected + 720.0) % 1440.0 - 720.0
            if abs(diff) > max(20.0, 3.0 * self.scale / 60.0):
                jump = True
            if minute < self.env_minute - 600.0:
                self.day_index += 1
        else:
            diff = (minute - self.minute + 720.0) % 1440.0 - 720.0
            jump = abs(diff) > 15.0
        self.env_minute, self.env_t, self.scale = minute, self.t, scale
        self.minute = minute
        self.got_env = True
        w = m.get('weather')
        if isinstance(w, dict):
            self.weather = w
        self.daylight = bool(m.get('day', True))
        alarm = m.get('alarm')
        self.alarm = alarm if isinstance(alarm, dict) else None
        if self.alarm and self.alarm.get('kind') == 'fire' and self.evac is None:
            self.start_evacuation(self.alarm)
        if jump:
            self.log('clock jump to %02d:%02d - placing everybody' % (int(minute // 60), int(minute % 60)))
            self.snap_all()

    def clock_minute(self):
        return (self.env_minute + (self.t - self.env_t) * self.scale / 60.0) % 1440.0

    # ------------------------------------------------------------------ radio
    def read_radio(self):
        for m in protocol.drain(self.receiver):
            if m.get('from') == 'life':
                continue
            t = m.get('t')
            try:
                if t == 'env':
                    self.on_env(m)
                elif t == 'cmd' and m.get('to') == 'life':
                    self.on_cmd(m)
            except Exception as e:
                self.error('message %s' % t, e)

    def on_cmd(self, m):
        c = m.get('cmd')
        self.log('cmd %s' % json.dumps(m, ensure_ascii=False))
        if c == 'alarm':
            self.start_evacuation(m)
        elif c == 'all_clear':
            self.all_clear()
        elif c == 'fall':
            self.cmd_fall(m.get('human'))
        elif c == 'nurse_to':
            self.cmd_nurse_to(m.get('human'))
        elif c == 'van':
            if m.get('action', 'arrive') == 'arrive':
                if self.traffic.van_arrive(self.t):
                    self.event('van_coming', 'Parcel van turns into Hauptstrasse')
        elif c == 'visitors':
            self.start_visit()
        elif c == 'night_wander':
            self.night_wander()

    # ------------------------------------------------------------------ placing
    def snap_all(self):
        routine = [p for p in self.plist if p.mode == 'routine']
        for p in routine:
            p.release_seat()
            p.task = None
            p.task_key = None
            p.spot = None
            p.data.pop('care_of', None)
        for p in routine:
            try:
                self.minute = self.clock_minute()
                if not self.routines.tick(p, snap=True):
                    self.log('snap: no task for %s' % p.id)
            except Exception as e:
                self.error('snap', e)

    # ------------------------------------------------------------------ robots and yielding
    def update_robots(self):
        for r in self.robots:
            try:
                P = r.node.getPose()
            except Exception:
                r.ok = False
                continue
            x, y, z = P[3], P[7], P[11]
            if r.ok:
                v = math.hypot(x - r.x, y - r.y) / self.dt
                r.v = 0.7 * r.v + 0.3 * v
            r.x, r.y, r.z = x, y, z
            r.yaw = math.atan2(P[4], P[0])
            if r.v > 0.05:
                r.still_since = self.t
            r.ok = True

    def stat(self, key, n=1):
        self.stats[key] = self.stats.get(key, 0) + n

    def steer(self):
        """Every 2nd step: speed factor and sideways offset of every walking person (PWalk reads
        Person.speed_mod / side_off).  Robots first, then people lying on the floor, then the others.

        robot on the walk ahead   walk past it at the side (>= ROBOT_PASS_CLEAR) where the passage
                                  allows it; else (narrow) follow it when it drives away, otherwise
                                  wait ROBOT_STOP_GAP before it, re-plan round it after REROUTE_AFTER s,
                                  squeeze past only after SQUEEZE_AFTER s
        robot coming at me        (I am in its path) step aside and wait at the side where there is
                                  room, else keep walking (it follows)
        walker ahead, same way    keep FOLLOW_GAP; a faster walker overtakes on the left when there is
                                  room
        walker coming at me       both step away from the side the other one is on (right by default)
        person standing still     walk round at PASS_PERSON where there is room, else wait (5 s, then
                                  pass)
        """
        t = self.t
        robots = [r for r in self.robots if r.ok]
        vis = []
        for q in self.plist:
            if q.hidden():
                continue
            qa = q.h.action
            qw = isinstance(qa, A.PWalk) and hasattr(qa, 'path')
            # the walking direction (the body turns a little later at corners)
            qyaw = qa.path.heading(qa.s, 0.2) if qw else q.h.yaw
            vis.append((q, q.h.x, q.h.y, q.h.ground_z, qw, qyaw, getattr(qa, 'v', 0.0) if qw else 0.0,
                        q.posture()))
        for p in self.plist:
            a = p.h.action
            if not isinstance(a, A.PWalk) or not hasattr(a, 'path'):
                if p.yield_robot is not None or p.speed_mod != 1.0 or p.side_off:
                    p.yield_robot = None
                    p.side_off = 0.0
                    p.speed_mod = 1.0
                p.wait = None
                p.follow_since = None
                continue
            try:
                self._steer_one(p, a, t, robots, vis)
            except Exception as e:
                self.error('steer %s' % p.id, e)

    def _steer_one(self, p, a, t, robots, vis):
        h = p.h
        hd = a.path.heading(a.s, 0.2)
        hx, hy = math.cos(hd), math.sin(hd)
        f = p.floor()
        remaining = a.remaining()
        v_nom = max(0.1, a.speed)
        lim = 1.0
        side = None                 # wanted sideways offset (m, + = right of the walked line)
        side_prio = 0
        why = None
        waiting_for = None
        # ---------------------------------------------------------------- robots
        for r in robots:
            if abs(r.z - h.ground_z) > 1.3 or p.ignore.get(r.name, 0.0) > t:
                continue
            dx, dy = h.x - r.x, h.y - r.y
            if dx * dx + dy * dy > 25.0:
                continue
            blk = a.path_block(r.x, r.y, ROBOT_PASS_CLEAR, 3.5) if remaining > 0.3 else None
            if blk is not None:
                d_al, lat, seg = blk
                L = a.path
                i = min(seg, len(L.pts) - 2)
                sx_, sy_ = L.pts[i + 1][0] - L.pts[i][0], L.pts[i + 1][1] - L.pts[i][1]
                sl = math.hypot(sx_, sy_) or 1.0
                v_al = r.v * (math.cos(r.yaw) * sx_ + math.sin(r.yaw) * sy_) / sl
                lo, hi = a.side_range_at(seg)
                # pass on the side that needs the smaller swerve, else on the other side if there is room
                cands = sorted((lat - ROBOT_PASS_CLEAR, lat + ROBOT_PASS_CLEAR), key=lambda s: abs(s - a.extra))
                tgt = next((s for s in cands if lo - 1e-6 <= s <= hi + 1e-6), None)
                room = tgt is not None
                if room:
                    # walk past it at the side; slower when it comes at us
                    if side_prio < 3:
                        side, side_prio = tgt, 3
                    lim = min(lim, 0.45 if v_al < -0.1 else 0.7)
                    why = why or 'robot_pass'
                elif v_al > 0.15:
                    # narrow, robot driving away along our way: follow it at a distance
                    lim = min(lim, max(0.0, min(1.0, (d_al - 1.2) / 0.8)) * min(1.0, v_al / v_nom + 0.3))
                    why = why or 'robot_follow'
                else:
                    # narrow, robot standing or coming at us: wait before the passage
                    if d_al < ROBOT_STOP_GAP + 0.1:
                        lim = 0.0
                        waiting_for = r
                        # standing in front of it (it may wait for us): step out of its way where we can
                        fx, fy = math.cos(r.yaw), math.sin(r.yaw)
                        ahead_r = dx * fx + dy * fy
                        if -0.3 < ahead_r < 4.0 and abs(-dx * fy + dy * fx) < 0.9:
                            lo_c, hi_c = a.side_range()
                            rel_right = (r.x - h.x) * hy - (r.y - h.y) * hx
                            s = lo_c if rel_right > 0 else hi_c
                            if abs(s) >= 0.3 and side_prio < 3:
                                side, side_prio = s, 3
                    else:
                        lim = min(lim, max(0.25, min(1.0, (d_al - ROBOT_STOP_GAP) / 1.0)))
                    why = 'robot_wait'
                continue
            # I am in the robot's way (it comes from behind or from the side)
            if r.v > 0.08:
                fx, fy = math.cos(r.yaw), math.sin(r.yaw)
                ahead_r = dx * fx + dy * fy
                lat_r = -dx * fy + dy * fx
                if -0.3 < ahead_r < 3.0 and abs(lat_r) < 0.8:
                    lo, hi = a.side_range()
                    rel_right = (r.x - h.x) * hy - (r.y - h.y) * hx
                    s = lo if rel_right > 0 else hi
                    if abs(s) >= 0.3:
                        if side_prio < 3:
                            side, side_prio = s, 3
                        if p.yield_robot != r.name:
                            p.yield_robot = r.name
                            p.yield_since = t
                            self.stat('yields')
                        if t - p.yield_since > 8.0:
                            p.ignore[r.name] = t + 10.0      # it is not coming after all
                        lim = min(lim, 0.0 if ahead_r < 2.0 else 0.4)
                        why = why or 'robot_yield'
        # waiting for a robot in a narrow passage: re-plan round it, squeeze past only at the very end
        if waiting_for is not None:
            w = p.wait
            if w is None or w['robot'] != waiting_for.name:
                p.wait = w = dict(robot=waiting_for.name, t0=t, tried=False)
                self.stat('robot_waits')
            w.pop('t_clear', None)
            el = t - w['t0']
            if el > REROUTE_AFTER and not w['tried']:
                w['tried'] = True
                if p.replan([(waiting_for.x, waiting_for.y, f, 1.0)]):
                    self.stat('reroutes')
                    self.log('%s re-plans round %s standing at (%.1f, %.1f)' % (p.id, waiting_for.name,
                                                                                waiting_for.x, waiting_for.y))
                    p.speed_mod, p.side_off = 1.0, 0.0
                    return
            if el > SQUEEZE_AFTER:
                p.ignore[waiting_for.name] = t + 20.0
                # the others waiting at the same robot would hold us in the jam: pass them as well
                for q, qx, qy, qz, qw, qyaw, qv, qpost in vis:
                    if q is not p and abs(qz - h.ground_z) < 1.0 and \
                            math.hypot(qx - waiting_for.x, qy - waiting_for.y) < 2.0:
                        p.ignore[q.id] = t + 12.0
                p.wait = None
                self.stat('squeezed')
                self.log('%s squeezes past %s after %.0f s (no other way)' % (p.id, waiting_for.name, el))
        elif p.wait is not None and t - p.wait.get('t_clear', t) > 1.5:
            p.wait = None
        elif p.wait is not None:
            p.wait.setdefault('t_clear', t)
        # ---------------------------------------------------------------- people
        lo, hi = a.side_range()
        following = False
        for q, qx, qy, qz, qw, qyaw, qv, qpost in vis:
            if q is p or abs(qz - h.ground_z) > 1.0:
                continue
            dx, dy = qx - h.x, qy - h.y
            if dx > 2.7 or dx < -2.7 or dy > 2.7 or dy < -2.7:
                continue
            ahead = dx * hx + dy * hy
            if ahead < -0.6 or ahead > 2.5:
                continue
            lat = dx * hy - dy * hx                    # + = right of me
            lying = qpost == 'floor'
            band = 1.2 if lying else 0.75
            if abs(lat) > band or p.ignore.get(q.id, 0.0) > t:
                continue
            if qpost in ('sit', 'bed') or (lying and p.mode == 'helping'):
                continue
            lat_path = lat + a.extra                   # relative to the walked line
            cosd = math.cos(qyaw - hd)
            # a walker that has stopped (waiting for a robot, for someone) is an obstacle like a person
            # standing - unless they go our way: then we queue behind them
            if qw and qv < 0.12 and cosd <= 0.4:
                qw = False
            if qw:
                if cosd > 0.4:
                    if ahead <= 0.05:
                        if ahead > -0.4 and abs(lat) < 0.45 and p.index > q.index:
                            # side by side in step (merging paths): the higher index drops back
                            lim = min(lim, 0.3)
                            why = why or 'drop_back'
                        continue
                    # same way: follow, or overtake on the left when faster and there is room
                    v_q = max(0.0, qv * cosd)
                    tgt = lat_path - 0.7
                    if p.speed > 1.2 * q.speed and tgt >= lo and remaining > 4.0 and \
                            p.follow_since is not None and t - p.follow_since > 1.5:
                        if side_prio < 1:
                            side, side_prio = tgt, 1
                        if abs(lat) < 0.55 and ahead < 1.6:
                            # not beside them yet: keep the gap while moving out
                            if ahead < FOLLOW_GAP:
                                v_lim = v_q * max(0.0, (ahead - 0.55) / (FOLLOW_GAP - 0.55))
                            else:
                                v_lim = v_q + 0.8 * (ahead - FOLLOW_GAP)
                            lim = min(lim, max(0.0, min(1.0, v_lim / v_nom)))
                        following = True
                        why = why or 'overtake'
                    elif ahead < 1.6:
                        if ahead < FOLLOW_GAP:
                            v_lim = v_q * max(0.0, (ahead - 0.55) / (FOLLOW_GAP - 0.55))
                        else:
                            v_lim = v_q + 0.8 * (ahead - FOLLOW_GAP)
                        lim = min(lim, max(0.0, min(1.0, v_lim / v_nom)))
                        following = True
                        why = why or 'follow'
                elif cosd < -0.4:
                    # coming at me: both step away from the side the other one is on (right by default)
                    if abs(lat) < 0.7 and remaining > 1.0:
                        s = -0.4 if lat > 0.05 else 0.4
                        s = max(lo, min(hi, s))
                        if abs(s) >= 0.25:
                            if side_prio < 2:
                                side, side_prio = s, 2
                            if ahead > 0.3:
                                lim = min(lim, 0.8)
                        elif 0.3 < ahead < 1.4 and p.index > q.index:
                            lim = min(lim, 0.0)               # no room: the one with the higher index waits
                        why = why or 'meet'
                elif 0.05 < ahead < 1.4 and lat > 0.0:
                    # crossing: give way to the one coming from the right
                    lim = min(lim, 0.0 if ahead < 0.9 else 0.35)
                    why = why or 'cross'
            elif remaining > 1.6:
                # standing still (or lying) on my way: walk round, else wait a moment
                clear = 1.1 if lying else PASS_PERSON
                tgt = lat_path - clear if lat_path > 0 else lat_path + clear
                if lo - 1e-6 <= tgt <= hi + 1e-6:
                    if side_prio < 2:
                        side, side_prio = tgt, 2
                    if ahead > 0.3:
                        lim = min(lim, 0.8)
                    why = why or 'round'
                elif 0.3 < ahead < 1.0:
                    lim = 0.0
                    key = 'wait_' + q.id
                    w = p.data.get(key)
                    if w is None or t - w[1] > 1.0:
                        w = p.data[key] = [t, t]
                    w[1] = t
                    # somebody standing in a narrow way: give them a moment (a stopped walker longer)
                    if t - w[0] > (12.0 if isinstance(q.h.action, A.PWalk) else 5.0):
                        p.ignore[q.id] = t + 12.0
                        p.data.pop(key, None)
                        self.stat('passed_through_person')
                    why = why or 'wait_person'
                elif ahead >= 1.0:
                    lim = min(lim, max(0.2, (ahead - 0.9) / 0.6))
        if following:
            if p.follow_since is None:
                p.follow_since = t
        else:
            p.follow_since = None
        # ---------------------------------------------------------------- apply
        if side is None:
            # keep the last sideways offset a moment: the obstacle is beside or just behind us
            if p.side_off and p.clear_since is None:
                p.clear_since = t
            if p.side_off and t - p.clear_since <= 0.8:
                side = p.side_off
            else:
                side = 0.0
                p.clear_since = None
        else:
            p.clear_since = None
        p.speed_mod = lim
        p.side_off = side
        if lim >= 1.0 and not side:
            p.yield_robot = None
        if why != p.steer_why:
            p.steer_why = why
            if why:
                self.stat('steer_' + why)

    # ------------------------------------------------------------------ evacuation
    def start_evacuation(self, m):
        if self.evac is not None:
            return
        for p in self.plist:
            if p.hidden() and p.h.queue:
                p.hide()                           # about to arrive (staggered): stays away now
        onsite = [p for p in self.plist if not p.hidden()]
        spots = list(self.assembly_spots)
        if len(spots) < len(onsite):
            spots = self.assembly_spots = self.assembly_grid(len(onsite))
        self.cancel_visit()
        # who arrives first takes a spot at the back, so that nobody walks through a row of people
        # standing already: estimated arrival = walk / speed + reaction delay
        plan = []
        for p in onsite:
            sp = 1.3 if p.role == 'resident' else 1.15
            delay = 0.0 if p.walking() else self.rng.uniform(0.0, GROUP_DELAY)
            f = p.floor()
            r = self.wg.route((p.h.x, p.h.y, f if f is not None else 0, None), (spots[0][0], spots[0][1], 0, None))
            eta = (r.est_time(p.speed * sp) if r is not None else 1e3) + delay
            plan.append((eta, p, sp, delay))
        plan.sort(key=lambda q: q[0])
        order = sorted(range(len(onsite)), key=lambda i: (-(i // ASSEMBLY_COLS), -(i % ASSEMBLY_COLS)))
        front_y = max(s[1] for s in spots[:ASSEMBLY_COLS]) + 1.1
        n = 0
        for (eta, p, sp, delay), i in zip(plan, order):
            sx, sy = spots[i]
            p.mode = 'evac'
            p.task = None
            p.task_key = None
            p.release_seat()
            p.data['evac_spot'] = (sx, sy)
            self.falls.pop(p.id, None)
            # in at the front of the column, then straight back to the spot
            into = A.PWalk(p, WG.Leg([(sx, front_y, 0.0), (sx, sy, 0.0)], [0.0, 0.0], [0.6], ['free']),
                           p.speed * 0.8, p.gait, 'evacuating')
            finals = [PE.tag(into, 'evacuating'), PE.tag(A.PTurn(math.pi / 2, p.gait), 'evacuating'),
                      PE.tag(H.Idle(), 'at the assembly point')]
            # people sitting or standing react after a moment; people walking just turn round
            if not p.go(sx, front_y, 0, finals, walk_activity='evacuating', speed_factor=sp, stair_penalty=0.0,
                        delay=delay):
                # no route (should not happen): bring the person out anyway
                p.place_stand(sx, sy, 0, math.pi / 2)
                p.run([PE.tag(H.Idle(), 'at the assembly point')])
            p.spot = (sx, sy, 0)
            n += 1
        self.wander = None
        self.evac = dict(t0=self.t, total=n, last=-1, done_t=None)
        self.event('evacuation', 'Fire alarm: %d people leave the building for the assembly point' % n,
                   evacuated=0, total=n)
        self.last_evac_pub = self.t

    def evac_count(self):
        ax, ay = self.assembly
        k = 0
        for p in self.plist:
            if p.mode != 'evac':
                continue
            if p.floor() == 0 and math.hypot(p.h.x - ax, p.h.y - ay) < 10.0:
                k += 1
        return k

    def update_evacuation(self):
        ev = self.evac
        if ev is None or self.t - self.last_evac_pub < 1.0:
            return
        self.last_evac_pub = self.t
        n = self.evac_count()
        total = ev['total']
        text = None
        if n != ev['last']:
            if n >= total:
                el = self.t - ev['t0']
                text = 'Evacuation complete: all %d people at the assembly point after %d:%02d min' % (
                    total, int(el // 60), int(el % 60))
                ev['done_t'] = self.t
            elif n > 0 and (n - max(0, ev['last'])) >= 1 and (n % 3 == 0 or n == 1 or total - n <= 2):
                text = 'Evacuation: %d of %d people at the assembly point' % (n, total)
            ev['last'] = n
        self.event('evacuation', text, evacuated=n, total=total)

    def all_clear(self):
        if self.evac is None:
            return
        # they leave row by row, the front row (nearest to the way back) first, not all at once
        evacs = [p for p in self.plist if p.mode == 'evac']
        evacs.sort(key=lambda p: (-p.data.get('evac_spot', (0.0, 0.0))[1], p.data.get('evac_spot', (0.0, 0.0))[0]))
        for rank, p in enumerate(evacs):
            p.mode = 'routine'
            p.task = None
            p.task_key = None
            delay = 0.9 * rank + self.rng.uniform(0.0, 0.6)
            p.data['hold_until'] = self.t + delay
            if p.role == 'visitor':
                p.mode = 'visitor_leave'
                self.send_home(p, delay=delay)
        self.evac = None
        self.event('all_clear', 'All clear: everybody walks back inside')

    def send_home(self, p, delay=0.0):
        x, y, f = self.appear_point(p)
        p.go(x, y, f, [PE.tag(A.Hidden(x, y), 'away', 'hidden')], walk_activity='leaving', delay=delay)

    # ------------------------------------------------------------------ falls
    def cmd_fall(self, hid):
        p = self.people.get(hid)
        if p is None or p.hidden() or p.mode == 'evac':
            return
        if hid in self.falls:
            return
        p.mode = 'fallen'
        p.fall()
        f = p.floor()
        room = self.wg.room_of(p.h.x, p.h.y, f) if f is not None else None
        self.falls[hid] = dict(t=self.t, phase='down', nurse=None, room=room)
        self.event('fallen', '%s has fallen (%s)' % (p.name, self.where(p, room)), human=hid, room=room)

    def kneel_spot(self, p):
        (rx, ry), (hx, hy) = p.lying_root_and_head()
        tx, ty = rx + 0.25 * hx, ry + 0.25 * hy
        f = p.floor() or 0
        best = None
        for side in (1, -1):
            lx, ly = -hy * side, hx * side
            # 0.85 m beside the body: the kneeling nurse's knee clears the resident (0.62 m put it on them)
            sx, sy = tx + 0.85 * lx, ty + 0.85 * ly
            bad = self.wg.blocked((tx, ty), (sx, sy), f)
            score = (0 if bad else 1, -abs(sx) * 0)
            if best is None or score > best[0]:
                best = (score, (sx, sy))
        sx, sy = best[1]
        return sx, sy, f, math.atan2(ty - sy, tx - sx)

    def cmd_nurse_to(self, hid):
        p = self.people.get(hid)
        f = self.falls.get(hid)
        if p is None or f is None or f.get('nurse'):
            return
        sx, sy, sf, yaw = self.kneel_spot(p)
        best = None
        for n in self.plist:
            if n.role != 'nurse' or n.mode not in ('routine',) or n.hidden():
                continue
            nf = n.floor()
            if nf is None:
                continue
            r = self.wg.route((n.h.x, n.h.y, nf, None), (sx, sy, sf, None))
            if r is None:
                continue
            c = r.length() + 10.0 * r.n_jumps()
            if best is None or c < best[0]:
                best = (c, n)
        if best is None:
            self.log('nurse_to: no nurse available for %s' % hid)
            return
        n = best[1]
        n.mode = 'helping'
        n.task = None
        n.task_key = None
        finals = [PE.tag(A.PTurn(yaw, n.gait), 'hurrying to %s' % p.name),
                  PE.tag(A.Hold(A.KNEEL_CARE, None, clamp_floor=True, blend=0.9), 'helping %s' % p.name, 'kneel')]
        if not n.go(sx, sy, sf, finals, walk_activity='hurrying to %s' % p.name, speed_factor=1.3):
            n.place_stand(sx, sy, sf, yaw)
            n.run(finals[1:])
        f.update(nurse=n.id, phase='nurse_coming', t_call=self.t, spot=(sx, sy, sf, yaw))
        self.log('nurse %s goes to %s (%.0f m)' % (n.id, hid, best[0]))

    def update_falls(self):
        t = self.t
        for hid, f in list(self.falls.items()):
            p = self.people[hid]
            n = self.people.get(f.get('nurse')) if f.get('nurse') else None
            ph = f['phase']
            if ph == 'nurse_coming' and n is not None:
                if n.posture() == 'kneel':
                    f['phase'] = 'with_nurse'
                    f['t_arr'] = t
                    self.event('nurse_arrived', '%s is with %s (%s)' % (n.name, p.name, self.where(p, f.get('room'))),
                               human=hid, nurse=n.id, room=f.get('room'))
                elif t - f['t_call'] > 150.0:
                    sx, sy, sf, yaw = f['spot']
                    n.place_stand(sx, sy, sf, yaw)
                    n.run([PE.tag(A.Hold(A.KNEEL_CARE, None, clamp_floor=True, blend=0.9), 'helping %s' % p.name,
                                  'kneel')])
            elif ph == 'with_nurse' and t - f['t_arr'] >= 15.0:
                acts, _ = p.exit_posture()
                acts.append(PE.tag(H.Idle(6.0), 'recovering'))
                p.run(acts)
                if n is not None:
                    acts, _ = n.exit_posture()
                    acts.append(PE.tag(H.Idle(8.0), 'assisting %s' % p.name))
                    n.run(acts)
                f['phase'] = 'up'
                f['t_up'] = t
                their = 'her' if p.name.startswith('Frau') else ('his' if p.name.startswith('Herr') else 'their')
                self.event('helped_up', '%s is back on %s feet, %s helped' % (p.name, their, n.name if n else 'the nurse'),
                           human=hid, nurse=n.id if n else None)
            elif ph == 'up' and t - f['t_up'] > 9.0:
                p.mode = 'routine'
                p.task_key = None
                if n is not None and n.mode == 'helping':
                    n.mode = 'routine'
                    n.task_key = None
                del self.falls[hid]

    # ------------------------------------------------------------------ visitors
    def cancel_visit(self):
        """Drop a visit (fire alarm): free the seats held for the visitors, the host goes back to the routine."""
        v = self.visit
        if v is None:
            return
        for sid, who in list(self.taken.items()):
            if who == 'visit':
                del self.taken[sid]
        host = self.people.get(v.get('host'))
        if host is not None and host.mode == 'visit':
            host.mode = 'routine'
            host.task_key = None
        for vid in v.get('visitors', ()):
            q = self.people.get(vid)
            if q is not None and q.hidden() and q.mode in ('visitor', 'visitor_leave'):
                q.hide()                       # drops a pending arrival (staggered get-off) as well
                q.mode = 'routine'
        self.visit = None

    def start_visit(self):
        if self.visit is not None or self.evac is not None:
            return
        vis = [p for p in self.plist if p.role == 'visitor']
        if not vis:
            return
        # placeholders of an earlier visit that never got its visitors (must not block seats for ever)
        for sid, who in list(self.taken.items()):
            if who not in self.people:
                del self.taken[sid]
        cands = [p for p in self.plist if p.role == 'resident' and p.mode == 'routine' and not p.hidden()]
        if not cands:
            return
        cands.sort(key=lambda q: (q.home_floor, q.walker, q.posture() == 'bed', self.rng.random()))
        host = cands[0]
        seats = list(self.places.room_seats('H-0-CAFE'))
        if len(seats) < len(vis) + 1:
            seats += [s for s in self.places.benches('PLAZA-BENCH')]
        seats = seats[:len(vis) + 1]
        for s in seats:
            who = self.taken.get(s.id)
            if who and who != host.id:
                q = self.people.get(who)
                if q is not None:
                    # they get up (from their own seat, which they keep until they leave) and go elsewhere
                    q.task_key = None
                    q.task = None
                self.taken.pop(s.id, None)
        host.mode = 'visit'
        host.task = None
        host.task_key = None
        if not host.go_sit(seats[0], 'visit from family'):
            host.place_sit(seats[0], 'visit from family')
        for s in seats[1:]:
            self.taken[s.id] = 'visit'
        self.visit = dict(t0=self.t, host=host.id, seats=seats, phase='bus', visitors=[v.id for v in vis])
        self.traffic.call_bus()
        self.event('visitors_coming', 'Visitors for %s are on the bus' % host.name, host=host.id)

    def update_visit(self):
        v = self.visit
        if v is None:
            return
        t = self.t
        host = self.people[v['host']]
        vis = [self.people[i] for i in v['visitors']]
        if v['phase'] == 'bus':
            # they come with the bus: wait until it stands at the stop (it may have to finish a round
            # first, up to ~70 s); 150 s without a bus: they walk in from the bus stop anyway
            door = self.traffic.bus_door()
            if door is None and t - v['t0'] > 60.0 and not v.get('recalled'):
                v['recalled'] = True
                self.traffic.call_bus()
            if door is not None or t - v['t0'] > 150.0:
                if door is None:
                    n = self.wg.nodes[self.wg.special['bus']]
                    door = (n['x'], n['y'])
                    self.log('visit: no bus after 150 s, the visitors walk in from the bus stop')
                for i, p in enumerate(vis):
                    p.mode = 'visitor'
                    p.data['appear'] = (door[0] + 0.6 * (i - 1), door[1] + 0.3 * (i % 2), 0)
                    seat = v['seats'][i + 1]
                    self.taken.pop(seat.id, None)
                    # they get off one after the other
                    if not p.go_sit(seat, 'visiting %s' % host.name, walk_activity='arriving', delay=0.2 + 1.3 * i):
                        p.place_sit(seat, 'visiting %s' % host.name)
                    p.data.pop('appear', None)
                v['phase'] = 'walking'
                v['t_walk'] = t
                self.event('visitors_arrived', '%d visitors got off the bus and walk to the Marktcafe' % len(vis),
                           host=host.id)
        elif v['phase'] == 'walking':
            seated = all(p.posture() == 'sit' and not p.h.queue for p in vis)
            if seated or t - v['t_walk'] > 260.0:
                v['phase'] = 'visiting'
                v['t_vis'] = t
                self.event('visit', 'Visitors are with %s at the Marktcafe' % host.name, host=host.id)
        elif v['phase'] == 'visiting':
            if t - v['t_vis'] > 75.0:
                for i, p in enumerate(vis):
                    p.mode = 'visitor_leave'
                    self.send_home(p, delay=0.3 + 1.4 * i + self.rng.uniform(0.0, 0.8))
                host.mode = 'routine'
                host.task_key = None
                v['phase'] = 'leaving'
                v['t_leave'] = t
                self.event('visit_end', 'The visitors say goodbye to %s and walk back to the bus stop' % host.name,
                           host=host.id)
        elif v['phase'] == 'leaving':
            if all(p.hidden() for p in vis) or t - v['t_leave'] > 300.0:
                for p in vis:
                    p.mode = 'routine'
                    p.task_key = None
                self.visit = None

    # ------------------------------------------------------------------ night wander
    def night_wander(self):
        if self.wander is not None or self.evac is not None:
            return
        cands = [p for p in self.plist if p.role == 'resident' and p.mode == 'routine' and p.posture() == 'bed'
                 and not p.walker]
        if not cands:
            cands = [p for p in self.plist if p.role == 'resident' and p.mode == 'routine' and not p.hidden()]
        if not cands:
            return
        p = self.rng.choice(cands)
        rid = self.routines.wk_room(p)
        seat = self.routines.free_seat(p, rid) if rid else None
        if seat is None:
            return
        p.mode = 'wander'
        p.task = None
        p.task_key = None
        if not p.go_sit(seat, 'awake at night (kitchen)', walk_activity='night wander', duration=20.0):
            p.mode = 'routine'
            return
        self.wander = dict(id=p.id, phase='out', t0=self.t)
        self.event('night_wander', '%s is up at night and walks to the shared kitchen' % p.name, human=p.id)

    def update_wander(self):
        w = self.wander
        if w is None:
            return
        p = self.people[w['id']]
        if w['phase'] == 'out' and p.idle():
            bed = self.routines.home_bed(p)
            if bed is not None and p.go_bed(bed, 'sleeping'):
                w['phase'] = 'back'
                self.event('night_wander_end', '%s walks back to bed' % p.name, human=p.id)
            else:
                w['phase'] = 'done'
        elif w['phase'] == 'back' and p.posture() == 'bed' and not p.h.queue:
            w['phase'] = 'done'
        if w['phase'] == 'done' or self.t - w['t0'] > 400.0:
            p.mode = 'routine'
            p.task_key = None if w['phase'] != 'done' else p.task_key
            self.wander = None

    # ------------------------------------------------------------------ kitchen
    def kitchen_robot_spot(self, cook, spots):
        for n in self.kitchen_slots:
            for r in self.robots:
                if r.ok and abs(r.z) < 1.0 and math.hypot(r.x - n['x'], r.y - n['y']) < 0.9 and r.v < 0.05:
                    s = min(spots, key=lambda q: math.hypot(q[0] - n['x'], q[1] - n['y']))
                    return s
        return None

    # ------------------------------------------------------------------ animation
    def animate(self):
        t, dt = self.t, self.dt
        k = self.k
        vx = vy = vz = None
        if self.vp_pos is not None:
            try:
                vx, vy, vz = self.vp_pos.getSFVec3f()
            except Exception:
                vx = None
        # camera axis (the Viewpoint looks along its local +x): people out of view keep their limbs still
        fwd = None
        if vx is not None and self.vp_ori is not None:
            try:
                kx, ky, kz, ang = self.vp_ori.getSFRotation()
                n = math.sqrt(kx * kx + ky * ky + kz * kz) or 1.0
                kx, ky, kz = kx / n, ky / n, kz / n
                c, s = math.cos(ang), math.sin(ang)
                fwd = (c + kx * kx * (1.0 - c), kz * s + kx * ky * (1.0 - c), -ky * s + kx * kz * (1.0 - c))
            except Exception:
                fwd = None
        view_cos = self.view_cos
        near_view2 = VIEW_NEAR * VIEW_NEAR
        n_culled = 0
        crowd = self.crowd
        w0 = crowd.writes
        n_walk = 0
        near2, mid2, far2, vfar2 = LOD[0] ** 2, LOD[1] ** 2, LOD[2] ** 2, LOD[3] ** 2
        for p in self.plist:
            h = p.h
            a = h.action
            if isinstance(a, A.Hidden) and not h.queue and p.written_hidden:
                continue
            try:
                h.advance(t, dt)
            except Exception as e:
                self.error('advance %s' % p.id, e)
                h.queue[:] = []
                h.action = None
                continue
            a = h.action
            if vx is not None:
                ddx, ddy, ddz = h.x - vx, h.y - vy, h.ground_z + 1.0 - vz
                d2 = ddx * ddx + ddy * ddy + ddz * ddz
                e = 1 if d2 < near2 else 2 if d2 < mid2 else 4 if d2 < far2 else 8 if d2 < vfar2 else 0
                if e and fwd is not None and d2 > near_view2 and \
                        ddx * fwd[0] + ddy * fwd[1] + ddz * fwd[2] < view_cos * math.sqrt(d2):
                    e = 0
                    n_culled += 1
            else:
                e = 2
            name = type(a).__name__
            if isinstance(a, A.PWalk):
                n_walk += 1
            elif name in SLOW_ACTIONS and getattr(a, 'slow', True) and e:
                blending = t - h.blend_t0 < h.blend_dur
                if not blending:
                    e = max(e * 3, 3)
            joints = e != 0 and (k + p.index) % e == 0
            if crowd.writes - w0 > WRITE_CAP or not self.joints_on:
                joints = False
            try:
                crowd.write(h, joints)
            except Exception as ex:
                self.error('write %s' % p.id, ex)
            p.written_hidden = isinstance(a, A.Hidden)
        self.win['culled'] = self.win.get('culled', 0) + n_culled
        return crowd.writes - w0, n_walk

    # ------------------------------------------------------------------ publishing
    def publish(self):
        out = []
        for p in self.plist:
            h = p.h
            if p.hidden():
                out.append(dict(id=p.id, name=p.name, role=p.role, x=None, y=None, floor=None, activity='away',
                                room=None))
                p.room = None
                continue
            f = p.floor()
            p.room = self.wg.room_of(h.x, h.y, f) if f is not None else None
            out.append(dict(id=p.id, name=p.name, role=p.role, x=round(h.x, 2), y=round(h.y, 2), floor=f,
                            activity=p.current_activity(), room=p.room, mode=p.mode))
        an = self.animals
        msg = dict(t='people', people=out, sheep=[[round(a.x, 2), round(a.y, 2)] for a in an.sheep],
                   sheep_sheltered=an.sheltered(an.sheep))
        if an.goats:
            msg['goats'] = [[round(a.x, 2), round(a.y, 2)] for a in an.goats]
            msg['goats_sheltered'] = an.sheltered(an.goats)
        if an.dog is not None:
            msg['dog'] = [round(an.dog.x, 2), round(an.dog.y, 2)]
        msg['van'] = self.traffic.van_state
        self.send(msg)

    # ------------------------------------------------------------------ test screenshots
    def update_shots(self):
        if self.shot_pending is not None:
            s, t_take = self.shot_pending
            if self.t >= t_take:
                d = os.path.join(ROOT, 'docs', 'img')
                os.makedirs(d, exist_ok=True)
                path = os.path.join(d, s['name'] + '.png')
                try:
                    self.sup.exportImage(path, 90)
                    self.log('shot %s' % path)
                except Exception as e:
                    self.error('shot', e)
                self.shot_pending = None
            return
        if not self.shots or self.t < self.shots[0]['t'] or self.vp_pos is None:
            return
        s = self.shots.pop(0)
        try:
            if 'follow' in s and s['follow'] in self.people:
                p = self.people[s['follow']]
                h = p.h
                gz = max(0.0, h.ground_z)
                tgt = (h.x, h.y, gz + s.get('aim', 0.9))
                az = h.yaw + math.radians(s.get('azimuth', 35.0))
                dist, hgt = s.get('dist', 4.5), s.get('height', 2.2)
                eye = (h.x + dist * math.cos(az), h.y + dist * math.sin(az), gz + hgt)
            else:
                eye, tgt = s['eye'], s['target']
            dx, dy, dz = tgt[0] - eye[0], tgt[1] - eye[1], tgt[2] - eye[2]
            yaw = math.atan2(dy, dx)
            pitch = math.atan2(-dz, math.hypot(dx, dy))
            from alialife.kin import rotation_ypr
            self.vp_pos.setSFVec3f([float(v) for v in eye])
            self.vp_ori.setSFRotation([float(v) for v in rotation_ypr(yaw, pitch)])
            self.shot_pending = (s, self.t + 0.15)
        except Exception as e:
            self.error('shot setup', e)

    # ------------------------------------------------------------------ main step
    def step(self):
        t = self.t
        self.read_radio()
        if not self.started:
            self.started = True
            self.snap_all()
        self.minute = self.clock_minute()
        try:
            self.update_robots()
        except Exception as e:
            self.error('robots', e)
        k = self.k
        n = len(self.plist)
        if n:
            # one routine decision per step (each person about every 0.7 s), multi-step chaining at 4 Hz
            p = self.plist[k % n]
            # during an evacuation nobody arrives (off-site staff stay away until the all clear)
            if p.mode == 'routine' and not (self.evac is not None and p.hidden()) \
                    and t >= p.data.get('hold_until', 0.0):
                try:
                    self.routines.tick(p)
                except Exception as e:
                    self.error('routine %s' % p.id, e)
            if k % 8 == 0:
                for q in self.plist:
                    if self.evac is not None and q.mode == 'routine' and q.hidden():
                        continue
                    try:
                        q.update(self)
                    except Exception as e:
                        self.error('update %s' % q.id, e)
        if k % 2 == 0:
            try:
                self.steer()
            except Exception as e:
                self.error('steer', e)
        if k % 8 == 4:
            for fn in (self.update_evacuation, self.update_falls, self.update_visit, self.update_wander):
                try:
                    fn()
                except Exception as e:
                    self.error(fn.__name__, e)
        pw, n_walk = self.animate()
        w_extra = 0
        try:
            caretaker = next((q for q in self.plist if q.role == 'caretaker'), None)
            c_out = False
            if caretaker is not None and not caretaker.hidden() and caretaker.floor() == 0:
                c_out = self.campus.zone_at(caretaker.h.x, caretaker.h.y, 0) == 'outdoor'
            w0 = self.animals.writes
            self.animals.update(t, self.raining() or not self.daylight, caretaker.h if caretaker else None, c_out,
                                self.raining(), self.entrance_dog)
            w_extra += self.animals.writes - w0
        except Exception as e:
            self.error('animals', e)
        try:
            # vehicles brake for robots (the outdoor rover may use the road) and for people on the road
            obst = [(r.x, r.y) for r in self.robots if r.ok and abs(r.z) < 1.0]
            for q in self.plist:
                if -1.0 < q.h.ground_z < 1.0 and not q.hidden():
                    obst.append((q.h.x, q.h.y))
            w_extra += self.traffic.update(t, obst)
            for kind, te in self.traffic.drain_events():
                if kind == 'van_arrived':
                    np_ = self.rng.randint(3, 6)
                    self.event('van_arrived', 'Parcel van at the parcel station: %d parcels' % np_, parcels=np_)
                elif kind == 'van_left':
                    self.event('van_left', 'Parcel van leaves the parcel station')
                elif kind == 'bus_stop':
                    self.log('bus at the bus stop')
        except Exception as e:
            self.error('traffic', e)
        if t - self.last_pub >= 1.0:
            self.last_pub = t
            try:
                self.publish()
            except Exception as e:
                self.error('publish', e)
        if self.shots or self.shot_pending:
            self.update_shots()
        return pw, pw + w_extra, n_walk

    def run(self):
        sup = self.sup
        last_log = 0.0
        w_prev = None
        try:
            while sup.step(self.ts) != -1:
                self.t = sup.getTime()
                if self.disabled:
                    protocol.drain(self.receiver)
                    # the real-time factor of the baseline, measured like below (life_<port>.log)
                    c0 = time.perf_counter()
                    if w_prev is not None:
                        self.win['wall'] = self.win.get('wall', 0.0) + (c0 - w_prev) * 1000.0
                        self.win['n'] += 1
                    w_prev = c0
                    if self.t - last_log >= 10.0 and self.win['n']:
                        last_log = self.t
                        ms = self.win['wall'] / self.win['n']
                        self.log('STATS %s' % json.dumps(dict(t=round(self.t, 1), step_wall_ms=round(ms, 2),
                                                              rtf=round(self.dt * 1000.0 / max(1e-6, ms), 3))))
                        self.win = dict(ms=0.0, ms_max=0.0, w=0, w_max=0, n=0, walking=0)
                    continue
                c0 = time.perf_counter()
                if w_prev is not None:
                    self.win['wall'] = self.win.get('wall', 0.0) + (c0 - w_prev) * 1000.0
                w_prev = c0
                try:
                    pw, w, n_walk = self.step()
                except Exception as e:
                    self.error('step', e)
                    pw = w = n_walk = 0
                ms = (time.perf_counter() - c0) * 1000.0
                self.k += 1
                st = self.win
                st['ms'] += ms
                st['ms_max'] = max(st['ms_max'], ms)
                st['w'] += w
                st['w_max'] = max(st['w_max'], w)
                st['n'] += 1
                st['walking'] += n_walk
                self.stats['steps'] += 1
                if self.t - last_log >= 10.0:
                    last_log = self.t
                    nn = max(1, st['n'])
                    rec = dict(t=round(self.t, 1), clock='%02d:%02d' % (int(self.minute // 60), int(self.minute % 60)),
                               ms_mean=round(st['ms'] / nn, 3), ms_max=round(st['ms_max'], 2),
                               writes_mean=round(st['w'] / nn, 1), writes_max=st['w_max'],
                               walking_mean=round(st['walking'] / nn, 1),
                               out_of_view_mean=round(st.get('culled', 0) / nn, 1),
                               step_wall_ms=round(st.get('wall', 0.0) / nn, 2),
                               rtf=round(self.dt * 1000.0 / max(1e-6, st.get('wall', 0.0) / nn), 3))
                    self.stats.setdefault('wall', []).append(rec['step_wall_ms'])
                    self.stats['ms'].append(rec['ms_mean'])
                    self.stats['writes'].append(rec['writes_mean'])
                    self.stats.setdefault('ms_max', []).append(rec['ms_max'])
                    self.stats.setdefault('writes_max', []).append(rec['writes_max'])
                    self.stats['walking'].append(rec['walking_mean'])
                    acts = {}
                    for p in self.plist:
                        a = p.current_activity() if not p.hidden() else 'away'
                        acts[a] = acts.get(a, 0) + 1
                    self.log('STATS %s %s' % (json.dumps(rec), json.dumps(acts, ensure_ascii=False)))
                    self.win = dict(ms=0.0, ms_max=0.0, w=0, w_max=0, n=0, walking=0)
                # the statistics file also when Webots never ends the controller cleanly (crash, kill)
                if self.t - self.last_stats_file >= 60.0:
                    self.last_stats_file = self.t
                    self.write_stats()
        finally:
            self.write_stats()

    def write_stats(self):
        if self.disabled:
            return
        s = self.stats
        try:
            wall = s.get('wall') or [0.0]
            ms_mean = sum(s['ms']) / max(1, len(s['ms']))
            wall_mean = sum(wall) / max(1, len(wall))
            out = dict(sim_seconds=round(self.t, 1), steps=s['steps'],
                       step_wall_ms=round(wall_mean, 2),
                       life_python_share_pct=round(100.0 * ms_mean / max(1e-6, wall_mean), 2),
                       ms_mean=round(ms_mean, 3),
                       ms_max_window=max(s.get('ms_max', [0]) or [0]),
                       writes_mean=round(sum(s['writes']) / max(1, len(s['writes'])), 1),
                       writes_max=max(s.get('writes_max', [0]) or [0]),
                       walking_mean=round(sum(s['walking']) / max(1, len(s['walking'])), 1),
                       yields=s.get('yields', 0), errors=self.err_count, joints=self.joints_on,
                       vehicle_brake_steps=getattr(self.traffic, 'braked', 0),
                       steering={k: v for k, v in s.items() if k.startswith('steer_') or k in (
                           'robot_waits', 'reroutes', 'squeezed', 'passed_through_person')},
                       series=dict(ms=s['ms'], writes=s['writes'], walking=s['walking'], wall=wall))
            path = os.path.join(LOG_DIR, 'life_stats%s.json' % self.tag)
            with open(path + '.tmp', 'w', encoding='utf-8') as fh:
                json.dump(out, fh, indent=1)
            os.replace(path + '.tmp', path)
        except Exception:
            pass


if __name__ == '__main__':
    Life().run()
