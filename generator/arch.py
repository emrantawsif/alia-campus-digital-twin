"""Bake the building of ``site_model`` into meshes grouped by (visibility level, material).

Visibility levels drive the cut-away view of the twin: level L is hidden when the viewer looks at
floor L-1 or lower. Floor f's walls, floor finishes and furniture are level f; the slab on top of
floor f (floor of f+1 or a roof/terrace) is level f+1; the hub roof, clerestory and dome are 3.
"""

import math
from collections import defaultdict

import site_model as sm
from aliatwin import geom
from materials import FACADE_OF, FLOOR_OF_KIND, FIN_COLORS
from mesh import Mesh

UV = 1.0


class Baker:
    def __init__(self, site):
        self.site = site
        self.meshes = defaultdict(lambda: Mesh())      # (level, material) -> Mesh
        self.windows = defaultdict(lambda: Mesh())     # (level, room id or None) -> window panes
        self.collision = defaultdict(list)             # floor -> [(cx, cy, cz, sx, sy, sz, yaw)]

    def m(self, level, mat):
        key = (level, mat)
        mesh = self.meshes[key]
        mesh.name = 'L%d_%s' % (level, mat)
        return mesh

    # ------------------------------------------------------------------ public
    def bake(self):
        for w in self.site.walls:
            self.wall(w)
        for s in self.site.slabs:
            self.slab(s)
        for fin in self.site.finishes:
            self.finish(fin)
        self.atrium()
        for item in self.site.roof_items:
            self.roof_item(item)
        for fu in self.site.furniture:
            self.furniture(fu)
        self.stairs()
        self.floor_colliders()
        return self

    # ------------------------------------------------------------------ walls
    def wall(self, w):
        zf = sm.floor_z(w.floor)
        z0, z1 = zf + w.z0, zf + w.z1
        lvl = w.level
        if w.kind == 'rail':
            self._rail(w, z0, z1, lvl)
            return
        if w.kind == 'glass':
            self._glass_wall(w, z0, z1, lvl)
            return
        if w.kind == 'parapet':
            mat = FACADE_OF.get(w.finish or 'wood', 'wood')
            self.m(lvl, mat).wall_piece(w.p0, w.p1, w.thick, z0, z1, uv=UV)
            self.m(lvl, 'steel_dark').wall_piece(w.p0, w.p1, w.thick + 0.06, z1, z1 + 0.06, uv=UV)
            return
        pieces = self._pieces(w)
        ext = w.kind == 'ext'
        if ext:
            out_sign = self._outward_sign(w)
            facade = FACADE_OF.get(w.finish or 'wood', 'wood')
            t_out = 0.14
            t_in = w.thick - t_out
            off_out = -out_sign * (w.thick / 2 - t_out / 2)  # offset to the left is positive
            off_in = out_sign * (w.thick / 2 - t_in / 2)
        for (t0, t1, a, b) in pieces:
            za, zb = zf + a, zf + b
            pa, pb = w.point_at(t0), w.point_at(t1)
            if ext:
                self.m(lvl, facade).wall_piece(pa, pb, t_out, za, zb, uv=UV, offset=off_out)
                self.m(lvl, 'plaster').wall_piece(pa, pb, t_in, za, zb, uv=UV, offset=off_in)
            else:
                self.m(lvl, 'plaster').wall_piece(pa, pb, w.thick, za, zb, uv=UV)
        # openings: window panes + frames, door frames and leaves
        for o in w.openings:
            pa, pb = w.point_at(o.t0), w.point_at(o.t1)
            if o.kind == 'window':
                zs, zh = zf + o.sill, zf + o.head
                pane = self.windows[(lvl, o.room)]
                pane.wall_piece(pa, pb, 0.03, zs, zh, uv=UV)
                frame = self.m(lvl, 'steel_dark')
                frame.wall_piece(pa, pb, w.thick * 0.6, zs - 0.05, zs, uv=UV)
                frame.wall_piece(pa, pb, w.thick * 0.6, zh, zh + 0.05, uv=UV)
                frame.wall_piece(pa, geom.lerp(pa, pb, 0.06 / max(0.06, o.t1 - o.t0)), w.thick * 0.6, zs, zh)
                frame.wall_piece(geom.lerp(pb, pa, 0.06 / max(0.06, o.t1 - o.t0)), pb, w.thick * 0.6, zs, zh)
                if o.t1 - o.t0 > 2.0:  # mullions
                    n = int((o.t1 - o.t0) // 1.4)
                    for k in range(1, n + 1):
                        c = geom.lerp(pa, pb, k / (n + 1))
                        d = geom.normalize(geom.sub(pb, pa))
                        frame.wall_piece(geom.sub(c, geom.mul(d, 0.025)), geom.add(c, geom.mul(d, 0.025)),
                                         w.thick * 0.5, zs, zh)
                if ext and o.sill > 0.2:  # sill board
                    out_sign = self._outward_sign(w)
                    self.m(lvl, 'steel').wall_piece(pa, pb, 0.12, zs - 0.06, zs - 0.02,
                                                    offset=-out_sign * (w.thick / 2 + 0.03))
            elif o.kind == 'door':
                zh = zf + o.head
                fr = self.m(lvl, 'furn_white')
                fr.wall_piece(pa, pb, w.thick + 0.04, zh, zh + 0.07)
                d = geom.normalize(geom.sub(pb, pa))
                fr.wall_piece(pa, geom.add(pa, geom.mul(d, 0.06)), w.thick + 0.04, zf, zh)
                fr.wall_piece(geom.sub(pb, geom.mul(d, 0.06)), pb, w.thick + 0.04, zf, zh)
                if o.leaf == 'swing':
                    self._door_leaf(w, o, pa, pb, zf, zh, lvl)
            elif o.kind == 'smartdoor':
                zh = zf + o.head
                fr = self.m(lvl, 'steel')
                d = geom.normalize(geom.sub(pb, pa))
                fr.wall_piece(pa, pb, w.thick + 0.1, zh, zh + 0.12)
                fr.wall_piece(geom.sub(pa, geom.mul(d, 0.1)), pa, w.thick + 0.1, zf, zh + 0.12)
                fr.wall_piece(pb, geom.add(pb, geom.mul(d, 0.1)), w.thick + 0.1, zf, zh + 0.12)
        # collisions (robots only care about the lower 1.6 m): solid between door-like openings
        if w.kind in ('int', 'ext') and w.level == w.floor:
            cuts = sorted((o.t0, o.t1) for o in w.openings if o.kind in ('door', 'smartdoor', 'passage'))
            t = 0.0
            for t0, t1 in cuts + [(w.length, w.length)]:
                if t0 - t > 0.05:
                    self._collide_piece(w, t, t0, zf, zf + 1.6)
                t = max(t, t1)

    def _collide_piece(self, w, t0, t1, z0, z1):
        pa, pb = w.point_at(t0), w.point_at(t1)
        mid = geom.lerp(pa, pb, 0.5)
        yaw = geom.heading(pa, pb)
        self.collision[w.floor].append((mid[0], mid[1], (z0 + z1) / 2, geom.dist(pa, pb), w.thick, z1 - z0, yaw))

    def _pieces(self, w):
        """Solid parts of a wall as (t0, t1, z_from, z_to) relative to the floor."""
        L = w.length
        ops = sorted(w.openings, key=lambda o: o.t0)
        out = []
        t = 0.0
        for o in ops:
            if o.t0 > t + 1e-4:
                out.append((t, o.t0, w.z0, w.z1))
            if o.sill > w.z0 + 1e-4:
                out.append((o.t0, o.t1, w.z0, o.sill))
            if o.head < w.z1 - 1e-4:
                out.append((o.t0, o.t1, o.head, w.z1))
            t = max(t, o.t1)
        if t < L - 1e-4:
            out.append((t, L, w.z0, w.z1))
        return out

    def _outward_sign(self, w):
        """+1 if the outside is to the right of p0->p1, -1 if to the left."""
        mid = geom.lerp(w.p0, w.p1, 0.5)
        d = geom.normalize(geom.sub(w.p1, w.p0))
        right = (d[1], -d[0])
        probe_r = geom.add(mid, geom.mul(right, 0.6))
        probe_l = geom.sub(mid, geom.mul(right, 0.6))
        inside_r = self._inside_building(probe_r, w.floor)
        inside_l = self._inside_building(probe_l, w.floor)
        if inside_l and not inside_r:
            return 1
        if inside_r and not inside_l:
            return -1
        # fall back: away from the origin
        return 1 if geom.dot(right, mid) > 0 else -1

    def _inside_building(self, p, floor):
        for (zone, f), poly in self.site.footprints.items():
            if f == floor and geom.point_in_polygon(p, poly):
                return True
        return False

    def _door_leaf(self, w, o, pa, pb, zf, zh, lvl):
        d = geom.normalize(geom.sub(pb, pa))
        right = (d[1], -d[0])
        # the room is on the side of the room centroid (or away from the hub centre)
        side = 1
        if o.room:
            try:
                c = self.site.room(o.room).centroid
                side = 1 if geom.dot(geom.sub(c, pa), right) > 0 else -1
            except KeyError:
                pass
        else:
            mid = geom.lerp(pa, pb, 0.5)
            side = 1 if geom.dot(right, mid) > 0 else -1
        hinge = geom.add(pa, geom.mul(right, side * w.thick / 2))
        width = geom.dist(pa, pb) - 0.12
        leaf_end = geom.add(hinge, geom.mul(right, side * width))
        self.m(lvl, 'door_leaf').wall_piece(hinge, leaf_end, 0.045, zf + 0.01, zh - 0.02,
                                            offset=0.03 * side)

    def _rail(self, w, z0, z1, lvl):
        self.m(lvl, 'glass_rail').wall_piece(w.p0, w.p1, 0.025, z0 + 0.05, z1 - 0.05)
        self.m(lvl, 'steel').wall_piece(w.p0, w.p1, 0.06, z1 - 0.05, z1)
        if w.level == w.floor:
            mid = geom.lerp(w.p0, w.p1, 0.5)
            self.collision[w.floor].append((mid[0], mid[1], (z0 + z1) / 2, w.length, 0.08, z1 - z0,
                                            geom.heading(w.p0, w.p1)))

    def _glass_wall(self, w, z0, z1, lvl):
        L = w.length
        cuts = sorted((o.t0, o.t1) for o in w.openings)
        t = 0.0
        segs = []
        for t0, t1 in cuts:
            if t0 > t:
                segs.append((t, t0))
            t = max(t, t1)
        if t < L:
            segs.append((t, L))
        glass = self.m(lvl, 'glass_clear')
        frame = self.m(lvl, 'steel_dark')
        for t0, t1 in segs:
            pa, pb = w.point_at(t0), w.point_at(t1)
            glass.wall_piece(pa, pb, 0.02, z0, z1)
            n = max(1, int((t1 - t0) // 1.3))
            for k in range(n + 1):
                c = w.point_at(t0 + (t1 - t0) * k / n)
                d = geom.normalize(geom.sub(w.p1, w.p0))
                frame.wall_piece(geom.sub(c, geom.mul(d, 0.03)), geom.add(c, geom.mul(d, 0.03)), 0.08, z0, z1)
            frame.wall_piece(pa, pb, 0.08, z1 - 0.06, z1)
            frame.wall_piece(pa, pb, 0.08, z0, z0 + 0.05)
            if w.level == w.floor:
                mid = geom.lerp(pa, pb, 0.5)
                self.collision[w.floor].append((mid[0], mid[1], z0 + 0.8, t1 - t0, 0.08, 1.6,
                                                geom.heading(pa, pb)))
        for o in w.openings:
            pa, pb = w.point_at(o.t0), w.point_at(o.t1)
            frame.wall_piece(pa, pb, 0.1, z0 + o.head, z0 + o.head + 0.08)
            if z1 - (z0 + o.head) > 0.1:
                glass.wall_piece(pa, pb, 0.02, z0 + o.head + 0.08, z1)

    # ------------------------------------------------------------------ slabs
    def slab(self, s):
        z1 = s['z_top']
        z0 = z1 - s['thick']
        lvl = s['level']
        top = {'plaza': 'plaza', 'floor': 'concrete', 'terrace': 'deck', 'green': 'green_roof', 'gallery': 'gallery',
               'canopy': 'canopy'}.get(s['top'], 'concrete')
        side = s['side']
        if side.startswith('facade_'):
            side = FACADE_OF.get(side[len('facade_'):], 'wood')
        elif side == 'steel':
            side = 'steel_dark'
        bottom = 'plaster' if z0 > 0.5 else 'concrete'
        if s.get('hole_r'):
            self.m(lvl, top).ring_slab(s['poly'], s['hole_r'], z0, z1, top=True, bottom=False, sides=False)
            self.m(lvl, bottom).ring_slab(s['poly'], s['hole_r'], z0, z1, top=False, bottom=True, sides=False)
            self.m(lvl, side).ring_slab(s['poly'], s['hole_r'], z0, z1, top=False, bottom=False, sides=True)
        else:
            self.m(lvl, top).prism(s['poly'], z0, z1, top=True, bottom=False, sides=False)
            self.m(lvl, bottom).prism(s['poly'], z0, z1, top=False, bottom=True, sides=False)
            self.m(lvl, side).prism(s['poly'], z0, z1, top=False, bottom=False, sides=True)

    def finish(self, fin):
        mat = FLOOR_OF_KIND.get(fin['color'], 'floor_corridor')
        self.m(fin['level'], mat).polygon(fin['poly'], fin['z'] + 0.004, True, uv=UV)

    # ------------------------------------------------------------------ atrium, fins, dome
    def atrium(self):
        r_fin = sm.HUB_VOID_R + 0.06
        top = sm.CLERESTORY_TOP
        for k in range(sm.N_RING):
            a = sm.RING_PHASE + k * sm.RING_STEP
            c = geom.polar(r_fin, a)
            col = int(k * len(FIN_COLORS) / sm.N_RING) % len(FIN_COLORS)
            # fins run through every floor; split per level so the cut-away hides the upper part
            for lvl, (za, zb) in enumerate(((0.0, sm.floor_z(1)), (sm.floor_z(1), sm.floor_z(2)),
                                            (sm.floor_z(2), sm.floor_z(3)), (sm.floor_z(3), top))):
                self.m(lvl, 'fin%d' % col).box((c[0], c[1], (za + zb) / 2), (0.55, 0.12, zb - za), yaw=a)
            if True:
                self.collision[0].append((c[0], c[1], 0.8, 0.55, 0.14, 1.6, a))
        # clerestory: glass drum between the fins above the roof, with a ring beam on top
        drum = self.m(3, 'glass_clear')
        n = 64
        for k in range(n):
            a0 = 2 * math.pi * k / n
            a1 = 2 * math.pi * (k + 1) / n
            p0 = geom.polar(sm.HUB_VOID_R + 0.25, a0)
            p1 = geom.polar(sm.HUB_VOID_R + 0.25, a1)
            drum.wall_piece(p0, p1, 0.03, sm.floor_z(3), top)
        ring = self.m(3, 'steel')
        ring.ring_slab(geom.regular_polygon(64, sm.HUB_VOID_R + 0.9), sm.HUB_VOID_R - 0.15, top, top + 0.35)
        # glass dome with radial ribs
        self.m(3, 'dome').cone((0.0, 0.0), sm.HUB_VOID_R + 0.6, 1.4, top + 0.35, sm.DOME_APEX, segments=48)
        self.m(3, 'dome').cone((0.0, 0.0), 1.4, 0.0, sm.DOME_APEX, sm.DOME_APEX + 0.35, segments=24)
        rib = self.m(3, 'steel')
        for k in range(16):
            a = 2 * math.pi * k / 16
            p0 = geom.polar(sm.HUB_VOID_R + 0.6, a)
            p1 = geom.polar(1.4, a)
            steps = 6
            for i in range(steps):
                q0 = geom.lerp(p0, p1, i / steps)
                q1 = geom.lerp(p0, p1, (i + 1) / steps)
                z0 = top + 0.35 + (sm.DOME_APEX - top - 0.35) * i / steps
                z1 = top + 0.35 + (sm.DOME_APEX - top - 0.35) * (i + 1) / steps
                rib.wall_piece(q0, q1, 0.12, z0 + 0.02, z1 + 0.1)
        # plaza floor ring around the colonnade and the fountain basin are furniture/PROTOs

    # ------------------------------------------------------------------ roof items
    def roof_item(self, it):
        k = it['kind']
        if k == 'pv':
            lvl = 3
            c, s = math.cos(it['yaw']), math.sin(it['yaw'])
            # a tilted panel facing south: raise one long edge
            w, l, tilt = it['w'], it['l'], it['tilt']
            h = w * math.sin(tilt)
            cx, cy, z = it['x'], it['y'], it['z']
            # local frame: x along l, y across w (tilt about x)
            ux = (math.cos(it['yaw'] + math.pi / 2), math.sin(it['yaw'] + math.pi / 2))
            uy = (math.cos(it['yaw']), math.sin(it['yaw']))
            pts = []
            for (a, b, zz) in ((-l / 2, -w / 2, z + 0.25), (l / 2, -w / 2, z + 0.25), (l / 2, w / 2, z + 0.25 + h),
                               (-l / 2, w / 2, z + 0.25 + h)):
                pts.append((cx + ux[0] * a + uy[0] * b, cy + ux[1] * a + uy[1] * b, zz))
            self.m(lvl, 'pv').quad(*pts)
            self.m(lvl, 'steel_dark').quad(pts[1], pts[0], pts[3], pts[2])
            for (a, b, hh) in ((-l / 2 + 0.2, w / 2 - 0.1, 0.25 + h), (l / 2 - 0.2, w / 2 - 0.1, 0.25 + h)):
                p = (cx + ux[0] * a + uy[0] * b, cy + ux[1] * a + uy[1] * b)
                self.m(lvl, 'steel').box((p[0], p[1], z + hh / 2), (0.06, 0.06, hh))
            _ = (c, s)
        elif k == 'planter':
            lvl = it['level']
            self.m(lvl, 'wood_dark').box((it['x'], it['y'], it['z'] + 0.25), (1.4, 0.6, 0.5), yaw=it['yaw'])
            self.m(lvl, 'plant').box((it['x'], it['y'], it['z'] + 0.62), (1.25, 0.5, 0.25), yaw=it['yaw'])
        elif k == 'terrace_seat':
            lvl = it['level']
            self.m(lvl, 'furn_wood').box((it['x'], it['y'], it['z'] + 0.22), (1.6, 0.5, 0.08), yaw=it['yaw'])
            self.m(lvl, 'furn_metal').box((it['x'], it['y'], it['z'] + 0.1), (1.5, 0.4, 0.2), yaw=it['yaw'])

    # ------------------------------------------------------------------ furniture
    def furniture(self, fu):
        k = fu['kind']
        lvl = fu.get('level', 0)
        x, y, z, yaw = fu['x'], fu['y'], fu['z'], fu['yaw']
        M = self.m

        def B(mat, dx, dy, dz, sx, sy, sz):
            c, s = math.cos(yaw), math.sin(yaw)
            M(lvl, mat).box((x + c * dx - s * dy, y + s * dx + c * dy, z + dz), (sx, sy, sz), yaw=yaw)

        if k in ('bed', 'care_bed'):
            # bed along yaw: head at -x
            B('furn_metal' if k == 'care_bed' else 'furn_wood', 0, 0, 0.22, 2.05, 1.0 if k == 'care_bed' else 1.45, 0.16)
            B('furn_linen', 0.08, 0, 0.38, 1.9, 0.94 if k == 'care_bed' else 1.38, 0.18)
            B('furn_white', -0.78, 0, 0.52, 0.42, 0.7, 0.12)
            B('furn_blue', 0.35, 0, 0.49, 1.05, 0.96 if k == 'care_bed' else 1.4, 0.05)
            B('furn_metal' if k == 'care_bed' else 'furn_wood', -1.0, 0, 0.45, 0.06, 1.0, 0.9)
            for dx in (-0.95, 0.95):
                for dy in (-0.42, 0.42):
                    B('furn_metal', dx, dy, 0.08, 0.06, 0.06, 0.16)
        elif k == 'wardrobe':
            B('furn_white', 0, 0, 1.0, 0.6, 1.2, 2.0)
        elif k == 'side_table':
            B('furn_wood', 0, 0, 0.35, 0.5, 0.45, 0.7)
        elif k == 'armchair':
            B('furn_green', 0, 0, 0.25, 0.8, 0.8, 0.45)
            B('furn_green', -0.32, 0, 0.6, 0.16, 0.8, 0.6)
            B('furn_green', 0.05, 0.36, 0.55, 0.7, 0.1, 0.3)
            B('furn_green', 0.05, -0.36, 0.55, 0.7, 0.1, 0.3)
        elif k in ('round_table', 'cafe_table'):
            M(lvl, 'furn_wood').cylinder((x, y), 0.45, z + 0.70, z + 0.74, segments=16, bottom=True)
            M(lvl, 'furn_metal').cylinder((x, y), 0.04, z, z + 0.70, segments=8, top=False)
            M(lvl, 'furn_metal').cylinder((x, y), 0.25, z, z + 0.02, segments=12)
            if k == 'cafe_table':
                for j in range(2):
                    a = yaw + j * math.pi
                    cx, cy = x + 0.75 * math.cos(a + math.pi / 2), y + 0.75 * math.sin(a + math.pi / 2)
                    M(lvl, 'furn_orange').box((cx, cy, z + 0.45), (0.42, 0.42, 0.05))
                    M(lvl, 'furn_metal').box((cx, cy, z + 0.22), (0.05, 0.05, 0.44))
        elif k in ('group_table', 'dining_table'):
            B('furn_wood', 0, 0, 0.72, 2.2 if k == 'dining_table' else 1.8, 1.0, 0.05)
            for dx in (-0.95, 0.95):
                for dy in (-0.42, 0.42):
                    B('furn_metal', dx * (1.0 if k == 'dining_table' else 0.8), dy, 0.35, 0.05, 0.05, 0.7)
            for dx in (-0.8, 0.0, 0.8):
                for dy in (-0.78, 0.78):
                    B('furn_orange' if k == 'dining_table' else 'furn_blue', dx, dy, 0.45, 0.42, 0.42, 0.05)
                    B('furn_metal', dx, dy, 0.22, 0.05, 0.05, 0.44)
        elif k == 'kitchenette':
            L = fu.get('length', 3.0)
            B('furn_white', 0, 0, 0.45, L, 0.62, 0.9)
            B('steel', 0, 0, 0.92, L, 0.64, 0.04)
            B('furn_white', 0, -0.05, 1.85, L, 0.38, 0.7)
        elif k == 'counter':
            L = fu.get('length', 3.0)
            B('steel', 0, 0, 0.5, L, 0.7, 1.0)
        elif k == 'sofa':
            B('furn_blue', 0, 0, 0.22, 2.0, 0.9, 0.44)
            B('furn_blue', -0.38, 0, 0.6, 0.18, 2.0 * 0 + 0.9, 0.5)
            B('furn_blue', -0.36, 0, 0.6, 0.2, 2.0, 0.5)
        elif k == 'plant':
            M(lvl, 'wood_dark').cylinder((x, y), 0.25, z, z + 0.45, segments=10)
            M(lvl, 'plant').cone((x, y), 0.45, 0.05, z + 0.45, z + 1.6, segments=8)
        elif k == 'tv':
            B('screen', 0, 0, 1.3, 0.06, 1.4, 0.8)
        elif k == 'desk':
            B('furn_white', 0, 0, 0.73, 1.6, 0.8, 0.04)
            B('furn_metal', 0, 0.35, 0.36, 1.5, 0.04, 0.7)
            B('screen', 0.25, 0, 1.0, 0.04, 0.6, 0.38)
        elif k == 'video_wall':
            B('screen', 0, 0, 1.6, 0.08, 4.2, 1.9)
        elif k == 'shelf':
            B('furn_white', 0, 0, 1.0, 0.5, 2.0, 2.0)
        elif k == 'reception_desk':
            B('wood', 0, 0, 0.55, 0.7, 3.2, 1.1)
            B('furn_white', 0, 0, 1.12, 0.8, 3.3, 0.04)
        elif k == 'bench':
            B('furn_wood', 0, 0, 0.45, 1.8, 0.45, 0.06)
            B('furn_wood', 0, 0.2, 0.75, 1.8, 0.06, 0.4)
            for dx in (-0.8, 0.8):
                B('furn_metal', dx, 0, 0.22, 0.06, 0.4, 0.44)
        elif k == 'market_stall':
            B('furn_wood', 0, 0, 0.45, 2.4, 1.0, 0.9)
            for dx in (-1.15, 1.15):
                for dy in (-0.45, 0.45):
                    B('furn_metal', dx, dy, 1.25, 0.05, 0.05, 2.5)
            awn = ['awning_red', 'awning_yellow', 'awning_blue'][int(abs(x * 7 + y * 3)) % 3]
            B(awn, 0, 0, 2.5, 2.6, 1.3, 0.08)
            B('furn_orange', -0.6, 0, 0.98, 0.5, 0.6, 0.14)
            B('plant', 0.4, 0, 0.98, 0.7, 0.6, 0.14)
        elif k in ('fountain', 'plaza_tree'):
            pass  # PROTOs (StoneFountain, PottedTree) placed by build_world
        else:
            B('furn_white', 0, 0, 0.4, 0.6, 0.6, 0.8)

    # ------------------------------------------------------------------ stairs
    def stairs(self):
        for st in self.site.stairs:
            for f in sm.FLOORS:
                a = st['angle']
                fr = geom.Frame(a)
                z = sm.floor_z(f)
                # two flights in the core (purely visual)
                rise = sm.FLOOR_H / 18
                for i in range(9):
                    u = 14.3 + i * 0.28
                    self.m(f, 'concrete').box(fr.to_world(u, -0.65) + (z + rise * (i + 0.5),),
                                              (0.28, 1.1, rise * (i + 1)), yaw=a)
                    self.m(f, 'concrete').box(fr.to_world(u, 0.65) + (z + sm.FLOOR_H / 2 + rise * (i + 0.5) -
                                                                      rise * (i + 1) / 2 + rise * (i + 1) / 2,),
                                              (0.28, 1.1, rise), yaw=a)
                self.m(f, 'steel').wall_piece(fr.to_world(14.2, 0.0), fr.to_world(16.9, 0.0), 0.05, z, z + 2.6)

    # ------------------------------------------------------------------ colliders for floors
    def floor_colliders(self):
        """Boxes approximating the walkable slabs of the upper floors (the ground is one big box)."""
        for f in (1, 2):
            z = sm.floor_z(f)
            # hub gallery and rooms: 48 wedge boxes from the void edge to the octagon
            n = 48
            for k in range(n):
                a = 2 * math.pi * (k + 0.5) / n
                r0, r1 = sm.HUB_VOID_R - 0.02, sm.OCT_R
                width = 2 * r1 * math.sin(math.pi / n) + 0.3
                c = geom.polar((r0 + r1) / 2, a)
                self.collision[f].append((c[0], c[1], z - 0.15, r1 - r0, width, 0.3, a))
            for w in sm.WINGS:
                if f not in w['lengths']:
                    continue
                fr = sm.wing_frame(w)
                uc = sm.wing_cap_center(w, f)
                u0 = sm.HUB_APOTHEM - 0.6
                c = fr.to_world((u0 + uc) / 2, 0.0)
                self.collision[f].append((c[0], c[1], z - 0.15, uc - u0, w['width'], 0.3, fr.angle))
                half = w['width'] / 2
                for i in range(6):
                    a = -math.pi / 2 + math.pi * (i + 0.5) / 6
                    du = half * math.cos(a) / 2
                    dv = half * math.sin(a) / 2
                    c = fr.to_world(uc + du, dv)
                    self.collision[f].append((c[0], c[1], z - 0.15, half, 2 * half * math.sin(math.pi / 12) + 0.6,
                                              0.3, fr.angle + a))
            for s in self.site.slabs:
                if s['level'] == f and s['top'] == 'gallery' and not s.get('hole_r'):
                    poly = s['poly']
                    c = geom.polygon_centroid(poly)
                    L = geom.dist(poly[0], poly[1])
                    W = geom.dist(poly[1], poly[2])
                    self.collision[f].append((c[0], c[1], z - 0.15, L, W, 0.3, geom.heading(poly[0], poly[1])))
