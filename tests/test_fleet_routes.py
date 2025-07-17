"""Fleet manager route building and the schedule (no Webots: the Supervisor is not created)."""

import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))
sys.path.insert(0, os.path.join(ROOT, 'controllers', 'fleet_manager'))

# fleet_manager imports Webots' controller module: give it a stub
sys.modules.setdefault('controller', types.SimpleNamespace(Supervisor=object))

import fleet_manager as fm  # noqa: E402
from aliatwin import campus  # noqa: E402
from tasks import Schedule  # noqa: E402


class FakeFleet(fm.Fleet):
    def __init__(self):  # no Webots
        self.c = campus.load()
        self.nav = self.c.nav
        self.power_ok = True
        self.alarm = None
        self.lifts = {eid: fm.Lift(eid) for eid in self.c.elevators}
        self.bots = {}
        self.park_spots = {}
        self.fire_edges = {e for edges in self.c.door_edges().values() for e in edges}
        self.t = 0.0


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.f = FakeFleet()

    def bot_at(self, node):
        n = self.f.nav.nodes[node]
        b = fm.Bot('ALIA-T', 'F0:DOCK1')
        b.status = dict(x=n['x'], y=n['y'], floor=n['floor'], soc=0.9)
        return b

    def test_dock_to_upper_floor_kitchen(self):
        b = self.bot_at('F0:DOCK1')
        goal = self.f.c.rooms['W5-2-WK']['nav']
        route = self.f.plan_route(b, goal)
        kinds = [r[0] for r in route]
        self.assertEqual(kinds, ['drive', 'ride', 'drive'], route)
        first, ride, last = route
        self.assertEqual(self.f.nav.nodes[first[1][-1]]['kind'], 'ring')       # waits on the ring
        self.assertTrue(last[1][0].endswith(':L'))                             # resumes at the landing
        self.assertEqual(last[1][-1], goal)
        self.assertEqual(ride[2], 0)
        self.assertEqual(ride[3], 2)

    def test_same_floor_no_ride(self):
        b = self.bot_at('F0:DOCK2')
        route = self.f.plan_route(b, self.f.c.pois['kitchen'])
        self.assertEqual([r[0] for r in route], ['drive'])

    def test_every_common_room_from_kitchen(self):
        b = self.bot_at(self.f.c.pois['kitchen'])
        for r in self.f.c.rooms_of_kind('common'):
            route = self.f.plan_route(b, r['nav'])
            self.assertTrue(route, r['id'])
            rides = [x for x in route if x[0] == 'ride']
            self.assertEqual(len(rides), 1 if r['floor'] > 0 else 0, (r['id'], route))

    def test_one_way_kitchen_and_robot_hub(self):
        ow = self.f.c.pois['one_way']
        # dock -> kitchen: leave the hub through its exit door, enter the kitchen through its entry door
        b = self.bot_at('F0:DOCK3')
        nodes = [n for leg in self.f.plan_route(b, self.f.c.pois['kitchen']) if leg[0] == 'drive' for n in leg[1]]
        self.assertIn(ow['robot_hub']['exit'], nodes)
        self.assertNotIn(ow['robot_hub']['entry'], nodes)
        self.assertIn(ow['kitchen']['entry'], nodes)
        self.assertNotIn(ow['kitchen']['exit'], nodes)
        # kitchen -> a wing: leave through the kitchen's exit door
        b = self.bot_at(self.f.c.pois['kitchen'])
        nodes = [n for leg in self.f.plan_route(b, self.f.c.rooms['W3-0-WK']['nav']) if leg[0] == 'drive' for n in leg[1]]
        self.assertIn(ow['kitchen']['exit'], nodes)
        self.assertNotIn(ow['kitchen']['entry'], nodes)

    def test_replan_inside_a_cabin(self):
        lift = self.f.lifts['E1']
        # standing in E1 on floor 1, new goal on floor 1: leave the cabin first, keep the claim until out
        b = self.bot_at('F1:E1:CAB')
        lift.owner = b.name
        self.assertTrue(self.f.start_route(b, self.f.c.rooms['W2-1-WK']['nav'], 0.0))
        self.assertEqual(b.route[0], ('exit', 'E1', 1))
        self.assertEqual(b.route[1][0], 'drive')
        self.assertEqual(b.route[1][1][0], 'F1:E1:L')
        self.assertEqual(lift.owner, b.name)
        # new goal on the ground floor: no exit, the route rides on from the cabin
        self.assertTrue(self.f.start_route(b, self.f.c.pois['kitchen'], 0.0))
        self.assertNotEqual(b.route[0][0], 'exit')

    def test_replan_releases_a_stale_elevator_claim(self):
        b = self.bot_at('F0:R04')
        self.f.lifts['E1'].owner = b.name
        self.f.lifts['E2'].queue = [b.name, 'ALIA-X']
        self.assertTrue(self.f.start_route(b, self.f.c.pois['kitchen'], 0.0))
        self.assertIsNone(self.f.lifts['E1'].owner)
        self.assertEqual(self.f.lifts['E2'].queue, ['ALIA-X'])

    def test_emergency_kit_for_falls_in_rooms_and_corridors(self):
        added = []
        self.f.add = added.append
        self.f.clock = '10:00'
        self.f.sched = Schedule(self.f.c)
        self.f.command(dict(t='cmd', to='fleet', cmd='kit', room='W5-1-03'), 100.0)
        self.assertEqual(added[-1].dest_node, self.f.c.rooms['W5-1-03']['nav'])
        self.assertEqual(added[-1].priority, 0)
        # a fall in a corridor has no room: the kit goes to the graph node nearest to the person
        n = self.f.nav.nodes['F1:R10']
        self.f.command(dict(t='cmd', to='fleet', cmd='kit', room=None, x=n['x'] + 0.2, y=n['y'], floor=1), 101.0)
        self.assertEqual(added[-1].dest_node, 'F1:R10')
        self.assertIn('Marktplatz', added[-1].label)
        self.assertEqual(self.f.nav.nodes[added[-1].origin_node]['floor'], 1)

    def test_power_cut_uses_e1_only(self):
        self.f.power_ok = False
        b = self.bot_at('F0:DOCK6')
        route = self.f.plan_route(b, self.f.c.rooms['W2-2-WK']['nav'])
        rides = [x for x in route if x[0] == 'ride']
        self.assertTrue(all(x[1] == 'E1' for x in rides))


class ScheduleTest(unittest.TestCase):
    def test_lunch_creates_one_task_per_shared_kitchen(self):
        c = campus.load()
        s = Schedule(c)
        s.update(11.0, '2026-06-21', 0.0, '11:00', 30)
        tasks = s.update(11.8, '2026-06-21', 10.0, '11:48', 30)
        meals = [t for t in tasks if t.kind == 'meal']
        self.assertEqual(len(meals), len(c.rooms_of_kind('common')))
        self.assertTrue(all(t.origin_node == c.pois['kitchen'] for t in meals))


if __name__ == '__main__':
    unittest.main()
