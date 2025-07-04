"""Unit tests for the shared library and the generated campus model (no Webots needed).

    python -m unittest discover -s tests -v
"""

import datetime as dt
import math
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))

from aliatwin import campus, clock, geom, solar, weather  # noqa: E402

LAT, LON = 49.6333, 12.0667


class CampusGraphTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = campus.load()
        cls.g = cls.c.nav

    def test_single_component(self):
        comps = self.g.components()
        self.assertEqual(len(comps), 1, 'nav graph splits into %d parts: %s' % (len(comps), [c[:3] for c in comps[1:]]))

    def test_every_room_reachable_from_every_dock(self):
        unreachable = []
        for dock in self.c.docks.values():
            for r in self.c.rooms.values():
                if r['kind'] == 'stairs' or not r['nav']:
                    continue
                path, cost = self.g.plan(dock['node'], r['nav'], allow_outdoor=True)
                if path is None:
                    unreachable.append((dock['id'], r['id']))
            break
        self.assertEqual(unreachable, [])

    def test_upper_floor_route_uses_one_elevator_ride(self):
        dock = self.c.docks['DOCK1']['node']
        target = self.c.rooms['W5-2-WK']['nav']
        path, cost = self.g.plan(dock, target)
        self.assertIsNotNone(path)
        legs = self.g.legs(path)
        rides = [l for l in legs if l[0] == 'ride']
        self.assertEqual(len(rides), 1, legs)
        self.assertEqual(rides[0][2], 0)
        self.assertEqual(rides[0][3], 2)
        self.assertEqual(legs[0][0], 'drive')
        self.assertEqual(legs[-1][0], 'drive')
        self.assertEqual(legs[-1][1][-1], target)

    def test_kitchen_to_every_common_room(self):
        k = self.c.pois['kitchen']
        for r in self.c.rooms_of_kind('common'):
            path, _ = self.g.plan(k, r['nav'])
            self.assertIsNotNone(path, r['id'])

    def test_room_lookup(self):
        r = self.c.rooms['W3-1-02']
        cx, cy = r['centroid']
        self.assertEqual(self.c.room_at(cx, cy, 1)['id'], 'W3-1-02')
        self.assertIsNone(self.c.room_at(0.0, 0.0, 1))  # atrium void

    def test_nav_edges_keep_clear_of_walls(self):
        """Robots (radius 0.3 m) following corridor/ring edges with their lane offset must not touch walls."""
        walls = [w for w in self.c.data['walls'] if w['kind'] in ('ext', 'int', 'glass', 'rail')]
        problems = []
        for e in self.c.data['nav']['edges']:
            if e['kind'] not in ('corridor', 'ring'):
                continue
            a, b = self.g.nodes[e['a']], self.g.nodes[e['b']]
            if a['floor'] != b['floor']:
                continue
            pa, pb = (a['x'], a['y']), (b['x'], b['y'])
            d = geom.normalize(geom.sub(pb, pa))
            right = (d[1], -d[0])
            for lane in (e['lane'], -e['lane']):
                qa = geom.add(pa, geom.mul(right, lane))
                qb = geom.add(pb, geom.mul(right, lane))
                for w in walls:
                    if w['floor'] != a['floor']:
                        continue
                    # skip wall stretches that are door openings
                    wa, wb = tuple(w['a']), tuple(w['b'])
                    dist = geom.segment_distance(qa, qb, wa, wb)
                    if dist < 0.3 + w['thick'] / 2 - 0.02:
                        L = geom.dist(wa, wb)
                        t, cpt, _ = geom.project_on_segment(geom.lerp(qa, qb, 0.5), wa, wb)
                        in_opening = any(o[0] - 0.05 <= t * L <= o[1] + 0.05 for o in w['openings'])
                        if not in_opening:
                            problems.append((e['a'], e['b'], round(dist, 2), w['kind']))
        self.assertEqual(problems[:20], [])


class SolarClockTest(unittest.TestCase):
    def test_berlin_dst(self):
        self.assertEqual(clock.berlin_offset_hours(dt.datetime(2026, 1, 10, 12)), 1)
        self.assertEqual(clock.berlin_offset_hours(dt.datetime(2026, 7, 10, 12)), 2)
        # 2026: summer time from Sunday 29 March to Sunday 25 October
        self.assertEqual(clock.berlin_offset_hours(dt.datetime(2026, 3, 29, 0, 59)), 1)
        self.assertEqual(clock.berlin_offset_hours(dt.datetime(2026, 3, 29, 1, 0)), 2)
        self.assertEqual(clock.berlin_offset_hours(dt.datetime(2026, 10, 25, 0, 59)), 2)
        self.assertEqual(clock.berlin_offset_hours(dt.datetime(2026, 10, 25, 1, 0)), 1)
        self.assertEqual(clock.local_to_utc(dt.datetime(2026, 6, 21, 14, 0)), dt.datetime(2026, 6, 21, 12, 0))

    def test_sun_times_midsummer(self):
        rise, noon, sset = solar.sun_times(dt.date(2026, 6, 21), LAT, LON)
        # Weiherhammer: sunrise about 03:08 UTC (05:08 CEST), sunset about 19:20 UTC (21:20 CEST)
        self.assertAlmostEqual(rise.hour * 60 + rise.minute, 3 * 60 + 8, delta=6)
        self.assertAlmostEqual(sset.hour * 60 + sset.minute, 19 * 60 + 20, delta=6)
        self.assertAlmostEqual(noon.hour * 60 + noon.minute, 11 * 60 + 14, delta=4)

    def test_sun_elevation_noon(self):
        p = solar.sun_position(dt.datetime(2026, 6, 21, 11, 14), LAT, LON)
        self.assertAlmostEqual(p['elevation'], 90 - LAT + 23.44, delta=0.6)
        self.assertAlmostEqual(p['azimuth'], 180.0, delta=3.0)
        p = solar.sun_position(dt.datetime(2026, 12, 21, 11, 10), LAT, LON)
        self.assertAlmostEqual(p['elevation'], 90 - LAT - 23.44, delta=0.6)

    def test_campus_clock_scale(self):
        c = clock.CampusClock(dt.datetime(2026, 6, 21, 6, 30), scale=60)
        self.assertEqual(c.now(60.0), dt.datetime(2026, 6, 21, 7, 30))
        c.set_scale(1, 60.0)
        self.assertEqual(c.now(120.0), dt.datetime(2026, 6, 21, 7, 31))


class WeatherTest(unittest.TestCase):
    def test_story_day_runs(self):
        w = weather.WeatherEngine(LAT, LON, mode='story')
        t = dt.datetime(2026, 6, 21, 0, 0)
        seen = set()
        for k in range(24 * 12):
            loc = t + dt.timedelta(minutes=5 * k)
            snap = w.update(loc, clock.local_to_utc(loc), 300)
            seen.add(snap['condition'])
            self.assertGreaterEqual(snap['cloud'], 0)
        self.assertIn('thunderstorm', seen)
        self.assertIn('fog', seen)

    def test_snow_when_cold(self):
        w = weather.WeatherEngine(LAT, LON, mode='manual')
        w.set_mode('manual', 'rain')
        loc = dt.datetime(2026, 1, 15, 7, 0)
        for _ in range(30):
            snap = w.update(loc, clock.local_to_utc(loc), 120)
        # seasonal temperature at 7:00 in January is below zero -> snow
        self.assertEqual(snap['condition'], 'snow')


if __name__ == '__main__':
    unittest.main()
