"""humans.py - animate many Webots `Pedestrian` PROTOs (R2025a) from ONE central Supervisor.

Standard library only (+ kin.py).  Tested with Webots R2025a + Python 3.11, basicTimeStep 32.
Also drives a lighter LightPedestrian PROTO with Pose-based joints (auto-detected, ~30-50 % cheaper),
if a world brings one; the campus world uses the stock Pedestrian.

Measured cost (24 walking stock pedestrians, headless): root + 13 joints every step = 342 field
writes = ~10 ms/step (Python 1.7 ms, the rest inside Webots); joints every 2nd step ~5.8 ms;
idle ~1.6 ms; seated ~0.7 ms.  96 walkers: ~97 ms/step - Webots' cost per field write grows with
world size (~24 us at 24 pedestrians, ~62 us at 96).  Budget WRITES: use change thresholds (default),
Crowd(joint_every=2), Crowd.enable_lod(), stepBegin()/stepEnd() overlap.
Runtime spawn (Crowd.spawn) needs `IMPORTABLE EXTERNPROTO ".../Pedestrian.proto"` in the world
(may coexist with the plain EXTERNPROTO line), ~50-90 ms per pedestrian.

World-file requirements for every animated pedestrian
-----------------------------------------------------
    DEF RES01 Pedestrian {
      translation 0 0 1.27            # root is 1.27 m above the feet when standing
      name "res01"                    # unique per pedestrian
      controller "<none>"             # no per-pedestrian controller process
      controllerArgs [ "animated" ]   # NON-empty -> PROTO keeps its 13 HingeJoints
      shirtColor 0.6 0.2 0.2          # shirtColor/pantsColor are TEMPLATE fields: set them here,
      pantsColor 0.2 0.2 0.3          # never at runtime (a runtime change regenerates the node)
      skinColor 0.9 0.7 0.6
    }
(Empty controllerArgs gives a 'rigid' pedestrian without joints: it can still be moved with
translation/rotation, which is cheaper but cannot walk/sit/lie.  It STILL exposes the 13 hidden
fields, writing them does nothing - Human.bind() raises for rigid pedestrians.)

Typical use inside the supervisor controller
--------------------------------------------
    from humans import Crowd
    crowd = Crowd(sup)                                    # joint_every=1, joint_eps=0.002 rad
    crowd.enable_lod(near=15, mid=35, far=70)              # optional, uses the Viewpoint position
    a = crowd.add('RES01')                                 # ground_z=float or callable (elevators)
    a.walk([(0, 0), (6, 0), (6, 4)], gait='senior')        # gaits: normal stock staff senior rollator
    a.sit(seat_xy=(6.0, 5.0), seat_heading=-1.5708, seat_height=0.45)   # queued after the walk
    a.stand_up().wave(3.0).lie('front')                    # lie() interrupts (fall), get_up() later
    while sup.step(dt) != -1:
        crowd.update(sup.getTime())
Seats measured: Bench.proto seat top 0.53 m (bench faces its local +x), WoodenChair 0.482 m.
Riding a platform: ground_z=lambda: car_z + 0.05 + (car_z - car_z_prev)  (one-step extrapolation,
car pose read with enablePoseTracking/getPose: error 0.15 mm mean vs 18.6 mm without).

Pose model
----------
A pose is a list of 16 floats: the 13 joint angles (order = JOINTS, same as the stock
controller) followed by DZ (root height offset w.r.t. standing, m), PITCH and ROLL (root,
rad).  All Pedestrian hinges turn about the local y axis (pitch only):
  * leg/arm angle < 0 swings the limb FORWARD, > 0 backward
  * lower leg (knee) > 0 bends the knee, lower arm < 0 bends the elbow (forearm forward)
  * foot > 0 points the toes down, head > 0 looks down
  * root PITCH > 0 leans forward (+pi/2 = face down), < 0 backward (-pi/2 = on the back)
"""
import math
import random

from .kin import Path, FastSetter, clamp, lerp, lerp_angle, rotation_ypr, smoothstep, wrap

# ============================================================================ constants
JOINTS = ("leftArmAngle", "leftLowerArmAngle", "leftHandAngle",
          "rightArmAngle", "rightLowerArmAngle", "rightHandAngle",
          "leftLegAngle", "leftLowerLegAngle", "leftFootAngle",
          "rightLegAngle", "rightLowerLegAngle", "rightFootAngle",
          "headAngle")
# LightPedestrian PROTO (not part of this project): same joints as hidden SFRotation fields "<name>Rot" = 0 1 0 angle
JOINTS_LIGHT = tuple(n.replace('Angle', 'Rot') for n in JOINTS)
(L_ARM, L_FOREARM, L_HAND, R_ARM, R_FOREARM, R_HAND,
 L_LEG, L_KNEE, L_FOOT, R_LEG, R_KNEE, R_FOOT, HEAD) = range(13)
NJ = 13
DZ, PITCH, ROLL = 13, 14, 15
POSE_LEN = 16

# ROOT_HEIGHT, CYCLE_TO_DISTANCE_RATIO, WALK_HEIGHT and WALK_KEYS are taken from the Webots pedestrian
# controller, projects/humans/pedestrian/controllers/pedestrian/pedestrian.py (R2025a), renamed and reformatted:
# Copyright 1996-2024 Cyberbotics Ltd., licensed under the Apache License, Version 2.0 (LICENSES/Apache-2.0.txt).
ROOT_HEIGHT = 1.27                  # stock: root z when standing on z=0
CYCLE_TO_DISTANCE_RATIO = 0.22      # stock: metres of travel per key frame (8 frames per cycle)
STOCK_STRIDE = 8 * CYCLE_TO_DISTANCE_RATIO   # 1.76 m per gait cycle (two steps)

# Key frames of the stock walk (see the notice above)
WALK_HEIGHT = [-0.02, 0.04, 0.08, -0.03, -0.02, 0.04, 0.08, -0.03]
WALK_KEYS = [
    [-0.52, -0.15, 0.58, 0.7, 0.52, 0.17, -0.36, -0.74],   # left arm
    [0.0, -0.16, -0.7, -0.38, -0.47, -0.3, -0.58, -0.21],  # left lower arm
    [0.12, 0.0, 0.12, 0.2, 0.0, -0.17, -0.25, 0.0],        # left hand
    [0.52, 0.17, -0.36, -0.74, -0.52, -0.15, 0.58, 0.7],   # right arm
    [-0.47, -0.3, -0.58, -0.21, 0.0, -0.16, -0.7, -0.38],  # right lower arm
    [0.0, -0.17, -0.25, 0.0, 0.12, 0.0, 0.12, 0.2],        # right hand
    [-0.55, -0.85, -1.14, -0.7, -0.56, 0.12, 0.24, 0.4],   # left leg
    [1.4, 1.58, 1.71, 0.49, 0.84, 0.0, 0.14, 0.26],        # left lower leg
    [0.07, 0.07, -0.07, -0.36, 0.0, 0.0, 0.32, -0.07],     # left foot
    [-0.56, 0.12, 0.24, 0.4, -0.55, -0.85, -1.14, -0.7],   # right leg
    [0.84, 0.0, 0.14, 0.26, 1.4, 1.58, 1.71, 0.49],        # right lower leg
    [0.0, 0.0, 0.42, -0.07, 0.07, 0.07, -0.07, -0.36],     # right foot
    [0.18, 0.09, 0.0, 0.09, 0.18, 0.09, 0.0, 0.09],        # head
]

# ============================================================================ kinematics
# Sagittal-plane (x forward, z up) joint anchors in the root frame, from Pedestrian.proto.
_HIP, _KNEE, _ANKLE = (-0.04, -0.30), (-0.03, -0.76), (-0.092, -1.165)
_HEEL, _TOE = (-0.043, -0.105), (0.227, -0.105)       # sole points relative to the ankle
_SHOULDER, _ELBOW, _WRIST = (-0.01, 0.19), (-0.04, -0.09), (-0.035, -0.37)
_GRIP = (-0.02, -0.44)                                 # middle of the hand (zero pose)


def _rot(dx, dz, a):
    """Rotate a sagittal vector by a hinge angle a about +y (Webots right-hand rule)."""
    c, s = math.cos(a), math.sin(a)
    return dx * c + dz * s, -dx * s + dz * c


def leg_points(hip, knee, foot):
    """Knee, ankle, heel, toe positions (x, z) in the root frame."""
    kx, kz = _rot(_KNEE[0] - _HIP[0], _KNEE[1] - _HIP[1], hip)
    kx += _HIP[0]
    kz += _HIP[1]
    ax, az = _rot(_ANKLE[0] - _KNEE[0], _ANKLE[1] - _KNEE[1], hip + knee)
    ax += kx
    az += kz
    t = hip + knee + foot
    hx, hz = _rot(_HEEL[0], _HEEL[1], t)
    tx, tz = _rot(_TOE[0], _TOE[1], t)
    return (kx, kz), (ax, az), (ax + hx, az + hz), (ax + tx, az + tz)


def lowest_sole_z(j, pitch=0.0):
    """(z, 'left'|'right'): lowest heel/toe point relative to the root (standing: -1.27),
    including a root pitch (lean) rotation."""
    lows = []
    for hip, knee, foot in ((j[L_LEG], j[L_KNEE], j[L_FOOT]), (j[R_LEG], j[R_KNEE], j[R_FOOT])):
        _, _, heel, toe = leg_points(hip, knee, foot)
        lows.append(min(_rot(heel[0], heel[1], pitch)[1], _rot(toe[0], toe[1], pitch)[1]))
    return (lows[0], 'left') if lows[0] <= lows[1] else (lows[1], 'right')


_HEAD_ANCHOR, _HEAD_C, _HEAD_R = (0.01, 0.37), (0.04, 0.436), 0.12
_TORSO = ((0.12, 0.26), (0.12, -0.27), (-0.12, 0.26), (-0.12, -0.27))   # torso box corners (x, z)


def lowest_body_z(p):
    """Lowest point of the whole body (soles, knees, hips, torso, head, elbows, hands) relative to
    the root, including the root pitch.  Used to keep transitions/lying poses on the floor."""
    c, s = math.cos(p[PITCH]), math.sin(p[PITCH])
    low = 1e9
    for x, z in _TORSO:
        v = -x * s + z * c
        if v < low:
            low = v
    hx, hz = _rot(_HEAD_C[0] - _HEAD_ANCHOR[0], _HEAD_C[1] - _HEAD_ANCHOR[1], p[HEAD])
    v = -(hx + _HEAD_ANCHOR[0]) * s + (hz + _HEAD_ANCHOR[1]) * c - _HEAD_R
    low = min(low, v)
    for a, b in ((p[L_ARM], p[L_FOREARM]), (p[R_ARM], p[R_FOREARM])):
        ex, ez = _rot(_ELBOW[0] - _SHOULDER[0], _ELBOW[1] - _SHOULDER[1], a)
        ex += _SHOULDER[0]
        ez += _SHOULDER[1]
        gx, gz = _rot(_GRIP[0] - _ELBOW[0], _GRIP[1] - _ELBOW[1], a + b)
        low = min(low, -ex * s + ez * c - 0.05, -(ex + gx) * s + (ez + gz) * c - 0.04)
    for hip, knee, foot in ((p[L_LEG], p[L_KNEE], p[L_FOOT]), (p[R_LEG], p[R_KNEE], p[R_FOOT])):
        (kx, kz), (ax, az), (hx, hz), (tx, tz) = leg_points(hip, knee, foot)
        low = min(low, -kx * s + kz * c - 0.065, -ax * s + az * c - 0.05,
                  -hx * s + hz * c, -tx * s + tz * c, -_HIP[0] * s + _HIP[1] * c - 0.09)
    return low


def arm_ik(x, z, elbow_out=True):
    """Shoulder/elbow angles that put the middle of the hand at (x, z) (root frame).

    Returns (arm, lower_arm) or None if unreachable (max reach ~0.63 m from the shoulder)."""
    l1 = math.hypot(_ELBOW[0] - _SHOULDER[0], _ELBOW[1] - _SHOULDER[1])
    l2 = math.hypot(_GRIP[0] - _ELBOW[0], _GRIP[1] - _ELBOW[1])
    t1_0 = math.atan2(-(_ELBOW[0] - _SHOULDER[0]), -(_ELBOW[1] - _SHOULDER[1]))
    t2_0 = math.atan2(-(_GRIP[0] - _ELBOW[0]), -(_GRIP[1] - _ELBOW[1]))
    px, pz = x - _SHOULDER[0], z - _SHOULDER[1]
    d = math.hypot(px, pz)
    if d > l1 + l2 - 1e-6 or d < abs(l1 - l2) + 1e-6:
        return None
    psi = math.atan2(-px, -pz)                       # direction angle (0 = straight down)
    beta = math.acos(clamp((l1 * l1 + d * d - l2 * l2) / (2 * l1 * d), -1.0, 1.0))
    t1 = psi + beta if elbow_out else psi - beta     # elbow behind the hand-shoulder line
    ex, ez = -l1 * math.sin(t1), -l1 * math.cos(t1)
    t2 = math.atan2(-(px - ex), -(pz - ez))
    arm = wrap(t1 - t1_0)
    return arm, wrap((t2 - t2_0) - arm)


# ============================================================================ poses
def _pose(**kw):
    p = [0.0] * POSE_LEN
    names = {n: i for i, n in enumerate(JOINTS)}
    names.update(dz=DZ, pitch=PITCH, roll=ROLL)
    for k, v in kw.items():
        p[names[k]] = float(v)
    return p


STAND = _pose()


def sit_pose(seat_height, thigh_half=0.085, hands='lap'):
    """Seated pose for a seat whose top is `seat_height` m above the floor under the feet.
    Thighs are inclined so that the shins are vertical and the feet flat on the floor."""
    hip_z = seat_height + thigh_half                  # hip axis above the floor
    reach = (_KNEE[1] - _ANKLE[1]) - _HEEL[1]         # knee axis -> sole, vertical shin (0.51 m)
    l1 = _HIP[1] - _KNEE[1]                           # 0.46 m
    dz = (hip_z - _HIP[1]) - ROOT_HEIGHT
    c = (hip_z - reach) / l1
    for _ in range(4):                                # refine with the exact FK (anchor offsets)
        hip = -math.acos(clamp(c, -1.0, 1.0))
        p = _pose(leftLegAngle=hip, rightLegAngle=hip, leftLowerLegAngle=-hip, rightLowerLegAngle=-hip,
                  dz=dz)
        sole = lowest_sole_z(p)[0] + ROOT_HEIGHT + dz  # sole height above the floor
        c += sole / l1
        if abs(sole) < 1e-4:
            break
    if hands == 'lap':
        # hands resting on the thighs, ~40% of the way to the knees (IK)
        dx, dz_ = -math.sin(hip), -math.cos(hip)               # thigh direction
        tx = _HIP[0] + 0.20 * dx + 0.10 * (-dz_)
        tz = _HIP[1] + 0.20 * dz_ + 0.10 * dx
        ik = arm_ik(tx, tz)
        if ik:
            p[L_ARM], p[L_FOREARM] = ik
            p[R_ARM], p[R_FOREARM] = ik
    return p


# Poses resting on the floor use dz = -ROOT_HEIGHT ("as low as possible"): the whole-body
# contact clamp (lowest_body_z) lifts the root until the lowest body point touches the floor.
FLOOR = -ROOT_HEIGHT
LIE_BACK = _pose(pitch=-math.pi / 2, dz=FLOOR,
                 leftArmAngle=-2.6, leftLowerArmAngle=-0.4,      # left arm thrown above the head
                 rightArmAngle=0.12, rightLowerArmAngle=0.0,     # right arm along the body
                 leftLegAngle=-0.55, leftLowerLegAngle=1.05, leftFootAngle=-0.25,  # left knee up
                 rightLegAngle=-0.05, rightLowerLegAngle=0.1, headAngle=-0.15)
LIE_FRONT = _pose(pitch=math.pi / 2, dz=FLOOR,
                  leftArmAngle=-2.8, leftLowerArmAngle=-0.2,
                  rightArmAngle=0.25, rightLowerArmAngle=-0.4,
                  leftLegAngle=-0.12, leftLowerLegAngle=0.05, leftFootAngle=1.5,
                  rightLegAngle=-0.14, rightLowerLegAngle=0.08, rightFootAngle=1.5, headAngle=-0.55)
KNEEL_UP = _pose(pitch=0.10, dz=FLOOR, leftLegAngle=0.0, rightLegAngle=0.0,
                 leftLowerLegAngle=1.6, rightLowerLegAngle=1.6, leftFootAngle=1.2, rightFootAngle=1.2,
                 leftArmAngle=-0.25, rightArmAngle=-0.25, leftLowerArmAngle=-0.4, rightLowerArmAngle=-0.4)
HANDS_KNEES = _pose(pitch=1.15, dz=FLOOR, leftLegAngle=-1.15, rightLegAngle=-1.15,
                    leftLowerLegAngle=1.55, rightLowerLegAngle=1.55, leftFootAngle=1.0, rightFootAngle=1.0,
                    leftArmAngle=-1.15, rightArmAngle=-1.15, headAngle=-0.6)
SIT_FLOOR = _pose(pitch=-0.25, dz=FLOOR, leftLegAngle=-1.32, rightLegAngle=-1.32,
                  leftLowerLegAngle=0.08, rightLowerLegAngle=0.08, leftFootAngle=-0.3, rightFootAngle=-0.3,
                  leftArmAngle=0.75, rightArmAngle=0.75, headAngle=0.15)
STUMBLE = _pose(pitch=0.45, dz=FLOOR, leftLegAngle=-0.9, leftLowerLegAngle=1.1, leftFootAngle=0.3,
                rightLegAngle=0.35, rightLowerLegAngle=0.4, leftArmAngle=-1.3, rightArmAngle=-1.3,
                leftLowerArmAngle=-0.3, rightLowerArmAngle=-0.3, headAngle=-0.3)
CROUCH_BACK = _pose(pitch=-0.35, dz=FLOOR, leftLegAngle=-1.0, rightLegAngle=-1.0,
                    leftLowerLegAngle=1.3, rightLowerLegAngle=1.3, leftArmAngle=-1.2, rightArmAngle=-1.0,
                    headAngle=0.3)
WAVE_BASE = _pose(rightArmAngle=-2.75, rightLowerArmAngle=-0.45, headAngle=-0.08,
                  leftArmAngle=0.05)

# (pose, seconds, slide along the heading in metres) - the root stays on the floor via the clamp
FALL_KEYS = {
    'front': [(STUMBLE, 0.35, 0.35), (HANDS_KNEES, 0.35, 0.25), (LIE_FRONT, 0.45, 0.30)],
    'back': [(CROUCH_BACK, 0.35, -0.15), (SIT_FLOOR, 0.35, -0.25), (LIE_BACK, 0.50, -0.45)],
}
GETUP_KEYS = {
    'front': [(HANDS_KNEES, 1.2, -0.60), (KNEEL_UP, 0.9, 0.0), (STAND, 1.1, 0.20)],
    'back': [(SIT_FLOOR, 1.0, 0.55), (KNEEL_UP, 1.2, 0.35), (STAND, 1.1, 0.10)],
}


# ============================================================================ gaits
class Gait:
    """Precomputed walking cycle (N samples, cubic Catmull-Rom through the 8 stock key frames).

    stride      metres per full cycle (two steps).  Stock = 1.76 m.
    leg_amp     scale of leg/foot angles; arm_amp scale of arm angles (0 = arms still)
    lean        constant forward root pitch (rad); head = constant head angle added
    ground      'fk' -> root height from forward kinematics (lowest sole touches the floor),
                'stock' -> stock WALK_HEIGHT offsets (scaled by leg_amp).
    """

    def __init__(self, name, stride=STOCK_STRIDE, speed=1.15, leg_amp=1.0, arm_amp=1.0, lean=0.0,
                 head=0.0, ground='fk', samples=32):
        self.name, self.stride, self.speed = name, stride, speed
        self.lean, self.samples = lean, samples
        self.table = []
        for k in range(samples):
            u = 8.0 * k / samples
            i = int(u)
            f = u - i
            row = [0.0] * POSE_LEN
            for j in range(NJ):
                key = WALK_KEYS[j]
                p0, p1, p2, p3 = key[(i - 1) % 8], key[i % 8], key[(i + 1) % 8], key[(i + 2) % 8]
                v = 0.5 * ((2 * p1) + (-p0 + p2) * f + (2 * p0 - 5 * p1 + 4 * p2 - p3) * f * f +
                           (-p0 + 3 * p1 - 3 * p2 + p3) * f * f * f)
                if j <= R_HAND:
                    v *= arm_amp
                elif j <= R_FOOT:
                    v *= leg_amp
                else:
                    v = v * leg_amp + head
                row[j] = v
            if ground == 'stock':
                h0, h1 = WALK_HEIGHT[i % 8], WALK_HEIGHT[(i + 1) % 8]
                row[DZ] = (h0 + (h1 - h0) * f) * leg_amp
            row[PITCH] = lean
            self.table.append(row)
        if ground == 'fk':
            # lean rotates the whole body about the root: account for it in the contact height
            for row in self.table:
                low, _ = lowest_sole_z(row, lean)
                row[DZ] = -low - ROOT_HEIGHT

    def sample(self, phase, out):
        """Write the pose at `phase` (cycles, any real) into list `out`."""
        u = (phase % 1.0) * self.samples
        i = int(u)
        f = u - i
        a = self.table[i]
        b = self.table[(i + 1) % self.samples]
        for j in range(POSE_LEN):
            out[j] = a[j] + (b[j] - a[j]) * f
        return out


GAITS = {
    # stock look (long 1.76 m stride), FK ground contact
    'normal': Gait('normal', stride=STOCK_STRIDE, speed=1.15),
    'stock': Gait('stock', stride=STOCK_STRIDE, speed=1.15, ground='stock'),
    # brisk staff walk: shorter stride, higher cadence
    'staff': Gait('staff', stride=1.45, speed=1.3, leg_amp=0.85, arm_amp=0.9),
    # senior: slow, short shuffling steps, little arm swing, slight stoop, eyes down
    'senior': Gait('senior', stride=0.85, speed=0.6, leg_amp=0.5, arm_amp=0.35, lean=0.10, head=0.12),
    # rollator user: like senior, no lean (the frame is held by the arms, see Human.hold)
    'rollator': Gait('rollator', stride=0.8, speed=0.5, leg_amp=0.45, arm_amp=0.0, lean=0.0, head=0.1),
}


# ============================================================================ actions
class _Action:
    blend = 0.5           # seconds of pose blending when this action starts
    open_ended = False    # True: ends as soon as another action is queued
    clamp = False         # True: keep the whole body above the floor (lowest_body_z)

    def begin(self, h, t):
        pass

    def step(self, h, t, dt, out):
        """Fill `out` (target pose), move h.x/h.y/h.yaw; return True when finished."""
        raise NotImplementedError


class Walk(_Action):
    blend = 0.35

    def __init__(self, points, speed=None, gait='normal', loop=False, accel=1.2):
        self.gait = GAITS[gait] if isinstance(gait, str) else gait
        self.points = points
        self.loop = loop
        self.speed = speed if speed is not None else self.gait.speed
        self.accel = accel
        self.open_ended = loop

    def begin(self, h, t):
        self.s = 0.0
        self.v = 0.0
        if isinstance(self.points, Path):
            self.path = self.points
        else:
            pts = [tuple(p) for p in self.points]
            # a one-way walk starts where the human stands
            if not self.loop and math.hypot(h.x - pts[0][0], h.y - pts[0][1]) > 0.05:
                pts.insert(0, (h.x, h.y))
            if len(pts) < 2:
                pts.insert(0, (h.x, h.y))
            self.path = Path(pts, loop=self.loop)

    def step(self, h, t, dt, out):
        p = self.path
        remaining = float('inf') if p.loop else p.length - self.s
        v_target = self.speed * h.speed_scale
        if remaining < float('inf'):
            v_target = min(v_target, math.sqrt(max(0.0, 2.0 * self.accel * remaining)))
        self.v = min(v_target, self.v + self.accel * dt) if self.v < v_target else v_target
        ds = self.v * dt
        self.s += ds
        h.phase += ds / self.gait.stride
        x, y, _ = p.point(self.s)
        h.x, h.y = x, y
        h.yaw = lerp_angle(h.yaw, p.heading(self.s), min(1.0, 10.0 * dt))
        self.gait.sample(h.phase, out)
        # fade the gait in/out with speed (start/stop look natural)
        w = smoothstep(self.v / max(0.15, 0.5 * self.speed))
        if w < 1.0:
            for j in range(POSE_LEN):
                out[j] = h.rest[j] + (out[j] - h.rest[j]) * w
        return (not p.loop) and remaining <= 0.01


class Idle(_Action):
    """Standing with subtle motion: breathing, arm sway, slow head nods, weight shift."""
    blend = 0.5

    def __init__(self, duration=None, base=None):
        self.duration = duration
        self.base = base
        self.open_ended = duration is None

    def begin(self, h, t):
        self.t0 = t
        self.yaw0 = h.yaw

    def step(self, h, t, dt, out):
        base = self.base or h.rest
        r = h.rnd
        out[:] = base
        out[DZ] += 0.004 * math.sin(2 * math.pi * 0.25 * t + r[0])             # breathing
        out[L_ARM] += 0.035 * math.sin(2 * math.pi * 0.18 * t + r[1])          # arm sway
        out[R_ARM] += 0.035 * math.sin(2 * math.pi * 0.21 * t + r[2])
        out[L_FOREARM] -= 0.04 + 0.03 * math.sin(2 * math.pi * 0.13 * t + r[3])
        out[R_FOREARM] -= 0.04 + 0.03 * math.sin(2 * math.pi * 0.11 * t + r[4])
        out[HEAD] += 0.06 * math.sin(2 * math.pi * 0.07 * t + r[5]) + 0.03 * math.sin(2 * math.pi * 0.23 * t)
        h.yaw = self.yaw0 + 0.05 * math.sin(2 * math.pi * 0.05 * t + r[7])       # looks around
        return self.duration is not None and t - self.t0 >= self.duration


class Turn(_Action):
    blend = 0.3

    def __init__(self, heading, rate=1.6):
        self.heading, self.rate = heading, rate

    def step(self, h, t, dt, out):
        d = wrap(self.heading - h.yaw)
        stepd = clamp(d, -self.rate * dt, self.rate * dt)
        h.yaw += stepd
        h.phase += abs(stepd) * 0.25 / GAITS['senior'].stride     # small shuffle while turning
        GAITS['senior'].sample(h.phase, out)
        for j in range(POSE_LEN):
            out[j] = h.rest[j] + (out[j] - h.rest[j]) * 0.6
        return abs(d) < 0.02


class Sit(_Action):
    """Sit down on a seat.  The human must stand at the approach point facing seat_heading
    (Human.sit() queues the Walk/Turn for that).  Root slides back onto the seat while lowering."""
    blend = 1.3

    def __init__(self, seat_xy, seat_heading, seat_height, duration=None, depth=0.0):
        self.seat = seat_xy
        self.heading = seat_heading
        self.pose = sit_pose(seat_height)
        self.duration = duration
        self.depth = depth
        self.open_ended = duration is None

    def begin(self, h, t):
        self.t0 = t
        self.x0, self.y0 = h.x, h.y
        self.yaw0 = h.yaw

    def step(self, h, t, dt, out):
        s = smoothstep((t - self.t0) / self.blend)
        cx = self.seat[0] - self.depth * math.cos(self.heading)
        cy = self.seat[1] - self.depth * math.sin(self.heading)
        h.x, h.y = lerp(self.x0, cx, s), lerp(self.y0, cy, s)
        h.yaw = lerp_angle(self.yaw0, self.heading, s)
        out[:] = self.pose
        r = h.rnd
        out[HEAD] += 0.05 * math.sin(2 * math.pi * 0.06 * t + r[5])
        out[DZ] += 0.003 * math.sin(2 * math.pi * 0.25 * t + r[0])
        out[L_FOREARM] += 0.03 * math.sin(2 * math.pi * 0.1 * t + r[3])
        return self.duration is not None and t - self.t0 >= self.duration


class StandUp(_Action):
    blend = 1.1

    def __init__(self, forward=0.45):
        self.forward = forward

    def begin(self, h, t):
        self.t0 = t
        self.x0, self.y0 = h.x, h.y
        self.x1 = h.x + self.forward * math.cos(h.yaw)
        self.y1 = h.y + self.forward * math.sin(h.yaw)

    def step(self, h, t, dt, out):
        s = smoothstep((t - self.t0) / self.blend)
        h.x, h.y = lerp(self.x0, self.x1, s), lerp(self.y0, self.y1, s)
        out[:] = h.rest
        return t - self.t0 >= self.blend


class Keyframes(_Action):
    """Chain of key poses [(pose, seconds, slide_m), ...] blended with smoothstep, starting from
    the current pose.  The root slides along the heading; the floor clamp keeps it grounded."""
    blend = 0.0
    clamp = True

    def __init__(self, keys):
        self.keys = keys

    def begin(self, h, t):
        self.t0 = t
        self.start = list(h.pose)
        self.x0, self.y0 = h.x, h.y

    def step(self, h, t, dt, out):
        el = t - self.t0
        prev, acc, slid = self.start, 0.0, 0.0
        done = True
        for pose, dur, slide in self.keys:
            if el < acc + dur:
                s = smoothstep((el - acc) / dur)
                for j in range(POSE_LEN):
                    out[j] = prev[j] + (pose[j] - prev[j]) * s
                slid += slide * s
                done = False
                break
            prev, acc, slid = pose, acc + dur, slid + slide
        if done:
            out[:] = self.keys[-1][0]
        h.x = self.x0 + slid * math.cos(h.yaw)
        h.y = self.y0 + slid * math.sin(h.yaw)
        return done


class LieStill(_Action):
    """Lying on the floor ('back' or 'front'), breathing."""
    blend = 0.3
    clamp = True

    def __init__(self, kind='back', duration=None):
        self.pose = LIE_BACK if kind == 'back' else LIE_FRONT
        self.duration = duration
        self.open_ended = duration is None

    def begin(self, h, t):
        self.t0 = t

    def step(self, h, t, dt, out):
        out[:] = self.pose
        out[HEAD] += 0.03 * math.sin(2 * math.pi * 0.3 * t)
        return self.duration is not None and t - self.t0 >= self.duration


class Wave(_Action):
    blend = 0.6

    def __init__(self, duration=4.0, freq=1.4):
        self.duration, self.freq = duration, freq
        self.open_ended = duration is None

    def begin(self, h, t):
        self.t0 = t

    def step(self, h, t, dt, out):
        out[:] = WAVE_BASE
        w = 2 * math.pi * self.freq * (t - self.t0)
        out[R_FOREARM] += 0.42 * math.sin(w)
        out[R_HAND] += 0.25 * math.sin(w - 0.6)
        out[DZ] += 0.004 * math.sin(2 * math.pi * 0.25 * t)
        return self.duration is not None and t - self.t0 >= self.duration


# ============================================================================ props
class Prop:
    """A separate Solid (e.g. a rollator) kept `forward` m in front of its human, on the floor,
    while the human walks/stands/turns.  During Sit/Lie it stays parked where it was.
    Cost: <= 2 field writes per step, only while it moves."""

    FOLLOW = ('Walk', 'Idle', 'Turn', 'Wave')

    def __init__(self, node, forward=0.45, z=0.0):
        self.f_trans = node.getField('translation')
        self.f_rot = node.getField('rotation')
        self.forward, self.z = forward, z
        self.last = None

    def update(self, h, fs):
        follow = getattr(h.action, 'prop_follow', None)
        if follow is None:
            follow = type(h.action).__name__ in self.FOLLOW
        if not follow:
            return 0
        x = h.x + self.forward * math.cos(h.yaw)
        y = h.y + self.forward * math.sin(h.yaw)
        g = h.ground_z() if callable(h.ground_z) else h.ground_z
        cur = (x, y, g + self.z, h.yaw)
        if self.last is not None and max(abs(a - b) for a, b in zip(cur, self.last)) < 5e-4:
            return 0
        self.last = cur
        if fs:
            fs.v3(self.f_trans, x, y, g + self.z)
            fs.rot(self.f_rot, 0.0, 0.0, 1.0, h.yaw)
        else:
            self.f_trans.setSFVec3f([x, y, g + self.z])
            self.f_rot.setSFRotation([0.0, 0.0, 1.0, h.yaw])
        return 2


# ============================================================================ human
class Human:
    """One pedestrian.  Owns an action queue; Crowd.update() writes its fields."""

    def __init__(self, node, index, ground_z=0.0, rest=None, seed=None, xy_yaw=None):
        self.index = index
        self.node = None
        if xy_yaw is not None:
            self.x, self.y, self.yaw = xy_yaw
        if node is not None:
            self.bind(node, read_pose=xy_yaw is None)
        self.ground_z = ground_z                      # float or zero-arg callable (platforms)
        self.speed_scale = 1.0
        self.phase = 0.0
        self.rest = list(rest) if rest else list(STAND)
        self.pose = list(self.rest)
        self.target = [0.0] * POSE_LEN
        self.blend_from = list(self.rest)
        self.blend_t0, self.blend_dur = -1.0, 0.0
        self.queue = []
        self.action = None
        self.default = Idle()
        self.hold = None                               # {joint_index: angle} overrides
        rng = random.Random(seed if seed is not None else index * 7919 + 17)
        self.rnd = [rng.uniform(0, 2 * math.pi) for _ in range(8)]
        self.last = [None] * (NJ + 2)                  # last written values (change threshold)
        self.prop = None
        self.min_root = None

    def bind(self, node, read_pose=True):
        """Attach the Webots node (done later for nodes spawned at runtime)."""
        self.node = node
        self.f_trans = node.getField('translation')
        self.f_rot = node.getField('rotation')
        self.light = node.getField('leftArmRot') is not None      # LightPedestrian PROTO
        self.f_joints = [node.getField(n) for n in (JOINTS_LIGHT if self.light else JOINTS)]
        if any(f is None for f in self.f_joints):
            raise RuntimeError('node %s has no pedestrian joint fields' % node.getDef())
        if not self.light:
            # A 'rigid' Pedestrian (empty controllerArgs) STILL exposes the 13 hidden angle fields,
            # but they drive nothing: writing them is silently ignored.  Detect it here.
            ca = node.getField('controllerArgs')
            if ca is not None and ca.getCount() == 0:
                raise RuntimeError('pedestrian %s is rigid (empty controllerArgs): set controllerArgs '
                                   '[ "animated" ] to animate its joints' % node.getDef())
        if read_pose:
            x, y, z = self.f_trans.getSFVec3f()
            ax, ay, az, ang = self.f_rot.getSFRotation()
            self.x, self.y = x, y
            self.yaw = ang if az >= 0 else -ang          # assumes an upright initial rotation

    # ---------------------------------------------------------------- high-level API
    def do(self, action, now=False):
        """Queue an action (now=True: interrupt the current one)."""
        if now:
            self.queue[:] = [action]
            self.action = None
        else:
            self.queue.append(action)
        return self

    def walk(self, points, speed=None, gait='normal', loop=False, now=False):
        if loop and math.hypot(self.x - points[0][0], self.y - points[0][1]) > 0.05:
            self.do(Walk([points[0]], speed, gait), now)      # lead-in to the loop start
            now = False
        return self.do(Walk(points, speed, gait, loop), now)

    def idle(self, duration=None, now=False):
        return self.do(Idle(duration), now)

    def wave(self, duration=4.0, now=False):
        return self.do(Wave(duration), now)

    def lie(self, kind='back', duration=None, now=True):
        """Fall ('front': trip forward, 'back': collapse backwards) and stay on the floor."""
        self.do(Keyframes(FALL_KEYS[kind]), now)
        return self.do(LieStill(kind, duration))

    def get_up(self):
        kind = 'back' if self.pose[PITCH] < 0 else 'front'
        return self.do(Keyframes(GETUP_KEYS[kind]))

    def sit(self, seat_xy, seat_heading, seat_height=0.45, duration=None, approach=0.5,
            gait='senior', speed=None, depth=0.0):
        """Walk to `approach` m in front of the seat, turn round, sit (seat faces seat_heading)."""
        ax = seat_xy[0] + approach * math.cos(seat_heading)
        ay = seat_xy[1] + approach * math.sin(seat_heading)
        self.do(Walk([(ax, ay)], speed=speed, gait=gait))
        self.do(Turn(seat_heading))
        return self.do(Sit(seat_xy, seat_heading, seat_height, duration, depth))

    def stand_up(self):
        return self.do(StandUp())

    def busy(self):
        return self.action is not None and not isinstance(self.action, Idle) or bool(self.queue)

    # ---------------------------------------------------------------- per step
    def advance(self, t, dt):
        if self.action is None or (self.queue and self.action.open_ended):
            nxt = self.queue.pop(0) if self.queue else self.default
            self._start(nxt, t)
        done = self.action.step(self, t, dt, self.target)
        if done:
            nxt = self.queue.pop(0) if self.queue else self.default
            self._start(nxt, t)
            self.action.step(self, t, 0.0, self.target)
        # blend from the pose we had when the action changed
        blending = t - self.blend_t0 < self.blend_dur
        if blending:
            s = smoothstep((t - self.blend_t0) / self.blend_dur)
            bf, tg, p = self.blend_from, self.target, self.pose
            for j in range(POSE_LEN):
                p[j] = bf[j] + (tg[j] - bf[j]) * s
        else:
            self.pose[:] = self.target
        if self.hold:
            for j, v in self.hold.items():
                self.pose[j] = v
        # whole-body floor contact during transitions / floor poses (~25 us per call)
        self.min_root = -lowest_body_z(self.pose) if (blending or self.action.clamp) else None

    def _start(self, action, t):
        if action is self.default and isinstance(self.action, Idle) and self.action is self.default:
            return
        self.blend_from[:] = self.pose
        self.blend_t0, self.blend_dur = t, action.blend
        self.action = action
        action.begin(self, t)

    def root_z(self):
        g = self.ground_z() if callable(self.ground_z) else self.ground_z
        z = ROOT_HEIGHT + self.pose[DZ]
        if self.min_root is not None and z < self.min_root:
            z = self.min_root
        return g + z


# ============================================================================ crowd
class Crowd:
    """All pedestrians animated by one supervisor.

    joint_every  write the 13 joint fields every N steps (root every step); staggered so that
                 1/N of the crowd is written per step.  joint_eps / pos_eps skip writes whose
                 value did not change (seated/lying/idle humans then cost ~nothing).
    fast         use raw ctypes writes (kin.FastSetter) instead of Field.setSFFloat().
    """

    def __init__(self, supervisor, joint_every=1, joint_eps=0.002, pos_eps=0.0005, fast=True, stagger=True):
        self.sup = supervisor
        self.humans = []
        self.by_def = {}
        self.stagger = stagger
        self.joint_every = max(1, int(joint_every))
        self.joint_eps, self.pos_eps = joint_eps, pos_eps
        self.fs = FastSetter() if fast else None
        self.t_last = None
        self.k = 0
        self.writes = 0                                  # field writes issued (statistics)
        self.lod = None                                  # see enable_lod()

    def enable_lod(self, near=15.0, mid=35.0, far=70.0, viewpoint=None):
        """Distance level-of-detail for joint writes, measured from the Viewpoint (or any
        zero-arg callable returning (x, y)): d < near -> every step, < mid -> every 2nd step,
        < far -> every 4th step, beyond -> joints frozen (root still moves).  The Viewpoint
        position is read through enableSFTracking (no round trip per step)."""
        if viewpoint is None:
            root = self.sup.getRoot().getField('children')
            vp = None
            for i in range(root.getCount()):
                n = root.getMFNode(i)
                if n.getTypeName() == 'Viewpoint':
                    vp = n
                    break
            f = vp.getField('position')
            f.enableSFTracking(int(self.sup.getBasicTimeStep()))
            viewpoint = lambda: f.getSFVec3f()[:2]  # noqa: E731
        self.lod = (viewpoint, near * near, mid * mid, far * far)

    def add(self, def_name, **kw):
        node = self.sup.getFromDef(def_name)
        if node is None:
            raise KeyError('no node DEF %s' % def_name)
        h = Human(node, len(self.humans), **kw)
        self.humans.append(h)
        self.by_def[def_name] = h
        return h

    def spawn(self, def_name, x, y, yaw=0.0, ground_z=0.0, shirt=(0.5, 0.5, 0.5), pants=(0.2, 0.2, 0.3),
              skin=(0.9, 0.7, 0.6), shoes=None, extra='', proto='Pedestrian', **kw):
        """Insert a new animated pedestrian at runtime (~50-90 ms per stock Pedestrian, measured).

        The world MUST declare   IMPORTABLE EXTERNPROTO "<url>/Pedestrian.proto"   (it may also
        have the plain EXTERNPROTO line for instances in the file).  Without it the import
        silently adds nothing.  The import is synchronous: the node is bound immediately.
        proto='LightPedestrian' spawns a LightPedestrian PROTO instead (the world declares it IMPORTABLE too)."""
        if proto == 'LightPedestrian':
            s = ('DEF %s LightPedestrian { translation %.4f %.4f %.4f rotation 0 0 1 %.5f '
                 'shirtColor %.3f %.3f %.3f pantsColor %.3f %.3f %.3f skinColor %.3f %.3f %.3f %s %s }'
                 % (def_name, x, y, ground_z + ROOT_HEIGHT, yaw, *shirt, *pants, *skin,
                    ('shoesColor %.3f %.3f %.3f' % tuple(shoes)) if shoes else '', extra))
        else:
            s = ('DEF %s Pedestrian { translation %.4f %.4f %.4f rotation 0 0 1 %.5f name "%s" '
                 'controller "<none>" controllerArgs [ "animated" ] '
                 'shirtColor %.3f %.3f %.3f pantsColor %.3f %.3f %.3f skinColor %.3f %.3f %.3f %s %s }'
                 % (def_name, x, y, ground_z + ROOT_HEIGHT, yaw, def_name.lower(), *shirt, *pants, *skin,
                    ('shoesColor %.3f %.3f %.3f' % tuple(shoes)) if shoes else '', extra))
        self.sup.getRoot().getField('children').importMFNodeFromString(-1, s)
        node = self.sup.getFromDef(def_name)
        if node is None:
            raise RuntimeError('import of %s failed: declare IMPORTABLE EXTERNPROTO for %s in the world'
                               % (def_name, proto))
        h = Human(node, len(self.humans), ground_z=ground_z, xy_yaw=(x, y, yaw), **kw)
        self.humans.append(h)
        self.by_def[def_name] = h
        return h

    def remove(self, h):
        """Delete a (spawned) human from the world and the crowd."""
        self.humans.remove(h)
        self.by_def = {k: v for k, v in self.by_def.items() if v is not h}
        for i, o in enumerate(self.humans):
            o.index = i
        h.node.remove()

    def update(self, t):
        dt = 0.0 if self.t_last is None else t - self.t_last
        self.t_last = t
        k = self.k
        self.k += 1
        je = self.joint_every
        st = self.stagger
        lod = self.lod
        if lod:
            vx, vy = lod[0]()
        for h in self.humans:
            if h.node is None:
                continue
            h.advance(t, dt)
            if lod:
                d2 = (h.x - vx) ** 2 + (h.y - vy) ** 2
                e = 1 if d2 < lod[1] else 2 if d2 < lod[2] else 4 if d2 < lod[3] else 0
                self.write(h, e != 0 and (k + h.index) % e == 0)
            else:
                self.write(h, je == 1 or ((k + h.index) if st else k) % je == 0)

    def write(self, h, joints=True):
        last, p, eps = h.last, h.pose, self.pos_eps
        z = h.root_z()
        tr = (h.x, h.y, z)
        lt = last[NJ]
        if lt is None or abs(tr[0] - lt[0]) > eps or abs(tr[1] - lt[1]) > eps or abs(tr[2] - lt[2]) > eps:
            if self.fs:
                self.fs.v3(h.f_trans, tr[0], tr[1], tr[2])
            else:
                h.f_trans.setSFVec3f([tr[0], tr[1], tr[2]])
            last[NJ] = tr
            self.writes += 1
        rot = (h.yaw, p[PITCH], p[ROLL])
        lr = last[NJ + 1]
        if lr is None or abs(wrap(rot[0] - lr[0])) > eps or abs(rot[1] - lr[1]) > eps or abs(rot[2] - lr[2]) > eps:
            r = rotation_ypr(rot[0], rot[1], rot[2])
            if self.fs:
                self.fs.rot(h.f_rot, r[0], r[1], r[2], r[3])
            else:
                h.f_rot.setSFRotation(r)
            last[NJ + 1] = rot
            self.writes += 1
        if joints:
            ej = self.joint_eps
            fj = h.f_joints
            fs = self.fs
            light = h.light
            for j in range(NJ):
                v = p[j]
                lv = last[j]
                if lv is None or abs(v - lv) > ej:
                    if light:
                        if fs:
                            fs.rot(fj[j], 0.0, 1.0, 0.0, v)
                        else:
                            fj[j].setSFRotation([0.0, 1.0, 0.0, float(v)])
                    elif fs:
                        fs.f(fj[j], v)
                    else:
                        fj[j].setSFFloat(float(v))
                    last[j] = v
                    self.writes += 1
        if h.prop is not None:
            self.writes += h.prop.update(h, self.fs)
