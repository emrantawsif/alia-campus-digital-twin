"""A stand-alone stand-in for the twin_core controller, for developing the dashboard without Webots.

    python tools/mock_twin_server.py [--port 8765] [--scale 60]

It runs the real campus, weather and building models and moves pretend robots along the real
navigation graph (elevator rides are simplified), so every field of the API is populated with
plausible, changing data. Commands posted to /api/command are applied where it makes sense.
"""

import argparse
import datetime as dt
import math
import os
import random
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))

from aliatwin import building, campus, clock, solar, weather  # noqa: E402
from aliatwin.webapi import WebAPI, campus_for_web  # noqa: E402

COLORS = ['#27347f', '#1a8c8c', '#d96b1a', '#8c40a6', '#338c40', '#cc334d']
KINDS = [('meal', 'Lunch'), ('meds', 'Medication'), ('linen', 'Clean linen'), ('parcel', 'Parcel'),
         ('water', 'Water'), ('lab', 'Lab samples'), ('supplies', 'Care supplies')]


class MockRobot:
    def __init__(self, name, color, node, c):
        self.name, self.color, self.c = name, color, c
        n = c.nav.nodes[node]
        self.x, self.y, self.floor, self.yaw = n['x'], n['y'], n['floor'], 0.0
        self.z = n['z']
        self.path = []
        self.state = 'charging'
        self.soc = random.uniform(0.5, 0.95)
        self.task = None
        self.wait = 0.0
        self.odo = 0.0
        self.dock = node
        self.v = 0.0

    def go(self, target):
        start = self.c.nav.nearest(self.x, self.y, self.floor)
        path, _ = self.c.nav.plan(start, target)
        if path:
            self.path = [self.c.nav.nodes[p] for p in path]
            self.state = 'driving'

    def step(self, dt_s):
        if self.wait > 0:
            self.wait -= dt_s
            self.v = 0.0
            return
        if not self.path:
            self.v = 0.0
            if self.state == 'driving':
                self.state = 'arrived'
            return
        n = self.path[0]
        if n['floor'] != self.floor:  # elevator ride: glide vertically
            self.state = 'riding'
            dz = n['z'] - self.z
            self.z += max(-1.0, min(1.0, dz)) * dt_s
            if abs(n['z'] - self.z) < 0.05:
                self.z = n['z']
                self.floor = n['floor']
                self.path.pop(0)
                self.state = 'driving'
            return
        dx, dy = n['x'] - self.x, n['y'] - self.y
        d = math.hypot(dx, dy)
        step = 0.9 * dt_s
        if d <= step:
            self.x, self.y = n['x'], n['y']
            self.path.pop(0)
        else:
            self.x += dx / d * step
            self.y += dy / d * step
            self.yaw = math.atan2(dy, dx)
        self.v = 0.9
        self.odo += step
        self.soc = max(0.05, self.soc - 0.00004 * step)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--scale', type=float, default=60.0)
    ap.add_argument('--start', default='2026-06-21T07:00')
    args = ap.parse_args()
    random.seed(3)
    c = campus.load()
    b = building.BuildingModel(c)
    w = weather.WeatherEngine(c.geo['lat'], c.geo['lon'], mode='story')
    clk = clock.CampusClock(dt.datetime.fromisoformat(args.start), scale=args.scale)
    api = WebAPI(os.path.join(ROOT, 'dashboard'), campus=campus_for_web(c.data), port=args.port)
    print('mock twin at', api.start(), flush=True)
    robots = [MockRobot(spec['name'], COLORS[i], c.docks[spec['dock']]['node'], c)
              for i, spec in enumerate(c.robots)]
    dests = [r for r in c.data['rooms'] if r['nav'] and r['kind'] in ('common', 'care', 'apartment', 'nurse')]
    tasks, done, events, alerts = [], [], [], []
    next_id = [1]
    people = [dict(id=h['id'], name=h['name'], role=h['role'], x=h['start']['x'], y=h['start']['y'], floor=h['floor'],
                   activity='resting', room=h.get('home')) for h in c.humans]
    alarm = None
    history = {k: [] for k in ('t', 'temp_out', 'pv_kw', 'load_kw', 'grid_kw', 'batt_soc', 'avg_temp', 'max_co2',
                               'deliveries', 'ghi')}
    sim = 0.0
    last_hist = None
    view = dict(cutaway=3, camera='aerial', follow=None, tour=False)
    t_wall = time.time()
    tick = 0
    while True:
        time.sleep(0.1)
        now_wall = time.time()
        dt_s = min(0.5, now_wall - t_wall)
        t_wall = now_wall
        sim += dt_s
        tick += 1
        # commands arrive checked by WebAPI.validate (400 otherwise), as with the real twin
        for cmd in api.commands():
            k = cmd.get('cmd')
            try:
                if k == 'time_scale':
                    clk.set_scale(float(cmd.get('value', 30)), sim)
                elif k == 'jump_time' and 'hour' in cmd:
                    n = clk.now(sim)
                    hh = float(cmd['hour'])
                    clk.jump(n.replace(hour=int(hh) % 24, minute=int((hh % 1) * 60), second=0), sim)
                elif k == 'weather':
                    w.set_mode(cmd.get('mode', 'manual'), cmd.get('condition'))
                elif k == 'scenario' and cmd.get('name') == 'fire_drill':
                    alarm = dict(kind='fire', room='W5-1-03', zone='W5', floor=1, since=clk.now(sim).strftime('%H:%M'),
                                 text='Smoke detector 5.1.03 (drill)', evacuated=0, to_evacuate=14, acknowledged=False)
                    alerts.append(dict(id=len(alerts) + 1, time=clk.now(sim).strftime('%H:%M'), level='alarm',
                                       text='FIRE ALARM (drill) - Short-term Care, 1st floor', room='W5-1-03'))
                elif k == 'all_clear':
                    alarm = None
                elif k == 'approve':
                    for t in tasks:
                        if t['id'] == int(cmd['task']):
                            t['state'] = 'queued'
                            t['needs_approval'] = False
                elif k == 'cutaway':
                    view['cutaway'] = int(cmd.get('floor', 3))
                elif k == 'camera':
                    view['camera'] = cmd.get('preset', 'aerial')
                    view['follow'] = cmd.get('target')
                text = 'Dashboard: %s' % cmd
            except (TypeError, ValueError) as e:
                text = 'Dashboard: command %s failed (%s)' % (k, e)
            events.append(dict(time=clk.now(sim).strftime('%H:%M'), kind='command', text=text))
        loc = clk.now(sim)
        utc = clock.local_to_utc(loc)
        dtc = clk.campus_seconds(dt_s)
        snap = w.update(loc, utc, dtc)
        b.step(dtc, loc.hour + loc.minute / 60.0, snap, {}, robots_charging_kw=0.6 * sum(r.state == 'charging' for r in robots),
               elevators_kw=1.0, alarm=alarm)
        # tasks
        if random.random() < 0.02 * dt_s * 10 and len(tasks) < 10:
            kind, label = random.choice(KINDS)
            dest = random.choice(dests)
            t = dict(id=next_id[0], kind=kind, label='%s to %s' % (label, dest['id']), origin='H-0-KITCHEN',
                     dest=dest['id'], robot=None, state='awaiting_approval' if kind == 'meds' else 'queued', priority=1,
                     created=loc.strftime('%H:%M'), eta_s=None, needs_approval=kind == 'meds')
            next_id[0] += 1
            tasks.append(t)
            events.append(dict(time=loc.strftime('%H:%M'), kind='task', text='New task #%d %s' % (t['id'], t['label'])))
        for r in robots:
            if r.task is None and r.state in ('charging', 'arrived', 'idle'):
                q = next((t for t in tasks if t['state'] == 'queued'), None)
                if q and r.soc > 0.3:
                    q['state'] = 'to_dropoff'
                    q['robot'] = r.name
                    r.task = q
                    r.go(c.rooms[q['dest']]['nav'])
            r.step(dt_s)
            if r.task and r.state == 'arrived':
                r.task['state'] = 'done'
                done.insert(0, r.task)
                tasks.remove(r.task)
                events.append(dict(time=loc.strftime('%H:%M'), kind='task', text='%s delivered #%d' % (r.name, r.task['id'])))
                r.task = None
                r.wait = 4.0
                r.state = 'idle'
            if r.task:
                r.task['eta_s'] = int(len(r.path) * 3)
        for p in people:
            if p['floor'] == 0 and random.random() < 0.3:
                p['x'] += random.uniform(-0.3, 0.3)
                p['y'] += random.uniform(-0.3, 0.3)
        if alarm:
            alarm['evacuated'] = min(alarm['to_evacuate'], alarm['evacuated'] + (1 if random.random() < 0.1 else 0))
        # history every 5 campus minutes
        key = (loc.hour * 60 + loc.minute) // 5
        if key != last_hist:
            last_hist = key
            history['t'].append(loc.strftime('%H:%M'))
            history['temp_out'].append(snap['temp_c'])
            history['pv_kw'].append(b.energy['pv_kw'])
            history['load_kw'].append(b.energy['load_kw'])
            history['grid_kw'].append(b.energy['grid_kw'])
            history['batt_soc'].append(b.energy['batt_soc'])
            s = b.summary()
            history['avg_temp'].append(s['avg_temp'])
            history['max_co2'].append(s['max_co2'])
            history['deliveries'].append(len(done))
            history['ghi'].append(snap['ghi_wm2'])
            for k in history:
                del history[k][:-288]
            api.publish_history(history)
        rise, noon, sset = solar.sun_times(loc.date(), c.geo['lat'], c.geo['lon'])
        # elevators in the twin's shapes: floor is a display floor (the nearest one while moving), riders a list
        lifts = []
        for eid, z, moving, target, doors, trips in (
                ('E1', 1.6 + 1.6 * math.sin(sim / 9), True, 1 if math.cos(sim / 9) > 0 else 0, 'closed', int(sim / 20)),
                ('E2', 0.0, False, None, 'open', int(sim / 25))):
            e = c.elevators[eid]
            fl = int(round(z / c.floor_height))
            lifts.append(dict(id=eid, z=round(z, 3), floor=fl, nearest=fl, target=target, moving=moving, doors=doors,
                              mode='normal', trips=trips,
                              riders=[r.name for r in robots if r.state == 'riding' and math.hypot(r.x - e['x'], r.y - e['y']) < 1.3]))
        state = dict(
            sim_time=round(sim, 2),
            clock=dict(local=loc.isoformat(timespec='seconds'), hour=round(loc.hour + loc.minute / 60, 3), scale=clk.scale,
                       live=clk.live, weekday=loc.strftime('%A'),
                       sunrise=clock.utc_to_local(rise).strftime('%H:%M') if rise else None,
                       sunset=clock.utc_to_local(sset).strftime('%H:%M') if sset else None,
                       daylight=snap['sun_el'] > -0.8, paused=clk.scale == 0),
            weather=snap, energy=b.energy, today={k: round(v, 1) for k, v in b.today.items()},
            building=b.summary(), rooms=b.room_snapshot(),
            robots=[dict(name=r.name, x=round(r.x, 2), y=round(r.y, 2), z=round(r.z, 2), yaw=round(r.yaw, 3),
                         floor=r.floor, state=r.state, soc=round(r.soc, 3), v=r.v, task=r.task['id'] if r.task else None,
                         label=r.task['label'] if r.task else ('Charging' if r.state == 'charging' else 'Idle'),
                         payload=r.task['kind'] if r.task else None, payload_temp=65.0 if r.task else None,
                         charging=r.state == 'charging', odo_km=round(r.odo / 1000, 2), color=r.color, outdoor=False)
                    for r in robots],
            elevators=lifts,
            doors={d: (1.0 if (tick // 30 + i) % 5 == 0 else 0.0) for i, d in enumerate(c.smart_doors)},
            people=people,
            animals=dict(sheep=[[s['x'], s['y']] for s in c.outdoor.get('sheep', [])], sheltered=0),
            tasks=dict(active=[t for t in tasks if t['robot']], queue=[t for t in tasks if not t['robot']], done=done[:15]),
            kpi=dict(deliveries_today=len(done), avg_delivery_min=5.8, on_time_pct=97, distance_km=round(sum(r.odo for r in robots) / 1000, 2),
                     elevator_trips=int(sim / 11), approvals_pending=sum(1 for t in tasks if t['needs_approval']),
                     robots_busy=sum(1 for r in robots if r.task), robots_charging=sum(1 for r in robots if r.state == 'charging'),
                     queue_len=sum(1 for t in tasks if not t['robot']),
                     queued=sum(1 for t in tasks if not t['robot'] and t.get('state') == 'queued')),
            alarm=alarm, alerts=alerts[-20:], events=events[-60:], view=view)
        api.publish(state)


if __name__ == '__main__':
    main()
