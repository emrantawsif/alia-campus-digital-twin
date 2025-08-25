"""Robot and elevator regression tests, driven offline: the real AliaBot and Elevator classes and elevator.main() run
on fake Webots devices (unicycle robot, P-loop motors), so no Webots is needed.

    python -m unittest tests.test_robot_review -v
"""

import contextlib
import importlib.util
import io
import json
import math
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))

# alia_bot imports Webots' controller module at import time, elevator.main() when it runs: give them a stub
# (keep one another test module may have installed, it only needs what it already has)
_ctl = sys.modules.get('controller')
if _ctl is None:
    _ctl = sys.modules['controller'] = types.SimpleNamespace()
for _name in ('Supervisor', 'Robot'):
    if not hasattr(_ctl, _name):
        setattr(_ctl, _name, object)


def _load(rel, name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, *rel.split('/')))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ab = _load('controllers/alia_bot/alia_bot.py', 'alia_bot_under_test')
em = _load('controllers/elevator/elevator.py', 'elevator_under_test')
INF = float('inf')
DT = 0.032


# ---------------------------------------------------------------- fake devices
class _Dev:
    """Any device method that only configures (enable, setPosition, drawText, ...) does nothing."""

    def __getattr__(self, k):
        return lambda *a, **kw: None


class _Motor(_Dev):
    def __init__(self):
        self.v = 0.0

    def setVelocity(self, v):
        self.v = v


class _Value(_Dev):
    def __init__(self, fn):
        self.fn = fn

    def getValue(self):
        return self.fn()

    def getValues(self):
        return self.fn()

    def getRollPitchYaw(self):
        return self.fn()


class _Lidar(_Dev):
    def __init__(self):
        self.period = 0

    def enable(self, p):
        self.period = p

    def disable(self):
        self.period = 0

    def getFov(self):
        return 4.18879

    def getHorizontalResolution(self):
        return 240

    def getMaxRange(self):
        return 8.0

    def getMinRange(self):
        return 0.08

    def getRangeImage(self):
        if self.period <= 0:
            raise ValueError('NULL pointer access (lidar disabled)')
        return [INF] * 240               # nothing around

    def isPointCloudEnabled(self):
        return False


class _Radio(_Dev):
    def __init__(self, clock):
        self.q, self.sent, self.clock = [], [], clock

    def getQueueLength(self):
        return len(self.q)

    def getBytes(self):
        return self.q[0]

    def nextPacket(self):
        self.q.pop(0)

    def getChannel(self):
        return 1

    def send(self, data):
        m = json.loads(data.decode('utf-8'))
        m['_t'] = self.clock()
        self.sent.append(m)


class FakeBot:
    """Unicycle robot under alia_bot (wheel radius 0.08 m, track 0.42 m)."""

    def __init__(self, x=0.0, y=0.0, yaw=0.0):
        self.x, self.y, self.yaw, self.t, self.custom = x, y, yaw, 0.0, ''
        self.ml, self.mr, self.enc = _Motor(), _Motor(), [0.0, 0.0]
        self.radio = _Radio(lambda: self.t)
        self.devs = {'left wheel motor': self.ml, 'right wheel motor': self.mr,
                     'left wheel sensor': _Value(lambda: self.enc[0]),
                     'right wheel sensor': _Value(lambda: self.enc[1]),
                     'gps': _Value(lambda: [self.x, self.y, 0.1]),
                     'inertial unit': _Value(lambda: [0.0, 0.0, self.yaw]),
                     'lidar': _Lidar(), 'emitter': self.radio, 'receiver': self.radio, 'screen': None,
                     'status led': None}
        self.bot = ab.AliaBot(self, ['--dock=DOCK1', '--battery=0.8'])
        self.bot.note_blocked = lambda now: None          # never write into the project's data/logs

    def getBasicTimeStep(self):
        return 32.0

    def getName(self):
        return 'ALIA-T'

    def getTime(self):
        return self.t

    def getDevice(self, n):
        return self.devs.get(n)

    def getCustomData(self):
        return self.custom

    def send(self, **msg):
        msg.setdefault('to', 'ALIA-T')
        self.radio.q.append(json.dumps(msg).encode('utf-8'))

    def goto(self, leg, pts, kind='drive', heading=None, job=7, speed=0.9, lanes=None):
        self.send(t='goto', job=job, leg=leg, pts=[list(p) for p in pts], lanes=lanes or [0.0] * len(pts),
                  final_heading=heading, kind=kind, speed=speed, label='Test leg')

    def run(self, seconds, until=None):
        for _ in range(int(round(seconds / DT))):
            wl, wr = self.ml.v, self.mr.v
            self.enc[0] += wl * DT
            self.enc[1] += wr * DT
            v, w = 0.04 * (wl + wr), 0.08 * (wr - wl) / 0.42
            self.x += v * math.cos(self.yaw + 0.5 * w * DT) * DT
            self.y += v * math.sin(self.yaw + 0.5 * w * DT) * DT
            self.yaw = (self.yaw + w * DT + math.pi) % (2.0 * math.pi) - math.pi
            self.t = round(self.t + DT, 6)
            self.bot.tick()
            if until is not None and until():
                return True
        return False

    def arrivals(self):
        return [(m['job'], m['leg']) for m in self.radio.sent if m.get('t') == 'arrived']

    def status(self):
        return [m for m in self.radio.sent if m.get('t') == 'status'][-1]


class _PMotor(_Dev):
    """Webots position control without physics: Vc = P * (target - pos), clamped by the velocity limit."""

    def __init__(self, vmax, pos=0.0):
        self.vmax, self.vel, self.kp, self.target, self.pos = vmax, vmax, 10.0, None, pos

    def setPosition(self, p):
        self.target = p

    def setVelocity(self, v):
        self.vel = v

    def setControlPID(self, p, i, d):
        self.kp = p

    def getMaxVelocity(self):
        return self.vmax

    def step(self):
        if self.target is not None:
            self.pos += max(-self.vel, min(self.vel, self.kp * (self.target - self.pos))) * DT


class FakeElevator:
    """PhysicsElevator robot (3 floors) for the Elevator class and for elevator.main()."""

    def __init__(self, name='E1', start_floor=0, script=None, t_end=60.0):
        self.name, self.t, self.t_end, self.script = name, 0.0, t_end, script
        self.radio = _Radio(lambda: self.t)
        self.m = {'cabin motor': _PMotor(1.5, 3.2 * start_floor)}
        for i in range(3):
            self.m['door motor %d' % i] = _PMotor(0.8)
        self.elev = None
        self.log = []                    # (t, state, doors, levelled floor) on every change

    def getName(self):
        return self.name

    def getBasicTimeStep(self):
        return 32.0

    def getTime(self):
        return self.t

    def getDevice(self, n):
        if n in ('elevator emitter', 'elevator receiver'):
            return self.radio
        if n in self.m:
            return self.m[n]
        return _Value(lambda m=self.m[n.replace('sensor', 'motor')]: m.pos)

    def send(self, **msg):
        self.radio.q.append(json.dumps(msg).encode('utf-8'))

    def watch(self, elev):
        key = (elev.state, tuple(elev.door_state(i) for i in range(3)), elev.levelled_floor())
        if not self.log or self.log[-1][1:] != key:
            self.log.append((self.t,) + key)

    def step(self, ms=32):
        for mot in self.m.values():
            mot.step()
        self.t = round(self.t + DT, 6)
        if self.script is not None:
            self.script(self)
        return -1 if self.t >= self.t_end else 0

    def statuses(self):
        return [s for s in self.radio.sent if s.get('t') == 'elevator']


class _Watched(em.Elevator):
    """The real Elevator; records every state / door change for the assertions."""

    def update(self):
        super().update()
        self.robot.elev = self
        self.robot.watch(self)


def run_main(fake, args=()):
    """Run the real elevator.main() loop on `fake` until its t_end."""
    saved = (sys.argv, _ctl.Robot, em.Elevator)
    sys.argv = ['elevator', '--floors=0,3.2,6.4', '--door-travel=1.15', '--id=%s' % fake.name] + list(args)
    _ctl.Robot = lambda: fake
    em.Elevator = _Watched
    try:
        em.main()
    finally:
        sys.argv, _ctl.Robot, em.Elevator = saved
    return fake


# ---------------------------------------------------------------- robot
L = (3.923, 9.47)        # F0:E1:L, the landing in front of E1 (heading 4.3197 faces the cabin)
CAB = (3.081, 7.437)     # F0:E1:CAB
H_L = 4.3197


class GotoTest(unittest.TestCase):
    def test_degenerate_goto_arrives_for_the_new_leg(self):
        """[L, L] while standing on L (after a retreat) must not raise and leave the old leg."""
        r = FakeBot(L[0] + 0.002, L[1], yaw=H_L - 0.8)
        r.goto(1, [L, CAB], kind='board', speed=0.3)
        r.run(0.3)
        old = r.bot.tracker
        x, y = r.bot.x, r.bot.y
        r.goto(3, [L, L], heading=H_L)
        self.assertTrue(r.run(15.0, until=lambda: bool(r.arrivals())))
        self.assertEqual(r.arrivals(), [(7, 3)])
        self.assertIsNot(r.bot.tracker, old)
        self.assertLess(r.bot.tracker.plan.length, 0.06)          # the turn-on-the-spot stub, not the board leg
        self.assertEqual((r.bot.job, r.bot.leg, r.bot.kind), (7, 3, 'drive'))
        self.assertLess(math.hypot(r.bot.x - x, r.bot.y - y), 0.02)
        self.assertLess(abs(math.remainder(r.bot.yaw - H_L, 2 * math.pi)), 0.01)   # turned to final_heading
        r.run(10.0)
        self.assertEqual(r.arrivals(), [(7, 3)])                   # the old board leg never finishes
        self.assertLess(math.hypot(r.bot.x - L[0], r.bot.y - L[1]), 0.03)

    def test_goto_a_few_cm_away_drives_there(self):
        r = FakeBot(L[0] + 0.11, L[1], yaw=0.0)
        r.goto(2, [L, L])
        self.assertTrue(r.run(20.0, until=lambda: bool(r.arrivals())))
        self.assertEqual(r.arrivals(), [(7, 2)])
        self.assertLess(math.hypot(r.bot.x - L[0], r.bot.y - L[1]), 0.02)

    def test_plan_error_stops_and_reports_blocked(self):
        """A goto that cannot be planned stops the old leg and reports blocked (the fleet re-plans on it)."""
        r = FakeBot(0.0, 0.0)
        r.goto(1, [(0.0, 0.0), (10.0, 0.0)])
        r.run(1.5)
        self.assertGreater(r.bot.x, 0.1)
        for bad in ([('a', 0.0), (3.0, 0.0)], []):
            r.send(t='goto', job=7, leg=2, pts=bad, kind='drive', label='bad')
            with contextlib.redirect_stderr(io.StringIO()):          # the robot prints the planning error
                r.run(0.1)
            x = r.bot.x
            r.run(2.0)
            self.assertIsNone(r.bot.tracker)
            self.assertEqual((r.ml.v, r.mr.v), (0.0, 0.0))
            self.assertLess(abs(r.bot.x - x), 0.02)
            st = r.status()
            self.assertEqual(st['state'], 'blocked')
            self.assertGreater(st['blocked_s'], 1.5)
            self.assertEqual((st['job'], st['leg']), (7, 2))
            self.assertEqual(r.arrivals(), [])
        r.goto(4, [(r.bot.x, 0.0), (r.bot.x + 1.0, 0.0)])          # the re-plan's next goto runs normally
        self.assertTrue(r.run(15.0, until=lambda: bool(r.arrivals())))
        self.assertEqual(r.arrivals(), [(7, 4)])
        self.assertEqual(r.status()['blocked_s'], 0.0)

    def test_plan_error_on_an_alight_leg_reads_alighting(self):
        """protocol.py: on an alight leg the failed goto is reported as state 'alighting' with a growing blocked_s."""
        r = FakeBot(CAB[0], CAB[1], yaw=math.atan2(L[1] - CAB[1], L[0] - CAB[0]))
        r.send(t='goto', job=7, leg=5, pts=[['x', 0.0], list(L)], kind='alight', label='bad')
        with contextlib.redirect_stderr(io.StringIO()):
            r.run(2.0)
        st = r.status()
        self.assertIsNone(r.bot.tracker)
        self.assertEqual((st['state'], st['job'], st['leg']), ('alighting', 7, 5))
        self.assertGreater(st['blocked_s'], 1.5)
        self.assertEqual(r.arrivals(), [])


class RobotStateTest(unittest.TestCase):
    def test_riding_icon(self):
        """After boarding the robot reports riding, whichever icon the 'Riding' screen has."""
        for icon in ('riding', 'elevator'):
            r = FakeBot(L[0], L[1], yaw=H_L)
            r.goto(1, [L, CAB], kind='board', speed=0.3)
            self.assertTrue(r.run(30.0, until=lambda: bool(r.arrivals())))
            r.send(t='screen', text='Riding E1 to floor 2', icon=icon)
            r.run(1.0)
            self.assertEqual(r.status()['state'], 'riding', icon)
            self.assertEqual(r.bot.display_state(r.bot.state), 'RIDING')
        r = FakeBot(0.0, 0.0)
        r.send(t='screen', text='Waiting for E1', icon='elevator')
        r.run(0.5)
        self.assertEqual(r.status()['state'], 'waiting_elevator')
        r.send(t='screen', text='Riding E1 to floor 1', icon='riding')     # re-planned inside the cabin
        r.run(0.5)
        self.assertEqual(r.status()['state'], 'riding')

    def test_alight_leg_ends_facing_out(self):
        """No turn to the landing heading (it faces the cabin) at the end of an alight leg."""
        r = FakeBot(CAB[0], CAB[1], yaw=math.atan2(L[1] - CAB[1], L[0] - CAB[0]))
        r.goto(1, [CAB, L], kind='alight', heading=H_L, speed=0.3)
        r.run(0.1)
        self.assertIsNone(r.bot.plan.final_heading)
        self.assertTrue(r.run(20.0, until=lambda: bool(r.arrivals())))
        self.assertLess(r.t, 10.0)
        self.assertLess(abs(math.remainder(r.bot.yaw - (H_L - math.pi), 2 * math.pi)), 0.2)

    def test_alarm_label_is_reset_by_the_all_clear(self):
        """The all clear resets the 'ALARM' label and the 'parked' overlay; a label set during the alarm stays."""
        r = FakeBot(0.0, 0.0)
        r.send(t='mode', to='*', mode='alarm')
        r.run(0.3)
        self.assertEqual(r.bot.label, 'ALARM')
        r.send(t='mode', to='*', mode='normal')
        r.run(0.5)
        self.assertEqual(r.status()['label'], 'Bereit')
        r.send(t='mode', to='*', mode='alarm')
        r.goto(1, [(0.0, 0.0), (1.0, 0.0)])                         # parks during the alarm
        self.assertTrue(r.run(15.0, until=lambda: bool(r.arrivals())))
        self.assertEqual(r.bot.overlay, 'parked')
        r.send(t='mode', to='*', mode='night')
        r.run(0.3)
        self.assertEqual(r.bot.label, 'Test leg')                   # a label set during the alarm stays
        self.assertIsNone(r.bot.overlay)


class LidarGateTest(unittest.TestCase):
    def gate(self, custom, env=None):
        old = os.environ.pop('ALIA_LIDAR_GATE', None)
        if env is not None:
            os.environ['ALIA_LIDAR_GATE'] = env
        try:
            r = FakeBot()
        finally:
            os.environ.pop('ALIA_LIDAR_GATE', None)
            if old is not None:
                os.environ['ALIA_LIDAR_GATE'] = old
        r.run(2.0)
        r.custom = custom(r.t)
        return r.bot.lidar_gate_open()

    def test_hint_freshness(self):
        """Only a fresh 'sense=0;t=' stamp (0..0.5 s old) closes the gate."""
        self.assertFalse(self.gate(lambda t: 'sense=0;t=%.3f' % (t - 0.13)))
        self.assertFalse(self.gate(lambda t: 'sense=0;t=%.3f' % t))
        self.assertTrue(self.gate(lambda t: 'sense=0;t=%.3f' % (t - 0.6)))       # stale (writer stopped)
        self.assertTrue(self.gate(lambda t: 'sense=0;t=%.3f' % (t + 30.0)))      # saved before a reset
        self.assertTrue(self.gate(lambda t: 'sense=0'))                           # no stamp (old world)
        self.assertTrue(self.gate(lambda t: 'sense=0;t=x'))
        self.assertTrue(self.gate(lambda t: ''))
        self.assertTrue(self.gate(lambda t: 'sense=1'))
        self.assertTrue(self.gate(lambda t: 'sense=0;t=%.3f' % t, env='0'))      # ALIA_LIDAR_GATE=0

    def test_elevator_legs_always_scan(self):
        r = FakeBot(L[0], L[1], yaw=H_L)
        r.goto(1, [L, CAB], kind='board', speed=0.3)
        r.run(0.1)
        r.custom = 'sense=0;t=%.3f' % r.t
        self.assertTrue(r.bot.lidar_gate_open())


class DockLegTest(unittest.TestCase):
    def test_dock_leg_is_slow_only_on_the_pad_approach(self):
        """The drive home keeps the drive limits; only the last 1.5 m to the pad are slow."""
        from aliatwin import campus
        c = campus.load()
        nav = c.nav
        path, _ = nav.plan(c.rooms['W3-0-WK']['nav'], 'F0:DOCK3')
        pts = [(round(nav.nodes[n]['x'], 3), round(nav.nodes[n]['y'], 3)) for n in path]
        r = FakeBot(pts[0][0], pts[0][1])
        r.goto(1, pts, kind='dock', heading=nav.nodes['F0:DOCK3']['heading'],
               lanes=[round(x, 2) for x in nav.lanes(path)])
        r.run(0.05)
        p, tr = r.bot.plan, r.bot.tracker
        self.assertGreater(p.length, 30.0)
        self.assertEqual(tr.v_max, 0.9)
        self.assertEqual(p.warnings, [])
        far = [p.v_profile[j] for j in range(len(p.s)) if p.length - p.s[j] > 5.0]
        near = [p.v_profile[j] for j in range(len(p.s)) if p.length - p.s[j] < 1.4]
        self.assertGreater(max(far), 0.85)
        self.assertLessEqual(max(near), 0.3 + 1e-9)
        # the elevator manoeuvres stay slow all the way
        r = FakeBot(L[0], L[1], yaw=H_L)
        r.goto(2, [L, CAB], kind='board', speed=0.9)
        r.run(0.05)
        self.assertEqual(r.bot.tracker.v_max, 0.3)

    def test_dock_leg_stops_on_the_pad(self):
        pad = (17.75, 4.3)                                            # F0:DOCK3, heading 0 (into the charger)
        r = FakeBot(12.0, 4.3, yaw=0.0)
        r.goto(1, [(12.0, 4.3), (15.5, 4.3), pad], kind='dock', heading=0.0)
        self.assertTrue(r.run(30.0, until=lambda: bool(r.arrivals())))
        self.assertLess(math.hypot(r.bot.x - pad[0], r.bot.y - pad[1]), 0.02)
        self.assertLess(r.t, 15.0)                                    # 5.75 m at 0.3 m/s all the way: > 19 s


# ---------------------------------------------------------------- elevator
class RecallTest(unittest.TestCase):
    """Elevator.recall(0) from every state: finish nothing, no door opens on the way, the
    cabin ends at floor 0 with its doors open."""

    def recall_from(self, trigger, start_floor=0, call=2, fault=False, open_first=False):
        fake = FakeElevator(start_floor=start_floor)
        elev = _Watched(fake, [0.0, 3.2, 6.4], start_floor=start_floor)
        if open_first:
            elev.open_door(start_floor)
            while elev.door_state(start_floor) != 'open':
                fake.step()
                elev.update()
        if fault:
            elev._fault('test fault')
        else:
            elev.goto(call)
        t_recall = None
        for _ in range(int(60.0 / DT)):
            fake.step()
            if t_recall is None and (fault or trigger(elev)):
                state = elev.state
                self.assertTrue(elev.recall(0))
                t_recall = fake.t
            elev.update()
            if t_recall is not None and elev.state == elev.IDLE and elev.door_state(0) == 'open' \
                    and elev.levelled_floor() == 0:
                break
        self.assertIsNotNone(t_recall)
        after = [row for row in fake.log if row[0] >= t_recall]
        opened = sorted(set(i for row in after for i in (1, 2) if row[2][i] in ('opening', 'open')))
        self.assertEqual(opened, [], (state, after))
        self.assertEqual((elev.state, elev.levelled_floor(), elev.door_state(0)), ('idle', 0, 'open'), state)
        return fake.t - t_recall

    def test_recall_from_every_state(self):
        e = em.Elevator
        cases = [
            ('moving 0->2', dict(trigger=lambda el: el.state == e.MOVING and el.z() > 1.0)),
            ('closing at 0', dict(trigger=lambda el: el.state == e.CLOSING)),
            ('levelling at 2', dict(trigger=lambda el: el.state == e.LEVELLING)),
            ('opening at 2', dict(trigger=lambda el: el.state == e.OPENING)),
            ('idle at 2, open', dict(trigger=lambda el: el.state == e.IDLE and el.levelled_floor() == 2
                                     and el.door_state(2) == 'open')),
            ('moving 2->0', dict(trigger=lambda el: el.state == e.MOVING, start_floor=2, call=0)),
            ('idle at 0, open', dict(trigger=lambda el: el.state == e.IDLE and el.door_state(0) == 'open', call=0)),
            ('fault at 1', dict(trigger=None, start_floor=1, fault=True)),
        ]
        for label, kw in cases:
            with self.subTest(label):
                took = self.recall_from(**kw)
                self.assertLess(took, 25.0, label)
        # doors closing at floor 0 for a trip up: the old recall rode to floor 2, opened there and came back (27 s)
        self.assertLess(self.recall_from(trigger=lambda el: el.state == e.CLOSING, open_first=True), 10.0)


class ElevatorMainTest(unittest.TestCase):
    """The radio loop of elevator.main(): modes, power cut / restore and the doorway."""

    @staticmethod
    def at(plan):
        """script: send each message once when the sim time reaches its time"""
        sent = set()

        def script(fake):
            for i, (t, msg) in enumerate(plan):
                if i not in sent and fake.t >= t:
                    sent.add(i)
                    fake.send(**msg)
        return script

    def test_power_restore_closes_the_doors_and_serves_calls(self):
        fake = run_main(FakeElevator('E2', script=self.at([
            (1.0, dict(t='call', to='E2', floor=1, by='ALIA-01')),
            (20.0, dict(t='cmd', to='elevators', cmd='power', grid=False)),
            (40.0, dict(t='cmd', to='elevators', cmd='power', grid=True)),
            (50.0, dict(t='call', to='E2', floor=2, by='ALIA-01'))]), t_end=70.0))
        st = fake.statuses()
        cut = [s for s in st if 21.0 < s['_t'] < 40.0]
        self.assertEqual(cut[-1]['mode'], 'out_of_service')
        self.assertEqual((cut[-1]['floor'], cut[-1]['doors']), (0, 'open'))
        back = [s for s in st if 40.0 < s['_t'] < 50.0]
        self.assertEqual(back[-1]['mode'], 'normal')
        self.assertEqual(back[-1]['doors'], 'closed')                 # used to stay open: the fleet never re-called
        closed_at = min(s['_t'] for s in back if s['doors'] == 'closed')
        self.assertLess(closed_at - 40.0, 6.0)
        self.assertTrue(any(s['floor'] == 2 and s['doors'] == 'open' for s in st if s['_t'] > 50.0))

    def test_fire_recall_waits_for_a_boarding_robot_then_stays_in_fire_mode(self):
        """The fire recall lets a robot that is boarding get in (its 'hold' ... 'call'), then goes to floor 0
        without opening anywhere else, ignores calls in fire mode and serves them again after all_clear."""
        state = {}
        steps = (('alarm', 2.0, dict(t='cmd', to='elevators', cmd='alarm', kind='fire')),
                 ('in', 6.0, dict(t='call', to='E1', floor=2, by='ALIA-01')),        # the robot is in the cabin
                 ('ignored', 14.0, dict(t='call', to='E1', floor=2, by='ALIA-01')),
                 ('clear', 30.0, dict(t='cmd', to='elevators', cmd='all_clear')),
                 ('served', 40.0, dict(t='call', to='E1', floor=1, by='ALIA-01')))

        def script(fake):
            el = fake.elev
            if 'called' not in state and fake.t >= 1.0:
                state['called'] = fake.t
                fake.send(t='call', to='E1', floor=1, by='ALIA-01')
            if 'hold' not in state and el is not None and el.state == el.IDLE and el.levelled_floor() == 1 \
                    and el.door_state(1) == 'open':
                state['hold'] = fake.t                                # a robot starts boarding at floor 1
                fake.send(t='hold', to='E1', s=20)
            for key, dt, msg in steps:
                if 'hold' in state and key not in state and fake.t >= state['hold'] + dt:
                    state[key] = fake.t
                    fake.send(**msg)
        fake = run_main(FakeElevator('E1', script=script, t_end=75.0))
        log, alarm, boarded = fake.log, state['alarm'], state['in']
        # the doors stay open while the robot boards, close once it is in, and open nowhere but at floor 0
        self.assertEqual([r for r in log if alarm <= r[0] < boarded], [])
        self.assertEqual([r for r in log if r[0] < alarm][-1][2][1], 'open')
        left = min(r[0] for r in log if r[0] >= alarm and r[1] == 'closing')
        self.assertLess(left - boarded, 0.1)
        recall = [r for r in log if left <= r[0] < state['clear']]
        self.assertFalse(any(r[2][i] in ('opening', 'open') for r in recall for i in (1, 2)), recall)
        self.assertEqual(recall[-1][1:], ('idle', ('open', 'closed', 'closed'), 0))
        sts = fake.statuses()
        self.assertTrue(all(s['mode'] == 'fire' for s in sts if alarm + 0.3 < s['_t'] < state['clear']))
        self.assertTrue(any(s['mode'] == 'normal' and s['floor'] == 1 and s['doors'] == 'open'
                            for s in sts if s['_t'] > state['served']))

    def test_fire_recall_believes_a_hold_only_while_the_fleet_repeats_it(self):
        """Fire recall: the fleet repeats 'hold' every 6 s while a robot passes the doors. One it stopped repeating
        (it sent the robot elsewhere, e.g. to park) does not keep the doors open on the boarding floor for its whole
        20 s; a robot passing the doors at the alarm gets 10 s to get away; one still boarding keeps them open."""
        def recall_wait(alarm_at, holds, in_at=None):
            plan = [(3.0, dict(t='call', to='E1', floor=2, by='ALIA-01'))]           # doors open at floor 2
            plan += [(h, dict(t='hold', to='E1', s=20)) for h in holds]
            plan.append((alarm_at, dict(t='cmd', to='elevators', cmd='alarm', kind='fire')))
            if in_at is not None:
                plan.append((in_at, dict(t='call', to='E1', floor=1, by='ALIA-01')))  # the robot is in the cabin
            fake = run_main(FakeElevator('E1', start_floor=2, script=self.at(plan), t_end=alarm_at + 45.0),
                            args=['--start-floor=2'])
            closing = min(r[0] for r in fake.log if r[0] >= alarm_at and r[2][2] == 'closing')
            after = [r for r in fake.log if r[0] >= closing]
            self.assertFalse(any(r[2][i] in ('opening', 'open') for r in after for i in (1, 2)), after)
            self.assertEqual(after[-1][1:], ('idle', ('open', 'closed', 'closed'), 0))
            return closing - alarm_at
        self.assertLess(recall_wait(12.0, [4.0]), 0.2)                     # 8 s old: stale (waited 12 s)
        self.assertAlmostEqual(recall_wait(8.0, [4.0]), 10.0, delta=0.2)   # 4 s old: 10 s to get away, not 3 s
        self.assertAlmostEqual(recall_wait(5.0, [4.0, 10.0, 16.0, 22.0], in_at=23.5), 18.5, delta=0.2)

    def test_return_to_service_ignores_a_stale_hold(self):
        fake = run_main(FakeElevator('E2', script=self.at([
            (3.0, dict(t='cmd', to='elevators', cmd='power', grid=False)),
            (5.0, dict(t='hold', to='E2', s=20)),             # a robot passed the doors, the fleet sent it elsewhere
            (15.0, dict(t='cmd', to='elevators', cmd='power', grid=True))]), t_end=30.0))
        closing = min(r[0] for r in fake.log if r[0] > 15.0 and r[2][0] == 'closing')
        self.assertAlmostEqual(closing - 15.0, 2.0, delta=0.2)  # the stale hold kept them open until 25 s

    def test_return_to_service_keeps_the_doors_open_for_a_robot_passing_them(self):
        fake = run_main(FakeElevator('E2', script=self.at([
            (3.0, dict(t='cmd', to='elevators', cmd='power', grid=False)),
            (10.0, dict(t='hold', to='E2', s=20)),                  # a robot alights at floor 0 (out of service)
            (12.0, dict(t='cmd', to='elevators', cmd='power', grid=True)),
            (19.0, dict(t='doors', to='E2', open=False))]), t_end=30.0))   # it is out: the fleet closes
        closing = min(r[0] for r in fake.log if r[0] > 12.0 and r[2][0] == 'closing')
        self.assertGreater(closing, 19.0)
        self.assertLess(closing, 19.2)

    def test_power_cut_during_a_fire_keeps_fire_mode(self):
        fake = run_main(FakeElevator('E2', script=self.at([
            (2.0, dict(t='cmd', to='elevators', cmd='alarm', kind='fire')),
            (5.0, dict(t='cmd', to='elevators', cmd='power', grid=False)),
            (10.0, dict(t='cmd', to='elevators', cmd='power', grid=True)),
            (15.0, dict(t='cmd', to='elevators', cmd='all_clear'))]), t_end=20.0))
        modes = [(s['_t'], s['mode']) for s in fake.statuses()]
        self.assertTrue(all(m == 'fire' for t, m in modes if 2.3 < t < 15.0))
        self.assertEqual(modes[-1][1], 'normal')


if __name__ == '__main__':
    unittest.main()
