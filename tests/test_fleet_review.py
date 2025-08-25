"""Deterministic replays of the REAL fleet manager (regression tests): Fleet runs its own main loop on the real
data/campus.json with a fake Webots supervisor, kinematic robots and simple elevators (no Webots).

The robots follow gotos like alia_bot: they start from their own pose, drop a goto that has fewer than 2
distinct points (as the robot did before its safety net: the fleet must never send one), keep right in the
goto's lanes, stop for robots, obstacles, shut landing doors and locked fire doors along the next metre of
their path, report blocked_s and arrived, and ride in a cabin. The elevators answer call / hold / doors, report
floor None while moving, and recall like controllers/elevator/elevator.py: fire mode, and E2 in a
power cut, first let a robot passing the open doors through (its hold, at most 20 s), drop every call, end a
travel under way with the doors shut and go to floor 0, open there; they close 2 s after all_clear or the
grid's return.
"""

import math
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))
sys.path.insert(0, os.path.join(ROOT, 'controllers', 'fleet_manager'))

_ctrl = sys.modules.setdefault('controller', types.ModuleType('controller'))
if not hasattr(_ctrl, 'Supervisor'):
    _ctrl.Supervisor = object

import fleet_manager as fm  # noqa: E402
from aliatwin import campus, geom, protocol  # noqa: E402
from tasks import Schedule, Task  # noqa: E402

FLOOR_H = 3.2
R = 0.28                 # robot radius
DOOR_LINE = 1.12         # landing door: distance from the cabin centre towards the landing
DOOR_STROKE_S = 2.5
CAB_V = 0.8


# ---------------------------------------------------------------------------------------------- radio / Webots
class Receiver:
    def __init__(self):
        self.q = []

    def enable(self, ts):
        pass

    def getQueueLength(self):
        return len(self.q)

    def getBytes(self):
        return self.q[0]

    def nextPacket(self):
        self.q.pop(0)


class Emitter:
    def __init__(self, world):
        self.w, self.ch = world, 1

    def getChannel(self):
        return self.ch

    def setChannel(self, ch):
        self.ch = ch

    def send(self, data):
        self.w.outbox.append(protocol.decode(data))


class Supervisor:
    def __init__(self, world):
        self.w = world

    def getBasicTimeStep(self):
        return 32

    def getDevice(self, name):
        return self.w.rx if name == 'receiver' else self.w.tx

    def getTime(self):
        return self.w.t

    def step(self, ts):
        return self.w.step()


class _Reraise:
    """Fleet.run() logs and swallows exceptions: in a replay they must fail the test."""
    @staticmethod
    def print_exc():
        raise  # noqa: PLE0704 (re-raises the exception run() is handling)


# ---------------------------------------------------------------------------------------------- elevator
class SimLift:
    def __init__(self, w, eid, floor=0):
        self.w, self.id = w, eid
        self.z = floor * FLOOR_H
        self.state, self.target, self.queue = 'idle', None, []
        self.door, self.door_cmd, self.blocked, self.retry_at = 1.0, 'open', False, None
        self.hold_until, self.mode, self.trips = 2.0, 'normal', 0
        self.open_next, self.recall_from, self.robot_hold = True, None, -1.0
        cab, land = w.nav.nodes['F0:%s:CAB' % eid], w.nav.nodes['F0:%s:L' % eid]
        self.cx, self.cy = cab['x'], cab['y']
        d = math.hypot(land['x'] - cab['x'], land['y'] - cab['y'])
        self.ux, self.uy = (land['x'] - cab['x']) / d, (land['y'] - cab['y']) / d

    def axis(self, x, y):
        dx, dy = x - self.cx, y - self.cy
        return dx * self.ux + dy * self.uy, -dx * self.uy + dy * self.ux

    def levelled(self):
        if self.state == 'moving':
            return None
        f = int(round(self.z / FLOOR_H))
        return f if abs(self.z - f * FLOOR_H) < 0.01 else None

    def doors(self):
        if self.blocked:
            return 'blocked'
        if self.door >= 1.0:
            return 'open'
        if self.door <= 0.0:
            return 'closed'
        return 'opening' if self.door_cmd == 'open' else 'closing'

    def open_at(self, floor):
        """A robot can pass the landing door: the cabin is here and the door is (physically) open."""
        return self.levelled() == floor and self.door >= 0.95

    def _open(self):
        if self.door_cmd == 'open' and not self.blocked:
            return
        self.door_cmd, self.blocked = 'open', False

    def _close(self):
        if self.door_cmd == 'open':
            self.door_cmd, self.blocked = 'closed', False

    def goto(self, fl):
        if self.target != fl and fl not in self.queue:
            self.queue.append(fl)

    def recall(self):
        """Fire / power-cut recall as in elevator.py: drop every call, no door opens on the way, end at floor 0 with
        the doors open; a travel under way ends at its target with the doors closed and the cabin comes straight back."""
        self.queue = []
        if self.state == 'moving':
            if self.target != 0:
                self.open_next, self.queue = False, [0]
        elif self.state == 'idle':
            if self.levelled() == 0:
                self._open()
            else:
                self.queue = [0]
        else:                                     # closing, or opening on another floor: back to 0 from here
            self.target, self.state, self.open_next = 0, 'closing', True
            self._close()

    def handle(self, m):
        t, kind, to = self.w.t, m.get('t'), m.get('to')
        if kind == 'cmd' and to in ('elevators', '*'):
            cmd = m.get('cmd')
            back = None
            if cmd == 'alarm' and m.get('kind', 'fire') == 'fire':
                self.mode, self.queue, self.recall_from = 'fire', [], t
            elif cmd == 'all_clear':
                back = 'normal'
            elif cmd == 'power':
                if not m.get('grid', True) and self.id == 'E2' and self.mode == 'normal':
                    self.mode, self.queue, self.recall_from = 'out_of_service', [], t
                elif m.get('grid', True) and self.mode == 'out_of_service':
                    back = 'normal'                                      # grid back: as all_clear (the doors close)
            if back:
                self.mode, self.recall_from = back, None
                self.hold_until = max(t + 2.0, self.robot_hold) if self.state == 'idle' else None
            return
        if to not in (self.id, '*'):
            return
        if kind == 'hold':
            self.robot_hold = t + float(m.get('s', 8.0))
        elif kind == 'call' or (kind == 'doors' and not m.get('open')):
            self.robot_hold = -1.0                 # the robot is through the doors
        if self.mode != 'normal':
            return
        lf = self.levelled()
        if kind == 'call':
            fl = int(m.get('floor', 0))
            if lf == fl and self.state == 'idle':
                self._open()
                self.hold_until = t + 8.0
            else:
                self.goto(fl)
                self.hold_until = None
        elif kind == 'doors':
            if m.get('open'):
                if lf is not None and self.state in ('idle', 'opening'):
                    self._open()
                    self.hold_until = t + 8.0
            else:
                self._close()
                self.hold_until = None
        elif kind == 'hold':
            self.hold_until = self.robot_hold
            if lf is not None and self.state == 'idle':
                self._open()

    def update(self, dt):
        t = self.w.t
        if self.recall_from is not None:
            # a robot still boarding / alighting through the open doors gets through first (at most 20 s)
            passing = self.state == 'idle' and self.door_cmd == 'open' and self.robot_hold > t
            if not passing or t - self.recall_from >= 20.0:
                self.recall()
                self.recall_from, self.hold_until = None, None
        if self.door_cmd == 'closed' and self.door > 0.0:
            if self.w.in_doorway(self):           # a robot in the doorway: the door opens again
                self.door_cmd, self.blocked, self.retry_at = 'open', True, t + 3.0
            else:
                self.door = max(0.0, self.door - dt / DOOR_STROKE_S)
        elif self.door_cmd == 'open' and self.door < 1.0:
            self.door = min(1.0, self.door + dt / DOOR_STROKE_S)
        before = self.state
        if self.state == 'idle' and self.queue:
            self.target = self.queue.pop(0)
            if self.levelled() == self.target:
                self.state = 'opening'
                self._open()
            else:
                self.state = 'closing'
                self._close()
        elif self.state == 'closing':
            if self.blocked:
                if self.retry_at is not None and t >= self.retry_at:
                    self.retry_at, self.blocked, self.door_cmd = None, False, 'closed'
            elif self.door <= 0.0:
                self.state = 'moving'
        elif self.state == 'moving':
            dz = self.target * FLOOR_H - self.z
            if abs(dz) <= CAB_V * dt:
                self.z = self.target * FLOOR_H
                if self.open_next:
                    self.state = 'opening'
                    self._open()
                else:                             # recalled on the way: doors stay shut, straight back
                    self.state, self.target, self.open_next = 'idle', None, True
            else:
                self.z += math.copysign(CAB_V * dt, dz)
        elif self.state == 'opening' and self.door >= 1.0:
            self.state, self.target = 'idle', None
        if before != 'idle' and self.state == 'idle':
            self.trips += 1
            if self.mode != 'normal':
                self.hold_until = None            # stays open on the ground floor
            elif self.hold_until is None:
                self.hold_until = t + 8.0
        if self.mode == 'normal' and self.hold_until is not None and t > self.hold_until and self.state == 'idle' \
                and not self.queue:
            self._close()
            self.hold_until = None

    def status(self):
        return dict(t='elevator', **{'from': self.id}, z=round(self.z, 4), floor=self.levelled(),
                    nearest=int(round(self.z / FLOOR_H)), target=self.target, moving=self.state == 'moving',
                    doors=self.doors(), door_open=round(self.door, 2), mode=self.mode, trips=self.trips,
                    state=self.state, queue=list(self.queue))


# ---------------------------------------------------------------------------------------------- robot
class SimRobot:
    def __init__(self, w, name, node, outdoor=False):
        n = w.nav.nodes[node]
        self.w, self.name, self.outdoor = w, name, outdoor
        self.x, self.y, self.z, self.yaw = n['x'], n['y'], n['floor'] * FLOOR_H, 0.0
        self.path, self.v, self.vmax = None, 0.0, 0.9
        self.job = self.leg = self.kind = None
        self.state, self.blocked_since, self.mode, self.label = 'IDLE', None, 'normal', ''
        self.soc = 0.9
        self.lane, self.leg_len, self.leg_s = 0.0, 0.0, 0.0
        self.why = None               # what blocks it (for failure messages)

    def lane_now(self):
        """Current keep-right offset (the robot drives on the centreline here; lanes only decide who passes whom)."""
        if not self.path:
            return 0.0
        ramp = lambda s: max(0.0, min(1.0, (s - 0.8) / 2.5))  # noqa: E731
        return self.lane * ramp(self.leg_s) * ramp(self.leg_len - self.leg_s)

    @property
    def floor(self):
        return max(0, min(2, int(math.floor((self.z + 0.8) / FLOOR_H))))

    def handle(self, m):
        k = m.get('t')
        if k == 'goto':
            pts = [list(p[:2]) for p in m.get('pts', [])]
            if not pts:
                return
            if math.hypot(pts[0][0] - self.x, pts[0][1] - self.y) > 0.15:
                pts.insert(0, [self.x, self.y])
            if len(pts) < 2:
                pts.append(list(pts[0]))
            dd = [pts[0]]
            for p in pts[1:]:
                if math.hypot(p[0] - dd[-1][0], p[1] - dd[-1][1]) >= 1e-6:
                    dd.append(p)
            if len(dd) < 2:
                self.w.degenerate.append((self.w.t, self.name, m))   # PathPlan ValueError: the goto is lost
                return
            kind = m.get('kind', 'drive')
            v = float(m.get('speed') or 0.9)
            if kind in ('board', 'alight', 'dock'):
                v = min(v, 0.3)
            if self.mode == 'night':
                v = min(v, 0.5)
            self.path, self.vmax, self.state, self.blocked_since = dd[1:], v, 'DRIVING', None
            self.job, self.leg, self.kind = m.get('job'), m.get('leg'), kind
            self.label = m.get('label') or self.label
            # keep-right lane of the leg (0 at both ends, like the robot's path plan)
            self.lane = max(m.get('lanes') or [0.0]) if kind == 'drive' else 0.0
            self.leg_len, self.leg_s = geom.polyline_length([tuple(p) for p in dd]), 0.0
        elif k == 'cancel':
            self.path, self.state, self.v, self.blocked_since = None, 'IDLE', 0.0, None
        elif k == 'mode':
            self.mode = m.get('mode', 'normal')
        elif k == 'screen':
            self.w.screens.append((self.w.t, self.name, m.get('text'), m.get('icon')))

    def cabin(self):
        """The lift whose cabin this robot stands in (and that cabin is at its level), else None."""
        for lift in self.w.lifts.values():
            s, lat = lift.axis(self.x, self.y)
            if -1.1 < s < DOOR_LINE - R + 0.05 and abs(lat) < 0.85 and abs(self.z - lift.z) < 1.0:
                return lift
        return None

    def ahead(self, dist):
        """The next ``dist`` metres of the path as a polyline (the safety corridor follows the path)."""
        pts, x, y, left = [(self.x, self.y)], self.x, self.y, dist
        for tx, ty in self.path:
            d = math.hypot(tx - x, ty - y)
            if d >= left:
                pts.append((x + (tx - x) / d * left, y + (ty - y) / d * left) if d > 1e-9 else (tx, ty))
                return pts
            pts.append((tx, ty))
            x, y, left = tx, ty, left - d
        return pts

    def obstructed(self, ux, uy, step):
        w = self.w
        look = self.ahead(step + 0.45)
        nx, ny = look[-1]
        for o in w.robots.values():
            if o is self or o.floor != self.floor:
                continue
            dx, dy = o.x - self.x, o.y - self.y
            if dx * ux + dy * uy < -0.05 or math.hypot(dx, dy) > 2.5:
                continue                  # behind, or far
            lat = min(geom.project_on_segment((o.x, o.y), a, b)[2] for a, b in zip(look, look[1:]))
            # lateral clearance with the keep-right lanes: head-on robots in their lanes pass each other, a robot
            # standing on the centreline (end of its leg) blocks a 0.6 m ring lane (0.6 < 2 R + margin)
            c = math.cos(o.yaw - self.yaw) if o.path else 0.0
            sep = lat + (self.lane_now() + o.lane_now() if c < -0.3 else abs(self.lane_now() - o.lane_now()))
            if sep < 2 * R + 0.08:
                self.why = o.name
                return True
        segs = list(zip(look, look[1:]))
        for (ox, oy, fl, r, t0, t1) in w.obstacles:
            if fl == self.floor and t0 <= w.t < t1 and \
                    min(geom.project_on_segment((ox, oy), a, b)[2] for a, b in segs) < r + R:
                self.why = 'obstacle'
                return True
        for lift in w.lifts.values():
            s0, lat0 = lift.axis(self.x, self.y)
            s1, lat1 = lift.axis(nx, ny)
            if min(abs(lat0), abs(lat1)) > 1.2 or not -1.5 < s0 < 3.5 or self.floor != int(round(self.z / FLOOR_H)):
                continue
            band0, band1 = abs(s0 - DOOR_LINE) < R, abs(s1 - DOOR_LINE) < R
            crossing = (s0 - DOOR_LINE) * (s1 - DOOR_LINE) < 0 or (band1 and not band0)
            if crossing and not lift.open_at(self.floor):
                self.why = 'door ' + lift.id
                return True           # the landing door is shut (or the cabin is not here)
        if w.fire_locked:
            for p0, p1, fl in w.fire_doors:
                if fl == self.floor and min(geom.segment_distance(a, b, p0, p1) for a, b in segs) < 0.05:
                    self.why = 'fire door'
                    return True
        self.why = None
        return False

    def update(self, dt):
        lift = self.cabin()
        if lift is not None:
            self.z = lift.z               # rides with the cabin
        if not self.path:
            self.v = 0.0
            return
        tx, ty = self.path[0]
        d = math.hypot(tx - self.x, ty - self.y)
        ux, uy = ((tx - self.x) / d, (ty - self.y) / d) if d > 1e-9 else (math.cos(self.yaw), math.sin(self.yaw))
        self.yaw = math.atan2(uy, ux)
        step = self.vmax * dt
        if self.obstructed(ux, uy, step):
            if self.blocked_since is None:
                self.blocked_since = self.w.t
            self.state, self.v = 'BLOCKED', 0.0
            return
        self.blocked_since, self.state, self.v = None, 'DRIVING', self.vmax
        self.leg_s += step
        while step > 0 and self.path:
            tx, ty = self.path[0]
            d = math.hypot(tx - self.x, ty - self.y)
            if d <= step:
                self.x, self.y = tx, ty
                step -= d
                self.path.pop(0)
            else:
                self.x += (tx - self.x) / d * step
                self.y += (ty - self.y) / d * step
                step = 0.0
        if not self.path:
            self.path, self.state, self.v = None, 'ARRIVED', 0.0
            self.w.rx.q.append(protocol.encode(dict(t='arrived', **{'from': self.name}, job=self.job, leg=self.leg,
                                                    kind=self.kind, x=round(self.x, 3), y=round(self.y, 3))))

    def status(self):
        blocked = 0.0 if self.blocked_since is None else self.w.t - self.blocked_since
        return dict(t='status', **{'from': self.name}, x=round(self.x, 3), y=round(self.y, 3), z=round(self.z, 3),
                    yaw=round(self.yaw, 3), floor=self.floor, v=round(self.v, 2), soc=self.soc, state=self.state.lower(),
                    job=self.job, leg=self.leg, progress=0.0, blocked_s=round(blocked, 1), payload=None,
                    payload_temp=None, odo=0.0, charging=False, label=self.label, outdoor=self.outdoor)


# ---------------------------------------------------------------------------------------------- world
class World:
    def __init__(self, dt=0.1):
        self.t, self.dt = 0.0, dt
        self.c = campus.load()
        self.nav = self.c.nav
        self.rx, self.tx = Receiver(), Emitter(self)
        self.outbox, self.log, self.events, self.screens, self.degenerate = [], [], [], [], []
        self.robots, self.obstacles, self.script = {}, [], []
        self.lifts = {eid: SimLift(self, eid) for eid in self.c.elevators}
        self.fire_locked = False
        self.fire_doors = []
        for d in self.c.data['smart_doors']:
            if d.get('fire_door'):
                ux, uy, hw = math.cos(d['angle']), math.sin(d['angle']), d['width'] / 2
                self.fire_doors.append(((d['x'] - ux * hw, d['y'] - uy * hw), (d['x'] + ux * hw, d['y'] + uy * hw),
                                        d['floor']))
        self.t_end, self.until, self.t_status = None, None, -1.0
        old = fm.Supervisor
        fm.Supervisor = lambda: Supervisor(self)
        try:
            self.fleet = fm.Fleet()
        finally:
            fm.Supervisor = old

    # -- set-up
    def robot(self, name, node, outdoor=False):
        self.robots[name] = SimRobot(self, name, node, outdoor)
        return self.robots[name]

    def at(self, t, fn):
        self.script.append([t, fn])

    def when(self, cond, fn):
        """Run ``fn`` once, at the first step where ``cond()`` holds."""
        self.script.append([cond, fn])

    def twin(self, to, cmd, **kw):
        m = dict(t='cmd', to=to, cmd=cmd, **kw)
        if to == 'elevators':
            for lift in self.lifts.values():
                lift.handle(m)
        else:
            self.rx.q.append(protocol.encode(m))

    def run(self, t_end, until=None):
        self.t_end, self.until = t_end, until
        fm.traceback, tb = _Reraise, fm.traceback
        try:
            self.fleet.run()
        finally:
            fm.traceback = tb
        return self.t

    # -- physics helpers
    def in_doorway(self, lift):
        for r in self.robots.values():
            s, lat = lift.axis(r.x, r.y)
            if abs(s - DOOR_LINE) < R + 0.02 and abs(lat) < 0.9 and abs(r.z - lift.z) < 1.0:
                return True
        return False

    # -- one step of every controller but the fleet (the fleet runs in its own loop)
    def step(self):
        if (self.t_end is not None and self.t >= self.t_end) or (self.until and self.until()):
            return -1
        self.t = round(self.t + self.dt, 6)
        msgs, self.outbox = self.outbox, []
        for m in msgs:
            self.log.append((self.t, m))
            to, k = m.get('to'), m.get('t')
            if k == 'fleet_event':
                self.events.append((self.t, m.get('text')))
            elif to in self.robots:
                self.robots[to].handle(m)
            elif to == '*' and k == 'mode':
                for r in self.robots.values():
                    r.handle(m)
            elif to in self.lifts:
                self.lifts[to].handle(m)
        for item in list(self.script):
            when, fn = item
            if (callable(when) and when()) or (not callable(when) and self.t >= when):
                self.script.remove(item)
                fn()
        for lift in self.lifts.values():
            lift.update(self.dt)
        for r in self.robots.values():
            r.update(self.dt)
        if self.t - self.t_status >= 0.25 - 1e-9:
            self.t_status = self.t
            for r in self.robots.values():
                self.rx.q.append(protocol.encode(r.status()))
            for lift in self.lifts.values():
                self.rx.q.append(protocol.encode(lift.status()))
        return 0

    # -- checks
    def gotos(self, since=0.0):
        return [(t, m) for t, m in self.log if m.get('t') == 'goto' and t >= since]

    def fire_crossings(self, since=0.0):
        """Gotos (sent since ``since``) whose polyline passes through a fire door's opening."""
        out = []
        for t, m in self.gotos(since):
            fl = m.get('floor')
            pts = m['pts']
            for a, b in zip(pts, pts[1:]):
                for p0, p1, dfl in self.fire_doors:
                    if dfl == fl and geom.segment_distance(tuple(a), tuple(b), p0, p1) < 0.05:
                        out.append((t, m['to'], a, b))
        return out


def near(w, name, node, tol=0.3):
    r, n = w.robots[name], w.nav.nodes[node]
    return r.floor == n['floor'] and math.hypot(r.x - n['x'], r.y - n['y']) < tol


def send(w, name, goal, t=None):
    """Drive a robot to ``goal`` with the fleet's real route logic (mode to_dock with ``goal`` as its dock)."""
    b = w.fleet.bots[name]
    b.dock = goal
    assert w.fleet.start_route(b, goal, w.t if t is None else t), (name, goal)
    b.mode = 'to_dock'


def warm_up(w):
    """Let the fleet hear every robot once before a scenario starts."""
    w.run(w.t + 0.5)


# ---------------------------------------------------------------------------------------------- tests
class GotoTest(unittest.TestCase):
    """The fleet never sends a goto the robot cannot follow."""

    def setUp(self):
        self.w = World()
        self.w.robot('ALIA-01', 'F0:E1:L')
        warm_up(self.w)
        self.f, self.b = self.w.fleet, self.w.fleet.bots['ALIA-01']

    def test_already_there_is_arrived_without_a_goto(self):
        n0 = len(self.w.outbox)
        self.f.send_goto(self.b, ['F0:E1:L', 'F0:E1:L'])
        sent = self.w.outbox[n0:]
        self.assertTrue(self.b.arrived)
        self.assertIsNone(self.b.expect)
        self.assertEqual([m['t'] for m in sent], ['cancel'])

    def test_single_point_starts_from_the_pose(self):
        n0 = len(self.w.outbox)
        self.f.send_goto(self.b, ['F0:R06', 'F0:R06'])
        m = self.w.outbox[n0]
        self.assertEqual(m['t'], 'goto')
        self.assertEqual(len(m['pts']), 2)
        self.assertGreater(math.dist(m['pts'][0], m['pts'][1]), fm.MIN_LEG_M)

    def test_approach_from_the_landing_itself(self):
        n0 = len(self.w.outbox)
        self.f.approach_landing(self.b, 'F0:E1:L', 'E1')
        self.assertTrue(self.b.arrived)
        self.assertNotIn('goto', [m['t'] for m in self.w.outbox[n0:]])


class RouteZoneTest(unittest.TestCase):
    """Nobody plans to wait inside a landing zone."""

    def setUp(self):
        self.w = World()
        self.f = self.w.fleet

    def wait_node(self, start, goal):
        r = self.w.robot('ALIA-01', start)
        b = self.f.bots['ALIA-01']
        b.status = r.status()
        route = self.f.plan_route(b, goal)
        i = [k for k, it in enumerate(route) if it[0] == 'ride'][0]
        land = 'F%d:%s:L' % (route[i][2], route[i][1])
        return (route[i - 1][1][-1] if i > 0 else start), land

    def test_wait_nodes_outside_the_zone(self):
        goal = self.f.c.rooms['W5-2-WK']['nav']
        for start in ('F0:DOCTOR:D2', 'F0:R06', 'F0:E1:L', 'F0:R22', 'F0:E2:L', 'F0:DOCK1', 'F0:R05'):
            node, land = self.wait_node(start, goal)
            self.assertFalse(self.f.near_landing(node, land), (start, node))

    def test_side_node_avoids_the_landing_zone(self):
        for a, other in (('F0:R21', 'F0:R20'), ('F0:R23', 'F0:R24'), ('F1:R05', 'F1:R04')):
            ra, ro = self.w.robot('ALIA-01', a), self.w.robot('ALIA-02', other)
            ba, bo = self.f.bots['ALIA-01'], self.f.bots['ALIA-02']
            ba.status, bo.status = ra.status(), ro.status()
            side = self.f.side_node(ba, bo)
            self.assertIsNotNone(side, a)
            self.assertFalse(self.f.near_landing(side, r=fm.LANDING_CLEAR_R + 0.3), (a, side))


class BoardingBlockedTest(unittest.TestCase):
    """Blocked 25 s while boarding never ends in a deadlock."""

    def board_blocked(self, others, obstacle_s=0.0):
        w = World()
        w.robot('ALIA-01', 'F0:R05')
        goals = {'ALIA-01': 'F2:R10'}
        for name, (node, goal) in others.items():
            w.robot(name, node)
            goals[name] = goal
        warm_up(w)
        send(w, 'ALIA-01', 'F2:R10')
        for name in others:
            w.at(w.t + 1.0, lambda name=name: send(w, name, goals[name]))
        cab = w.nav.nodes['F0:E1:CAB']
        lift = w.lifts['E1']
        # a box in the cabin (0: the robot stops in the doorway; 1.1: right at the landing) for 25 s of boarding
        state = {}

        def block():
            state['t'] = w.t
            s = obstacle_s
            w.obstacles.append((cab['x'] + lift.ux * s, cab['y'] + lift.uy * s, 0, 0.3, w.t, w.t + 25.0))
        w.when(lambda: w.fleet.bots['ALIA-01'].step == 'boarding', block)
        done = lambda: all(near(w, n, g) and w.fleet.bots[n].mode == 'charging' for n, g in goals.items())  # noqa
        w.run(420.0, until=done)
        self.assertTrue(done(), [(n, w.fleet.bots[n].mode, w.fleet.bots[n].step, round(w.robots[n].x, 2),
                                  round(w.robots[n].y, 2), w.robots[n].floor) for n in goals])
        self.assertEqual(w.degenerate, [])
        self.assertTrue(any('cannot board' in e for _, e in w.events), w.events)
        self.assertIsNone(w.fleet.lifts['E1'].owner)
        return w

    def test_retreating_robot_is_queue_head(self):
        self.board_blocked({})

    def test_blocked_on_the_landing_itself(self):
        self.board_blocked({}, obstacle_s=1.1)

    def test_other_robot_queued_on_the_same_floor(self):
        w = self.board_blocked({'ALIA-02': ('F0:R07', 'F1:R10')})
        # nobody waited inside the landing zone (the queue safety net never had to push anyone out of it)
        self.assertFalse(any('needs the landing' in e for _, e in w.events), w.events)


class QueueZoneTest(unittest.TestCase):
    """A queued robot inside the head's landing zone pulls aside (safety net)."""

    def test_queued_robot_inside_the_zone(self):
        w = World()
        w.robot('ALIA-01', 'F0:R05')
        w.robot('ALIA-02', 'F0:R06')
        warm_up(w)
        f = w.fleet
        f.lifts['E1'].owner = 'ALIA-X'          # busy: both queue
        send(w, 'ALIA-01', 'F2:R10')
        b2 = f.bots['ALIA-02']
        b2.dock, b2.mode, b2.goal = 'F1:R10', 'to_dock', 'F1:R10'
        b2.route, b2.ri, b2.step = [('ride', 'E1', 0, 1, 'F0:E1:CAB', 'F1:E1:CAB'), ('drive', ['F1:E1:L', 'F1:R06',
                                                                                              'F1:R07', 'F1:R08',
                                                                                              'F1:R09', 'F1:R10'])], 0, None
        w.run(w.t + 2.0)
        self.assertEqual(f.lifts['E1'].queue, ['ALIA-01', 'ALIA-02'])
        f.lifts['E1'].owner = None
        done = lambda: near(w, 'ALIA-01', 'F2:R10') and near(w, 'ALIA-02', 'F1:R10')  # noqa
        w.run(300.0, until=done)
        self.assertTrue(done(), [(b.name, b.step, b.mode) for b in f.bots.values() if b.status])
        self.assertTrue(any('ALIA-02 waits aside: ALIA-01 needs the landing' in e for _, e in w.events), w.events)
        self.assertEqual(w.degenerate, [])


class BackOutTest(unittest.TestCase):
    """How a robot that gives its elevator up leaves. From the doorway or the landing it backs out
    slowly on the centreline (an elevator manoeuvre); an owner that gives up out on the ring drives an ordinary leg."""

    def back_out(self, place):
        """E1's owner ALIA-06 gives up on floor 0. ``place``: {robot: (node, towards node or None, metres)}."""
        w = World()
        f = w.fleet
        for name, (nid, toward, d) in place.items():
            n = w.nav.nodes[nid]
            o = w.nav.nodes[toward or nid]
            yaw = math.atan2(o['y'] - n['y'], o['x'] - n['x'])
            r = w.robot(name, nid)
            r.x, r.y, r.yaw = n['x'] + math.cos(yaw) * d, n['y'] + math.sin(yaw) * d, yaw
            f.bots[name].status = r.status()
        b = f.bots['ALIA-06']
        b.wait_node, b.step = 'F0:R05', 'approach'
        f.lifts['E1'].owner = 'ALIA-06'
        n0 = len(w.outbox)
        f.back_out(b, f.lifts['E1'], 'E1', 'F0:E1:L', 0.0)
        gotos = [m for m in w.outbox[n0:] if m['t'] == 'goto']
        self.assertEqual(len(gotos), 1)
        self.assertEqual((b.step, f.lifts['E1'].owner), ('retreat', None))
        L = w.nav.nodes['F0:E1:L']
        self.assertGreaterEqual(math.dist(gotos[0]['pts'][-1], (L['x'], L['y'])), fm.LANDING_CLEAR_R + 0.3 - 1e-6)
        return w, gotos[0]

    def xy(self, w, nid):
        return [round(w.nav.nodes[nid]['x'], 3), round(w.nav.nodes[nid]['y'], 3)]

    def test_gives_up_on_the_ring(self):
        # E1's owner gives up on its wait node R05, and the robot that held it up stands 0.6 m away towards R06: the
        # retreat to the other wait node (R07) is a drive leg at the normal speed in the keep-right lanes
        w, m = self.back_out({'ALIA-06': ('F0:R05', None, 0.0), 'ALIA-01': ('F0:R05', 'F0:R06', 0.6)})
        self.assertEqual((m['kind'], m['speed']), ('drive', 0.9))
        self.assertGreater(max(m['lanes']), 0.0)
        self.assertEqual(m['pts'][-1], self.xy(w, 'F0:R07'))

    def test_backs_out_of_the_doorway_and_off_the_landing(self):
        for pose in (('F0:E1:CAB', 'F0:E1:L', DOOR_LINE), ('F0:E1:L', None, 0.0)):
            w, m = self.back_out({'ALIA-06': pose})
            self.assertEqual((m['kind'], m['speed']), ('alight', 0.3), pose)
            self.assertEqual(set(m['lanes']), {0.0})
            self.assertEqual(m['pts'][0], self.xy(w, 'F0:E1:L'))       # over the landing first


class SearchRateTest(unittest.TestCase):
    """A search for a spot to pull into that finds none (side_path: a Dijkstra over the floor, about
    1 ms) is not repeated on every fleet step (32 ms) while a robot stays blocked. Every caller tries again after its
    own interval, and the owner's 60 s give-up on its way to the landing still fires on time."""

    DT = 0.032

    def setUp(self):
        self.w = World()
        self.f = self.w.fleet
        self.calls = []
        self.f.side_path = lambda bot, other: self.calls.append((round(self.f.t, 3), bot.name, other.name))  # no spot

    def place(self, name, node, toward=None, blocked=0.0, step=None):
        r = self.w.robot(name, node)
        if toward:
            n, o = self.w.nav.nodes[node], self.w.nav.nodes[toward]
            r.yaw = math.atan2(o['y'] - n['y'], o['x'] - n['x'])
        b = self.f.bots[name]
        b.status = dict(r.status(), blocked_s=blocked)
        b.step = step
        return b

    def ride(self, bot, step):
        bot.route, bot.ri, bot.step = [('ride', 'E1', 0, 1, 'F0:E1:CAB', 'F1:E1:CAB')], 0, step

    def run_steps(self, bot, t0, t1):
        """The fleet's 32 ms steps for ``bot`` from t0 to t1 (s); the robots do not move."""
        for k in range(int(round(t0 / self.DT)), int(round(t1 / self.DT))):
            self.f.t = k * self.DT
            self.f.advance(bot, self.f.t)

    def test_alighting_robot_blocked_by_a_driving_robot(self):
        b1 = self.place('ALIA-01', 'F1:E1:L', toward='F1:R06', blocked=9.0)    # out of the cabin, blocked
        self.place('ALIA-02', 'F1:R06', step='driving')                         # in its way, nowhere to go
        self.ride(b1, 'alighting')
        self.run_steps(b1, 0.0, 60.0)
        self.assertEqual([c[1:] for c in self.calls[:1]], [('ALIA-02', 'ALIA-01')])
        self.assertLessEqual(len(self.calls), 6)          # every 10 s (it was on every one of the 1875 steps)

    def test_queue_head_waiting_for_its_landing(self):
        b1 = self.place('ALIA-01', 'F0:R05')              # head of E1's queue
        b2 = self.place('ALIA-02', 'F0:R06')              # queued behind it, inside the landing zone
        self.ride(b1, 'queue')
        self.ride(b2, 'queue')
        self.f.lifts['E1'].queue = ['ALIA-01', 'ALIA-02']
        self.run_steps(b1, 0.0, 60.0)
        self.assertEqual([c[1:] for c in self.calls[:1]], [('ALIA-02', 'ALIA-01')])
        self.assertLessEqual(len(self.calls), 6)
        self.assertIsNone(self.f.lifts['E1'].owner)        # the head still waits for its landing

    def test_owner_blocked_on_its_way_to_the_landing(self):
        b1 = self.place('ALIA-01', 'F0:R05', toward='F0:R06', blocked=9.0)
        self.place('ALIA-02', 'F0:R06', step='driving')
        self.ride(b1, 'approach')
        b1.wait_node = 'F0:R05'
        self.f.lifts['E1'].owner = 'ALIA-01'
        gave_up = []
        self.f.back_out = lambda *a: (gave_up.append(self.f.t), fm.Fleet.back_out(self.f, *a))
        self.run_steps(b1, 0.0, 61.0)
        self.assertEqual([c[1:] for c in self.calls[:1]], [('ALIA-01', 'ALIA-02')])
        self.assertLessEqual(len([c for c in self.calls if c[0] <= 60.0]), 10)   # every 6 s
        # the failed searches do not push the 60 s give-up back: free the elevator, wait outside, queue again
        self.assertEqual(len(gave_up), 1)
        self.assertTrue(fm.APPROACH_GIVE_UP_S < gave_up[0] < fm.APPROACH_GIVE_UP_S + 0.1, gave_up)
        self.assertIsNone(self.f.lifts['E1'].owner)


class FireAlarmTest(unittest.TestCase):
    """Robots in elevators get out on floor 0 and park; all_clear resumes."""

    def alarm_during(self, step, start, task_from, task_to, extra=None, floor=0, block_s=0.0):
        w = World()
        w.robot('ALIA-01', start)
        w.robot('ALIA-02', 'F0:DOCK2').soc = 0.3      # charging on its dock (gets no task): keeps that spot
        warm_up(w)
        f = w.fleet
        f.bots['ALIA-02'].mode = 'charging'
        task = Task('linen', task_from, task_to, 'Test task', created_sim=w.t)
        f.add(task)
        b = f.bots['ALIA-01']
        cond = (lambda: b.step == step and (extra is None or extra(w)))
        state = {}

        def alarm():
            state['t'], state['phase'], state['floor'] = w.t, b.phase, w.robots['ALIA-01'].floor
            w.fire_locked = True
            for to in ('fleet', 'elevators'):
                w.twin(to, 'alarm', kind='fire', room='W5-1-03', zone='W5', floor=1)
            if block_s:                     # something on the landing keeps the robot inside the cabin
                lift = w.lifts[b.route[b.ri][1]]
                w.obstacles.append((lift.cx + lift.ux * 1.3, lift.cy + lift.uy * 1.3, state['floor'], 0.3, w.t,
                                    w.t + block_s))
        w.when(cond, alarm)
        w.run(400.0, until=lambda: 't' in state and w.t > state['t'] + 120.0)
        self.assertIn('t', state, 'the robot never reached step %s' % step)
        self.assertEqual(b.mode, 'parked', (b.mode, b.step, b.route))
        self.assertEqual(f.bots['ALIA-02'].mode, 'parked')
        self.assertEqual(w.robots['ALIA-01'].floor, floor)
        self.assertTrue(all(lf.owner is None for lf in f.lifts.values()), {k: lf.owner for k, lf in f.lifts.items()})
        self.assertEqual(w.fire_crossings(state['t']), [])
        self.assertEqual(task.state, 'queued')
        # all clear: the task is done after all
        w.fire_locked = False
        w.twin('fleet', 'all_clear')
        w.twin('elevators', 'all_clear')
        w.run(w.t + 400.0, until=lambda: task.state == 'done')
        self.assertEqual(task.state, 'done', (b.mode, b.step, b.phase, b.route))
        self.assertEqual(w.degenerate, [])
        return w, state

    def test_riding_up_to_its_pickup(self):
        # pickup upstairs: the recall takes the cabin back down; the robot gets out on floor 0 and parks there
        w, state = self.alarm_during('riding', 'F0:DOCK1', 'F2:SUPPLY_N:IN1', 'F0:LAUNDRY:IN1',
                                     extra=lambda w: any(1.0 < lf.z < 3.0 for lf in w.lifts.values()))
        self.assertEqual(state['phase'], 'to_pickup')

    def test_boarding_inside_the_cabin(self):
        self.alarm_during('boarding', 'F2:R10', 'F0:LAUNDRY:IN1', 'F1:SUPPLY_N:IN1',
                          extra=lambda w: w.fleet.cabin_of(w.fleet.bots['ALIA-01']) is not None)

    def test_boarding_at_the_door(self):
        # not in the cabin yet: it backs off and parks on its own floor
        self.alarm_during('boarding', 'F2:R10', 'F0:LAUNDRY:IN1', 'F1:SUPPLY_N:IN1', floor=2)

    def test_alighting(self):
        # the elevator lets a robot getting out through first (its hold): it gets out upstairs and parks there
        w, state = self.alarm_during('alighting', 'F0:DOCK1', 'F0:LAUNDRY:IN1', 'F2:SUPPLY_N:IN1', floor=2)
        self.assertEqual(state['phase'], 'to_dropoff')

    def test_alighting_held_in_the_cabin(self):
        # something keeps it in the cabin past the 20 s grace: the recall takes it down, out on floor 0, parks there
        w, state = self.alarm_during('alighting', 'F0:DOCK1', 'F0:LAUNDRY:IN1', 'F2:SUPPLY_N:IN1', floor=0,
                                     block_s=30.0)
        self.assertEqual(state['phase'], 'to_dropoff')


class ParkingTest(unittest.TestCase):
    """Alarm parking with the fire doors locked."""

    @classmethod
    def setUpClass(cls):
        cls.w = World()
        cls.f = cls.w.fleet

    def park(self, placements, zone='W5', floor=1):
        w, f = self.w, self.f
        w.robots = {}
        for b in f.bots.values():
            b.status, b.route, b.ri, b.step, b.mode, b.task = {}, [], 0, None, 'idle', None
        for name, node in placements.items():
            r = w.robot(name, node, outdoor=f.bots[name].outdoor)
            f.bots[name].status = r.status()
        f.alarm = None
        f.start_alarm(dict(kind='fire', zone=zone, floor=floor), 0.0)
        out = {}
        for name in placements:
            b = f.bots[name]
            nodes = [n for it in b.route if it[0] == 'drive' for n in it[1]]
            out[name] = (b.mode, b.goal if b.mode == 'to_park' else None, nodes)
        f.end_alarm(1.0)
        w.outbox = []
        return out

    def test_no_route_through_a_locked_fire_door(self):
        fe = self.f.fire_edges
        self.assertEqual(len(fe), 19)
        for zone, floor in (('W5', 1), ('W1', 0), ('W3', 2)):
            for nid, n in self.f.nav.nodes.items():
                if n['kind'] in ('outdoor', 'elevator_cabin'):
                    continue
                mode, goal, nodes = self.park({'ALIA-01': nid}, zone, floor)['ALIA-01']
                self.assertIn(mode, ('to_park', 'parked'), nid)
                pairs = set(zip(nodes, nodes[1:]))
                self.assertFalse(pairs & fe or {(b, a) for a, b in pairs} & fe, (nid, nodes))
                if goal:
                    self.assertEqual(self.f.nav.nodes[goal]['floor'], n['floor'])
                    in_fire = self.f.nav.nodes[goal]['zone'] == zone and n['floor'] == floor
                    if in_fire:      # only a robot shut in that wing parks in it
                        self.assertEqual(n['zone'], zone, (nid, goal))

    def test_one_robot_per_spot(self):
        groups = [['F0:KITCHEN:PICK', 'F0:KITCHEN:PICK2', 'F0:KITCHEN:PICK3', 'F0:KITCHEN:LANE1', 'F0:R26', 'F0:R27'],
                  ['F0:RECEPTION', 'F0:FOYER:IN2', 'F0:R22', 'F0:R23', 'F0:R21', 'F0:E2:L'],
                  ['F1:R05', 'F1:R06', 'F1:R07', 'F1:E1:L', 'F1:STAFF:D2', 'F1:R08']]
        for g in groups:
            res = self.park({'ALIA-0%d' % (i + 1): n for i, n in enumerate(g)})
            goals = [v[1] for v in res.values() if v[1]]
            self.assertEqual(len(goals), len(set(goals)), res)

    def test_rover_stays_outdoors(self):
        station = self.f.c.pois['parcel_station']
        for node in ('OUT:PARCEL', 'F0:ENTRANCE:OUT', 'F0:RECEPTION'):
            mode, goal, nodes = self.park({'ALIA-R1': node})['ALIA-R1']
            self.assertEqual((mode, goal), ('to_park', station), node)
            self.assertFalse([n for n in nodes if self.f.nav.nodes[n]['kind'] == 'ring'], nodes)


class PowerCutTest(unittest.TestCase):
    """Robots committed to E2 plan again on a power cut; E2 works again after the grid returns."""

    def test_power_cut_and_restore(self):
        w = World()
        w.robot('ALIA-01', 'F1:R21')          # becomes E2's owner and waits upstairs on the landing
        w.robot('ALIA-02', 'F0:R23')          # queued for E2 on floor 0
        w.robot('ALIA-03', 'F2:R23')          # queued for E2 on floor 2
        w.lifts['E2'].z = 2 * FLOOR_H          # the cabin is upstairs and busy
        warm_up(w)
        f = w.fleet
        f.lifts['E2'].owner = 'ALIA-X'
        goals = {'ALIA-01': 'F0:R24', 'ALIA-02': 'F2:R20', 'ALIA-03': 'F1:R24'}
        send(w, 'ALIA-01', goals['ALIA-01'])
        w.run(w.t + 0.5)
        for n in ('ALIA-02', 'ALIA-03'):
            send(w, n, goals[n])
        w.run(w.t + 3.0)
        self.assertEqual(f.lifts['E2'].queue, ['ALIA-01', 'ALIA-02', 'ALIA-03'])
        f.lifts['E2'].owner = None
        cut = {}

        def power_cut():
            cut['t'] = w.t
            for to in ('fleet', 'elevators'):
                w.twin(to, 'power', grid=False)
        b1 = f.bots['ALIA-01']
        w.when(lambda: b1.step == 'approach' and b1.arrived, power_cut)
        done = lambda: all(near(w, n, g) for n, g in goals.items())  # noqa
        w.run(400.0, until=done)
        self.assertIn('t', cut)
        self.assertTrue(done(), [(b.name, b.step, b.route[b.ri:b.ri + 1]) for b in f.bots.values() if b.status])
        self.assertFalse(f.power_ok)
        self.assertIsNone(f.lifts['E2'].owner)
        self.assertEqual(f.lifts['E2'].queue, [])
        self.assertFalse([m for t, m in w.log if t > cut['t'] + 0.5 and m.get('t') == 'call' and m.get('to') == 'E2'])
        # grid back: E2 closes its doors and takes the next robot up again
        for to in ('fleet', 'elevators'):
            w.twin(to, 'power', grid=True)
        w.run(w.t + 1.0)
        t0 = w.t
        send(w, 'ALIA-01', 'F2:R23')
        w.run(w.t + 300.0, until=lambda: near(w, 'ALIA-01', 'F2:R23'))
        self.assertTrue(near(w, 'ALIA-01', 'F2:R23'), (b1.step, b1.route))
        self.assertTrue(any(m.get('to') == 'E2' and m.get('t') == 'call' for t, m in w.log if t > t0))
        self.assertEqual(w.degenerate, [])

    def test_owner_calls_a_cabin_left_open_on_another_floor(self):
        # E2 stands open on floor 0 without a hold (restored without closing its doors): the owner upstairs calls again
        w = World()
        w.robot('ALIA-01', 'F1:R21')
        lift = w.lifts['E2']
        lift.hold_until = None
        warm_up(w)
        f = w.fleet
        send(w, 'ALIA-01', 'F0:R24')
        lift.mode = 'out_of_service'           # ignores the first call ...
        w.run(w.t + 8.0, until=lambda: f.bots['ALIA-01'].step == 'approach' and f.bots['ALIA-01'].arrived)
        lift.mode = 'normal'                   # ... and is back in service without closing its doors
        w.run(w.t + 120.0, until=lambda: near(w, 'ALIA-01', 'F0:R24'))
        self.assertTrue(near(w, 'ALIA-01', 'F0:R24'), (f.bots['ALIA-01'].step,))


class ScheduleJumpTest(unittest.TestCase):
    """A clock jump on the same date does not release every round it passed over."""

    def test_same_day_jumps(self):
        c = campus.load()
        s = Schedule(c)
        day = '2026-06-21'
        self.assertEqual(s.update(6.5, day, 0.0, '06:30', 30, 0), [])
        self.assertEqual([t for t in s.update(23.0, day, 1.0, '23:00', 30, 1) if t.kind != 'water'], [])
        self.assertEqual([t for t in s.update(7.0, day, 2.0, '07:00', 30, 2)], [])
        meals = [t for t in s.update(7.3, day, 3.0, '07:18', 30, 2) if t.kind == 'meal']
        self.assertEqual(len(meals), len(c.rooms_of_kind('common')))         # breakfast again after the jump back
        # the normal catch-up without a jump (e.g. after an alarm) still delivers what was postponed
        s2 = Schedule(c)
        s2.update(17.0, day, 0.0, '17:00', 30, 5)
        self.assertTrue(any(t.kind == 'meal' for t in s2.update(19.0, day, 9.0, '19:00', 30, 5)))
        # without an epoch (an older twin) nothing changes
        s3 = Schedule(c)
        s3.update(6.5, day, 0.0, '06:30', 30)
        self.assertGreater(len(s3.update(23.0, day, 1.0, '23:00', 30)), 100)

    def test_fleet_reads_the_epoch(self):
        w = World()
        f = w.fleet
        env = dict(t='env', **{'from': 'twin'}, scale=30)
        w.rx.q.append(protocol.encode(dict(env, clock='2026-06-21T06:30:00', hour=6.5, epoch=0)))
        w.run(1.0)
        w.rx.q.append(protocol.encode(dict(env, clock='2026-06-21T23:00:00', hour=23.0, epoch=1)))
        w.run(3.0)
        self.assertEqual(f.epoch, 1)
        self.assertEqual([tk for tk in f.tasks if tk.kind != 'water'], [])     # forward: no burst
        w.rx.q.append(protocol.encode(dict(env, clock='2026-06-21T07:00:00', hour=7.0, epoch=2)))
        w.run(5.0)
        self.assertEqual([tk for tk in f.tasks if tk.kind != 'water'], [])     # back: nothing yet
        for k, hour in enumerate((7.3, 7.4, 7.5)):
            w.rx.q.append(protocol.encode(dict(env, clock='2026-06-21T07:%02d:00' % (18 + 6 * k), hour=hour, epoch=2)))
            w.run(w.t + 2.0)
        meals = [tk for tk in f.tasks if tk.kind == 'meal']
        self.assertEqual(len(meals), len(f.c.rooms_of_kind('common')))        # breakfast again, once


class ContractTest(unittest.TestCase):
    def test_riding_icon_kpi_and_night_mode(self):
        w = World()
        w.robot('ALIA-01', 'F0:R05')
        warm_up(w)
        f = w.fleet
        send(w, 'ALIA-01', 'F1:R10')
        w.run(200.0, until=lambda: near(w, 'ALIA-01', 'F1:R10'))
        icons = {text.split(' ')[0]: icon for _, _, text, icon in w.screens}
        self.assertEqual(icons.get('Riding'), 'riding')
        self.assertEqual(icons.get('Waiting'), 'elevator')
        for k in range(35):                                        # the full counts beyond the 30-entry list
            f.tasks.append(Task('meds', 'F0:PHARMACY:D1', 'F1:NURSE_E:D1', 'Meds %d' % k, needs_approval=k < 20))
        n0 = len(w.outbox)
        f.publish(w.t)
        msg = [m for m in w.outbox[n0:] if m['t'] == 'fleet'][-1]
        self.assertEqual(len(msg['tasks']['queue']), 30)
        self.assertEqual((msg['kpi']['queue_len'], msg['kpi']['queued'], msg['kpi']['approvals_pending']), (35, 15, 20))
        del f.tasks[-35:]
        f.start_alarm(dict(kind='fire', zone='W5', floor=1), w.t)  # no mode broadcast during an alarm
        n0 = len(w.outbox)
        f.command(dict(cmd='night_mode', on=True), w.t)
        self.assertTrue(f.night)
        self.assertNotIn('mode', [m['t'] for m in w.outbox[n0:]])
        f.end_alarm(w.t)
        self.assertEqual([m['mode'] for m in w.outbox[n0:] if m['t'] == 'mode'], ['night'])


if __name__ == '__main__':
    unittest.main()
