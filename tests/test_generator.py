"""World generator helpers (spatial mesh chunks, collision clusters) and the site layout: the robots' routes keep
clear of the furniture and of the landscape props, and the people walk from the bus stop on the footpaths (the site
is built in memory, no files are written)."""

import math
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'generator'))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))

import build_world as bw  # noqa: E402
import site_model as sm  # noqa: E402
import aliabot_core as core  # noqa: E402
from aliatwin import geom  # noqa: E402
from aliatwin.navgraph import NavGraph  # noqa: E402
from arch import Baker  # noqa: E402
from landscape import Landscape, path_width  # noqa: E402
from mesh import Mesh  # noqa: E402

R = core.ROBOT_RADIUS          # AliaBot; the parcel rover ALIA-R1 is one too (--outdoor)
BAND = (0.06, 1.15)            # robot body above its floor (the lidar scans at 0.20 m)


class MeshSplitTest(unittest.TestCase):
    def test_split_keeps_every_face_and_its_vertices(self):
        m = Mesh('t')
        for k in range(8):
            a = math.radians(45 * k)
            m.box((30 * math.cos(a), 30 * math.sin(a), 1.0), (2.0, 2.0, 2.0))
        parts = m.split(bw.wing_sector)
        self.assertEqual(sorted(parts), ['s%d' % k for k in range(8)])
        self.assertEqual(sum(len(p) for p in parts.values()), len(m))
        for p in parts.values():
            # faces are copied with their own vertices: every index is valid
            self.assertTrue(all(vi < len(p.v) and ti < len(p.vt) and ni < len(p.vn) for f in p.f for vi, ti, ni in f))

    def test_wing_sectors_are_centred_on_the_wing_axes(self):
        self.assertEqual(bw.wing_sector(30.0, 0.0), 's0')                       # W1 at 0 deg
        self.assertEqual(bw.wing_sector(30.0, 30.0 * math.tan(math.radians(22.0))), 's0')
        self.assertEqual(bw.wing_sector(0.0, 30.0), 's2')                       # W3 at 90 deg
        self.assertEqual(bw.wing_sector(-30.0, -0.1), 's4')                     # W5 at 180 deg
        self.assertEqual(bw.wing_sector(20.0, -20.0), 's7')                     # W8 at 315 deg

    def test_sector_boundaries_never_make_a_ninth_sector(self):
        # a face centroid of the real bake: atan2 gives -22.500000000000025 deg and (-2.5e-14) % 360.0 == 360.0
        self.assertEqual(bw.wing_sector(18.999999999999993, -7.8700576850888115), 's0')
        names = {'s%d' % k for k in range(8)}
        for k in range(8):
            a = math.radians(45 * k - 22.5)
            for r in range(5, 60):
                self.assertIn(bw.wing_sector(r * math.cos(a), r * math.sin(a)), names)


class ColliderSplitTest(unittest.TestCase):
    def test_clusters_respect_the_limit_and_keep_all_boxes(self):
        boxes = [(x * 1.5, y * 1.5, 1.0, 1.0, 0.2, 2.0, 0.0) for x in range(30) for y in range(14)]
        clusters = bw._split_boxes(boxes, limit=24)
        self.assertTrue(all(0 < len(c) <= 24 for c in clusters))
        self.assertEqual(sorted(b for c in clusters for b in c), sorted(boxes))

    def test_clusters_are_compact(self):
        boxes = [(x * 1.0, 0.0, 1.0, 1.0, 0.2, 2.0, 0.0) for x in range(96)]   # a 96 m corridor wall
        for c in bw._split_boxes(boxes, limit=24):
            xs = [b[0] for b in c]
            self.assertLessEqual(max(xs) - min(xs), 24.0)


# ------------------------------------------------------------------------------ site layout
def _dist(a, b, poly):
    """Distance from the segment a-b (a point when a == b) to an outline; 0 inside a polygon."""
    if len(poly) > 2 and (geom.point_in_polygon(a, poly) or geom.point_in_polygon(b, poly)):
        return 0.0
    return min(geom.segment_distance(a, b, poly[i], poly[(i + 1) % len(poly)]) for i in range(len(poly)))


class Obstacles:
    """XY outlines (faces cutting the robot's height band, PROTO footprints) on a 4 m grid."""

    def __init__(self):
        self.cells = {}

    def add(self, poly, label):
        xs, ys = [p[0] for p in poly], [p[1] for p in poly]
        item = (poly, label)
        for cx in range(int(min(xs) // 4), int(max(xs) // 4) + 1):
            for cy in range(int(min(ys) // 4), int(max(ys) // 4) + 1):
                self.cells.setdefault((cx, cy), []).append(item)

    def add_mesh(self, mesh, label, z0=0.0):
        for face in mesh.f:
            pts = [mesh.v[vi] for vi, _, _ in face]
            if max(p[2] for p in pts) - z0 > BAND[0] and min(p[2] for p in pts) - z0 < BAND[1]:
                self.add([(p[0], p[1]) for p in pts], label)

    def clearance(self, a, b, reach):
        """(distance, label) of the nearest outline within reach of the segment a-b."""
        seen, best = set(), (reach, None)
        for cx in range(int((min(a[0], b[0]) - reach) // 4), int((max(a[0], b[0]) + reach) // 4) + 1):
            for cy in range(int((min(a[1], b[1]) - reach) // 4), int((max(a[1], b[1]) + reach) // 4) + 1):
                for item in self.cells.get((cx, cy), ()):
                    if id(item) not in seen:
                        seen.add(id(item))
                        d = _dist(a, b, item[0])
                        if d < best[0]:
                            best = (d, item[1])
        return best


def bench_footprint(place):
    """Bench PROTO boundingObject (seat and backrest: x -0.285..0.465, y +-1.115 in the bench frame)."""
    fr = geom.Frame(place['yaw'] - math.pi / 2, (place['x'], place['y']))
    return [fr.to_world(u, v) for u, v in ((-0.285, -1.115), (0.465, -1.115), (0.465, 1.115), (-0.285, 1.115))]


def robot_plan(nav, nodes):
    """The path an AliaBot drives for a fleet goto over these nodes: fleet_manager.send_goto's lanes, then
    alia_bot.start_goto (the widest lane, the other lanes as offset anchors, 6 m corners)."""
    lanes = nav.lanes(nodes)
    lane = max(lanes)
    wps = [[nav.nodes[n]['x'], nav.nodes[n]['y']] + ([{'offset': ln}] if abs(ln - lane) > 1e-3 else [])
           for n, ln in zip(nodes, lanes)]
    return core.PathPlan(wps, lane_offset=lane, corner_radius=6.0, final_heading=nav.nodes[nodes[-1]].get('heading'))


class SiteLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.site = sm.build()
        cls.land = Landscape(cls.site).build()
        cls.data = sm.to_json(cls.site)
        cls.nav = NavGraph(cls.data['nav']['nodes'], cls.data['nav']['edges'])

    def rover_routes(self):
        station, recep = self.site.pois['parcel_station'], self.site.pois['reception']
        return [self.nav.plan(a, b, allow_outdoor=True)[0] for a, b in ((station, recep), (recep, station))]

    def test_nav_graph_is_connected_and_every_reference_exists(self):
        self.assertEqual(len(self.nav.components()), 1)
        refs = [d['node'] for d in self.data['docks']] + [r['nav'] for r in self.data['rooms'] if r['nav']]
        for v in self.data['pois'].values():
            if isinstance(v, dict):
                refs += [n for ow in v.values() for n in ow['nodes'] + [ow['entry'], ow['exit']]]
            else:
                refs += v if isinstance(v, list) else [v]
        self.assertEqual([n for n in refs if n not in self.nav.nodes], [])

    def test_rover_route_has_no_hairpin(self):
        for nodes in self.rover_routes():
            self.assertTrue(nodes, 'no route between the parcel station and the reception')
            pts = self.nav.polyline(nodes)
            for i in range(1, len(pts) - 1):
                u, v = geom.sub(pts[i], pts[i - 1]), geom.sub(pts[i + 1], pts[i])
                turn = abs(math.degrees(math.atan2(geom.cross(u, v), geom.dot(u, v))))
                self.assertLess(turn, 150.0, '%.0f deg turn at %s' % (turn, nodes[i]))

    def test_rover_routes_clear_the_station_and_the_landscape_props(self):
        """ALIA-R1's planned paths keep R + 0.25 m from the lockers, lamp posts, fences, benches and trees."""
        obs = Obstacles()
        for mat, mesh in self.land.meshes.items():
            obs.add_mesh(mesh, mat)
        for p in self.site.places:
            if p['id'].startswith('PARK-BENCH'):
                obs.add(bench_footprint(p), p['id'])
        for t in self.site.outdoor['trees']:
            obs.add([geom.add((t['x'], t['y']), geom.polar(0.4, k * math.pi / 4)) for k in range(8)], 'tree')
        for nodes in self.rover_routes():
            plan = robot_plan(self.nav, nodes)
            for j in range(0, len(plan.xs), 3):
                p = (plan.xs[j], plan.ys[j])
                d, what = obs.clearance(p, p, R + 0.25)
                self.assertGreaterEqual(d, R + 0.25, '%s -> %s passes %.2f m from %s at (%.2f, %.2f)'
                                        % (nodes[0], nodes[-1], d, what, p[0], p[1]))

    def test_nav_edges_keep_clear_of_the_furniture(self):
        """Desks, counters, beds ... are visual only: a robot whose lidar is gated off would drive through them."""
        baker = Baker(self.site)
        for fu in self.site.furniture:
            baker.furniture(fu)
        obs = {}
        for (level, mat), mesh in baker.meshes.items():
            obs.setdefault(level, Obstacles()).add_mesh(mesh, mat, sm.floor_z(level))
        bad = []
        for e in self.data['nav']['edges']:
            na, nb = self.nav.nodes[e['a']], self.nav.nodes[e['b']]
            if e['kind'] == 'elevator' or 'elevator_cabin' in (na['kind'], nb['kind']) or na['floor'] not in obs:
                continue
            need = e['lane'] + R + 0.15
            d, what = obs[na['floor']].clearance((na['x'], na['y']), (nb['x'], nb['y']), need)
            if d < need:
                bad.append('%s -> %s: %.2f m from %s' % (e['a'], e['b'], d, what))
        self.assertEqual(bad, [])

    def test_lamps_and_benches_keep_off_the_footpaths_and_the_robot_lanes(self):
        nav = self.site.nav
        lines = [((nav.nodes[e['a']]['x'], nav.nodes[e['a']]['y']), (nav.nodes[e['b']]['x'], nav.nodes[e['b']]['y']),
                  e['lane']) for e in nav.edges if nav.nodes[e['a']]['floor'] == 0 and nav.nodes[e['b']]['floor'] == 0]
        paths = self.site.outdoor['paths']
        for x, y, _ in self.land.lamps:
            # post 0.06 + robot + 0.25 m beyond the keep-right lane, and never on a footpath strip
            lane = min(geom.project_on_segment((x, y), a, b)[2] - ln for a, b, ln in lines)
            self.assertGreaterEqual(lane, 0.06 + R + 0.25, 'lamp at (%.2f, %.2f)' % (x, y))
            for name, pts in paths.items():
                strip = min(geom.project_on_segment((x, y), pts[i], pts[i + 1])[2] for i in range(len(pts) - 1))
                self.assertGreater(strip, path_width(name) / 2 + 0.2, 'lamp at (%.2f, %.2f) on path %s' % (x, y, name))
        benches = [p for p in self.site.places if p['id'].startswith('PARK-BENCH')]
        self.assertEqual(len(benches), 4)
        for p in benches:
            foot = bench_footprint(p)
            lane = min(_dist(a, b, foot) - ln for a, b, ln in lines)
            self.assertGreaterEqual(lane, R + 0.25, p['id'])
            for name, pts in paths.items():
                if name != 'park_loop':
                    strip = min(_dist(pts[i], pts[i + 1], foot) for i in range(len(pts) - 1))
                    self.assertGreater(strip, path_width(name) / 2, '%s on path %s' % (p['id'], name))

    def test_lamps_stand_clear_of_the_park_benches(self):
        """A post in front of a seat stands where the people sit down (life/places.py: 0.55 m in front of it)."""
        for p in self.site.places:
            if p['id'].startswith('PARK-BENCH'):
                for x, y, _ in self.land.lamps:
                    self.assertGreaterEqual(_dist((x, y), (x, y), bench_footprint(p)), 1.2,
                                            'lamp at (%.2f, %.2f) by %s' % (x, y, p['id']))

    def test_people_walk_from_the_bus_stop_along_the_pavement_to_a_path(self):
        """life/walkgraph.py links the bus stop to the nearest outdoor path vertex or outdoor nav node (the rover's
        stand is a poi): that walk keeps off the pasture and the lockers, and the paths lead on to the entrance
        without entering the pasture or passing over a tree."""
        o, nav = self.site.outdoor, self.site.nav

        def key(p):
            return (round(p[0], 1), round(p[1], 1))

        robots = {key((n['x'], n['y'])) for n in nav.nodes.values() if n['kind'] != 'outdoor'}
        anchors = [p for pts in o['paths'].values() for p in pts if key(p) not in robots]
        anchors += [(n['x'], n['y']) for n in nav.nodes.values() if n['floor'] == 0 and n['kind'] == 'outdoor']
        bs = (o['bus_stop']['x'], o['bus_stop']['y'])
        near = min(anchors, key=lambda p: geom.dist(p, bs))
        self.assertGreaterEqual(_dist(bs, near, o['pasture']), 0.9,
                                'the walk to (%.1f, %.1f) crosses the pasture' % near)
        ps = o['parcel_station']
        self.assertGreater(geom.dist(near, (ps['x'], ps['y'])), 3.0, 'the walk ends at the lockers')
        links = {}
        for pts in o['paths'].values():
            for a, b in zip(pts, pts[1:]):
                links.setdefault(key(a), set()).add(key(b))
                links.setdefault(key(b), set()).add(key(a))
        seen, todo = {key(near)}, [key(near)]
        while todo:
            for m in links.get(todo.pop(), ()) - seen:
                seen.add(m)
                todo.append(m)
        self.assertIn(key(o['paths']['entrance'][0]), seen, 'no path from the bus stop to the entrance')
        fr = geom.Frame(ps['yaw'], (ps['x'], ps['y']))
        lockers = [fr.to_world(u, v) for u, v in ((-0.35, -1.5), (0.35, -1.5), (0.35, 1.5), (-0.35, 1.5))]
        for name, pts in o['paths'].items():
            for a, b in zip(pts, pts[1:]):
                self.assertGreater(_dist(a, b, o['pasture']), 1.0, 'path %s enters the pasture' % name)
                if name != 'entrance':          # the entrance path ends at the rover's stand beside the lockers
                    self.assertGreater(_dist(a, b, lockers), path_width(name) / 2 + 0.5,
                                       'path %s at the lockers' % name)
                for t in o['trees']:
                    self.assertGreater(geom.project_on_segment((t['x'], t['y']), a, b)[2], path_width(name) / 2 + 0.5,
                                       'tree at (%.1f, %.1f) on path %s' % (t['x'], t['y'], name))


if __name__ == '__main__':
    unittest.main()
