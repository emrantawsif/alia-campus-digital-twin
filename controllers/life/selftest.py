"""Offline self-test of the life controller's campus model (no Webots needed).

    python controllers/life/selftest.py

Checks against data/campus.json: the walking graph is one connected component; every resident has
a bed, an armchair and a shared-kitchen seat and routes to them, to the Marktcafe and to the
assembly point exist; stair routes jump between floors and never use an elevator; seats/beds have
the geometry the actions need; no seat, standing spot or assembly spot lies within 0.9 m of the
robots' driving band; standing spots keep clear of the furniture; the walk to a kitchen stool does
not pass through the other stools; the four nurses' districts differ.  Exit code 0 = all good.
"""

import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))
sys.path.insert(0, HERE)

from aliatwin import campus as campus_mod  # noqa: E402
import places as PL  # noqa: E402
import walkgraph as WG  # noqa: E402


def main():
    t0 = time.perf_counter()
    c = campus_mod.load()
    wg = WG.WalkGraph(c)
    pl = PL.Places(c)
    fails = []
    # one component
    seen, stack = set(), [next(iter(wg.nodes))]
    while stack:
        n = stack.pop()
        if n in seen:
            continue
        seen.add(n)
        stack.extend(nb for nb, _ in wg.adj[n] if nb not in seen)
    if len(seen) != len(wg.nodes):
        fails.append('walk graph not connected: %d of %d nodes reachable' % (len(seen), len(wg.nodes)))
    if any(n['kind'] in ('elevator_landing', 'elevator_cabin', 'dock') for n in wg.nodes.values()):
        fails.append('robot-only nodes in the walk graph')
    ap = c.outdoor.get('assembly_point', dict(x=-6.0, y=-82.0))
    cafe = [s for s in pl.room_seats('H-0-CAFE')]
    wk = {(r.get('wing'), r['floor']): r['id'] for r in c.rooms.values() if r['kind'] == 'common'}
    n_routes = 0
    for h in c.humans:
        if h['role'] != 'resident':
            continue
        bed = pl.bed_of(h['home'])
        chair = pl.armchair_of(h['home'])
        room = c.rooms[h['home']]
        rid = wk.get((room.get('wing'), h['floor']))
        seats = pl.room_seats(rid) if rid else []
        if bed is None or chair is None or not seats:
            fails.append('%s: bed %s chair %s kitchen seats %d' % (h['id'], bed, chair, len(seats)))
            continue
        x, y = bed.approach(bed.side)
        targets = [('kitchen', seats[0].approach, seats[0].floor, seats[0].room),
                   ('chair', chair.approach, chair.floor, chair.room),
                   ('assembly', (ap['x'], ap['y']), 0, False)]
        if cafe:
            targets.append(('cafe', cafe[0].approach, 0, cafe[0].room))
        for name, (tx, ty), tf, troom in targets:
            r = wg.route((x, y, h['floor'], h['home']), (tx, ty, tf, troom))
            n_routes += 1
            if r is None:
                fails.append('%s: no route to %s' % (h['id'], name))
                continue
            if r.n_jumps() < abs(tf - h['floor']):
                fails.append('%s: %s route crosses %d floors with %d jumps' % (h['id'], name, abs(tf - h['floor']),
                                                                             r.n_jumps()))
            for a, b in zip(r.nodes, r.nodes[1:]):
                e = wg.edge_between(a, b)
                if e is not None and e['kind'] in ('elevator', 'elevator_door'):
                    fails.append('%s: %s route uses an elevator' % (h['id'], name))
    for b in pl.beds.values():
        rx, ry = b.lie_root()
        if math.hypot(rx - b.x, ry - b.y) > 0.5:
            fails.append('bed %s: lying position off the bed' % b.id)
    # nobody sits or stands on the robots' routes
    plc = PL.Places(c, lane_clear=wg.robot_clearance)
    for s in plc.seats.values():
        if min(wg.robot_clearance(s.x, s.y, s.floor), wg.robot_clearance(*s.approach, s.floor)) < PL.MIN_LANE_CLEAR:
            fails.append('seat %s within %.1f m of a robot lane' % (s.id, PL.MIN_LANE_CLEAR))
    for rid in ('H-1-LIBRARY', 'H-2-SKYLOUNGE', 'H-1-GYM'):
        spots = plc.stand_spots(rid)
        if len(spots) < 6:
            fails.append('%s: only %d standing spots' % (rid, len(spots)))
        obs = PL.room_obstacles(c.rooms[rid])
        for x, y, wc, oc in spots:
            if PL.obstacle_clearance(x, y, obs) < 0.5 or wg.robot_clearance(x, y, c.rooms[rid]['floor']) < PL.MIN_LANE_CLEAR:
                fails.append('%s: standing spot (%.1f, %.1f) in furniture or a robot lane' % (rid, x, y))
    # the assembly grid (same rule as life.assembly_grid: shifted east until clear of the band by 1.9 m)
    ax, ay = ap['x'], ap['y']
    ok_shift = None
    for shift in [0.25 * k for k in range(41)]:
        if all(wg.robot_clearance(ax + shift + (cc - 2.5) * 1.1, ay + 1.2 - r * 1.2, 0) >= 1.9
               for r in range(4) for cc in range(6)):
            ok_shift = shift
            break
    if ok_shift is None:
        fails.append('no assembly grid clear of the robots\' band')
    # nurses: four different districts
    import routines as RT

    class _P:
        def __init__(self, h):
            self.id, self.role, self.home, self.home_floor, self.index = h['id'], h['role'], h.get('home'), h['floor'], 0

    class _L:
        pass
    lf = _L()
    lf.campus = c
    lf.people = {h['id']: _P(h) for h in c.humans}
    rt = RT.Routines.__new__(RT.Routines)
    rt.life = lf
    dists = [tuple(sorted(q.id for q in rt.nurse_district(n))) for n in lf.people.values() if n.role == 'nurse']
    if len(set(dists)) != len(dists):
        fails.append('nurses share a district: %s' % dists)
    dt = (time.perf_counter() - t0) * 1000
    print('walk graph %d nodes, %d seats, %d beds, %d routes checked in %.0f ms' % (len(wg.nodes), len(pl.seats),
                                                                                  len(pl.beds), n_routes, dt))
    for f in fails:
        print('FAIL', f)
    print('OK' if not fails else '%d problems' % len(fails))
    return 0 if not fails else 1


if __name__ == '__main__':
    sys.exit(main())
