# Architecture

The twin has two halves. An offline **generator** turns a parametric model of the ALIA-Areal into a
Webots world and a shared campus model (`data/campus.json`). At run time, a set of **controllers** talk
over Webots radio channels, and one supervisor serves the **dashboard**.

```mermaid
flowchart LR
  subgraph offline [generator/ - offline, Python]
    SM[site_model.py<br/>parametric campus:<br/>hub, 8 wings, 3 floors,<br/>rooms, doors, nav graph]
    ARCH[arch.py<br/>walls, slabs, windows,<br/>furniture -> meshes,<br/>collision boxes]
    LAND[landscape.py<br/>park, pond, pasture,<br/>roads, trees]
    PARTS[world_parts.py<br/>sky, sun, effects, doors,<br/>elevators, robots,<br/>people, animals, cars]
    BW[build_world.py]
    SM --> ARCH --> BW
    SM --> LAND --> BW
    PARTS --> BW
  end
  BW --> WBT[(worlds/alia_campus.wbt<br/>+ meshes/*.obj)]
  BW --> CJ[(data/campus.json)]

  subgraph webots [Webots R2025a - run time]
    TC[twin_core<br/>supervisor]
    FM[fleet_manager]
    AB[alia_bot x7]
    EL[elevator x2]
    LI[life<br/>supervisor]
  end
  CJ --> TC & FM & AB & LI
  FM <-- "ch 1 FLEET<br/>goto, status, arrived" --> AB
  FM <-- "ch 2 ELEV<br/>call, hold, status" --> EL
  TC -- "ch 2 ELEV<br/>alarm, all clear, power" --> EL
  TC <-- "ch 3 TWIN<br/>env, cmd, people, events" --> LI
  TC -. "listens on all channels" .- FM
  TC --> API[web API + SSE<br/>:8765]
  API --> DB[dashboard/<br/>browser]
  DB -- "POST /api/command" --> API
```

## Generator (`generator/`)

| File | Role |
|---|---|
| `site_model.py` | The layout as code: the octagonal hub with the round Marktplatz atrium (glass dome, gallery ring, rainbow fins), eight wings at 45° steps with terraced floor lengths, rooms per floor, two elevators, stair cores, smart doors, the entrance, the outdoor site and the **navigation graph** (ring lanes, corridors, door spurs, elevator nodes, one-way loops). |
| `arch.py` | Bakes the model into triangle meshes per (level, material), per-room window panes (so each room can glow on its own) and collision boxes. |
| `landscape.py` | Terrain, paths, roads, the pond, the sheep pasture, gardens, trees (Webots `Forest` per species), lamps and flag poles. |
| `world_parts.py` | Everything that is a node rather than a mesh: sky, sun, fog, rain and snow volumes, moon, smart doors, `PhysicsElevator`s, the `AliaBot` fleet, the supervisors, people, animals, vehicles. |
| `materials.py` | PBR material library. Each material is written once as `DEF MAT_<KEY>` and reused, so the renderer can restyle a whole material (wet paving, snow, glowing fins) with one field write. |
| `build_world.py` | Writes the world. Meshes are cut into spatial chunks (8 wing sectors indoors, a 40 m grid outdoors) and collisions into small static Solids, both for performance (see below). |

`python generator/build_world.py` rebuilds everything in about 10 s. `tools/preview_plan.py` draws the
floor plans and the navigation graph as SVG for checking a layout change without Webots.

## Shared library (`libraries/python/aliatwin/`)

Every controller and the generator import the same package (Python 3.11, standard library only):
`campus` (loads `campus.json`, room and zone lookup), `navgraph` (multi-floor A* with keep-right lanes,
blocked nodes and edges and penalties, path-to-legs cutting, a Dijkstra cost map), `protocol` (the radio
messages), `clock` (campus time with Central European DST rules), `solar` (NOAA sun position, moon
position and phase, clear-sky irradiance), `weather` (the weather engine), `building` (the building
physics), `webapi` (HTTP + SSE server), `mqtt` (MQTT 3.1.1 client), `geom`, `png`, `profiling`.

`libraries/python/aliabot_core.py` is the robot core carried over from the robot spike: a path planner
that rounds the corners and offsets the lane to the right, a path tracker (curvature feed-forward with
lateral and heading feedback), the lidar safety layer (corridor check along the path, braking model,
approach-speed estimate of walking people) and the front screen and LED ring.

## Controllers (`controllers/`)

**`twin_core`** (supervisor) is the heart of the twin:

* *Clock and environment*: the campus clock runs `ALIA_SCALE` times faster than the physics; every clock
  jump counts up the `epoch` of the environment broadcast, and the fleet's schedule then starts over as
  at the start of a run instead of releasing every round the jump skipped. The weather engine has four
  modes: a scripted 24 h story, a random Markov chain, **live data from Open-Meteo** for Weiherhammer
  (which also runs the campus clock in real time), and manual. The renderer (`renderer.py`) turns sun,
  moon and weather into the sun light, sky box (replaced as a whole node, which is 5x faster than
  rewriting its URLs), fog, rain and snow volumes that follow the camera, lightning, wet and snowy
  ground, the pond level, 2 800 K street lamps, glowing windows of occupied rooms and the anemometer,
  wind vane and flags.
* *Building physics* (`aliatwin/building.py`): a lumped RC thermal model for each of the 175 rooms with
  solar gains through the windows, internal gains from people, a heat pump with a weather-dependent COP
  and a heating limit, demand-controlled ventilation with heat recovery, CO2 and humidity from
  occupancy, daylight and lights, window and blind automation, and a PV + battery + grid energy balance
  with island mode in a power cut. 1 555 virtual sensors.
* *Smart doors* (`doors.py`): radar presence opens them for robots (4.5 m) and people (2.6 m); in a fire
  alarm the wing doors close as fire doors and stay shut for the robots, but an evacuee within 1.8 m still
  pushes one open (it closes again 1.2 s after the last of them).
* *Scenarios* (`scenarios.py`): fire drill, a fall with nurse call, lunch rush, parcel van, power cut,
  heatwave, visitors and night round, plus life events through the day. Incidents have a priority (fire >
  fall > power): a fall or a power cut never hides a fire alarm, and each closes only itself. Night mode
  ends at 06:00; the all clear ends every incident, the heatwave and night mode.
* *Director* (`director.py`) for camera presets, fly-to animations, robot follow, the automatic tour,
  the floor cut-away and screenshots. *HUD* (`hud.py`) overlays the clock, weather and KPIs.
* *Web API* (`aliatwin/webapi.py`, `docs/API.md`): `GET /api/state` and `/api/campus`, a Server-Sent
  Events stream and `POST /api/command`. It also serves the dashboard, answers only its own origin, and
  checks every command before queuing it (400 with the reason); outcomes are logged as events.

**`fleet_manager`** turns the campus schedule (`tasks.py`: breakfast, lunch and dinner for every shared
kitchen, medication rounds that need a nurse's approval, linen, lab samples, residents' requests from
the bedside tablet, parcels) into robot work. It assigns the nearest suitable robot, plans multi-floor
routes, drives the elevator protocol (queue on the ring, call, board while the doors are held, ride,
alight), manages traffic (one-way loops through the kitchen and the robot hub, pick-slot claims,
give-way with a timeout, re-planning with penalties) and sends robots to charge.

**`alia_bot`** runs each of the seven robots (six indoor robots and the yellow outdoor rover): it follows
`goto` legs with keep-right lanes and runs the lidar safety layer. It also models the battery (drain
per metre and per second, charging on the dock pad), the cooling of the hot meal drawer and the
odometer, and reports status at 4 Hz.

**`elevator`** drives one `PhysicsElevator` each: a jerk-limited S-curve profile with feed-forward on
a physical slider joint, landing doors, a call queue, fire recall to the ground floor and an
out-of-service mode in a power cut.

**`life`** (supervisor) animates the residents, staff and visitors with daily routines, the sheep and
the dog, the traffic on Hauptstraße, the bus and the parcel van, and plays the people's part in the
incidents (evacuation, fall, night wandering).

## Protocol

JSON over Webots radio, UTF-8 encoded (`Emitter.send(str)` would cut non-ASCII text such as "Küche").
Channels: `FLEET 1` (fleet manager and robots), `ELEV 2` (fleet manager and elevators, and twin_core's
alarm, all-clear and power commands to the elevators), `TWIN 3` (environment broadcast, commands,
people, events). `twin_core` listens on all channels and mirrors the whole bus to the dashboard. The
message types are listed in `aliatwin/protocol.py`; what each controller sends, expects and guarantees is
in [dev/CONTROLLER_SPEC.md](dev/CONTROLLER_SPEC.md).

## Two clocks

The campus clock (sun, weather, schedules) runs `ALIA_SCALE` times faster than the physics, so a whole
day passes in 48 minutes at x30. Robots, elevators and doors move in real physical time. Robot KPIs
are therefore physical times; at x30 a 2-minute delivery spans an hour on the campus clock.

## Performance engineering

Measured on the development machine (laptop CPU, AMD Radeon 840M integrated graphics), with a Python
profiler built into every controller (`ALIA_PROFILE=1` writes `data/logs/profile_<controller>.txt`):

* **Supervisor round trips.** `Node.getPosition()` and field reads block until Webots answers
  (~0.4 ms each). Reading 29 positions per step took a third of twin_core's time, and Webots waited for
  it. Positions now come from pose tracking (`enablePoseTracking`), which arrives with the step data.
* **Lidar rendering.** Each robot has a 240° lidar that Webots renders with three GPU sub-cameras ten
  times a second. Merged campus-wide meshes can never be frustum-culled, so every scan drew the whole
  campus. The generator now cuts meshes into spatial chunks (731 instead of 163), so the lidar's 8 m
  range culls most of them.
* **Sensor level of detail.** twin_core tells each robot (through its `customData`, with a time stamp
  renewed every 128 ms) once nothing that moves is within 8.5 m, until something comes within 6.5 m.
  The robot then switches its lidar off, because the planned paths already keep clear of the walls,
  but only while the stamp is fresh (at most 0.5 s old), so a frozen twin or a hint saved in the world
  never leaves it blind. Boarding and leaving an elevator and the outdoor rover always scan.
* **Collision geometry.** ODE tests a robot against every primitive of a Solid whose bounding box it
  touches. One Solid per floor (about 420 boxes) is replaced by about 80 compact Solids of at most
  24 boxes.
* **Sky changes** replace the whole Background node (one scene change) instead of rewriting twelve
  texture URLs.
* **A memory leak in `Display.setFont()`.** With every controller running, Webots grew by about
  80 MB per simulated second and filled 19 GB in four minutes. Switching parts off one at a time
  pointed at the robots' front screens; a test robot that only called `setFont()` once per step leaked
  0.57 MB per call (Webots R2025a, Windows). The screens set up to six fonts per redraw and redraw on
  every state change, and the lidar makes "driving" and "slowing" alternate often. The fixed top of the
  screen is now drawn once and kept as an image (`imageCopy` / `imagePaste`), and all later text uses
  one font, so `setFont()` runs three times per robot in a whole run. Memory then stays flat (4.1 GB
  over a busy minute that grew to 9.6 GB before).

Real-time factor during the lunch rush (11:40 start, 4 to 6 robots driving, people not animated), each
row adding one change:

| | RTF |
|---|---|
| merged meshes, `getPosition()` every step | 0.55 |
| + pose tracking | 1.22 |
| + spatial mesh chunks | 1.60 |
| reference: no lidars at all | 2.14 |

With all 22 people animated and the `setFont()` fix above, a 51-minute headless run through the scenario
check, a lunch rush, the README screenshots and the tour recording averaged 2.0x real time.

## Integration lessons

Things that only showed up with every controller running together in the full world:

* **The pit in front of the elevator.** The ground collider needs a hole under each shaft so the cabin
  never touches it. The holes were axis-aligned squares, the shafts are turned by 22.5°, so the hole
  reached past the landing door: robots tipped forward into it while boarding, and their tilted lidar
  then saw the floor as an obstacle. Found by logging the closest lidar hit of every blocked robot
  (`data/logs/robot_<name>.log`) and looking at it with a side camera; fixed with oriented boxes that
  close the hole again around the shaft.
* **Waiting for yourself.** A robot on its way to the dock got a new task while it was riding an
  elevator; the re-plan sent it to the elevator queue while it still owned the elevator, so it waited
  for itself, and every other robot waited behind it. Re-plans now release elevator claims, robots in
  an elevator manoeuvre get no new task, and a route that starts inside a cabin rides on or leaves.
* **Waiting in the way.** Robots queued on the ring node right in front of the landing, where robots
  coming out of the elevator have to pass: both stopped for each other. Robots now wait one node
  earlier, pull aside into a doorway when they block a lane, and take the elevator only when its
  landing is clear.

With these, a 10-minute medication round (life off) ran 19 elevator trips and 13 deliveries with no
robot stuck, at 1.75x real time.

A later review of the whole code base found deadlocks in situations those runs had not reached.
Replays of the real fleet manager with simulated robots and elevators (`tests/test_fleet_review.py`)
now cover them:

* **Backing out onto the landing.** A robot that gave up boarding backed out onto the landing and
  queued again there. Nobody takes an elevator while its landing is occupied, so the queue froze; as
  head of the queue, the robot got a goto to the spot it stood on, could not plan it and never
  reported `arrived`, so it kept the elevator. Queued robots now wait outside the 1.3 m landing zone
  (a retreat ends where the robot waited), a goto always has two points at least 0.15 m apart (a
  robot already there counts as arrived), and a robot answers a goto to its own spot with `arrived`.
* **Riding into the fire alarm.** The alarm took the task from a robot riding to its pickup but left
  it in the cabin with nothing to do, and the all clear handed the occupied cabin to the next robot.
  Robots in a cabin now ride the recall to the ground floor, get out there and park, and a cabin keeps
  its owner until the robot is out.
* **Parking behind a locked fire door.** Alarm parking picked the nearest spot as the crow flies, and
  about one robot in five then waited in front of a wing fire door that twin_core had locked. Park
  spots are now chosen by path cost with the fire doors shut, one robot per spot.
* **An elevator switched off.** In a power cut, robots committed to E2 waited for it all through the
  outage, and when the grid came back E2 stood open on the ground floor with nothing to close its
  doors, so an owner waiting upstairs waited for good. Robots that need E2 now re-plan via E1, and the
  return to service closes the doors.

The last one came from the full twin with the people running, not from a replay:

* **The cut-away that stopped the robots.** The dashboard's cut-away hid everything above the chosen
  floor from the 3-D view with `setVisibility(viewpoint, false)`, the robots included. In a headless
  run the robots on the hidden floors then stopped one by one and stayed stopped: each logged an
  obstacle about a metre away in whatever direction it turned, where nothing stood. Switching the
  cut-away off released them at once. In a three-phase run (whole building, ground floor only, whole
  building) the fleet made 6, 6 and 7 deliveries, with four robots standing still for the last four
  minutes of the middle phase. Hiding only the floors' geometry for the same 500 s gave 14 deliveries
  and no standstill, and so did hiding the people, the cabins and each robot's body (13). A Robot node
  hidden from the viewpoint evidently upsets its own lidar (Webots R2025a), so the cut-away now hides
  each robot's body (`DEF ALIA_LOOK` in `AliaBot.proto`) and never the Robot itself.

## Tests

`python -m unittest discover -s tests` checks the library (sun times and elevation, DST, the campus
clock, the weather engine, the navigation graph: connectivity, every room reachable, edges clear of
walls), the building model over a summer and a winter day (temperatures, CO2, PV peak, heating),
fleet routing (multi-floor routes, one-way loops, power-cut routing), replays of the fleet manager's
elevator traffic, fire-alarm parking, power cut and clock jumps, the robot's goto, lidar-gate and dock
handling and the elevator's fire recall from every state, the twin loop on a fake supervisor (commands
and their validation, the web API's origin rules, scenarios and incidents, MQTT, the cut-away), the
fire doors in an alarm (shut for the robots, pushed open by evacuees), the generator's mesh
chunks, collision clusters and site layout (clear robot lanes, lamps and benches off the paths), and
the MQTT client against a fake broker. `tools/run_headless.ps1` runs the whole twin headless for a
fixed simulated time and writes `data/test_report.json`. `tools/visual_tour.ps1` drives a running twin
through camera presets, weather and incidents and saves screenshots.
