"""People of the campus: one Person (agent) per animated Pedestrian node, and the tasks they do.

A Person owns an alialife.humans.Human (the animation: action queue, pose, field writes) and turns
tasks into actions: leave the current posture (stand up from a seat, get out of bed, get up from
the floor), walk the route (walkgraph legs and stair jumps), then the final posture (sit, lie in
bed, stand and hold a pose).  Every action carries the activity label the twin publishes and the
posture it leaves the body in ('stand', 'sit', 'bed', 'floor', 'kneel', 'hidden').

Each person also keeps the spot they stand at or are walking to (``spot``, reserved: Life.spot_taken)
and the last trip (``walk_goal``, so that ``replan`` can take another way round a robot standing in
a doorway).  Walking speeds vary by +-8 % per person; ``go(delay=...)`` staggers group departures.
To a kitchen stool and back they walk along the row behind the stools of the others.

Tasks
    SitTask     walk to a seat and sit (meals, cafe, library, benches, armchair)
    BedTask     walk to the own bed and lie down (night, nap)
    SpotTask    walk to a spot, turn, hold a pose (gym, garden bed, pasture fence, reception desk)
    TourTask    a chain of stops produced on demand (strolls, nurse rounds, cook, caretaker)
    OffsiteTask walk to the exit (bus stop, parking, goods entrance) and leave the site
"""

import math
import random
import traceback

from alialife import humans as H
import actions as A
from walkgraph import Leg, point_in_poly, poly_clearance

FLOOR_H = 3.2
STAFF_ROLES = ('nurse', 'cook', 'reception', 'caretaker')


def tag(action, activity=None, posture='stand'):
    if activity is not None:
        action.activity = activity
    action.posture = posture
    return action


# ============================================================================ tasks
class Task:
    multi = False
    outdoor = False

    def __init__(self, key, activity):
        self.key = key
        self.activity = activity

    def start(self, p):
        raise NotImplementedError

    def next(self, p):
        return False

    def snap(self, p):
        return False

    def valid(self, p, life):
        return not (self.outdoor and not life.weather_ok_outside())

    def __repr__(self):
        return '%s(%s)' % (type(self).__name__, self.key)


class SitTask(Task):
    def __init__(self, key, activity, seat, walk_activity='walking'):
        Task.__init__(self, key, activity)
        self.seat = seat
        self.walk_activity = walk_activity
        self.outdoor = seat.outdoor

    def start(self, p):
        return p.go_sit(self.seat, self.activity, self.walk_activity)

    def snap(self, p):
        return p.place_sit(self.seat, self.activity)


class BedTask(Task):
    def __init__(self, key, activity, bed):
        Task.__init__(self, key, activity)
        self.bed = bed

    def start(self, p):
        return p.go_bed(self.bed, self.activity)

    def snap(self, p):
        return p.place_bed(self.bed, self.activity)


class SpotTask(Task):
    def __init__(self, key, activity, x, y, floor, yaw, pose=None, motion=None, room=None, outdoor=False,
                 walk_activity='walking', duration=None):
        Task.__init__(self, key, activity)
        self.spot = (x, y, floor, yaw)
        self.pose = pose
        self.motion = motion
        self.room = room
        self.outdoor = outdoor
        self.walk_activity = walk_activity
        self.duration = duration

    def finals(self, p):
        x, y, f, yaw = self.spot
        acts = [tag(A.PTurn(yaw, p.gait), self.walk_activity)]
        if self.pose is None and self.motion is None:
            acts.append(tag(H.Idle(self.duration), self.activity))
        else:
            acts.append(tag(A.Hold(self.pose or p.rest, self.duration, motion=self.motion), self.activity))
        return acts

    def start(self, p):
        x, y, f, yaw = self.spot
        return p.go(x, y, f, self.finals(p), room=self.room, walk_activity=self.walk_activity)

    def snap(self, p):
        x, y, f, yaw = self.spot
        p.place_stand(x, y, f, yaw)
        p.run(self.finals(p)[1:])
        return True


class TourTask(Task):
    """stops(p, k) -> None (finished) or a dict(kind='sit'|'spot'|'bed', ...) for the k-th stop."""
    multi = True

    def __init__(self, key, activity, stops, outdoor=False, walk_activity='walking'):
        Task.__init__(self, key, activity)
        self.stops = stops
        self.k = 0
        self.outdoor = outdoor
        self.walk_activity = walk_activity
        self.current = None

    def _finals(self, p, stop):
        wa = stop.get('walk_activity', self.walk_activity)
        finals = []
        if stop.get('yaw') is not None:
            finals.append(tag(A.PTurn(stop['yaw'], p.gait), wa))
        pose, motion = stop.get('pose'), stop.get('motion')
        act = stop.get('activity', self.activity)
        if pose is None and motion is None:
            finals.append(tag(H.Idle(stop.get('duration', 10.0)), act))
        else:
            finals.append(tag(A.Hold(pose or p.rest, stop.get('duration', 10.0), motion=motion,
                                     clamp_floor=stop.get('clamp', False)), act, stop.get('posture', 'stand')))
        return finals

    def _do(self, p, stop):
        self.current = stop
        kind = stop.get('kind', 'spot')
        wa = stop.get('walk_activity', self.walk_activity)
        if kind == 'sit':
            return p.go_sit(stop['seat'], stop.get('activity', self.activity), wa, duration=stop.get('duration'))
        if kind == 'bed':
            return p.go_bed(stop['bed'], stop.get('activity', self.activity))
        return p.go(stop['x'], stop['y'], stop['floor'], self._finals(p, stop), room=stop.get('room'),
                    walk_activity=wa, speed_factor=stop.get('speed', 1.0))

    def start(self, p):
        self.k = 0
        return self.next(p)

    def next(self, p):
        for _ in range(4):
            stop = self.stops(p, self.k)
            self.k += 1
            if stop is None:
                return False
            if self._do(p, stop):
                return True
        return False

    def snap(self, p):
        stop = self.stops(p, 0)
        self.k = 1
        if stop is None:
            return False
        self.current = stop
        kind = stop.get('kind', 'spot')
        if kind == 'sit':
            return p.place_sit(stop['seat'], stop.get('activity', self.activity), duration=stop.get('duration'))
        if kind == 'bed':
            return p.place_bed(stop['bed'], stop.get('activity', self.activity))
        p.place_stand(stop['x'], stop['y'], stop['floor'], stop.get('yaw') or 0.0)
        p.run(self._finals(p, stop)[-1:])
        return True


class OffsiteTask(Task):
    def __init__(self, key, exit_xyf, activity='away', walk_activity='going home'):
        Task.__init__(self, key, activity)
        self.exit = exit_xyf
        self.walk_activity = walk_activity

    def start(self, p):
        if p.hidden():
            return True
        x, y, f = self.exit
        return p.go(x, y, f, [tag(A.Hidden(*p.offsite_xy()), 'away', 'hidden')], walk_activity=self.walk_activity)

    def snap(self, p):
        p.hide()
        return True

    def valid(self, p, life):
        return True


# ============================================================================ person
class Person:
    def __init__(self, life, spec, human, index):
        self.life = life
        self.spec = spec
        self.id = spec['id']
        self.name = spec['name']
        self.role = spec['role']
        self.home = spec.get('home')
        self.home_floor = spec.get('floor', 0)
        self.walker = bool(spec.get('walker')) and self.role == 'resident'
        self.h = human
        self.index = index
        self.rng = random.Random(1000 + index * 7919)
        # nobody walks at exactly the same speed (people starting together would walk inside each other)
        vary = self.rng.uniform(0.92, 1.08)
        if self.role == 'resident':
            self.gait = 'rollator_hold' if self.walker else 'senior'
            self.speed = min(0.62, max(0.45, spec.get('speed', 0.6) * (0.85 if self.walker else 1.0)))
        elif self.role in STAFF_ROLES:
            self.gait = 'staff'
            self.speed = 1.15 * vary
        else:
            self.gait = 'normal'
            self.speed = 1.05 * vary
        self.rest = list(A.ROLL_STAND if self.walker else H.STAND)
        human.rest = list(self.rest)
        human.pose = list(self.rest)
        human.blend_from = list(self.rest)
        self.seat = None
        self.bed = None
        self.bed_side = 1
        self.mode = 'routine'
        self.task = None
        self.task_key = None
        self.task_t = -1e9
        self.goal = None
        self.room = None
        self.route = None
        self.speed_mod = 1.0
        self.side_off = 0.0
        self.yield_robot = None
        self.yield_since = None
        self.clear_since = None
        self.ignore = {}
        self.fall_kind = 'back'
        self.data = {}            # scenario scratch space
        self.last_route_fail = -1e9
        self.spot = None          # (x, y, floor) where the person stands / will stand still (reserved)
        self.walk_goal = None     # last go(): (x, y, floor, finals, room, walk_activity, speed_factor, stair_penalty)
        self.wait = None          # waiting for a robot in a narrow passage: dict(robot, t0, reroutes)
        self.follow_since = None  # behind a slower walker since
        self.steer_why = None

    # ------------------------------------------------------------------ state
    def hidden(self):
        a = self.h.action
        return isinstance(a, A.Hidden) and (not self.h.queue or isinstance(a, A.HiddenWait))

    def floor(self):
        if self.h.ground_z < -5:
            return None
        # a stair flight climbs 1.6 m above its floor: round down from there (4.8 m is floor 1, not 2)
        return max(0, min(2, int(math.floor(self.h.ground_z / FLOOR_H + 0.25))))

    def posture(self):
        a = self.h.action
        if a is None and self.h.queue:
            return 'stand'
        return getattr(a, 'posture', 'stand') if a is not None else 'stand'

    def walking(self):
        return isinstance(self.h.action, A.PWalk)

    def idle(self):
        h = self.h
        return not h.queue and (h.action is None or h.action is h.default)

    def current_activity(self):
        a = self.h.action
        act = getattr(a, 'activity', None) if a is not None else None
        if act is None and self.task is not None:
            act = self.task.activity
        return act or 'standing'

    def offsite_xy(self):
        return self.life.offsite_xy(self)

    # ------------------------------------------------------------------ helpers
    def run(self, acts):
        h = self.h
        if not acts:
            return
        h.do(acts[0], now=True)
        for a in acts[1:]:
            h.do(a)

    def release_seat(self):
        if self.seat is not None:
            self.life.release(self.seat, self)
            self.seat = None

    def row_path(self, seat):
        """Points behind the row of stools of a shared-kitchen table, from the stool nearest to the room
        entry to `seat` (0.8 m behind them): walking straight from the door to a stool cuts through the
        stools of the people already sitting.  [] for other seats."""
        life = self.life
        if seat.kind != 'stool' or not seat.room or life.campus.rooms.get(seat.room, {}).get('kind') != 'common':
            return []
        anc = life.wg.room_anchor.get(seat.room)
        if not anc:
            return []
        ex, ey = anc[1]
        hx, hy = math.cos(seat.heading), math.sin(seat.heading)
        row = [s for s in life.places.room_seats(seat.room)
               if s.kind == 'stool' and abs(math.atan2(math.sin(s.heading - seat.heading),
                                                       math.cos(s.heading - seat.heading))) < 0.3]
        if not row:
            return []
        first = min(row, key=lambda s: math.hypot(s.x - ex, s.y - ey))
        room = life.campus.rooms[seat.room]
        pts = []
        for s in ([first, seat] if first is not seat else [seat]):
            x, y = s.x - 0.8 * hx, s.y - 0.8 * hy
            if not point_in_poly(x, y, room['_poly']) or poly_clearance((x, y), room['_poly']) < 0.3:
                return []
            pts.append((x, y))
        return pts

    def exit_posture(self):
        """Actions that bring the person from the current posture to standing, and (x, y) after them."""
        h = self.h
        post = self.posture()
        acts = []
        x, y = h.x, h.y
        if post == 'sit':
            f = self.seat.stand_fwd if self.seat is not None else 0.45
            acts.append(tag(H.StandUp(forward=f), 'getting up'))
            x, y = h.x + f * math.cos(h.yaw), h.y + f * math.sin(h.yaw)
            if self.walker and h.prop is not None and self.seat is not None and self.seat.kind == 'stool':
                acts.append(tag(A.ParkProp(0.0, 0.0, 0.0, dur=0.7, front=True), 'getting up'))
            row = self.row_path(self.seat) if self.seat is not None else []
            if row:
                # out along the row behind the other stools to the room entry, not through them
                entry = self.life.wg.room_anchor[self.seat.room][1]
                pts = [(x, y)] + row[::-1] + [entry]
                z = self.seat.floor * FLOOR_H
                leg = Leg([(px, py, z) for px, py in pts], [0.0] * len(pts), [0.6] * (len(pts) - 1),
                          ['free'] * (len(pts) - 1))
                acts.append(tag(A.PWalk(self, leg, self.speed * 0.8, self.gait, 'walking'), 'walking'))
                x, y = entry
        elif post == 'bed':
            bed = self.bed
            if bed is not None:
                acts += [tag(a, 'getting up', 'bed') for a in A.get_up_bed(bed, self.bed_side, self.rest)]
                x, y = bed.approach(self.bed_side, 0.42)
            else:
                acts.append(tag(H.StandUp(), 'getting up'))
        elif post == 'floor':
            kind = 'back' if h.pose[H.PITCH] < 0 else 'front'
            acts.append(tag(H.Keyframes(H.GETUP_KEYS[kind]), 'getting up', 'floor'))
            if self.walker and h.prop is not None:
                acts.append(tag(A.ParkProp(0.0, 0.0, 0.0, dur=0.9, front=True), 'getting up'))
        elif post == 'kneel':
            acts.append(tag(A.PoseMove([(self.rest, 1.2, None, None)]), 'getting up', 'kneel'))
        elif post == 'hidden':
            ax, ay, af = self.life.appear_point(self)
            acts.append(tag(A.Jump(ax, ay, af * FLOOR_H, None), 'arriving'))
            x, y = ax, ay
        return acts, (x, y)

    def go(self, x, y, floor, finals, room=None, walk_activity='walking', speed_factor=1.0, stair_penalty=None,
           keep_seat=False, keep_bed=False, delay=0.0, avoid=(), quiet=False):
        """Leave the posture, walk to (x, y, floor), then run `finals`.  False if there is no route.
        delay: seconds standing (after getting up) before walking off (groups do not start in step);
        avoid: [(x, y, floor, r)] keep away from these points (re-planning round a stopped robot)."""
        h = self.h
        q = h.queue
        # up a flight towards a jump to the floor above (a jump down lands half-way up the lower flight)
        climbing = isinstance(h.action, A.PWalk) and q and isinstance(q[0], A.Jump) and \
            abs(h.ground_z - round(h.ground_z / FLOOR_H) * FLOOR_H) > 0.05 and \
            abs(q[0].to[2] - round(q[0].to[2] / FLOOR_H) * FLOOR_H) < 0.05
        if climbing:
            # half-way up a stair flight: finish the climb (and its jump), plan from the floor above
            jx, jy, jz, _ = q[0].to
            acts, sx, sy, sf = [q[0]], jx, jy, int(round(jz / FLOOR_H))
        else:
            acts, (sx, sy) = self.exit_posture()
            sf = self.floor()
            if sf is None:
                sf = self.life.appear_point(self)[2]
        if stair_penalty is None:
            stair_penalty = 40.0 if self.walker else 0.0
        route = self.life.wg.route((sx, sy, sf, None), (x, y, floor, room), stair_penalty=stair_penalty, avoid=avoid)
        if route is None:
            if not quiet:
                self.last_route_fail = self.life.t
                self.life.log('no route for %s from (%.1f, %.1f, F%d) to (%.1f, %.1f, F%d)' % (self.id, sx, sy, sf, x, y,
                                                                                         floor))
            return False
        if delay > 0.05:
            if self.posture() == 'hidden':
                acts.insert(0, tag(A.HiddenWait(self.h.x, self.h.y, delay), 'away', 'hidden'))   # arrive later
            else:
                acts.append(tag(H.Idle(delay), walk_activity))
        sp = self.speed * speed_factor
        for leg in route.legs:
            if leg[0] == 'walk':
                acts.append(tag(A.PWalk(self, leg[1], sp, self.gait, walk_activity), walk_activity))
            else:
                jx, jy, jz, jyaw = leg[1]
                acts.append(tag(A.Jump(jx, jy, jz, jyaw), walk_activity))
        acts += finals
        if climbing:
            h.queue[:] = acts          # the current walk up the flight goes on
        else:
            self.run(acts)
        self.route = route
        self.walk_goal = (x, y, floor, list(finals), room, walk_activity, speed_factor, stair_penalty)
        last = finals[-1] if finals else None
        self.spot = (x, y, floor) if last is not None and getattr(last, 'posture', 'stand') in ('stand', 'kneel') \
            and not isinstance(last, A.Hidden) else None
        self.wait = None
        if not keep_seat:
            self.release_seat()
        if not keep_bed:
            self.bed = None
        return True

    def replan(self, avoid):
        """Walk the rest of the current trip on another route that keeps away from `avoid` (a robot
        standing in a doorway).  The finals of the trip are kept.  False if there is none."""
        g = self.walk_goal
        if g is None or not self.walking():
            return False
        x, y, floor, finals, room, wa, sf, sp = g
        # the remaining queue must still end with these finals (no newer task queued meanwhile)
        q = self.h.queue
        if len(q) < len(finals) or any(a is not b for a, b in zip(q[len(q) - len(finals):], finals)):
            return False
        spot = self.spot
        ok = self.go(x, y, floor, finals, room=room, walk_activity=wa, speed_factor=sf, stair_penalty=sp,
                     keep_seat=True, keep_bed=True, avoid=avoid, quiet=True)
        if ok:
            self.spot = spot
        return ok

    # ------------------------------------------------------------------ postures
    def go_sit(self, seat, activity, walk_activity='walking', duration=None, delay=0.0):
        if self.seat is seat and self.posture() == 'sit' and not self.h.queue:
            self.h.action.activity = activity
            return True
        if not self.life.reserve(seat, self):
            return False
        old = self.seat
        ax, ay = seat.approach
        finals = [tag(A.PTurn(seat.heading, self.gait), walk_activity)]
        if self.walker and self.h.prop is not None and seat.kind == 'stool':
            # approached from behind (table in front): park the rollator behind-right first
            hx, hy = math.cos(seat.heading), math.sin(seat.heading)
            finals.append(tag(A.ParkProp(seat.x - 0.8 * hx + 0.55 * hy, seat.y - 0.8 * hy - 0.55 * hx, seat.heading),
                              walk_activity))
        finals.append(tag(H.Sit((seat.x, seat.y), seat.heading, seat.height, duration=duration), activity, 'sit'))
        row = self.row_path(seat)
        if row:
            # in from the room entry along the row behind the stools of the people already sitting there
            # (also when changing seats in the same kitchen: across the table end would cut through stools)
            entry = self.life.wg.room_anchor[seat.room][1]
            pts = [entry] + row + [(ax, ay)]
            z = seat.floor * FLOOR_H
            leg = Leg([(px, py, z) for px, py in pts], [0.0] * len(pts), [0.6] * (len(pts) - 1),
                      ['free'] * (len(pts) - 1))
            finals.insert(0, tag(A.PWalk(self, leg, self.speed * 0.8, self.gait, walk_activity), walk_activity))
            ax, ay = entry
        ok = self.go(ax, ay, seat.floor, finals, room=seat.room, walk_activity=walk_activity, keep_seat=True,
                     delay=delay)
        if ok:
            if old is not None and old is not seat:
                self.life.release(old, self)
            self.seat = seat
        elif seat is not old:
            self.life.release(seat, self)
        return ok

    def go_bed(self, bed, activity):
        if self.bed is bed and self.posture() == 'bed' and not self.h.queue:
            self.h.action.activity = activity
            return True
        side = bed.side
        ax, ay = bed.approach(side)
        finals = A.lie_down_bed(bed, side, activity)
        finals[1].posture = 'sit'
        finals[2].posture = 'bed'
        finals[3].posture = 'bed'
        ok = self.go(ax, ay, bed.floor, finals, room=bed.room, keep_bed=True)
        if ok:
            self.bed = bed
            self.bed_side = side
        return ok

    def park_prop_now(self, x, y, yaw, floor):
        """Put the rollator straight at (x, y) (placing people after a start or a clock jump)."""
        pr = self.h.prop
        if pr is None:
            return
        z = floor * FLOOR_H + pr.z
        try:
            pr.f_trans.setSFVec3f([float(x), float(y), float(z)])
            pr.f_rot.setSFRotation([0.0, 0.0, 1.0, float(yaw)])
            pr.last = (x, y, z, yaw)
        except Exception:
            pass

    def place_stand(self, x, y, floor, yaw):
        h = self.h
        self.release_seat()
        self.bed = None
        self.spot = (x, y, floor)
        self.walk_goal = None
        h.x, h.y, h.yaw = x, y, yaw
        h.ground_z = floor * FLOOR_H
        h.pose[:] = self.rest
        h.blend_from[:] = self.rest
        if h.prop is not None:
            self.park_prop_now(x + 0.28 * math.cos(yaw), y + 0.28 * math.sin(yaw), yaw, floor)

    def place_sit(self, seat, activity, duration=None):
        if self.seat is not seat:
            if not self.life.reserve(seat, self):
                return False
            self.release_seat()
        self.bed = None
        self.spot = None
        self.walk_goal = None
        h = self.h
        h.x, h.y, h.yaw = seat.x, seat.y, seat.heading
        h.ground_z = seat.floor * FLOOR_H
        sit = H.Sit((seat.x, seat.y), seat.heading, seat.height, duration=duration)
        sit.blend = 0.05
        h.pose[:] = sit.pose
        h.blend_from[:] = sit.pose
        self.run([tag(sit, activity, 'sit')])
        self.seat = seat
        if h.prop is not None:
            hx, hy = math.cos(seat.heading), math.sin(seat.heading)
            if seat.kind == 'stool':
                self.park_prop_now(seat.x - 0.8 * hx + 0.55 * hy, seat.y - 0.8 * hy - 0.55 * hx, seat.heading, seat.floor)
            else:
                self.park_prop_now(seat.x + 0.85 * hx, seat.y + 0.85 * hy, seat.heading, seat.floor)
        return True

    def place_bed(self, bed, activity):
        self.release_seat()
        self.spot = None
        self.walk_goal = None
        h = self.h
        rx, ry = bed.lie_root()
        h.x, h.y, h.yaw = rx, ry, bed.yaw
        h.ground_z = bed.floor * FLOOR_H
        h.pose[:] = A.LIE_BED
        h.blend_from[:] = A.LIE_BED
        self.run([tag(A.Hold(A.LIE_BED, None, blend=0.05), activity, 'bed')])
        self.bed = bed
        self.bed_side = bed.side
        if h.prop is not None:
            ax, ay = bed.approach(bed.side, 1.05)
            self.park_prop_now(ax, ay, bed.side_yaw(bed.side), bed.floor)
        return True

    def hide(self):
        self.release_seat()
        self.bed = None
        self.spot = None
        self.walk_goal = None
        self.run([tag(A.Hidden(*self.offsite_xy()), 'away', 'hidden')])
        self.h.advance(self.life.t, 0.0)

    # ------------------------------------------------------------------ tasks
    def assign(self, task, snap=False):
        """Start `task` (or put the person straight into its end state when snap)."""
        self.task = task
        self.task_key = task.key if task else None
        self.task_t = self.life.t
        self.side_off = 0.0
        self.speed_mod = 1.0
        self.data.pop('care_of', None)
        if task is None:
            return False
        ok = False
        try:
            ok = task.snap(self) if snap else task.start(self)
            if snap and not ok:
                ok = task.start(self)
        except Exception as e:  # a bad task must never stop the life controller
            self.life.log('task %s for %s failed: %r\n%s' % (task, self.id, e, traceback.format_exc()))
            ok = False
        return ok

    def update(self, life):
        """4 Hz: chain multi-step tasks; idle people without an open-ended action ask the routine again."""
        if self.task is not None and self.task.multi and self.idle():
            if life.t - self.last_route_fail > 6.0 and not self.task.next(self):
                self.task_key = None
        elif self.idle() and self.mode == 'routine' and life.t - self.task_t > 3.0 \
                and life.t - self.last_route_fail > 8.0:
            self.task_key = None

    # ------------------------------------------------------------------ falls
    def fall(self, kind=None):
        kind = kind or self.rng.choice(('back', 'front'))
        self.fall_kind = kind
        acts, _ = self.exit_posture()
        self.release_seat()
        self.bed = None
        self.spot = None
        self.walk_goal = None
        acts.append(tag(A.FallKeys(H.FALL_KEYS[kind]), 'falling', 'floor'))
        acts.append(tag(H.LieStill(kind), 'fallen', 'floor'))
        self.run(acts)
        self.task = None
        self.task_key = None

    def lying_root_and_head(self):
        """(root (x, y), unit vector from the pelvis to the head) of a person lying on the floor."""
        h = self.h
        d = (math.cos(h.yaw), math.sin(h.yaw))
        if h.pose[H.PITCH] < 0:      # on the back: the head points to -yaw
            d = (-d[0], -d[1])
        return (h.x, h.y), d
