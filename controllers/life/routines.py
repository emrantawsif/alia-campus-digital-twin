"""Daily routines by role, driven by the campus clock (minutes since midnight, from twin_core's env).

residents   sleep - wake up in the armchair - breakfast/lunch/dinner in the wing's shared kitchen -
            mornings in the hub (cafe, library, lounge, gym, Marktplatz benches) - nap - afternoon in
            the park / sensory garden / at the pasture when the weather is good (else inside) -
            evening in the shared kitchen or the own room - bed
nurses      station desk (documenting) and care rounds through the residents' rooms, day and night
cook        work spots behind the kitchen pass; leaves through the goods entrance in the evening
reception   foyer desk; comes and goes by bus
caretaker   outdoor paths, garden beds, pasture fence; inside (cafe) when it rains; parks his car
visitors    off site until the twin's 'visitors' scenario

Travel time matters at high time scales (x60: one campus minute per simulated second): leisure
choices are weighted by the estimated walk compared with the time left in the slot, and residents
set off for meals, the nap and bed early by their estimated walk (est_time x scale / 60 campus
minutes, at most 60 % of the slot they leave).

Nurses: the floor-1 nurses look after floors 0-1, the floor-2 nurses after floors 1-2, each on the
side (east / west) of their station; a resident in a care visit is reserved for that nurse.
Standing spots (library, sky lounge, gym, garden beds, pasture fence, caretaker stops) are picked
from furniture-aware candidates and reserved (Life.spot_taken): nobody shares a spot.
"""

import math
import random
import zlib

from alialife import humans as H
import actions as A
from people import BedTask, OffsiteTask, SitTask, SpotTask, TourTask
from walkgraph import point_in_poly


def hm(h, m=0):
    return h * 60 + m


RESIDENT_SLOTS = [(0, 'sleep'), (hm(6, 50), 'wake'), (hm(7, 20), 'breakfast'), (hm(8, 30), 'morning'),
                  (hm(11, 45), 'lunch'), (hm(12, 50), 'nap'), (hm(14, 30), 'afternoon'), (hm(17, 30), 'dinner'),
                  (hm(18, 35), 'evening'), (hm(21, 0), 'sleep')]
MEALS = ('breakfast', 'lunch', 'dinner')
LEAD_SLOTS = ('breakfast', 'lunch', 'dinner', 'nap', 'sleep')     # fixed places: set off early enough
LEAD_MAX_SHARE = 0.6
LEISURE_ROOMS = {'cafe': ('H-0-CAFE', 'coffee at the Marktcafe'), 'library': ('H-1-LIBRARY', 'reading'),
                 'lounge': ('H-2-SKYLOUNGE', 'relaxing in the sky lounge')}


class Routines:
    def __init__(self, life):
        self.life = life
        self._off = {}
        c = life.campus
        self.wk = {}                # (wing, floor) -> common room id
        for r in c.rooms.values():
            if r['kind'] == 'common':
                self.wk[(r.get('wing'), r['floor'])] = r['id']
        self.gym = next((r for r in c.rooms.values() if r['kind'] == 'gym'), None)

    # ------------------------------------------------------------------ clock
    def offsets(self, p):
        """Per person and day: minutes added to the slot boundaries (deterministic, not hash-seeded)."""
        day = self.life.day_index
        k = (p.id, day)
        if k not in self._off:
            rng = random.Random(zlib.crc32(p.id.encode('utf-8')) + day * 31)
            self._off[k] = [0.0] + [rng.uniform(-12.0, 12.0) for _ in RESIDENT_SLOTS[1:]]
            self._off[(p.id, day, 'nap')] = rng.random()
            self._off[(p.id, day, 'duty')] = rng.uniform(-10.0, 10.0)
        return self._off[k]

    def duty_offset(self, p):
        self.offsets(p)
        return self._off[(p.id, self.life.day_index, 'duty')]

    def resident_slot(self, p, minute, lead=False):
        """(key, start, end) of the resident's slot at `minute`.  lead=True: switch to the next slot early
        when it is at a fixed place (meal, nap, bed) and the walk there takes longer than the time left
        (est_time converted to campus minutes, at most LEAD_MAX_SHARE of the current slot)."""
        off = self.offsets(p)
        bounds = [s + o for (s, _), o in zip(RESIDENT_SLOTS, off)]
        i = 0
        for j, b in enumerate(bounds):
            if minute >= b:
                i = j
        start = bounds[i]
        end = bounds[i + 1] if i + 1 < len(bounds) else 24 * 60 + bounds[1]
        key = RESIDENT_SLOTS[i][1]
        if lead and i + 1 < len(bounds):
            nkey = RESIDENT_SLOTS[i + 1][1]
            if nkey in LEAD_SLOTS and nkey != key:
                nend = bounds[i + 2] if i + 2 < len(bounds) else 24 * 60 + bounds[1]
                if p.task_key == nkey:
                    return nkey, end, nend                  # already on the way: stay with it
                if key in MEALS and p.task_key == key and not self.meal_done(p, key):
                    return key, start, end                  # still on the way to the meal, or eating
                lead_min = min(self.lead_minutes(p, nkey), LEAD_MAX_SHARE * (end - start))
                if minute >= end - lead_min:
                    return nkey, end, nend
        return key, start, end

    def meal_done(self, p, key, minutes=15.0):
        """True when the resident has sat at the `key` meal for `minutes` campus minutes."""
        a = p.h.action
        if not isinstance(a, H.Sit) or getattr(a, 'activity', None) != key or p.h.queue:
            return False
        return (self.life.t - getattr(a, 't0', self.life.t)) * max(1.0, self.life.scale) / 60.0 >= minutes

    def lead_minutes(self, p, key):
        """Campus minutes the resident needs to walk to the place of slot `key` (+ 3 min to settle)."""
        life = self.life
        if p.floor() is None:
            return 0.0
        if key in MEALS:
            rid = self.wk_room(p)
            room = life.campus.rooms.get(rid) if rid else None
            if room is None:
                return 0.0
            x, y, f = room['centroid'][0], room['centroid'][1], room['floor']
        else:
            bed = self.home_bed(p)
            if bed is None:
                return 0.0
            x, y, f = bed.x, bed.y, bed.floor
        if f == p.floor() and math.hypot(x - p.h.x, y - p.h.y) < 4.0:
            return 0.0
        return self.est_time(p, x, y, f) * max(1.0, life.scale) / 60.0 + 3.0

    # ------------------------------------------------------------------ main entry
    def tick(self, p, snap=False):
        """Pick the person's routine task for now; start it when it changed (or the old one is invalid)."""
        life = self.life
        minute = life.minute
        if p.role == 'resident':
            key, s0, s1 = self.resident_slot(p, minute, lead=not snap)
        elif p.role == 'nurse':
            key, s0, s1 = ('night', 0, 0) if (minute >= hm(22) or minute < hm(6)) else ('duty', 0, 0)
        elif p.role == 'cook':
            d = self.duty_offset(p)
            key, s0, s1 = ('duty', 0, 0) if hm(5, 45) + d <= minute < hm(19, 45) + d else ('off', 0, 0)
        elif p.role == 'reception':
            d = self.duty_offset(p)
            key, s0, s1 = ('duty', 0, 0) if hm(6, 40) + d <= minute < hm(20, 20) + d else ('off', 0, 0)
        elif p.role == 'caretaker':
            d = self.duty_offset(p)
            key, s0, s1 = ('duty', 0, 0) if hm(7, 0) + d <= minute < hm(17, 0) + d else ('off', 0, 0)
            if key == 'duty' and not life.weather_ok_outside():
                key = 'duty_inside'
        else:
            key, s0, s1 = 'off', 0, 0
        if p.task_key == key and p.task is not None and p.task.valid(p, life):
            return False
        task = self.make(p, key, minute, s0, s1, snap)
        if task is None:
            return False
        return p.assign(task, snap=snap)

    def make(self, p, key, minute, s0, s1, snap=False):
        r = p.role
        if r == 'resident':
            return self.resident_task(p, key, minute, s1, snap)
        if r == 'nurse':
            return self.nurse_task(p, key)
        if r == 'cook':
            return self.cook_task(p, key)
        if r == 'reception':
            return self.reception_task(p, key)
        if r == 'caretaker':
            return self.caretaker_task(p, key)
        return OffsiteTask(key, self.life.appear_point(p))

    # ------------------------------------------------------------------ residents
    def home_bed(self, p):
        return self.life.places.bed_of(p.home)

    def home_chair(self, p):
        return self.life.places.armchair_of(p.home)

    def wk_room(self, p):
        wing = self.life.campus.rooms[p.home].get('wing') if p.home in self.life.campus.rooms else None
        rid = self.wk.get((wing, p.home_floor))
        if rid is None:
            same = [v for (w, f), v in self.wk.items() if f == p.home_floor]
            rid = same[0] if same else None
        return rid

    def free_seat(self, p, room, prefer=None):
        seats = [s for s in self.life.places.room_seats(room) if self.life.seat_free(s, p)]
        if not seats:
            return None
        if prefer is not None and prefer in seats:
            return prefer
        return p.rng.choice(seats)

    def resident_task(self, p, key, minute, s1, snap=False):
        bed = self.home_bed(p)
        chair = self.home_chair(p)
        if key == 'sleep':
            if bed is not None:
                return BedTask(key, 'sleeping', bed)
        elif key == 'wake':
            if chair is not None and self.life.seat_free(chair, p):
                return SitTask(key, 'waking up', chair)
        elif key in MEALS:
            rid = self.wk_room(p)
            seat = self.free_seat(p, rid, p.data.get('meal_seat')) if rid else None
            if seat is not None:
                p.data['meal_seat'] = seat
                return SitTask(key, key, seat)
        elif key == 'nap':
            self.offsets(p)
            if bed is not None and self._off[(p.id, self.life.day_index, 'nap')] < 0.55:
                return BedTask(key, 'napping', bed)
            if chair is not None:
                return SitTask(key, 'resting', chair)
        else:
            t = self.leisure_task(p, key, minute, s1, snap)
            if t is not None:
                return t
        # fallbacks: armchair, else bed, else stay where you are
        if chair is not None and self.life.seat_free(chair, p):
            return SitTask(key, 'resting', chair)
        if bed is not None:
            return BedTask(key, 'resting', bed)
        return None

    def est_time(self, p, x, y, floor):
        f0 = p.floor() if p.floor() is not None else p.home_floor
        return self.est_between(p, (p.h.x, p.h.y, f0), (x, y, floor))

    @staticmethod
    def est_between(p, a, b):
        """Rough walking time (s) of person p from a to b, both (x, y, floor)."""
        df = abs(b[2] - a[2])
        d = math.hypot(b[0] - a[0], b[1] - a[1]) * 1.3 + 28.0 * df
        return d / max(0.3, p.speed) + 6.0 * df

    def next_place(self, p, key):
        """(x, y, floor) of the fixed place after leisure slot `key` (lunch / dinner kitchen, bed)."""
        if key in ('morning', 'afternoon'):
            rid = self.wk_room(p)
            room = self.life.campus.rooms.get(rid) if rid else None
            return (room['centroid'][0], room['centroid'][1], room['floor']) if room else None
        bed = self.home_bed(p)
        return (bed.x, bed.y, bed.floor) if bed is not None else None

    def leisure_task(self, p, key, minute, s1, snap=False):
        life = self.life
        remain_s = max(1.0, (s1 - minute) * 60.0 / max(1.0, life.scale))
        outside_ok = life.weather_ok_outside()
        f0 = p.floor() if p.floor() is not None else p.home_floor
        nxt = self.next_place(p, key)
        opts = []

        def add(w, dest, build, budget=0.4):
            if dest is not None:
                x, y, f = dest
                # snap (start, clock jump): they are placed there, no walk out
                est = 0.0 if snap else self.est_time(p, x, y, f)
                if est > budget * remain_s:
                    w *= 0.06
                # and from there to the next meal / bed in time (at x30-x60 a walk takes campus hours)
                back = self.est_between(p, (x, y, f), nxt) if nxt else 0.0
                if est + back > 0.8 * remain_s:
                    w *= 0.35 if budget >= 3.0 else 0.1      # the afternoon walk is the activity itself
                if p.walker and f != f0:
                    w *= 0.1
            opts.append((w, build))

        def room_opt(w, rid, activity, stand_pose=None):
            room = life.campus.rooms.get(rid)
            if room is None:
                return
            c = room['centroid']
            if any(life.seat_free(s, p) for s in life.places.room_seats(rid)):
                add(w, (c[0], c[1], room['floor']), lambda: self._sit_in(p, key, rid, activity))
            elif stand_pose is not None:
                add(w * 0.7, (c[0], c[1], room['floor']), lambda: self._stand_in(p, key, room, activity, stand_pose))

        def bench_opt(w, prefix, activity):
            seats = [s for s in life.places.benches(prefix) if life.seat_free(s, p)]
            if seats:
                s = min(seats, key=lambda q: math.hypot(q.x - p.h.x, q.y - p.h.y) + p.rng.uniform(0, 6))
                add(w, (s.x, s.y, s.floor), lambda: SitTask(key, activity, s))

        wk = self.wk_room(p)
        stay = p.seat is not None and p.posture() == 'sit' and not (p.seat.outdoor and not outside_ok) \
            and life.seat_free(p.seat, p)
        if key == 'morning':
            room_opt(3.0, 'H-0-CAFE', LEISURE_ROOMS['cafe'][1])
            room_opt(2.0, 'H-1-LIBRARY', 'reading', A.READ)
            room_opt(2.0, 'H-2-SKYLOUNGE', 'enjoying the view', A.VIEW)
            bench_opt(2.5, 'PLAZA-BENCH', 'chatting on the Marktplatz')
            if self.gym:
                c = self.gym['centroid']
                add(1.5, (c[0], c[1], self.gym['floor']), lambda: self._gym(p, key))
            if wk:
                room_opt(1.5, wk, 'chatting')
            if outside_ok:
                self._outdoor_opts(p, key, add, garden=2.0, stroll=2.0, pasture=1.0)
        elif key == 'afternoon':
            if outside_ok:
                # the afternoon walk is the activity itself: no travel budget (they come back late for dinner)
                self._outdoor_opts(p, key, add, garden=2.5, stroll=3.5, pasture=2.0, relaxed=True)
                bench_opt(2.0, 'PARK-BENCH', 'resting in the park')
            room_opt(2.0, 'H-0-CAFE', 'coffee and cake')
            bench_opt(2.0, 'PLAZA-BENCH', 'chatting on the Marktplatz')
            room_opt(1.0, 'H-1-LIBRARY', 'reading', A.READ)
            room_opt(1.0, 'H-2-SKYLOUNGE', 'enjoying the view', A.VIEW)
            if wk:
                room_opt(1.5, wk, 'chatting')
        else:  # evening
            if wk:
                room_opt(3.0, wk, 'chatting')
            if life.daylight:
                bench_opt(1.0, 'PLAZA-BENCH', 'evening on the Marktplatz')
            room_opt(1.0, 'H-2-SKYLOUNGE', 'watching the sunset', A.VIEW)
        chair = self.home_chair(p)
        if chair is not None and life.seat_free(chair, p):
            add(1.0 if key != 'evening' else 2.0, (chair.x, chair.y, chair.floor),
                lambda: SitTask(key, 'resting' if key != 'evening' else 'watching TV', chair))
        if stay:
            seat = p.seat
            w = 2.0 + (3.0 if remain_s < 60 else 0.0)
            label = {'morning': 'chatting', 'afternoon': 'resting', 'evening': 'chatting'}[key]
            opts.append((w, lambda: SitTask(key, label, seat)))
        if not opts:
            return None
        tot = sum(w for w, _ in opts)
        x = p.rng.uniform(0, tot)
        for w, build in opts:
            x -= w
            if x <= 0:
                return build()
        return opts[-1][1]()

    def _sit_in(self, p, key, rid, activity):
        seat = self.free_seat(p, rid)
        return SitTask(key, activity, seat) if seat is not None else None

    def _stand_in(self, p, key, room, activity, pose):
        """Standing spot in a room without seats (upper-floor library, sky lounge): at a table to read,
        at the outer windows for the view; clear of the furniture and reserved."""
        got = self.life.room_spot(room['id'], p, 'view' if pose is A.VIEW else 'read')
        if got is None:
            return None
        x, y, yaw = got
        return SpotTask(key, activity, x, y, room['floor'], yaw, pose=pose, room=room['id'])

    def _gym(self, p, key):
        got = self.life.room_spot(self.gym['id'], p, 'gym')
        if got is None:
            return None
        x, y, yaw = got
        return SpotTask(key, 'exercise', x, y, self.gym['floor'], yaw, pose=None, motion='exercise', room=self.gym['id'])

    def _outdoor_opts(self, p, key, add, garden, stroll, pasture, relaxed=False):
        wg = self.life.wg
        spots = getattr(wg, 'garden_spots', [])
        # the walk out is part of a stroll: these get a larger share of the slot for the way there
        b_garden, b_stroll, b_past = (3.0, 3.0, 1.2) if relaxed else (0.65, 0.85, 0.65)
        if spots:
            nid, a = spots[0]
            n = wg.nodes[nid]
            add(garden, (n['x'], n['y'], 0), lambda: self.garden_tour(p, key, 'in the sensory garden', 3), b_garden)
        add(stroll, (-22.0, -50.0, 0), lambda: self.stroll(p, key), b_stroll)
        fence = wg.special.get('pasture_fence')
        if fence:
            n = wg.nodes[fence]
            past = self.life.campus.outdoor.get('pasture')
            cx = sum(q[0] for q in past) / len(past) if past else n['x']
            cy = sum(q[1] for q in past) / len(past) if past else n['y'] - 5
            yaw = math.atan2(cy - n['y'], cx - n['x'])
            jx, jy = self.life.claim_spot('fence', p, None, centre=(n['x'], n['y']), along=yaw + math.pi / 2)
            add(pasture, (n['x'], n['y'], 0),
                lambda: SpotTask(key, 'watching the animals', jx, jy, 0, yaw, pose=A.LEAN_FENCE, outdoor=True), b_past)

    def garden_tour(self, p, key, activity, n_stops):
        wg = self.life.wg
        life = self.life
        spots = list(getattr(wg, 'garden_spots', []))
        p.rng.shuffle(spots)
        left = [n_stops]

        def stops(pp, k):
            while spots and left[0] > 0:
                nid, a = spots.pop(0)
                n = wg.nodes[nid]
                if life.spot_taken(n['x'], n['y'], 0, pp, 1.2):
                    continue                    # somebody is at that bed already
                left[0] -= 1
                return dict(x=n['x'], y=n['y'], floor=0, yaw=a, pose=A.LOOK_DOWN, duration=pp.rng.uniform(18, 32),
                            activity=activity)
            return None

        return TourTask(key, activity, stops, outdoor=True, walk_activity='strolling')

    def stroll(self, p, key):
        """Two waypoints on the park paths, then a free park bench (if any)."""
        wg = self.life.wg
        life = self.life
        path_nodes = [nid for nid, n in wg.nodes.items() if n['kind'] == 'outdoor' and nid.startswith('O:')
                      and -90 < n['y'] < -50 and -60 < n['x'] < 0 and wg.robot_clearance(n['x'], n['y'], 0) > 0.9]
        rng = p.rng
        picks = rng.sample(path_nodes, min(4, len(path_nodes))) if path_nodes else []
        state = dict(waypoints=0, bench=False)

        def stops(pp, k):
            while state['waypoints'] < 2 and picks:
                # pause beside the path (looking at it), not on it where the others walk
                ss = wg.side_spot(picks.pop(0))
                if ss is None or life.spot_taken(ss[0], ss[1], 0, pp, 1.0):
                    continue
                state['waypoints'] += 1
                return dict(x=ss[0], y=ss[1], floor=0, yaw=ss[2] + rng.uniform(-1.2, 1.2), duration=rng.uniform(4, 8),
                            activity='strolling', walk_activity='strolling')
            if not state['bench']:
                state['bench'] = True
                seats = [s for s in life.places.benches('PARK-BENCH') if life.seat_free(s, pp)]
                if seats:
                    s = min(seats, key=lambda q: math.hypot(q.x - pp.h.x, q.y - pp.h.y))
                    return dict(kind='sit', seat=s, activity='resting in the park', walk_activity='strolling')
            return None

        return TourTask(key, 'strolling', stops, outdoor=True, walk_activity='strolling')

    # ------------------------------------------------------------------ nurses
    def nurse_district(self, p):
        """Residents a nurse looks after: floors 0-1 (station on floor 1) or 1-2 (floor 2), on the side
        (east / west) of the station.  The two floor-2 stations both lie north of the atrium, so the
        old north / south split gave both floor-2 nurses the same two residents."""
        life = self.life
        res = [q for q in life.people.values() if q.role == 'resident' and q.home in life.campus.rooms]
        f = p.home_floor
        home = life.campus.rooms.get(p.home)
        east = (home['centroid'][0] >= 0.0) if home else (p.index % 2 == 0)
        floors = (0, 1) if f <= 1 else (1, 2)
        mine = [q for q in res if q.home_floor in floors and (life.campus.rooms[q.home]['centroid'][0] >= 0.0) == east]
        if not mine:
            mine = [q for q in res if q.home_floor in floors]
        return mine or res

    def care_holder(self, resident, nurse):
        """The other nurse that is on a care visit to `resident` right now (or None)."""
        for n in self.life.plist:
            if n is nurse or n.role != 'nurse' or n.data.get('care_of') != resident.id:
                continue
            cur = getattr(n.task, 'current', None) if n.task is not None else None
            if n.mode == 'routine' and cur is not None and cur.get('care') == resident.id:
                return n
        return None

    def nurse_task(self, p, key):
        life = self.life
        desk = next((s for s in life.places.room_seats(p.home) if s.id.endswith(':DESK')), None)
        night = key == 'night'
        p.data['round'] = []

        def stops(pp, k):
            q = pp.data.setdefault('round', [])
            pp.data.pop('care_of', None)
            if not q:
                district = self.nurse_district(pp)
                n = 2 if night else pp.rng.choice((2, 3))
                pick = pp.rng.sample(district, min(n, len(district)))
                q.append('desk')
                q.extend(pick)
            item = q.pop(0)
            while item != 'desk' and self.care_holder(item, pp) is not None:
                item = q.pop(0) if q else 'desk'          # with another nurse right now: next one
            if item == 'desk':
                d = pp.rng.uniform(90, 150) if night else pp.rng.uniform(35, 70)
                if desk is not None and life.seat_free(desk, pp):
                    return dict(kind='sit', seat=desk, activity='documenting', duration=d)
                spot = life.places.desks.get(pp.home)
                if spot is not None:
                    x, y, yaw, f = spot
                    return dict(x=x, y=y, floor=f, yaw=yaw, duration=d, activity='documenting', room=pp.home,
                                pose=A.DESK)
                room = life.campus.rooms.get(pp.home)
                if room is None:
                    return None
                c = room['centroid']
                return dict(x=c[0], y=c[1], floor=room['floor'], yaw=None, duration=d, activity='at the station',
                            room=pp.home)
            bed = life.places.bed_of(item.home)
            if bed is None:
                return None
            # at the foot of the bed, facing it: the side is where the resident gets in and out
            ax, ay = bed.x + 1.6 * math.cos(bed.yaw), bed.y + 1.6 * math.sin(bed.yaw)
            room = life.campus.rooms.get(bed.room)
            if room is not None and not point_in_poly(ax, ay, room['_poly']):
                ax, ay = bed.approach(bed.side, 1.25)
            yaw = math.atan2(bed.y - ay, bed.x - ax)
            pp.data['care_of'] = item.id
            return dict(x=ax, y=ay, floor=bed.floor, yaw=yaw, duration=pp.rng.uniform(10, 18),
                        activity='care visit (%s)' % item.name, room=bed.room, pose=A.DESK, walk_activity='care round',
                        care=item.id)

        return TourTask(key, 'care round', stops, walk_activity='care round')

    # ------------------------------------------------------------------ cook
    def cook_spots(self, p):
        if 'spots' in p.data:
            return p.data['spots']
        s = p.spec['start']
        x0, y0, yaw = s['x'], s['y'], s['yaw']
        tx, ty = -math.sin(yaw), math.cos(yaw)
        room = self.life.campus.rooms.get(p.home)
        out = []
        from walkgraph import point_in_poly
        for off in (-1.5, -0.5, 0.5, 1.5):
            x, y = x0 + off * tx, y0 + off * ty
            if room is None or point_in_poly(x, y, room['_poly']):
                out.append((x, y, yaw))
        if not out:
            out = [(x0, y0, yaw)]
        p.data['spots'] = out
        return out

    def cook_task(self, p, key):
        if key == 'off':
            return OffsiteTask(key, self.life.appear_point(p), walk_activity='end of shift')
        spots = self.cook_spots(p)

        def stops(pp, k):
            want = self.life.kitchen_robot_spot(pp, spots)
            if want is not None:
                x, y, yaw = want
                return dict(x=x, y=y, floor=0, yaw=yaw, pose=A.HANDOVER, duration=6.0, activity='loading a robot',
                            room=pp.home)
            x, y, yaw = spots[pp.rng.randrange(len(spots))]
            return dict(x=x, y=y, floor=0, yaw=yaw, pose=A.WORK, motion='work', duration=pp.rng.uniform(14, 30),
                        activity='cooking', room=pp.home)

        return TourTask(key, 'cooking', stops, walk_activity='in the kitchen')

    # ------------------------------------------------------------------ reception
    def reception_task(self, p, key):
        if key == 'off':
            return OffsiteTask(key, self.life.appear_point(p), walk_activity='going home')
        s = p.spec['start']
        x0, y0, yaw = s['x'], s['y'], s['yaw']
        tx, ty = -math.sin(yaw), math.cos(yaw)

        def stops(pp, k):
            if k % 3 == 2:
                off = pp.rng.choice((-0.9, 0.9))
                return dict(x=x0 + off * tx, y=y0 + off * ty, floor=0, yaw=yaw, duration=pp.rng.uniform(8, 16),
                            activity='reception', room=pp.home, pose=A.DESK)
            return dict(x=x0, y=y0, floor=0, yaw=yaw, duration=pp.rng.uniform(20, 45), activity='reception',
                        room=pp.home)

        return TourTask(key, 'reception', stops, walk_activity='reception')

    # ------------------------------------------------------------------ caretaker
    def caretaker_task(self, p, key):
        life = self.life
        if key == 'off':
            return OffsiteTask(key, life.appear_point(p), walk_activity='end of shift')
        if key == 'duty_inside':
            for rid in ('H-0-CAFE', 'H-0-PFARRHEIM'):
                seat = self.free_seat(p, rid)
                if seat is not None:
                    return SitTask(key, 'coffee break (rain)', seat)
            return None
        wg = life.wg
        targets = []
        for nid, a in getattr(wg, 'garden_spots', []):
            n = wg.nodes[nid]
            targets.append(dict(x=n['x'], y=n['y'], floor=0, yaw=a, pose=A.LOOK_DOWN, activity='gardening'))
        fence = wg.special.get('pasture_fence')
        if fence:
            n = wg.nodes[fence]
            targets.append(dict(x=n['x'], y=n['y'], floor=0, yaw=-math.pi / 2, pose=A.LEAN_FENCE,
                                activity='checking the animals'))
        for nid, n in wg.nodes.items():
            if n['kind'] == 'outdoor' and nid.startswith('O:') and n['y'] > -100:
                ss = wg.side_spot(nid)           # beside the path, looking at it
                if ss is not None:
                    targets.append(dict(x=ss[0], y=ss[1], floor=0, yaw=ss[2], pose=A.LOOK_DOWN,
                                        activity='checking the paths'))

        def stops(pp, k):
            free = [q for q in targets if not life.spot_taken(q['x'], q['y'], 0, pp, 1.2)]
            t = dict(pp.rng.choice(free or targets))
            t['duration'] = pp.rng.uniform(12, 26)
            t['walk_activity'] = 'patrolling'
            return t

        return TourTask(key, 'maintenance', stops, outdoor=True, walk_activity='patrolling')
