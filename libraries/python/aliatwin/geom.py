"""Small 2-D geometry toolkit (standard library only).

Points are ``(x, y)`` tuples in metres, ENU world frame (x east, y north). Angles are radians,
counter-clockwise from +x, unless a name says ``_deg``.
"""

import math

TAU = 2.0 * math.pi


# ----------------------------------------------------------------------------------------- vectors
def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def mul(a, s):
    return (a[0] * s, a[1] * s)


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def length(a):
    return math.hypot(a[0], a[1])


def dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def normalize(a):
    n = math.hypot(a[0], a[1])
    return (a[0] / n, a[1] / n) if n > 1e-12 else (0.0, 0.0)


def perp_left(a):
    """Vector rotated +90 degrees."""
    return (-a[1], a[0])


def lerp(a, b, t):
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def polar(r, ang):
    return (r * math.cos(ang), r * math.sin(ang))


def heading(a, b):
    """Heading (rad) of the direction a -> b."""
    return math.atan2(b[1] - a[1], b[0] - a[0])


def wrap_angle(a):
    """Wrap to (-pi, pi]."""
    a = math.fmod(a + math.pi, TAU)
    if a <= 0:
        a += TAU
    return a - math.pi


def rotate(p, ang, origin=(0.0, 0.0)):
    c, s = math.cos(ang), math.sin(ang)
    x, y = p[0] - origin[0], p[1] - origin[1]
    return (origin[0] + c * x - s * y, origin[1] + s * x + c * y)


# ---------------------------------------------------------------------------------------- frames
class Frame:
    """A 2-D frame: local (u, v) -> world. u along ``angle``, v to its left."""

    def __init__(self, angle, origin=(0.0, 0.0)):
        self.angle = angle
        self.origin = origin
        self.c = math.cos(angle)
        self.s = math.sin(angle)

    def to_world(self, u, v):
        return (self.origin[0] + self.c * u - self.s * v, self.origin[1] + self.s * u + self.c * v)

    def to_local(self, p):
        x, y = p[0] - self.origin[0], p[1] - self.origin[1]
        return (self.c * x + self.s * y, -self.s * x + self.c * y)

    def dir_world(self, du, dv):
        return (self.c * du - self.s * dv, self.s * du + self.c * dv)


# -------------------------------------------------------------------------------------- polygons
def polygon_area(poly):
    """Signed area (positive when counter-clockwise)."""
    a = 0.0
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return 0.5 * a


def ensure_ccw(poly):
    return list(poly) if polygon_area(poly) >= 0 else list(reversed(poly))


def polygon_centroid(poly):
    a = polygon_area(poly)
    if abs(a) < 1e-9:
        n = len(poly)
        return (sum(p[0] for p in poly) / n, sum(p[1] for p in poly) / n)
    cx = cy = 0.0
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        f = x0 * y1 - x1 * y0
        cx += (x0 + x1) * f
        cy += (y0 + y1) * f
    return (cx / (6 * a), cy / (6 * a))


def point_in_polygon(p, poly):
    """Even-odd rule; points exactly on the border may go either way."""
    x, y = p
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y):
            xc = xi + (y - yi) * (xj - xi) / (yj - yi)
            if x < xc:
                inside = not inside
        j = i
    return inside


def bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def clip_halfplane(poly, point, normal):
    """Sutherland-Hodgman: keep the part of ``poly`` where dot(p - point, normal) >= 0."""
    out = []
    n = len(poly)
    if n == 0:
        return out
    for i in range(n):
        cur = poly[i]
        prv = poly[i - 1]
        dc = dot(sub(cur, point), normal)
        dp = dot(sub(prv, point), normal)
        if dc >= 0:
            if dp < 0:
                t = dp / (dp - dc)
                out.append(lerp(prv, cur, t))
            out.append(cur)
        elif dp >= 0:
            t = dp / (dp - dc)
            out.append(lerp(prv, cur, t))
    return dedupe(out)


def dedupe(poly, eps=1e-7):
    out = []
    for p in poly:
        if not out or dist(out[-1], p) > eps:
            out.append(p)
    if len(out) > 1 and dist(out[0], out[-1]) <= eps:
        out.pop()
    return out


def cut_circle(poly, radius, center=(0.0, 0.0), arc_step=math.radians(3.0)):
    """Remove the disk |p - center| < radius from a polygon whose inside-disk part is one chain.

    Works for the rooms of the hub ring: a convex room polygon that touches the atrium circle
    along a single stretch. The removed chain is replaced by an arc of the circle.
    """
    poly = ensure_ccw(poly)
    n = len(poly)
    inside = [dist(p, center) < radius - 1e-9 for p in poly]
    if not any(inside):
        return poly
    if all(inside):
        return []
    # rotate so that index 0 is outside and the previous point is outside too
    start = next(i for i in range(n) if not inside[i] and inside[(i + 1) % n])
    seq = [poly[(start + k) % n] for k in range(n)]
    ins = [inside[(start + k) % n] for k in range(n)]
    out = [seq[0]]
    k = 1
    # seq[0] outside, seq[1] inside: entry point
    entry = _segment_circle_exit(seq[0], seq[1], radius, center, entering=True)
    while k < n and ins[k]:
        k += 1
    last_in = seq[k - 1]
    nxt = seq[k % n]
    exitp = _segment_circle_exit(last_in, nxt, radius, center, entering=False)
    # arc from entry to exit. The polygon is CCW around its interior; walking the boundary the
    # disk is on our right, so the arc runs clockwise around the circle centre.
    a0 = math.atan2(entry[1] - center[1], entry[0] - center[0])
    a1 = math.atan2(exitp[1] - center[1], exitp[0] - center[0])
    sweep = wrap_angle(a1 - a0)
    if sweep > 0:
        sweep -= TAU
    steps = max(1, int(abs(sweep) / arc_step))
    out.append(entry)
    for s in range(1, steps):
        a = a0 + sweep * s / steps
        out.append((center[0] + radius * math.cos(a), center[1] + radius * math.sin(a)))
    out.append(exitp)
    for j in range(k, n):
        out.append(seq[j])
    return dedupe(out)


def _segment_circle_exit(a, b, radius, center, entering):
    """Intersection of segment a-b with the circle (one end inside, one outside)."""
    d = sub(b, a)
    f = sub(a, center)
    A = dot(d, d)
    B = 2 * dot(f, d)
    C = dot(f, f) - radius * radius
    disc = max(0.0, B * B - 4 * A * C)
    sq = math.sqrt(disc)
    t1 = (-B - sq) / (2 * A)
    t2 = (-B + sq) / (2 * A)
    cands = [t for t in (t1, t2) if -1e-9 <= t <= 1 + 1e-9]
    if not cands:
        cands = [min(max(t1, 0.0), 1.0)]
    t = min(cands) if entering else max(cands)
    return lerp(a, b, t)


def triangulate(poly):
    """Ear clipping for a simple polygon. Returns index triples into ``poly`` (CCW order)."""
    pts = list(poly)
    n = len(pts)
    if n < 3:
        return []
    idx = list(range(n))
    if polygon_area(pts) < 0:
        idx.reverse()
    tris = []
    guard = 0
    while len(idx) > 3 and guard < 10000:
        guard += 1
        m = len(idx)
        ear_found = False
        for k in range(m):
            i0, i1, i2 = idx[k - 1], idx[k], idx[(k + 1) % m]
            a, b, c = pts[i0], pts[i1], pts[i2]
            if cross(sub(b, a), sub(c, b)) <= 1e-12:
                continue
            ok = True
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                if _point_in_tri(pts[j], a, b, c):
                    ok = False
                    break
            if ok:
                tris.append((i0, i1, i2))
                idx.pop(k)
                ear_found = True
                break
        if not ear_found:  # degenerate: fall back to a fan
            for k in range(1, len(idx) - 1):
                tris.append((idx[0], idx[k], idx[k + 1]))
            return tris
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


def _point_in_tri(p, a, b, c):
    d1 = cross(sub(b, a), sub(p, a))
    d2 = cross(sub(c, b), sub(p, b))
    d3 = cross(sub(a, c), sub(p, c))
    has_neg = (d1 < -1e-12) or (d2 < -1e-12) or (d3 < -1e-12)
    has_pos = (d1 > 1e-12) or (d2 > 1e-12) or (d3 > 1e-12)
    return not (has_neg and has_pos)


def regular_polygon(n, radius, phase=0.0, center=(0.0, 0.0)):
    return [(center[0] + radius * math.cos(phase + TAU * k / n),
             center[1] + radius * math.sin(phase + TAU * k / n)) for k in range(n)]


def arc_points(radius, a0, a1, step=math.radians(5.0), center=(0.0, 0.0), include_end=True):
    """Points on an arc from a0 to a1 (sweep follows the sign of a1 - a0)."""
    sweep = a1 - a0
    steps = max(1, int(math.ceil(abs(sweep) / step)))
    pts = []
    last = steps if include_end else steps - 1
    for k in range(0, last + 1):
        a = a0 + sweep * k / steps
        pts.append((center[0] + radius * math.cos(a), center[1] + radius * math.sin(a)))
    return pts


# ------------------------------------------------------------------------------------ polylines
def polyline_length(pts):
    return sum(dist(pts[i], pts[i + 1]) for i in range(len(pts) - 1))


def offset_polyline(pts, offsets, max_miter=2.0):
    """Offset a polyline sideways. ``offsets[i]`` is the offset of vertex i (positive = right).

    Each segment is shifted by the offsets of its end vertices; consecutive shifted segments are
    joined at their intersection (miter), limited to ``max_miter`` times the offset.
    """
    n = len(pts)
    if n < 2:
        return list(pts)
    out = []
    for i in range(n):
        off = offsets[i]
        if i == 0:
            d = normalize(sub(pts[1], pts[0]))
            r = (d[1], -d[0])
            out.append(add(pts[0], mul(r, off)))
            continue
        if i == n - 1:
            d = normalize(sub(pts[i], pts[i - 1]))
            r = (d[1], -d[0])
            out.append(add(pts[i], mul(r, off)))
            continue
        d0 = normalize(sub(pts[i], pts[i - 1]))
        d1 = normalize(sub(pts[i + 1], pts[i]))
        r0 = (d0[1], -d0[0])
        r1 = (d1[1], -d1[0])
        bis = normalize(add(r0, r1))
        cosh = dot(bis, r0)
        if abs(off) < 1e-9 or cosh < 1e-3:
            out.append(add(pts[i], mul(r1, off)))
            continue
        k = min(1.0 / cosh, max_miter)
        out.append(add(pts[i], mul(bis, off * k)))
    return out


def project_on_segment(p, a, b):
    """Return (t, closest point, distance) of p onto segment a-b (t clamped to [0, 1])."""
    ab = sub(b, a)
    L2 = dot(ab, ab)
    if L2 < 1e-12:
        return 0.0, a, dist(p, a)
    t = max(0.0, min(1.0, dot(sub(p, a), ab) / L2))
    c = add(a, mul(ab, t))
    return t, c, dist(p, c)


def segment_distance(a, b, c, d):
    """Minimum distance between segments a-b and c-d."""
    if _segments_intersect(a, b, c, d):
        return 0.0
    return min(project_on_segment(a, c, d)[2], project_on_segment(b, c, d)[2],
               project_on_segment(c, a, b)[2], project_on_segment(d, a, b)[2])


def _segments_intersect(a, b, c, d):
    d1 = cross(sub(b, a), sub(c, a))
    d2 = cross(sub(b, a), sub(d, a))
    d3 = cross(sub(d, c), sub(a, c))
    d4 = cross(sub(d, c), sub(b, c))
    return (d1 * d2 < 0) and (d3 * d4 < 0)
