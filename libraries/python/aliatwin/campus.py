"""The campus model at runtime: rooms, floors, places, docks, elevators and the navigation graph.

Loaded from ``data/campus.json`` (written by ``generator/build_world.py``).
"""

import json
import math

from . import CAMPUS_JSON, geom
from .navgraph import NavGraph


class Campus:
    def __init__(self, data):
        self.data = data
        self.floor_height = data['floor_height']
        self.floors = [f['index'] for f in data['floors']]
        self.rooms = {r['id']: r for r in data['rooms']}
        self.rooms_by_floor = {}
        for r in data['rooms']:
            self.rooms_by_floor.setdefault(r['floor'], []).append(r)
            r['_bbox'] = geom.bbox([tuple(p) for p in r['poly']])
            r['_poly'] = [tuple(p) for p in r['poly']]
        self.corridors = data.get('corridors', [])
        self.nav = NavGraph(data['nav']['nodes'], data['nav']['edges'])
        self.elevators = {e['id']: e for e in data['elevators']}
        self.docks = {d['id']: d for d in data['docks']}
        self.smart_doors = {d['id']: d for d in data['smart_doors']}
        self.places = data.get('places', [])
        self.pois = data.get('pois', {})
        self.wings = {w['id']: w for w in data['wings']}
        self.robots = data.get('robots', [])
        self.humans = data.get('humans', [])
        self.geo = data['geo']
        self.outdoor = data.get('outdoor', {})
        self.levels = data.get('levels', {})

    # ------------------------------------------------------------------ queries
    def floor_of_z(self, z):
        f = int(math.floor((z + 0.8) / self.floor_height))
        return max(min(self.floors), min(max(self.floors), f))

    def room_at(self, x, y, floor):
        for r in self.rooms_by_floor.get(floor, []):
            x0, y0, x1, y1 = r['_bbox']
            if x0 <= x <= x1 and y0 <= y <= y1 and geom.point_in_polygon((x, y), r['_poly']):
                return r
        return None

    def zone_at(self, x, y, floor):
        """'hub', 'W1'..'W8', 'outdoor' or None."""
        r = self.room_at(x, y, floor)
        if r:
            return r['zone']
        for c in self.corridors:
            if c['floor'] == floor and geom.point_in_polygon((x, y), [tuple(p) for p in c['poly']]):
                return c['zone']
        if math.hypot(x, y) < self.data['hub']['apothem'] + 1.5:
            return 'hub'
        return 'outdoor' if floor == 0 else None

    def rooms_of_kind(self, *kinds, floor=None):
        return [r for r in self.data['rooms'] if r['kind'] in kinds and (floor is None or r['floor'] == floor)]

    def door_edges(self, fire_only=True):
        """{door id: [(a, b), ...]}: the navigation edges that pass through a smart door's opening (the panels
        slide along the door's local x axis, ``angle`` about z). The fire doors lock in a fire alarm
        (twin_core/doors.py), so routes must not use these edges then."""
        out = {}
        for d in self.data['smart_doors']:
            if fire_only and not d.get('fire_door'):
                continue
            ux, uy, hw = math.cos(d['angle']), math.sin(d['angle']), d['width'] / 2.0
            p0, p1 = (d['x'] - ux * hw, d['y'] - uy * hw), (d['x'] + ux * hw, d['y'] + uy * hw)
            for e in self.nav.edges:
                a, b = self.nav.nodes[e['a']], self.nav.nodes[e['b']]
                if a['floor'] == d['floor'] == b['floor'] and \
                        geom.segment_distance((a['x'], a['y']), (b['x'], b['y']), p0, p1) < 0.05:
                    out.setdefault(d['id'], []).append((e['a'], e['b']))
        return out

    def node(self, nid):
        return self.nav.nodes[nid]


_CACHE = {}


def load(path=None):
    path = path or CAMPUS_JSON
    if path not in _CACHE:
        with open(path, encoding='utf-8') as fh:
            _CACHE[path] = Campus(json.load(fh))
    return _CACHE[path]
