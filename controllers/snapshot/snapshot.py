"""Test helper: fly the 3-D view through preset camera positions and save PNG snapshots.

Used with worlds/_test_campus.wbt (python generator/build_world.py --test). Images go to the
directory in ALIA_SNAP_DIR (default: <project>/docs/img/_snaps). Quits when done.
"""

import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'libraries', 'python'))
from controller import Supervisor  # noqa: E402

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
OUT = os.environ.get('ALIA_SNAP_DIR', os.path.join(ROOT, 'docs', 'img', '_snaps'))


def look_at(eye, target):
    dx, dy, dz = target[0] - eye[0], target[1] - eye[1], target[2] - eye[2]
    yaw = math.atan2(dy, dx)
    pitch = math.atan2(-dz, math.hypot(dx, dy))
    cz, sz = math.cos(yaw / 2), math.sin(yaw / 2)
    cy, sy = math.cos(pitch / 2), math.sin(pitch / 2)
    w, x, y, z = cz * cy, -sz * sy, cz * sy, sz * cy
    angle = 2 * math.acos(max(-1.0, min(1.0, w)))
    s = math.sqrt(max(1e-12, 1 - w * w))
    return [x / s, y / s, z / s, angle]


PRESETS = [
    ('aerial_sw', (-62.0, -88.0, 58.0), (2.0, -2.0, 4.0), 3),
    ('top', (0.5, -1.0, 170.0), (0.0, 0.0, 0.0), 3),
    ('entrance', (-22.0, -52.0, 6.0), (-6.0, -18.0, 4.0), 3),
    ('atrium', (0.0, -8.0, 7.5), (0.0, 6.0, 2.0), 3),
    ('cutaway_f1', (-30.0, -60.0, 55.0), (0.0, 0.0, 3.2), 1),
    ('cutaway_f0', (25.0, -45.0, 40.0), (5.0, 0.0, 0.0), 0),
    ('park', (-70.0, -120.0, 22.0), (-30.0, -70.0, 2.0), 3),
]


def main():
    sup = Supervisor()
    ts = int(sup.getBasicTimeStep())
    t0 = time.time()
    sup.step(ts)
    print('SNAP first step after %.1f s' % (time.time() - t0), flush=True)
    vp = sup.getFromDef('VIEWPOINT')
    pos = vp.getField('position')
    ori = vp.getField('orientation')
    levels = [sup.getFromDef('LEVEL_%d' % k) for k in range(4)]
    os.makedirs(OUT, exist_ok=True)
    # speed test
    n = 150
    t1 = time.time()
    for _ in range(n):
        sup.step(ts)
    wall = time.time() - t1
    print('SNAP speed: %d steps (%.1f sim s) in %.2f s wall -> x%.2f real time' % (n, n * ts / 1000, wall,
                                                                                     n * ts / 1000 / max(wall, 1e-6)),
          flush=True)
    for name, eye, target, show in PRESETS:
        for k, node in enumerate(levels):
            if node:
                node.setVisibility(vp, k <= show)
        pos.setSFVec3f(list(eye))
        ori.setSFRotation(look_at(eye, target))
        for _ in range(4):
            sup.step(ts)
        path = os.path.join(OUT, name + '.png')
        sup.exportImage(path, 90)
        sup.step(ts)
        print('SNAP saved', path, os.path.exists(path), flush=True)
    sup.simulationQuit(0)
    sup.step(ts)


main()
