"""Smart sliding doors at the wing entrances (fire compartments) and the main entrance.

Each door has radar presence sensors on both sides: it opens when a robot comes within 4.5 m or
a person within 2.6 m on the same floor, and closes 2 s after the last presence. In a fire alarm
the wing doors are fire doors: they close and stay closed for the robots (status LED red) until the
all clear. They are doors on the escape routes, so an evacuee within 1.8 m still opens one; it closes
again 1.2 s after the last of them has passed.
The original alia delivery project opened its smart door over MQTT; the twin logs fire-door changes
and the main entrance in its event log (MQTT ``<root>/event`` too when a broker is configured) and
publishes every door's state on ``<root>/door/<id>``.
"""

import math

OPEN_TIME = 1.3       # s for a full stroke
HOLD = 2.0            # s to stay open after the last presence
ESCAPE_R = 1.8        # m: a person this close opens a locked fire door (escape route)
ESCAPE_HOLD = 1.2     # s it stays open after the last of them


class Door:
    def __init__(self, d, left, right, led):
        self.id = d['id']
        self.x, self.y, self.z = d['x'], d['y'], d['z']
        self.w = d['width']
        self.fire = d.get('fire_door', False)
        self.floor = d['floor']
        self.left = left.getField('translation') if left else None
        self.right = right.getField('translation') if right else None
        # panel heights are fixed: read once (every field read is a round trip to Webots)
        self.lz = self.left.getSFVec3f()[2] if self.left else 0.0
        self.rz = self.right.getSFVec3f()[2] if self.right else 0.0
        self.led = led
        self.open = 0.0
        self.target = 0.0
        self.hold_until = -1.0
        self.last_written = None
        self.led_state = None
        self.cycles = 0
        self.override = None     # None (presence radar) | 'open' | 'close'
        self.escape_until = -1.0
        self.fire_logged = set()  # fire-door log lines already written in this alarm (once per door and alarm)


class DoorSystem:
    def __init__(self, sup, campus):
        self.doors = []
        for d in campus.data['smart_doors']:
            did = 'DOOR_' + d['id'].replace('-', '_')
            left = sup.getFromDef(did + '_L')
            right = sup.getFromDef(did + '_R')
            led_shape = sup.getFromDef(did + '_LED')
            led = None
            if led_shape is not None:
                app = led_shape.getField('appearance').getSFNode()
                led = (app.getField('emissiveColor'), app.getField('baseColor'))
            self.doors.append(Door(d, left, right, led))
        self.events = []

    def update(self, t, dt, movers, fire_alarm=False):
        """``movers``: list of (x, y, z, kind) with kind 'robot' or 'person'."""
        for d in self.doors:
            fire_locked = fire_alarm and d.fire
            if not fire_alarm and d.fire_logged:
                d.fire_logged.clear()
            locked = fire_locked or d.override == 'close'
            want = d.override == 'open' and not fire_locked
            escape = False
            if fire_locked:
                # shut for the robots (their routes avoid it), pushed open by a person on the escape route
                for (x, y, z, kind) in movers:
                    if kind == 'person' and abs(z - d.z) <= 1.8 and (x - d.x) ** 2 + (y - d.y) ** 2 < ESCAPE_R ** 2:
                        d.escape_until = t + ESCAPE_HOLD
                        break
                escape = t < d.escape_until
            elif not locked and not want:
                for (x, y, z, kind) in movers:
                    if abs(z - d.z) > 1.8:
                        continue
                    r = 4.5 if kind == 'robot' else 2.6
                    if (x - d.x) ** 2 + (y - d.y) ** 2 < r * r:
                        want = True
                        break
            if want:
                d.hold_until = t + HOLD
            target = 1.0 if escape or (not locked and t < d.hold_until) else 0.0
            if target != d.target:
                d.target = target
                if fire_locked:
                    # each fire door logs its lock and its first opening for evacuees once per alarm, not every
                    # person who passes
                    what = 'opened for evacuees' if target > 0 else 'locked (fire)'
                    if what not in d.fire_logged:
                        d.fire_logged.add(what)
                        self.events.append(('door', 'Fire door %s %s' % (d.id, what)))
                else:
                    what = 'opening' if target > 0 else ('held closed' if locked else 'closing')
                    self.events.append(('door', 'Smart door %s %s' % (d.id, what)))
                if target > 0:
                    d.cycles += 1
            step = dt / OPEN_TIME
            if d.open < d.target:
                d.open = min(d.target, d.open + step)
            elif d.open > d.target:
                d.open = max(d.target, d.open - step)
            k = round(d.open, 3)
            if k != d.last_written and d.left and d.right:
                d.last_written = k
                slide = k * (d.w / 2 - 0.05)
                d.left.setSFVec3f([-d.w / 4 - slide, 0.0, d.lz])
                d.right.setSFVec3f([d.w / 4 + slide, 0.0, d.rz])
            led = 'red' if locked else ('green' if d.open > 0.05 else 'idle')
            if led != d.led_state and d.led:
                d.led_state = led
                col = {'red': [1.0, 0.08, 0.05], 'green': [0.1, 0.9, 0.35], 'idle': [0.25, 0.35, 0.45]}[led]
                d.led[0].setSFColor(col)
                d.led[1].setSFColor(col)

    def set_override(self, door_id, mode):
        """Operator override of one door (dashboard, API or MQTT): 'open' holds it open, 'close' keeps it
        shut (robots then wait in front of it), 'auto' returns it to its presence radar. A fire alarm
        still closes the fire doors."""
        mode = {'opened': 'open', 'closed': 'close', 'shut': 'close'}.get(mode.lower(), mode.lower())
        if mode not in ('open', 'close', 'auto'):
            return 'door %s: unknown mode %s' % (door_id, mode)
        hits = [d for d in self.doors if d.id == door_id or d.id.replace('-', '_') == door_id]
        if not hits:
            return 'door %s: no such door (%s)' % (door_id, ', '.join(d.id for d in self.doors))
        for d in hits:
            d.override = None if mode == 'auto' else mode
        return 'door %s set to %s' % (door_id, mode)

    def snapshot(self):
        return {d.id: round(d.open, 2) for d in self.doors}

    def drain_events(self):
        ev, self.events = self.events, []
        return ev
