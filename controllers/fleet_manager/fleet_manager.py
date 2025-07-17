"""fleet_manager: dispatcher of the ALIA delivery robots (supervisor).

Creates tasks from the campus schedule and from requests, gives each task to the robot that can
do it soonest, drives the robots leg by leg along the navigation graph and coordinates the
panoramic elevators (queue at the ring, board, ride, alight). Medication waits for a nurse's
approval in the dashboard. Robots fetch and carry; people care.
"""

import math
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'libraries', 'python'))
sys.path.insert(0, HERE)

from controller import Supervisor  # noqa: E402
from aliatwin import campus as campus_mod, geom, protocol  # noqa: E402
from tasks import LOAD_S, Schedule, Task  # noqa: E402

OFFLINE_S = 6.0
LOW_SOC = 0.25
FULL_SOC = 0.90
ASSIGN_MIN_SOC = 0.32
BLOCKED_REPLAN_S = 10.0
BOARD_GIVE_UP_S = 20.0     # blocked this long while boarding an elevator: back out and queue again
RIDE_STEPS = ('approach', 'approach_yield', 'boarding', 'riding', 'alighting', 'retreat', 'exit_wait', 'exit_out')
APPROACH_YIELD_S = 8.0     # blocked this long on the way to a landing: make room (someone is coming out)
APPROACH_GIVE_UP_S = 60.0  # owner that has not boarded this long after taking the elevator: back out, queue again
LANDING_CLEAR_R = 1.3      # the landing and the approach between the fins: nobody waits here (exit path)
MIN_LEG_M = 0.15           # the robot drops goto points closer than this to it: a leg needs 2 points this far apart
IDLE_RETURN_S = 25.0


class Lift:
    def __init__(self, eid):
        self.id = eid
        self.status = {}
        self.owner = None
        self.queue = []
        self.in_service = True

    def at(self, floor):
        s = self.status
        return (s.get('floor') == floor and not s.get('moving') and s.get('doors') == 'open'
                and abs((s.get('z') or 0.0) - floor * 3.2) < 0.03)


class Bot:
    def __init__(self, name, dock, outdoor=False):
        self.name = name
        self.dock = dock
        self.outdoor = outdoor
        self.status = {}
        self.seen = -1e9
        self.task = None
        self.mode = 'idle'          # idle | task | to_dock | charging | parked | to_park
        self.phase = None           # to_pickup | loading | to_dropoff | unloading
        self.route = []
        self.ri = 0
        self.step = None            # sub state of the current route item
        self.wait_until = 0.0
        self.goal = None
        self.seq = 0
        self.expect = None          # (job, leg) of the goto we wait for
        self.idle_since = 0.0
        self.last_replan = -1e9
        self.ride_floor = None
        self.arrived = False
        self.call_t = 0.0
        self.ride_t = 0.0
        self.claim = None           # pickup slot this robot is heading to / standing at
        self.claim_drop = None      # drop-off spot
        self.hold_t = 0.0
        self.yield_until = None
        self.penalties = None
        self.leg_t = 0.0            # when the last goto was sent
        self.own_t = 0.0            # when it took the elevator it waits for
        self.wait_node = None       # where it waited for the elevator (it backs out to there)
        self.aside_t = -1e9         # last time it was asked to make way (or a search found no spot for it)
        self.room_t = -1e9          # last time it looked for a spot to make room on its way to a landing
        self.park_after = False     # alarm: in an elevator, find a park spot once out of it
        self.alarm_replans = 0

    @property
    def soc(self):
        return self.status.get('soc', 1.0)

    @property
    def floor(self):
        return self.status.get('floor', 0)


class Fleet:
    def __init__(self):
        self.sup = Supervisor()
        self.ts = int(self.sup.getBasicTimeStep())
        self.c = campus_mod.load()
        self.nav = self.c.nav
        self.rx = self.sup.getDevice('receiver')
        self.rx.enable(self.ts)
        self.tx = self.sup.getDevice('emitter')
        self.sched = Schedule(self.c)
        self.bots = {}
        for spec in self.c.robots:
            self.bots[spec['name']] = Bot(spec['name'], self.c.docks[spec['dock']]['node'])
        self.bots['ALIA-R1'] = Bot('ALIA-R1', self.c.pois.get('parcel_station'), outdoor=True)
        self.lifts = {eid: Lift(eid) for eid in self.c.elevators}
        # edges through the wing fire doors: twin_core locks those doors shut in a fire alarm
        self.fire_edges = {e for edges in self.c.door_edges().values() for e in edges}
        self.park_spots = {}        # alarm: park node -> robot (one robot per spot)
        self.tasks = []             # queued / awaiting / active
        self.done = []
        self.env = {}
        self.hour = 7.0
        self.day = None
        self.epoch = None           # twin clock epoch (+1 at every clock jump)
        self.clock = '07:00'
        self.scale = 30.0
        self.alarm = None
        self.night = False
        self.power_ok = True
        self.kpi = dict(deliveries_today=0, avg_delivery_min=0.0, on_time_pct=100, distance_km=0.0,
                        elevator_trips=0, approvals_pending=0, robots_busy=0, robots_charging=0, queue_len=0, queued=0)
        self.durations = []
        self.on_time = 0
        self.last_pub = -1.0
        self.last_dispatch = -1.0
        self.t = 0.0                # simulation time of the current step
        # demo / test mode: a nurse "approves" medication after this many seconds (0 = never)
        self.auto_approve = float(os.environ.get('ALIA_AUTO_APPROVE', '0') or 0)

    # ------------------------------------------------------------------ messaging
    def send(self, msg, channel=protocol.FLEET):
        protocol.send(self.tx, msg, channel)

    def event(self, text, kind='task'):
        self.send(dict(t='fleet_event', **{'from': 'fleet'}, kind=kind, text=text))

    def publish_task(self, task):
        self.send(dict(t='task', **{'from': 'fleet'}, task=task.to_dict()))

    def read(self, t):
        for m in protocol.drain(self.rx):
            k = m.get('t')
            if k == 'status':
                b = self.bots.get(m.get('from'))
                if b:
                    b.status = m
                    b.seen = t
            elif k == 'arrived':
                b = self.bots.get(m.get('from'))
                if b and b.expect and (m.get('job'), m.get('leg')) == b.expect:
                    b.expect = None
                    b.arrived = True
            elif k == 'elevator':
                lift = self.lifts.get(m.get('from'))
                if lift:
                    lift.status = m
            elif k == 'env':
                self.env = m
                self.hour = m.get('hour', self.hour)
                self.clock = (m.get('clock') or '')[11:16] or self.clock
                self.day = (m.get('clock') or '')[:10] or self.day
                self.scale = m.get('scale', self.scale)
                self.epoch = m.get('epoch', self.epoch)
            elif k == 'cmd' and m.get('to') in ('fleet', '*'):
                self.command(m, t)

    # ------------------------------------------------------------------ commands from the twin
    def command(self, m, t):
        cmd = m.get('cmd')
        if cmd in ('approve', 'deny'):
            for task in self.tasks:
                if task.id == m.get('task') and task.state == 'awaiting_approval':
                    if cmd == 'approve':
                        task.state = 'queued'
                        self.event('Nurse approved #%d %s' % (task.id, task.label), 'task')
                    else:
                        task.state = 'cancelled'
                        self.tasks.remove(task)
                        self.done.insert(0, task)
                        self.event('Nurse declined #%d %s' % (task.id, task.label), 'task')
                    self.publish_task(task)
                    break
        elif cmd == 'request':
            room = m.get('room')
            if room in self.c.rooms:
                self.add(self.sched.request(m.get('kind', 'water'), room, t, self.clock))
        elif cmd == 'lunch_rush':
            for task in self.sched.meals('lunch', t, self.clock):
                self.add(task)
        elif cmd == 'hydration_round':
            care = [r for r in self.c.data['rooms'] if r['kind'] == 'care' and r['nav']]
            for r in care[::2]:
                self.add(self.sched.request('water', r['id'], t, self.clock))
            self.event('Hydration round: water for %d care rooms' % len(care[::2]))
        elif cmd == 'kit':
            # to the room of the fall, or (a fall in a corridor) to the graph node nearest to the person
            room = m.get('room')
            dest_node = place = centre = None
            if room in self.c.rooms:
                floor = self.c.rooms[room]['floor']
                centre = self.c.rooms[room]['centroid']
                dest_node, place = self.c.rooms[room]['nav'], self.sched.room_label(room)
            elif m.get('x') is not None and m.get('y') is not None:
                floor = int(m.get('floor') or 0)
                centre = (float(m['x']), float(m['y']))
                dest_node = self.nav.nearest(centre[0], centre[1], floor)
                zone = self.c.zone_at(centre[0], centre[1], floor)
                place = {'hub': 'the Marktplatz, floor %d' % floor, 'outdoor': 'outside', None: 'floor %d' % floor}.get(
                    zone, '%s corridor, floor %d' % (zone, floor))
                room = None
                station = self.c.pois.get('parcel_station')
                if zone == 'outdoor' and 'ALIA-R1' in self.bots and station in self.nav.nodes:
                    # a fall outside: the indoor robots never leave the building, so the rover brings the
                    # first-aid kit kept in the parcel station's locker to the path node nearest to the person
                    out = [n for n in self.nav.nodes.values() if n['floor'] == 0 and n.get('zone') == 'outdoor']
                    near = min(out, key=lambda n: math.hypot(n['x'] - centre[0], n['y'] - centre[1]))
                    self.add(Task('kit', station, near['id'], 'Emergency kit to %s' % place, origin_room=None,
                                  dest_room=None, priority=0, created=self.clock, created_sim=t, deadline_s=300.0,
                                  outdoor=True))
                    dest_node = None
            if dest_node:
                stations = [r for r in self.c.data['rooms'] if r['kind'] in ('nurse', 'wing_supply') and r['nav']]
                src = min(stations, key=lambda r: (r['floor'] != floor, math.dist(r['centroid'], centre)))
                task = Task('kit', src['nav'], dest_node, 'Emergency kit to %s' % place, origin_room=src['id'],
                            dest_room=room, priority=0, created=self.clock, created_sim=t, deadline_s=300.0)
                self.add(task)
        elif cmd == 'parcels':
            n = int(m.get('count', 5))
            task = Task('parcel', self.c.pois['parcel_station'], self.c.pois['reception'], '%d parcels: station to reception' % n,
                        origin_room=None, dest_room='H-0-FOYER', created=self.clock, created_sim=t, outdoor=True)
            task.chain = n
            self.add(task)
        elif cmd == 'night_mode':
            self.night = bool(m.get('on', True))
            if not self.alarm:     # robots stay in 'alarm'; end_alarm sends the right mode afterwards
                self.send(dict(t='mode', to='*', mode='night' if self.night else 'normal'))
        elif cmd == 'power':
            self.power_ok = bool(m.get('grid', True))
            if 'E2' in self.lifts:
                self.lifts['E2'].in_service = self.power_ok
            if not self.power_ok:
                # E2 parks on the ground floor: robots whose route still needs it plan again (E1 only), except
                # those in or at its cabin (boarding, riding, alighting), which finish that first
                for b in self.bots.values():
                    rest = b.route[b.ri:] if b.route else []
                    inside = rest and rest[0][0] in ('ride', 'exit') and rest[0][1] == 'E2' and b.step in (
                        'boarding', 'riding', 'alighting', 'exit_wait', 'exit_out')
                    if b.goal and not inside and any(it[0] == 'ride' and it[1] == 'E2' for it in rest):
                        self.start_route(b, b.goal, t)
        elif cmd == 'alarm':
            self.start_alarm(m, t)
        elif cmd == 'all_clear':
            self.end_alarm(t)

    def add(self, task):
        self.tasks.append(task)
        self.publish_task(task)

    # ------------------------------------------------------------------ routes
    def plan_route(self, bot, goal):
        s = bot.status
        if not s:
            return None
        start = self.nav.nearest(s.get('x', 0.0), s.get('y', 0.0), bot.floor)
        allowed = None if self.power_ok else {'E1'}
        fire = self.fire_alarm()
        if fire:
            allowed = set()
        blocked_edges = self.fire_edges if fire else ()     # the fire doors are locked shut
        path, cost = self.nav.plan(start, goal, blocked_nodes=self.one_way_blocks(start, goal), blocked_edges=blocked_edges,
                                   allow_outdoor=bot.outdoor, allowed_elevators=allowed,
                                   elevator_wait={lid: (5.0 + 25.0 * len(l.queue)) for lid, l in self.lifts.items()},
                                   penalties=bot.penalties)
        if not path:  # fall back without the one-way rule rather than getting stuck
            path, cost = self.nav.plan(start, goal, blocked_edges=blocked_edges, allow_outdoor=bot.outdoor,
                                       allowed_elevators=allowed)
        if not path:
            return None
        legs = self.nav.legs(path)
        route = []
        lift_kinds = ('elevator_cabin', 'elevator_landing')
        for i, leg in enumerate(legs):
            if leg[0] == 'ride':
                route.append(leg)
                continue
            nodes = list(leg[1])
            # a drive leg into an elevator stops on the ring: the ride step approaches the landing itself.
            # Wait outside the landing zone (LANDING_CLEAR_R), one ring node before the one in front of the
            # landing: robots leaving the elevator drive out over that node, and a robot waiting on it blocked
            # them (and itself) for good. A leg that starts in the zone steps out of it first.
            if i + 1 < len(legs) and legs[i + 1][0] == 'ride':
                land = 'F%d:%s:L' % (legs[i + 1][2], legs[i + 1][1])
                while nodes and self.nav.nodes[nodes[-1]]['kind'] in lift_kinds:
                    nodes.pop()
                while len(nodes) >= 2 and self.near_landing(nodes[-1], land):
                    nodes.pop()
                if not nodes or self.near_landing(nodes[-1], land):
                    frm = nodes[-1] if nodes else leg[1][0]
                    spot = self.wait_spot(bot, land, frm)
                    nodes = (self.nav.plan(frm, spot)[0] or []) if spot else []
            # a drive leg out of an elevator starts at the landing where the robot alighted
            if i > 0 and legs[i - 1][0] == 'ride':
                _, eid, f0, f1, cab0, cab1 = legs[i - 1]
                while nodes and self.nav.nodes[nodes[0]]['kind'] in lift_kinds:
                    nodes.pop(0)
                nodes.insert(0, 'F%d:%s:L' % (f1, eid))
            if len(nodes) >= 2:
                route.append(('drive', nodes))
        return route

    def cabin_of(self, bot):
        """The elevator whose cabin the robot stands in (on its current floor), else None."""
        s = bot.status
        for eid in self.lifts:
            n = self.nav.nodes.get('F%d:%s:CAB' % (bot.floor, eid))
            if n and s and math.hypot(s.get('x', 0.0) - n['x'], s.get('y', 0.0) - n['y']) < 0.9:
                return eid
        return None

    def start_route(self, bot, goal, t):
        # A re-plan can interrupt a ride: never keep a stale claim on an elevator (the robot would queue for
        # an elevator it still owns, and everybody else would wait behind it forever).
        inside = self.cabin_of(bot)
        for lift in self.lifts.values():
            if bot.name in lift.queue:
                lift.queue.remove(bot.name)
            if lift.owner == bot.name and lift.id != inside:
                lift.owner = None
        route = self.plan_route(bot, goal)
        if route is None:
            return False
        if inside and not (route and route[0][0] == 'ride' and route[0][1] == inside):
            # standing in a cabin but not riding on: open the doors and leave it first
            if route and route[0][0] == 'drive':
                nodes = list(route[0][1])
                while len(nodes) > 1 and self.nav.nodes[nodes[0]]['kind'] == 'elevator_cabin':
                    nodes.pop(0)
                route = ([('drive', nodes)] if len(nodes) >= 2 else []) + list(route[1:])
            route = [('exit', inside, bot.floor)] + list(route)
        bot.route = route
        bot.ri = 0
        bot.step = None
        bot.goal = goal
        bot.arrived = False
        return True

    def send_goto(self, bot, nodes, kind='drive', speed=None, label=None):
        """One leg along ``nodes``, never a degenerate one: points closer than MIN_LEG_M to the one before are
        dropped; a single point left is driven to from the robot's pose, and a robot already on it counts as
        arrived (no goto: the robot cannot follow a one-point path; an older leg it still drives is cancelled)."""
        seq = []
        for n in nodes:
            if seq and self.node_dist(seq[-1], n) < MIN_LEG_M:
                seq[-1] = n                  # keep the later one: the last node is the target
            else:
                seq.append(n)
        last = self.nav.nodes[seq[-1]]
        pts = [[round(self.nav.nodes[n]['x'], 3), round(self.nav.nodes[n]['y'], 3)] for n in seq]
        lanes = self.nav.lanes(seq) if kind == 'drive' else [0.0] * len(seq)
        if len(seq) < 2:
            x, y = bot.status.get('x', 0.0), bot.status.get('y', 0.0)
            if math.hypot(last['x'] - x, last['y'] - y) < MIN_LEG_M:
                self.send(dict(t='cancel', to=bot.name))
                bot.expect = None
                bot.arrived = True
                return
            pts.insert(0, [round(x, 3), round(y, 3)])
            lanes = [0.0, 0.0]
        bot.seq += 1
        bot.leg_t = self.t
        heading = last.get('heading')
        if kind == 'drive' and last['kind'] == 'dock':
            kind = 'dock'
        job = bot.task.id if bot.task else 0
        msg = dict(t='goto', to=bot.name, job=job, leg=bot.seq, pts=pts, lanes=[round(x, 2) for x in lanes],
                   floor=last['floor'], final_heading=heading, kind=kind,
                   speed=speed or (0.5 if self.night else 0.9),
                   label=label or (bot.task.label if bot.task else ('To dock' if bot.mode == 'to_dock' else '')))
        bot.expect = (job, bot.seq)
        bot.arrived = False
        self.send(msg)

    # ------------------------------------------------------------------ route execution
    def advance(self, bot, t):
        """Drive the current route item. Returns True when the whole route is done."""
        if bot.ri >= len(bot.route):
            return True
        item = bot.route[bot.ri]
        if item[0] == 'drive':
            if bot.step is None:
                nodes = item[1]
                if len(nodes) == 1:
                    nodes = [self.nav.nearest(bot.status.get('x', 0), bot.status.get('y', 0), bot.floor), nodes[0]]
                self.send_goto(bot, nodes)
                bot.step = 'driving'
            elif bot.step == 'driving' and bot.arrived:
                bot.ri += 1
                bot.step = None
                bot.penalties = None
            elif bot.step == 'driving' and bot.status.get('blocked_s', 0) > BLOCKED_REPLAN_S \
                    and t - bot.last_replan > 15.0:
                bot.last_replan = t
                other = self.blocking_robot(bot)
                if other is not None and other.mode == 'parked':
                    other = None             # parked for the alarm: it will not move, go around it like an obstacle
                if other is not None and other.step == 'queue':
                    # a robot waiting for an elevator stands in the lane: it waits somewhere else (a doorway)
                    if self.push_aside(other, bot, t):
                        self.event('%s waits aside for the elevator to let %s pass' % (other.name, bot.name), 'elevator')
                # a robot on its way into an elevator makes room itself (approach step): do not both back off
                elif other is not None and other.step not in RIDE_STEPS and bot.name > other.name:
                    path = self.side_path(bot, other)
                    if path:
                        self.event('%s gives way to %s' % (bot.name, other.name), 'task')
                        self.send_goto(bot, path, label='Giving way')
                        bot.step = 'yield'
                        bot.yield_until = None
                elif other is None:
                    # a person or an obstacle: look for another way around it (in an alarm once, then park here)
                    if self.alarm and bot.mode == 'to_park' and bot.alarm_replans:
                        self.event('%s blocked on its way to park - parks where it is' % bot.name, 'alarm')
                        self.park_here(bot)
                        return False
                    e = self.edge_near(bot)
                    if e is not None:
                        bot.alarm_replans += 1 if self.alarm else 0
                        bot.penalties = {(e['a'], e['b']): 60.0}
                        self.event('%s blocked for %.0f s - trying another way' % (bot.name, bot.status.get('blocked_s', 0)),
                                   'task')
                        self.start_route(bot, bot.goal, t)
            elif bot.step == 'yield':
                if bot.arrived and bot.yield_until is None:
                    bot.yield_until = t + 7.0
                timed_out = bot.yield_until is None and t - bot.last_replan > 20.0
                if (bot.yield_until is not None and t >= bot.yield_until) or timed_out:
                    bot.yield_until = None
                    bot.last_replan = t
                    self.start_route(bot, bot.goal, t)
            return False
        if item[0] == 'exit':
            return self.advance_exit(bot, item, t)
        # ride: ('ride', eid, f0, f1, cab0, cab1)
        _, eid, f0, f1, cab0, cab1 = item
        lift = self.lifts[eid]
        land0 = 'F%d:%s:L' % (f0, eid)
        if bot.step is None:
            if self.cabin_of(bot) == eid:
                # (re-)planned while standing in this cabin: ride on from here
                if bot.name in lift.queue:
                    lift.queue.remove(bot.name)
                lift.owner = bot.name
                self.send(dict(t='call', to=eid, floor=f1, by=bot.name), protocol.ELEV)
                self.send(dict(t='screen', to=bot.name, text='Riding %s to floor %d' % (eid, f1), icon='riding'))
                bot.step = 'riding'
                bot.ride_t = t
                bot.call_t = t
                return False
            if lift.owner == bot.name:
                lift.owner = None            # a claim left over from an interrupted ride: queue like everybody
            if self.alarm:
                # no elevator rides in an alarm: a robot on its way to park parks on this floor instead
                if bot.mode != 'to_park':
                    return False
                bot.route = bot.route[:bot.ri]
                return True
            if bot.name not in lift.queue:
                lift.queue.append(bot.name)
            bot.step = 'queue'
            bot.wait_node = self.nav.nearest(bot.status.get('x', 0), bot.status.get('y', 0), bot.floor)
            self.send(dict(t='screen', to=bot.name, text='Waiting for %s' % eid, icon='elevator'))
        if bot.step == 'queue':
            if bot.name not in lift.queue:
                lift.queue.append(bot.name)  # never wait outside the queue (the queues were reset)
            if not lift.in_service:
                # switched off (E2 in a power cut): plan again with the elevators that still run
                if t - bot.last_replan > 10.0:
                    bot.last_replan = t
                    self.start_route(bot, bot.goal, t)
                return False
            if lift.owner is None and lift.queue[0] == bot.name:
                if self.landing_clear(bot, land0):
                    lift.queue.pop(0)
                    lift.owner = bot.name
                    self.send(dict(t='call', to=eid, floor=f0, by=bot.name), protocol.ELEV)
                    self.approach_landing(bot, land0, eid)
                    bot.step = 'approach'
                    bot.hold_t = bot.call_t = bot.own_t = t
                else:
                    self.clear_landing(bot, land0, t)
            return False
        if bot.step in ('approach', 'approach_yield') and t - bot.own_t > 3 * APPROACH_GIVE_UP_S:
            # making room again and again: let the others have the elevator first
            self.event('%s gives up waiting for %s on floor %d - queues again' % (bot.name, eid, f0), 'elevator')
            self.back_out(bot, lift, eid, land0, t)
            return False
        if bot.step == 'approach_yield':
            # made room for a robot coming out of the elevator: try again
            if bot.arrived and bot.yield_until is None:
                bot.yield_until = t + 5.0
            if (bot.yield_until is not None and t >= bot.yield_until) or t - bot.hold_t > 25.0:
                bot.yield_until = None
                self.send(dict(t='call', to=eid, floor=f0, by=bot.name), protocol.ELEV)
                self.approach_landing(bot, land0, eid)
                bot.step = 'approach'
                bot.hold_t = t
            return False
        if bot.step == 'approach':
            if not bot.arrived and bot.status.get('blocked_s', 0) > APPROACH_YIELD_S \
                    and t - max(bot.hold_t, bot.room_t) > 6.0:
                # every 6 s, also when no spot is found (room_t, not hold_t: the give-up below counts from hold_t)
                bot.room_t = t
                other = self.blocking_robot(bot)
                if other is not None and other.step == 'queue':
                    # a robot waiting in a queue stands on the way to the landing: it waits aside, we keep going
                    if self.push_aside(other, bot, t):
                        self.event('%s waits aside: %s needs the way to %s' % (other.name, bot.name, eid), 'elevator')
                    other = None
                path = self.side_path(bot, other) if other is not None else None
                if path:
                    self.event('%s makes room for %s at %s' % (bot.name, other.name, eid), 'elevator')
                    self.send_goto(bot, path, label='Making room')
                    bot.step = 'approach_yield'
                    bot.yield_until = None
                    bot.hold_t = t
                    return False
            if bot.arrived and lift.at(f0):
                self.send(dict(t='hold', to=eid, s=20), protocol.ELEV)
                self.send_goto(bot, [land0, cab0], kind='board', speed=0.3, label='Boarding %s' % eid)
                bot.step = 'boarding'
                bot.hold_t = t
            elif t - bot.hold_t > APPROACH_GIVE_UP_S:
                # the elevator never came, or the robot never got to the landing: free it, wait outside, queue again
                self.event('%s gives up waiting for %s on floor %d - queues again' % (bot.name, eid, f0), 'elevator')
                self.back_out(bot, lift, eid, land0, t)
            elif not bot.arrived and bot.expect and t - bot.leg_t > 6.0 and bot.status.get('leg') != bot.expect[1]:
                self.approach_landing(bot, land0, eid)    # the robot did not take the leg to the landing: again
            elif bot.arrived and not lift.status.get('moving') and t - bot.call_t > 4.0 and (
                    lift.status.get('doors') in ('closed', 'closing', 'blocked') or lift.status.get('floor') not in (None, f0)):
                # the doors closed again before we got here (or stopped on an obstruction), or the cabin stands
                # (open) on another floor: call again
                bot.call_t = t
                self.send(dict(t='call', to=eid, floor=f0, by=bot.name), protocol.ELEV)
            return False
        if bot.step == 'boarding':
            if not bot.arrived and (bot.status.get('blocked_s', 0) > BOARD_GIVE_UP_S or t - bot.leg_t > 3 * BOARD_GIVE_UP_S):
                # something stands in the cabin or the doorway: back out, free the elevator, queue again
                self.event('%s cannot board %s (blocked %.0f s) - backing out and retrying'
                           % (bot.name, eid, bot.status.get('blocked_s', 0)), 'elevator')
                self.back_out(bot, lift, eid, land0, t)
                return False
            if not bot.arrived and t - bot.hold_t > 6.0:
                bot.hold_t = t
                self.send(dict(t='hold', to=eid, s=20), protocol.ELEV)   # keep the doors open while boarding
            if bot.arrived:
                self.send(dict(t='call', to=eid, floor=f1, by=bot.name), protocol.ELEV)
                bot.step = 'riding'
                bot.ride_t = t
                self.send(dict(t='screen', to=bot.name, text='Riding %s to floor %d' % (eid, f1), icon='riding'))
            return False
        if bot.step == 'retreat':
            if bot.arrived or t - bot.hold_t > 30.0:
                bot.step = None          # out of the landing zone again: queue for the elevator again
            return False
        if bot.step == 'riding':
            # out at the target floor; recalled to the ground floor (fire, E2 in a power cut): out there
            fa = f1 if lift.at(f1) else (0 if self.recalled(lift) else None)
            if fa is not None and t - bot.ride_t > 1.0:
                self.send(dict(t='hold', to=eid, s=20), protocol.ELEV)
                self.send_goto(bot, ['F%d:%s:CAB' % (fa, eid), 'F%d:%s:L' % (fa, eid)], kind='alight', speed=0.3,
                               label='Leaving %s' % eid)
                bot.step = 'alighting'
                bot.hold_t = t
            elif not lift.status.get('moving') and lift.status.get('floor') != f1 and t - getattr(bot, 'call_t', 0) > 6.0:
                bot.call_t = t
                self.send(dict(t='call', to=eid, floor=f1, by=bot.name), protocol.ELEV)
            return False
        if bot.step == 'alighting':
            if not bot.arrived and t - bot.hold_t > 6.0:
                bot.hold_t = t
                self.send(dict(t='hold', to=eid, s=20), protocol.ELEV)
            if not bot.arrived and bot.status.get('blocked_s', 0) > APPROACH_YIELD_S:
                self.make_way(bot, t)        # a robot waiting in the way out pulls aside
            if bot.arrived:
                if lift.owner == bot.name:
                    lift.owner = None
                self.send(dict(t='doors', to=eid, open=False), protocol.ELEV)
                bot.ri += 1
                bot.step = None
                if bot.floor != f1:
                    self.off_plan(bot, t)    # recalled to the ground floor (also mid-alight): out there
            return False
        return False

    def landing_clear(self, bot, land):
        """No other robot on or right in front of this landing (one that just came out of the elevator)."""
        n = self.nav.nodes[land]
        for b in self.bots.values():
            if b is bot or not b.status or b.floor != n['floor']:
                continue
            # LANDING_CLEAR_R: the landing and the approach between the fins, not the ring lanes beside it
            if math.hypot(b.status.get('x', 0.0) - n['x'], b.status.get('y', 0.0) - n['y']) < LANDING_CLEAR_R:
                return False
        return True

    def approach_landing(self, bot, land, eid):
        """Drive from where the robot waits to the landing along the graph (not straight past the fins)."""
        start = self.nav.nearest(bot.status.get('x', 0), bot.status.get('y', 0), bot.floor)
        path, _ = self.nav.plan(start, land)
        nodes = list(path) if path and len(path) >= 2 else [start, land]
        self.send_goto(bot, nodes, label='To elevator %s' % eid)

    def advance_exit(self, bot, item, t):
        """('exit', eid, floor): leave the cabin the robot stands in (after a re-plan inside it)."""
        _, eid, fl = item
        lift = self.lifts[eid]
        if bot.step is None:
            lift.owner = bot.name
            self.send(dict(t='call', to=eid, floor=fl, by=bot.name), protocol.ELEV)   # opens the doors here
            bot.step = 'exit_wait'
            bot.call_t = t
        elif bot.step == 'exit_wait':
            fa = fl if lift.at(fl) else (0 if self.recalled(lift) else None)
            if fa is not None:
                self.send(dict(t='hold', to=eid, s=20), protocol.ELEV)
                self.send_goto(bot, ['F%d:%s:CAB' % (fa, eid), 'F%d:%s:L' % (fa, eid)], kind='alight', speed=0.3,
                               label='Leaving %s' % eid)
                bot.step = 'exit_out'
                bot.hold_t = t
            elif t - bot.call_t > 6.0:
                bot.call_t = t
                self.send(dict(t='call', to=eid, floor=fl, by=bot.name), protocol.ELEV)
        elif bot.step == 'exit_out':
            if not bot.arrived and t - bot.hold_t > 6.0:
                bot.hold_t = t
                self.send(dict(t='hold', to=eid, s=20), protocol.ELEV)
            if not bot.arrived and bot.status.get('blocked_s', 0) > APPROACH_YIELD_S:
                self.make_way(bot, t)
            if bot.arrived:
                if lift.owner == bot.name:
                    lift.owner = None
                self.send(dict(t='doors', to=eid, open=False), protocol.ELEV)
                bot.ri += 1
                bot.step = None
                if bot.floor != fl:
                    self.off_plan(bot, t)
        return False

    def recalled(self, lift):
        """Out of service on the ground floor with its doors open (fire recall, E2 in a power cut): get out there."""
        return lift.status.get('mode') in ('fire', 'out_of_service') and lift.at(0)

    def back_out(self, bot, lift, eid, land, t):
        """Give the elevator up: free it, wait outside the landing zone again (where the robot waited before) and
        queue again. From the doorway or the cabin the robot first backs out over the landing, and in the landing zone
        it leaves slowly on the centreline (an elevator manoeuvre); an owner that gives up out on the ring drives to
        the wait spot as on any other leg (keeps right, so it can pass the robot that held it up)."""
        if lift.owner == bot.name:
            lift.owner = None
            self.send(dict(t='doors', to=eid, open=False), protocol.ELEV)
        x, y = bot.status.get('x', 0.0), bot.status.get('y', 0.0)
        L = self.nav.nodes[land]
        cab = self.nav.nodes['F%d:%s:CAB' % (L['floor'], eid)]
        past = math.hypot(x - cab['x'], y - cab['y']) < math.hypot(L['x'] - cab['x'], L['y'] - cab['y'])
        frm = land if past else self.nav.nearest(x, y, bot.floor)
        spot = self.wait_spot(bot, land, land)
        path = self.nav.plan(frm, spot)[0] if spot else None
        if past or math.hypot(x - L['x'], y - L['y']) < LANDING_CLEAR_R + 0.3:
            self.send_goto(bot, path or [frm], kind='alight', speed=0.3, label='Waiting for %s' % eid)
        else:
            self.send_goto(bot, path or [frm], label='Waiting for %s' % eid)
        bot.step = 'retreat'
        bot.hold_t = t

    def wait_spot(self, bot, land, frm):
        """Where to wait for the elevator of ``land`` outside its landing zone: a free ring node next to it (where
        the robot waited before on a tie), else a door stop; the closest to node ``frm``."""
        L, f = self.nav.nodes[land], self.nav.nodes[frm]
        best = None
        for n in self.nav.nodes.values():
            if n['floor'] != L['floor'] or n['kind'] not in ('ring', 'door'):
                continue
            d = math.hypot(n['x'] - L['x'], n['y'] - L['y'])
            if d < LANDING_CLEAR_R + 0.3 or d > 3.5:
                continue
            key = (self.node_claimed(n['id'], bot) or self.robot_near(n['id'], bot), n['kind'] != 'ring',
                   round(math.hypot(n['x'] - f['x'], n['y'] - f['y']), 1), n['id'] != bot.wait_node)
            if best is None or key < best[0]:
                best = (key, n['id'])
        return best[1] if best else None

    def clear_landing(self, bot, land, t):
        """The head of a queue waits for its landing zone to clear: robots that only wait there themselves (queued,
        or stopped short of their wait node) pull aside, so the queue never freezes."""
        n = self.nav.nodes[land]
        for b in self.bots.values():
            if b is bot or b.step != 'queue' or not b.status or b.floor != n['floor']:
                continue
            if math.hypot(b.status.get('x', 0.0) - n['x'], b.status.get('y', 0.0) - n['y']) < LANDING_CLEAR_R \
                    and self.push_aside(b, bot, t):
                self.event('%s waits aside: %s needs the landing' % (b.name, bot.name), 'elevator')

    def push_aside(self, b, other, t):
        """``b`` only waits where ``other`` has to pass: it waits in a nearby spot instead (keeps its step)."""
        if t - b.aside_t < 10.0 or b.mode == 'parked':
            return False
        b.aside_t = t                        # also when there is no spot: side_path is not run again on every step
        path = self.side_path(b, other)
        if not path:
            return False
        self.send_goto(b, path, label=b.status.get('label'))
        return True

    def make_way(self, bot, t):
        """A robot getting out of an elevator is blocked: the robot in its way pulls aside if it only waits there
        (queued, idle) or is on its way somewhere (it gives way, then plans again)."""
        other = self.blocking_robot(bot)
        if other is None or other.mode == 'parked' or other.step not in (None, 'queue', 'driving') \
                or t - other.aside_t < 10.0:
            return
        if other.step != 'driving':
            if self.push_aside(other, bot, t):
                self.event('%s makes way for %s getting out of the elevator' % (other.name, bot.name), 'elevator')
            return
        other.aside_t = t                    # also when there is no spot: tried again in 10 s, not on every step
        path = self.side_path(other, bot)
        if path:
            other.last_replan = t
            self.event('%s gives way to %s getting out of the elevator' % (other.name, bot.name), 'elevator')
            self.send_goto(other, path, label='Giving way')
            other.step = 'yield'
            other.yield_until = None

    def off_plan(self, bot, t):
        """Out of an elevator on another floor than planned (recalled to the ground floor): the rest of the route
        starts upstairs, so plan it again from here, or give the route (and the task) up."""
        if bot.ri >= len(bot.route) or self.start_route(bot, bot.goal, t):
            return
        if bot.task:
            self.give_back(bot)
        bot.route, bot.ri, bot.step = [], 0, None
        bot.mode = 'idle'
        bot.idle_since = t

    # ------------------------------------------------------------------ traffic helpers
    def one_way_blocks(self, start, goal):
        """Doors that must not be used: in through the entry door, out through the exit door."""
        blocked = set()
        for ow in self.c.pois.get('one_way', {}).values():
            inside = set(ow['nodes'])
            if goal in inside and start not in inside:
                blocked.add(ow['exit'])
            elif start in inside and goal not in inside:
                blocked.add(ow['entry'])
        return blocked

    def release_claims(self, bot):
        """A station slot stays claimed until its robot has really left it (4 m away)."""
        s = bot.status
        for attr in ('claim', 'claim_drop'):
            node = getattr(bot, attr)
            if node is None:
                continue
            busy_here = (attr == 'claim' and bot.phase in ('to_pickup', 'loading')) or \
                        (attr == 'claim_drop' and bot.phase in ('to_dropoff', 'unloading'))
            if busy_here:
                continue
            n = self.nav.nodes.get(node)
            if n is None or n['floor'] != bot.floor or math.hypot(n['x'] - s.get('x', 0), n['y'] - s.get('y', 0)) > 4.0:
                setattr(bot, attr, None)

    def blocking_robot(self, bot):
        """Another robot standing within 2.5 m in front of ``bot`` on the same floor."""
        s = bot.status
        hx, hy = math.cos(s.get('yaw', 0.0)), math.sin(s.get('yaw', 0.0))
        best = None
        for o in self.bots.values():
            if o is bot or not o.status or o.floor != bot.floor:
                continue
            dx, dy = o.status.get('x', 0) - s.get('x', 0), o.status.get('y', 0) - s.get('y', 0)
            d = math.hypot(dx, dy)
            if d < 2.5 and (dx * hx + dy * hy) > -0.2 and (best is None or d < best[0]):
                best = (d, o)
        return best[1] if best else None

    def side_node(self, bot, other):
        path = self.side_path(bot, other)
        return path[-1] if path else None

    def side_path(self, bot, other):
        """The way to a nearby spot to pull into (door stops first), away from the other robot and outside every
        landing zone (the node in front of a landing is the way out of the elevator). It follows the graph from
        the robot's own side: never towards, through or past the other robot, nor through a locked fire door (a
        straight line to the nearest node led some robots back into the one they made way for)."""
        s, o = bot.status, other.status
        x, y, ox, oy = s.get('x', 0.0), s.get('y', 0.0), o.get('x', 0.0), o.get('y', 0.0)
        same = other.floor == bot.floor
        robots = [(b.status.get('x', 0.0), b.status.get('y', 0.0)) for b in self.bots.values()
                  if b is not bot and b.status and b.floor == bot.floor]       # the other one and any third

        def passes(ax, ay, bx, by, lead):
            """Driving a -> b leads past a robot (it stands on that line more than ``lead`` m ahead)."""
            for p in robots:
                u, _, d = geom.project_on_segment(p, (ax, ay), (bx, by))
                if d < 0.6 and u * math.hypot(bx - ax, by - ay) > lead:
                    return True
            return False
        blocked = {n['id'] for n in self.nav.nodes.values() if n['floor'] == bot.floor and
                   any(math.hypot(n['x'] - px, n['y'] - py) < 0.6 for px, py in robots)}
        blocked_edges = set(self.fire_edges) if self.fire_alarm() else set()
        for e in self.nav.edges:
            a, b = self.nav.nodes[e['a']], self.nav.nodes[e['b']]
            if a['floor'] == bot.floor == b['floor']:
                for p in robots:
                    u, _, d = geom.project_on_segment(p, (a['x'], a['y']), (b['x'], b['y']))
                    if d < 0.5 and 0.0 < u < 1.0:
                        blocked_edges.add((e['a'], e['b']))   # a robot stands on this edge
        # first nodes: the ends of the edge the robot is on; standing at a node, every neighbour of it
        seeds = {}
        e = self.edge_near(bot)
        near = self.nav.nearest(x, y, bot.floor)
        firsts = ([e['a'], e['b']] if e else []) + [near]
        if math.hypot(self.nav.nodes[near]['x'] - x, self.nav.nodes[near]['y'] - y) < 0.6:
            firsts += [nb for nb, ed in self.nav.neighbours(near) if ed['kind'] != 'elevator']
        for nid in firsts:
            n = self.nav.nodes[nid]
            if n['floor'] == bot.floor and nid not in blocked and not passes(x, y, n['x'], n['y'], 0.2):
                seeds[nid] = math.hypot(n['x'] - x, n['y'] - y)
        came = {}
        costs = self.nav.costs_from(seeds, blocked_nodes=blocked, blocked_edges=blocked_edges, allow_outdoor=bot.outdoor,
                                    allowed_elevators=set(), came=came) if seeds else {}
        ahead = self.route_ahead(other)      # better not where the other robot is going
        best = None
        for nid, cost in costs.items():
            n = self.nav.nodes[nid]
            if n['kind'] not in ('door', 'room', 'ring', 'corridor', 'dock') or cost > 8.0:
                continue
            db = math.hypot(n['x'] - x, n['y'] - y)
            do = math.hypot(n['x'] - ox, n['y'] - oy) if same else 99.0
            if 0.6 < db < 6.0 and do > 1.6 and not self.node_claimed(nid, bot) and not self.robot_near(nid, bot) \
                    and not self.near_landing(nid, r=LANDING_CLEAR_R + 0.3):
                key = (nid in ahead, cost + (0.0 if n['kind'] == 'door' else 1.5))
                if best is None or key < best[0]:
                    best = (key, nid)
        if best is None:
            return None
        path = [best[1]]
        while path[-1] in came:
            path.append(came[path[-1]])
        return path[::-1]

    def route_ahead(self, b):
        """The nodes of the drive leg ``b`` drives now (or right after getting out of an elevator)."""
        items = b.route[b.ri:b.ri + 2] if b.route else []
        if b.step in ('alighting', 'exit_out'):
            items = items[1:]
        elif b.step not in ('driving', None):
            return set()
        return set(items[0][1]) if items and items[0][0] == 'drive' else set()

    def node_dist(self, a, b):
        na, nb = self.nav.nodes[a], self.nav.nodes[b]
        return math.hypot(na['x'] - nb['x'], na['y'] - nb['y'])

    def near_landing(self, node, land=None, r=LANDING_CLEAR_R):
        """``node`` lies within ``r`` of the landing ``land`` (default: of any elevator landing on its floor)."""
        n = self.nav.nodes[node]
        for lid in ([land] if land else ['F%d:%s:L' % (n['floor'], eid) for eid in self.lifts]):
            L = self.nav.nodes.get(lid)
            if L and L['floor'] == n['floor'] and math.hypot(n['x'] - L['x'], n['y'] - L['y']) < r:
                return True
        return False

    def robot_near(self, node, me=None, r=0.8):
        """Another robot stands within ``r`` of ``node``."""
        n = self.nav.nodes[node]
        return any(b is not me and b.status and b.floor == n['floor'] and
                   math.hypot(b.status.get('x', 0.0) - n['x'], b.status.get('y', 0.0) - n['y']) < r
                   for b in self.bots.values())

    def edge_near(self, bot):
        s = bot.status
        best = None
        for e in self.nav.edges:
            a, b = self.nav.nodes[e['a']], self.nav.nodes[e['b']]
            if a['floor'] != bot.floor or b['floor'] != bot.floor:
                continue
            ax, ay, bx, by = a['x'], a['y'], b['x'], b['y']
            px, py = s.get('x', 0), s.get('y', 0)
            vx, vy = bx - ax, by - ay
            L2 = vx * vx + vy * vy or 1e-9
            u = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / L2))
            d = math.hypot(px - (ax + u * vx), py - (ay + u * vy))
            if best is None or d < best[0]:
                best = (d, e)
        return best[1] if best and best[0] < 1.5 else None

    def node_claimed(self, node, me=None):
        if self.park_spots.get(node, me.name if me else None) != (me.name if me else None):
            return True                      # another robot's park spot (alarm)
        return any(node in (b.claim, b.claim_drop) for b in self.bots.values() if b is not me)

    def free_slot(self, node, near=None):
        """The station slot to send a robot to: the node itself or one of its alternatives."""
        slots = [node]
        if node == self.c.pois.get('kitchen'):
            slots = list(self.c.pois.get('kitchen_slots', [node]))
        free = [s for s in slots if not self.node_claimed(s)]
        if not free:
            return None
        if near is not None:
            nx, ny = near
            free.sort(key=lambda s: math.hypot(self.nav.nodes[s]['x'] - nx, self.nav.nodes[s]['y'] - ny))
        return free[0]

    # ------------------------------------------------------------------ task flow
    def assign(self, t):
        queued = sorted([tk for tk in self.tasks if tk.state == 'queued'], key=lambda tk: (tk.priority, tk.created_sim))
        if not queued or self.alarm:
            return
        for task in queued:
            # one robot per counter slot: wait in the queue until a slot of the pickup station is free
            slot = self.free_slot(task.origin_node)
            if slot is None:
                continue
            cands = []
            for b in self.bots.values():
                if b.outdoor != task.outdoor or b.task is not None or b.mode in ('parked', 'to_park'):
                    continue
                if b.step in RIDE_STEPS:
                    continue                 # on its way home but in an elevator: take it after the ride
                if b.mode == 'to_dock' and b.route and b.ri < len(b.route) and b.route[b.ri][0] in ('ride', 'exit'):
                    continue                 # about to queue for or leave an elevator
                if t - b.seen > OFFLINE_S or b.soc < ASSIGN_MIN_SOC:
                    continue
                s = b.status
                start = self.nav.nearest(s.get('x', 0.0), s.get('y', 0.0), b.floor)
                path, cost = self.nav.plan(start, slot, allow_outdoor=b.outdoor,
                                           allowed_elevators=None if self.power_ok else {'E1'})
                if path is None:
                    continue
                cands.append((cost - 20.0 * b.soc, b, cost))
            if not cands:
                continue
            _, bot, cost = min(cands, key=lambda c: c[0])
            task.state = 'assigned'
            task.robot = bot.name
            task.assigned_sim = t
            task.eta_s = cost / 0.8
            task.pick_node = slot
            bot.task = task
            bot.mode = 'task'
            bot.phase = 'to_pickup'
            bot.claim = slot
            if not self.start_route(bot, slot, t):
                task.state = 'queued'
                task.robot = None
                bot.task = None
                bot.mode = 'idle'
                bot.claim = None
                continue
            task.state = 'to_pickup'
            self.publish_task(task)
            self.send(dict(t='screen', to=bot.name, text=task.label, icon=task.payload))

    def run_bot(self, bot, t):
        if not bot.status or t - bot.seen > OFFLINE_S:
            return
        self.release_claims(bot)
        if bot.mode == 'task' and bot.task:
            task = bot.task
            if bot.phase in ('to_pickup', 'to_dropoff'):
                if self.advance(bot, t):
                    if bot.phase == 'to_pickup':
                        bot.phase = 'loading'
                        task.state = 'loading'
                        bot.wait_until = t + LOAD_S.get(task.kind, 4.0)
                        self.send(dict(t='payload', to=bot.name, action='load', item=task.payload,
                                       temp=70.0 if task.kind == 'meal' else None))
                    else:
                        bot.phase = 'unloading'
                        task.state = 'unloading'
                        bot.wait_until = t + LOAD_S.get(task.kind, 4.0)
                    self.publish_task(task)
                elif bot.ri < len(bot.route):
                    remaining = sum(self.nav.path_length(item[1]) for item in bot.route[bot.ri:] if item[0] == 'drive')
                    task.eta_s = remaining / 0.8 + 25.0 * sum(1 for item in bot.route[bot.ri:] if item[0] == 'ride')
            elif bot.phase == 'loading' and t >= bot.wait_until:
                bot.phase = 'to_dropoff'
                task.state = 'to_dropoff'
                bot.claim_drop = task.dest_node
                if not self.start_route(bot, task.dest_node, t):
                    self.fail(bot, task, t, 'no route to %s' % task.dest)
                    return
                self.publish_task(task)
            elif bot.phase == 'unloading' and t >= bot.wait_until:
                self.finish(bot, task, t)
        elif bot.mode == 'to_dock':
            if self.advance(bot, t):
                bot.mode = 'charging'
        elif bot.mode == 'to_park':
            if self.advance(bot, t):
                if bot.park_after and self.alarm:
                    bot.park_after = False
                    self.send_to_park(bot, t)      # out of the elevator: now a spot on this floor
                else:
                    # parked; or the alarm ended while it was still getting out of an elevator: carry on
                    bot.park_after = False
                    bot.mode = 'parked' if self.alarm else 'idle'
                    bot.idle_since = t - IDLE_RETURN_S + 3.0
        elif bot.mode in ('idle', 'charging'):
            if bot.mode == 'charging' and bot.soc >= FULL_SOC:
                bot.mode = 'idle'
                bot.idle_since = t
            at_home = self.nav.nearest(bot.status.get('x', 0), bot.status.get('y', 0), bot.floor) == bot.dock
            if bot.mode == 'idle' and not at_home and not self.alarm and t - bot.idle_since > IDLE_RETURN_S and bot.dock:
                if self.start_route(bot, bot.dock, t):
                    bot.mode = 'to_dock'
            elif bot.mode == 'idle' and at_home:
                bot.mode = 'charging'
        # low battery: go charging after the current task
        if bot.mode == 'idle' and bot.soc < LOW_SOC and bot.dock and not self.alarm:
            if self.start_route(bot, bot.dock, t):
                bot.mode = 'to_dock'
                self.event('%s battery %.0f %% - going to charge' % (bot.name, bot.soc * 100), 'task')

    def finish(self, bot, task, t):
        task.state = 'done'
        task.done_sim = t
        self.send(dict(t='payload', to=bot.name, action='unload', item=task.payload))
        self.tasks.remove(task)
        self.done.insert(0, task)
        del self.done[60:]
        dur = (t - task.created_sim) / 60.0
        self.durations.append(dur)
        del self.durations[:-200]
        if t <= task.deadline_sim:
            self.on_time += 1
        self.kpi['deliveries_today'] += 1
        self.publish_task(task)
        bot.task = None
        bot.mode = 'idle'
        bot.phase = None
        bot.idle_since = t
        bot.claim = None
        if task.kind == 'parcel' and task.chain:
            flats = [r for r in self.c.data['rooms'] if r['kind'] in ('apartment', 'lab_apartment') and r['nav']]
            for k in range(int(task.chain)):
                r = flats[(task.id * 7 + k * 5) % len(flats)]
                self.add(Task('parcel', self.c.pois['reception'], r['nav'], 'Parcel to %s' % self.sched.room_label(r['id']),
                              origin_room='H-0-FOYER', dest_room=r['id'], created=self.clock, created_sim=t))

    def fail(self, bot, task, t, why):
        task.state = 'failed'
        self.tasks.remove(task)
        self.done.insert(0, task)
        self.publish_task(task)
        self.event('Task #%d failed: %s' % (task.id, why), 'task')
        bot.task = None
        bot.mode = 'idle'
        bot.idle_since = t
        bot.claim = None
        bot.claim_drop = None

    # ------------------------------------------------------------------ alarm
    def fire_alarm(self):
        return bool(self.alarm) and self.alarm.get('kind', 'fire') == 'fire'

    def give_back(self, b):
        """Put the robot's task back into the queue."""
        b.task.state = 'queued'
        b.task.robot = None
        self.publish_task(b.task)
        b.task = None
        b.phase = None
        b.claim = b.claim_drop = None

    def start_alarm(self, m, t):
        self.alarm = m
        self.send(dict(t='mode', to='*', mode='alarm'))
        # one robot per park spot; a robot already standing on a door stop or its dock keeps that one
        self.park_spots = {}
        for b in self.bots.values():
            if b.status:
                x, y = b.status.get('x', 0.0), b.status.get('y', 0.0)
                nid = self.nav.nearest(x, y, b.floor)
                n = self.nav.nodes[nid]
                if (n['kind'] == 'door' or nid == b.dock) and math.hypot(n['x'] - x, n['y'] - y) < 0.4:
                    self.park_spots.setdefault(nid, b.name)
        for b in self.bots.values():
            b.claim = None
            b.claim_drop = None
            b.alarm_replans = 0
            if b.task:
                self.give_back(b)            # every task goes back to the queue: the robots park
            item = b.route[b.ri] if b.route and b.ri < len(b.route) else None
            cab = self.cabin_of(b) if b.status else None
            if item and item[0] in ('ride', 'exit') and (b.step in ('riding', 'alighting', 'exit_wait', 'exit_out') or
                                                        (b.step == 'boarding' and cab == item[1])):
                # in a cabin or getting out of one: the elevator finishes the ride, or (fire) takes it to the
                # ground floor where it gets out; it parks once it is out
                b.route = b.route[:b.ri + 1]
                b.mode = 'to_park'
                b.park_after = True
            elif cab:
                # standing in a cabin without a ride (a re-plan inside it): get out first, then park
                b.route, b.ri, b.step = [('exit', cab, b.floor)], 0, None
                b.mode = 'to_park'
                b.park_after = True
            elif b.status:
                self.send_to_park(b, t)       # pull over; a boarding robot still outside the cabin backs off
        self.event('ALARM: robots pull over and park, elevators recalled', 'alarm')

    def park_spot(self, b):
        """Alarm: the closest free spot the robot can reach on its floor with the fire doors shut and without
        elevators: a door stop (out of the corridor) or its own dock, outside the fire zone of the alarm floor if
        it can (a robot in a closed-off wing parks in that wing); the rover only at its station outdoors."""
        a = self.alarm or {}
        x, y = b.status.get('x', 0.0), b.status.get('y', 0.0)
        start = self.nav.nearest(x, y, b.floor)
        costs = self.nav.costs_from(start, blocked_edges=self.fire_edges if self.fire_alarm() else (),
                                    allow_outdoor=b.outdoor, allowed_elevators=set())
        best = None
        for nid, cost in costs.items():
            n = self.nav.nodes[nid]
            if not (nid == b.dock or (n['kind'] == 'door' and not b.outdoor)) or n['floor'] != b.floor:
                continue
            if self.park_spots.get(nid, b.name) != b.name or self.robot_near(nid, b):
                continue
            key = (n['zone'] == a.get('zone') and a.get('floor') in (None, n['floor']), cost)
            if best is None or key < best[0]:
                best = (key, nid)
        if best is None:
            return None
        self.park_spots[best[1]] = b.name
        return best[1]

    def send_to_park(self, b, t):
        """Alarm: drive to a free spot (park_spot), or park where the robot is when it cannot reach one."""
        spot = self.park_spot(b)
        if spot and self.start_route(b, spot, t):
            b.mode = 'to_park'
            return
        self.park_here(b)

    def park_here(self, b):
        """Alarm: stop and park where the robot is."""
        for lift in self.lifts.values():
            if b.name in lift.queue:
                lift.queue.remove(b.name)
            if lift.owner == b.name and lift.id != self.cabin_of(b):
                lift.owner = None
        for nid in [k for k, v in self.park_spots.items() if v == b.name]:
            del self.park_spots[nid]
        b.route, b.ri, b.step = [], 0, None
        b.mode = 'parked'
        b.park_after = False
        b.expect = None
        self.send(dict(t='cancel', to=b.name))

    def end_alarm(self, t):
        if not self.alarm:
            return
        self.alarm = None
        self.park_spots = {}
        self.send(dict(t='mode', to='*', mode='night' if self.night else 'normal'))
        for b in self.bots.values():
            b.alarm_replans = 0
            if b.mode == 'to_park' and b.step in RIDE_STEPS:
                continue                     # still getting out of an elevator: idle once out (run_bot)
            if b.mode in ('parked', 'to_park') or (b.mode == 'task' and b.task is None):
                b.mode = 'idle'
                b.park_after = False
                b.idle_since = t - IDLE_RETURN_S + 3.0
        for lift in self.lifts.values():
            owner = self.bots.get(lift.owner)
            if owner is None or owner.step not in RIDE_STEPS:
                lift.owner = None            # never hand over a cabin a robot is still in or getting out of
            lift.queue = []
        self.event('All clear: fleet resumes', 'task')

    # ------------------------------------------------------------------ publishing
    def publish(self, t):
        trips = sum((l.status.get('trips') or 0) for l in self.lifts.values())
        odo = sum((b.status.get('odo') or 0.0) for b in self.bots.values())
        active = [tk.to_dict() for tk in self.tasks if tk.robot]
        queue = sorted([tk for tk in self.tasks if not tk.robot], key=lambda tk: (tk.priority, tk.created_sim))
        # tasks.queue carries the first 30 only: the kpi has the full counts (queued + awaiting approval, queued)
        self.kpi.update(avg_delivery_min=round(sum(self.durations) / len(self.durations), 1) if self.durations else 0.0,
                        on_time_pct=int(round(100.0 * self.on_time / max(1, self.kpi['deliveries_today']))),
                        distance_km=round(odo / 1000.0, 2), elevator_trips=trips,
                        approvals_pending=sum(1 for tk in self.tasks if tk.state == 'awaiting_approval'),
                        robots_busy=sum(1 for b in self.bots.values() if b.task),
                        robots_charging=sum(1 for b in self.bots.values() if b.status.get('charging')),
                        queue_len=len(queue), queued=sum(1 for tk in self.tasks if tk.state == 'queued'))
        self.send(dict(t='fleet', **{'from': 'fleet'}, tasks=dict(active=active, queue=[tk.to_dict() for tk in queue[:30]],
                                                                 done=[tk.to_dict() for tk in self.done[:15]]),
                       queue_len=len(queue), kpi=self.kpi,
                       robots={b.name: dict(mode=b.mode, phase=b.phase, task=b.task.id if b.task else None,
                                            step=b.step) for b in self.bots.values()},
                       lifts={lid: dict(owner=l.owner, queue=list(l.queue), in_service=l.in_service)
                              for lid, l in self.lifts.items()}))

    # ------------------------------------------------------------------ main loop
    def run(self):
        last_day = None
        while self.sup.step(self.ts) != -1:
            t = self.t = self.sup.getTime()
            try:
                self.read(t)
                if self.day != last_day and self.day:
                    if last_day is not None:
                        self.kpi['deliveries_today'] = 0
                        self.durations = []
                        self.on_time = 0
                    last_day = self.day
                if self.env and not self.alarm:
                    for task in self.sched.update(self.hour, self.day, t, self.clock, self.scale, self.epoch):
                        self.add(task)
                if t - self.last_dispatch > 1.0:
                    self.last_dispatch = t
                    if self.auto_approve:
                        for task in self.tasks:
                            if task.state == 'awaiting_approval' and t - task.created_sim > self.auto_approve:
                                task.state = 'queued'
                                self.publish_task(task)
                                self.event('Auto-approved #%d %s (demo mode)' % (task.id, task.label), 'task')
                    self.assign(t)
                for bot in self.bots.values():
                    self.run_bot(bot, t)
                if t - self.last_pub >= 1.0:
                    self.last_pub = t
                    self.publish(t)
            except Exception:
                traceback.print_exc()


if __name__ == '__main__':
    from aliatwin.profiling import run_profiled
    run_profiled('fleet_manager', Fleet().run)
