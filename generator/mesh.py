"""Mesh building: boxes, wall pieces, extruded polygons, rings and roofs -> Wavefront OBJ.

The world generator bakes all static architecture into a few OBJ meshes per (visibility level,
material). Webots loads them through ``Mesh { url "..." }`` nodes, which keeps the .wbt small and
the draw-call count low (a few dozen Shapes for the whole building).

Conventions: z up, metres. Faces are counter-clockwise seen from the side their normal points
to. Texture coordinates are planar and in metres times ``uv`` (so textures tile at real scale).
"""

import math
import os

from aliatwin import geom


def _fmt(v):
    s = '%.4f' % v
    s = s.rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s


class Mesh:
    def __init__(self, name='mesh'):
        self.name = name
        self.v = []
        self.vt = []
        self.vn = []
        self.f = []            # list of faces: [(vi, ti, ni), ...] 0-based
        self._vn_cache = {}

    def __len__(self):
        return len(self.f)

    # ------------------------------------------------------------------ low level
    def _n(self, n):
        key = (round(n[0], 4), round(n[1], 4), round(n[2], 4))
        idx = self._vn_cache.get(key)
        if idx is None:
            idx = len(self.vn)
            self.vn.append(key)
            self._vn_cache[key] = idx
        return idx

    def face(self, pts, uvs, normal=None, normals=None):
        """Add a convex polygon (list of 3-D points, CCW seen from the front)."""
        if normal is None and normals is None:
            normal = _newell(pts)
        base_v = len(self.v)
        base_t = len(self.vt)
        self.v.extend(pts)
        self.vt.extend(uvs)
        if normals is not None:
            nis = [self._n(n) for n in normals]
        else:
            ni = self._n(normal)
            nis = [ni] * len(pts)
        self.f.append([(base_v + i, base_t + i, nis[i]) for i in range(len(pts))])

    def quad(self, p0, p1, p2, p3, uv=1.0, mapping='auto', normal=None):
        pts = [p0, p1, p2, p3]
        n = normal or _newell(pts)
        self.face(pts, _planar_uv(pts, n, uv, mapping), n)

    # ------------------------------------------------------------------ boxes
    def box(self, center, size, yaw=0.0, uv=1.0, faces='all', uv_origin=None):
        cx, cy, cz = center
        sx, sy, sz = size[0] / 2, size[1] / 2, size[2] / 2
        c, s = math.cos(yaw), math.sin(yaw)

        def P(x, y, z):
            return (cx + c * x - s * y, cy + s * x + c * y, cz + z)

        corners = {
            '---': P(-sx, -sy, -sz), '+--': P(sx, -sy, -sz), '++-': P(sx, sy, -sz), '-+-': P(-sx, sy, -sz),
            '--+': P(-sx, -sy, sz), '+-+': P(sx, -sy, sz), '+++': P(sx, sy, sz), '-++': P(-sx, sy, sz),
        }
        fx = (c, s, 0.0)
        fy = (-s, c, 0.0)
        spec = {
            'top': (['--+', '+-+', '+++', '-++'], (0, 0, 1)),
            'bottom': (['-+-', '++-', '+--', '---'], (0, 0, -1)),
            'px': (['+--', '++-', '+++', '+-+'], fx),
            'nx': (['-+-', '---', '--+', '-++'], (-fx[0], -fx[1], 0.0)),
            'py': (['++-', '-+-', '-++', '+++'], fy),
            'ny': (['---', '+--', '+-+', '--+'], (-fy[0], -fy[1], 0.0)),
        }
        use = spec.keys() if faces == 'all' else faces
        for k in use:
            keys, n = spec[k]
            pts = [corners[q] for q in keys]
            self.face(pts, _planar_uv(pts, n, uv, 'auto', uv_origin), n)

    def wall_piece(self, a, b, thick, z0, z1, uv=1.0, faces='all', offset=0.0):
        """A box along the 2-D segment a->b (centre line shifted ``offset`` to the left)."""
        L = geom.dist(a, b)
        if L < 1e-4 or z1 - z0 < 1e-4 or thick < 1e-4:
            return
        d = geom.normalize(geom.sub(b, a))
        left = geom.perp_left(d)
        mid = geom.add(geom.lerp(a, b, 0.5), geom.mul(left, offset))
        yaw = math.atan2(d[1], d[0])
        self.box((mid[0], mid[1], (z0 + z1) / 2), (L, thick, z1 - z0), yaw=yaw, uv=uv, faces=faces,
                 uv_origin=a)

    # ------------------------------------------------------------------ polygons
    def polygon(self, poly, z, up=True, uv=1.0):
        poly = geom.ensure_ccw(poly)
        tris = geom.triangulate(poly)
        for i0, i1, i2 in tris:
            p = [poly[i0], poly[i1], poly[i2]]
            if not up:
                p = p[::-1]
            pts = [(q[0], q[1], z) for q in p]
            n = (0.0, 0.0, 1.0 if up else -1.0)
            self.face(pts, [(q[0] * uv, q[1] * uv) for q in p], n)

    def prism(self, poly, z0, z1, top=True, bottom=True, sides=True, uv=1.0, side_uv=None):
        poly = geom.ensure_ccw(poly)
        if top:
            self.polygon(poly, z1, True, uv)
        if bottom:
            self.polygon(poly, z0, False, uv)
        if sides:
            self.extrude_sides(poly, z0, z1, side_uv or uv)

    def extrude_sides(self, poly, z0, z1, uv=1.0, outward=True):
        n = len(poly)
        acc = 0.0
        for i in range(n):
            a = poly[i]
            b = poly[(i + 1) % n]
            L = geom.dist(a, b)
            if L < 1e-5:
                continue
            if outward:
                pts = [(a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)]
            else:
                pts = [(b[0], b[1], z0), (a[0], a[1], z0), (a[0], a[1], z1), (b[0], b[1], z1)]
            uvs = [(acc * uv, z0 * uv), ((acc + L) * uv, z0 * uv), ((acc + L) * uv, z1 * uv), (acc * uv, z1 * uv)]
            if not outward:
                uvs = [uvs[1], uvs[0], uvs[3], uvs[2]]
            self.face(pts, uvs)
            acc += L

    def ring_slab(self, outer, r_in, z0, z1, uv=1.0, steps=96, top=True, bottom=True, sides=True):
        """Slab = convex outer polygon minus a central disk of radius r_in."""
        outer = geom.ensure_ccw(outer)
        angs = [2 * math.pi * k / steps for k in range(steps)]
        for p in outer:
            angs.append(math.atan2(p[1], p[0]) % (2 * math.pi))
        angs = sorted(set(round(a, 6) for a in angs))
        inner_pts, outer_pts = [], []
        for a in angs:
            inner_pts.append(geom.polar(r_in, a))
            outer_pts.append(_ray_poly(outer, a))
        m = len(angs)
        for i in range(m):
            j = (i + 1) % m
            a0, a1, b0, b1 = inner_pts[i], inner_pts[j], outer_pts[i], outer_pts[j]
            if top:
                self.face([(a0[0], a0[1], z1), (b0[0], b0[1], z1), (b1[0], b1[1], z1), (a1[0], a1[1], z1)],
                          [(q[0] * uv, q[1] * uv) for q in (a0, b0, b1, a1)], (0, 0, 1))
            if bottom:
                self.face([(a1[0], a1[1], z0), (b1[0], b1[1], z0), (b0[0], b0[1], z0), (a0[0], a0[1], z0)],
                          [(q[0] * uv, q[1] * uv) for q in (a1, b1, b0, a0)], (0, 0, -1))
            if sides:
                # inner cylinder face (looking into the void)
                self.face([(a1[0], a1[1], z0), (a0[0], a0[1], z0), (a0[0], a0[1], z1), (a1[0], a1[1], z1)],
                          [(0, z0 * uv), (geom.dist(a0, a1) * uv, z0 * uv), (geom.dist(a0, a1) * uv, z1 * uv),
                           (0, z1 * uv)])
        if sides:
            self.extrude_sides(outer, z0, z1, uv)

    def cylinder(self, center, radius, z0, z1, segments=24, top=True, bottom=False, uv=1.0, smooth=True):
        cx, cy = center
        pts = [(cx + radius * math.cos(2 * math.pi * k / segments), cy + radius * math.sin(2 * math.pi * k / segments))
               for k in range(segments)]
        circ = 2 * math.pi * radius
        for k in range(segments):
            a, b = pts[k], pts[(k + 1) % segments]
            na = geom.normalize((a[0] - cx, a[1] - cy))
            nb = geom.normalize((b[0] - cx, b[1] - cy))
            u0 = circ * k / segments * uv
            u1 = circ * (k + 1) / segments * uv
            quad = [(a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)]
            uvs = [(u0, z0 * uv), (u1, z0 * uv), (u1, z1 * uv), (u0, z1 * uv)]
            if smooth:
                self.face(quad, uvs, normals=[(na[0], na[1], 0), (nb[0], nb[1], 0), (nb[0], nb[1], 0), (na[0], na[1], 0)])
            else:
                self.face(quad, uvs)
        if top:
            self.polygon(pts, z1, True, uv)
        if bottom:
            self.polygon(pts, z0, False, uv)

    def cone(self, center, r0, r1, z0, z1, segments=24, uv=1.0):
        """Frustum side (r0 at z0, r1 at z1) with smooth normals."""
        cx, cy = center
        slope = (r0 - r1) / max(1e-6, z1 - z0)
        for k in range(segments):
            a0 = 2 * math.pi * k / segments
            a1 = 2 * math.pi * (k + 1) / segments
            p = [(cx + r0 * math.cos(a0), cy + r0 * math.sin(a0), z0), (cx + r0 * math.cos(a1), cy + r0 * math.sin(a1), z0),
                 (cx + r1 * math.cos(a1), cy + r1 * math.sin(a1), z1), (cx + r1 * math.cos(a0), cy + r1 * math.sin(a0), z1)]
            ns = []
            for a in (a0, a1, a1, a0):
                n = (math.cos(a), math.sin(a), slope)
                L = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2)
                ns.append((n[0] / L, n[1] / L, n[2] / L))
            if r1 < 1e-6:
                # apex: triangle
                self.face([p[0], p[1], p[2]], [(a0 * uv, 0), (a1 * uv, 0), ((a0 + a1) / 2 * uv, 1)], normals=ns[:3])
            else:
                self.face(p, [(a0 * r0 * uv, z0 * uv), (a1 * r0 * uv, z0 * uv), (a1 * r1 * uv, z1 * uv),
                              (a0 * r1 * uv, z1 * uv)], normals=ns)

    def gable_house(self, center, w, d, h_wall, h_roof, yaw, roof_mesh=None):
        """Box house with a gable roof (ridge along the local x axis)."""
        cx, cy = center
        self.box((cx, cy, h_wall / 2), (w, d, h_wall), yaw=yaw, faces=['px', 'nx', 'py', 'ny'])
        m = roof_mesh or self
        c, s = math.cos(yaw), math.sin(yaw)

        def P(x, y, z):
            return (cx + c * x - s * y, cy + s * x + c * y, z)

        ov = 0.35
        x0, x1 = -w / 2 - ov, w / 2 + ov
        y0, y1 = -d / 2 - ov, d / 2 + ov
        zt = h_wall + h_roof
        ze = h_wall - 0.25
        m.quad(P(x0, y0, ze), P(x1, y0, ze), P(x1, 0, zt), P(x0, 0, zt))
        m.quad(P(x1, y1, ze), P(x0, y1, ze), P(x0, 0, zt), P(x1, 0, zt))
        # gable ends
        self.face([P(w / 2, -d / 2, h_wall), P(w / 2, d / 2, h_wall), P(w / 2, 0, zt - 0.05)],
                  [(0, 0), (d, 0), (d / 2, h_roof)])
        self.face([P(-w / 2, d / 2, h_wall), P(-w / 2, -d / 2, h_wall), P(-w / 2, 0, zt - 0.05)],
                  [(0, 0), (d, 0), (d / 2, h_roof)])

    # ------------------------------------------------------------------ output
    def merge(self, other):
        ov, ot, on = len(self.v), len(self.vt), len(self.vn)
        self.v.extend(other.v)
        self.vt.extend(other.vt)
        remap = {}
        for i, n in enumerate(other.vn):
            remap[i] = self._n(n)
        for face in other.f:
            self.f.append([(vi + ov, ti + ot, remap[ni]) for vi, ti, ni in face])

    def split(self, cell_of):
        """Partition the faces by ``cell_of(cx, cy)`` of their centroid -> {cell: Mesh}.

        A merged campus-wide mesh can never be frustum-culled, so every camera and every lidar
        sub-camera draws all of it; compact pieces let the renderer skip what is out of range."""
        parts = {}
        for face in self.f:
            n = len(face)
            cx = sum(self.v[vi][0] for vi, _, _ in face) / n
            cy = sum(self.v[vi][1] for vi, _, _ in face) / n
            key = cell_of(cx, cy)
            m = parts.get(key)
            if m is None:
                m = parts[key] = Mesh('%s_%s' % (self.name, key))
            bv, bt = len(m.v), len(m.vt)
            m.v.extend(self.v[vi] for vi, _, _ in face)
            m.vt.extend(self.vt[ti] for _, ti, _ in face)
            m.f.append([(bv + i, bt + i, m._n(self.vn[ni])) for i, (_, _, ni) in enumerate(face)])
        return parts

    def write_obj(self, path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        lines = ['# ALIA campus generator: %s' % self.name, 'o %s' % self.name]
        lines += ['v %s %s %s' % (_fmt(x), _fmt(y), _fmt(z)) for x, y, z in self.v]
        lines += ['vt %s %s' % (_fmt(u), _fmt(v)) for u, v in self.vt]
        lines += ['vn %s %s %s' % (_fmt(x), _fmt(y), _fmt(z)) for x, y, z in self.vn]
        for face in self.f:
            lines.append('f ' + ' '.join('%d/%d/%d' % (vi + 1, ti + 1, ni + 1) for vi, ti, ni in face))
        with open(path, 'w', encoding='ascii') as fh:
            fh.write('\n'.join(lines) + '\n')
        return len(self.f)

    def to_ifs(self, indent='      '):
        """Inline VRML IndexedFaceSet (for small, per-room meshes such as window panes)."""
        pts = ' '.join('%s %s %s' % (_fmt(x), _fmt(y), _fmt(z)) for x, y, z in self.v)
        tcs = ' '.join('%s %s' % (_fmt(u), _fmt(v)) for u, v in self.vt)
        ci = ' '.join(' '.join(str(vi) for vi, _, _ in face) + ' -1' for face in self.f)
        ti = ' '.join(' '.join(str(t) for _, t, _ in face) + ' -1' for face in self.f)
        return ('IndexedFaceSet {\n%s  coord Coordinate { point [ %s ] }\n%s  texCoord TextureCoordinate { point [ %s ] }\n'
                '%s  coordIndex [ %s ]\n%s  texCoordIndex [ %s ]\n%s}' % (indent, pts, indent, tcs, indent, ci, indent, ti, indent))


def _newell(pts):
    nx = ny = nz = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0, z0 = pts[i]
        x1, y1, z1 = pts[(i + 1) % n]
        nx += (y0 - y1) * (z0 + z1)
        ny += (z0 - z1) * (x0 + x1)
        nz += (x0 - x1) * (y0 + y1)
    L = math.sqrt(nx * nx + ny * ny + nz * nz)
    if L < 1e-12:
        return (0.0, 0.0, 1.0)
    return (nx / L, ny / L, nz / L)


def _planar_uv(pts, n, uv, mapping='auto', origin=None):
    ox, oy = (origin if origin is not None else (0.0, 0.0))
    if abs(n[2]) > 0.7:
        return [(p[0] * uv, p[1] * uv) for p in pts]
    # vertical face: u along the horizontal direction of the face, v = z
    t = geom.normalize((-n[1], n[0]))
    return [(((p[0] - ox) * t[0] + (p[1] - oy) * t[1]) * uv, p[2] * uv) for p in pts]


def _ray_poly(poly, a):
    """Intersection of the ray from the origin at angle a with a convex polygon around the origin."""
    d = (math.cos(a), math.sin(a))
    best = None
    n = len(poly)
    for i in range(n):
        p, q = poly[i], poly[(i + 1) % n]
        e = geom.sub(q, p)
        den = geom.cross(d, e)
        if abs(den) < 1e-12:
            continue
        t = geom.cross(p, e) / den
        u = geom.cross(p, d) / den
        if t > 0 and -1e-9 <= u <= 1 + 1e-9:
            if best is None or t < best:
                best = t
    if best is None:
        best = 0.0
    return (d[0] * best, d[1] * best)
