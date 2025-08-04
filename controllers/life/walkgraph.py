"""People's walking graph for the ALIA campus, built at start-up from ``data/campus.json``.

Derived from the robots' navigation graph (``campus.nav``) with these changes:

* people never use the elevators, docks, the robot hub or the kitchen pass: those nodes are left out
* the two stair cores are linked between floors (``P{f}:<core>:IN`` nodes inside the stair room);
  a stair edge is walked as a visible climb of the first flight plus a jump to the next floor
* the Marktplatz (ground-floor atrium) gets a promenade circle with spokes from the ring, so people
  cross the plaza instead of walking in the robots' ring lanes
* the outdoor footpaths (``campus.outdoor.paths``) are merged into one network with the bus stop,
  the assembly point, the parking, the pasture fence, the sensory-garden beds and the park benches
* people keep right on their own, wider lanes (``PEOPLE_LANE``): the robots keep right at 0.6 m on
  the ring and 0.45 m in corridors, people further out, so robots can pass them
* ``robot_clearance(x, y, floor)``: distance to the band the robots drive in (every nav edge, its
  keep-right lanes in both directions and the centre line) - places where people stand or sit
  are kept >= ~0.9 m away from it
* a park bench standing across a footpath would be walked round (a safety net: generator/landscape.py
  puts every bench beside its path); the bus waiting point X:BUS is on the pavement beside the door of
  the bus in its bay, linked to the end of the bus-stop footpath
* ``side_spot(node)``: a place to pause beside an outdoor path (not on it, where others walk)

``route(start, goal)`` returns a ``Route``: walk legs (3-D polylines with the keep-right offset
already applied, per-segment half widths for stepping aside) separated by stair jumps;
``route(..., avoid=[(x, y, floor, r)])`` keeps away from points (a robot standing in a doorway).
Standard library only.
"""

import heapq
import math

FLOOR_H = 3.2
# keep-right offsets of people per edge kind (m from the centre line)
PEOPLE_LANE = {'ring': 1.05, 'corridor': 0.75, 'door': 0.0, 'spur': 0.0, 'room': 0.0, 'poi': 0.0,
               'outdoor': 0.75, 'plaza': 0.35, 'stairs': 0.0, 'free': 0.0}
EXCLUDE_KINDS = {'dock', 'elevator_landing', 'elevator_cabin'}
EXCLUDE_PREFIX = ('F0:ROBOTHUB', 'F0:KITCHEN', 'F0:DOCK')
PASSABLE_OPENINGS = {'door', 'smartdoor'}
# stair core geometry (generator/arch.py stairs(): frame at the core angle, u radial, v left).  The
# first flight has 9 steps of 3.2/18 m, 0.28 m deep, from u 14.16 to 16.68 (top 1.6 m).  People
# climb a straight line from just before the first nosing to the last tread: the feet stay within
# -0.04 / +0.13 m of the tread under the root (the old line sank up to 0.15 m into the steps).
STAIR_IN = (13.65, 0.0)          # inside the stair room, in front of the flights
STAIR_BOTTOM = (13.95, -0.65)    # bottom of the first flight (floor level)
STAIR_TOP = (16.47, -0.65)       # on the last tread of the first flight
STAIR_TOP_DZ = 1.60
# plaza (Marktplatz) promenade
PLAZA_R = 6.3
PLAZA_R_ELEV = 5.0
ELEV_ANGLES = (67.5, 247.5)
PLAZA_BLOCK = [(67.5, 15.0), (247.5, 15.0), (20.0, 10.5), (200.0, 10.5), (330.0, 10.5), (115.5, 23.0)]


def _ang_diff(a, b):
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _seg_intersect(p, q, a, b):
    """Intersection of segments p-q and a-b: (t along p-q, u along a-b) or None."""
    rx, ry = q[0] - p[0], q[1] - p[1]
    sx, sy = b[0] - a[0], b[1] - a[1]
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return None
    qpx, qpy = a[0] - p[0], a[1] - p[1]
    t = (qpx * sy - qpy * sx) / den
    u = (qpx * ry - qpy * rx) / den
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return t, u
    return None


def seg_dist(p, a, b):
    """Distance from point p to the segment a-b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L2 = dx * dx + dy * dy
    t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def poly_clearance(p, poly):
    """Distance from p to the nearest edge of a polygon."""
    n = len(poly)
    return min(seg_dist(p, poly[i], poly[(i + 1) % n]) for i in range(n)) if n else 1e9


def point_in_poly(x, y, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi + 1e-300) + xi:
            inside = not inside
        j = i
    return inside


class Leg:
    """One walk on one floor: 3-D vertices (x, y, z_ground) after the lane offset, the lane offset
    and half width of every segment (for stepping aside), and the centre-line kind per segment."""

    def __init__(self, pts, lanes, halfs, kinds):
        self.pts = pts
        self.lanes = lanes
        self.halfs = halfs
        self.kinds = kinds

    def length(self):
        return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(self.pts, self.pts[1:]))


class Route:
    """legs: list of ('walk', Leg) and ('jump', (x, y, z, yaw), floor)."""

    def __init__(self, legs, cost, nodes):
        self.legs = legs
        self.cost = cost
        self.nodes = nodes

    def length(self):
        return sum(leg[1].length() for leg in self.legs if leg[0] == 'walk')

    def n_jumps(self):
        return sum(1 for leg in self.legs if leg[0] == 'jump')

    def est_time(self, speed):
        return self.length() / max(0.2, speed) + 2.5 * self.n_jumps()


class WalkGraph:
    def __init__(self, campus):
        self.campus = campus
        self.nodes = {}
        self.adj = {}
        self.walls = {}            # floor -> [(a, b, length, [(t0, t1)])]
        self.room_anchor = {}      # room id -> (node id, entry (x, y))
        self.stairs = {}           # core id -> {floor: (door node, in node)}
        self.stair_frames = {}
        self.robot_lines = {}      # floor -> [(a, b, lane)] robot nav edges (centre line + lane)
        self._build_walls()
        self._build_robot_lines()
        self._build_from_nav()
        self._build_stairs()
        self._build_plaza()
        self._build_outdoor()
        self._build_room_anchors()

    # ------------------------------------------------------------------ construction
    def add_node(self, nid, x, y, floor, kind, room=None):
        self.nodes[nid] = dict(id=nid, x=float(x), y=float(y), z=floor * FLOOR_H if floor is not None else 0.0,
                               floor=floor, kind=kind, room=room)
        self.adj.setdefault(nid, [])
        return nid

    def add_edge(self, a, b, kind, width=2.0, lane=None, cost=None):
        if a not in self.nodes or b not in self.nodes or a == b:
            return None
        na, nb = self.nodes[a], self.nodes[b]
        d = math.hypot(na['x'] - nb['x'], na['y'] - nb['y'])
        e = dict(a=a, b=b, kind=kind, width=width, lane=PEOPLE_LANE.get(kind, 0.0) if lane is None else lane,
                 length=d, cost=d if cost is None else cost)
        if e['kind'] in ('door', 'spur', 'room'):
            e['lane'] = min(e['lane'], max(0.0, width / 2.0 - 0.6))
        self.adj[a].append((b, e))
        self.adj[b].append((a, e))
        return e

    def edge_between(self, a, b):
        for n, e in self.adj.get(a, ()):
            if n == b:
                return e
        return None

    def _build_walls(self):
        for w in self.campus.data.get('walls', []):
            a, b = tuple(w['a']), tuple(w['b'])
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            ops = [(o[0], o[1]) for o in w.get('openings', []) if len(o) > 2 and o[2] in PASSABLE_OPENINGS]
            self.walls.setdefault(w['floor'], []).append((a, b, L, ops))

    def _build_robot_lines(self):
        nav = self.campus.nav
        for e in nav.edges:
            if e['kind'] in ('elevator',):
                continue
            na, nb = nav.nodes[e['a']], nav.nodes[e['b']]
            if na['floor'] != nb['floor']:
                continue
            a, b = (na['x'], na['y']), (nb['x'], nb['y'])
            if math.hypot(b[0] - a[0], b[1] - a[1]) < 1e-6:
                continue
            self.robot_lines.setdefault(na['floor'], []).append((a, b, float(e.get('lane') or 0.0)))

    def robot_clearance(self, x, y, floor):
        """Distance (m) from (x, y) to the band the robots drive in on that floor: the centre line of
        every nav edge widened by its keep-right lane on both sides (robots use both directions and
        leave the lane at the ends of their paths)."""
        best = 1e9
        for a, b, lane in self.robot_lines.get(floor, ()):
            if min(a[0], b[0]) - 3.0 > x or max(a[0], b[0]) + 3.0 < x or \
                    min(a[1], b[1]) - 3.0 > y or max(a[1], b[1]) + 3.0 < y:
                continue
            d = seg_dist((x, y), a, b) - lane
            if d < best:
                best = d
        return max(0.0, best)

    def _build_from_nav(self):
        nav = self.campus.nav
        keep = set()
        for nid, n in nav.nodes.items():
            if n['kind'] in EXCLUDE_KINDS or nid.startswith(EXCLUDE_PREFIX):
                continue
            if n.get('room') == 'H-0-ROBOTHUB':
                continue
            keep.add(nid)
            self.add_node(nid, n['x'], n['y'], n['floor'], n['kind'], n.get('room'))
        for e in nav.edges:
            if e['kind'] in ('elevator', 'elevator_door'):
                continue
            if e['a'] in keep and e['b'] in keep:
                self.add_edge(e['a'], e['b'], e['kind'], e.get('width', 2.0))

    def _frame(self, ang):
        c, s = math.cos(ang), math.sin(ang)
        return lambda u, v: (u * c - v * s, u * s + v * c)

    def _build_stairs(self):
        for st in self.campus.data.get('stairs', []):
            core = st['id']
            fr = self._frame(st['angle'])
            self.stair_frames[core] = fr
            per = {}
            for f in self.campus.floors:
                rid = 'H-%d-%s' % (f, core)
                door = next((nid for nid, n in self.nodes.items() if n['room'] == rid and n['kind'] == 'door'), None)
                if door is None:
                    continue
                p = fr(*STAIR_IN)
                inn = self.add_node('P%d:%s:IN' % (f, core), p[0], p[1], f, 'stairs', rid)
                self.add_edge(door, inn, 'room', 2.0)
                per[f] = (door, inn)
            floors = sorted(per)
            for f0, f1 in zip(floors, floors[1:]):
                if f1 == f0 + 1:
                    self.add_edge(per[f0][1], per[f1][1], 'stairs', 1.1, cost=14.0)
            self.stairs[core] = per

    def _build_plaza(self):
        ring = {}
        for nid, n in self.nodes.items():
            if n['floor'] == 0 and n['kind'] == 'ring':
                ring[nid] = math.degrees(math.atan2(n['y'], n['x'])) % 360.0
        if not ring:
            return
        hub_void = self.campus.data.get('hub', {}).get('void_r', 10.0)
        order = sorted(ring.items(), key=lambda kv: kv[1])
        prev = first = None
        for k, (rid, ang) in enumerate(order):
            r = PLAZA_R_ELEV if any(_ang_diff(ang, ea) < 14.0 for ea in ELEV_ANGLES) else PLAZA_R
            r = min(r, hub_void - 1.0)
            a = math.radians(ang)
            pid = self.add_node('P0:PLZ:%02d' % k, r * math.cos(a), r * math.sin(a), 0, 'plaza')
            if prev is not None:
                self.add_edge(prev, pid, 'plaza', 2.0, cost=0.9 * self._dist(prev, pid))
            else:
                first = pid
            prev = pid
            if not any(_ang_diff(ang, c) < w for c, w in PLAZA_BLOCK):
                self.add_edge(rid, pid, 'plaza', 2.0, lane=0.0)
        if first and prev and first != prev:
            self.add_edge(prev, first, 'plaza', 2.0, cost=0.9 * self._dist(prev, first))

    def _dist(self, a, b):
        na, nb = self.nodes[a], self.nodes[b]
        return math.hypot(na['x'] - nb['x'], na['y'] - nb['y'])

    def _build_outdoor(self):
        out = self.campus.outdoor
        coord = {}

        def key(p):
            return (round(p[0], 1), round(p[1], 1))

        for nid, n in self.nodes.items():
            if n['floor'] == 0 and (n['kind'] == 'outdoor' or nid.startswith('OUT:')):
                coord[key((n['x'], n['y']))] = nid

        def get(p, prefix='O'):
            k = key(p)
            if k not in coord:
                coord[k] = self.add_node('%s:%.1f,%.1f' % (prefix, p[0], p[1]), p[0], p[1], 0, 'outdoor')
            return coord[k]

        self.park_bench_mid = {}
        for name, pts in out.get('paths', {}).items():
            prev = None
            for i, p in enumerate(pts):
                cur = get(p)
                if prev is not None:
                    if name == 'park_loop' and i % 2 == 1:
                        # split the segment at its middle: the park benches stand there
                        a, b = pts[i - 1], pts[i]
                        mid = get(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
                        self.add_edge(prev, mid, 'outdoor', 3.0)
                        self.add_edge(mid, cur, 'outdoor', 3.0)
                        self.park_bench_mid[i - 1] = mid
                    else:
                        self.add_edge(prev, cur, 'outdoor', 3.0)
                prev = cur
        self._detour_benches()
        # bus stop (waiting point at the curb in front of the shelter), linked along the sidewalk
        self.special = {}
        roads = out.get('roads', [])
        if 'bus_stop' in out and roads:
            (x0, y0), (x1, y1) = roads[0]['pts'][0], roads[0]['pts'][-1]
            L = math.hypot(x1 - x0, y1 - y0)
            dx, dy = (x1 - x0) / L, (y1 - y0) / L
            nl = (-dy, dx)
            bs = out['bus_stop']
            # where passengers get on and off: on the pavement beside the door of the bus standing in the
            # bay (outdoor.py: lane 1.9 + bay 1.2 m, door 1.75 m to the curb side, 2 m before the shelter)
            v_bs = (bs['x'] - x0) * nl[0] + (bs['y'] - y0) * nl[1]
            dv = (1.9 + 1.2 + 1.75) - v_bs
            p = (bs['x'] - 2.0 * dx + dv * nl[0], bs['y'] - 2.0 * dy + dv * nl[1])
            self.special['bus'] = self.add_node('X:BUS', p[0], p[1], 0, 'outdoor')
            p4 = self._nearest_outdoor((bs['x'], bs['y']), exclude=('X:BUS',))
            if p4:
                self.add_edge('X:BUS', p4, 'outdoor', 2.5)
            self.road = dict(p0=(x0, y0), d=(dx, dy), nl=nl)
        if 'assembly_point' in out:
            # the people line up in a block east of the point (life.assembly_grid, away from the rover's
            # path); they reach it through this node north-west of the block and walk along its front
            ap = out['assembly_point']
            self.special['assembly'] = self.add_node('X:ASSEMBLY', ap['x'] + 0.6, ap['y'] + 3.0, 0, 'outdoor')
            for nid in self._k_nearest_outdoor((ap['x'], ap['y']), 2, exclude=('X:ASSEMBLY', 'X:BUS')):
                self.add_edge('X:ASSEMBLY', nid, 'outdoor', 3.0)
        if 'parking' in out:
            pk = out['parking']
            self.special['parking'] = self.add_node('X:PARKING', pk['cx'], pk['cy'], 0, 'outdoor')
            nid = self._nearest_outdoor((pk['cx'], pk['cy']), exclude=('X:PARKING', 'X:BUS', 'X:ASSEMBLY'))
            if nid:
                self.add_edge('X:PARKING', nid, 'outdoor', 3.0)
        if 'sensory_garden' in out:
            g = out['sensory_garden']
            centre = self._nearest_outdoor((g['cx'], g['cy']))
            self.garden_spots = []
            for k in range(6):
                a = 2 * math.pi * k / 6
                p = (g['cx'] + 0.48 * g['r'] * math.cos(a), g['cy'] + 0.48 * g['r'] * math.sin(a))
                nid = self.add_node('X:GARDEN%d' % k, p[0], p[1], 0, 'outdoor')
                if centre:
                    self.add_edge(centre, nid, 'outdoor', 2.0, lane=0.0)
                self.garden_spots.append((nid, a))
        paths = out.get('paths', {})
        if paths.get('pasture'):
            self.special['pasture_fence'] = get(paths['pasture'][-1])

    def remove_edge(self, a, b):
        self.adj[a] = [(n, e) for n, e in self.adj.get(a, []) if n != b]
        self.adj[b] = [(n, e) for n, e in self.adj.get(b, []) if n != a]

    def _detour_benches(self):
        """A park bench standing across a footpath would be walked through: that path edge goes round one
        end of it instead. generator/landscape.py keeps the benches beside the paths, so this is a safety net
        for a changed layout."""
        self.detours = []
        for pl in self.campus.places:
            if pl.get('kind') == 'bench' and str(pl.get('id', '')).startswith('PARK-BENCH'):
                self._detour_one(pl)

    def _detour_one(self, pl):
        # Bench PROTO: the seat runs along its local y = the place yaw; 1.8 m long
        ux, uy = math.cos(pl['yaw']), math.sin(pl['yaw'])
        e0 = (pl['x'] - 0.9 * ux, pl['y'] - 0.9 * uy)
        e1 = (pl['x'] + 0.9 * ux, pl['y'] + 0.9 * uy)
        for a, lst in list(self.adj.items()):
            for b, e in list(lst):
                if a > b or e['kind'] != 'outdoor':
                    continue
                na, nb = self.nodes[a], self.nodes[b]
                A, B = (na['x'], na['y']), (nb['x'], nb['y'])
                L = math.hypot(B[0] - A[0], B[1] - A[1])
                if L < 4.0:
                    continue
                dx, dy = (B[0] - A[0]) / L, (B[1] - A[1]) / L
                # bench footprint in the edge frame: along (u) and to the right (v)
                us, vs = [], []
                for q in (e0, e1, (pl['x'], pl['y'])):
                    us.append((q[0] - A[0]) * dx + (q[1] - A[1]) * dy)
                    vs.append((q[0] - A[0]) * dy - (q[1] - A[1]) * dx)
                if max(us) < 0.0 or min(us) > L:
                    continue
                band = e['lane'] + 0.45
                if min(vs) > band or max(vs) < -band:
                    continue                    # beside the path, clear of both lanes (the others)
                u0, u1 = max(0.5, min(us) - 1.4), min(L - 0.5, max(us) + 1.4)
                t0, t1 = max(0.3, u0 - 1.6), min(L - 0.3, u1 + 1.6)

                def P(u, v):
                    return (A[0] + dx * u + dy * v, A[1] + dy * u - dx * v)

                # round one end, the lanes 0.55 m clear of it: the side further from the other paths
                best = None
                for off in (max(vs) + e['lane'] + 0.55, min(vs) - e['lane'] - 0.55):
                    mx, my = P(0.5 * (u0 + u1), off)
                    clear = min([seg_dist((mx, my), (self.nodes[m]['x'], self.nodes[m]['y']),
                                          (self.nodes[n2]['x'], self.nodes[n2]['y']))
                                 for m, l2 in self.adj.items() if self.nodes[m]['floor'] == 0
                                 for n2, e2 in l2 if e2['kind'] == 'outdoor' and {m, n2} != {a, b}] or [1e9])
                    if self.outdoor_obstacle(mx, my, 0.3):
                        clear = -1.0
                    if best is None or clear > best[0]:
                        best = (clear, off)
                off = best[1]
                chain = [a]
                for k, (u, v) in enumerate(((t0, 0.0), (u0, off), (u1, off), (t1, 0.0))):
                    x, y = P(u, v)
                    chain.append(self.add_node('O:DETOUR:%s:%d' % (pl['id'], k), x, y, 0, 'outdoor'))
                chain.append(b)
                self.remove_edge(a, b)
                for c0, c1 in zip(chain, chain[1:]):
                    self.add_edge(c0, c1, 'outdoor', e['width'])
                self.detours.append((pl['id'], a, b, round(off, 2)))
                return True
        return False

    def _outdoor_ids(self, exclude=()):
        return [nid for nid, n in self.nodes.items() if n['floor'] == 0 and n['kind'] == 'outdoor' and nid not in exclude]

    def _nearest_outdoor(self, p, exclude=()):
        best = None
        for nid in self._outdoor_ids(exclude):
            n = self.nodes[nid]
            d = math.hypot(n['x'] - p[0], n['y'] - p[1])
            if best is None or d < best[0]:
                best = (d, nid)
        return best[1] if best else None

    def _k_nearest_outdoor(self, p, k, exclude=()):
        c = sorted(self._outdoor_ids(exclude), key=lambda nid: math.hypot(self.nodes[nid]['x'] - p[0],
                                                                          self.nodes[nid]['y'] - p[1]))
        return c[:k]

    def _build_room_anchors(self):
        """Per room: the graph node to enter it from and the first point inside."""
        for rid, r in self.campus.rooms.items():
            nid = r.get('nav')
            if r['kind'] == 'common':
                # the room node at the entrance of the shared kitchen (the DROP node is the robots')
                cand = [m for m, n in self.nodes.items() if n['room'] == rid and n['kind'] == 'room']
                if cand:
                    n = self.nodes[cand[0]]
                    self.room_anchor[rid] = (cand[0], (n['x'], n['y']))
                    continue
            if nid not in self.nodes:
                # robot-only nodes (kitchen pass ...) or none: closest door node of the room
                cand = [m for m, n in self.nodes.items() if n['room'] == rid]
                if not cand:
                    continue
                nid = cand[0]
            n = self.campus.nav.nodes.get(nid) or self.nodes[nid]
            h = n.get('heading')
            if n.get('kind') == 'door' and h is not None:
                entry = (n['x'] + 1.6 * math.cos(h), n['y'] + 1.6 * math.sin(h))
                if not point_in_poly(entry[0], entry[1], r['_poly']):
                    entry = self._towards_centroid(n, r)
            else:
                entry = (n['x'], n['y'])
                if not point_in_poly(entry[0], entry[1], r['_poly']):
                    entry = self._towards_centroid(n, r)
            self.room_anchor[rid] = (nid, entry)

    @staticmethod
    def _towards_centroid(n, r):
        cx, cy = r['centroid']
        d = math.hypot(cx - n['x'], cy - n['y']) or 1.0
        k = min(1.0, 1.6 / d)
        return (n['x'] + (cx - n['x']) * k, n['y'] + (cy - n['y']) * k)

    # ------------------------------------------------------------------ queries
    def blocked(self, p, q, floor):
        """True when the straight walk p -> q crosses a wall (outside its door openings)."""
        for a, b, L, ops in self.walls.get(floor, ()):
            # quick reject on the bounding boxes
            if max(p[0], q[0]) < min(a[0], b[0]) - 0.01 or min(p[0], q[0]) > max(a[0], b[0]) + 0.01:
                continue
            if max(p[1], q[1]) < min(a[1], b[1]) - 0.01 or min(p[1], q[1]) > max(a[1], b[1]) + 0.01:
                continue
            hit = _seg_intersect(p, q, a, b)
            if hit is None:
                continue
            tw = hit[1] * L
            if not any(t0 - 0.05 <= tw <= t1 + 0.05 for t0, t1 in ops):
                return True
        return False

    def outdoor_obstacle(self, x, y, margin=0.8):
        """True for a ground-floor point in the pond, the pasture or on a road (nobody stands there)."""
        out = self.campus.outdoor
        pond = out.get('pond')
        if pond:
            c, s = math.cos(pond.get('angle', 0.0)), math.sin(pond.get('angle', 0.0))
            dx, dy = x - pond['cx'], y - pond['cy']
            u, v = dx * c + dy * s, -dx * s + dy * c
            if (u / (pond['rx'] + margin)) ** 2 + (v / (pond['ry'] + margin)) ** 2 < 1.0:
                return True
        past = out.get('pasture')
        if past and point_in_poly(x, y, [tuple(q) for q in past]):
            return True
        for r in out.get('roads', ()):
            (x0, y0), (x1, y1) = r['pts'][0], r['pts'][-1]
            if seg_dist((x, y), (x0, y0), (x1, y1)) < r.get('width', 6.0) / 2.0 + margin:
                return True
        return False

    def side_spot(self, nid, d=1.7):
        """(x, y, yaw) of a spot d m beside an outdoor path node (off the path, facing it): people who
        pause on a walk must not stand where the others walk.  The side further from every other path
        and from the robots' band; None when neither side is clear."""
        cache = self.__dict__.setdefault('_side_spots', {})
        if (nid, d) in cache:
            return cache[(nid, d)]
        cache[(nid, d)] = None
        n = self.nodes[nid]
        nbs = [self.nodes[b] for b, _ in self.adj.get(nid, ())]
        if not nbs:
            return None
        dx = sum(b['x'] for b in nbs) / len(nbs) - n['x'] if len(nbs) != 2 else nbs[1]['x'] - nbs[0]['x']
        dy = sum(b['y'] for b in nbs) / len(nbs) - n['y'] if len(nbs) != 2 else nbs[1]['y'] - nbs[0]['y']
        L = math.hypot(dx, dy) or 1.0
        nx, ny = dy / L, -dx / L
        best = None
        f = n['floor']
        for s in (1.0, -1.0):
            x, y = n['x'] + s * d * nx, n['y'] + s * d * ny
            if self.blocked((n['x'], n['y']), (x, y), f):
                continue
            clear = 1e9
            for a, lst in self.adj.items():
                na = self.nodes[a]
                if na['floor'] != f or abs(na['x'] - x) > 30.0 or abs(na['y'] - y) > 30.0:
                    continue
                for b, e in lst:
                    nb = self.nodes[b]
                    if nb['floor'] == f:
                        clear = min(clear, seg_dist((x, y), (na['x'], na['y']), (nb['x'], nb['y'])))
            if self.robot_clearance(x, y, f) < 0.9 or (f == 0 and self.outdoor_obstacle(x, y)):
                continue
            if clear > 1.1 and (best is None or clear > best[0]):
                best = (clear, x, y, math.atan2(n['y'] - y, n['x'] - x))
        cache[(nid, d)] = best[1:] if best else None
        return cache[(nid, d)]

    def room_of(self, x, y, floor):
        r = self.campus.room_at(x, y, floor)
        return r['id'] if r else None

    def nearest(self, x, y, floor, max_d=12.0, los=True, kinds=None, avoid=()):
        cand = []
        for nid, n in self.nodes.items():
            if n['floor'] != floor or (kinds and n['kind'] not in kinds):
                continue
            d = math.hypot(n['x'] - x, n['y'] - y)
            if d <= max_d:
                cand.append((d, nid))
        cand.sort()
        if avoid:
            cand = [(d, nid) for d, nid in cand
                    if not any(f == floor and seg_dist((ax, ay), (x, y), (self.nodes[nid]['x'], self.nodes[nid]['y'])) < r
                               for ax, ay, f, r in avoid)]
        if not los:
            return cand[0][1] if cand else None
        for d, nid in cand[:12]:
            n = self.nodes[nid]
            if d < 0.05 or not self.blocked((x, y), (n['x'], n['y']), floor):
                return nid
        return cand[0][1] if cand else None

    def _edge_hits(self, na, nb, avoid):
        """True when the edge na-nb (same floor) passes within r of an avoid point (x, y, floor, r)."""
        if na['floor'] != nb['floor']:
            return False
        for x, y, f, r in avoid:
            if f == na['floor'] and seg_dist((x, y), (na['x'], na['y']), (nb['x'], nb['y'])) < r:
                return True
        return False

    def plan(self, start, goal, stair_penalty=0.0, blocked_nodes=(), avoid=()):
        if start == goal:
            return [start], 0.0
        g = self.nodes[goal]

        def h(nid):
            n = self.nodes[nid]
            return math.hypot(n['x'] - g['x'], n['y'] - g['y']) + abs(n['z'] - g['z']) * 2.0

        heap = [(h(start), 0.0, start)]
        came = {}
        best = {start: 0.0}
        closed = set()
        while heap:
            f, gc, cur = heapq.heappop(heap)
            if cur in closed:
                continue
            if cur == goal:
                path = [cur]
                while cur in came:
                    cur = came[cur]
                    path.append(cur)
                return path[::-1], gc
            closed.add(cur)
            for nb, e in self.adj.get(cur, ()):
                if nb in closed or nb in blocked_nodes:
                    continue
                if avoid and self._edge_hits(self.nodes[cur], self.nodes[nb], avoid):
                    continue
                c = e['cost']
                if e['kind'] == 'stairs':
                    c += stair_penalty
                elif e['kind'] in ('door', 'spur'):
                    c += 0.3
                ng = gc + c
                if ng < best.get(nb, float('inf')):
                    best[nb] = ng
                    came[nb] = cur
                    heapq.heappush(heap, (ng + h(nb), ng, nb))
        return None, float('inf')

    # ------------------------------------------------------------------ routes
    def _attach(self, x, y, floor, room, avoid=()):
        """(points to walk from (x, y) to the graph, node) - leaving the room through its door."""
        if room and room in self.room_anchor:
            nid, entry = self.room_anchor[room]
            pts = [(x, y)]
            if math.hypot(entry[0] - x, entry[1] - y) > 0.3:
                if self.blocked((x, y), entry, floor):
                    c = self.campus.rooms[room]['centroid']
                    if not self.blocked((x, y), tuple(c), floor):
                        pts.append(tuple(c))
                pts.append(entry)
            return pts, nid
        nid = self.nearest(x, y, floor, avoid=avoid)
        return [(x, y)], nid

    def route(self, start, goal, stair_penalty=0.0, avoid=()):
        """start, goal: (x, y, floor[, room]) - room None = look it up.  Returns a Route or None.
        avoid: [(x, y, floor, r)] points the route must keep r m away from (None when impossible)."""
        sx, sy, sf = start[0], start[1], start[2]
        gx, gy, gf = goal[0], goal[1], goal[2]
        sroom = start[3] if len(start) > 3 and start[3] is not False else None
        groom = goal[3] if len(goal) > 3 and goal[3] is not False else None
        if len(start) <= 3 or start[3] is None:
            sroom = self.room_of(sx, sy, sf)
        if len(goal) <= 3 or goal[3] is None:
            groom = self.room_of(gx, gy, gf)
        if sroom and self.campus.rooms.get(sroom, {}).get('kind') == 'stairs':
            sroom = None
        if groom and self.campus.rooms.get(groom, {}).get('kind') == 'stairs':
            groom = None
        z_s, z_g = sf * FLOOR_H, gf * FLOOR_H
        # same room / same open area: walk straight
        if sf == gf and (sroom == groom) and (sroom is not None or math.hypot(gx - sx, gy - sy) < 25.0) \
                and not self.blocked((sx, sy), (gx, gy), sf):
            if avoid and any(f == sf and seg_dist((x, y), (sx, sy), (gx, gy)) < r for x, y, f, r in avoid):
                return None
            leg = Leg([(sx, sy, z_s), (gx, gy, z_g)], [0.0, 0.0], [self._free_half((sx, sy), (gx, gy), sf)], ['free'])
            return Route([('walk', leg)], math.hypot(gx - sx, gy - sy), [])
        pre, n0 = self._attach(sx, sy, sf, sroom, avoid)
        post_rev, n1 = self._attach(gx, gy, gf, groom, avoid)
        if n0 is None or n1 is None:
            return None
        if avoid:
            # the bits from the start to the graph and from the graph to the goal cannot be changed
            for pts, f in ((pre + [(self.nodes[n0]['x'], self.nodes[n0]['y'])], sf),
                           (post_rev + [(self.nodes[n1]['x'], self.nodes[n1]['y'])], gf)):
                for a, b in zip(pts, pts[1:]):
                    if any(ff == f and seg_dist((x, y), a, b) < r for x, y, ff, r in avoid):
                        return None
        path, cost = self.plan(n0, n1, stair_penalty, avoid=avoid)
        if path is None:
            return None
        post = post_rev[::-1]
        return self._build_route(pre, path, post, sf, gf, cost)

    def _free_half(self, p, q, floor):
        """Half width for stepping aside on a segment off the graph: open ground outdoors, else 0.6 m."""
        if floor == 0 and self.campus.zone_at(p[0], p[1], 0) == 'outdoor' and \
                self.campus.zone_at(q[0], q[1], 0) == 'outdoor':
            return 1.2
        return 0.6

    def _build_route(self, pre, path, post, sf, gf, cost):
        legs = []
        # current leg: list of (x, y, z) vertices and per-segment (kind, lane, half)
        verts = [(p[0], p[1], sf * FLOOR_H) for p in pre]
        segs = [('free', 0.0, self._free_half(pre[i], pre[i + 1], sf)) for i in range(len(verts) - 1)]

        def push(x, y, z, kind, lane, half):
            if verts and math.hypot(verts[-1][0] - x, verts[-1][1] - y) < 0.05 and abs(verts[-1][2] - z) < 0.01:
                return
            if verts:
                segs.append((kind, lane, half))
            verts.append((x, y, z))

        def flush():
            if len(verts) >= 2:
                legs.append(('walk', self._make_leg(list(verts), list(segs))))

        n = self.nodes[path[0]]
        push(n['x'], n['y'], n['z'], 'free', 0.0,
             self._free_half(verts[-1], (n['x'], n['y']), sf) if verts else 0.6)
        for a, b in zip(path, path[1:]):
            e = self.edge_between(a, b)
            na, nb = self.nodes[a], self.nodes[b]
            if e is not None and e['kind'] == 'stairs':
                core = na['room'].split('-', 2)[2] if na['room'] else None
                fr = self.stair_frames.get(core)
                fa, fb = na['floor'], nb['floor']
                if fr is None:
                    flush()
                    legs.append(('jump', (nb['x'], nb['y'], nb['z'], 0.0), fb))
                    verts[:] = [(nb['x'], nb['y'], nb['z'])]
                    segs[:] = []
                    continue
                bot = fr(*STAIR_BOTTOM)
                top = fr(*STAIR_TOP)
                up_yaw = math.atan2(top[1] - bot[1], top[0] - bot[0])
                if fb > fa:
                    push(bot[0], bot[1], na['z'], 'free', 0.0, 0.5)
                    push(top[0], top[1], na['z'] + STAIR_TOP_DZ, 'stair', 0.0, 0.5)
                    flush()
                    legs.append(('jump', (nb['x'], nb['y'], nb['z'], up_yaw + math.pi), fb))
                    verts[:] = [(nb['x'], nb['y'], nb['z'])]
                    segs[:] = []
                else:
                    flush()
                    legs.append(('jump', (top[0], top[1], nb['z'] + STAIR_TOP_DZ, up_yaw + math.pi), fb))
                    verts[:] = [(top[0], top[1], nb['z'] + STAIR_TOP_DZ)]
                    segs[:] = []
                    push(bot[0], bot[1], nb['z'], 'stair', 0.0, 0.5)
                    push(nb['x'], nb['y'], nb['z'], 'free', 0.0, 0.5)
                continue
            kind = e['kind'] if e else 'free'
            lane = e['lane'] if e else 0.0
            half = (e['width'] / 2.0) if e else 0.6
            push(nb['x'], nb['y'], nb['z'], kind, lane, half)
        zf = gf * FLOOR_H
        for p in post:
            push(p[0], p[1], zf, 'free', 0.0, self._free_half(verts[-1], p, gf) if verts else 0.6)
        flush()
        return Route(legs, cost, path)

    def _make_leg(self, verts, segs):
        """Apply the keep-right offsets (per vertex: the smaller lane of the two adjacent segments)."""
        n = len(verts)
        lanes = []
        for i in range(n):
            if i == 0 or i == n - 1:
                lanes.append(0.0)
            else:
                lanes.append(min(segs[i - 1][1], segs[i][1]))
        pts2 = _offset_polyline([(v[0], v[1]) for v in verts], lanes)
        pts = [(p[0], p[1], v[2]) for p, v in zip(pts2, verts)]
        seg_lanes = [0.5 * (lanes[i] + lanes[i + 1]) for i in range(n - 1)]
        return Leg(pts, seg_lanes, [s[2] for s in segs], [s[0] for s in segs])


def _offset_polyline(pts, offsets, max_miter=1.6):
    """Offset sideways (positive = right); miter joins limited to max_miter x the offset."""
    n = len(pts)
    if n < 2:
        return list(pts)
    out = []

    def norm(dx, dy):
        L = math.hypot(dx, dy)
        return (dx / L, dy / L) if L > 1e-9 else (1.0, 0.0)

    for i in range(n):
        off = offsets[i]
        if i == 0 or i == n - 1 or abs(off) < 1e-9:
            j0, j1 = (0, 1) if i == 0 else (i - 1, i)
            if i not in (0, n - 1):
                j0, j1 = i, i + 1
            d = norm(pts[j1][0] - pts[j0][0], pts[j1][1] - pts[j0][1])
            out.append((pts[i][0] + d[1] * off, pts[i][1] - d[0] * off))
            continue
        d0 = norm(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])
        d1 = norm(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        r0 = (d0[1], -d0[0])
        r1 = (d1[1], -d1[0])
        bx, by = r0[0] + r1[0], r0[1] + r1[1]
        L = math.hypot(bx, by)
        if L < 1e-6:
            out.append((pts[i][0] + r1[0] * off, pts[i][1] + r1[1] * off))
            continue
        bx, by = bx / L, by / L
        cosh = bx * r0[0] + by * r0[1]
        k = min(1.0 / max(cosh, 1e-3), max_miter)
        out.append((pts[i][0] + bx * off * k, pts[i][1] + by * off * k))
    return out
