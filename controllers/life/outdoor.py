"""Animals and road vehicles of the ALIA-Areal, animated by the life supervisor.

Animals (alialife.animals): the sheep (and goats, when the world has them) graze and wander inside
the pasture polygon; in rain or at night they walk into the shelter (outdoor.shelter, a 7 x 5 m
roof) and stand there.  The dog follows the caretaker while he is outside, otherwise it roams the
meadow north of the pond, or waits under the entrance canopy in bad weather.

Vehicles (alialife.vehicles kinematics, own driver): Hauptstrasse is driven one way at a time by
the traffic cars (eastbound on the south lane, westbound on the north lane), vehicles disappear at
the road ends and come back after a pause.  The bus pulls into a bay at the bus stop (westbound),
the parcel van comes on demand (``van`` command), pulls into the lay-by at the parcel station,
reports ``van_arrived`` and leaves after ~90 s.  Wheel spin goes through the hidden
``*WheelAngularVelocity`` fields (world frame, (v/r)(-sin yaw, cos yaw, 0)).  Vehicles keep their
distance to the vehicle ahead and brake for robots and people in their lane (within OBST_LAT of
their own path, up to OBST_AHEAD m ahead): they stop ~OBST_GAP m before them and wait.
"""

import math
import random

from alialife import animals as AN
from alialife import vehicles as VE
from alialife.kin import FastSetter, Path, clamp, wrap

HIDE_Z = -25.0
OBST_LAT = 1.35        # m from the vehicle's path: half a car / bus width + a margin
OBST_AHEAD = 40.0      # m ahead of the front bumper
OBST_GAP = 3.0         # stop this far before a robot or a person
BUS_BAY_SHIFT = 1.2    # bus bay: m towards the curb from the westbound lane (lane 1.9 -> bus centre 3.1 m)
BUS_DOOR_SIDE = 1.75   # passengers get off this far from the bus centre line (curb side), walkgraph X:BUS


def _pip(x, y, poly):
    return AN.point_in_poly(x, y, poly)


# ============================================================================ animals
class Animals:
    def __init__(self, sup, campus, log=print):
        self.log = log
        out = campus.outdoor
        self.pasture = [tuple(p) for p in out.get('pasture', [])]
        sh = out.get('shelter')
        self.shelter = sh
        self.herd = AN.Herd(sup, area=self.pasture if self.pasture else None, seed=5)
        self.sheep = []
        self.goats = []
        for i in range(1, 13):
            for kind, lst in (('SHEEP_%d', self.sheep), ('GOAT_%d', self.goats)):
                name = kind % i
                if sup.getFromDef(name) is not None:
                    try:
                        sp = dict(AN.SPECIES['sheep'])
                        if lst is self.goats:
                            sp.update(speed=0.45, turn=1.4, graze=(3.0, 10.0), hop=(0.8, 4.0), radius=0.65, length=0.85)
                        a = self.herd.add(name, sp)
                        a.pinned = False
                        lst.append(a)
                    except Exception as e:
                        self.log('animal %s: %r' % (name, e))
        self.spots = []
        if sh:
            c, s = math.cos(sh['yaw']), math.sin(sh['yaw'])
            for dy in (-1.0, 0.6):
                for dx in (-2.4, -1.2, 0.0, 1.2, 2.4):
                    self.spots.append((sh['x'] + c * dx - s * dy, sh['y'] + s * dx + c * dy))
        self.sheltering = False
        # dog: its own herd without a fence; we steer it ourselves
        self.pets = AN.Herd(sup, area=None, seed=9)
        self.dog = None
        if sup.getFromDef('DOG') is not None:
            self.dog = self.pets.add('DOG', 'dog')
            self.dog.t_until = 1e9
        self.dog_area = [(-60.0, -36.0), (-22.0, -40.0), (-18.0, -54.0), (-56.0, -56.0)]
        self.dog_mode = None
        self.rng = random.Random(4)
        self.writes = 0

    def shelter_xy(self, x, y):
        sh = self.shelter
        if not sh:
            return False
        c, s = math.cos(sh['yaw']), math.sin(sh['yaw'])
        dx, dy = x - sh['x'], y - sh['y']
        return abs(dx * c + dy * s) < 3.4 and abs(-dx * s + dy * c) < 2.4

    def sheltered(self, group=None):
        return sum(1 for a in (group if group is not None else self.sheep) if self.shelter_xy(a.x, a.y))

    def set_shelter(self, on):
        if on == self.sheltering:
            return
        self.sheltering = on
        animals = self.sheep + self.goats
        if on and self.spots:
            # nearest free spot per animal (greedy)
            free = list(self.spots)
            for a in sorted(animals, key=lambda q: min(math.hypot(q.x - s[0], q.y - s[1]) for s in free) if free else 0):
                if not free:
                    break
                s = min(free, key=lambda q: math.hypot(q[0] - a.x, q[1] - a.y))
                free.remove(s)
                a.home_spot = s
                a.pinned = True
                a.state, a.target, a.t_state = 'walk', s, 0.0
        else:
            for a in animals:
                a.pinned = False
                a.state, a.t_state, a.t_until = 'graze', 0.0, self.rng.uniform(2.0, 10.0)
        self.log('animals: %s' % ('to the shelter' if on else 'back to grazing'))

    def update(self, t, shelter, caretaker=None, caretaker_out=False, bad_weather=False, entrance=None):
        self.set_shelter(shelter)
        for a in self.sheep + self.goats:
            if a.pinned:
                hs = getattr(a, 'home_spot', None)
                if hs is not None and a.state == 'graze':
                    if math.hypot(hs[0] - a.x, hs[1] - a.y) > 0.5 and a.t_state > 1.5:
                        a.state, a.target, a.t_state = 'walk', hs, 0.0
                    else:
                        a.t_until = 1e9
        self.herd.update(t)
        if self.dog is not None:
            d = self.dog
            if caretaker is not None and caretaker_out:
                if self.dog_mode != 'follow':
                    d.follow_target(caretaker, back=1.1, side=0.7)
                    self.dog_mode = 'follow'
            else:
                if self.dog_mode == 'follow':
                    d.stop_following()
                    d.t_until = 1e9
                if d.state == 'graze':
                    d.t_until = 1e9          # we pick the targets, not the herd
                if bad_weather and entrance is not None:
                    if self.dog_mode != 'shelter':
                        self.dog_mode = 'shelter'
                        d.state, d.target, d.t_state = 'walk', entrance, 0.0
                    elif d.state == 'graze' and math.hypot(d.x - entrance[0], d.y - entrance[1]) > 1.0 \
                            and d.t_state > 2.0:
                        d.state, d.target, d.t_state = 'walk', entrance, 0.0
                else:
                    self.dog_mode = 'roam'
                    if d.state == 'graze' and d.t_state > getattr(d, 'rest_for', 3.0):
                        for _ in range(10):
                            x0, y0, x1, y1 = -58.0, -55.0, -20.0, -37.0
                            tx, ty = self.rng.uniform(x0, x1), self.rng.uniform(y0, y1)
                            if _pip(tx, ty, self.dog_area):
                                d.state, d.target, d.t_state = 'walk', (tx, ty), 0.0
                                d.rest_for = self.rng.uniform(2.0, 9.0)
                                break
            self.pets.update(t)
        self.writes = self.herd.writes + self.pets.writes


# ============================================================================ vehicles
class Car:
    def __init__(self, node, model, kind='car', cruise=11.0):
        self.node = node
        self.m = VE.MODELS[model]
        self.f_trans = node.getField('translation')
        self.f_rot = node.getField('rotation')
        self.f_wheels = [node.getField(n) for n in VE.WHEELS]
        self.f_wheels = [f for f in self.f_wheels if f is not None]
        self.kind = kind
        self.cruise = cruise
        self.path = None
        self.dirn = None
        self.s = 0.0
        self.v = 0.0
        self.x = self.y = self.yaw = 0.0
        self.hidden = True
        self.hide_until = 0.0
        self.stop_s = None
        self.stop_for = 0.0
        self.stopped_at = None
        self.on_stop = None
        self.on_leave = None
        self.last = None
        self.last_w = None

    def start(self, path, dirn, s0=0.0, stop_s=None, stop_for=0.0):
        self.path = path
        self.dirn = dirn
        self.s = s0
        self.v = self.cruise * 0.8
        self.hidden = False
        self.stop_s = stop_s
        self.stop_for = stop_for
        self.stopped_at = None
        self.last = None


class Traffic:
    def __init__(self, sup, campus, log=print):
        self.sup = sup
        self.log = log
        self.fs = FastSetter()
        self.rng = random.Random(11)
        out = campus.outdoor
        road = out['roads'][0]
        (x0, y0), (x1, y1) = road['pts'][0], road['pts'][-1]
        L = math.hypot(x1 - x0, y1 - y0)
        d = ((x1 - x0) / L, (y1 - y0) / L)
        nl = (-d[1], d[0])                   # north side (left of eastbound)
        self.d, self.nl, self.p0, self.L = d, nl, (x0, y0), L
        lane = 1.9
        inset = 4.0

        def P(u, v):
            return (x0 + d[0] * u + nl[0] * v, y0 + d[1] * u + nl[1] * v)

        self.P = P
        self.u_of = lambda x, y: (x - x0) * d[0] + (y - y0) * d[1]
        self.eb = Path([P(inset, -lane), P(L - inset, -lane)])
        self.wb = Path([P(L - inset, lane), P(inset, lane)])
        # bus bay (westbound, at the bus stop) and van lay-by (westbound, at the parcel station); the bus
        # only pulls 1.2 m towards the curb: further (2.3 m) its body ran into the shelter
        self.bus_path, self.bus_stop_s = self._bay(out.get('bus_stop'), lane, BUS_BAY_SHIFT, -2.0)
        # the van stops in front of the parcel lockers: the rover's stand is at their far end and its route
        # leaves north, and the bus-stop footpath starts 2.8 m west of the van (further west it ran through it)
        self.van_path, self.van_stop_s = self._bay(out.get('parcel_station'), lane, 2.4, 0.0)
        self.cars = []
        for i in range(6):
            n = sup.getFromDef('TRAFFIC_%d' % i)
            if n is None:
                continue
            model = n.getTypeName()
            if model not in VE.MODELS:
                continue
            c = Car(n, model, 'car', cruise=self.rng.uniform(10.0, 13.0))
            c.hide_until = 2.0 + 9.0 * i
            self.cars.append(c)
        self.bus = None
        n = sup.getFromDef('BUS')
        if n is not None and n.getTypeName() in VE.MODELS:
            self.bus = Car(n, n.getTypeName(), 'bus', cruise=10.0)
            self.bus.hide_until = 20.0
            self.bus.leg = 'wb'
        self.van = None
        n = sup.getFromDef('PARCEL_VAN')
        if n is not None and n.getTypeName() in VE.MODELS:
            self.van = Car(n, n.getTypeName(), 'van', cruise=9.0)
            self.van.hide_until = 1e18
        self.vehicles = self.cars + [v for v in (self.bus, self.van) if v is not None]
        for v in self.vehicles:
            v.hidden = True
            self._write_hidden(v)
        self.van_state = 'away'
        self.events = []
        self.bus_request = False
        self.bus_stopped = False
        self.writes = 0
        self.t_last = None
        self.obstacles = []
        self.braked = 0        # steps a vehicle braked for a robot / person (statistics)

    def _bay(self, spot, lane, shift, du):
        """Westbound path with a lay-by (shift m towards the curb) whose stop point is du m along the
        road from the spot (negative = past it).  Returns (path, arc length of the stop point)."""
        if not spot:
            return None, None
        u = self.u_of(spot['x'], spot['y']) + du
        L, P = self.L, self.P
        pts = [P(L - 4.0, lane), P(u + 30.0, lane), P(u + 12.0, lane + shift * 0.5), P(u + 5.0, lane + shift),
               P(u - 4.0, lane + shift), P(u - 12.0, lane + shift * 0.5), P(u - 28.0, lane), P(4.0, lane)]
        path = Path(pts)
        # stop with the vehicle's middle (rear axle + half wheelbase) at the stop point
        target = P(u, lane + shift)
        best, best_s = 1e9, 0.0
        s = 0.0
        while s < path.length:
            x, y, _ = path.point(s)
            dd = math.hypot(x - target[0], y - target[1])
            if dd < best:
                best, best_s = dd, s
            s += 0.25
        return path, best_s

    # ------------------------------------------------------------------ commands
    def van_arrive(self, t):
        v = self.van
        if v is None or self.van_path is None:
            return False
        if self.van_state in ('arriving', 'at_station'):
            return False
        hold = 90.0
        v.start(self.van_path, 'wb', 0.0, stop_s=self.van_stop_s - 0.5 * v.m['wheelbase'], stop_for=hold)
        v.on_stop = 'van_arrived'
        self.van_state = 'arriving'
        self.log('van: arriving')
        return True

    def call_bus(self):
        self.bus_request = True
        b = self.bus
        if b is not None and b.hidden:
            b.hide_until = 0.0
            b.leg = 'wb'

    # ------------------------------------------------------------------ driving
    def _write_hidden(self, v):
        self.fs.v3(v.f_trans, v.x if v.x else self.p0[0], v.y if v.y else self.p0[1], HIDE_Z)
        for f in v.f_wheels:
            self.fs.v3(f, 0.0, 0.0, 0.0)
        v.last = None
        v.last_w = None

    def _gap_speed(self, v):
        """Speed limit from the vehicle ahead in the same direction (any path)."""
        lim = 1e9
        mu = self.u_of(v.x, v.y)
        for o in self.vehicles:
            if o is v or o.hidden or o.dirn != v.dirn:
                continue
            ou = self.u_of(o.x, o.y)
            ahead = (ou - mu) if v.dirn == 'eb' else (mu - ou)
            # lateral: compare the side offsets
            lv = (v.x - self.p0[0]) * self.nl[0] + (v.y - self.p0[1]) * self.nl[1]
            lo = (o.x - self.p0[0]) * self.nl[0] + (o.y - self.p0[1]) * self.nl[1]
            if abs(lv - lo) > 1.6:
                continue
            gap = ahead - (o.m['wheelbase'] + 2.5)
            if 0.0 < ahead < 45.0:
                lim = min(lim, max(0.0, (gap - 4.0) * 0.7))
        return lim

    def _obstacle_speed(self, v):
        """Speed limit from robots / people on the vehicle's path ahead (its own path, so bays count)."""
        if not self.obstacles:
            return 1e9
        p = v.path
        pts, cum = p.pts, p.cum
        front = v.s + v.m['wheelbase'] + 1.0                # rear axle -> front bumper
        lim = 1e9
        for ox, oy in self.obstacles:
            if abs(ox - v.x) > OBST_AHEAD + 10.0 or abs(oy - v.y) > OBST_AHEAD + 10.0:
                continue
            for i in range(len(pts) - 1):
                if cum[i + 1] < v.s or cum[i] > front + OBST_AHEAD:
                    continue
                ax, ay = pts[i]
                bx, by = pts[i + 1]
                dx, dy = bx - ax, by - ay
                L = cum[i + 1] - cum[i]
                if L < 1e-9:
                    continue
                tt = max(0.0, min(1.0, ((ox - ax) * dx + (oy - ay) * dy) / (L * L)))
                if math.hypot(ox - (ax + tt * dx), oy - (ay + tt * dy)) > OBST_LAT:
                    continue
                s_obs = cum[i] + tt * L
                if s_obs < v.s:
                    continue                                 # beside or behind the rear axle
                gap = s_obs - front - OBST_GAP
                lim = min(lim, max(0.0, gap * 0.7))
                break
        return lim

    def update(self, t, obstacles=()):
        """obstacles: [(x, y)] robots and people on the ground floor (vehicles brake for them)."""
        dt = 0.0 if self.t_last is None else t - self.t_last
        self.t_last = t
        self.obstacles = obstacles
        n = 0
        for v in self.vehicles:
            if v.hidden:
                if t >= v.hide_until:
                    self._respawn(v, t)
                if v.hidden:
                    continue
            self._drive(v, t, dt)
            n += self._write(v)
        self.writes += n
        return n

    def _respawn(self, v, t):
        if v.kind == 'car':
            v.dirn = 'wb' if v.dirn == 'eb' else 'eb'
            v.start(self.eb if v.dirn == 'eb' else self.wb, v.dirn, 0.0)
            v.cruise = self.rng.uniform(10.0, 13.5)
        elif v.kind == 'bus':
            if getattr(v, 'leg', 'wb') == 'wb' and self.bus_path is not None:
                v.start(self.bus_path, 'wb', 0.0, stop_s=self.bus_stop_s - 0.5 * v.m['wheelbase'], stop_for=16.0)
                v.on_stop = 'bus_stop'
            else:
                v.start(self.eb, 'eb', 0.0)
        else:
            v.hide_until = 1e18
            return
        # do not spawn into another vehicle
        x, y, _ = v.path.point(0.0)
        for o in self.vehicles:
            if o is not v and not o.hidden and math.hypot(o.x - x, o.y - y) < 14.0:
                v.hidden = True
                v.hide_until = t + 3.0
                return
        v.x, v.y = x, y

    def _drive(self, v, t, dt):
        p = v.path
        v_goal = v.cruise
        # curvature slow-down (bays)
        h0 = self._heading(v, v.s)
        h1 = self._heading(v, v.s + 10.0)
        v_goal *= clamp(1.0 - abs(wrap(h1 - h0)) / 1.2, 0.4, 1.0)
        if v.stop_s is not None:
            if v.stopped_at is None:
                rem = v.stop_s - v.s
                if rem <= 0.05 and v.v < 0.3:
                    v.stopped_at = t
                    v.v = 0.0
                    self._stopped(v, t)
                else:
                    v_goal = min(v_goal, math.sqrt(max(0.0, 2.0 * 1.6 * max(0.0, rem))))
            if v.stopped_at is not None:
                if t - v.stopped_at < v.stop_for:
                    v_goal = 0.0
                else:
                    v.stop_s = None
                    self._leaving(v, t)
        v_goal = min(v_goal, self._gap_speed(v))
        lim = self._obstacle_speed(v)
        if lim < v_goal:
            v_goal = lim
            self.braked += 1
        v.v += clamp(v_goal - v.v, -4.5 * dt, 2.0 * dt)
        v.v = max(0.0, v.v)
        v.s += v.v * dt
        if v.s >= p.length - 0.5:
            v.hidden = True
            self._write_hidden(v)
            if v.kind == 'car':
                v.hide_until = t + self.rng.uniform(4.0, 28.0)
            elif v.kind == 'bus':
                if v.dirn == 'wb':
                    v.leg = 'eb'
                    v.hide_until = t + self.rng.uniform(15.0, 30.0)
                else:
                    v.leg = 'wb'
                    v.hide_until = t + (5.0 if self.bus_request else self.rng.uniform(90.0, 160.0))
            else:
                v.hide_until = 1e18
                self.van_state = 'away'
            return
        x, y, _ = p.point(v.s)
        v.x, v.y = x, y
        v.yaw = self._heading(v, v.s)

    def _heading(self, v, s):
        p = v.path
        wb = v.m['wheelbase']
        seg = p._seg
        xa, ya, ha = p.point(s)
        xb, yb, _ = p.point(s + wb)
        p._seg = seg
        if abs(xb - xa) + abs(yb - ya) < 1e-6:
            return ha
        return math.atan2(yb - ya, xb - xa)

    def _stopped(self, v, t):
        if v.kind == 'van':
            self.van_state = 'at_station'
            self.events.append(('van_arrived', t))
        elif v.kind == 'bus':
            self.bus_stopped = True
            self.bus_request = False
            self.events.append(('bus_stop', t))

    def _leaving(self, v, t):
        if v.kind == 'van':
            self.van_state = 'leaving'
            self.events.append(('van_left', t))
        elif v.kind == 'bus':
            self.bus_stopped = False
            self.events.append(('bus_left', t))

    def _write(self, v):
        cur = (v.x, v.y, v.yaw)
        n = 0
        if v.last is None or abs(cur[0] - v.last[0]) > 1e-3 or abs(cur[1] - v.last[1]) > 1e-3 or \
                abs(cur[2] - v.last[2]) > 1e-4:
            self.fs.v3(v.f_trans, v.x, v.y, v.m['z'])
            self.fs.rot(v.f_rot, 0.0, 0.0, 1.0, v.yaw)
            v.last = cur
            n += 2
        if v.f_wheels:
            w = v.v / v.m['radius']
            vec = (-math.sin(v.yaw) * w, math.cos(v.yaw) * w, 0.0)
            if v.last_w is None or max(abs(a - b) for a, b in zip(vec, v.last_w)) > 0.05:
                for f in v.f_wheels:
                    self.fs.v3(f, vec[0], vec[1], vec[2])
                v.last_w = vec
                n += len(v.f_wheels)
        return n

    def drain_events(self):
        ev, self.events = self.events, []
        return ev

    def bus_door(self):
        """Where alighting passengers appear (curb side, middle of the bus) or None."""
        b = self.bus
        if b is None or b.hidden or not self.bus_stopped:
            return None
        mid = 0.5 * b.m['wheelbase']
        x = b.x + mid * math.cos(b.yaw)
        y = b.y + mid * math.sin(b.yaw)
        # curb side = north of the road (+nl), on the pavement beside the door
        return (x + BUS_DOOR_SIDE * self.nl[0], y + BUS_DOOR_SIDE * self.nl[1])
