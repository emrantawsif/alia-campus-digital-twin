"""Camera director: viewpoint presets, a cinematic tour, following a robot, cut-away and screenshots.

Webots R2025a viewpoint convention (verified with exported images): the camera looks along its
local +x axis with +z up, so a look-at rotation is yaw about z followed by pitch about y.
"""

import math
import os
import time

PRESETS = {
    'aerial': ((-62.0, -88.0, 58.0), (2.0, -2.0, 4.0)),
    'top': ((0.5, -1.0, 175.0), (0.0, 0.0, 0.0)),
    'marktplatz': ((0.0, -8.6, 7.2), (0.0, 6.0, 2.2)),
    'elevator': ((-4.5, 0.5, 5.2), (3.0, 7.3, 2.2)),      # from the atrium void towards the glass E1
    'wing': ((-46.0, -2.2, 2.0), (-20.0, 0.0, 1.0)),
    'entrance': ((-27.0, -50.0, 5.5), (-8.5, -20.0, 3.5)),
    'pasture': ((-26.0, -84.0, 7.0), (-42.0, -100.0, 0.5)),
    'park': ((-70.0, -120.0, 22.0), (-30.0, -70.0, 2.0)),
    'night_aerial': ((70.0, -95.0, 48.0), (0.0, 0.0, 6.0)),
}

# cinematic tour: (preset or explicit eye/target, seconds to get there, seconds to hold)
TOUR = [
    (((-120.0, -150.0, 90.0), (0.0, 0.0, 5.0)), 0.0, 2.0),
    ('aerial', 9.0, 3.0),
    ('top', 9.0, 2.0),
    (((35.0, -55.0, 40.0), (0.0, 0.0, 3.2)), 8.0, 2.0),
    ('entrance', 8.0, 3.0),
    ('marktplatz', 8.0, 4.0),
    ('elevator', 6.0, 4.0),
    (((-30.0, -60.0, 55.0), (0.0, 0.0, 3.2)), 8.0, 4.0),
    ('park', 9.0, 3.0),
    ('pasture', 7.0, 3.0),
    ('night_aerial', 9.0, 3.0),
    ('aerial', 9.0, 2.0),
]


def look_at_quat(eye, target):
    dx, dy, dz = target[0] - eye[0], target[1] - eye[1], target[2] - eye[2]
    yaw = math.atan2(dy, dx)
    pitch = math.atan2(-dz, math.hypot(dx, dy))
    cz, sz = math.cos(yaw / 2), math.sin(yaw / 2)
    cy, sy = math.cos(pitch / 2), math.sin(pitch / 2)
    return (cz * cy, -sz * sy, cz * sy, sz * cy)


def quat_to_axis_angle(q):
    w, x, y, z = q
    n = math.sqrt(w * w + x * x + y * y + z * z)
    w, x, y, z = w / n, x / n, y / n, z / n
    if w < 0:
        w, x, y, z = -w, -x, -y, -z
    angle = 2 * math.acos(max(-1.0, min(1.0, w)))
    s = math.sqrt(max(1e-12, 1 - w * w))
    if s < 1e-6:
        return [0.0, 0.0, 1.0, 0.0]
    return [x / s, y / s, z / s, angle]


def axis_angle_to_quat(r):
    x, y, z, a = r
    n = math.sqrt(x * x + y * y + z * z) or 1.0
    s = math.sin(a / 2)
    return (math.cos(a / 2), x / n * s, y / n * s, z / n * s)


def slerp(q0, q1, t):
    d = sum(a * b for a, b in zip(q0, q1))
    if d < 0:
        q1 = tuple(-c for c in q1)
        d = -d
    if d > 0.9995:
        q = tuple(a + (b - a) * t for a, b in zip(q0, q1))
    else:
        th = math.acos(d)
        s0 = math.sin((1 - t) * th) / math.sin(th)
        s1 = math.sin(t * th) / math.sin(th)
        q = tuple(s0 * a + s1 * b for a, b in zip(q0, q1))
    n = math.sqrt(sum(c * c for c in q))
    return tuple(c / n for c in q)


def ease(t):
    return t * t * (3 - 2 * t)


class Director:
    def __init__(self, sup, campus, shots_dir):
        self.sup = sup
        self.campus = campus
        self.vp = sup.getFromDef('VIEWPOINT')
        self.pos = self.vp.getField('position')
        self.ori = self.vp.getField('orientation')
        self.follow = self.vp.getField('follow')
        self.follow_type = self.vp.getField('followType')
        self.levels = [sup.getFromDef('LEVEL_%d' % k) for k in range(4)]
        self.cutaway = 3
        self.anim = None                # (t0, dur, p0, q0, p1, q1)
        self.tour = None
        self.tour_idx = 0
        self.tour_hold_until = 0.0
        self.preset = 'aerial'
        self.following = None
        self.shots_dir = shots_dir
        self.hidden_dynamic = {}
        self.pending_shot = None
        self.recording = None

    def record(self, on, name=None, width=1280, height=720, quality=90):
        """Start or stop an MP4 of the 3-D view (Webots' built-in recorder, bundled ffmpeg) in docs/img."""
        if on:
            if self.recording:
                return 'already recording %s' % self.recording
            os.makedirs(self.shots_dir, exist_ok=True)
            path = os.path.join(self.shots_dir, (name or time.strftime('alia_%Y%m%d_%H%M%S')) + '.mp4')
            self.sup.movieStartRecording(path, int(width), int(height), 0, int(quality), 1, False)
            self.recording = path
            return 'recording %s' % path
        if not self.recording:
            return 'not recording'
        self.sup.movieStopRecording()
        path, self.recording = self.recording, None
        return 'video saved: %s' % path

    # ------------------------------------------------------------------ camera moves
    def fly_to(self, eye, target, t, dur=4.0):
        self.stop_follow()
        p0 = list(self.pos.getSFVec3f())
        q0 = axis_angle_to_quat(self.ori.getSFRotation())
        q1 = look_at_quat(eye, target)
        if dur <= 0:
            self.pos.setSFVec3f(list(eye))
            self.ori.setSFRotation(quat_to_axis_angle(q1))
            self.anim = None
            return
        self.anim = (t, dur, p0, q0, list(eye), q1)

    def preset_view(self, name, t, dur=4.0):
        if name in PRESETS:
            eye, target = PRESETS[name]
            self.preset = name
            self.tour = None
            self.fly_to(eye, target, t, dur)
            return True
        return False

    def follow_robot(self, name):
        """Chase camera: jump behind and above the robot, then let the Viewpoint track it. Robots move by
        physics, so Webots' 'Tracking Shot' keeps the offset (the pan-and-tilt mode only turns the camera
        where it stands, which leaves it behind walls)."""
        node = self.sup.getFromDef(name.replace('-', '_'))
        if node is None:
            return False
        p = node.getPosition()
        r = node.getOrientation()
        fx, fy = r[0], r[3]                       # the robot's forward (x) axis in the world
        n = math.hypot(fx, fy) or 1.0
        fx, fy = fx / n, fy / n
        eye = [p[0] - 3.0 * fx, p[1] - 3.0 * fy, p[2] + 1.8]
        target = [p[0] + 1.0 * fx, p[1] + 1.0 * fy, p[2] + 0.3]
        self.tour = None
        self.anim = None
        self.pos.setSFVec3f(eye)
        self.ori.setSFRotation(quat_to_axis_angle(look_at_quat(eye, target)))
        self.following = name
        self.preset = 'follow'
        self.follow.setSFString(name)
        self.follow_type.setSFString('Tracking Shot')
        return True

    def stop_follow(self):
        if self.following:
            self.follow.setSFString('')
            self.following = None

    def start_tour(self, t, on=True):
        if not on:
            self.tour = None
            return
        self.stop_follow()
        self.tour = TOUR
        self.tour_idx = 0
        self.tour_hold_until = t
        self.preset = 'tour'

    def update(self, t):
        if self.tour is not None and self.anim is None and t >= self.tour_hold_until:
            if self.tour_idx >= len(self.tour):
                self.tour_idx = 0
            key, dur, hold = self.tour[self.tour_idx]
            eye, target = PRESETS[key] if isinstance(key, str) else key
            self.fly_to(eye, target, t, dur)
            self.tour_hold_until = t + dur + hold
            self.tour_idx += 1
        if self.anim:
            t0, dur, p0, q0, p1, q1 = self.anim
            s = ease(min(1.0, (t - t0) / dur))
            p = [a + (b - a) * s for a, b in zip(p0, p1)]
            # arc upwards a little on long flights so the camera never cuts through roofs
            dist = math.dist(p0, p1)
            p[2] += math.sin(math.pi * s) * min(25.0, dist * 0.15)
            self.pos.setSFVec3f(p)
            self.ori.setSFRotation(quat_to_axis_angle(slerp(q0, q1, s)))
            if s >= 1.0:
                self.anim = None

    # ------------------------------------------------------------------ cut-away
    def set_cutaway(self, floor):
        self.cutaway = max(0, min(3, int(floor)))
        for k, node in enumerate(self.levels):
            if node is not None:
                node.setVisibility(self.vp, k <= self.cutaway)

    def hide_above(self, nodes_with_z):
        """Hide robots/people/cabins above the cut-away floor. ``nodes_with_z``: [(node, z)]; for a robot the node
        is its body (ALIA_LOOK), not the Robot: hiding a Robot node from the viewpoint upset its own lidar."""
        if self.cutaway >= 3:
            limit = 1e9
        else:
            limit = (self.cutaway + 1) * 3.2 - 0.4
        for node, z in nodes_with_z:
            vis = z < limit
            # keyed by the Python node object: twin_core keeps the same objects for the whole run, and getId() on
            # an elevator cabin (a node inside the elevator PROTO) makes Webots print an error at every call
            key = id(node)
            if self.hidden_dynamic.get(key, True) != vis:
                node.setVisibility(self.vp, vis)
                self.hidden_dynamic[key] = vis

    # ------------------------------------------------------------------ screenshots
    def screenshot(self, name=None):
        os.makedirs(self.shots_dir, exist_ok=True)
        name = name or time.strftime('alia_%Y%m%d_%H%M%S')
        path = os.path.join(self.shots_dir, name + '.png')
        self.sup.exportImage(path, 92)
        return path

    def view_position(self):
        return self.pos.getSFVec3f()
