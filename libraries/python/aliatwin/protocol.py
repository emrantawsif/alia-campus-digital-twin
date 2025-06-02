"""Radio protocol between the controllers (Webots Emitter/Receiver, JSON text, type "radio").

Channels
    FLEET (1)   fleet_manager <-> delivery robots
    ELEV  (2)   fleet_manager <-> elevators E1/E2 (controller ``elevator``), twin_core -> elevators
    TWIN  (3)   twin_core <-> everybody (environment, commands, alarms), life <-> twin_core

twin_core listens on channel -1 (all channels) as the twin's data bus monitor.

Every message is a JSON object with ``t`` (type). Addressed messages carry ``to``; senders put
``from``. Unknown fields are ignored, so new fields can be added without breaking anyone.

Fleet -> robot
    {"t": "goto", "to": "ALIA-03", "job": 17, "leg": 0, "pts": [[x, y], ...], "lanes": [..], "floor": 1,
     "final_heading": 1.57 | null, "speed": 0.9, "label": "Lunch to 5.1 WK", "kind": "drive|board|alight|dock"}
        every goto replaces the running leg (an alight leg ignores final_heading: it ends facing out of the
        cabin); one whose points all lie within 0.08 m of the robot is answered with "arrived" (after the turn
        to final_heading), one that cannot be planned stops the robot, which then reports itself blocked until
        the next goto (state "blocked", or "alighting" on an alight leg, with a growing blocked_s)
    {"t": "hold" | "resume" | "cancel", "to": "ALIA-03"}
    {"t": "screen", "to": "ALIA-03", "text": "...", "icon": "meal"}
        icon: the payload kind, "elevator" (queued for a lift: state waiting_elevator) or "riding" (in the
        cabin: state riding)
    {"t": "payload", "to": "ALIA-03", "action": "load|unload", "item": "meal", "temp": 68.0}
    {"t": "mode", "to": "*", "mode": "normal|night|alarm"}
Robot -> fleet (4 Hz)
    {"t": "status", "from": "ALIA-03", "x", "y", "z", "yaw", "floor", "v", "soc", "state", "job", "leg",
     "progress", "blocked_s", "payload", "payload_temp", "odo", "charging"}
    {"t": "arrived", "from": "ALIA-03", "job": 17, "leg": 0}
Fleet -> elevators
    {"t": "call", "to": "E1", "floor": 2, "by": "ALIA-03"}      move the cabin and open the doors there
    {"t": "doors", "to": "E1", "open": true | false}
    {"t": "hold", "to": "E1", "s": 15}                        keep the doors open while boarding
        repeat it every 6 s while the robot passes the doors, then "call" / "doors" open=false once it is through:
        a fire / power-cut recall waits for a robot passing them (at most 20 s), but believes a hold only for 7 s
        after it was sent, or for 10 s after the alarm if a robot was passing the doors at that moment
Twin core -> elevators (channel 2)
    {"t": "cmd", "to": "elevators", "cmd": "alarm" | "all_clear" | "power", "kind": "fire", "grid": true | false}
        fire mode: queued calls are dropped, the cabin goes to floor 0 (no door opens before) and stays there
        until all_clear; a power cut takes E2 out of service at floor 0 until the grid returns
Elevators -> all (4 Hz per cabin)
    {"t": "elevator", "from": "E1", "z", "floor", "nearest", "target", "moving", "doors", "door_open", "mode",
     "trips", "energy_wh", "state", "queue", "fault"}
        floor is the levelled floor, null while the cabin travels (the fleet relies on that); nearest is the
        closest floor; mode is normal | fire | out_of_service
Twin core -> all (1 Hz, and at once after a campus clock jump)
    {"t": "env", "clock": "2026-06-21T14:03:00", "hour": 14.05, "scale": 30, "epoch": 3, "day": true,
     "weather": {...}, "alarm": null | {"kind": "fire", "zone": "W5", "floor": 1, "room": "W5-1-03"},
     "power": "grid|island"}
        epoch: +1 at every clock jump (jump_time, night_round, live mode switched on); the fleet's schedule then
        starts over as at the start of a run
    {"t": "cmd", "to": "fleet" | "life", "cmd": "...", ...}      (the elevators' cmd goes on channel 2, above)
Fleet -> all (1 Hz) / on change
    {"t": "fleet", "from": "fleet", "tasks": {"active": [...], "queue": [...first 30], "done": [...last 15]},
     "queue_len": 12, "kpi": {..., "queue_len", "queued"}, "robots": {name: {mode, phase, task, step}},
     "lifts": {"E1": {owner, queue, in_service}}}
    {"t": "task", "from": "fleet", "task": {...}}           whenever a task changes state
    {"t": "fleet_event", "from": "fleet", "kind": "task", "text": "..."}     a line for the event log
Life -> twin (1 Hz)
    {"t": "people", "from": "life", "people": [{"id", "name", "role", "x", "y", "floor", "activity", "room",
     "mode"}], "sheep": [[x, y], ...], "sheep_sheltered": 3, "goats": [...], "goats_sheltered": 2,
     "dog": [x, y], "van": {...}}
        x, y and floor are null for a person who is away (off site)
    {"t": "life_event", "from": "life", "event": "evacuation" | "helped_up" | "van_arrived" | ..., "text": "..."}
"""

import json

FLEET = 1
ELEV = 2
TWIN = 3
ALL = -1


def encode(msg):
    """JSON as UTF-8 bytes. Emitter.send(str) passes the character count as the byte count and
    truncates non-ASCII text (umlauts in German room names), so always send bytes."""
    return json.dumps(msg, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def decode(data):
    try:
        if isinstance(data, (bytes, bytearray)):
            data = data.decode('utf-8')
        m = json.loads(data)
        return m if isinstance(m, dict) else None
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


def drain(receiver):
    """Read every pending message of a Webots Receiver as dicts (oldest first)."""
    out = []
    while receiver.getQueueLength() > 0:
        try:
            data = receiver.getBytes()
        except Exception:
            data = None
        receiver.nextPacket()
        if data:
            m = decode(data)
            if m is not None:
                out.append(m)
    return out


def send(emitter, msg, channel=None):
    if channel is not None and emitter.getChannel() != channel:
        emitter.setChannel(channel)
    emitter.send(encode(msg))
