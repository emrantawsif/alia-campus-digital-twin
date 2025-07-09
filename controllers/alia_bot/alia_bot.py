"""alia_bot: controller of the ALIA delivery robots (AliaBot PROTO) and of the outdoor rover.

Path following, the lidar safety layer and the screen/LED ring come from the tested robot core
(``libraries/python/aliabot_core.py``). This file adds what the campus needs on top:

* the fleet protocol of the twin (``aliatwin.protocol``): goto legs with keep-right lanes, board /
  alight / dock manoeuvres, hold / resume / cancel, screen text, payload load / unload, modes;
* a battery model (drains with distance and time, charges on a dock pad);
* the meal drawer's temperature (hot food cools slowly in the insulated drawer);
* the odometer and the 4 Hz status message for the fleet manager and the twin.

controllerArgs: --dock=DOCK3 --battery=0.78 [--outdoor]
"""

import math
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.normpath(os.path.join(HERE, '..', '..'))
sys.path.insert(0, os.path.join(PROJECT, 'libraries', 'python'))

from controller import Robot  # noqa: E402
from aliabot_core import INF, AliaBotController, Hmi  # noqa: E402
from aliatwin import protocol  # noqa: E402

DRAIN_PER_M = 0.0004       # 4 % per 100 m (tuned so charging shows up during a compressed campus day)
DRAIN_PER_S = 0.00002      # electronics, lidar, screen
CHARGE_PER_S = 0.008       # on the dock pad
MEAL_COOL_PER_S = 0.4 / 60.0
ARRIVE_TOL = 0.08          # a goto whose points all lie this close to the robot is already done (spec stop tolerance)
DOCK_V, DOCK_ZONE = 0.3, 1.5   # the charger pad is approached slowly over the last metres of a dock leg
GATE_MAX_AGE = 0.5         # a lidar gate hint older than this (or from the future) is ignored

STATE_OF = {'IDLE': 'idle', 'ALIGN': 'driving', 'DRIVING': 'driving', 'SLOWING': 'driving', 'DOCKING': 'driving',
            'BLOCKED': 'blocked', 'ARRIVED': 'arrived', 'STOPPED': 'held', 'ERROR': 'error'}


class CampusHmi(Hmi):
    LED = dict(Hmi.LED, RIDING=0x9B5CFF, CHARGING=0x00E5FF, WAITING=0xFFB000, PARKED=0xFF2020, LOADING=0xFFFFFF,
               UNLOADING=0xFFFFFF, BOARDING=0x9B5CFF)
    LABEL = dict(Hmi.LABEL, RIDING='Im Aufzug', CHARGING='Laedt', WAITING='Warte auf Aufzug', PARKED='Alarm: geparkt',
                 LOADING='Wird beladen', UNLOADING='Bitte entnehmen', BOARDING='Steige ein')
    BLINK = dict(Hmi.BLINK, PARKED=1.0)

    def __init__(self, base, ctrl):
        super().__init__(base.d, base.led, base.name)
        self.ctrl = ctrl

    def set_led(self, now, state):
        super().set_led(now, self.ctrl.display_state(state))

    def draw(self, now, state, dest, progress, remaining, force=False):
        # the core draws the progress bar with fillRectangle(width = bar * progress): never let it be 0
        super().draw(now, self.ctrl.display_state(state), self.ctrl.label, max(0.01, progress), remaining, force)


class AliaBot(AliaBotController):
    def __init__(self, robot, args):
        super().__init__(robot, args)
        self.hmi = CampusHmi(self.hmi, self)
        self.soc = max(0.0, min(1.0, float(self.opt.get('battery', '0.8'))))
        self.dock_id = self.opt.get('dock')
        self.outdoor = 'outdoor' in self.opt
        self.job = None
        self.leg = None
        self.kind = None
        self.label = 'Bereit'
        self.payload = None
        self.payload_temp = None
        self.odo = 0.0
        self.mode = 'normal'
        self.overlay = None          # riding | waiting | charging | loading | unloading | parked | boarding
        self.overlay_until = None
        self.last_xy = None
        self.t_status = -1.0
        self.floor = 0
        self.pads = self._dock_pads()
        # the sensor level of detail can be switched off for the whole run (as twin_core does): every lidar runs
        self.lidar_gate = os.environ.get('ALIA_LIDAR_GATE', '1') != '0'

    def _dock_pads(self):
        try:
            import json
            with open(os.path.join(PROJECT, 'data', 'campus.json'), encoding='utf-8') as fh:
                data = json.load(fh)
            nodes = {n['id']: n for n in data['nav']['nodes']}
            pads = [(nodes[d['node']]['x'], nodes[d['node']]['y']) for d in data['docks']]
            if data['pois'].get('parcel_station') in nodes:
                n = nodes[data['pois']['parcel_station']]
                pads.append((n['x'], n['y']))
            return pads
        except Exception:
            return []

    # ------------------------------------------------------------------ radio (twin protocol)
    def send(self, msg):
        # the core's own status/event messages use another protocol: keep the bus clean
        if 't' not in msg:
            return
        msg['from'] = self.name
        protocol.send(self.emitter, msg)

    def event(self, name, **kw):
        if name == 'arrived':
            self.on_arrived()

    def poll_radio(self):
        for msg in protocol.drain(self.receiver):
            if msg.get('from') == self.name or msg.get('to') not in (self.name, '*'):
                continue
            try:
                self.handle_twin(msg)
            except Exception:
                traceback.print_exc()

    def handle_twin(self, m):
        t = m.get('t')
        if t == 'goto':
            self.start_goto(m)
        elif t == 'hold':
            self.manual_stop = True
        elif t == 'resume':
            self.manual_stop = False
        elif t == 'cancel':
            self.halt()
        elif t == 'screen':
            self.label = m.get('text') or self.label
            icon = m.get('icon')
            if icon == 'riding':
                self.overlay = 'riding'
            elif icon == 'elevator' and self.overlay != 'riding':
                # queued for an elevator; a robot already in the cabin stays 'riding' (every goto resets the overlay)
                self.overlay = 'waiting'
        elif t == 'payload':
            if m.get('action') == 'load':
                self.payload = m.get('item') or 'item'
                self.payload_temp = m.get('temp')
                self.overlay = 'loading'
                self.overlay_until = self.robot.getTime() + 4.0
            else:
                self.overlay = 'unloading'
                self.overlay_until = self.robot.getTime() + 4.0
                self.payload = None
                self.payload_temp = None
        elif t == 'mode':
            prev = self.mode
            self.mode = m.get('mode', 'normal')
            if self.mode == 'alarm':
                self.label = 'ALARM'
            elif prev == 'alarm':
                # all clear: drop what the alarm left (a robot parked on its dock gets no goto or screen afterwards);
                # a label a goto or screen set during the alarm stays
                if self.label == 'ALARM':
                    self.label = 'Bereit'
                if self.overlay == 'parked':
                    self.overlay = None
        elif t == 'dump':
            # debug: {"t": "dump", "to": "ALIA-03", "file": "data/logs/scan.json"} -> range image + point cloud
            self.dump_scan(os.path.join(PROJECT, m.get('file') or 'data/logs/scan_%s.json' % self.name))

    def start_goto(self, m):
        kind = m.get('kind', 'drive')
        # the new leg is the one the fleet waits for, whatever becomes of it below: a goto is never dropped silently
        self.job, self.leg, self.kind = m.get('job'), m.get('leg'), kind
        self.label = m.get('label') or self.label
        self.overlay = 'boarding' if kind == 'board' else None
        self.manual_stop = False
        try:
            pts = [[float(p[0]), float(p[1])] for p in m.get('pts') or []]
            lanes = [float(x) for x in m.get('lanes') or []]
            lanes = (lanes + [0.0] * len(pts))[:len(pts)]
            # an alight leg ends on the landing, whose heading faces the cabin (it is the boarding heading): turning
            # to it there would only be undone by the next leg, so the robot stays facing out
            heading = None if kind == 'alight' else m.get('final_heading')
            if heading is not None:
                heading = float(heading)
                if not math.isfinite(heading):
                    raise ValueError('final_heading %r' % m.get('final_heading'))
            if pts and all(math.hypot(p[0] - self.x, p[1] - self.y) <= ARRIVE_TOL for p in pts):
                # the robot stands on the goal already (no path to plan): turn if asked, then report 'arrived'
                self.start_turn(heading, dict(cmd='goto', id=self.job, dest=m.get('label', '')))
                return
            # start from where the robot really is (it may stand in a door spur or on a dock pad), also when every
            # point is the same spot a few cm away
            if math.hypot(pts[0][0] - self.x, pts[0][1] - self.y) > 0.15 or \
                    all(math.hypot(p[0] - pts[0][0], p[1] - pts[0][1]) < 1e-6 for p in pts):
                pts.insert(0, [round(self.x, 3), round(self.y, 3)])
                lanes.insert(0, 0.0)
            lane = max(lanes)
            path = []
            for i, (p, l) in enumerate(zip(pts, lanes)):
                opts = {}
                if abs(l - lane) > 1e-3:
                    opts['offset'] = l
                if kind == 'dock' and i == len(pts) - 1:
                    opts['v'] = DOCK_V          # slow onto the charger pad (within DOCK_ZONE of it)
                path.append([p[0], p[1], opts] if opts else [p[0], p[1]])
            v_max = float(m.get('speed') or 0.9)
            # only the elevator manoeuvres are slow all the way; a dock leg is the drive home, slow at its end
            if kind in ('board', 'alight'):
                v_max = min(v_max, 0.3)
            if self.mode == 'night':
                v_max = min(v_max, 0.5)
            if self.outdoor:
                v_max = min(v_max, 1.2)
            core = dict(cmd='goto', id=self.job, dest=m.get('label', ''), path=path, heading=heading, v_max=v_max,
                        lane=lane, corner_radius=0.5 if kind in ('board', 'alight') else 6.0, safety='path',
                        plan=dict(v_zone=DOCK_ZONE) if kind == 'dock' else {})
            self.start_mission(core)
        except Exception:
            traceback.print_exc()
            self.goto_failed()

    def goto_failed(self):
        """A goto that cannot be planned: stop at once (the old leg must never finish later under the new leg's id)
        and report 'blocked', so that the fleet re-plans as for any robot that cannot go on."""
        self.halt()
        self.overlay = None
        self.state = 'BLOCKED'
        self.safety.blocked, self.safety.blocked_since = True, self.robot.getTime()

    def halt(self):
        """Drop the running leg: no tracker, wheels stopped, lidar off, no stale block."""
        self.tracker = None
        self.plan = None
        self.ml.setVelocity(0.0)
        self.mr.setVelocity(0.0)
        self.state = 'IDLE'
        self.set_lidar(False)
        self.safety.blocked, self.safety.blocked_since, self.safety.clear_since = False, None, None

    def on_arrived(self):
        msg = dict(t='arrived', job=self.job, leg=self.leg, kind=self.kind, x=round(self.x, 3), y=round(self.y, 3))
        self.send(msg)
        if self.kind == 'board':
            self.overlay = 'riding'
        elif self.kind == 'alight':
            self.overlay = None
        elif self.kind == 'dock':
            self.overlay = 'charging'
        if self.mode == 'alarm':
            self.overlay = 'parked'

    # ------------------------------------------------------------------ sensor level of detail
    def lidar_gate_open(self):
        """twin_core writes ``sense=0;t=<sim time>`` into customData, refreshed every gate update (128 ms), while
        nothing that moves (robot, person, a door that is not open) is within about 6.5 m on this floor. The planned
        paths keep clear of every wall, so the scan can only matter for moving things. Only a fresh stamp (at most
        GATE_MAX_AGE old, never from the future) closes the gate: without the hint (no twin, a frozen one, a value
        saved in the world by an earlier run or left from before a reset, ALIA_LIDAR_GATE=0) the lidar always runs.
        Boarding and leaving an elevator always scan (the cabin doors), and so does the outdoor rover."""
        if self.outdoor or self.kind in ('board', 'alight') or not self.lidar_gate:
            return True
        cd = self.robot.getCustomData() or ''
        if not cd.startswith('sense=0;t='):
            return True
        try:
            age = self.robot.getTime() - float(cd[len('sense=0;t='):].split(';', 1)[0])
        except ValueError:
            return True
        return not 0.0 <= age <= GATE_MAX_AGE

    def process_lidar(self, now):
        if not self.use_lidar or self.safety.mode == 'off':
            return super().process_lidar(now)
        if self.lidar_gate_open():
            if not self.lidar_on:
                self.set_lidar(True)
                # the gate opens > 2 m before anything moving can enter the checked corridor: drive on until the
                # first scan (one lidar period)
                self.first_scan_done = True
                self.d_free_scan = INF
            return super().process_lidar(now)
        if self.lidar_on:
            self.lidar.disable()
            self.lidar_on = False
            self.safety.hist = []
            self.safety.vel_hist = []
            self.safety.v_obs = 0.0
        self.first_scan_done = True
        self.d_free_scan = INF

    # ------------------------------------------------------------------ display state
    def display_state(self, core_state):
        if self.mode == 'alarm' and core_state in ('IDLE', 'ARRIVED'):
            return 'PARKED'
        if self.overlay in ('riding', 'charging', 'waiting', 'loading', 'unloading') and core_state in ('IDLE', 'ARRIVED'):
            return self.overlay.upper()
        if self.overlay == 'boarding' and core_state not in ('BLOCKED',):
            return 'BOARDING'
        return core_state

    def report_state(self):
        ds = self.display_state(self.state)
        if ds in ('RIDING',):
            return 'riding'
        if ds == 'WAITING':
            return 'waiting_elevator'
        if ds == 'BOARDING':
            return 'boarding'
        if ds == 'CHARGING':
            return 'charging'
        if ds in ('LOADING', 'UNLOADING'):
            return ds.lower()
        if ds == 'PARKED':
            return 'parked'
        if self.kind == 'alight' and self.state not in ('IDLE', 'ARRIVED'):
            return 'alighting'
        return STATE_OF.get(self.state, self.state.lower())

    def note_blocked(self, now):
        """Write what stopped the robot to data/logs/robot_<name>.log (pose, leg, closest lidar hit in robot and
        world frame); in an elevator manoeuvre or on the last metres to a charger pad also dump the full scan for
        offline analysis."""
        c = self.safety.closest
        cw, sw = math.cos(self.yaw), math.sin(self.yaw)
        hit = 'none'
        if c:
            hit = 'robot frame (%.3f, %.3f) world (%.3f, %.3f)' % (c[0], c[1], self.x + cw * c[0] - sw * c[1],
                                                                  self.y + sw * c[0] + cw * c[1])
        line = '%.2f blocked %s leg %s kind %s at (%.3f, %.3f) yaw %.3f d_free %.3f closest %s\n' % (
            now, self.job, self.leg, self.kind, self.x, self.y, self.yaw, min(self.safety.d_free, 99.0), hit)
        try:
            with open(os.path.join(PROJECT, 'data', 'logs', 'robot_%s.log' % self.name), 'a', encoding='utf-8') as fh:
                fh.write(line)
            tr = self.tracker
            at_pad = self.kind == 'dock' and tr is not None and tr.plan.length - tr.s < DOCK_ZONE
            # (a dock leg is the whole drive home; a goto that failed to plan has no scan at all)
            if self.lidar_on and (self.kind in ('board', 'alight') or at_pad):
                self.dump_scan(os.path.join(PROJECT, 'data', 'logs', 'scan_%s_%d.json' % (self.name, int(now))))
        except OSError:
            pass

    # ------------------------------------------------------------------ main loop additions
    def tick(self):
        prev_state = self.state
        super().tick()
        now = self.robot.getTime()
        dt = self.dt
        if self.state == 'BLOCKED' and prev_state != 'BLOCKED':
            self.note_blocked(now)
        z = self.gps.getValues()[2]
        self.floor = max(0, min(2, int(math.floor((z + 0.8) / 3.2))))
        # odometer and battery
        if self.last_xy is not None:
            d = math.hypot(self.x - self.last_xy[0], self.y - self.last_xy[1])
            if d < 0.5:  # ignore elevator jumps and teleports
                self.odo += d
                self.soc -= DRAIN_PER_M * d
        self.last_xy = (self.x, self.y)
        self.soc -= DRAIN_PER_S * dt
        on_pad = any(math.hypot(self.x - px, self.y - py) < 0.35 for px, py in self.pads) and abs(self.v_meas) < 0.02
        charging = on_pad and self.floor == 0 and self.soc < 0.999
        if charging:
            self.soc += CHARGE_PER_S * dt
            if self.overlay is None or self.overlay == 'charging':
                self.overlay = 'charging'
        elif self.overlay == 'charging' and not on_pad:
            self.overlay = None
        self.soc = max(0.0, min(1.0, self.soc))
        if self.payload_temp is not None:
            self.payload_temp = max(20.0, self.payload_temp - MEAL_COOL_PER_S * dt)
        if self.overlay_until is not None and now >= self.overlay_until:
            self.overlay = None
            self.overlay_until = None
        if now - self.t_status >= 0.25 - 1e-9:
            self.t_status = now
            tr = self.tracker
            prog = (tr.s / tr.plan.length) if (tr is not None and tr.plan.length > 0) else (1.0 if self.state == 'ARRIVED' else 0.0)
            self.send(dict(t='status', x=round(self.x, 3), y=round(self.y, 3), z=round(z, 3), yaw=round(self.yaw, 3),
                           floor=self.floor, v=round(self.v_meas, 2), soc=round(self.soc, 4), state=self.report_state(),
                           job=self.job, leg=self.leg, progress=round(prog, 3),
                           blocked_s=round(self.safety.blocked_for(now), 1), payload=self.payload,
                           payload_temp=round(self.payload_temp, 1) if self.payload_temp is not None else None,
                           odo=round(self.odo, 1), charging=charging, label=self.label, outdoor=self.outdoor))


def main():
    from aliatwin.profiling import run_profiled
    robot = Robot()
    try:
        run_profiled('alia_bot_%s' % robot.getName(), AliaBot(robot, sys.argv[1:]).run)
    except Exception:
        log_dir = os.path.join(PROJECT, 'data', 'logs')
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, 'crash_%s.log' % robot.getName()), 'w', encoding='utf-8') as fh:
            fh.write(traceback.format_exc())
        raise


if __name__ == '__main__':
    main()
