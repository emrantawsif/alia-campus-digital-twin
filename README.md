# ALIA Campus Digital Twin

A Webots digital twin of the **ALIA-Areal in Weiherhammer** (Upper Palatinate, Bavaria), the senior-living
campus of the project *ALIA – Agil leben im Alter*: eight wings of up to three storeys around a round, glass-roofed
Marktplatz, a fleet of delivery robots that ride the elevators between floors, residents and staff with
daily routines, sheep on the pasture, live weather, a full day and night cycle, a building that heats,
ventilates and makes solar power, and a live web dashboard.

![The campus at golden hour: eight wings with green roofs and PV around the glass-roofed Marktplatz](docs/img/readme/golden_hour.jpg)

![Camera tour over the campus](docs/img/readme/tour.gif)

*The camera director's tour, at dusk on 21 June
([full 2-minute tour, MP4](docs/img/readme/alia_tour_720p.mp4)).*

## From *alia delivery* to a campus twin

*alia delivery* was our team project in the Industry 4.0 bridge module: one robot in a Webots hospital
ward, A* on a grid, and a smart door that opened over MQTT. This project keeps those three ideas, the
robot, the planner and the MQTT door, and builds the whole campus around them:

| | alia delivery | ALIA Campus Digital Twin |
|---|---|---|
| Site | one hospital ward | the real ALIA-Areal: hub, 8 wings, 3 floors, 175 rooms, park, pasture, roads |
| Robots | 1 | 6 indoor delivery robots and an outdoor parcel rover |
| Navigation | grid A* | multi-floor A* on a lane graph with keep-right, one-way loops, elevator rides |
| Elevators | none | 2 physics elevators with S-curve motion, door control and fire recall |
| Doors | 1 MQTT door | 20 smart doors (radar presence, fire doors), still controllable over MQTT |
| People | none | residents, nurses, cook, receptionist, caretaker and visitors with daily routines |
| Environment | static | sun and moon for Weiherhammer, story, random or **live** weather, rain, snow, fog, storms |
| Building | none | thermal model of 175 rooms, CO2, ventilation, heat pump, PV, battery, island mode, 1 555 sensors |
| Operations | none | meal, medication (nurse approval), linen, lab, parcel and request tasks; incidents |
| Interface | console | live web dashboard, REST + Server-Sent Events API, MQTT |

## Highlights

- **A real place.** Modelled on the development plan of the ALIA-Areal: eight wings radiating from a
  round courtyard of about 10 m radius and stepping down in height towards their tips, with dementia
  care flats, apartments, barrier-free living, a living lab, short-term care, day care, a Kindergarten
  and an education wing, the sheep pasture, the pond and the village street. The sun, the moon and the
  live weather are computed for its coordinates (49.6391 N, 12.0482 E).
- **Robots with real physics.** Differential-drive AliaBots with a 240° lidar safety layer, battery and
  charging, an insulated meal drawer that cools over time, and a front screen. They queue for an
  elevator, board while the doors are held, ride, and leave on the right floor.
- **Fleet operations.** A schedule of breakfast, lunch and dinner for every shared kitchen, medication
  rounds that wait for a nurse's approval, linen, lab samples and residents' requests. Traffic rules:
  one-way loops through the kitchen and the robot hub, pick-slot reservations, give-way manoeuvres.
- **A living campus.** People sleep, eat in their wing's kitchen, meet in the café and the library,
  walk in the park when the weather is good and come in when it rains. Sheep and goats graze and move
  to their shelter in the rain, the caretaker walks the dog; cars, the bus and the parcel van drive on
  the street.
- **Incidents.** Fire drill (the fire doors close for the robots but open for people escaping,
  elevators return to the ground floor, robots park, everyone walks to the assembly point), a fall
  (room radar indoors, the resident's wearable outside; the nearest nurse comes and a robot, or the
  rover outdoors, brings the emergency kit), a power cut (island mode, one elevator), a heatwave
  (until the all clear), a lunch rush, visitors from the bus stop, a night round (night mode until
  06:00 or the all clear).
- **Weather and time.** A scripted day, a random Markov weather, live data from Open-Meteo, or manual.
  Rain and snow that follow the camera, fog, lightning, wet and snowy ground, a rising pond, glowing
  windows of occupied rooms and rainbow fins at night.
- **Building physics.** Each room has temperature, humidity, CO2, occupancy, daylight, windows,
  blinds and lights. The energy system balances PV, a battery, a heat pump and the grid.
- **Open interfaces.** Dashboard and REST/SSE API on `http://127.0.0.1:8765`, optional MQTT
  (`alia/campus/...`), a headless test runner with a JSON report.

## Gallery

| | | |
|:-:|:-:|:-:|
| ![Midday over the campus](docs/img/readme/day_aerial.jpg)<br>Midday: green roofs with PV, the glass dome | ![The Marktplatz](docs/img/readme/marktplatz.jpg)<br>The Marktplatz and a glass elevator with a robot | ![Cut-away of the ground floor](docs/img/readme/cutaway_ground_floor.jpg)<br>Cut-away: the ground floor at work |
| ![Following a robot](docs/img/readme/robot_follow.jpg)<br>Following ALIA-03 | ![Fire drill](docs/img/readme/fire_drill.jpg)<br>Fire drill: everyone leaves by the main entrance | ![Sheep and goats](docs/img/readme/pasture.jpg)<br>Sheep and goats on the pasture |
| ![The park](docs/img/readme/park.jpg)<br>The park and the pond | ![Night](docs/img/readme/night.jpg)<br>Night: occupied rooms light up | ![Thunderstorm](docs/img/readme/storm.jpg)<br>Thunderstorm at the entrance |
| ![Snow](docs/img/readme/snow.jpg)<br>Snow in January | ![Fog](docs/img/readme/fog.jpg)<br>Fog over the park | ![The atrium gallery](docs/img/readme/cutaway_second_floor.jpg)<br>Cut-away: the gallery around the atrium |

The dashboard during the lunch rush, and in a fire drill (the alarm banner counts the evacuation, the
plan shows the floor of the smoke detector, robots park, the elevators wait on the ground floor):

![Dashboard during the lunch rush](docs/img/readme/dash_lunch.jpg)

![Dashboard in a fire drill](docs/img/readme/dash_fire_drill.jpg)

## Tested in the full simulation

- **117 unit tests** (`python -m unittest discover -s tests`), including replays of the fleet manager's
  elevator traffic, fire-alarm parking and power cuts against simulated robots and elevators.
- **Scenario acceptance check** (`tools/scenario_check.ps1` against a running twin): all 12 checks pass:
  the fire drill (19 of 19 people at the assembly point, 19 fire doors shut, elevators recalled, robots
  parked, all clear), a fall (detected, a nurse helps the resident up, the emergency kit comes), the
  parcel van and the rover's parcel tasks, a power cut and its restore, visitors from the bus stop and
  the night round. The second run kept the 3-D cut-away on the ground floor the whole time.
- **One long headless run** of 51 simulated minutes with all 22 people, 7 robots and every lidar, at
  about 2x real time on a laptop: the scenario check, a lunch rush with the cut-away on (16 deliveries
  in 7 simulated minutes, no robot standing still with a task for more than about a minute), the README
  screenshots and the tour recording. Webots' memory stayed between 4.1 and 4.3 GB.

Two problems only showed up in the full simulation: a memory leak in Webots' `Display.setFont()` (the
robots' screens grew Webots by about 80 MB per simulated second) and a cut-away view that stopped the
robots on the hidden floors. Both are written up with the measurements in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (performance engineering and integration lessons).

## Run it

1. Install [Webots R2025a](https://cyberbotics.com/) and Python 3.11 (standard library only, nothing
   to `pip install`).
2. Optional: rebuild the world after changing the generator: `python generator/build_world.py`.
3. Open `worlds/alia_campus.wbt` in Webots and press play. The console prints the dashboard address,
   normally <http://127.0.0.1:8765/>.

The first start downloads the Webots textures and models it uses (they are cached afterwards).

The tools are PowerShell scripts. If Windows refuses to run scripts, start them as
`powershell -ExecutionPolicy Bypass -File tools\<script>.ps1 ...`.

Headless, for a fixed simulated time, with a JSON report in `data/test_report.json`:

```powershell
tools\run_headless.ps1 -Seconds 480 -Scale 30 -Start 2026-06-21T11:40
```

Against a running twin (GUI or headless with a long `-Seconds`), with its port:

```powershell
tools\scenario_check.ps1 -Port 8765
```

```powershell
tools\readme_shots.ps1 -Port 8765
```

```powershell
tools\record_tour.ps1 -Port 8765
```

The first triggers the fire drill, a fall, the parcel van, a power cut, visitors and the night round
through the API and prints PASS or FAIL with the evidence, the second saves the README views to
`docs/img/`, the third records the camera tour as an MP4 there. The README shows compressed copies of
them (JPEG, GIF and a 720p MP4 made with ffmpeg) from `docs/img/readme/`.

### Settings

Environment variables of the Webots process (or the equivalent `--start`, `--scale`, ... arguments of
`twin_core`):

| Variable | Default | Effect |
|---|---|---|
| `ALIA_START` | `2026-06-21T06:30` | campus start time |
| `ALIA_SCALE` | `30` | campus clock speed-up (a day in 48 minutes); 1 = real time |
| `ALIA_WEATHER` | `story` | `story`, `random`, `live` (Open-Meteo; it also runs the campus clock in real time, so `ALIA_START` and `ALIA_SCALE` are ignored), `manual` (starts clear) or `manual:<condition>` (`clear`, `partly_cloudy`, `overcast`, `fog`, `drizzle`, `rain`, `thunderstorm`, `snow`); an unknown value falls back to `story` with a warning |
| `ALIA_PORT` | `8765` | dashboard and API port (the next free one if taken) |
| `ALIA_MQTT` | | `host[:port]` of an MQTT broker; see [docs/API.md](docs/API.md#mqtt) |
| `ALIA_AUTO_APPROVE` | | approve medication tasks after this many seconds (demos) |
| `ALIA_TEST_SECONDS` | | stop after this many simulated seconds and write the test report |
| `ALIA_PROFILE` | | `1`: profile twin_core, fleet_manager and the robots into `data/logs/profile_<name>.txt` |
| `ALIA_LIDAR_GATE` | `1` | `0`: keep every robot lidar on (no sensor level of detail) |

## How it works

The world is generated, not hand-modelled: `generator/` describes the campus as code (rooms, doors,
the navigation graph, landscape) and writes the Webots world, the meshes and `data/campus.json`, which
every controller loads. At run time five kinds of controllers talk over Webots radio channels:
`twin_core` (clock, weather, rendering, building physics, doors, scenarios, web API), `fleet_manager`,
`alia_bot` (one per robot), `elevator` (one per shaft) and `life` (people, animals, traffic).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design and the performance work, and
[docs/API.md](docs/API.md) for the API and MQTT topics.

## The real ALIA and what is invented

Taken from the public development plan and project descriptions: the location, eight wings radiating
from a round central courtyard of about 10 m radius and stepping down in height towards their tips,
the mix of uses (dementia care flats, apartments, short-term and day care, a Kindergarten, education,
a market square with café, shop, pharmacy, doctor and parish rooms), central kitchen and laundry,
the sheep pasture and animal-aided design, green roofs and PV, and the warm outdoor lighting of at
most 2 800 K that the development plan asks for.

Invented or simplified for the twin: the robot fleet and its operations; the regular layout (the twin's
wings are 45° apart and reach 43 to 52 m from the centre, the real ones are 38 to 60° apart and reach
32 to 61 m); at most three storeys where the real wings have up to four; which use sits in which wing;
the glass dome over the Marktplatz (the real courtyard is open to the sky); the room layouts; and all
people and their routines.

## Project layout

```
generator/      campus model and world builder (Python)
libraries/      aliatwin (shared runtime library), aliabot_core, alialife
controllers/    twin_core, fleet_manager, alia_bot, elevator, life, snapshot (test world)
protos/         AliaBot, PhysicsElevator, the robot's logo texture
dashboard/      web dashboard (HTML, CSS, JavaScript; served by twin_core)
worlds/         generated world and meshes
data/           campus.json (generated), test report, logs
docs/           architecture, API, images
tests/          unit tests (python -m unittest discover -s tests)
tools/          headless runner, scenario check, README shots and tour recorder, plan preview, mock API
LICENSES/       licence text of the third-party code used (Apache 2.0)
```

## Credits

The campus is modelled after the ALIA project of the Luce-Stiftung and ALIA GmbH in Weiherhammer
([project page](https://www.luce-stiftung.de/portfolio-item/alia-agil-leben-im-alter/),
[ALIA GmbH](https://www.alia.de/alia-gmbh/)). This is an independent student portfolio project and is
not affiliated with them; no plans, photos or texts of theirs are included, and the people in the
simulation are invented.

- **Webots assets.** The people, animals, trees, vehicles, street furniture, material textures and sky
  are Webots R2025a assets by Cyberbotics Ltd. Webots downloads them at run time, so they are not part
  of this repository, but they appear in the screenshots and videos. Oak, Sassafras, BigSassafras,
  Pergolas, Slide, Swing, StoneFountain and TeslaModel3Simple are licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Pedestrian (after a model by Paul
  Salvador), Sheep (after a model by hendrikReyneke), Dog, Bench, BusStop (after a Blender model by
  Ringbarkis), Forest, PottedTree, BmwX5Simple, BusSimple, CitroenCZeroSimple and ToyotaPriusSimple
  are licensed for use with Webots only ([Webots assets licence](https://cyberbotics.com/webots_assets_license)),
  like the day-sky textures of TexturedBackground. MercedesBenzSprinterSimple and the material textures
  of the appearance PROTOs are under the Apache License 2.0.
- **Walk cycle.** The pedestrian walk key frames in `libraries/python/alialife/humans.py` come from the
  Webots pedestrian controller, © Cyberbotics Ltd., Apache License 2.0
  ([LICENSES/Apache-2.0.txt](LICENSES/Apache-2.0.txt)).
- **Weather data** by [Open-Meteo.com](https://open-meteo.com/), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- **Map data.** The site location was fitted to building outlines from OpenStreetMap,
  © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL.
- The rain, snow and night-sky textures and the robot's logo are generated by this project.
