"""Twin regression tests, without Webots: the real Twin on a fake supervisor (its main loop included), the
scenarios, the web API over HTTP, the HUD and the weather and clock libraries."""

import contextlib
import datetime as dt
import http.client
import io
import itertools
import json
import os
import socket
import sys
import types
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))
sys.path.insert(0, os.path.join(ROOT, 'controllers', 'twin_core'))

# twin_core imports Webots' controller module: give it a stub (the tests pass their own supervisor)
sys.modules.setdefault('controller', types.SimpleNamespace(Supervisor=object))

import twin_core  # noqa: E402
from aliatwin import campus, clock, weather, webapi  # noqa: E402
from director import PRESETS  # noqa: E402
from scenarios import Scenarios  # noqa: E402

ENV = ('ALIA_START', 'ALIA_SCALE', 'ALIA_WEATHER', 'ALIA_PORT', 'ALIA_TEST_SECONDS', 'ALIA_MQTT', 'ALIA_LIDAR_GATE')
_ids = itertools.count(1)


def free_port():
    for port in range(18000, 19000):
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
            except OSError:
                continue
            return port
    raise RuntimeError('no free port in 18000..18999')


class Field:
    def __init__(self, value=None):
        self.value, self.writes = value, []

    def setSFString(self, v):
        self.value = v
        self.writes.append(v)

    def getSFString(self):
        return self.value

    def setSFVec3f(self, v):
        self.value = list(v)

    def getSFVec3f(self):
        return list(self.value) if self.value else [0.0, 0.0, 0.0]

    def setSFRotation(self, v):
        self.value = list(v)

    def getSFRotation(self):
        return list(self.value) if self.value else [0.0, 0.0, 1.0, 0.0]


class Node:
    def __init__(self, x=0.0, y=0.0, z=0.0, custom=''):
        self.id = next(_ids)
        self.pos = [x, y, z]
        self.fields = {'customData': Field(custom)}
        self.visible = True
        self.proto = {}

    def getId(self):
        return self.id

    def getPose(self):
        x, y, z = self.pos
        return [1, 0, 0, x, 0, 1, 0, y, 0, 0, 1, z, 0, 0, 0, 1]

    def getPosition(self):
        return list(self.pos)

    def getOrientation(self):
        return [1, 0, 0, 0, 1, 0, 0, 0, 1]

    def enablePoseTracking(self, ts):
        pass

    def getField(self, name):
        return self.fields.setdefault(name, Field())

    def setVisibility(self, viewpoint, visible):
        self.visible = visible

    def getFromProtoDef(self, name):
        return self.proto.get(name)


class Radio:
    """Emitter and receiver: ``sent`` keeps what the twin sent, ``inbox`` what it will receive."""

    def __init__(self):
        self.channel, self.sent, self.inbox = 0, [], []

    def getChannel(self):
        return self.channel

    def setChannel(self, c):
        self.channel = c

    def send(self, data):
        self.sent.append(json.loads(data.decode('utf-8')))

    def enable(self, ts):
        pass

    def getQueueLength(self):
        return len(self.inbox)

    def getBytes(self):
        return json.dumps(self.inbox[0]).encode('utf-8')

    def nextPacket(self):
        self.inbox.pop(0)

    def cmds(self, to=None):
        return [m for m in self.sent if m.get('t') == 'cmd' and (to is None or m.get('to') == to)]


class FakeSupervisor:
    """Robots at their docks (their customData as a world saved after a run), people at their start spots,
    the elevator cabins on the ground floor; every other DEF is missing (the renderer then does nothing)."""

    def __init__(self, c):
        self.t, self.left = 0.0, 0
        self.radio = Radio()
        self.labels = {}
        self.nodes = {'VIEWPOINT': Node()}
        for spec in c.robots:
            d = c.docks[spec['dock']]
            self.nodes[spec['def_name']] = Node(d['x'], d['y'], 0.0, custom='sense=0')
            self.nodes[spec['def_name']].proto['ALIA_LOOK'] = Node()      # the robot's visible body
        self.nodes['ALIA_R1'] = Node(-40.0, -90.0, 0.0)
        for h in c.humans:
            self.nodes[h['def_name']] = Node(h['start']['x'], h['start']['y'], h['floor'] * c.floor_height + 1.27)
        for eid, e in c.elevators.items():
            shaft = Node()
            shaft.proto['CABIN'] = Node(e['x'], e['y'], 0.0)
            self.nodes[eid] = shaft

    def getBasicTimeStep(self):
        return 32.0

    def getTime(self):
        return self.t

    def step(self, ts):
        if self.left <= 0:
            return -1
        self.left -= 1
        self.t = round(self.t + ts / 1000.0, 6)
        return 0

    def getFromDef(self, name):
        return self.nodes.get(name)

    def getDevice(self, name):
        return self.radio

    def setLabel(self, i, text, *args):
        self.labels[i] = text

    def simulationQuit(self, code):
        pass


class FakeMqtt:
    host, port = '127.0.0.1', 1883

    def __init__(self):
        self.sessions, self.published, self.queue = 1, [], []

    def publish(self, topic, payload, retain=False):
        self.published.append((topic, payload))

    def incoming(self):
        while self.queue:
            yield self.queue.pop(0)

    def stop(self):
        pass


@contextlib.contextmanager
def twin_env(env):
    saved = {k: os.environ.get(k) for k in ENV}
    try:
        for k in ENV:
            os.environ.pop(k, None)
        os.environ.update(env)
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def make_twin(serve=False, **env):
    """A Twin on the fake supervisor (stdout captured in tw.out). serve=False: no HTTP server (faster)."""
    sup = FakeSupervisor(campus.load())
    out = io.StringIO()
    env.setdefault('ALIA_PORT', str(free_port()))
    patches = [mock.patch.object(sys, 'argv', ['twin_core'])]
    if not serve:
        patches.append(mock.patch.object(twin_core.WebAPI, 'start', return_value=None))
    with twin_env(env), contextlib.redirect_stdout(out), contextlib.ExitStack() as st:
        for p in patches:
            st.enter_context(p)
        tw = twin_core.Twin(sup)
    tw.out = out
    if tw.weather.mode != 'live':      # (live would poll Open-Meteo)
        n = tw.now()
        tw.snap = tw.weather.update(n, clock.local_to_utc(n), 0.0)
    return tw, sup


def run(tw, steps):
    """Run the real main loop for ``steps`` steps; a step that raises fails the test (the loop would only print)."""
    tw.sup.left = steps
    with mock.patch.object(twin_core.traceback, 'print_exc', side_effect=AssertionError('a loop step raised')):
        tw.run()


def texts(tw):
    return [e['text'] for e in tw.events]


class TwinLoopTest(unittest.TestCase):
    def setUp(self):
        self.tw, self.sup = make_twin()
        self.addCleanup(self.tw.api.stop)

    def node(self, name):
        return self.tw.robot_nodes[name]

    def test_cutaway_three_shows_hidden_robots_and_people_again(self):
        upstairs = self.node('ALIA-02')
        upstairs.pos = [upstairs.pos[0], upstairs.pos[1], 3.21]           # riding to / standing on floor 1
        person = self.tw.human_nodes['H01']                                 # starts on floor 2
        body = upstairs.proto['ALIA_LOOK']
        self.tw.api._cmds.put(dict(cmd='cutaway', floor=0))
        run(self.tw, 20)
        self.assertFalse(body.visible)                                      # the robot's body is hidden ...
        self.assertTrue(upstairs.visible)                                   # ... never the Robot with its lidar
        self.assertFalse(person.visible)
        self.assertTrue(self.node('ALIA-01').proto['ALIA_LOOK'].visible)
        self.tw.api._cmds.put(dict(cmd='cutaway', floor=3))
        run(self.tw, 20)
        self.assertEqual(self.tw.director.cutaway, 3)
        self.assertTrue(body.visible)
        self.assertTrue(person.visible)

    def test_one_bad_command_does_not_drop_the_rest_of_the_batch(self):
        for c in (dict(cmd='time_scale', value=60), dict(cmd='cutaway', floor=None), dict(cmd='cutaway', floor=1),
                  dict(cmd='jump_time', date='21.06.2026'), dict(cmd='time_scale', value=1e12), 'tour',
                  dict(cmd='time_scale', value=10)):
            self.tw.api._cmds.put(c)
        run(self.tw, 3)
        self.assertEqual(self.tw.clock.scale, 10)
        self.assertEqual(self.tw.director.cutaway, 1)
        failed = [t for t in texts(self.tw) if 'failed' in t]
        self.assertEqual(len(failed), 4, failed)
        self.assertTrue(any('cutaway: floor must be' in t for t in failed), failed)
        self.assertTrue(any('time_scale: value must be' in t for t in failed), failed)
        self.tw.now()                                                       # the clock still works

    def test_mqtt_commands_that_are_not_objects_are_logged(self):
        self.tw.mqtt = FakeMqtt()
        self.tw.mqtt.queue = [('alia/campus/cmd', '"tour"'), ('alia/campus/cmd', '[1]'), ('alia/campus/cmd', 'null'),
                              ('alia/campus/cmd', 'not json'), ('alia/campus/cmd', '{"cmd": "cutaway", "floor": 2}'),
                              ('alia/campus/door/W1-0/set', 'open')]
        run(self.tw, 2)
        self.assertEqual(self.tw.director.cutaway, 2)
        self.assertEqual(sum('MQTT: command None failed' in t for t in texts(self.tw)), 3, texts(self.tw))
        self.assertTrue(any('MQTT: bad command on alia/campus/cmd' in t for t in texts(self.tw)))
        self.assertTrue(any(t == 'MQTT: door W1-0 set to open' for t in texts(self.tw)))

    def test_door_events_reach_mqtt_and_fire_doors_stay_locked_under_a_power_cut(self):
        self.tw.mqtt = mq = FakeMqtt()
        w10 = self.tw.campus.smart_doors['W1-0']
        self.node('ALIA-01').pos = [w10['x'] - 1.0, w10['y'], 0.0]           # keeps the fire door W1-0 open
        door = next(d for d in self.tw.doors.doors if d.id == 'W1-0')
        run(self.tw, 5)
        self.assertEqual(door.target, 1.0)
        self.tw.api._cmds.put(dict(cmd='scenario', name='fire_drill'))
        run(self.tw, 5)
        self.assertEqual(door.target, 0.0)
        mq_events = [p['text'] for topic, p in mq.published if topic == 'alia/campus/event']
        self.assertIn('Fire door W1-0 locked (fire)', texts(self.tw))
        self.assertIn('Fire door W1-0 locked (fire)', mq_events)
        fire_room = self.tw.alarm['room']
        # a power cut during the drill: the fire alarm stays the alarm, the fire doors stay locked
        self.tw.api._cmds.put(dict(cmd='scenario', name='power_outage'))
        run(self.tw, 40)                                                    # > 1 s: building physics ran too
        self.assertEqual(self.tw.alarm['kind'], 'fire')
        self.assertEqual(sorted(a['kind'] for a in self.tw.incidents), ['fire', 'power'])
        self.assertEqual(door.target, 0.0)
        self.assertTrue(self.tw.building.rooms[fire_room].smoke)
        self.assertFalse(self.tw.building.grid_ok)
        envs = [m for m in self.sup.radio.sent if m.get('t') == 'env']
        self.assertEqual(envs[-1]['alarm']['kind'], 'fire')
        # the grid comes back after 150 s: only the power incident closes
        self.tw.scen.update(self.sup.t + 151.0)
        self.assertTrue(self.tw.building.grid_ok)
        self.assertEqual([a['kind'] for a in self.tw.incidents], ['fire'])
        run(self.tw, 3)
        self.assertEqual(door.target, 0.0)
        self.tw.api._cmds.put(dict(cmd='all_clear'))
        run(self.tw, 3)
        self.assertIsNone(self.tw.alarm)
        self.assertEqual(door.target, 1.0)

    def test_main_entrance_events_are_published(self):
        self.tw.mqtt = mq = FakeMqtt()
        main = self.tw.campus.smart_doors['MAIN']
        self.tw.human_nodes['H02'].pos = [main['x'] + 1.0, main['y'], main['z'] + 1.27]
        run(self.tw, 3)
        self.assertIn(('alia/campus/event', 'Smart door MAIN opening'),
                      [(topic, p.get('text')) for topic, p in mq.published if topic.endswith('/event')])

    def test_env_carries_the_clock_epoch(self):
        run(self.tw, 2)
        env = [m for m in self.sup.radio.sent if m.get('t') == 'env']
        self.assertEqual(env[-1]['epoch'], 0)
        self.tw.api._cmds.put(dict(cmd='jump_time', hour=23))
        run(self.tw, 40)
        env = [m for m in self.sup.radio.sent if m.get('t') == 'env']
        self.assertEqual(env[-1]['epoch'], 1)
        self.assertGreaterEqual(env[-1]['hour'], 23.0)

    def test_a_clock_jump_is_broadcast_at_once(self):
        """The env after a jump carries the jump's own time and its weather: the fleet's schedule starts over from
        that hour (at x300 the next 1 Hz env would come up to 5 campus minutes later, past a round due then)."""
        real, calls, mark = self.sup.step, itertools.count(), {}

        def step(ts):
            if next(calls) == 50:                                          # between two 1 Hz envs
                mark['n'] = len(self.sup.radio.sent)
                self.tw.api._cmds.put(dict(cmd='jump_time', hour=23))
            return real(ts)

        self.tw.api._cmds.put(dict(cmd='time_scale', value=300))
        with mock.patch.object(self.sup, 'step', step):
            run(self.tw, 52)
        env = [m for m in self.sup.radio.sent[mark['n']:] if m.get('t') == 'env']
        self.assertEqual([(m['epoch'], m['hour'], m['day']) for m in env], [(1, 23.0, False)])

    def test_a_jump_to_another_season_starts_the_ground_over(self):
        """January snow must not lie on a June evening after a jump (the README shots went from a snow scene
        to the summer tour); a jump within the day keeps the ground, a manual snow condition keeps its cover."""
        self.tw.api._cmds.put(dict(cmd='weather', mode='manual', condition='snow'))
        self.tw.api._cmds.put(dict(cmd='jump_time', date='2027-01-15', hour=11.0))
        run(self.tw, 3)
        self.assertGreaterEqual(self.tw.weather.snow_depth, 6.0)
        self.tw.api._cmds.put(dict(cmd='jump_time', hour=15.0))                 # same day: the snow stays
        run(self.tw, 3)
        self.assertGreaterEqual(self.tw.weather.snow_depth, 6.0)
        self.tw.api._cmds.put(dict(cmd='weather', mode='manual', condition='clear'))
        self.tw.api._cmds.put(dict(cmd='jump_time', date='2026-06-21', hour=20.1))
        run(self.tw, 3)
        self.assertEqual(self.tw.weather.snow_depth, 0.0)
        self.assertEqual(self.tw.weather.wetness, 0.0)
        self.tw.api._cmds.put(dict(cmd='weather', mode='manual', condition='snow'))
        self.tw.api._cmds.put(dict(cmd='jump_time', date='2027-02-01', hour=9.0))
        run(self.tw, 3)
        self.assertGreaterEqual(self.tw.weather.snow_depth, 6.0)


class LidarGateTest(unittest.TestCase):
    def movers(self, tw):
        m = [tuple(twin_core._pos(n)) + ('robot',) for n in tw.robot_nodes.values()]
        for n in tw.human_nodes.values():
            p = twin_core._pos(n)
            m.append((p[0], p[1], p[2] - 1.27, 'person'))
        return m

    def test_hint_is_cleared_at_start_stamped_while_closed_and_cleared_once_when_open(self):
        tw, sup = make_twin()
        self.addCleanup(tw.api.stop)
        f = tw.robot_nodes['ALIA-03'].fields['customData']
        self.assertEqual(f.writes, [''])                         # the saved 'sense=0' is gone before any mission
        self.assertTrue(all(n.fields['customData'].value == '' for n in tw.robot_nodes.values()))
        lone = tw.robot_nodes['ALIA-03']
        dock = list(lone.pos)
        lone.pos = [dock[0], dock[1], 60.0]                       # nothing that moves anywhere near
        for k in range(3):
            sup.t = 10.0 + 0.128 * k
            tw.update_lidar_gates(self.movers(tw))
        self.assertEqual(f.writes[1:], ['sense=0;t=10.000', 'sense=0;t=10.128', 'sense=0;t=10.256'])
        lone.pos = dock                                           # back next to the other robots: gate opens
        for k in range(3):
            sup.t = 11.0 + 0.128 * k
            tw.update_lidar_gates(self.movers(tw))
        self.assertEqual(f.writes[4:], [''])

    def test_gate_off_switch_still_clears_the_hint(self):
        tw, sup = make_twin(ALIA_LIDAR_GATE='0')
        self.addCleanup(tw.api.stop)
        lone = tw.robot_nodes['ALIA-03']
        lone.pos = [lone.pos[0], lone.pos[1], 60.0]
        tw.update_lidar_gates(self.movers(tw))
        self.assertTrue(all(n.fields['customData'].writes == [''] for n in tw.robot_nodes.values()))


class ScenarioTest(unittest.TestCase):
    def setUp(self):
        self.tw, self.sup = make_twin()
        self.addCleanup(self.tw.api.stop)
        self.scen = self.tw.scen

    def cmd(self, **c):
        self.tw.command(c)

    def test_no_fall_during_a_fire_evacuation(self):
        self.cmd(cmd='scenario', name='fire_drill')
        self.assertEqual(self.scen.start('fall', 1.0), 'no fall during the fire evacuation')
        self.assertFalse([m for m in self.sup.radio.cmds('life') if m['cmd'] == 'fall'])
        self.cmd(cmd='all_clear')
        for p in self.tw.people.values():
            p['mode'] = 'evac'                                    # life still walks them back
        self.assertEqual(self.scen.start('fall', 2.0), 'no resident available')

    def test_a_fire_after_a_fall_takes_over_and_the_radar_reports_nothing(self):
        self.assertTrue(self.scen.start('fall', 0.0).startswith('resident'))
        self.cmd(cmd='scenario', name='fire_drill')
        self.scen.update(4.1)
        self.assertEqual([a['kind'] for a in self.tw.incidents], ['fire'])
        self.assertFalse([m for m in self.sup.radio.cmds('life') if m['cmd'] == 'nurse_to'])

    def test_a_fall_during_a_power_cut_closes_only_itself(self):
        self.scen.start('power_outage', 0.0)
        self.scen.start('fall', 1.0)
        hid = self.scen.fall['human']
        self.scen.update(5.1)
        self.assertEqual(self.tw.alarm['kind'], 'fall')
        self.tw.hud.update(self.tw.build_state(self.tw.now()))
        self.assertNotIn('None', self.sup.labels[7])
        self.assertNotIn('evacuated', self.sup.labels[7])
        self.scen.on_life_event(dict(event='helped_up', human=hid))
        self.assertEqual(self.tw.alarm['kind'], 'power')
        self.scen.update(151.0)
        self.assertIsNone(self.tw.alarm)
        self.assertTrue(self.tw.building.grid_ok)

    def test_evacuation_counts_go_to_the_fire_incident(self):
        self.cmd(cmd='scenario', name='fire_drill')
        self.scen.start('power_outage', 1.0)
        self.scen.on_life_event(dict(event='evacuation', evacuated=3, total=14))
        fire = self.tw.fire_alarm()
        self.assertEqual((fire['evacuated'], fire['to_evacuate']), (3, 14))
        self.tw.hud.update(self.tw.build_state(self.tw.now()))
        self.assertIn('evacuated 3/14', self.sup.labels[7])

    def test_a_stale_restore_timer_does_not_end_the_next_outage(self):
        self.scen.start('power_outage', 0.0)
        self.cmd(cmd='all_clear')
        self.assertTrue(self.tw.building.grid_ok)
        self.scen.start('power_outage', 60.0)
        self.scen.update(151.0)                                       # the first outage's timer
        self.assertFalse(self.tw.building.grid_ok)
        self.assertEqual(self.tw.alarm['kind'], 'power')
        self.scen.update(211.0)
        self.assertTrue(self.tw.building.grid_ok)
        self.assertIsNone(self.tw.alarm)

    def test_all_clear_gives_the_weather_back(self):
        w = self.tw.weather
        self.assertEqual(w.mode, 'story')
        self.scen.start('heatwave', 0.0)
        self.assertEqual((w.mode, w.manual, self.tw.heat_offset), ('manual', 'clear', 12.0))
        self.cmd(cmd='all_clear')
        self.assertEqual((w.mode, self.tw.heat_offset), ('story', 0.0))
        # a condition the operator chose after the heatwave stays
        self.scen.start('heatwave', 1.0)
        self.cmd(cmd='weather', mode='manual', condition='fog')
        self.cmd(cmd='all_clear')
        self.assertEqual((w.mode, w.manual), ('manual', 'fog'))

    def test_a_fall_timer_survives_the_all_clear(self):
        self.scen.start('fall', 0.0)
        self.cmd(cmd='all_clear')
        self.scen.update(4.1)                         # the resident is still on the floor: the radar reports it
        self.assertEqual(self.tw.alarm['kind'], 'fall')
        self.assertTrue([m for m in self.sup.radio.cmds('life') if m['cmd'] == 'nurse_to'])

    def test_night_mode_ends_in_the_morning_and_with_the_all_clear(self):
        nm = lambda: [m['on'] for m in self.sup.radio.cmds('fleet') if m['cmd'] == 'night_mode']  # noqa: E731
        self.tw.jump_hour(14.0)
        self.cmd(cmd='scenario', name='night_round')
        self.assertEqual(self.tw.now().hour, 23)
        self.assertEqual(nm(), [True])
        self.scen.update(self.sup.t)
        self.assertEqual(nm(), [True])                # 23:00: still night
        self.cmd(cmd='jump_time', hour=7)
        self.scen.update(self.sup.t)
        self.assertEqual(nm(), [True, False])
        self.assertFalse(self.scen.night)
        self.assertTrue(any(t.startswith('Night mode ends (07:00)') for t in texts(self.tw)))
        self.scen.update(self.sup.t)
        self.assertEqual(nm(), [True, False])         # once
        # the all clear ends it too, before the fleet's all_clear (which then re-sends the robots' mode)
        self.cmd(cmd='scenario', name='night_round')
        self.cmd(cmd='all_clear')
        fleet = [m['cmd'] for m in self.sup.radio.cmds('fleet')][-2:]
        self.assertEqual(fleet, ['night_mode', 'all_clear'])
        self.assertEqual(nm()[-1], False)
        self.assertFalse(self.scen.night)

    def test_every_api_scenario_exists(self):
        for name in webapi.SCENARIOS:
            s = Scenarios(self.tw)
            self.assertFalse(s.start(name, 0.0).startswith('unknown scenario'), name)
        self.assertEqual(set(webapi.CAMERA_PRESETS), set(PRESETS) | {'follow', 'custom'})


class StateTest(unittest.TestCase):
    def test_elevator_riders_and_display_floor(self):
        tw, sup = make_twin()
        self.addCleanup(tw.api.stop)
        e1, e2 = tw.campus.elevators['E1'], tw.campus.elevators['E2']
        tw.elevators = {'E1': dict(z=4.1, floor=None, nearest=1, target=2, moving=True, doors='closed', mode='normal',
                                   trips=3, state='moving'),
                        'E2': dict(z=0.0, floor=0, nearest=0, target=None, moving=False, doors='open', mode='normal',
                                   trips=1)}
        tw.robots = {'ALIA-03': dict(x=e1['x'] + 0.2, y=e1['y'], state='riding'),
                     'ALIA-04': dict(x=e2['x'] + 2.0, y=e2['y'], state='boarding'),       # at the landing
                     'ALIA-05': dict(x=e1['x'] + 0.3, y=e1['y'], state='waiting_elevator')}
        tw.fleet['lifts'] = {'E2': dict(owner='ALIA-04', queue=[], in_service=True)}
        st = tw.build_state(tw.now())
        lifts = {e['id']: e for e in st['elevators']}
        self.assertEqual(lifts['E1']['riders'], ['ALIA-03'])
        self.assertEqual(lifts['E2']['riders'], ['ALIA-04'])
        self.assertEqual((lifts['E1']['floor'], lifts['E1']['nearest']), (1, 1))
        self.assertEqual(tw.elevators['E1']['floor'], None)            # the radio status keeps its meaning
        tw.robots = {}
        st = json.loads(json.dumps(tw.build_state(tw.now()), default=str))
        self.assertEqual([e['riders'] for e in st['elevators']], [[], []])


class CommandOutcomeTest(unittest.TestCase):
    def test_outcomes_and_task_ids(self):
        tw, sup = make_twin()
        self.addCleanup(tw.api.stop)
        tw.command(dict(cmd='camera', preset='follow', target='ALIA-99'))
        tw.command(dict(cmd='camera', preset='follow', target='ALIA-03'))
        tw.command(dict(cmd='approve', task='17'))
        tw.command(dict(cmd='scenario', name='fire'))
        tw.command(dict(cmd='door', id='W9-0', mode='open'))
        tw.command(dict(cmd='camera', preset='custom', eye=[0, 0, 'x'], look=[0, 0, 0]))
        ev = texts(tw)[-6:]
        self.assertEqual(ev[0], 'Dashboard: camera: no robot ALIA-99')
        self.assertEqual(ev[1], 'Dashboard: camera follows ALIA-03')
        self.assertEqual(ev[2], 'Dashboard: approve task 17')
        self.assertEqual(sup.radio.cmds('fleet')[-1]['task'], 17)
        self.assertTrue(ev[3].startswith('Dashboard: command scenario failed (scenario: name must be'), ev[3])
        self.assertTrue(ev[4].startswith('Dashboard: command door failed (door: id must be'), ev[4])
        self.assertTrue(ev[5].startswith('Dashboard: command camera failed'), ev[5])
        self.assertEqual(tw.director.preset, 'follow')                # the bad custom camera changed nothing


def request(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
    finally:
        conn.close()


class WebApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c = campus.load()
        cls.api = webapi.WebAPI(os.path.join(ROOT, 'dashboard'), campus=webapi.campus_for_web(c.data), port=free_port())
        cls.api.start()
        cls.port = cls.api.port

    @classmethod
    def tearDownClass(cls):
        cls.api.stop()

    def post(self, cmd, ctype='application/json', **headers):
        body = cmd if isinstance(cmd, (str, bytes)) else json.dumps(cmd)
        if ctype:
            headers['Content-Type'] = ctype
        status, hdrs, data = request(self.port, 'POST', '/api/command', body, headers)
        return status, json.loads(data or b'{}'), hdrs

    def test_commands_are_checked_before_they_are_queued(self):
        self.api.commands()
        ok = [dict(cmd='scenario', name='fire_drill'), dict(cmd='door', id='W1-0', mode='open'),
              dict(cmd='approve', task=17), dict(cmd='approve', task='17'), dict(cmd='time_scale', value=0),
              dict(cmd='jump_time', date='2026-06-21', hour=11.6), dict(cmd='cutaway', floor=3),
              dict(cmd='camera', preset='custom', eye=[0.0, -30.0, 42.0], look=[0.0, -2.0, 0.0]),
              dict(cmd='weather', mode='manual', condition='snow'), dict(cmd='request', kind='water', room='W5-1-03'),
              dict(cmd='record', on=True, name='tour', width=1280, height=720), dict(cmd='live', on=False)]
        for c in ok:
            status, reply, _ = self.post(c)
            self.assertEqual((status, reply), (200, {'ok': True, 'msg': 'queued'}), c)
        self.assertEqual(self.api.commands(), ok)
        bad = [dict(cmd='bogus'), dict(cmd='scenario', name='fire'), dict(cmd='door', id='W9-0', mode='open'),
               dict(cmd='approve', task='x'), dict(cmd='time_scale', value='fast'), dict(cmd='time_scale', value=1e12),
               dict(cmd='jump_time', date='21.06.2026'), dict(cmd='cutaway', floor='all'), dict(cmd='cutaway', floor=None),
               dict(cmd='camera', preset='follow'), dict(cmd='record', width=None), dict(cmd='request', room='W9-9-99'),
               '{"cmd": "time_scale", "value": Infinity}', '[1]', 'not json', '']
        for c in bad:
            status, reply, _ = self.post(c)
            self.assertEqual(status, 400, c)
            self.assertIs(reply['ok'], False)
            self.assertTrue(reply['msg'], c)
        self.assertEqual(self.api.commands(), [])

    def test_other_sites_cannot_use_the_api(self):
        self.api.commands()
        evil = {'Origin': 'https://evil.example'}
        status, reply, hdrs = self.post(dict(cmd='scenario', name='fire_drill'), ctype='text/plain;charset=UTF-8', **evil)
        self.assertEqual(status, 403)
        status, _, _ = self.post(dict(cmd='scenario', name='fire_drill'), **evil)
        self.assertEqual(status, 403)
        status, _, _ = self.post('{"cmd":"door","id":"MAIN","mode":"open","p":"="}\r\n', ctype='text/plain')
        self.assertEqual(status, 415)                                  # an HTML form needs no JavaScript
        status, _, _ = self.post(dict(cmd='tour'), ctype=None)
        self.assertEqual(status, 415)
        status, _, _ = self.post(dict(cmd='tour'), Origin='null')
        self.assertEqual(status, 403)
        self.assertEqual(self.api.commands(), [])
        # preflight, reads and DNS rebinding
        status, hdrs, _ = request(self.port, 'OPTIONS', '/api/command', headers=evil)
        self.assertEqual(status, 403)
        self.assertNotIn('access-control-allow-origin', hdrs)
        self.assertEqual(request(self.port, 'GET', '/api/state', headers=evil)[0], 403)
        self.assertEqual(request(self.port, 'GET', '/api/state', headers={'Host': 'rebind.evil.example:%d' % self.port})[0], 403)

    def test_the_dashboard_itself_still_works(self):
        own = {'Origin': 'http://127.0.0.1:%d' % self.port}
        status, reply, hdrs = self.post(dict(cmd='tour', on=True), **own)
        self.assertEqual((status, reply['ok']), (200, True))
        self.assertNotIn('access-control-allow-origin', hdrs)
        status, reply, _ = self.post(dict(cmd='tour'), **{'Origin': 'http://localhost:%d' % self.port,
                                                          'Host': 'localhost:%d' % self.port})
        self.assertEqual(status, 200)
        self.api.publish(dict(sim_time=1.0))
        for path in ('/', '/js/api.js', '/api/state', '/api/campus', '/api/history'):
            status, hdrs, body = request(self.port, 'GET', path)
            self.assertEqual(status, 200, path)
            self.assertNotIn('access-control-allow-origin', hdrs)
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            conn.request('GET', '/api/stream')
            r = conn.getresponse()
            self.assertEqual((r.status, r.getheader('Content-Type')), (200, 'text/event-stream'))
            self.assertIsNone(r.getheader('Access-Control-Allow-Origin'))
        finally:
            conn.close()
        self.api.commands()


class WeatherAndClockTest(unittest.TestCase):
    def test_weather_spec(self):
        self.assertEqual(weather.parse_mode('manual:fog'), ('manual', 'fog', []))
        self.assertEqual(weather.parse_mode(' Live '), ('live', None, []))
        self.assertEqual(weather.parse_mode(''), ('story', None, []))
        mode, cond, problems = weather.parse_mode('sunny')
        self.assertEqual((mode, cond, len(problems)), ('story', None, 1))
        mode, cond, problems = weather.parse_mode('manual:hail')
        self.assertEqual((mode, cond, len(problems)), ('manual', None, 1))
        mode, cond, problems = weather.parse_mode('story:fog')
        self.assertEqual((mode, cond, len(problems)), ('story', None, 1))
        w = weather.WeatherEngine(49.6, 12.0, mode='manual:fog')      # an unknown mode never reaches the snapshot
        self.assertEqual(w.mode, 'story')
        w = weather.WeatherEngine(49.6, 12.0, mode='manual', condition='snow')
        snap = w.update(dt.datetime(2026, 6, 21, 15, 30), dt.datetime(2026, 6, 21, 13, 30), 60.0)
        self.assertEqual((snap['mode'], snap['source'], snap['condition']), ('manual', 'manual', 'snow'))

    def test_twin_start_from_the_environment(self):
        tw, _ = make_twin(ALIA_WEATHER='manual:snow')
        self.addCleanup(tw.api.stop)
        self.assertEqual((tw.weather.mode, tw.weather.manual), ('manual', 'snow'))
        self.assertIn('x30, weather manual (snow)', tw.events[0]['text'])
        tw, _ = make_twin(ALIA_WEATHER='sunny')
        self.addCleanup(tw.api.stop)
        self.assertEqual(tw.weather.mode, 'story')
        self.assertIn('unknown weather mode', tw.out.getvalue())
        tw, _ = make_twin(ALIA_WEATHER='live', ALIA_START='2026-06-21T11:40', ALIA_SCALE='30')
        self.addCleanup(tw.api.stop)
        self.assertTrue(tw.clock.live)
        self.assertIn('ignored', tw.out.getvalue())
        self.assertIn(', live, weather live', tw.events[0]['text'])

    def test_clock_epoch(self):
        c = clock.CampusClock(dt.datetime(2026, 6, 21, 6, 30))
        self.assertEqual(c.epoch, 0)
        c.set_scale(60, 10.0)
        c.set_live(False, 11.0)
        self.assertEqual(c.epoch, 0)
        c.jump(dt.datetime(2026, 6, 21, 23, 0), 12.0)
        self.assertEqual(c.epoch, 1)
        c.set_live(True, 13.0)
        c.set_live(True, 14.0)
        self.assertEqual(c.epoch, 2)


if __name__ == '__main__':
    unittest.main()
