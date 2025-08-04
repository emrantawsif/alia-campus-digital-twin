"""Seats and beds of the campus, with the geometry people need to use them.

campus.json ``places`` gives a position and a yaw; the furniture itself is baked by the generator
(generator/arch.py, generator/landscape.py), so the true facing and seat height per furniture type
are derived here:

* ``<room>:CHAIR`` in care rooms / apartments: armchair facing the place yaw, seat 0.475 m
* ``W?-?-WK:SEAT??`` shared kitchens: stools at the dining table, facing the table axis, 0.475 m
* hub rooms (cafe, library, lounge, staff, meeting, hall) ``:SEAT??`` and nurse desks ``:DESK``: the
  stools added for the people by generator/world_parts.humans() (``STOOL_H``), facing the place yaw
* ``PLAZA-BENCH-k``: baked bench, backrest towards the fountain, people face outwards, 0.48 m
* ``PARK-BENCH-i``: Bench PROTO rotated to the path direction; it faces its local +x, 0.53 m
* beds: ``<room>:BED`` along the place yaw with the head at local -x, mattress top 0.47 m

Seats whose seat or approach point is closer than ``MIN_LANE_CLEAR`` to the robots' driving band
(walkgraph.robot_clearance) are left out: nobody sits on a robot's only route (the outdoor rover drives
the entrance path, so a bench too close to it would stay empty).

Standing spots (``stand_spots``) in rooms without seats come from a grid in the room, kept clear of
the walls, the doors, the robots' band and the furniture the generator puts in hub rooms
(generator/site_model._furnish_hub_room: two round tables r 0.45 m at +-1.6 m tangential in cafe /
library / lounge / ..., a 0.5 x 2 m shelf at the centroid of the gym and the service rooms, a
1.6 x 0.8 m desk in offices and nurse stations).
"""

import math

from walkgraph import point_in_poly, poly_clearance, seg_dist

STOOL_H = 0.46          # top of the stools that world_parts.humans() adds for the people
HUB_SEAT_KINDS = ('cafe', 'library', 'lounge', 'staff', 'meeting', 'hall')
SHELF_KINDS = ('pharmacy', 'doctor', 'physio', 'therapy', 'gym', 'hairdresser', 'quiet', 'guest', 'tech', 'supply',
               'store', 'kitchen_store', 'laundry')
DESK_KINDS = ('office', 'nurse', 'research', 'control')
MIN_LANE_CLEAR = 0.9    # m from the robots' driving band for anything people sit or stand at


def room_obstacles(room):
    """Furniture of a hub room: [('circle', x, y, r)] / [('box', x, y, yaw, half_u, half_v)]."""
    if not room['id'].startswith('H-'):
        return []
    c = room['centroid']
    a = math.atan2(c[1], c[0])
    k = room['kind']
    out = []
    if k in HUB_SEAT_KINDS:
        for d in (-1.6, 1.6):
            out.append(('circle', c[0] + d * math.cos(a + math.pi / 2), c[1] + d * math.sin(a + math.pi / 2), 0.45))
    elif k in DESK_KINDS:
        out.append(('box', c[0], c[1], a, 0.8, 0.4))
    elif k in SHELF_KINDS:
        out.append(('box', c[0], c[1], a, 0.25, 1.0))
    return out


def obstacle_clearance(x, y, obstacles):
    best = 1e9
    for ob in obstacles:
        if ob[0] == 'circle':
            d = math.hypot(x - ob[1], y - ob[2]) - ob[3]
        else:
            _, bx, by, yaw, hu, hv = ob
            c, s = math.cos(yaw), math.sin(yaw)
            du = (x - bx) * c + (y - by) * s
            dv = -(x - bx) * s + (y - by) * c
            d = math.hypot(max(0.0, abs(du) - hu), max(0.0, abs(dv) - hv))
        best = min(best, d)
    return best


def _dir(a):
    return math.cos(a), math.sin(a)


class Seat:
    def __init__(self, sid, x, y, heading, height, floor, room, approach, stand_fwd, kind, zone=None, outdoor=False):
        self.id = sid
        self.x, self.y = x, y
        self.heading = heading
        self.height = height
        self.floor = floor
        self.room = room
        self.approach = approach      # (x, y): where to stand, facing `heading`, before sitting down
        self.stand_fwd = stand_fwd    # StandUp slide (m along heading; < 0 = back off from a table)
        self.kind = kind
        self.zone = zone
        self.outdoor = outdoor

    def __repr__(self):
        return 'Seat(%s)' % self.id


class Bed:
    LIE_ALONG = -0.34      # pelvis along the bed axis when lying (head on the pillow at -0.78)

    def __init__(self, place, room_poly):
        self.id = place['id']
        self.x, self.y = place['x'], place['y']
        self.yaw = place['yaw']
        self.floor = place['floor']
        self.room = place['room']
        ax, ay = _dir(self.yaw)
        lx, ly = -ay, ax
        best = None
        for side in (1, -1):
            px, py = self.x + side * 0.95 * lx, self.y + side * 0.95 * ly
            inside = room_poly is None or point_in_poly(px, py, room_poly)
            # clearance: distance to the room polygon edges
            clear = _clearance((px, py), room_poly) if room_poly else 1.0
            score = (1 if inside else 0, clear)
            if best is None or score > best[0]:
                best = (score, side)
        self.side = best[1]

    def lat(self, side):
        ax, ay = _dir(self.yaw)
        return -ay * side, ax * side

    def edge(self, side):
        lx, ly = self.lat(side)
        ax, ay = _dir(self.yaw)
        return (self.x + 0.30 * lx - 0.05 * ax, self.y + 0.30 * ly - 0.05 * ay)

    def side_yaw(self, side):
        lx, ly = self.lat(side)
        return math.atan2(ly, lx)

    def approach(self, side, d=0.80):
        lx, ly = self.lat(side)
        ax, ay = _dir(self.yaw)
        return (self.x + d * lx - 0.05 * ax, self.y + d * ly - 0.05 * ay)

    def lie_root(self):
        ax, ay = _dir(self.yaw)
        return (self.x + self.LIE_ALONG * ax, self.y + self.LIE_ALONG * ay)


def _clearance(p, poly):
    best = 1e9
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        dx, dy = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 < 1e-12 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / L2))
        cx, cy = a[0] + t * dx, a[1] + t * dy
        best = min(best, math.hypot(p[0] - cx, p[1] - cy))
    return best


def stool_def(place_id):
    """DEF name of the stool world_parts.humans() puts at a hub-room seat (same rule as the generator)."""
    return 'STOOL_' + ''.join(ch if ch.isalnum() else '_' for ch in place_id)


class Places:
    def __init__(self, campus, has_node=None, lane_clear=None):
        """lane_clear(x, y, floor) -> m to the robots' driving band (walkgraph.robot_clearance)."""
        self.campus = campus
        self.lane_clear = lane_clear
        self.seats = {}
        self.beds = {}
        self.by_room = {}
        self.desks = {}             # room id -> (x, y, yaw, floor): stand here to work at the desk
        self.dropped = []           # seats left out (too close to the robots' band)
        self._spots = {}
        self.doors = {}             # floor -> [(a, b)] door openings
        for w in campus.data.get('walls', []):
            a, b = w['a'], w['b']
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            if L < 1e-6:
                continue
            ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            for o in w.get('openings', []):
                if len(o) > 2 and o[2] in ('door', 'smartdoor'):
                    self.doors.setdefault(w['floor'], []).append(((a[0] + ux * o[0], a[1] + uy * o[0]),
                                                                  (a[0] + ux * o[1], a[1] + uy * o[1])))
        places = campus.places
        rooms = campus.rooms
        wk_seats = {}
        for p in places:
            rid = p.get('room')
            if p['kind'] == 'chair' and rid and rid in rooms and rooms[rid]['kind'] == 'common':
                wk_seats.setdefault(rid, []).append(p)
        for p in places:
            kind = p['kind']
            rid = p.get('room')
            room = rooms.get(rid) if rid else None
            if kind == 'bed':
                self.beds[p['id']] = Bed(p, room['_poly'] if room else None)
                continue
            if kind == 'chair' and room is not None:
                rk = room['kind']
                if p['id'].endswith(':CHAIR') and rk in ('care', 'apartment', 'lab_apartment'):
                    hx, hy = _dir(p['yaw'])
                    sx, sy = p['x'] - 0.03 * hx, p['y'] - 0.03 * hy
                    self._add(Seat(p['id'], sx, sy, p['yaw'], 0.475, p['floor'], rid,
                                   (sx + 0.55 * hx, sy + 0.55 * hy), 0.45, 'armchair', p.get('zone')))
                elif rk == 'common':
                    grp = wk_seats.get(rid, [p])
                    cx = sum(q['x'] for q in grp) / len(grp)
                    cy = sum(q['y'] for q in grp) / len(grp)
                    wing = campus.wings.get(room.get('wing') or '')
                    sx, sy = p['x'], p['y']
                    if wing is not None:
                        ax, ay = _dir(math.radians(wing['angle']))
                        dx, dy = cx - p['x'], cy - p['y']
                        along = dx * ax + dy * ay
                        px, py = dx - along * ax, dy - along * ay
                        head = math.atan2(py, px) if math.hypot(px, py) > 1e-3 else p['yaw']
                        if len(grp) == 6:
                            # onto the stool the generator bakes (arch.py dining table: stools at +-0.8 m
                            # along, +-0.78 m across; the places are at +-0.9 / +-0.85 m)
                            u = -along
                            v = math.hypot(px, py)
                            u_s = 0.8 * (round(u / 0.9) if abs(u) > 0.3 else 0)
                            hx0, hy0 = _dir(head)
                            sx = cx + u_s * ax - 0.78 * hx0
                            sy = cy + u_s * ay - 0.78 * hy0
                            if abs(v - 0.85) > 0.3:
                                sx, sy = p['x'], p['y']
                    else:
                        head = math.atan2(cy - p['y'], cx - p['x'])
                    hx, hy = _dir(head)
                    self._add(Seat(p['id'], sx, sy, head, 0.475, p['floor'], rid,
                                   (sx - 0.45 * hx, sy - 0.45 * hy), -0.45, 'stool', p.get('zone')))
                elif rk in HUB_SEAT_KINDS or p['id'].endswith(':DESK'):
                    if p['id'].endswith(':DESK'):
                        self.desks[rid] = (p['x'], p['y'], p['yaw'], p['floor'])
                    if has_node is not None and not has_node(stool_def(p['id'])):
                        continue            # no stool there: nobody sits on thin air
                    hx, hy = _dir(p['yaw'])
                    self._add(Seat(p['id'], p['x'], p['y'], p['yaw'], STOOL_H, p['floor'], rid,
                                   (p['x'] - 0.45 * hx, p['y'] - 0.45 * hy), -0.45, 'stool', p.get('zone')))
            elif kind == 'bench':
                pid = p['id']
                if pid.startswith('PLAZA-BENCH'):
                    face = math.atan2(p['y'], p['x'])          # outwards (backrest towards the fountain)
                    hx, hy = _dir(face)
                    tx, ty = -hy, hx
                    for j, off in enumerate((-0.45, 0.45)):
                        sx, sy = p['x'] + off * tx - 0.05 * hx, p['y'] + off * ty - 0.05 * hy
                        self._add(Seat('%s#%d' % (pid, j), sx, sy, face, 0.48, 0, None,
                                       (sx + 0.5 * hx, sy + 0.5 * hy), 0.42, 'bench', 'hub'))
                elif pid.startswith('PARK-BENCH'):
                    face = p['yaw'] - math.pi / 2               # Bench PROTO faces its local +x
                    hx, hy = _dir(face)
                    tx, ty = -hy, hx
                    for j, off in enumerate((-0.5, 0.5)):
                        sx, sy = p['x'] + off * tx - 0.03 * hx, p['y'] + off * ty - 0.03 * hy
                        self._add(Seat('%s#%d' % (pid, j), sx, sy, face, 0.53, 0, None,
                                       (sx + 0.55 * hx, sy + 0.55 * hy), 0.45, 'bench', 'outdoor', outdoor=True))

    def _add(self, s):
        if self.lane_clear is not None:
            d = min(self.lane_clear(s.x, s.y, s.floor), self.lane_clear(s.approach[0], s.approach[1], s.floor))
            if d < MIN_LANE_CLEAR:
                self.dropped.append((s.id, round(d, 2)))
                return
        self.seats[s.id] = s
        self.by_room.setdefault(s.room, []).append(s)

    def door_clearance(self, x, y, floor):
        return min([seg_dist((x, y), a, b) for a, b in self.doors.get(floor, ())] or [1e9])

    def stand_spots(self, rid):
        """Standing spots in a room: [(x, y, wall clearance, furniture clearance)] on a 0.6 m grid in the
        room frame (u radial, v tangential), >= 0.55 m from the walls, 0.5 m from the furniture, 1.0 m
        from the doors and MIN_LANE_CLEAR from the robots' band.  Cached per room."""
        if rid in self._spots:
            return self._spots[rid]
        room = self.campus.rooms.get(rid)
        out = []
        if room is not None:
            poly = room['_poly']
            f = room['floor']
            cx, cy = room['centroid']
            a = math.atan2(cy, cx) if room['id'].startswith('H-') else 0.0
            ca, sa = math.cos(a), math.sin(a)
            obs = room_obstacles(room)
            for i in range(-6, 7):
                for j in range(-6, 7):
                    u, v = 0.6 * i, 0.6 * j
                    x, y = cx + u * ca - v * sa, cy + u * sa + v * ca
                    if not point_in_poly(x, y, poly):
                        continue
                    wc = poly_clearance((x, y), poly)
                    oc = obstacle_clearance(x, y, obs)
                    if wc < 0.55 or oc < 0.5 or self.door_clearance(x, y, f) < 1.0:
                        continue
                    if self.lane_clear is not None and self.lane_clear(x, y, f) < MIN_LANE_CLEAR:
                        continue
                    out.append((x, y, wc, oc))
        self._spots[rid] = out
        return out

    def room_seats(self, rid):
        return self.by_room.get(rid, [])

    def bed_of(self, rid):
        return next((b for b in self.beds.values() if b.room == rid), None)

    def armchair_of(self, rid):
        return next((s for s in self.by_room.get(rid, []) if s.kind == 'armchair'), None)

    def benches(self, prefix):
        return [s for s in self.seats.values() if s.id.startswith(prefix)]
