"""Outdoor site of the campus: ground, roads, paths, pond, pasture, playground, gardens,
neighbourhood massing models, parking, parcel station, street lamps and trees.

Returns meshes (always visible, 'site' level) plus VRML text for PROTO instances.
"""

import math
import random
from collections import defaultdict

import site_model as sm
from aliatwin import geom
from materials import vec, fmt
from mesh import Mesh


class Landscape:
    def __init__(self, site):
        self.site = site
        self.o = site.outdoor
        self.meshes = defaultdict(lambda: Mesh())
        self.protos = []          # VRML text snippets
        self.proto_names = set()  # EXTERNPROTO names used
        self.lamps = []           # street lamp heads (x, y, z) for night lighting
        self.bench_xy = []        # park bench centres (the lamps keep off them)
        self.collision = []       # boxes for the outdoor robot (cx, cy, cz, sx, sy, sz, yaw)
        self.trees_file_rows = []

    def m(self, mat):
        mesh = self.meshes[mat]
        mesh.name = 'site_' + mat
        return mesh

    def build(self):
        self.ground()
        self.roads()
        self.paths()
        self.pond()
        self.pasture()
        self.gardens()
        self.playground()
        self.parking()
        self.houses()
        self.street_furniture()
        self.trees()
        return self

    # ---------------------------------------------------------------- ground
    def ground(self):
        g = self.o['ground']
        q = [(g['xmin'], g['ymin']), (g['xmax'], g['ymin']), (g['xmax'], g['ymax']), (g['xmin'], g['ymax'])]
        self.m('grass').polygon(q, -0.02, True, uv=1.0)

    def _strip(self, mat, pts, width, z, uv=1.0, caps=True):
        """A flat ribbon along a polyline."""
        mesh = self.m(mat)
        hw = width / 2
        n = len(pts)
        offs_l = geom.offset_polyline(pts, [-hw] * n)   # negative offset = left
        offs_r = geom.offset_polyline(pts, [hw] * n)
        acc = 0.0
        for i in range(n - 1):
            L = geom.dist(pts[i], pts[i + 1])
            a, b, c, d = offs_r[i], offs_r[i + 1], offs_l[i + 1], offs_l[i]
            mesh.face([(a[0], a[1], z), (b[0], b[1], z), (c[0], c[1], z), (d[0], d[1], z)],
                      [(a[0] * uv, a[1] * uv), (b[0] * uv, b[1] * uv), (c[0] * uv, c[1] * uv), (d[0] * uv, d[1] * uv)],
                      (0, 0, 1))
            acc += L
        if caps:
            for p in (pts[0], pts[-1]):
                circ = [geom.add(p, geom.polar(hw, 2 * math.pi * k / 12)) for k in range(12)]
                mesh.polygon(circ, z - 0.001, True, uv)

    def roads(self):
        for rd in self.o['roads']:
            a, b = rd['pts']
            self._strip('asphalt', [a, b], rd['width'], 0.005, uv=1.0, caps=False)
            # dashed centre line and solid edge lines
            d = geom.normalize(geom.sub(b, a))
            L = geom.dist(a, b)
            left = geom.perp_left(d)
            t = 2.0
            while t < L - 2.0:
                p0 = geom.add(a, geom.mul(d, t))
                p1 = geom.add(a, geom.mul(d, t + 3.0))
                self.m('road_line').wall_piece(p0, p1, 0.15, 0.006, 0.009)
                t += 9.0
            for side in (-1, 1):
                off = geom.mul(left, side * (rd['width'] / 2 - 0.3))
                self.m('road_line').wall_piece(geom.add(a, off), geom.add(b, off), 0.12, 0.006, 0.009)
            # kerbs / sidewalks
            for side in (-1, 1):
                off = geom.mul(left, side * (rd['width'] / 2 + 1.1))
                self._strip('paving', [geom.add(a, off), geom.add(b, off)], 2.0, 0.03, uv=1.0, caps=False)

    def paths(self):
        for name, pts in self.o['paths'].items():
            self._strip('path', pts, path_width(name), 0.012, uv=1.0)
        # entrance plaza in front of the vestibule
        ent = self.site.nav.nodes['F0:ENTRANCE:OUT']
        fr = geom.Frame(math.radians(sm.ENTRANCE_ANGLE))
        plaza = [fr.to_world(sm.VESTIBULE_OUT_R, -4.0), fr.to_world(sm.VESTIBULE_OUT_R + 11.0, -7.5),
                 fr.to_world(sm.VESTIBULE_OUT_R + 11.0, 7.5), fr.to_world(sm.VESTIBULE_OUT_R, 4.0)]
        self.m('paving').polygon(plaza, 0.016, True, uv=1.0)
        _ = ent
        # service yard at the kitchen's goods entrance
        fr2 = geom.Frame(math.radians(sm.SERVICE_ANGLE))
        yard = [fr2.to_world(sm.OCT_R - 0.5, -3.0), fr2.to_world(sm.OCT_R + 14.0, -6.0),
                fr2.to_world(sm.OCT_R + 14.0, 6.0), fr2.to_world(sm.OCT_R - 0.5, 3.0)]
        self.m('paving').polygon(yard, 0.016, True, uv=1.0)

    # ---------------------------------------------------------------- water
    def pond(self):
        p = self.o['pond']
        fr = geom.Frame(p['angle'], (p['cx'], p['cy']))
        n = 48
        shore = [fr.to_world((p['rx'] + 1.6) * math.cos(2 * math.pi * k / n) * (1 + 0.06 * math.sin(3 * k)),
                             (p['ry'] + 1.6) * math.sin(2 * math.pi * k / n)) for k in range(n)]
        self.m('shore').polygon(shore, 0.0, True, uv=0.5)
        water = [fr.to_world(p['rx'] * math.cos(2 * math.pi * k / n) * (1 + 0.06 * math.sin(3 * k)),
                             p['ry'] * math.sin(2 * math.pi * k / n)) for k in range(n)]
        self.pond_poly = water
        # the water surface is its own node (twin_core raises it after rain); store the polygon
        # reeds around the shore
        rnd = random.Random(3)
        for k in range(0, n, 2):
            q = shore[k]
            for j in range(3):
                x = q[0] + rnd.uniform(-0.5, 0.5)
                y = q[1] + rnd.uniform(-0.5, 0.5)
                self.m('plant').box((x, y, 0.45), (0.08, 0.08, 0.9 + rnd.uniform(-0.2, 0.3)))
        # a little wooden jetty
        a = fr.to_world(p['rx'] * 0.95, 0.0)
        b = fr.to_world(p['rx'] + 4.0, 0.0)
        self.m('deck').wall_piece(a, b, 1.6, 0.25, 0.33)
        for t in (0.15, 0.5, 0.85):
            c = geom.lerp(a, b, t)
            for s in (-0.7, 0.7):
                q = geom.add(c, geom.mul(geom.perp_left(geom.normalize(geom.sub(b, a))), s))
                self.m('fence_wood').box((q[0], q[1], 0.12), (0.12, 0.12, 0.3))

    # ---------------------------------------------------------------- pasture
    def pasture(self):
        poly = self.o['pasture']
        self.m('meadow').polygon(poly, -0.01, True, uv=1.0)
        n = len(poly)
        for i in range(n):
            a, b = poly[i], poly[(i + 1) % n]
            L = geom.dist(a, b)
            k = max(1, int(L / 2.5))
            for j in range(k + 1):
                p = geom.lerp(a, b, j / k)
                self.m('fence_wood').box((p[0], p[1], 0.55), (0.12, 0.12, 1.1))
            for h in (0.45, 0.9):
                self.m('fence_wood').wall_piece(a, b, 0.05, h, h + 0.1)
        sh = self.o['shelter']
        c, s = math.cos(sh['yaw']), math.sin(sh['yaw'])

        def P(dx, dy):
            return (sh['x'] + c * dx - s * dy, sh['y'] + s * dx + c * dy)

        for dx in (-3.0, 3.0):
            for dy in (-2.0, 2.0):
                p = P(dx, dy)
                self.m('fence_wood').box((p[0], p[1], 1.25), (0.18, 0.18, 2.5))
        p0 = P(0, 0)
        self.m('wood_dark').box((p0[0], p0[1], 2.55), (7.0, 5.0, 0.15), yaw=sh['yaw'])
        back = P(0, 2.0)
        self.m('wood_dark').box((back[0], back[1], 1.25), (6.4, 0.1, 2.4), yaw=sh['yaw'])
        trough = P(1.5, -2.8)
        self.m('steel').box((trough[0], trough[1], 0.3), (1.6, 0.5, 0.4), yaw=sh['yaw'])

    # ---------------------------------------------------------------- gardens
    def gardens(self):
        g = self.o['sensory_garden']
        rnd = random.Random(11)
        # raised beds in a flower pattern (Versorgungs- und Sinnesgarten)
        for k in range(6):
            a = 2 * math.pi * k / 6
            c = geom.add((g['cx'], g['cy']), geom.polar(g['r'] * 0.6, a))
            self.m('wood_dark').box((c[0], c[1], 0.3), (2.8, 1.2, 0.6), yaw=a + math.pi / 2)
            mat = ['flowers_pink', 'flowers_purple', 'flowers_yellow', 'plant'][k % 4]
            self.m(mat).box((c[0], c[1], 0.66), (2.6, 1.0, 0.14), yaw=a + math.pi / 2)
        circ = [geom.add((g['cx'], g['cy']), geom.polar(g['r'] * 0.35, 2 * math.pi * k / 24)) for k in range(24)]
        self.m('path').polygon(circ, 0.013, True, uv=1.0)
        self.protos.append(self._proto('Pergolas', g['cx'], g['cy'], 0.0, rnd.uniform(0, 1), name='sensory garden pergola'))
        # vegetable beds in front of the dementia wing
        fr = sm.wing_frame(sm.WING_BY_ID['W1'])
        for i in range(4):
            c = fr.to_world(30.0 + 3.2 * i, -10.5)
            self.m('soil').box((c[0], c[1], 0.2), (2.4, 1.2, 0.4), yaw=fr.angle)
            self.m('plant').box((c[0], c[1], 0.45), (2.2, 1.0, 0.12), yaw=fr.angle)

    def playground(self):
        pg = self.o['playground']
        circ = [geom.add((pg['cx'], pg['cy']), geom.polar(pg['r'], 2 * math.pi * k / 32)) for k in range(32)]
        self.m('soil').polygon(circ, 0.01, True, uv=1.0)
        self.protos.append(self._proto('Slide', pg['cx'] - 3.0, pg['cy'] + 1.0, 0.0, 0.3, name='kiga slide'))
        self.protos.append(self._proto('Swing', pg['cx'] + 3.0, pg['cy'] - 1.5, 0.0, 1.2, name='kiga swing'))
        sand = [geom.add((pg['cx'] + 1.0, pg['cy'] + 4.5), geom.polar(1.8, 2 * math.pi * k / 16)) for k in range(16)]
        self.m('path').polygon(sand, 0.03, True, uv=1.0)
        # a little fence around the kindergarten garden
        for k in range(32):
            if 18 <= k <= 21:
                continue  # gate towards the path
            a = geom.add((pg['cx'], pg['cy']), geom.polar(pg['r'] + 0.6, 2 * math.pi * k / 32))
            b = geom.add((pg['cx'], pg['cy']), geom.polar(pg['r'] + 0.6, 2 * math.pi * (k + 1) / 32))
            self.m('fence_wood').wall_piece(a, b, 0.05, 0.0, 0.8)

    # ---------------------------------------------------------------- parking & street
    def parking(self):
        pk = self.o['parking']
        fr = geom.Frame(pk['angle'], (pk['cx'], pk['cy']))
        w, h = pk['w'], pk['h']
        quad = [fr.to_world(-w / 2, -h / 2), fr.to_world(w / 2, -h / 2), fr.to_world(w / 2, h / 2),
                fr.to_world(-w / 2, h / 2)]
        self.m('asphalt').polygon(quad, 0.014, True, uv=1.0)
        n = int(w // 2.6)
        for i in range(n + 1):
            u = -w / 2 + i * 2.6
            for side in (-1, 1):
                a = fr.to_world(u, side * h / 2)
                b = fr.to_world(u, side * (h / 2 - 5.0))
                self.m('parking_line').wall_piece(a, b, 0.1, 0.015, 0.018)
        rnd = random.Random(5)
        cars = ['TeslaModel3Simple', 'CitroenCZeroSimple', 'ToyotaPriusSimple', 'BmwX5Simple']
        colors = [(0.75, 0.1, 0.1), (0.1, 0.25, 0.6), (0.85, 0.85, 0.85), (0.15, 0.15, 0.15), (0.3, 0.5, 0.35)]
        k = 0
        for i in range(n):
            for side in (-1, 1):
                if rnd.random() < 0.45:
                    u = -w / 2 + i * 2.6 + 1.3
                    c = fr.to_world(u, side * (h / 2 - 2.5))
                    yaw = pk['angle'] + (math.pi / 2 if side > 0 else -math.pi / 2)
                    model = cars[k % len(cars)]
                    col = colors[k % len(colors)]
                    self.protos.append(self._proto(model, c[0], c[1], 0.0, yaw, name='parked car %d' % k,
                                                   extra='color %s' % vec(*col)))
                    k += 1
        # supermarket across the road (a simple box with a yellow sign)
        sp = self.o['supermarket']
        self.m('market').box((sp['x'], sp['y'], 3.5), (sp['w'], sp['d'], 7.0), yaw=sp['yaw'])
        fr2 = geom.Frame(sp['yaw'], (sp['x'], sp['y']))
        sign = fr2.to_world(0.0, sp['d'] / 2 + 0.15)
        self.m('sign_yellow').box((sign[0], sign[1], 5.6), (12.0, 0.3, 1.6), yaw=sp['yaw'])
        lot = [fr2.to_world(-sp['w'] / 2, sp['d'] / 2), fr2.to_world(sp['w'] / 2, sp['d'] / 2),
               fr2.to_world(sp['w'] / 2, sp['d'] / 2 + 14), fr2.to_world(-sp['w'] / 2, sp['d'] / 2 + 14)]
        self.m('asphalt').polygon(lot, 0.012, True, uv=1.0)
        # parcel station (lockers) next to the road, with a roof
        ps = self.o['parcel_station']
        fr3 = geom.Frame(ps['yaw'], (ps['x'], ps['y']))
        self.m('locker').box((ps['x'], ps['y'], 1.0), (0.7, 3.0, 2.0), yaw=ps['yaw'])
        roof = fr3.to_world(-0.8, 0.0)
        self.m('steel_dark').box((roof[0], roof[1], 2.35), (2.4, 3.6, 0.1), yaw=ps['yaw'])
        for dy in (-1.6, 1.6):
            p = fr3.to_world(-1.8, dy)
            self.m('steel_dark').box((p[0], p[1], 1.15), (0.08, 0.08, 2.3))
        # the pad takes the rover's stand at the lockers' ENE end too (site_model: v = -2.6)
        pad = [fr3.to_world(-3.2, -3.0), fr3.to_world(0.6, -3.0), fr3.to_world(0.6, 3.0), fr3.to_world(-3.2, 3.0)]
        self.m('paving').polygon(pad, 0.02, True, uv=1.0)
        bs = self.o['bus_stop']
        self.protos.append(self._proto('BusStop', bs['x'], bs['y'], 0.0, bs['yaw'], name='bus stop Weiherhammer'))

    def houses(self):
        for h in self.site.outdoor['houses']:
            self.m('house').gable_house((h['x'], h['y']), h['w'], h['d'], h['h'] * 0.6, h['h'] * 0.4, h['yaw'],
                                        roof_mesh=self.m('house_roof'))

    def street_furniture(self):
        # the benches are placed first: the lamps keep off them
        benches = self._bench_spots()
        self.bench_xy = [q for _, q, _ in benches]
        # street lamps along the main paths (emissive heads switched on at night by twin_core)
        rnd = random.Random(2)
        for name in ('entrance', 'park_loop', 'playground', 'parking', 'garden'):
            pts = self.o['paths'][name]
            acc = 0.0
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                L = geom.dist(a, b)
                t = (12.0 - acc) % 12.0
                while t < L:
                    side = geom.mul(geom.perp_left(geom.normalize(geom.sub(b, a))), 1.9)
                    # at a junction or a bend the post moves to the nearest clear spot along the path, at most
                    # 6 m away (the next lamps keep their places)
                    for s in (t + k for k in (0, 1, -1, 2, -2, 3, -3, 4, -4, 5, -5, 6, -6)):
                        q = geom.add(geom.lerp(a, b, s / L), side)
                        if 0.0 <= s < L and self._lamp_spot_free(q, name):
                            self.lamps.append((q[0], q[1], 3.6))
                            self.m('steel_dark').cylinder(q, 0.06, 0.0, 3.5, segments=8)
                            break
                    t += 12.0
                acc = (acc + L) % 12.0
        # the park benches (their spots were chosen first)
        for i, q, yaw in benches:
            self.protos.append(self._proto('Bench', q[0], q[1], 0.0, yaw, name='park bench %d' % i,
                                           extra='woodColor 0.55 0.38 0.22 metalColor 0.2 0.2 0.2'))
            self.site.places.append(dict(id='PARK-BENCH-%d' % i, kind='bench', floor=0, x=q[0], y=q[1],
                                         yaw=yaw + math.pi / 2, zone='outdoor', room=None))
        # weather station mast (the instruments are a separate, animated node)
        ws = self.o['weather_station']
        self.m('steel').cylinder((ws['x'], ws['y']), 0.05, 0.0, 6.0, segments=10)
        self.m('furn_white').box((ws['x'], ws['y'] + 0.2, 1.4), (0.45, 0.3, 0.6))
        self.m('pv').box((ws['x'] - 0.25, ws['y'], 2.4), (0.5, 0.04, 0.35), yaw=0.3)
        fence = [geom.add((ws['x'], ws['y']), geom.polar(2.2, math.pi / 4 + k * math.pi / 2)) for k in range(4)]
        for i in range(4):
            self.m('fence_wood').wall_piece(fence[i], fence[(i + 1) % 4], 0.04, 0.0, 1.0)
        # flagpoles at the entrance plaza
        fr = geom.Frame(math.radians(sm.ENTRANCE_ANGLE))
        for k, v in enumerate((-6.0, -4.6, -3.2)):
            p = fr.to_world(sm.VESTIBULE_OUT_R + 9.0, v)
            self.m('steel').cylinder(p, 0.05, 0.0, 8.0, segments=8)
            self.flagpoles = getattr(self, 'flagpoles', []) + [(p[0], p[1], 8.0)]
        _ = rnd

    # ---------------------------------------------------------------- trees
    def trees(self):
        rnd = random.Random(21)
        kinds = {'oak': 'Oak', 'sassafras': 'Sassafras', 'birch': 'Sassafras'}
        for i, t in enumerate(self.o['trees']):
            name = kinds.get(t['kind'], 'Sassafras')
            if t['kind'] == 'birch' or (i % 5 == 0):
                name = 'BigSassafras' if i % 2 else 'Sassafras'
            self.protos.append(self._proto(name, t['x'], t['y'], 0.0, rnd.uniform(0, 6.28), name='tree %d' % i,
                                           extra='enableBoundingObject FALSE'))
        # Oberpfalz forest: mostly pine and spruce with some birch and oak. The Forest PROTO stores
        # each tree at (x, -y) of its shape, so the shape is mirrored here to land where we want it.
        species = [('white pine', 'spruce'), ('white pine', 'birch tree'), ('spruce', 'oak tree')]
        for i, fz in enumerate(self.site.outdoor['forest']):
            shape = ', '.join('%s %s' % (fmt(p[0]), fmt(-p[1])) for p in fz['poly'])
            self.proto_names.add('Forest')
            for j, kind in enumerate(species[i % len(species)]):
                self.protos.append('Forest {\n  shape [ %s ]\n  density %s\n  type "%s"\n  randomSeed %d\n'
                                   '  maxHeight 22\n  minHeight 11\n  maxRadius 3.2\n  minRadius 1.8\n  groundTexture []\n}'
                                   % (shape, fmt(fz['density'] * (0.65 if j == 0 else 0.35)), kind, 11 + 7 * i + j))

    # ---------------------------------------------------------------- helpers
    def _bench_spots(self):
        """[(segment, centre, yaw)] of the benches on every other park-loop segment: 2.2 m right of its middle, else
        left, on the first side clear of the other paths (the entrance path is the rover's route). A bench stands
        across the path direction and reaches 1.2 m from its centre; with neither side free the segment has none."""
        pts = self.o['paths']['park_loop']
        others = {k: v for k, v in self.o['paths'].items() if k != 'park_loop'}
        spots = []
        for i in range(0, len(pts) - 1, 2):
            a, b = pts[i], pts[i + 1]
            p = geom.lerp(a, b, 0.5)
            d = geom.normalize(geom.sub(b, a))
            for off in (-2.2, 2.2):                     # right of the path, else left
                q = geom.add(p, geom.mul(geom.perp_left(d), off))
                if not sm._near_paths(q, others, 3.0):
                    spots.append((i, q, math.atan2(d[1], d[0])))
                    break
        return spots

    def _lamp_spot_free(self, q, own):
        """A lamp post keeps off every footpath strip (0.5 m off the others, 0.25 m off its own path at bends), 2.5 m
        off every bench centre (not in front of the seat) and 0.8 m beyond the keep-right lane of every ground-floor
        nav edge (robot radius + post + 0.25 m, and slack)."""
        if any(geom.dist(q, c) < 2.5 for c in self.bench_xy):
            return False
        for name, pts in self.o['paths'].items():
            if sm._near_paths(q, {name: pts}, path_width(name) / 2 + (0.25 if name == own else 0.5)):
                return False
        nav = self.site.nav
        for e in nav.edges:
            na, nb = nav.nodes[e['a']], nav.nodes[e['b']]
            if na['floor'] == 0 and nb['floor'] == 0 and \
                    geom.project_on_segment(q, (na['x'], na['y']), (nb['x'], nb['y']))[2] < e['lane'] + 0.8:
                return False
        return True

    def _proto(self, proto, x, y, z, yaw, name=None, extra=''):
        """VRML text of a PROTO instance (and remember its EXTERNPROTO)."""
        self.proto_names.add(proto)
        return proto_instance(proto, x, y, z, yaw, name=name, extra=extra)


def path_width(name):
    """Footpath strip width: the entrance path (people and the parcel rover) is the wide one."""
    return 3.2 if name == 'entrance' else 2.4


def proto_instance(proto, x, y, z, yaw, name=None, extra='', def_name=None):
    lines = ['%s%s {' % ('DEF %s ' % def_name if def_name else '', proto),
             '  translation %s' % vec(x, y, z), '  rotation 0 0 1 %s' % fmt(yaw)]
    if name:
        lines.append('  name "%s"' % name)
    if extra:
        lines.append('  ' + extra)
    lines.append('}')
    return '\n'.join(lines)
