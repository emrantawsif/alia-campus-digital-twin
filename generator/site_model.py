"""Parametric model of the ALIA campus (ALIA-Areal, Weiherhammer).

This file is the single source of truth for the building: it turns a handful of layout
parameters into rooms, walls with doors and windows, floor slabs, roofs, the robots'
navigation graph, places for people and the outdoor site. ``build_world.py`` turns the result
into the Webots world (``worlds/alia_campus.wbt``) and into ``data/campus.json`` which every
controller and the web dashboard read at runtime.

Layout (ENU, metres, origin = centre of the Marktplatz atrium, +y = north):

* Hub: an octagonal ring building (apothem 19 m) around a round atrium. On the ground floor the
  atrium is the covered market square (Marktplatz) with a colonnade of rainbow fins at r = 10 m;
  on floors 1 and 2 a 3 m gallery (r = 10..13 m) rings the open atrium void. Two panoramic glass
  elevators stand in the atrium. Hub rooms (kitchen, pharmacy, laundry, robot hub, nurse
  stations, ...) sit between the gallery and the octagon.
* Eight wings ("petals") attach to the eight octagon faces, one every 45 degrees, each with a
  central corridor, rooms on both sides and a rounded common room (Wohnkueche) at the tip.
  Upper floors are shorter (terraces with green roofs), like the architects' rendering.
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'libraries', 'python'))

from aliatwin import geom  # noqa: E402
from aliatwin.geom import Frame, polar  # noqa: E402

# ------------------------------------------------------------------------------- dimensions
FLOOR_H = 3.2            # floor to floor
SLAB_T = 0.30            # slab thickness
CEIL_H = FLOOR_H - SLAB_T
WALL_EXT = 0.36          # exterior wall thickness
WALL_INT = 0.14          # interior wall thickness
PARAPET = 0.55           # roof parapet above the roof slab top
RAIL_H = 1.05            # terrace railing height

HUB_VOID_R = 10.0        # atrium void / colonnade radius
HUB_GALLERY_R = 13.0     # gallery outer wall (centre line)
HUB_APOTHEM = 19.0       # octagon apothem: wings start here
RING_NODE_R = 11.5       # robots' ring lane centre
N_RING = 32
RING_STEP = 2 * math.pi / N_RING                 # 11.25 deg
RING_PHASE = RING_STEP / 2                       # 32-gon vertices at 5.625 + k*11.25 deg
OCT_R = HUB_APOTHEM / math.cos(math.pi / 8)      # octagon vertex radius (20.57 m)
GALLERY_VR = HUB_GALLERY_R / math.cos(RING_STEP / 2)  # 32-gon vertex radius
CORR_HALF = GALLERY_VR * math.sin(RING_STEP / 2)      # 1.28 m: corridor half width

ELEVATOR_R = 7.9         # cabin centre radius
ELEVATOR_ANGLES = {'E1': 67.5, 'E2': 247.5}
CABIN_W = 1.7            # tangential (PhysicsElevator cabinSize x)
CABIN_D = 2.2            # radial (PhysicsElevator cabinSize y; open front faces the gallery)
SILL_GAP = 0.03          # cabin floor edge to landing sill
CLERESTORY_TOP = 3 * FLOOR_H + 2.0
DOME_APEX = CLERESTORY_TOP + 1.8

FLOORS = (0, 1, 2)
FLOOR_NAMES = {0: 'EG (ground floor)', 1: '1. OG (first floor)', 2: '2. OG (second floor)'}


def floor_z(f):
    return f * FLOOR_H


# ----------------------------------------------------------------------------------- wings
# lengths: per floor, from the octagon face (u = 19 m) to the tip of the rounded end.
WINGS = [
    dict(id='W1', angle=0.0, width=12.6, lengths={0: 27.0, 1: 22.0}, use='dementia', room_w=4.0,
         name_de='Ambulant betreute Demenz-WG', name_en='Dementia Care Flats', facade='wood', number=1),
    dict(id='W2', angle=45.0, width=12.6, lengths={0: 30.0, 1: 30.0, 2: 24.0}, use='apartment', room_w=5.0,
         name_de='Apartments', name_en='Apartments', facade='wood', number=2),
    dict(id='W3', angle=90.0, width=12.6, lengths={0: 33.0, 1: 33.0, 2: 26.0}, use='apartment', room_w=5.0,
         name_de='Barrierefreies Wohnen', name_en='Barrier-free Living', facade='wood', number=3),
    dict(id='W4', angle=135.0, width=12.6, lengths={0: 27.0, 1: 27.0, 2: 22.0}, use='livinglab', room_w=4.6,
         name_de='Living Lab', name_en='Living Lab', facade='wood_dark', number=4),
    dict(id='W5', angle=180.0, width=12.6, lengths={0: 33.0, 1: 27.0, 2: 21.0}, use='care', room_w=4.0,
         name_de='Kurzzeitpflege', name_en='Short-term Care', facade='stone', number=5),
    dict(id='W6', angle=225.0, width=12.6, lengths={0: 28.0, 1: 21.0}, use='daycare', room_w=5.5,
         name_de='Tagespflege & Nachtbetreuung', name_en='Day & Night Care', facade='wood', number=6),
    dict(id='W7', angle=270.0, width=12.6, lengths={0: 27.0, 1: 21.0}, use='kiga', room_w=6.5,
         name_de='Kiga + Krippe', name_en='Kindergarten & Nursery', facade='red', number=7),
    dict(id='W8', angle=315.0, width=13.0, lengths={0: 24.0}, use='hall', room_w=6.0,
         name_de='Bildungs- und Begegnungsstaette', name_en='Education & Meeting Centre', facade='glass',
         number=8, tall=True),
]
WING_BY_ID = {w['id']: w for w in WINGS}

COMMON_LEN = 5.0         # straight part of the common room before the rounded tip

ROOM_KIND_BY_USE = {
    'dementia': 'care', 'apartment': 'apartment', 'livinglab': 'lab_apartment', 'care': 'care',
    'daycare': 'daycare', 'kiga': 'kiga', 'hall': 'seminar',
}

# ------------------------------------------------------------------------------- hub rooms
# sector s spans wing angles 45 s .. 45 (s+1) degrees; slots 1..3 are the door positions at
# 45 s + 11.25 k degrees. Each entry: (first slot, last slot, kind, key, english name, german name)
HUB_SECTORS = {
    0: {0: [(1, 2, 'robot_hub', 'ROBOTHUB', 'Robot Hub & Charging', 'Roboter-Hub'),
            (3, 3, 'store', 'STORE', 'Central Store', 'Zentrallager')],
        1: [(1, 1, 'pharmacy', 'PHARMACY', 'Pharmacy & Medication Room', 'Apotheke / Medikamentenraum'),
            (2, 3, 'doctor', 'DOCTOR', "Doctor's Practice & Lab", 'Arztpraxis & Labor')],
        2: [(1, 3, 'cafe', 'CAFE', 'Marktcafe', 'Marktcafe')],
        3: [(1, 1, 'hairdresser', 'HAIR', 'Hairdresser', 'Friseur'),
            (2, 3, 'physio', 'PHYSIO', 'Physiotherapy', 'Physiotherapie')],
        4: [(1, 1, 'stairs', 'STAIRS_S', 'Staircase South', 'Treppenhaus Sued'),
            (2, 3, 'hall', 'PFARRHEIM', 'Parish & Multi-purpose Hall', 'Pfarrheim / Mehrzweckraum')],
        5: [(1, 3, 'foyer', 'FOYER', 'Foyer & Reception', 'Foyer & Empfang')],
        6: [(1, 3, 'kitchen', 'KITCHEN', 'Central Kitchen', 'Zentralkueche')],
        7: None},
    1: {0: [(1, 1, 'nurse', 'NURSE_E', 'Nurse Station East', 'Pflegestuetzpunkt Ost'),
            (2, 3, 'office', 'OFFICE_E', 'Care Management', 'Pflegedienstleitung')],
        1: [(1, 1, 'supply', 'SUPPLY_N', 'Supply Room', 'Versorgungsraum'),
            (2, 3, 'staff', 'STAFF', 'Staff Room', 'Personalraum')],
        2: [(1, 3, 'library', 'LIBRARY', 'Library & Reading Cafe', 'Bibliothek & Lesecafe')],
        3: [(1, 1, 'nurse', 'NURSE_W', 'Nurse Station West', 'Pflegestuetzpunkt West'),
            (2, 3, 'therapy', 'THERAPY', 'Occupational Therapy', 'Ergotherapie')],
        4: [(1, 1, 'stairs', 'STAIRS_S', 'Staircase South', 'Treppenhaus Sued'),
            (2, 3, 'gym', 'GYM', 'Movement Room', 'Bewegungsraum')],
        5: [(1, 3, 'office', 'ADMIN', 'Administration', 'Verwaltung')],
        6: [(1, 1, 'supply', 'SUPPLY_K', 'Linen & Supply Store', 'Waesche- und Materiallager'),
            (2, 3, 'meeting', 'MEETING', 'Family Meeting Room', 'Angehoerigenraum')],
        7: None},
    2: {0: [(1, 1, 'nurse', 'NURSE_N', 'Nurse Station North', 'Pflegestuetzpunkt Nord'),
            (2, 3, 'guest', 'GUEST', 'Guest Apartment', 'Gaesteappartement')],
        1: [(1, 1, 'supply', 'SUPPLY_N', 'Supply Room', 'Versorgungsraum'),
            (2, 3, 'lounge', 'SKYLOUNGE', 'Sky Lounge', 'Sky-Lounge')],
        2: [(1, 3, 'control', 'TWINCTRL', 'Digital Twin Control Room', 'Digital-Twin-Leitstand')],
        3: [(1, 1, 'nurse', 'NURSE_S', 'Nurse Station South', 'Pflegestuetzpunkt Sued'),
            (2, 3, 'office', 'RESEARCH', 'Research Office', 'Forschungsbuero')],
        4: [(1, 1, 'stairs', 'STAIRS_S', 'Staircase South', 'Treppenhaus Sued'),
            (2, 3, 'quiet', 'QUIET', 'Room of Silence', 'Raum der Stille')],
        5: [(1, 3, 'office', 'OFFICES', 'Offices', 'Bueros')],
        6: [(1, 3, 'tech', 'TECH', 'Building Services', 'Technikzentrale')],
        7: None},
}
# sector 7 (315..360 deg, W8 .. W1): see SECTOR7 below; it holds the north stairs on every
# floor plus a room per floor. Sector 1 holds elevator E1's landing on the gallery.
SECTOR7 = {
    0: [(1, 2, 'laundry', 'LAUNDRY', 'Laundry', 'Waescherei'),
        (3, 3, 'stairs', 'STAIRS_N', 'Staircase North', 'Treppenhaus Nord')],
    1: [(1, 2, 'office', 'IT', 'IT & Telecare Hub', 'IT & Telecare'),
        (3, 3, 'stairs', 'STAIRS_N', 'Staircase North', 'Treppenhaus Nord')],
    2: [(1, 2, 'office', 'LIVINGLAB_OPS', 'Living Lab Operations', 'Living-Lab-Betrieb'),
        (3, 3, 'stairs', 'STAIRS_N', 'Staircase North', 'Treppenhaus Nord')],
}
for _f in FLOORS:
    HUB_SECTORS[_f][7] = SECTOR7[_f]

# The kitchen (sector 6 on floor 0) sits between W7 (270) and W8 (315); the foyer (sector 5)
# between W6 (225) and W7 (270). The main entrance vestibule leaves the foyer through the octagon
# vertex at 247.5 deg... see ENTRANCE below.

ENTRANCE_ANGLE = 247.5       # octagon vertex between W6 (225) and W7 (270): main entrance
SERVICE_ANGLE = 292.5        # vertex between W7 and W8: goods entrance of the kitchen
VESTIBULE_OUT_R = 26.0       # sliding doors of the entrance vestibule
VESTIBULE_W = 2.6

# enterable rooms: robots drive inside to these points; the others are served at the door
ENTERABLE = {'robot_hub', 'kitchen', 'store', 'supply', 'laundry', 'foyer'}


# --------------------------------------------------------------------------------- classes
class Opening:
    __slots__ = ('t0', 't1', 'kind', 'sill', 'head', 'room', 'leaf')

    def __init__(self, t0, t1, kind, sill=0.0, head=2.2, room=None, leaf=None):
        self.t0, self.t1, self.kind, self.sill, self.head, self.room, self.leaf = t0, t1, kind, sill, head, room, leaf


class Wall:
    """A straight wall on one floor. z values are relative to the floor top."""

    def __init__(self, p0, p1, floor, kind, zone, thick=None, z0=0.0, z1=CEIL_H, finish=None, level=None):
        self.p0, self.p1 = p0, p1
        self.floor = floor
        self.kind = kind            # 'ext', 'int', 'glass', 'rail', 'parapet'
        self.zone = zone
        self.thick = thick if thick is not None else (WALL_EXT if kind == 'ext' else WALL_INT)
        self.z0, self.z1 = z0, z1
        self.finish = finish        # facade material for exterior walls
        self.openings = []
        self.level = floor if level is None else level

    @property
    def length(self):
        return geom.dist(self.p0, self.p1)

    def add_opening(self, center_t, width, kind, **kw):
        L = self.length
        t0 = max(0.05, center_t - width / 2)
        t1 = min(L - 0.05, center_t + width / 2)
        if t1 - t0 > 0.3:
            self.openings.append(Opening(t0, t1, kind, **kw))

    def point_at(self, t):
        return geom.lerp(self.p0, self.p1, t / self.length)


class Room:
    def __init__(self, rid, floor, zone, kind, name_en, name_de, poly, **kw):
        self.id = rid
        self.floor = floor
        self.zone = zone
        self.kind = kind
        self.name_en = name_en
        self.name_de = name_de
        self.poly = geom.ensure_ccw(poly)
        self.window_dirs = []       # outward normals (rad) of exterior windows
        self.window_area = 0.0
        self.door = None            # (x, y) of the door centre
        self.nav = None             # nav node used for deliveries
        self.extra = kw

    @property
    def area(self):
        return abs(geom.polygon_area(self.poly))

    @property
    def centroid(self):
        return geom.polygon_centroid(self.poly)


class Nav:
    def __init__(self):
        self.nodes = {}
        self.edges = []

    def node(self, nid, x, y, floor, kind, zone, heading=None, room=None, label=None, lane=0.0):
        if nid in self.nodes:
            raise ValueError('duplicate nav node ' + nid)
        self.nodes[nid] = dict(id=nid, x=round(x, 3), y=round(y, 3), floor=floor, z=round(floor_z(floor), 3),
                               kind=kind, zone=zone, heading=None if heading is None else round(heading, 4),
                               room=room, label=label, lane=lane)
        return nid

    def edge(self, a, b, kind, lane=0.0, width=2.0, elevator=None):
        na, nb = self.nodes[a], self.nodes[b]
        if kind == 'elevator':
            cost = abs(na['z'] - nb['z'])
        else:
            cost = math.hypot(na['x'] - nb['x'], na['y'] - nb['y'])
        self.edges.append(dict(a=a, b=b, kind=kind, lane=lane, width=width, cost=round(cost, 3),
                               elevator=elevator))


class Site:
    def __init__(self):
        self.walls = []
        self.rooms = []
        self.slabs = []          # dict(poly, z_top, thick, level, top, side, zone)
        self.finishes = []       # dict(poly, z, color_key, level, room)
        self.corridors = []      # walkable polygons that are not rooms
        self.nav = Nav()
        self.smart_doors = []
        self.elevators = []
        self.docks = []
        self.places = []         # where people sit / stand / sleep
        self.furniture = []      # dict(kind, x, y, z, yaw, level, ...)
        self.stairs = []
        self.roof_items = []     # PV arrays, skylights, plants
        self.footprints = {}     # (zone, floor) -> polygon
        self.wing_info = {}
        self.outdoor = {}
        self.pois = {}

    def room(self, rid):
        for r in self.rooms:
            if r.id == rid:
                return r
        raise KeyError(rid)


# --------------------------------------------------------------------------------- helpers
def deg(a):
    return math.radians(a)


def octagon():
    return [polar(OCT_R, deg(22.5 + 45 * k)) for k in range(8)]


def gallery_vertex(k):
    """k-th vertex of the 32-gon gallery wall (between slots k-1/2 and k+1/2)."""
    return polar(GALLERY_VR, RING_PHASE + k * RING_STEP)


def slot_angle(sector, slot):
    return deg(45 * sector + 11.25 * slot)


def ring_index(angle_deg):
    return int(round((angle_deg % 360.0) / 11.25)) % N_RING


def wing_frame(w):
    return Frame(deg(w['angle']))


def wing_floors(w):
    return sorted(w['lengths'].keys())


def wing_cap_center(w, f):
    return HUB_APOTHEM + w['lengths'][f] - w['width'] / 2


def wing_footprint(w, f, inset=0.0):
    """Wing outline on floor f (local frame), from the octagon face to the rounded tip."""
    half = w['width'] / 2 - inset
    uc = wing_cap_center(w, f)
    pts = [(HUB_APOTHEM - 0.6, -half), (uc, -half)]
    for k in range(1, 18):
        a = -math.pi / 2 + math.pi * k / 18
        pts.append((uc + half * math.cos(a), half * math.sin(a)))
    pts += [(uc, half), (HUB_APOTHEM - 0.6, half)]
    return pts


# ------------------------------------------------------------------------------ the builder
def build():
    site = Site()
    _build_hub(site)
    for w in WINGS:
        _build_wing(site, w)
    _build_elevators(site)
    _build_entrance(site)
    _build_roofs(site)
    _build_outdoor(site)
    _link_rooms(site)
    return site


# ---------------------------------------------------------------------------------------- hub
def _build_hub(site):
    nav = site.nav
    octa = octagon()
    for f in FLOORS:
        z = floor_z(f)
        # ---- nav: ring lane around the atrium (robots keep right, 0.6 m off the centre line)
        for k in range(N_RING):
            p = polar(RING_NODE_R, k * RING_STEP)
            nav.node('F%d:R%02d' % (f, k), p[0], p[1], f, 'ring', 'hub', lane=0.6)
        for k in range(N_RING):
            nav.edge('F%d:R%02d' % (f, k), 'F%d:R%02d' % (f, (k + 1) % N_RING), 'ring', lane=0.6, width=3.0)
        # ---- nav: connector corridors (all floors); the wing part is added in _build_wing
        for s in range(8):
            fr = Frame(deg(45 * s))
            wid = WINGS[s]['id']
            c0 = nav.node('F%d:%s:C0' % (f, wid), *fr.to_world(13.8, 0.0), f, 'corridor', 'hub', lane=0.45)
            c1 = nav.node('F%d:%s:C1' % (f, wid), *fr.to_world(16.4, 0.0), f, 'corridor', 'hub', lane=0.45)
            nav.edge('F%d:R%02d' % (f, ring_index(45 * s)), c0, 'corridor', lane=0.45, width=2.5)
            nav.edge(c0, c1, 'corridor', lane=0.45, width=2.5)
        # ---- slabs: floor of level f (ground slab for f = 0, ceiling slab of f-1 otherwise)
        if f == 0:
            # 3 mm below the walking surface (the ground collider) so the elevator cabin floors at z = 0
            # do not z-fight with the market square
            site.slabs.append(dict(poly=octa, z_top=-0.003, thick=SLAB_T, level=0, top='plaza', side='concrete',
                                   zone='hub'))
        site.footprints[('hub', f)] = octa
        # ---- gallery wall (32-gon at r = 13) with connector openings and room doors
        for k in range(N_RING):
            a_mid = k * RING_STEP
            p0 = gallery_vertex(k - 1)
            p1 = gallery_vertex(k)
            ang_deg = (k * 11.25) % 360
            is_wing = abs(ang_deg / 45 - round(ang_deg / 45)) < 1e-6
            if is_wing:
                continue  # connector corridor opening
            wall = Wall(p0, p1, f, 'glass' if _sector_kind_at(f, ang_deg) in ('cafe', 'foyer', 'library', 'lounge',
                                                                               'control') else 'int', 'hub')
            sector = int(ang_deg // 45)
            slot = int(round((ang_deg - 45 * sector) / 11.25))
            spec = _room_spec(f, sector, slot)
            if spec is not None:
                kind = spec[2]
                width = {'cafe': 2.2, 'foyer': 2.3, 'kitchen': 2.0, 'robot_hub': 1.6, 'library': 1.8,
                         'lounge': 1.8, 'control': 1.8, 'hall': 1.8}.get(kind, 1.2)
                door_slot = _door_slot(spec, slot)
                if door_slot:
                    wall.add_opening(wall.length / 2, width, 'door', head=2.3, room=None,
                                     leaf='sliding' if kind in ('cafe', 'foyer', 'kitchen', 'robot_hub') else 'swing')
            site.walls.append(wall)
        # ---- colonnade / balustrade at r = 10
        if f > 0:
            for k in range(N_RING):
                p0 = polar(HUB_VOID_R / math.cos(RING_STEP / 2), RING_PHASE + (k - 1) * RING_STEP)
                p1 = polar(HUB_VOID_R / math.cos(RING_STEP / 2), RING_PHASE + k * RING_STEP)
                ang_deg = (k * 11.25) % 360
                if any(abs(((ang_deg - ea) + 180) % 360 - 180) < 1e-6 for ea in ELEVATOR_ANGLES.values()):
                    continue  # elevator bridge
                site.walls.append(Wall(p0, p1, f, 'rail', 'hub', thick=0.06, z0=0.0, z1=RAIL_H))
        # ---- connector corridors and hub sector rooms
        for s in range(8):
            th = deg(45 * s)
            fr = Frame(th)
            for side in (+1, -1):
                # connector wall, from the gallery vertex to the octagon face
                a = fr.to_world(GALLERY_VR * math.cos(RING_STEP / 2), side * CORR_HALF)
                b = fr.to_world(HUB_APOTHEM, side * CORR_HALF)
                site.walls.append(Wall(a, b, f, 'int', 'hub'))
            corr = [fr.to_world(13.0, -CORR_HALF), fr.to_world(HUB_APOTHEM, -CORR_HALF),
                    fr.to_world(HUB_APOTHEM, CORR_HALF), fr.to_world(13.0, CORR_HALF)]
            site.corridors.append(dict(poly=corr, floor=f, zone='hub'))
            site.finishes.append(dict(poly=corr, z=floor_z(f), color='corridor', level=f, room=None))
        for s in range(8):
            for spec in HUB_SECTORS[f][s]:
                _hub_room(site, f, s, spec)
        # ---- octagon faces (outer walls of the hub); split around each wing
        for s in range(8):
            w = WINGS[s]
            fr = wing_frame(w)
            half_face = HUB_APOTHEM * math.tan(math.pi / 8)
            wing_here = f in w['lengths']
            half_w = w['width'] / 2
            segs = [(-half_face, -half_w, 'ext'), (-half_w, -CORR_HALF, 'int' if wing_here else 'ext'),
                    (-CORR_HALF, CORR_HALF, 'door' if wing_here else 'ext'),
                    (CORR_HALF, half_w, 'int' if wing_here else 'ext'), (half_w, half_face, 'ext')]
            for v0, v1, kind in segs:
                a = fr.to_world(HUB_APOTHEM, v0)
                b = fr.to_world(HUB_APOTHEM, v1)
                if kind == 'door':
                    wall = Wall(a, b, f, 'int', 'hub', thick=0.2)
                    wall.add_opening(wall.length / 2, 2.0, 'smartdoor', head=2.4)
                    site.walls.append(wall)
                    door_id = '%s-%d' % (w['id'], f)
                    c = fr.to_world(HUB_APOTHEM, 0.0)
                    site.smart_doors.append(dict(id=door_id, wing=w['id'], floor=f, x=c[0], y=c[1],
                                                 z=floor_z(f), angle=fr.angle + math.pi / 2, width=2.0,
                                                 height=2.4, fire_door=True))
                    continue
                wall = Wall(a, b, f, kind, 'hub', finish='wood' if kind == 'ext' else None,
                            z1=FLOOR_H if kind == 'ext' else CEIL_H)
                if kind == 'ext':
                    _add_windows_along(wall, room=None, spacing=2.6, width=1.3, sill=0.8, head=2.5)
                site.walls.append(wall)
    # stairs (same slot on every floor)
    for key, ang in (('STAIRS_N', 348.75), ('STAIRS_S', 191.25)):
        site.stairs.append(dict(id=key, angle=deg(ang), r=16.0))
    # plaza: fountain, trees, cafe tables, market stalls, benches (ground floor)
    _furnish_plaza(site)


def _sector_kind_at(f, ang_deg):
    sector = int((ang_deg % 360) // 45)
    slot = int(round(((ang_deg % 360) - 45 * sector) / 11.25))
    spec = _room_spec(f, sector, slot)
    return spec[2] if spec else None


def _room_spec(f, sector, slot):
    for spec in HUB_SECTORS[f][sector]:
        if spec[0] <= slot <= spec[1]:
            return spec
    return None


def _door_slot(spec, slot):
    """Which slots of a hub room get a door: the middle one (or both for the robot hub)."""
    s0, s1, kind = spec[0], spec[1], spec[2]
    if kind == 'robot_hub':
        return slot in (s0, s1)
    if kind == 'kitchen':
        return slot in (s0, s1)   # one-way robot loop: in through one door, out through the other
    if kind in ('cafe', 'foyer', 'library', 'control', 'lounge'):
        return True
    return slot == (s0 + s1) // 2 if s1 - s0 != 1 else slot == s0


def _hub_room(site, f, s, spec):
    s0, s1, kind, key, name_en, name_de = spec
    th0 = 45 * s
    octa = octagon()
    poly = list(octa)
    # start boundary
    if s0 == 1:
        fr = Frame(deg(th0))
        pt = fr.to_world(0, CORR_HALF + WALL_INT / 2)
        n = fr.dir_world(0, 1)
        poly = geom.clip_halfplane(poly, pt, n)
    else:
        a = deg(th0 + 11.25 * s0 - 5.625)
        poly = geom.clip_halfplane(poly, (0.0, 0.0), (-math.sin(a), math.cos(a)))
    # end boundary
    if s1 == 3:
        fr = Frame(deg(th0 + 45))
        pt = fr.to_world(0, -CORR_HALF - WALL_INT / 2)
        n = fr.dir_world(0, -1)
        poly = geom.clip_halfplane(poly, pt, n)
    else:
        a = deg(th0 + 11.25 * s1 + 5.625)
        poly = geom.clip_halfplane(poly, (0.0, 0.0), (math.sin(a), -math.cos(a)))
    # inside the octagon walls
    shrink = []
    for k in range(8):
        a = deg(45 * k)
        nrm = (-math.cos(a), -math.sin(a))
        pt = polar(HUB_APOTHEM - WALL_EXT / 2, a)
        shrink.append((pt, nrm))
    for pt, nrm in shrink:
        poly = geom.clip_halfplane(poly, pt, nrm)
    poly = geom.cut_circle(poly, HUB_GALLERY_R + WALL_INT / 2)
    rid = 'H-%d-%s' % (f, key)
    room = Room(rid, f, 'hub', kind, name_en, name_de, poly, sector=s, slots=(s0, s1))
    site.rooms.append(room)
    site.finishes.append(dict(poly=poly, z=floor_z(f), color=kind, level=f, room=rid))
    # radial wall at the end of the room (unless it ends at a connector)
    if s1 < 3:
        a = deg(th0 + 11.25 * s1 + 5.625)
        p0 = polar(GALLERY_VR, a)
        # extend to the octagon face
        p1 = _ray_octagon(a)
        site.walls.append(Wall(p0, p1, f, 'int', 'hub'))
    # door position & nav
    door_slots = [k for k in range(s0, s1 + 1) if _door_slot(spec, k)]
    nav = site.nav
    entries = []
    for k in door_slots:
        a = slot_angle(s, k)
        ring = 'F%d:R%02d' % (f, ring_index(45 * s + 11.25 * k))
        if kind in ENTERABLE:
            nid = nav.node('F%d:%s:IN%d' % (f, key, k), *polar(14.4, a), f, 'room', 'hub', heading=a, room=rid)
            # wide doors (kitchen, foyer, robot hub) let two robots pass: keep right in them too
            dw = {'kitchen': 2.0, 'foyer': 2.3, 'robot_hub': 1.6}.get(kind, 1.2)
            nav.edge(ring, nid, 'door', lane=0.3 if dw >= 1.6 else 0.0, width=dw)
        else:
            nid = nav.node('F%d:%s:D%d' % (f, key, k), *polar(12.35, a), f, 'door', 'hub', heading=a, room=rid)
            nav.edge(ring, nid, 'spur', lane=0.0, width=2.0)
        entries.append(nid)
        room.door = polar(HUB_GALLERY_R, a)
    room.nav = entries[0] if entries else None
    room.extra['entries'] = entries
    # special interiors
    if kind == 'robot_hub':
        _robot_hub(site, f, room, entries)
    elif kind == 'kitchen':
        a = slot_angle(s, 2)
        fr = Frame(a)
        # the kitchen pass has three robot slots side by side along the counter; robots come in through
        # the door at slot 3 and leave through the door at slot 1 (one-way loop, no head-on in doorways)
        door_in, door_out = entries[-1], entries[0]
        pick = nav.node('F%d:KITCHEN:PICK' % f, *fr.to_world(15.85, 0.0), f, 'poi', 'hub', heading=a, room=rid,
                        label='Kitchen pass')
        slots = [pick]
        for k, dv in enumerate((-1.3, 1.3)):
            slots.append(nav.node('F%d:KITCHEN:PICK%d' % (f, k + 2), *fr.to_world(15.85, dv), f, 'poi', 'hub', heading=a,
                                  room=rid, label='Kitchen pass %d' % (k + 2)))
        # a lane 1.3 m behind the slots, so robots pass the ones standing at the counter with room to spare
        rears = []
        for k, dv in enumerate((0.0, -1.3, 1.3)):
            rears.append(nav.node('F%d:KITCHEN:LANE%d' % (f, k + 1), *fr.to_world(14.55, dv), f, 'room', 'hub', room=rid))
            nav.edge(rears[-1], slots[k], 'spur', width=1.4)
        r_mid, r_left, r_right = rears           # v = 0, -1.3, +1.3 (left/right as seen from the gallery)
        nav.edge(r_left, r_mid, 'room', width=1.4)
        nav.edge(r_mid, r_right, 'room', width=1.4)
        for door in (door_in, door_out):
            dn = nav.nodes[door]
            near = min((r_left, r_right), key=lambda r: math.hypot(nav.nodes[r]['x'] - dn['x'], nav.nodes[r]['y'] - dn['y']))
            nav.edge(door, near, 'room', width=1.6)
        slots_and_lane = slots + rears
        room.nav = pick
        site.pois['kitchen'] = pick
        site.pois['kitchen_slots'] = slots
        site.pois.setdefault('one_way', {})['kitchen'] = dict(nodes=slots_and_lane, entry=door_in, exit=door_out)
        site.furniture.append(dict(kind='counter', x=fr.to_world(17.0, 0.0)[0], y=fr.to_world(17.0, 0.0)[1],
                                   z=floor_z(f), yaw=a + math.pi / 2, length=4.4, level=f))
    elif kind == 'pharmacy':
        site.pois['pharmacy'] = room.nav
    elif kind == 'store':
        site.pois['store'] = room.nav
    elif kind == 'laundry':
        site.pois['laundry'] = room.nav
    elif kind == 'foyer':
        site.pois['reception'] = room.nav
    elif kind == 'doctor':
        site.pois.setdefault('lab', room.nav)
    elif kind == 'cafe':
        site.pois['cafe'] = room.nav
    elif kind == 'nurse':
        site.pois.setdefault('nurse_stations', []).append(room.nav)
    elif kind == 'supply':
        site.pois.setdefault('supply_rooms', []).append(room.nav)
    if kind == 'pharmacy' and f == 0:
        pass
    _furnish_hub_room(site, room)


def _ray_octagon(a):
    """Point where the ray from the origin at angle a meets the octagon (inner wall face)."""
    best = None
    for k in range(8):
        n = deg(45 * k)
        c = math.cos(a - n)
        if c <= 1e-6:
            continue
        r = (HUB_APOTHEM - 0.0) / c
        if best is None or r < best:
            best = r
    return polar(best, a)


def _robot_hub(site, f, room, entries):
    nav = site.nav
    ys = [2.3, 3.3, 4.3, 5.3, 6.3, 7.3]
    rows = []
    for i, y in enumerate(ys):
        rn = nav.node('F%d:ROBOTHUB:ROW%d' % (f, i + 1), 15.5, y, f, 'room', 'hub', room=room.id)
        pad = nav.node('F%d:DOCK%d' % (f, i + 1), 17.75, y, f, 'dock', 'hub', heading=0.0, room=room.id,
                       label='Dock %d' % (i + 1))
        nav.edge(rn, pad, 'spur', width=1.0)
        if rows:
            nav.edge(rows[-1], rn, 'room', width=1.6)
        rows.append(rn)
        site.docks.append(dict(id='DOCK%d' % (i + 1), node=pad, x=18.45, y=y, z=floor_z(f), yaw=math.pi))
    # doors at 11.25 and 22.5 deg -> nearest rows
    for e in entries:
        n = nav.nodes[e]
        best = min(rows, key=lambda r: math.hypot(nav.nodes[r]['x'] - n['x'], nav.nodes[r]['y'] - n['y']))
        nav.edge(e, best, 'room', width=1.4)
    site.pois['robot_hub'] = rows[0]
    # one-way traffic: robots come home through the door at 22.5 deg and leave through 11.25 deg
    pads = ['F%d:DOCK%d' % (f, i + 1) for i in range(len(ys))]
    site.pois.setdefault('one_way', {})['robot_hub'] = dict(nodes=rows + pads, entry=entries[-1], exit=entries[0])


def _add_windows_along(wall, room, spacing, width, sill, head, kind='window', margin=0.5):
    L = wall.length
    n = int((L - 2 * margin) // spacing)
    if n <= 0:
        if L > width + 2 * 0.3:
            wall.add_opening(L / 2, width, kind, sill=sill, head=head, room=room)
        return
    start = (L - n * spacing) / 2 + spacing / 2
    for i in range(n):
        wall.add_opening(start + i * spacing, width, kind, sill=sill, head=head, room=room)


# --------------------------------------------------------------------------------------- wings
def _build_wing(site, w):
    nav = site.nav
    fr = wing_frame(w)
    half = w['width'] / 2
    floors = wing_floors(w)
    top = max(floors)
    use = w['use']
    info = dict(id=w['id'], angle=w['angle'], width=w['width'], floors={}, name_en=w['name_en'],
                name_de=w['name_de'], use=use, number=w['number'], facade=w['facade'])
    site.wing_info[w['id']] = info
    for f in floors:
        z = floor_z(f)
        uc = wing_cap_center(w, f)
        u_cr = uc - COMMON_LEN                       # common room starts here
        u_tip = uc + half
        fp_local = wing_footprint(w, f)
        fp = [fr.to_world(*p) for p in fp_local]
        site.footprints[(w['id'], f)] = fp
        # slab under this floor: ground slab for f = 0; upper floors stand on the slab of f-1
        if f == 0:
            site.slabs.append(dict(poly=fp, z_top=0.0, thick=SLAB_T, level=0, top='floor', side='concrete',
                                   zone=w['id']))
        # the ceiling slab of floor f is the floor of f+1 or a roof/terrace: level f+1
        roof_kind = 'terrace' if (f + 1) in w['lengths'] or f < top else 'roof'
        site.slabs.append(dict(poly=fp, z_top=floor_z(f + 1), thick=SLAB_T, level=f + 1,
                               top='green' if f == top else 'terrace', side='facade_' + w['facade'],
                               zone=w['id'], roof=(f == top)))
        # rooms
        span = u_cr - HUB_APOTHEM
        n_mod = max(1, int(round(span / w['room_w'])))
        mod = span / n_mod
        modules = [(HUB_APOTHEM + i * mod, HUB_APOTHEM + (i + 1) * mod) for i in range(n_mod)]
        info['floors'][f] = dict(length=w['lengths'][f], modules=n_mod, cap_center=uc, common_start=u_cr)
        kind = ROOM_KIND_BY_USE[use]
        # corridor finish polygon
        corr = [fr.to_world(HUB_APOTHEM, -CORR_HALF), fr.to_world(u_cr, -CORR_HALF),
                fr.to_world(u_cr, CORR_HALF), fr.to_world(HUB_APOTHEM, CORR_HALF)]
        site.corridors.append(dict(poly=corr, floor=f, zone=w['id']))
        site.finishes.append(dict(poly=corr, z=z, color='corridor', level=f, room=None))
        # corridor walls (with doors) both sides
        corr_walls = {}
        for side in (+1, -1):
            a = fr.to_world(HUB_APOTHEM, side * CORR_HALF)
            b = fr.to_world(u_cr, side * CORR_HALF)
            wall = Wall(a, b, f, 'int', w['id'])
            corr_walls[side] = wall
            site.walls.append(wall)
            # exterior long wall, split where the floor above ends (for the terrace parapet)
            ext_breaks = [HUB_APOTHEM, uc]
            for g in floors:
                if g > f:
                    ucg = wing_cap_center(w, g)
                    if HUB_APOTHEM < ucg < uc:
                        ext_breaks.append(ucg)
            ext_breaks = sorted(set(round(x, 4) for x in ext_breaks))
            for i in range(len(ext_breaks) - 1):
                u0, u1 = ext_breaks[i], ext_breaks[i + 1]
                ext = Wall(fr.to_world(u0, side * half), fr.to_world(u1, side * half), f, 'ext', w['id'],
                           finish=w['facade'], z1=FLOOR_H)
                ext.tag = ('long', side, u0, u1)
                site.walls.append(ext)
        # room partitions and rooms
        num = 1
        for i, (u0, u1) in enumerate(modules):
            for side in (+1, -1):
                if i > 0:
                    a = fr.to_world(u0, side * (CORR_HALF + WALL_INT / 2))
                    b = fr.to_world(u0, side * (half - WALL_EXT / 2))
                    site.walls.append(Wall(a, b, f, 'int', w['id']))
                v_in = side * (CORR_HALF + WALL_INT / 2)
                v_out = side * (half - WALL_EXT / 2)
                poly = [fr.to_world(u0 + WALL_INT / 2, v_in), fr.to_world(u1 - WALL_INT / 2, v_in),
                        fr.to_world(u1 - WALL_INT / 2, v_out), fr.to_world(u0 + WALL_INT / 2, v_out)]
                rkind = kind
                name_en = {'care': 'Care room', 'apartment': 'Apartment', 'lab_apartment': 'Smart apartment',
                           'daycare': 'Day-care room', 'kiga': 'Group room', 'seminar': 'Seminar room'}[kind]
                name_de = {'care': 'Pflegezimmer', 'apartment': 'Wohnung', 'lab_apartment': 'Smart-Wohnung',
                           'daycare': 'Tagesraum', 'kiga': 'Gruppenraum', 'seminar': 'Seminarraum'}[kind]
                if i == 0 and side == -1 and use in ('care', 'dementia', 'daycare'):
                    rkind, name_en, name_de = 'wing_supply', 'Utility & medication cabinet', 'Arbeitsraum'
                if use == 'daycare' and f == 1:
                    rkind, name_en, name_de = 'care', 'Night-care room', 'Nachtpflegezimmer'
                if use == 'kiga' and f == 1:
                    name_en, name_de = 'Nursery room', 'Krippenraum'
                rid = '%s-%d-%02d' % (w['id'], f, num)
                num += 1
                room = Room(rid, f, w['id'], rkind, name_en, name_de, poly, wing=w['id'], side=side,
                            u0=u0, u1=u1)
                room.window_dirs.append(fr.angle + side * math.pi / 2)
                site.rooms.append(room)
                site.finishes.append(dict(poly=poly, z=z, color=rkind, level=f, room=rid))
                # door near the hub-side partition
                u_door = u0 + 1.4
                t = u_door - HUB_APOTHEM
                corr_walls[side].add_opening(t, 1.1, 'door', head=2.15, room=rid, leaf='swing')
                room.door = fr.to_world(u_door, side * CORR_HALF)
                room.extra['u_door'] = u_door
                _furnish_wing_room(site, room, fr, u0, u1, side, half, f)
        # windows on the exterior long walls: one or two per module
        for wall in site.walls:
            tag = getattr(wall, 'tag', None)
            if tag is None or tag[0] != 'long' or wall.zone != w['id'] or wall.floor != f:
                continue
            _, side, u0w, u1w = tag
            for (u0, u1) in modules:
                for room in site.rooms:
                    if room.zone == w['id'] and room.floor == f and room.extra.get('side') == side and \
                            abs(room.extra.get('u0', -1) - u0) < 1e-6:
                        break
                else:
                    room = None
                mid = (u0 + u1) / 2
                if not (u0w - 1e-6 <= mid <= u1w + 1e-6):
                    continue
                mw = u1 - u0
                if mw > 4.6:
                    for off in (-mw / 4, mw / 4):
                        wall.add_opening(mid + off - u0w, min(1.6, mw / 2 - 0.6), 'window', sill=0.55, head=2.45,
                                         room=room.id if room else None)
                else:
                    wall.add_opening(mid - u0w, min(2.2, mw - 1.2), 'window', sill=0.55, head=2.45,
                                     room=room.id if room else None)
                if room is not None:
                    room.window_area += 1.9 * min(2.2, mw - 1.2)
            # the stretch of long wall beside the common room (u_cr .. uc) gets big glazing
            a_ov, b_ov = max(u0w, u_cr + 0.4), min(u1w, uc - 0.2)
            if b_ov - a_ov > 1.0:
                wall.add_opening((a_ov + b_ov) / 2 - u0w, b_ov - a_ov, 'window', sill=0.3, head=2.55,
                                 room='%s-%d-WK' % (w['id'], f))
        # common room (Wohnkueche) walls: partition across at u_cr (both sides)
        for side in (+1, -1):
            a = fr.to_world(u_cr, side * (CORR_HALF + WALL_INT / 2))
            b = fr.to_world(u_cr, side * (half - WALL_EXT / 2))
            site.walls.append(Wall(a, b, f, 'int', w['id']))
        # cap (rounded tip) exterior wall with big windows
        n_cap = 12
        cap_pts = [fr.to_world(uc + half * math.cos(-math.pi / 2 + math.pi * k / n_cap),
                               half * math.sin(-math.pi / 2 + math.pi * k / n_cap)) for k in range(n_cap + 1)]
        crid = '%s-%d-WK' % (w['id'], f)
        for k in range(n_cap):
            wall = Wall(cap_pts[k], cap_pts[k + 1], f, 'ext', w['id'], finish=w['facade'], z1=FLOOR_H)
            wall.add_opening(wall.length / 2, wall.length - 0.45, 'window', sill=0.3, head=2.55, room=crid)
            wall.tag = ('cap', k, uc, None)
            site.walls.append(wall)
        cpoly = [fr.to_world(u_cr + WALL_INT / 2, -half + WALL_EXT / 2), fr.to_world(uc, -half + WALL_EXT / 2)]
        for k in range(1, 18):
            a = -math.pi / 2 + math.pi * k / 18
            cpoly.append(fr.to_world(uc + (half - WALL_EXT / 2) * math.cos(a), (half - WALL_EXT / 2) * math.sin(a)))
        cpoly += [fr.to_world(uc, half - WALL_EXT / 2), fr.to_world(u_cr + WALL_INT / 2, half - WALL_EXT / 2)]
        common_name = {'kiga': ('Play hall', 'Spielflur'), 'hall': ('Event hall', 'Veranstaltungssaal'),
                       'livinglab': ('Living Lab showroom', 'Living-Lab-Showroom'),
                       'apartment': ('Residents lounge', 'Gemeinschaftsraum')}.get(use, ('Shared kitchen & lounge',
                                                                                         'Wohnkueche'))
        croom = Room(crid, f, w['id'], 'common', common_name[0], common_name[1], cpoly, wing=w['id'], u0=u_cr)
        croom.window_dirs += [fr.angle, fr.angle + math.pi / 2, fr.angle - math.pi / 2]
        croom.window_area += 30.0
        site.rooms.append(croom)
        site.finishes.append(dict(poly=cpoly, z=z, color='common', level=f, room=crid))
        _furnish_common_room(site, croom, fr, u_cr, uc, half, f, use)
        # parapets / railings on top of this floor's exterior walls where nothing stands above
        # (done in _build_roofs)
        # ---- nav
        wid = w['id']
        c1 = 'F%d:%s:C1' % (f, wid)
        d0 = nav.node('F%d:%s:D0' % (f, wid), *fr.to_world(18.0, 0.0), f, 'corridor', wid, lane=0.45)
        nav.edge(c1, d0, 'corridor', lane=0.45, width=2.5)
        prev = d0
        for i, (u0, u1) in enumerate(modules):
            u_door = u0 + 1.4
            kid = nav.node('F%d:%s:K%d' % (f, wid, i + 1), *fr.to_world(u_door, 0.0), f, 'corridor', wid,
                           lane=0.45)
            nav.edge(prev, kid, 'door' if i == 0 else 'corridor', lane=0.45, width=2.0 if i == 0 else 2.5)
            prev = kid
            for room in site.rooms:
                if room.zone == wid and room.floor == f and abs(room.extra.get('u0', -9) - u0) < 1e-6 \
                        and room.kind != 'common':
                    side = room.extra['side']
                    knode = nav.nodes[kid]
                    kl = fr.to_local((knode['x'], knode['y']))
                    rn = nav.node('F%d:%s' % (f, room.id), *fr.to_world(kl[0], side * 0.45), f, 'door', wid,
                                  heading=fr.angle + side * math.pi / 2, room=room.id)
                    nav.edge(kid, rn, 'spur', width=1.0)
                    room.nav = rn
        ce = nav.node('F%d:%s:WK' % (f, wid), *fr.to_world(u_cr + 1.2, 0.0), f, 'room', wid, room=crid,
                      lane=0.0)
        nav.edge(prev, ce, 'corridor', lane=0.3, width=2.5)
        # delivery point: kitchenette counter on the right-hand side of the common room
        drop = nav.node('F%d:%s:WK:DROP' % (f, wid), *fr.to_world(u_cr + 2.6, -half + 2.2), f, 'poi', wid,
                        heading=fr.angle - math.pi / 2, room=crid, label='Kitchenette')
        nav.edge(ce, drop, 'spur', width=2.0)
        croom.nav = drop
    return info


# ------------------------------------------------------------------------------------ elevators
def _build_elevators(site):
    nav = site.nav
    for eid, ang in ELEVATOR_ANGLES.items():
        a = deg(ang)
        c = polar(ELEVATOR_R, a)
        site.elevators.append(dict(id=eid, angle=a, x=c[0], y=c[1], floors=list(FLOORS),
                                   floor_z=[floor_z(f) for f in FLOORS], cabin_w=CABIN_W, cabin_d=CABIN_D,
                                   door_r=ELEVATOR_R + CABIN_D / 2 + SILL_GAP + 0.02))
        cabs = []
        for f in FLOORS:
            ring = 'F%d:R%02d' % (f, ring_index(ang))
            land = nav.node('F%d:%s:L' % (f, eid), *polar(10.25, a), f, 'elevator_landing', 'hub',
                            heading=a + math.pi, label='%s landing' % eid)
            cab = nav.node('F%d:%s:CAB' % (f, eid), *polar(ELEVATOR_R + 0.15, a), f, 'elevator_cabin', 'hub',
                           heading=a, label='%s cabin' % eid)
            nav.edge(ring, land, 'spur', width=2.0)
            nav.edge(land, cab, 'elevator_door', width=1.4, elevator=eid)
            cabs.append(cab)
            if f > 0:
                # bridge slab from the gallery edge to the shaft
                fr = Frame(a)
                r0 = ELEVATOR_R + CABIN_D / 2 + SILL_GAP
                bridge = [fr.to_world(r0, -1.8), fr.to_world(HUB_VOID_R + 0.3, -1.8),
                          fr.to_world(HUB_VOID_R + 0.3, 1.8), fr.to_world(r0, 1.8)]
                site.slabs.append(dict(poly=bridge, z_top=floor_z(f), thick=SLAB_T, level=f, top='gallery',
                                       side='steel', zone='hub'))
                site.corridors.append(dict(poly=bridge, floor=f, zone='hub'))
        for i in range(len(cabs) - 1):
            nav.edge(cabs[i], cabs[i + 1], 'elevator', elevator=eid)


# ------------------------------------------------------------------------------------ entrance
def _build_entrance(site):
    nav = site.nav
    a = deg(ENTRANCE_ANGLE)
    fr = Frame(a)
    hw = VESTIBULE_W / 2
    # vestibule walls (glass) from the octagon vertex region out to the sliding doors
    r_in = OCT_R - 1.2
    for side in (+1, -1):
        site.walls.append(Wall(fr.to_world(r_in, side * hw), fr.to_world(VESTIBULE_OUT_R, side * hw), 0, 'glass',
                               'hub', thick=0.12, z0=0.0, z1=3.0))
    door_wall = Wall(fr.to_world(VESTIBULE_OUT_R, -hw), fr.to_world(VESTIBULE_OUT_R, hw), 0, 'glass', 'hub',
                     thick=0.12, z0=0.0, z1=3.0)
    door_wall.add_opening(door_wall.length / 2, 2.2, 'smartdoor', head=2.5)
    site.walls.append(door_wall)
    c = fr.to_world(VESTIBULE_OUT_R, 0.0)
    site.smart_doors.append(dict(id='MAIN', wing=None, floor=0, x=c[0], y=c[1], z=0.0, angle=a + math.pi / 2,
                                 width=2.2, height=2.5, fire_door=False, main=True))
    poly = [fr.to_world(r_in, -hw), fr.to_world(VESTIBULE_OUT_R, -hw), fr.to_world(VESTIBULE_OUT_R, hw),
            fr.to_world(r_in, hw)]
    site.slabs.append(dict(poly=poly, z_top=0.0, thick=SLAB_T, level=0, top='plaza', side='concrete', zone='hub'))
    site.slabs.append(dict(poly=[fr.to_world(21.0, -hw - 0.3), fr.to_world(VESTIBULE_OUT_R + 3.0, -hw - 1.6),
                                 fr.to_world(VESTIBULE_OUT_R + 3.0, hw + 1.6), fr.to_world(21.0, hw + 0.3)],
                           z_top=3.3, thick=0.25, level=1, top='canopy', side='steel', zone='hub'))
    site.corridors.append(dict(poly=poly, floor=0, zone='hub'))
    # the foyer reaches the vertex: open the octagon corner (handled by the vestibule overlap)
    foyer = [r for r in site.rooms if r.id == 'H-0-FOYER'][0]
    vin = nav.node('F0:ENTRANCE:IN', *fr.to_world(r_in + 0.4, 0.0), 0, 'corridor', 'hub', lane=0.0)
    vout = nav.node('F0:ENTRANCE:OUT', *fr.to_world(VESTIBULE_OUT_R + 1.6, 0.0), 0, 'outdoor', 'outdoor', lane=0.0)
    recep = nav.node('F0:RECEPTION', *fr.to_world(16.2, -1.6), 0, 'poi', 'hub', heading=a + math.pi / 2,
                     room=foyer.id, label='Reception desk')
    door = foyer.extra['entries'][1] if len(foyer.extra['entries']) > 1 else foyer.extra['entries'][0]
    nav.edge(door, recep, 'room', width=2.0)
    # the reception desk (u 17.05..17.75, v -3.8..-0.6) stands between the vestibule and the reception point:
    # come in on the vestibule axis past the desk's inner end, then turn to the desk (straight on: the Marktplatz)
    hall = nav.node('F0:ENTRANCE:FOYER', *fr.to_world(16.2, 0.0), 0, 'corridor', 'hub', lane=0.0)
    nav.edge(vin, hall, 'room', width=2.0)
    nav.edge(hall, recep, 'room', width=2.0)
    nav.edge(hall, door, 'room', width=2.0)
    nav.edge(vin, vout, 'door', width=2.2)
    site.pois['reception'] = recep
    site.pois['entrance_out'] = vout
    site.furniture.append(dict(kind='reception_desk', x=fr.to_world(17.4, -2.2)[0], y=fr.to_world(17.4, -2.2)[1],
                               z=0.0, yaw=a, level=0))
    # the octagon facade at the vertex must be open: drop wall pieces crossing the vestibule
    keep = []
    for wall in site.walls:
        if wall.floor == 0 and wall.kind == 'ext' and wall.zone == 'hub':
            mid = geom.lerp(wall.p0, wall.p1, 0.5)
            loc = fr.to_local(mid)
            if abs(loc[1]) < hw + 1.2 and loc[0] > HUB_APOTHEM - 2:
                # split: keep the parts outside the vestibule width
                _split_out(wall, fr, hw, keep)
                continue
        keep.append(wall)
    site.walls = keep


def _split_out(wall, fr, hw, keep):
    a, b = fr.to_local(wall.p0), fr.to_local(wall.p1)
    pieces = []
    # parametrise along the wall and drop where |v| < hw
    n = 40
    inside = []
    for i in range(n + 1):
        t = i / n
        p = geom.lerp(a, b, t)
        inside.append(abs(p[1]) < hw + 0.05)
    runs = []
    cur = None
    for i in range(n + 1):
        if not inside[i]:
            if cur is None:
                cur = [i, i]
            else:
                cur[1] = i
        else:
            if cur is not None:
                runs.append(cur)
                cur = None
    if cur is not None:
        runs.append(cur)
    for r0, r1 in runs:
        if r1 - r0 < 2:
            continue
        p0 = geom.lerp(wall.p0, wall.p1, r0 / n)
        p1 = geom.lerp(wall.p0, wall.p1, r1 / n)
        nw = Wall(p0, p1, wall.floor, wall.kind, wall.zone, thick=wall.thick, z0=wall.z0, z1=wall.z1,
                  finish=wall.finish)
        keep.append(nw)


# ---------------------------------------------------------------------------------------- roofs
def _build_roofs(site):
    """Hub roof slab, the glass dome, parapets and terrace railings on the wings."""
    octa = octagon()
    for f in FLOORS:
        lvl = f + 1
        if f < 2:
            # gallery ring slab of floor f+1 (the hub stands on its ceiling slab)
            pass
    # the hub's ceiling slabs (floor of f+1 and the roof): octagon minus the atrium void
    for f in FLOORS:
        site.slabs.append(dict(poly=octa, z_top=floor_z(f + 1), thick=SLAB_T, level=f + 1,
                               top='gallery' if f < 2 else 'green', side='facade_wood', zone='hub',
                               hole_r=HUB_VOID_R + 0.02, roof=(f == 2)))
    # parapets on top floors and railings on terraces
    for wall in list(site.walls):
        if wall.kind != 'ext':
            continue
        zone, f = wall.zone, wall.floor
        mid = geom.lerp(wall.p0, wall.p1, 0.5)
        above = site.footprints.get((zone, f + 1))
        covered = False
        if zone == 'hub':
            covered = f < 2
        elif above is not None:
            # a wall is covered when its midpoint lies on/inside the footprint of the floor above
            covered = _near_or_inside(mid, above, 0.3)
        if covered:
            continue
        top_z = floor_z(f + 1)
        roof_top = (zone == 'hub' and f == 2) or (zone != 'hub' and (zone, f + 1) not in site.footprints and
                                                  all((zone, g) not in site.footprints for g in range(f + 1, 3)))
        is_roof = zone == 'hub' or roof_top
        p = Wall(wall.p0, wall.p1, f + 1, 'parapet', zone, thick=wall.thick, z0=0.0, z1=PARAPET,
                 finish=wall.finish, level=f + 1)
        site.walls.append(p)
        if not is_roof:
            site.walls.append(Wall(wall.p0, wall.p1, f + 1, 'rail', zone, thick=0.05, z0=PARAPET, z1=RAIL_H,
                                   level=f + 1))
    # clerestory with rainbow fins above the gallery, glass dome over the atrium
    site.roof_items.append(dict(kind='clerestory', r_in=HUB_VOID_R, r_out=HUB_GALLERY_R, z0=floor_z(3),
                                z1=CLERESTORY_TOP))
    site.roof_items.append(dict(kind='dome', r=HUB_GALLERY_R + 0.2, z0=CLERESTORY_TOP, apex=DOME_APEX))
    # PV arrays on the highest roofs (south-facing tilt), skylights and roof plants
    for w in WINGS:
        top = max(wing_floors(w))
        if top < 2 and w['id'] not in ('W6', 'W1'):
            continue
        fr = wing_frame(w)
        uc = wing_cap_center(w, top)
        rows = []
        u = HUB_APOTHEM + 3.0
        while u < uc - 2.0:
            rows.append(u)
            u += 3.2
        for u in rows:
            for side in (+1, -1):
                c = fr.to_world(u, side * 3.2)
                site.roof_items.append(dict(kind='pv', x=c[0], y=c[1], z=floor_z(top + 1) + 0.05, yaw=-math.pi / 2,
                                            w=2.2, l=4.6, tilt=math.radians(15), wing=w['id']))
    # roof terraces planters
    for w in WINGS:
        fr = wing_frame(w)
        floors = wing_floors(w)
        for f in floors:
            if f + 1 in w['lengths']:
                ucn = wing_cap_center(w, f + 1)
                uc = wing_cap_center(w, f)
                if uc - ucn > 3.0:
                    for k in range(-2, 3):
                        c = fr.to_world(ucn + w['width'] / 2 + 1.5, k * 1.9)
                        site.roof_items.append(dict(kind='planter', x=c[0], y=c[1], z=floor_z(f + 1), yaw=fr.angle,
                                                    level=f + 1))
                    for side in (+1, -1):
                        c = fr.to_world(ucn + w['width'] / 2 + 3.5, side * 3.0)
                        site.roof_items.append(dict(kind='terrace_seat', x=c[0], y=c[1], z=floor_z(f + 1),
                                                    yaw=fr.angle + math.pi, level=f + 1))


def _near_or_inside(p, poly, tol):
    if geom.point_in_polygon(p, poly):
        return True
    n = len(poly)
    for i in range(n):
        if geom.project_on_segment(p, poly[i], poly[(i + 1) % n])[2] < tol:
            return True
    return False


# ---------------------------------------------------------------------------------- furnishing
def _furnish_plaza(site):
    # fountain in the middle, ring of trees, cafe tables near the cafe (sector 3), market stalls
    site.furniture.append(dict(kind='fountain', x=0.0, y=0.0, z=0.0, yaw=0.0, level=0))
    for k in range(6):
        a = deg(30 + 60 * k)
        c = polar(5.6, a)
        site.furniture.append(dict(kind='plaza_tree', x=c[0], y=c[1], z=0.0, yaw=a, level=0))
        site.places.append(dict(id='PLAZA-BENCH-%d' % k, kind='bench', floor=0, x=polar(4.4, a)[0],
                                y=polar(4.4, a)[1], yaw=a + math.pi, zone='hub', room=None))
        site.furniture.append(dict(kind='bench', x=polar(4.4, a)[0], y=polar(4.4, a)[1], z=0.0, yaw=a + math.pi / 2,
                                   level=0))
    for k, ang in enumerate((99.0, 110.0, 121.0, 132.0)):
        c = polar(7.6, deg(ang))
        site.furniture.append(dict(kind='cafe_table', x=c[0], y=c[1], z=0.0, yaw=0.0, level=0))
        for j in range(2):
            a2 = deg(ang) + (math.pi / 2 if j else -math.pi / 2) * 0.0 + j * math.pi
            s = geom.add(c, polar(0.75, deg(ang) + j * math.pi + math.pi / 2))
            site.places.append(dict(id='CAFE-SEAT-%d-%d' % (k, j), kind='chair', floor=0, x=s[0], y=s[1],
                                    yaw=geom.heading(s, c), zone='hub', room=None))
    for k, ang in enumerate((20.0, 200.0, 330.0)):
        c = polar(7.3, deg(ang))
        site.furniture.append(dict(kind='market_stall', x=c[0], y=c[1], z=0.0, yaw=deg(ang) + math.pi, level=0))


def _furnish_hub_room(site, room):
    c = room.centroid
    f = room.floor
    z = floor_z(f)
    k = room.kind
    if k in ('office', 'nurse', 'research'):
        site.furniture.append(dict(kind='desk', x=c[0], y=c[1], z=z, yaw=math.atan2(c[1], c[0]), level=f))
        site.places.append(dict(id=room.id + ':DESK', kind='chair', floor=f, x=c[0] - 0.6 * math.cos(math.atan2(c[1], c[0])),
                                y=c[1] - 0.6 * math.sin(math.atan2(c[1], c[0])), yaw=math.atan2(c[1], c[0]),
                                zone='hub', room=room.id))
    elif k in ('cafe', 'library', 'lounge', 'staff', 'meeting', 'hall'):
        for d in (-1.6, 1.6):
            a = math.atan2(c[1], c[0])
            p = geom.add(c, polar(d, a + math.pi / 2))
            site.furniture.append(dict(kind='round_table', x=p[0], y=p[1], z=z, yaw=0.0, level=f))
            for j in range(2):
                s = geom.add(p, polar(0.7, a + j * math.pi))
                site.places.append(dict(id='%s:SEAT%d%d' % (room.id, int(d > 0), j), kind='chair', floor=f, x=s[0],
                                        y=s[1], yaw=geom.heading(s, p), zone='hub', room=room.id))
    elif k == 'control':
        a = math.atan2(c[1], c[0])
        site.furniture.append(dict(kind='video_wall', x=polar(18.2, a)[0], y=polar(18.2, a)[1], z=z, yaw=a + math.pi,
                                   level=f))
        site.furniture.append(dict(kind='desk', x=c[0], y=c[1], z=z, yaw=a, level=f))
    elif k in ('pharmacy', 'doctor', 'physio', 'therapy', 'gym', 'hairdresser', 'quiet', 'guest', 'tech', 'supply',
               'store', 'kitchen_store', 'laundry'):
        site.furniture.append(dict(kind='shelf', x=c[0], y=c[1], z=z, yaw=math.atan2(c[1], c[0]), level=f))


def _furnish_wing_room(site, room, fr, u0, u1, side, half, f):
    z = floor_z(f)
    k = room.kind
    um = (u0 + u1) / 2
    v_ext = side * (half - WALL_EXT / 2)
    if k in ('care', 'apartment', 'lab_apartment'):
        # bed with its head at the partition wall far from the door, wardrobe near the door
        bed_u = u1 - 1.25
        bed_v = side * (CORR_HALF + 2.6)
        bx, by = fr.to_world(bed_u, bed_v)
        site.furniture.append(dict(kind='care_bed' if k == 'care' else 'bed', x=bx, y=by, z=z,
                                   yaw=fr.angle + side * math.pi / 2, level=f, room=room.id))
        site.places.append(dict(id=room.id + ':BED', kind='bed', floor=f, x=bx, y=by, yaw=fr.angle + side * math.pi / 2,
                                zone=room.zone, room=room.id))
        cx, cy = fr.to_world(u0 + 1.0, side * (half - 1.3))
        site.furniture.append(dict(kind='armchair', x=cx, y=cy, z=z, yaw=fr.angle + (math.pi if side > 0 else 0) * 0,
                                   level=f, room=room.id))
        site.places.append(dict(id=room.id + ':CHAIR', kind='chair', floor=f, x=cx, y=cy, yaw=fr.angle, zone=room.zone,
                                room=room.id))
        wx, wy = fr.to_world(u0 + 0.45, side * (CORR_HALF + 1.6))
        site.furniture.append(dict(kind='wardrobe', x=wx, y=wy, z=z, yaw=fr.angle, level=f, room=room.id))
        tx, ty = fr.to_world(um, side * (half - 1.0))
        site.furniture.append(dict(kind='side_table', x=tx, y=ty, z=z, yaw=fr.angle, level=f, room=room.id))
    elif k == 'wing_supply':
        sx, sy = fr.to_world(um, side * (half - 0.8))
        site.furniture.append(dict(kind='shelf', x=sx, y=sy, z=z, yaw=fr.angle, level=f, room=room.id))
    elif k in ('daycare', 'kiga', 'seminar'):
        tx, ty = fr.to_world(um, side * (CORR_HALF + 2.6))
        site.furniture.append(dict(kind='group_table', x=tx, y=ty, z=z, yaw=fr.angle, level=f, room=room.id))
        for j, du in enumerate((-0.9, 0.9)):
            for sv in (-1, 1):
                p = fr.to_world(um + du, side * (CORR_HALF + 2.6) + sv * 0.9)
                site.places.append(dict(id='%s:SEAT%d%d' % (room.id, j, int(sv > 0)), kind='chair', floor=f, x=p[0],
                                        y=p[1], yaw=geom.heading(p, (tx, ty)), zone=room.zone, room=room.id))


def _furnish_common_room(site, room, fr, u_cr, uc, half, f, use):
    z = floor_z(f)
    # kitchenette along the right wall, dining table in the middle, sofa near the tip
    kx, ky = fr.to_world(u_cr + 2.6, -half + 0.75)
    site.furniture.append(dict(kind='kitchenette', x=kx, y=ky, z=z, yaw=fr.angle, level=f, room=room.id,
                               length=3.2))
    tx, ty = fr.to_world(uc - 0.4, 0.8)
    site.furniture.append(dict(kind='dining_table', x=tx, y=ty, z=z, yaw=fr.angle, level=f, room=room.id))
    for j, du in enumerate((-0.9, 0.0, 0.9)):
        for sv in (-1, 1):
            p = fr.to_world(uc - 0.4 + du, 0.8 + sv * 0.85)
            site.places.append(dict(id='%s:SEAT%d%d' % (room.id, j, int(sv > 0)), kind='chair', floor=f, x=p[0], y=p[1],
                                    yaw=geom.heading(p, (tx, ty)), zone=room.zone, room=room.id))
    sx, sy = fr.to_world(uc + half - 1.8, 0.0)
    site.furniture.append(dict(kind='sofa', x=sx, y=sy, z=z, yaw=fr.angle + math.pi, level=f, room=room.id))
    pp = fr.to_world(uc + 1.0, -half + 1.3)
    site.furniture.append(dict(kind='plant', x=pp[0], y=pp[1], z=z, yaw=0.0, level=f, room=room.id))
    if use == 'livinglab':
        tvx, tvy = fr.to_world(uc + 1.5, half - 1.0)
        site.furniture.append(dict(kind='tv', x=tvx, y=tvy, z=z, yaw=fr.angle - math.pi / 2, level=f, room=room.id))


# -------------------------------------------------------------------------------------- outdoor
# Site plan (approximate, after the architects' rendering): the building in the north part, the
# public park with the pond, the sensory garden and the animal pasture in the south, Hauptstrasse
# along the south-east, Bluetenstrasse along the west, pine forest north and east.
HAUPTSTRASSE = [(-120.0, -168.0), (175.0, -18.0)]
BLUETENSTRASSE = [(-82.0, -150.0), (-82.0, 120.0)]


def _road_y_at(x):
    (x0, y0), (x1, y1) = HAUPTSTRASSE
    return y0 + (x - x0) * (y1 - y0) / (x1 - x0)


def _build_outdoor(site):
    nav = site.nav
    out = site.outdoor
    out['ground'] = dict(xmin=-200.0, xmax=200.0, ymin=-200.0, ymax=170.0)
    out['roads'] = [dict(name='Hauptstrasse', pts=HAUPTSTRASSE, width=8.0),
                    dict(name='Bluetenstrasse', pts=BLUETENSTRASSE, width=6.5)]
    # site boundary (fence) of the ALIA-Areal
    out['site'] = [(-74.0, -132.0), (-74.0, 78.0), (70.0, 78.0), (96.0, 40.0), (118.0, -41.0)]
    # pond
    out['pond'] = dict(cx=-32.0, cy=-70.0, rx=13.0, ry=7.5, angle=deg(-15))
    # animal pasture (Tierweide) with a shelter
    out['pasture'] = [(-66.0, -88.0), (-24.0, -91.0), (-16.0, -108.0), (-62.0, -111.0)]
    out['shelter'] = dict(x=-55.0, y=-104.0, yaw=deg(5))
    # sensory garden between W5 (180) and W6 (225), playground in front of W7 (kiga)
    out['sensory_garden'] = dict(cx=-46.0, cy=-30.0, r=10.0)
    out['playground'] = dict(cx=12.0, cy=-58.0, r=9.0)
    # parking and parcel station next to Hauptstrasse
    out['parking'] = dict(cx=40.0, cy=-74.0, w=34.0, h=16.0, angle=math.atan2(HAUPTSTRASSE[1][1] - HAUPTSTRASSE[0][1],
                                                                            HAUPTSTRASSE[1][0] - HAUPTSTRASSE[0][0]))
    px = -8.0
    py = _road_y_at(px) + 9.0
    out['parcel_station'] = dict(x=px, y=py, yaw=out['parking']['angle'] + math.pi / 2)
    # the rover's stand beside the lockers' ENE end (station frame: u away from the road, v along it; the lockers
    # span v +-1.5): the entrance path runs straight in from OUT:P3. A stand in front of the lockers put them
    # across the path, and the route ended in a U-turn between the roof posts.
    stand = Frame(out['parcel_station']['yaw'], (px, py)).to_world(-1.1, -2.6)
    out['bus_stop'] = dict(x=-30.0, y=_road_y_at(-30.0) + 6.0, yaw=out['parking']['angle'])
    out['supermarket'] = dict(x=60.0, y=_road_y_at(60.0) - 34.0, yaw=out['parking']['angle'], w=42.0, d=26.0)
    out['weather_station'] = dict(x=40.0, y=-46.0)
    out['assembly_point'] = dict(x=-6.0, y=-82.0)
    # footpaths (polylines) for people and the outdoor robot
    ent = nav.nodes['F0:ENTRANCE:OUT']
    paths = {
        'entrance': [(ent['x'], ent['y']), (-16.0, -40.0), (-12.0, -56.0), (-8.0, -70.0), stand],
        'park_loop': [(-12.0, -56.0), (-26.0, -57.0), (-48.0, -58.0), (-56.0, -70.0), (-48.0, -82.0),
                      (-26.0, -84.0), (-12.0, -80.0), (-8.0, -70.0)],
        'garden': [(-26.0, -57.0), (-40.0, -44.0), (-46.0, -30.0), (-55.0, -14.0)],
        'playground': [(-12.0, -56.0), (2.0, -56.0), (12.0, -58.0)],
        'pasture': [(-48.0, -82.0), (-45.0, -86.5)],
        'parking': [(-8.0, -70.0), (14.0, -74.0), (30.0, -70.0)],
        'east': [(30.0, -70.0), (44.0, -52.0), (56.0, -40.0)],
        # people from the bus stop walk along the Hauptstrasse pavement past the pasture's road-side corner (-16, -108)
        # and up this path to OUT:P3, between the lockers and the trees (life's walk graph links the bus stop to the
        # nearest outdoor path vertex: without this path that was a park-loop vertex across the pasture). It leaves
        # the pavement 4 m past the corner, 5.2 m off the road's centre line: its round end stops at the asphalt's
        # edge (4.0 + 1.2 m).
        'bus_stop': [(-12.0, _road_y_at(-12.0) + 5.2 / math.cos(out['parking']['angle'])), (-8.0, -70.0)],
    }
    out['paths'] = paths
    # nav for the outdoor robot along the entrance path, which ends at the parcel station
    prev = 'F0:ENTRANCE:OUT'
    for i, p in enumerate(paths['entrance'][1:-1]):
        nid = nav.node('OUT:P%d' % (i + 1), p[0], p[1], 0, 'outdoor', 'outdoor', lane=0.4)
        nav.edge(prev, nid, 'outdoor', lane=0.4, width=3.0)
        prev = nid
    pst = nav.node('OUT:PARCEL', stand[0], stand[1], 0, 'poi', 'outdoor', heading=out['parcel_station']['yaw'] + math.pi,
                   label='Parcel station')
    nav.edge(prev, pst, 'outdoor', lane=0.4, width=3.0)
    site.pois['parcel_station'] = pst
    # trees: individual deciduous trees around the park, pines along the north/east forest. They also keep off the
    # entrance path's former last leg (straight down x = px to the lockers' front, now lawn), and the bus-stop path,
    # laid out between them later (1.9 m from the nearest trunk), is left out: the rejection sampling then draws the
    # same trees, and the houses after them, as before.
    tree_paths = {k: v for k, v in paths.items() if k != 'bus_stop'}
    tree_paths['old_approach'] = [(-8.0, -70.0), (px, py - 3.0)]
    import random
    rnd = random.Random(7)
    trees = []
    for i in range(60):
        for _ in range(200):
            x = rnd.uniform(-72, 110)
            y = rnd.uniform(-130, 76)
            if math.hypot(x, y) < 58:  # keep clear of the building
                continue
            if _in_poly_margin((x, y), out['pasture'], 2.0) or _near_paths((x, y), tree_paths, 2.5):
                continue
            pond = out['pond']
            if ((x - pond['cx']) / (pond['rx'] + 3)) ** 2 + ((y - pond['cy']) / (pond['ry'] + 3)) ** 2 < 1:
                continue
            if y < _road_y_at(x) + 8:
                continue
            if 22 < x < 60 and -84 < y < -62:  # parking
                continue
            trees.append(dict(kind=rnd.choice(['oak', 'sassafras', 'oak', 'birch']), x=x, y=y, scale=rnd.uniform(0.8, 1.2)))
            break
    # trees between the wings (courtyards), keeping the main entrance and the goods yard clear
    for w in range(8):
        if abs((45 * w + 22.5) - ENTRANCE_ANGLE) < 1 or abs((45 * w + 22.5) - SERVICE_ANGLE) < 1:
            continue
        a = deg(45 * w + 22.5)
        for r in (34.0, 48.0):
            p = polar(r, a + rnd.uniform(-0.05, 0.05))
            if any(_in_wing(p) for _ in [0]):
                continue
            trees.append(dict(kind=rnd.choice(['sassafras', 'oak', 'birch']), x=p[0], y=p[1], scale=rnd.uniform(0.7, 1.0)))
    out['trees'] = trees
    out['forest'] = [
        dict(poly=[(-74.0, 84.0), (110.0, 84.0), (160.0, 20.0), (160.0, 150.0), (-74.0, 150.0)], density=0.012),
        dict(poly=[(122.0, -20.0), (190.0, 10.0), (190.0, 150.0), (162.0, 150.0), (162.0, 22.0)], density=0.012),
        dict(poly=[(100.0, -110.0), (190.0, -62.0), (190.0, -190.0), (100.0, -190.0)], density=0.008),
    ]
    # neighbourhood: simple white houses (massing models) west of Bluetenstrasse and south-east
    houses = []
    for i, y in enumerate(range(-140, 120, 21)):
        houses.append(dict(x=-100.0 + rnd.uniform(-2, 2), y=y + rnd.uniform(-2, 2), w=rnd.uniform(9, 12),
                           d=rnd.uniform(8, 10), h=rnd.uniform(5.5, 6.5), yaw=deg(rnd.choice([0, 90]) + rnd.uniform(-4, 4))))
        if i % 2 == 0:
            houses.append(dict(x=-124.0 + rnd.uniform(-2, 2), y=y + 8 + rnd.uniform(-2, 2), w=rnd.uniform(9, 11),
                               d=rnd.uniform(8, 9), h=rnd.uniform(5.5, 6.2), yaw=deg(rnd.uniform(-5, 5))))
    for (x, y) in ((96.0, 64.0), (112.0, 50.0), (84.0, 72.0)):
        houses.append(dict(x=x, y=y, w=12.0, d=9.0, h=6.5, yaw=deg(-25)))
    out['houses'] = houses
    # sheep start positions inside the pasture
    out['sheep'] = [dict(x=-40.0 + 7 * math.cos(k), y=-99.0 + 4 * math.sin(k * 1.7)) for k in range(6)]


def _in_poly_margin(p, poly, margin):
    if geom.point_in_polygon(p, poly):
        return True
    n = len(poly)
    return any(geom.project_on_segment(p, poly[i], poly[(i + 1) % n])[2] < margin for i in range(n))


def _near_paths(p, paths, margin):
    for pts in paths.values():
        for i in range(len(pts) - 1):
            if geom.project_on_segment(p, pts[i], pts[i + 1])[2] < margin:
                return True
    return False


def _in_wing(p):
    for w in WINGS:
        fr = wing_frame(w)
        u, v = fr.to_local(p)
        if abs(v) < w['width'] / 2 + 3 and 15 < u < HUB_APOTHEM + max(w['lengths'].values()) + 3:
            return True
    return math.hypot(*p) < OCT_R + 3


# ------------------------------------------------------------------------------------ finalise
def _link_rooms(site):
    """Rooms without a nav node get the closest corridor node; check graph connectivity."""
    nav = site.nav
    for r in site.rooms:
        if r.nav is None and r.kind != 'stairs':
            best = None
            for n in nav.nodes.values():
                if n['floor'] != r.floor:
                    continue
                d = geom.dist((n['x'], n['y']), r.centroid)
                if best is None or d < best[0]:
                    best = (d, n['id'])
            r.nav = best[1] if best else None


def to_json(site):
    """Everything the runtime needs, as plain data."""
    rooms = []
    for r in site.rooms:
        rooms.append(dict(id=r.id, floor=r.floor, zone=r.zone, kind=r.kind, name_en=r.name_en, name_de=r.name_de,
                          poly=[[round(x, 3), round(y, 3)] for x, y in r.poly], area=round(r.area, 2),
                          centroid=[round(c, 3) for c in r.centroid], nav=r.nav,
                          door=[round(c, 3) for c in r.door] if r.door else None,
                          window_dirs=[round(a, 4) for a in r.window_dirs], window_area=round(r.window_area, 2),
                          wing=r.extra.get('wing'), side=r.extra.get('side')))
    walls = []
    for w in site.walls:
        if w.kind in ('parapet',):
            continue
        walls.append(dict(a=[round(w.p0[0], 3), round(w.p0[1], 3)], b=[round(w.p1[0], 3), round(w.p1[1], 3)],
                          floor=w.floor, kind=w.kind, zone=w.zone, thick=round(w.thick, 3),
                          openings=[[round(o.t0, 3), round(o.t1, 3), o.kind] for o in w.openings]))
    return dict(
        name='ALIA Campus - Agil leben im Alter (Weiherhammer)',
        version=1,
        # the real ALIA-Areal, Weiherhammer (Upper Palatinate): drives the sun, the moon and live weather
        geo=dict(lat=49.639106, lon=12.048203, elevation=405.0, timezone='Europe/Berlin', north=[0, 1]),
        floor_height=FLOOR_H, slab=SLAB_T, floors=[dict(index=f, z=floor_z(f), name=FLOOR_NAMES[f]) for f in FLOORS],
        hub=dict(void_r=HUB_VOID_R, gallery_r=HUB_GALLERY_R, apothem=HUB_APOTHEM, ring_r=RING_NODE_R,
                 octagon=[[round(x, 3), round(y, 3)] for x, y in octagon()]),
        wings=[dict(site.wing_info[w['id']], footprints={str(f): [[round(x, 3), round(y, 3)] for x, y in
                                                                  site.footprints[(w['id'], f)]]
                                                         for f in wing_floors(w)}) for w in WINGS],
        rooms=rooms,
        corridors=[dict(floor=c['floor'], zone=c['zone'], poly=[[round(x, 3), round(y, 3)] for x, y in c['poly']])
                   for c in site.corridors],
        walls=walls,
        nav=dict(nodes=list(site.nav.nodes.values()), edges=site.nav.edges),
        smart_doors=[{k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()} for d in site.smart_doors],
        elevators=[{k: (round(v, 4) if isinstance(v, float) else v) for k, v in e.items()} for e in site.elevators],
        docks=site.docks,
        stairs=site.stairs,
        places=site.places,
        pois=site.pois,
        outdoor={k: v for k, v in site.outdoor.items() if k not in ('trees', 'houses', 'forest')},
    )


if __name__ == '__main__':
    s = build()
    print('rooms', len(s.rooms), 'walls', len(s.walls), 'nav nodes', len(s.nav.nodes), 'edges', len(s.nav.edges),
          'doors', len(s.smart_doors), 'places', len(s.places), 'furniture', len(s.furniture))
