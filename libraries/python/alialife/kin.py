"""kin.py - small standard-library helpers shared by humans.py, animals.py and vehicles.py.

Conventions (Webots, WorldInfo.coordinateSystem "ENU"): x east, y north, z up.
A Webots SFRotation is a Python *list* [ax, ay, az, angle] (axis-angle).

Contents
--------
* angle helpers: wrap, lerp, lerp_angle, smoothstep, clamp
* rotations: rotation_ypr(yaw, pitch, roll) -> SFRotation list (R = Rz(yaw)*Ry(pitch)*Rx(roll))
* Path: polyline with arc-length sampling, smoothed heading, optional loop
* FastSetter: thin ctypes wrapper that writes SF fields directly through libController.
  Measured: NOT meaningfully faster than Field.setSFFloat (~3-4 us per call either way, the
  real cost is ~20-27 us per write inside Webots), but it accepts ints/tuples (Field.value
  silently rejects an int for SFFloat and a tuple for SFVec3f/SFRotation).
"""
import ctypes
import math

TWO_PI = 2.0 * math.pi


# ----------------------------------------------------------------------------- scalars
def wrap(a):
    """Wrap an angle to [-pi, pi)."""
    return (a + math.pi) % TWO_PI - math.pi


def clamp(x, lo, hi):
    return lo if x < lo else (hi if x > hi else x)


def lerp(a, b, s):
    return a + (b - a) * s


def lerp_angle(a, b, s):
    return a + wrap(b - a) * s


def smoothstep(x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    return x * x * (3.0 - 2.0 * x)


# ----------------------------------------------------------------------------- rotations
def quat_axis_angle(ax, ay, az, angle):
    n = math.sqrt(ax * ax + ay * ay + az * az) or 1.0
    s = math.sin(0.5 * angle) / n
    return (math.cos(0.5 * angle), ax * s, ay * s, az * s)


def quat_mul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return (aw * bw - ax * bx - ay * by - az * bz,
            aw * bx + ax * bw + ay * bz - az * by,
            aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw)


def quat_to_rotation(q):
    """Quaternion (w, x, y, z) -> Webots SFRotation list."""
    w, x, y, z = q
    if w < 0.0:                       # keep angle in [0, pi]
        w, x, y, z = -w, -x, -y, -z
    w = clamp(w, -1.0, 1.0)
    angle = 2.0 * math.acos(w)
    s = math.sqrt(max(0.0, 1.0 - w * w))
    if s < 1e-9:
        return [0.0, 0.0, 1.0, 0.0]
    return [x / s, y / s, z / s, angle]


def rotation_ypr(yaw, pitch=0.0, roll=0.0):
    """SFRotation for R = Rz(yaw) * Ry(pitch) * Rx(roll) (intrinsic yaw, then pitch, then roll).

    For the Pedestrian (faces +x): pitch > 0 leans forward (head towards +x),
    pitch = +pi/2 -> lying face down, pitch = -pi/2 -> lying on the back.
    """
    if pitch == 0.0 and roll == 0.0:
        return [0.0, 0.0, 1.0, float(yaw)]
    q = quat_axis_angle(0.0, 0.0, 1.0, yaw)
    if pitch != 0.0:
        q = quat_mul(q, quat_axis_angle(0.0, 1.0, 0.0, pitch))
    if roll != 0.0:
        q = quat_mul(q, quat_axis_angle(1.0, 0.0, 0.0, roll))
    return quat_to_rotation(q)


# ----------------------------------------------------------------------------- paths
class Path:
    """2-D polyline sampled by arc length.  Sequential sampling is O(1) (cached segment)."""

    def __init__(self, points, loop=False):
        pts = [(float(p[0]), float(p[1])) for p in points]
        if len(pts) < 2:
            raise ValueError('a Path needs at least 2 points')
        if loop and (pts[0][0] != pts[-1][0] or pts[0][1] != pts[-1][1]):
            pts.append(pts[0])
        self.pts = pts
        self.loop = loop
        self.cum = [0.0]
        for i in range(1, len(pts)):
            self.cum.append(self.cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
        self.length = self.cum[-1]
        self._seg = 0

    def _norm(self, s):
        if self.loop:
            return s % self.length if self.length > 0 else 0.0
        return clamp(s, 0.0, self.length)

    def point(self, s):
        """(x, y, segment_heading) at arc length s."""
        s = self._norm(s)
        cum = self.cum
        i = self._seg
        n = len(cum) - 1
        if not (cum[i] <= s <= cum[i + 1]):
            i = 0
            while i < n - 1 and cum[i + 1] < s:
                i += 1
            self._seg = i
        x0, y0 = self.pts[i]
        x1, y1 = self.pts[i + 1]
        seg = cum[i + 1] - cum[i]
        r = (s - cum[i]) / seg if seg > 1e-12 else 0.0
        return x0 + (x1 - x0) * r, y0 + (y1 - y0) * r, math.atan2(y1 - y0, x1 - x0)

    def heading(self, s, window=0.35):
        """Heading of the chord between s-window and s+window: turns start before a corner
        and finish after it, so the body never snaps by 90 degrees in one step."""
        if not self.loop:
            a = clamp(s - window, 0.0, self.length)
            b = clamp(s + window, 0.0, self.length)
        else:
            a, b = s - window, s + window
        seg = self._seg
        xa, ya, ha = self.point(a)
        xb, yb, _ = self.point(b)
        self._seg = seg
        if abs(xb - xa) + abs(yb - ya) < 1e-9:
            return ha
        return math.atan2(yb - ya, xb - xa)


# ----------------------------------------------------------------------------- fast writes
class FastSetter:
    """Direct ctypes calls to libController, bypassing controller.Field.value's checks.

    Usage:  fs = FastSetter();  fs.f(field, 0.3);  fs.v3(field, x, y, z);  fs.rot(field, ax, ay, az, a)
    Always pass Python floats/ints (ctypes converts).  Writes are queued by libController and
    sent to Webots at the next Supervisor.step(), exactly like Field.setSFFloat().
    """

    def __init__(self):
        from controller.wb import wb      # imported lazily so the module also loads outside Webots
        self._sf = wb.wb_supervisor_field_set_sf_float
        self._sf.argtypes = [ctypes.c_void_p, ctypes.c_double]
        self._v3 = wb.wb_supervisor_field_set_sf_vec3f
        self._rot = wb.wb_supervisor_field_set_sf_rotation
        self._d3 = ctypes.c_double * 3
        self._d4 = ctypes.c_double * 4

    def f(self, field, value):
        self._sf(field._ref, value)

    def v3(self, field, x, y, z):
        self._v3(field._ref, self._d3(x, y, z))

    def rot(self, field, ax, ay, az, angle):
        self._rot(field._ref, self._d4(ax, ay, az, angle))
