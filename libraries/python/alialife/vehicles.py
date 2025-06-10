"""vehicles.py - move Webots '*Simple' vehicle PROTOs along paths from ONE supervisor.

The *Simple PROTOs (TeslaModel3Simple, CitroenCZeroSimple, MercedesBenzSprinterSimple, BusSimple,
...) are kinematic Robots (physics NULL, controller <none>) meant to be moved by a Supervisor.
Their origin is the REAR AXLE centre; x = forward.  Each exposes 4 hidden SFVec3f fields
frontLeftWheelAngularVelocity / frontRightWheelAngularVelocity / rearLeft... / rearRight...
(IS-linked to the wheel Solids' angularVelocity): writing them makes the wheels spin.

World file:   DEF VAN TeslaModel3Simple { translation 0 0 0.335 name "van" }   (unique names!)
Supervisor:   traffic = Traffic(sup); traffic.add('VAN', 'TeslaModel3Simple', path_pts, speed=8, loop=True)
              each step: traffic.update(sup.getTime())
"""
import math

from .kin import FastSetter, Path, clamp, wrap

# root height (rear-axle centre) that puts the tyres on the ground, wheelbase, tyre radius
MODELS = {
    'TeslaModel3Simple': dict(z=0.335, wheelbase=2.94, radius=0.36),
    'CitroenCZeroSimple': dict(z=0.285, wheelbase=2.55, radius=0.28475),
    'MercedesBenzSprinterSimple': dict(z=0.40, wheelbase=4.325, radius=0.40),
    'BusSimple': dict(z=0.56, wheelbase=4.5, radius=0.56),
}
WHEELS = ('frontLeftWheelAngularVelocity', 'frontRightWheelAngularVelocity',
          'rearLeftWheelAngularVelocity', 'rearRightWheelAngularVelocity')


class Vehicle:
    def __init__(self, node, model, path, speed, loop, ground_z=0.0, s0=0.0, spin_wheels=True,
                 wheel_frame='world'):
        self.node = node
        self.m = MODELS[model] if isinstance(model, str) else model
        self.path = path if isinstance(path, Path) else Path(path, loop=loop)
        self.cruise = speed
        self.v = 0.0
        self.s = s0
        self.ground_z = ground_z
        self.f_trans = node.getField('translation')
        self.f_rot = node.getField('rotation')
        self.f_wheels = [node.getField(n) for n in WHEELS] if spin_wheels else []
        self.wheel_frame = wheel_frame
        self.last_w = None
        self.x = self.y = self.yaw = 0.0
        self.stopped = False

    def stop(self, flag=True):
        self.stopped = flag

    def step(self, dt, others=()):
        wb = self.m['wheelbase']
        # slow down in curves: look at the heading change over the next 8 m
        h0 = self._heading(self.s)
        h1 = self._heading(self.s + 8.0)
        curve = abs(wrap(h1 - h0))
        v_goal = 0.0 if self.stopped else self.cruise * clamp(1.0 - curve / 1.6, 0.25, 1.0)
        # keep distance to the vehicle ahead on the same path
        for o in others:
            if o is self or o.path is not self.path:
                continue
            gap = (o.s - self.s) % self.path.length if self.path.loop else o.s - self.s
            if 0.0 < gap < 2.5 * wb + 6.0:
                v_goal = min(v_goal, max(0.0, (gap - (wb + 4.0)) * 0.8))
        self.v += clamp(v_goal - self.v, -4.0 * dt, 2.0 * dt)
        self.s += self.v * dt
        x, y, _ = self.path.point(self.s)
        self.x, self.y = x, y
        self.yaw = self._heading(self.s)

    def _heading(self, s):
        # rear axle on the path, front axle on the path one wheelbase further: bicycle model
        wb = self.m['wheelbase']
        seg = self.path._seg
        xa, ya, ha = self.path.point(s)
        xb, yb, _ = self.path.point(s + wb)
        self.path._seg = seg
        if abs(xb - xa) + abs(yb - ya) < 1e-6:
            return ha
        return math.atan2(yb - ya, xb - xa)

    def write(self, fs):
        g = self.ground_z() if callable(self.ground_z) else self.ground_z
        fs.v3(self.f_trans, self.x, self.y, g + self.m['z'])
        fs.rot(self.f_rot, 0.0, 0.0, 1.0, self.yaw)
        n = 2
        if self.f_wheels:
            w = self.v / self.m['radius']                      # rad/s, rolling without slipping
            if self.wheel_frame == 'world':                     # Solid.angularVelocity is global
                vec = (-math.sin(self.yaw) * w, math.cos(self.yaw) * w, 0.0)
            else:
                vec = (0.0, w, 0.0)
            if self.last_w is None or max(abs(a - b) for a, b in zip(vec, self.last_w)) > 1e-3:
                for f in self.f_wheels:
                    fs.v3(f, vec[0], vec[1], vec[2])
                self.last_w = vec
                n += 4
        return n


class Traffic:
    def __init__(self, supervisor):
        self.sup = supervisor
        self.vehicles = []
        self.fs = FastSetter()
        self.t_last = None
        self.writes = 0

    def add(self, def_name, model, path, speed=8.0, loop=True, s0=0.0, **kw):
        node = self.sup.getFromDef(def_name)
        if node is None:
            raise KeyError('no node DEF %s' % def_name)
        if isinstance(path, (list, tuple)):
            path = Path(path, loop=loop)
        v = Vehicle(node, model, path, speed, loop, s0=s0, **kw)
        self.vehicles.append(v)
        return v

    def update(self, t):
        dt = 0.0 if self.t_last is None else t - self.t_last
        self.t_last = t
        for v in self.vehicles:
            v.step(dt, self.vehicles)
            self.writes += v.write(self.fs)
