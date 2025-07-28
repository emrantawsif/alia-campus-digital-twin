"""Fire doors in an alarm: shut for the robots, pushed open by evacuees, logged once per door and alarm."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'controllers', 'twin_core'))

import doors  # noqa: E402


class FakeField:
    def __init__(self, v):
        self.v = list(v)

    def getSFVec3f(self):
        return list(self.v)

    def setSFVec3f(self, v):
        self.v = list(v)


class FakeNode:
    def __init__(self):
        self.tr = FakeField([0.0, 0.0, 1.0])

    def getField(self, name):
        return self.tr


class FakeSup:
    def getFromDef(self, name):
        return None if name.endswith('_LED') else FakeNode()


class FakeCampus:
    data = {'smart_doors': [dict(id='W1-0', x=10.0, y=0.0, z=0.0, width=1.8, floor=0, fire_door=True),
                            dict(id='MAIN', x=-8.0, y=-20.0, z=0.0, width=2.4, floor=0, fire_door=False)]}


def run(ds, t0, seconds, movers, fire):
    t, dt = t0, 0.032
    while t < t0 + seconds:
        ds.update(t, dt, movers, fire_alarm=fire)
        t += dt
    return t


class FireDoorTest(unittest.TestCase):
    def setUp(self):
        self.ds = doors.DoorSystem(FakeSup(), FakeCampus())
        self.door = self.ds.doors[0]

    def test_a_robot_never_opens_a_locked_fire_door(self):
        run(self.ds, 0.0, 3.0, [(9.0, 0.0, 0.0, 'robot')], fire=True)
        self.assertEqual(self.door.target, 0.0)
        self.assertEqual(self.door.open, 0.0)

    def test_an_evacuee_opens_it_and_it_closes_behind_them(self):
        t = run(self.ds, 0.0, 2.0, [(9.0, 0.0, 0.0, 'robot')], fire=False)      # open for the robot
        self.assertEqual(self.door.target, 1.0)
        t = run(self.ds, t, 3.0, [], fire=True)                               # the alarm locks it
        self.assertEqual(self.door.target, 0.0)
        t = run(self.ds, t, 2.0, [(11.2, 0.3, 0.0, 'person')], fire=True)    # 1.2 m away: escape route
        self.assertEqual(self.door.target, 1.0)
        self.assertGreater(self.door.open, 0.9)
        t = run(self.ds, t, 3.0, [(14.0, 0.0, 0.0, 'person')], fire=True)    # passed and gone
        self.assertEqual(self.door.target, 0.0)
        run(self.ds, t, 2.0, [(11.0, 0.0, 0.0, 'person')], fire=True)         # a second evacuee
        texts = [txt for _, txt in self.ds.drain_events()]
        self.assertEqual(texts.count('Fire door W1-0 locked (fire)'), 1, texts)
        self.assertEqual(texts.count('Fire door W1-0 opened for evacuees'), 1, texts)

    def test_a_person_upstairs_does_not_open_it(self):
        run(self.ds, 0.0, 2.0, [(10.5, 0.0, 3.2, 'person')], fire=True)
        self.assertEqual(self.door.target, 0.0)

    def test_the_log_starts_over_with_the_next_alarm(self):
        t = run(self.ds, 0.0, 1.0, [(10.5, 0.0, 0.0, 'person')], fire=True)
        t = run(self.ds, t, 2.0, [], fire=True)
        t = run(self.ds, t, 1.0, [], fire=False)
        t = run(self.ds, t, 1.0, [(10.5, 0.0, 0.0, 'person')], fire=True)
        texts = [txt for _, txt in self.ds.drain_events()]
        self.assertEqual(texts.count('Fire door W1-0 opened for evacuees'), 2, texts)

    def test_a_smart_door_still_opens_for_robots_in_an_alarm(self):
        main = self.ds.doors[1]
        run(self.ds, 0.0, 2.0, [(-8.0, -17.0, 0.0, 'robot')], fire=True)
        self.assertEqual(main.target, 1.0)


if __name__ == '__main__':
    unittest.main()
