"""Generic physics-elevator controller for Webots R2025a (Python standard library only).

Node contract (protos/PhysicsElevator.proto generates it for any list of floor heights):
  Robot (NO physics -> static base) containing
    SliderJoint (axis 0 0 1) + LinearMotor "cabin motor" + PositionSensor "cabin sensor"
        endPoint = cabin Solid WITH physics; joint position == cabin floor top z relative to the robot base.
        LinearMotor: maxForce >= (cabin + payload) * (g + amax) (20000 N tested), acceleration -1, controlPID 10 0 0
    for each floor i: SliderJoint (horizontal axis) + LinearMotor "door motor <i>" + PositionSensor "door sensor <i>"
        door joint position 0 == closed, <door-travel> == open (door maxForce 150 N = EN 81-20 closing force)
    optional Emitter "elevator emitter" / Receiver "elevator receiver" (radio) for the JSON command interface.

Why the controller streams a profile: Webots' position loop is Vc = P*(target - pos), clamped by the motor
velocity and then by the 'acceleration' field, which ALSO limits deceleration. A plain setPosition(6.4) with
acceleration 0.6 overshot 62-69 mm into the joint stops (-59.8 m/s^2, robot thrown 48 mm). Here every step
commands ref(t) + v_ref(t)/P from a closed-form jerk-limited S-curve: overshoot < 0.4 mm, stop error < 0.12 mm.
A P-only loop sags by WorldInfo.CFM * load / P (1e-5 * 3924 N / 10 = 3.9 mm measured); the outer integral
(--ki-level) removes it while robots board (step -0.24..+0.22 mm measured).

controllerArgs (all optional except --floors):
  --floors=0,3.2,6.4      cabin-joint positions at which the cabin floor is flush with each slab top [m]
  --door-travel=1.15      door joint position when fully open [m]
  --vmax=1.0 --amax=0.6 --jerk=1.2               cabin motion profile (m/s, m/s^2, m/s^3)
  --door-vmax=0.5 --door-amax=0.8 --door-jerk=3.0
  --kp=10                 P gain of the Webots motor position loop (applied with setControlPID)
  --ki-level=2.0          outer integral gain for re-levelling at a floor [1/s] (0 = off)
  --level-tol=0.002       |error| below which the cabin counts as levelled [m]
  --start-floor=0         floor index the cabin is at when the world starts (joint position must match)
  --mode=profile          'profile' (use this) or 'builtin' (plain setPosition + 'acceleration' field; comparison only)
  --hold=8                seconds the doors stay open after a stop (extended by 'hold' messages)
  --id=E1                 name on the radio (default: the robot name)
  --log=<path>            optional JSON-lines log of state transitions / trips / faults

Python API (import this file from another controller, or drive it over the radio):
  elev = Elevator(robot, floors=[0.0, 3.2, 6.4])
  elev.goto(2)            # queue a trip: close doors -> jerk-limited travel -> level -> open door
  elev.recall(0)          # fire / power-cut recall: drop every call, open no door on the way, open at floor 0
  elev.open_door() / elev.close_door()   # door of the floor the cabin is levelled at (or explicit index)
  elev.status()           # dict: t, z, v, floor (levelled floor or None), nearest_floor, level_err_mm, moving,
                          #       state, target, queue, doors[], door_pos[], last_trip, fault
  elev.update()           # call once per control step
  states: idle | closing | moving | levelling | opening | fault     doors: closed | opening | open | closing | blocked
  fault: trip aborted (profile tracking error > 5 cm, levelling error > 10 mm, move timeout) or levelling lost
         while a door is open (overload); doors stay closed, a new goto() retries.

Radio protocol: aliatwin.protocol on channel 2 (libraries/python/aliatwin/protocol.py; the rules are in
docs/dev/CONTROLLER_SPEC.md, "Elevators"). In: 'call', 'doors' and 'hold' from the fleet manager, and the 'cmd'
messages alarm, all_clear and power from twin_core. Out: an 'elevator' status at 4 Hz.
"""

import json
import math
import sys


class SCurve:
    """Jerk-limited rest-to-rest profile: trapezoid (vmax, amax) smoothed by a moving average of
    width tj = amax / jerk.  Closed form, exact end point, |a| <= amax, |jerk| <= jerk."""

    def __init__(self, p0, p1, vmax, amax, jerk):
        self.p0, self.p1 = float(p0), float(p1)
        self.sign = 1.0 if p1 >= p0 else -1.0
        d = self.d = abs(p1 - p0)
        self.tj = amax / jerk if jerk and jerk > 0 else 0.0
        self.a = amax
        if d < 1e-9:
            self.vp = self.ta = self.tc = 0.0
        elif d >= vmax * vmax / amax:
            self.vp, self.ta = vmax, vmax / amax
            self.tc = (d - vmax * vmax / amax) / vmax
        else:
            self.vp = math.sqrt(d * amax)
            self.ta, self.tc = self.vp / amax, 0.0
        self.T = 2.0 * self.ta + self.tc
        self.duration = self.T + self.tj
        a, ta, tc, vp = self.a, self.ta, self.tc, self.vp
        self._s1 = 0.5 * a * ta * ta
        self._S1 = a * ta ** 3 / 6.0
        self._s2 = self._s1 + vp * tc
        self._S2 = self._S1 + self._s1 * tc + 0.5 * vp * tc * tc
        self._S3 = self._S2 + self._s2 * ta + 0.5 * vp * ta * ta - a * ta ** 3 / 6.0

    def _s(self, t):  # trapezoid displacement
        a, ta, tc, vp = self.a, self.ta, self.tc, self.vp
        if t <= 0.0:
            return 0.0
        if t <= ta:
            return 0.5 * a * t * t
        if t <= ta + tc:
            return self._s1 + vp * (t - ta)
        if t <= self.T:
            u = t - ta - tc
            return self._s2 + vp * u - 0.5 * a * u * u
        return self.d

    def _S(self, t):  # time integral of the trapezoid displacement
        a, ta, tc, vp = self.a, self.ta, self.tc, self.vp
        if t <= 0.0:
            return 0.0
        if t <= ta:
            return a * t ** 3 / 6.0
        if t <= ta + tc:
            u = t - ta
            return self._S1 + self._s1 * u + 0.5 * vp * u * u
        if t <= self.T:
            u = t - ta - tc
            return self._S2 + self._s2 * u + 0.5 * vp * u * u - a * u ** 3 / 6.0
        return self._S3 + self.d * (t - self.T)

    def sample(self, t):
        """(position, velocity) at time t since the start of the move."""
        if self.d < 1e-9 or t >= self.duration:
            return self.p1, 0.0
        if self.tj > 0.0:
            s = (self._S(t) - self._S(t - self.tj)) / self.tj
            v = (self._s(t) - self._s(t - self.tj)) / self.tj
        else:
            s = self._s(t)
            v = (self._s(t + 1e-4) - s) / 1e-4
        return self.p0 + self.sign * s, self.sign * v


class ProfiledAxis:
    """LinearMotor + PositionSensor following an SCurve.

    Webots position control: Vc = P*(target - current), clamped to the motor velocity, then (if the
    'acceleration' field != -1) rate-limited -- which also limits DEceleration, so a plain
    setPosition(far_target) with an acceleration limit overshoots.  Here the controller commands
    target = ref(t) + v_ref(t)/P (feed-forward lead) every step, so Vc == profile velocity and the
    joint tracks the jerk-limited profile with ~zero lag and lands exactly on the end point.
    """

    def __init__(self, robot, motor_name, sensor_name, timestep, vmax, amax, jerk, kp=10.0, ki_level=0.0,
                 level_clamp=0.02, mode='profile'):
        self.robot = robot
        self.motor = robot.getDevice(motor_name)
        self.sensor = robot.getDevice(sensor_name)
        if self.motor is None or self.sensor is None:
            raise RuntimeError('missing device %s / %s' % (motor_name, sensor_name))
        self.sensor.enable(timestep)
        self.dt = timestep / 1000.0
        self.vmax, self.amax, self.jerk = vmax, amax, jerk
        self.kp, self.ki_level, self.level_clamp = kp, ki_level, level_clamp
        self.mode = mode
        self.motor.setControlPID(kp, 0.0, 0.0)  # also resets Webots' internal PID state
        if mode == 'builtin':
            self.motor.setVelocity(min(self.motor.getMaxVelocity(), vmax))
            self.motor.setAcceleration(amax)
        else:
            # clamp of the built-in P loop: above the profile speed so feed-forward is never clipped
            self.motor.setVelocity(min(self.motor.getMaxVelocity(), 1.5 * vmax + 0.05))
        self.profile = None
        self.t0 = 0.0
        self.target = None
        self.ref = None
        self.vref = 0.0
        self.level_corr = 0.0
        self.last_cmd = None
        self.last_pos = None
        self.still_t = 0.0

    def position(self):
        return self.sensor.getValue()

    def hold(self, target):
        self.target = self.ref = float(target)
        self.vref = 0.0
        self.profile = None
        self._command(self.target)

    def move_to(self, target, from_actual=False):
        target = float(target)
        if self.mode == 'builtin':
            self.target = self.ref = target
            self.profile = 'builtin'
            self.still_t = 0.0
            self._command(target)
            return
        p0 = self.position() if (from_actual or self.ref is None) else self.ref
        self.profile = SCurve(p0, target, self.vmax, self.amax, self.jerk)
        self.t0 = self.robot.getTime()
        self.target = target

    def busy(self):
        return self.profile is not None

    def tracking_error(self):
        return 0.0 if self.ref is None else self.ref - self.position()

    def update(self):
        if self.target is None:
            return
        if self.mode == 'builtin':
            p = self.position()
            v = 0.0 if self.last_pos is None else (p - self.last_pos) / self.dt
            self.last_pos = p
            self.still_t = self.still_t + self.dt if abs(v) < 0.001 else 0.0
            # done when on target, or when it has stopped moving for 1 s (P-only sag never reaches target)
            if self.profile is not None and ((abs(self.target - p) < 0.0005 and abs(v) < 0.001) or self.still_t > 1.0):
                self.profile = None
            return
        if self.profile is not None:
            t = self.robot.getTime() - self.t0
            self.ref, self.vref = self.profile.sample(t)
            if t >= self.profile.duration:
                self.profile = None
                self.ref, self.vref = self.target, 0.0
        else:
            self.ref, self.vref = self.target, 0.0
            if self.ki_level > 0.0:  # outer integral removes the steady-state sag under load
                self.level_corr += self.ki_level * (self.target - self.position()) * self.dt
                self.level_corr = max(-self.level_clamp, min(self.level_clamp, self.level_corr))
        self._command(self.ref + self.vref / self.kp + self.level_corr)

    def _command(self, cmd):
        if cmd != self.last_cmd:
            self.motor.setPosition(cmd)
            self.last_cmd = cmd


class Elevator:
    IDLE, CLOSING, MOVING, LEVELLING, OPENING, FAULT = 'idle', 'closing', 'moving', 'levelling', 'opening', 'fault'

    def __init__(self, robot, floors, door_travel=1.15, vmax=1.0, amax=0.6, jerk=1.2, door_vmax=0.5,
                 door_amax=0.8, door_jerk=3.0, kp=10.0, ki_level=2.0, level_tol=0.002, start_floor=0,
                 mode='profile', cabin_motor='cabin motor', cabin_sensor='cabin sensor',
                 door_motor='door motor {}', door_sensor='door sensor {}', door_block_err=0.04,
                 level_timeout=4.0, max_track_err=0.05, fault_err=0.010, move_timeout=90.0, log_path=None):
        self.robot = robot
        self.ts = int(robot.getBasicTimeStep())
        self.floors = [float(f) for f in floors]
        self.door_travel = door_travel
        self.level_tol = level_tol
        self.level_timeout = level_timeout
        self.max_track_err = max_track_err  # profile tracking error that aborts a trip (overload)
        self.fault_err = fault_err          # levelling error above which the door is NOT opened
        self.move_timeout = move_timeout    # any trip longer than this -> FAULT (e.g. builtin mode limit cycle)
        self.mode = mode
        self.fault = None
        self.door_block_err = door_block_err
        self.cabin = ProfiledAxis(robot, cabin_motor, cabin_sensor, self.ts, vmax, amax, jerk, kp, ki_level,
                                  mode=mode)
        self.doors = [ProfiledAxis(robot, door_motor.format(i), door_sensor.format(i), self.ts, door_vmax,
                                   door_amax, door_jerk, kp, 0.0) for i in range(len(self.floors))]
        self.door_cmd = ['closed'] * len(self.floors)
        self.door_blocked = [False] * len(self.floors)
        self.cabin.hold(self.floors[start_floor])
        for d in self.doors:
            d.hold(0.0)
        self.state = self.IDLE
        self.state_t0 = 0.0
        self.queue = []  # pending (floor, open_on_arrival)
        self.target = None
        self.open_on_arrival = True
        self.trip = None
        self.last_trip = None
        self.trips = []
        self.retry_at = None
        self.log = open(log_path, 'a') if log_path else None
        self._prev_z = None
        self._v = 0.0

    # ------------------------------------------------------------------ public API
    def goto(self, floor, open_on_arrival=True):
        floor = int(floor)
        if not 0 <= floor < len(self.floors):
            return False
        if self.target == floor or any(q[0] == floor for q in self.queue):
            return True
        self.queue.append((floor, bool(open_on_arrival)))
        return True

    def recall(self, floor=0):
        """Fire recall / power-cut return: finish nothing (every queued call is dropped, no door opens on the way)
        and end at `floor` with its doors open. A travel already under way is not cut short: a new rest-to-rest
        profile from mid-shaft would stop the cabin abruptly and throw riding robots. It ends at its target with
        the doors closed and the cabin comes straight back."""
        floor = int(floor)
        if not 0 <= floor < len(self.floors):
            return False
        self.queue = []
        if self.state in (self.IDLE, self.FAULT):
            if self.state == self.IDLE and self.levelled_floor() == floor:
                self.open_door(floor)            # already there: no trip
            else:
                self.goto(floor)
        elif self.state == self.CLOSING:
            # at rest, doors closing: retarget the trip in place (if the cabin stands at `floor`, the move is
            # zero-length and the doors open again there)
            self.target, self.open_on_arrival = floor, True
            if self.trip is not None:
                self.trip['floor'] = floor
        elif self.state in (self.MOVING, self.LEVELLING):
            if self.target == floor:
                self.open_on_arrival = True
            else:
                self.open_on_arrival = False
                self.queue = [(floor, True)]
        elif self.state == self.OPENING and self.target != floor:
            # doors opening on another floor: close them again and leave OPENING (it only ends on a fully open
            # door, which would deadlock with the door closing)
            self.close_door()
            if self.trip is not None:
                self.trip['aborted'] = 'recall to floor %d' % floor
            self._finish_trip(self.robot.getTime())
            self.queue = [(floor, True)]
        self._event('recall', floor=floor, state=self.state)
        return True

    def open_door(self, floor=None):
        lf = self.levelled_floor()
        floor = lf if floor is None else int(floor)
        if floor is None or floor != lf or self.state in (self.CLOSING, self.MOVING, self.LEVELLING):
            return False
        self._door(floor, 'open')
        return True

    def close_door(self, floor=None):
        for i in (range(len(self.doors)) if floor is None else [int(floor)]):
            if self.door_cmd[i] == 'open':
                self._door(i, 'closed')
        return True

    def z(self):
        return self.cabin.position()

    def nearest_floor(self):
        z = self.z()
        return min(range(len(self.floors)), key=lambda i: abs(self.floors[i] - z))

    def levelled_floor(self):
        if self.state == self.MOVING:
            return None
        i = self.nearest_floor()
        return i if abs(self.floors[i] - self.z()) < max(self.level_tol, 0.010) else None

    def door_state(self, i):
        if self.door_blocked[i]:
            return 'blocked'
        p = self.doors[i].position()
        if not self.doors[i].busy():
            if abs(p) < 0.003:
                return 'closed'
            if abs(p - self.door_travel) < 0.005:
                return 'open'
        return 'opening' if self.door_cmd[i] == 'open' else 'closing'

    def all_doors_closed(self):
        return all(self.door_state(i) == 'closed' for i in range(len(self.doors)))

    def status(self):
        z = self.z()
        n = self.nearest_floor()
        return {
            't': round(self.robot.getTime(), 3),
            'z': round(z, 5),
            'v': round(self._v, 4),
            'floor': self.levelled_floor(),
            'nearest_floor': n,
            'level_err_mm': round((z - self.floors[n]) * 1000.0, 2),
            'moving': self.state == self.MOVING,
            'state': self.state,
            'target': self.target,
            'queue': [q[0] for q in self.queue],
            'doors': [self.door_state(i) for i in range(len(self.doors))],
            'door_pos': [round(d.position(), 4) for d in self.doors],
            'last_trip': self.last_trip,
            'fault': self.fault,
        }

    # ------------------------------------------------------------------ internals
    def _event(self, what, **kw):
        if self.log:
            rec = {'t': round(self.robot.getTime(), 3), 'event': what, 'z': round(self.z(), 5)}
            rec.update(kw)
            self.log.write(json.dumps(rec) + '\n')
            self.log.flush()

    def _set_state(self, s):
        if s != self.state:
            self._event('state', frm=self.state, to=s)
            self.state = s
            self.state_t0 = self.robot.getTime()

    def _door(self, i, cmd, from_actual=False):
        if self.door_cmd[i] == cmd and not self.door_blocked[i]:
            return
        self.door_cmd[i] = cmd
        self.door_blocked[i] = False
        self.doors[i].move_to(self.door_travel if cmd == 'open' else 0.0, from_actual=from_actual)
        self._event('door', floor=i, cmd=cmd)

    def update(self):
        t = self.robot.getTime()
        z = self.z()
        if self._prev_z is not None:
            self._v = (z - self._prev_z) / (self.ts / 1000.0)
        self._prev_z = z
        # door obstruction: a closing door lagging its profile by > door_block_err is blocked -> reopen
        for i, d in enumerate(self.doors):
            if self.door_cmd[i] == 'closed' and d.busy() and abs(d.tracking_error()) > self.door_block_err:
                self._event('door_blocked', floor=i, err=round(d.tracking_error(), 4))
                self._door(i, 'open', from_actual=True)
                self.door_blocked[i] = True
                self.retry_at = t + 3.0
            d.update()

        if self.state in (self.IDLE, self.FAULT):
            # overload / lost levelling while parked (e.g. maxForce too low for cabin + payload): flag it;
            # status 'floor' becomes None beyond 10 mm, so clients waiting on ready_at() will not board.
            n_f = self.nearest_floor()
            if self.fault is None and abs(z - self.floors[n_f]) > self.fault_err and \
                    any(c == 'open' for c in self.door_cmd):
                self.fault = 'levelling lost at floor %d: %.1f mm (overload?)' % (n_f, (z - self.floors[n_f]) * 1e3)
                self._event('fault', reason=self.fault)
            if self.queue:
                self.target, self.open_on_arrival = self.queue.pop(0)
                self.trip = {'floor': self.target, 'from_z': round(z, 5), 'requested_at': round(t, 3)}
                if self.levelled_floor() == self.target:
                    self._arrived(t)
                else:
                    self.close_door()
                    self._set_state(self.CLOSING)
        elif self.state == self.CLOSING:
            if any(self.door_blocked):
                if self.retry_at is not None and t >= self.retry_at:
                    self.retry_at = None
                    for i in range(len(self.doors)):
                        if self.door_blocked[i]:
                            self._door(i, 'closed')
            elif self.all_doors_closed():
                self.trip['doors_closed_at'] = round(t, 3)
                self.cabin.move_to(self.floors[self.target])
                self._set_state(self.MOVING)
        elif self.state == self.MOVING:
            if t - self.state_t0 > self.move_timeout:
                self._fault('move timeout after %.0f s (cabin never settled)' % (t - self.state_t0))
            elif self.mode == 'profile' and abs(self.cabin.tracking_error()) > self.max_track_err:
                self._fault('tracking error %.3f m (cabin cannot follow: maxForce too low / blocked?)'
                            % self.cabin.tracking_error())
            elif not self.cabin.busy():
                self.trip['profile_end_at'] = round(t, 3)
                self._set_state(self.LEVELLING)
        elif self.state == self.LEVELLING:
            err = self.floors[self.target] - z
            if abs(err) < self.level_tol or t - self.state_t0 > self.level_timeout:
                self.trip['levelled_at'] = round(t, 3)
                self.trip['arrival_err_mm'] = round(-err * 1e3, 3)
                if abs(err) > self.fault_err:
                    self._fault('levelling error %.1f mm' % (-err * 1e3))
                else:
                    self._arrived(t)
        elif self.state == self.OPENING:
            if self.door_state(self.target) == 'open':
                self._finish_trip(t)
        self.cabin.update()

    def _fault(self, reason):
        """Abort the trip: keep every door closed, hold where the cabin is, report state 'fault'."""
        t = self.robot.getTime()
        self.fault = reason
        self.cabin.hold(self.z())
        if self.trip is not None:
            self.trip['fault'] = reason
            self.trip['done_at'] = round(t, 3)
            self.last_trip = self.trip
            self.trips.append(self.trip)
        self._event('fault', reason=reason)
        self.trip = None
        self.target = None
        self.queue = []
        self._set_state(self.FAULT)

    def _arrived(self, t):
        if self.open_on_arrival:
            self._door(self.target, 'open')
            self._set_state(self.OPENING)
        else:
            self._finish_trip(t)

    def _finish_trip(self, t):
        tr = self.trip or {}
        tr['done_at'] = round(t, 3)
        tr['total_s'] = round(t - tr.get('requested_at', t), 3)
        if 'doors_closed_at' in tr and 'profile_end_at' in tr:
            tr['travel_s'] = round(tr['profile_end_at'] - tr['doors_closed_at'], 3)
        tr['final_err_mm'] = round((self.z() - self.floors[self.target]) * 1e3, 3)
        self.fault = None
        self.last_trip = tr
        self.trips.append(tr)
        self._event('trip_done', **tr)
        self.trip = None
        self.target = None
        self._set_state(self.IDLE)


def parse_args(argv):
    out = {}
    for a in argv[1:]:
        if a.startswith('--') and '=' in a:
            k, v = a[2:].split('=', 1)
            out[k] = v
    return out


def main():
    """ALIA twin protocol (aliatwin.protocol, channel 2) on top of the tested Elevator class."""
    import os
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'libraries', 'python'))
    from controller import Robot
    from aliatwin import protocol
    robot = Robot()
    args = parse_args(sys.argv)
    floors = [float(x) for x in args.get('floors', '0,3.2,6.4').split(',')]

    def f(k, d):
        return float(args.get(k, d))

    start = int(args.get('start-floor', 0))
    elev = Elevator(robot, floors, door_travel=f('door-travel', 1.15), vmax=f('vmax', 1.0), amax=f('amax', 0.6),
                    jerk=f('jerk', 1.2), door_vmax=f('door-vmax', 0.5), door_amax=f('door-amax', 0.8),
                    door_jerk=f('door-jerk', 3.0), kp=f('kp', 10.0), ki_level=f('ki-level', 2.0),
                    level_tol=f('level-tol', 0.002), start_floor=start, mode=args.get('mode', 'profile'),
                    log_path=args.get('log'))
    name = args.get('id', robot.getName())
    ts = int(robot.getBasicTimeStep())
    emitter = robot.getDevice('elevator emitter')
    receiver = robot.getDevice('elevator receiver')
    receiver.enable(ts)
    hold_default = f('hold', 8.0)
    hold_until = None        # doors stay open until this time
    # The cabin cannot see what stands in its doorway (the door obstruction check only reacts on contact), but
    # the fleet sends 'hold' while a robot boards or alights and 'call' / 'doors close' once it is through.
    # robot_hold remembers that in every mode, so neither a recall nor the return to service closes the doors
    # on a robot that is passing them. The fleet repeats the hold every 6 s while the robot passes, so a hold is
    # only believed for 7 s (hold_fresh): one not repeated is stale, the fleet sent that robot elsewhere without a
    # word (e.g. to park in an alarm). A recall gives a robot that is passing the doors 10 s to get away.
    robot_hold = -1.0
    hold_fresh = -1.0

    def passing_until(now):
        return robot_hold if hold_fresh > now else -1.0

    recall_from = None       # fire / power-cut recall pending since (waits for a robot passing the open doors)
    mode = 'normal'          # normal | fire | out_of_service
    trips = 0
    energy_wh = 0.0
    last_trips = 0
    last_status = -1.0
    elev.open_door(start)
    hold_until = 2.0
    while robot.step(ts) != -1:
        t = robot.getTime()
        for m in protocol.drain(receiver):
            to = m.get('to')
            kind = m.get('t')
            if kind == 'cmd' and to in ('elevators', '*'):
                cmd = m.get('cmd')
                if cmd == 'alarm' and m.get('kind', 'fire') == 'fire':
                    mode = 'fire'
                    elev.queue = []
                    recall_from = t      # recall to floor 0 below (finish nothing), stay in fire mode until all_clear
                    if passing_until(t) > t:
                        hold_fresh = max(hold_fresh, t + 10.0)
                elif cmd == 'all_clear':
                    mode = 'normal'
                    recall_from = None
                    # back in service: close the doors soon (not on a robot passing them), then serve calls again; a
                    # recall still travelling opens at floor 0 and keeps the normal dwell there
                    hold_until = max(t + 2.0, passing_until(t)) if elev.state == elev.IDLE else None
                elif cmd == 'power':
                    if not m.get('grid', True) and name == 'E2':
                        if mode == 'normal':     # a fire recall already holds the cabin at floor 0
                            mode = 'out_of_service'
                            elev.queue = []
                            recall_from = t
                            if passing_until(t) > t:
                                hold_fresh = max(hold_fresh, t + 10.0)
                    elif m.get('grid', True) and mode == 'out_of_service':
                        # grid back: as all_clear (the doors stood open at floor 0, nothing would ever close them)
                        mode = 'normal'
                        recall_from = None
                        hold_until = max(t + 2.0, passing_until(t)) if elev.state == elev.IDLE else None
                continue
            if to not in (name, '*'):
                continue
            if kind == 'hold':
                robot_hold, hold_fresh = t + float(m.get('s', hold_default)), max(hold_fresh, t + 7.0)
            elif kind == 'call' or (kind == 'doors' and not m.get('open')):
                robot_hold = -1.0        # the robot is through the doors
            if mode != 'normal':
                continue  # recalled or switched off: ignore calls
            if kind == 'call':
                fl = int(m.get('floor', 0))
                if elev.levelled_floor() == fl and elev.state == elev.IDLE:
                    elev.open_door(fl)
                    hold_until = t + hold_default
                else:
                    elev.goto(fl)
                    hold_until = None
            elif kind == 'doors':
                if m.get('open'):
                    if elev.open_door():
                        hold_until = t + hold_default
                else:
                    elev.close_door()
                    hold_until = None
            elif kind == 'hold':
                hold_until = robot_hold
                lf = elev.levelled_floor()
                if lf is not None and elev.state == elev.IDLE:
                    elev.open_door(lf)
            elif kind == 'mode':
                pass
        if recall_from is not None:
            # a robot still boarding / alighting through the open doors gets through first (at most 20 s)
            passing = elev.state == elev.IDLE and 'open' in elev.door_cmd and passing_until(t) > t
            if not passing or t - recall_from >= 20.0:
                elev.recall(0)
                recall_from = None
                hold_until = None
        before = elev.state
        elev.update()
        if before != elev.IDLE and elev.state == elev.IDLE and elev.last_trip and not elev.last_trip.get('fault'):
            trips += 1
            # energy of the trip: lift work / drive efficiency (up), small standby share (down)
            dz = abs(elev.last_trip.get('from_z', 0.0) - elev.z())
            energy_wh += (520.0 * 9.81 * dz / 0.7) / 3600.0
            if mode == 'fire' or mode == 'out_of_service':
                hold_until = None  # stay open on the ground floor
            elif hold_until is None:
                hold_until = t + hold_default
        # close the doors when the hold time is over and nothing else is queued
        if mode == 'normal' and hold_until is not None and t > hold_until and elev.state == elev.IDLE and not elev.queue:
            elev.close_door()
            hold_until = None
        if t - last_status >= 0.25 - 1e-9:
            last_status = t
            st = elev.status()
            lf = st['floor']
            nf = st['nearest_floor']
            door_i = lf if lf is not None else nf
            dstate = st['doors'][door_i]
            travel = elev.door_travel or 1.0
            protocol.send(emitter, dict(t='elevator', **{'from': name}, z=round(st['z'], 4), floor=lf, nearest=nf,
                                        target=st['target'], moving=st['moving'], doors=dstate,
                                        door_open=round(max(0.0, min(1.0, st['door_pos'][door_i] / travel)), 2),
                                        mode=mode, trips=trips, energy_wh=round(energy_wh, 1), state=st['state'],
                                        queue=st['queue'], fault=st['fault']))
        _ = last_trips


if __name__ == '__main__':
    main()
