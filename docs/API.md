# ALIA Digital Twin: web API

The `twin_core` supervisor controller serves the dashboard and this API on
`http://127.0.0.1:8765` (next free port if busy; the URL is printed in the Webots console).
Everything is JSON. The same API is served by `tools/mock_twin_server.py` (no Webots needed),
which runs the real building/weather models with simulated robots, for dashboard development.
The API answers only the dashboard's own origin: a request with another `Origin` or an unknown
`Host` gets 403, and there are no CORS headers (scripts calling `127.0.0.1` or `localhost` are fine).

## `GET /api/campus`

Static model for drawing the plans (subset of `data/campus.json`):

```json
{
  "name": "ALIA Campus ...",
  "geo": {"lat": 49.639106, "lon": 12.048203, "timezone": "Europe/Berlin"},
  "floors": [{"index": 0, "z": 0.0, "name": "EG (ground floor)"}, ...],
  "hub": {"void_r": 10.0, "gallery_r": 13.0, "apothem": 19.0, "octagon": [[x, y], ...]},
  "wings": [{"id": "W5", "name_en": "Short-term Care", "name_de": "Kurzzeitpflege", "angle": 180,
             "use": "care", "number": 5, "footprints": {"0": [[x, y], ...], "1": [...], "2": [...]}}],
  "rooms": [{"id": "W5-1-03", "floor": 1, "zone": "W5", "kind": "care", "name_en": "Care room",
             "name_de": "Pflegezimmer", "poly": [[x, y], ...], "centroid": [x, y], "area": 22.4}],
  "corridors": [{"floor": 1, "zone": "W5", "poly": [[x, y], ...]}],
  "walls": [{"a": [x, y], "b": [x, y], "floor": 1, "kind": "ext|int|glass|rail", "openings": [[t0, t1, "door|window|smartdoor"]]}],
  "elevators": [{"id": "E1", "x": 3.02, "y": 7.30, "angle": 1.178}],
  "docks": [{"id": "DOCK1", "x": 18.45, "y": 2.3}],
  "smart_doors": [{"id": "W5-1", "floor": 1, "x": -19.0, "y": 0.0, "angle": 4.71, "width": 2.0}],
  "outdoor": {"site": [[x, y]...], "roads": [{"name", "pts", "width"}], "paths": {"name": [[x, y]...]},
              "pond": {"cx", "cy", "rx", "ry", "angle"}, "pasture": [[x, y]...], "playground": {"cx", "cy", "r"},
              "sensory_garden": {"cx", "cy", "r"}, "parking": {...}, "parcel_station": {"x", "y"},
              "weather_station": {"x", "y"}, "assembly_point": {"x", "y"}},
  "room_fields": ["temp_c", "rh", "co2_ppm", "occupancy", "lux", "window_open", "blinds", "light", "heating_w", "smoke"]
}
```

Coordinates: metres, x = east, y = north, origin = centre of the Marktplatz atrium.

## `GET /api/state` and `GET /api/stream`

`/api/state` returns one snapshot; `/api/stream` is a Server-Sent Events stream (`event: state`,
about 3 per second wall-clock) of the same snapshot.

```json
{
  "sim_time": 512.3,
  "clock": {"local": "2026-06-21T14:03:20", "hour": 14.06, "scale": 30, "live": false,
            "weekday": "Sunday", "sunrise": "05:08", "sunset": "21:20", "daylight": true, "paused": false},
  "weather": {"condition": "partly_cloudy", "source": "story", "mode": "story", "temp_c": 22.8, "rh": 58,
              "wind_ms": 3.4, "gust_ms": 5.1, "wind_dir": 252, "precip_mm_h": 0.0, "cloud": 0.42,
              "visibility_m": 20000, "ghi_wm2": 812, "uv_index": 6.1, "pm25": 7.9, "pressure_hpa": 1012.3,
              "sun_az": 213.4, "sun_el": 55.1, "moon_az": 80.2, "moon_el": -12.0, "moon_illum": 0.43,
              "snow_cm": 0.0, "wetness": 0.0, "pond_level_m": 0.0, "rain_today_mm": 0.0, "lightning": false},
  "energy": {"pv_kw": 137.7, "load_kw": 80.2, "grid_kw": -57.6, "batt_kw": 0.0, "batt_soc": 0.97,
             "heat_kw": 0.0, "hp_kw": 0.0, "cop": 4.8, "robots_kw": 1.2, "elevators_kw": 0.8,
             "lighting_kw": 2.1, "kitchen_kw": 0.0, "laundry_kw": 22.0, "base_kw": 50.0, "grid_ok": true},
  "today": {"pv_kwh": 812.3, "load_kwh": 1100.2, "import_kwh": 410.0, "export_kwh": 59.2, "heat_kwh": 0.0, "co2_kg": 155.8},
  "building": {"avg_temp": 23.4, "max_co2": 1002, "windows_open": 7, "lights_on": 16, "occupied": 140, "sensors": 1555},
  "rooms": {"W5-1-03": [22.9, 48, 812, 1.0, 340, 0, 0.0, 0.0, 0, 0], ...},
  "robots": [{"name": "ALIA-03", "x": -21.2, "y": 0.4, "z": 3.2, "yaw": 3.14, "floor": 1, "state": "driving",
              "soc": 0.74, "v": 0.82, "task": 17, "label": "Lunch to 5.1 kitchenette", "payload": "meal",
              "payload_temp": 66.1, "charging": false, "odo_km": 3.42, "color": "#d96b1a", "outdoor": false}],
  "elevators": [{"id": "E1", "z": 4.1, "floor": 1, "nearest": 1, "target": 2, "moving": true,
                 "doors": "closed", "mode": "normal", "trips": 14, "riders": ["ALIA-03"]}],
  "doors": {"W5-1": 1.0, "W5-0": 0.0, "MAIN": 0.35},
  "people": [{"id": "H03", "name": "Frau Wimmer", "role": "resident", "x": -30.1, "y": 2.2, "floor": 1,
              "activity": "lunch", "room": "W5-1-WK"}],
  "animals": {"sheep": [[x, y], ...], "sheltered": 2},
  "tasks": {"active": [TASK, ...], "queue": [TASK, ...], "done": [TASK, ...]},
  "kpi": {"deliveries_today": 42, "avg_delivery_min": 6.3, "on_time_pct": 96, "distance_km": 18.4,
          "elevator_trips": 61, "approvals_pending": 1, "robots_busy": 4, "robots_charging": 1,
          "queue_len": 3, "queued": 2},
  "alarm": null,
  "alerts": [{"id": 7, "time": "14:02", "level": "info|warn|alarm", "text": "...", "room": "W5-1-03"}],
  "events": [{"time": "14:03", "kind": "task|door|elevator|sensor|alarm|people|energy|twin|command", "text": "..."}],
  "view": {"cutaway": 3, "camera": "aerial", "follow": null, "tour": false}
}
```

Two clocks: the campus clock (`clock`, sun, weather, schedules) runs `scale` times faster than the physics, while
robots, elevators and doors move in real physical time. Robot figures (`avg_delivery_min`, `eta_s`, deadlines) are
therefore in simulated physical time: a 2.3 min delivery is 2.3 real minutes of robot driving, which the campus clock
at x30 shows as about 70 minutes.

`TASK`:

```json
{"id": 17, "kind": "meal|meds|linen|parcel|lab|water|supplies|kit|waste|item|mail", "label": "Lunch to 5.1 kitchenette",
 "origin": "H-0-KITCHEN", "dest": "W5-1-WK", "robot": "ALIA-03", "state": "queued|awaiting_approval|assigned|to_pickup|loading|to_dropoff|unloading|done|failed|cancelled",
 "priority": 1, "created": "13:58", "eta_s": 95, "needs_approval": false}
```

`priority`: **0 is the most urgent**, as in `controllers/fleet_manager/tasks.py`: 0 emergency kit, 1 medication,
2 meals / water / lab samples, 3 parcels / linen / supplies / personal items, 4 waste / mail. The fleet manager
dispatches the queue sorted by `(priority, age)`, and `tasks.queue` arrives in that order: it holds the first 30
waiting tasks. `kpi.queue_len` counts every task without a robot (queued plus awaiting approval), `kpi.queued`
those ready to dispatch (the others are `approvals_pending`). `tasks.done` holds the 15 most recent finished tasks
(done, failed or cancelled), newest first.

Robot fields worth knowing:

- `state`: `idle`, `driving`, `arrived`, `loading`, `unloading`, `waiting_elevator`, `boarding`, `riding`,
  `alighting`, `charging`, `blocked`, `held`, `error`, and `parked` (pulled over during an alarm).
- `payload`: what is in the drawer. For meal tasks (`kind: "meal"`) it is the meal itself: `breakfast`, `lunch`,
  `dinner` or `coffee`; `payload_temp` is the food temperature in °C (hot chain: at least 60 °C).
- `outdoor: true` marks the parcel rover ALIA-R1, which is drawn on the site plan.

Elevator fields: `floor` is a display floor (the levelled floor, or the nearest one while the cabin travels;
`nearest` is always the closest floor), `riders` is always a list (the robots boarding, riding or alighting in
that cabin), and `mode` is `normal`, `fire` (recalled to the ground floor until the all clear) or
`out_of_service` (E2 in a power cut).

Optional energy fields: `energy.pv_kwp` (PV peak power) and `energy.batt_kwh` (battery capacity). When they are
missing, the dashboard assumes the plant ratings of the building model (210 kWp, 250 kWh).

`alarm` during an incident:

```json
{"kind": "fire|fall|power", "room": "W5-1-03", "zone": "W5", "floor": 1, "since": "14:05",
 "text": "Smoke detector 5.1.03", "evacuated": 9, "to_evacuate": 14, "acknowledged": false, "drill": true}
```

Incidents have a priority, fire > fall > power: `alarm` is the most urgent open one, so a fall or a power cut
never hides a fire alarm, and each closes only itself. `evacuated` / `to_evacuate` are numbers only for a fire
alarm and `null` otherwise; `drill` marks the fire drill.

## `GET /api/history`

Time series sampled every 5 campus minutes (last 24 campus hours):

```json
{"t": ["13:40", "13:45", ...], "temp_out": [...], "pv_kw": [...], "load_kw": [...], "grid_kw": [...],
 "batt_soc": [...], "avg_temp": [...], "max_co2": [...], "deliveries": [...], "ghi": [...]}
```

## `POST /api/command`

Body is one JSON object sent with `Content-Type: application/json` (415 otherwise; 413 above 64 kB). Each
command is checked before it is queued: an unknown command, scenario, camera preset, door or room, a wrong type
or an out-of-range value gets 400 `{"ok": false, "msg": "<reason>"}`. Numeric fields are JSON numbers, and a
field sent as `null` is refused (except the `condition` of `weather`). The reply `{"ok": true, "msg": "queued"}`
means accepted for the next simulation step; the outcome, failures included (`Dashboard: command X failed
(...)`), is an event of kind `command` in `/api/state` `events` and on `alia/campus/event`.

| command | fields | effect |
|---|---|---|
| `time_scale` | `value` (0..3600; 0 = pause, the dashboard offers 1, 10, 30, 60, 120, 300) | campus minutes per real minute |
| `jump_time` | `hour` (0..24) and/or `date` (`YYYY-MM-DD`) | jump the campus clock (an hour alone moves forward to its next occurrence, a date alone keeps the time of day; see below for the schedule) |
| `live` | `on` | real time + real weather of Weiherhammer |
| `weather` | `mode` (`story|random|live|manual`), `condition` (`clear`, `partly_cloudy`, `overcast`, `fog`, `drizzle`, `rain`, `thunderstorm`, `snow`: switches to `manual`) | change the weather (mode `live` here changes only the weather, the `live` command also the clock) |
| `scenario` | `name`: `fire_drill`, `fall`, `lunch_rush`, `parcel_van`, `power_outage`, `heatwave`, `visitors`, `night_round` | start an incident or event (see below how they end) |
| `all_clear` | | end every open incident (the power comes back), the heatwave (the weather goes back to its mode before it) and night mode |
| `acknowledge` | | mark the shown alarm as seen (`alarm.acknowledged`); acknowledging does not close it |
| `approve` / `deny` | `task` (the integer id; a digit string is converted) | nurse decision on a medication task |
| `request` | `kind` (default `water`), `room` (a room id) | a resident's request (water, meal, linen, parcel...) |
| `camera` | `preset`: `aerial`, `top`, `marktplatz`, `elevator`, `wing`, `entrance`, `pasture`, `park`, `night_aerial`, `follow` (+ `target` robot), `custom` (+ `eye` and `look` as `[x, y, z]`, optional `duration` 0..600 s) | move the Webots 3-D view |
| `tour` | `on` | cinematic camera tour |
| `cutaway` | `floor` (0, 1, 2 or 3 = whole building) | hide the floors above, and the people, robots and elevator cabins on them, in the 3-D view |
| `screenshot` | `name` (optional) | save a PNG of the 3-D view in `docs/img/` |
| `record` | `on`, `name`, `width`, `height` (16..7680, defaults 1280 x 720) | start or stop an MP4 of the 3-D view in `docs/img/` |
| `door` | `id` (e.g. `W1-0`, `MAIN`), `mode`: `open`, `close`, `auto` | operator override of a smart door; a fire alarm still closes the fire doors |

A clock jump (`jump_time`, the `night_round` scenario, `live` switched on) skips the scheduled rounds in between,
as at the start of a run: the fleet's schedule starts over at the new time, forward or back and also on the same
date, and of the rounds before it only those due in the last 15 campus minutes still go out.

Scenarios end on their own or with `all_clear`: `night_round` (a jump to 23:00 and night mode, robots at
0.5 m/s) at 06:00, with a jump into 06:00-22:00 or with `all_clear`; `power_outage` after 150 s or with
`all_clear`; `heatwave` and `fire_drill` with `all_clear`; a `fall` once the nurse has helped the resident up.
No `fall` is started during a fire evacuation.

## MQTT

With `ALIA_MQTT=host[:port]` (for example a local Mosquitto) twin_core also talks MQTT 3.1.1 (QoS 0,
standard-library client in `aliatwin/mqtt.py`). The topic root is `alia/campus` (`ALIA_MQTT_ROOT`).

| topic | direction | payload |
|---|---|---|
| `alia/campus/state` | out, retained, 1 Hz | clock, scale, weather, energy, building summary, fleet KPIs, alarm |
| `alia/campus/robot/<name>` | out, 1 Hz | `x, y, floor, state, soc, v, label, job, payload, payload_temp, charging` |
| `alia/campus/room/<id>` | out, every 10 s | `temp_c, rh, co2_ppm, occupancy, lux, window_open, blinds, light, heat_w, smoke` |
| `alia/campus/door/<id>` | out, retained, on change (all again after a reconnect) | `{"state": "open|closed|moving", "open": 0..1}` |
| `alia/campus/event` | out | every event of the log, the logged door events (fire doors, `MAIN`) and command outcomes included: `{"time", "kind", "text"}` |
| `alia/campus/cmd` | in | any command of `POST /api/command` as JSON, checked the same way; a refused or failing one is logged as an event (`MQTT: command X failed (...)`) |
| `alia/campus/door/<id>/set` | in | `open`, `close` or `auto`, as the original project opened its door |

```powershell
mosquitto_sub -h localhost -t "alia/campus/#" -v
mosquitto_pub -h localhost -t alia/campus/door/W1-0/set -m open
```
