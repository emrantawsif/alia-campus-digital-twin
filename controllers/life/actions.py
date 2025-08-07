"""Extra animation actions for the campus people (on top of alialife.humans).

PWalk   follow one walk leg of a walkgraph.Route: 3-D polyline (stairs), keep-right lane already
        in the points, a dynamic sideways offset (stepping aside for robots) and a speed factor;
        path_block() tells where a robot / person comes close to the rest of the walk
PTurn   turn on the spot with the person's own gait (rollator users keep their hands on the frame)
Jump    teleport (stair cores: the floor change happens out of sight in the stair room)
PoseMove  key-framed whole-body move (lying down in bed, getting up, kneeling) with root motion
Hold    hold a pose with breathing and an optional periodic motion (cook, gym, nurse, garden)
Hidden  off site (staff off duty, visitors not here): parked under the ground, no writes
HiddenWait  still off site for a few seconds (staggered arrivals, e.g. getting off the bus)
"""

import math

from alialife import humans as H
from alialife.kin import Path, clamp, lerp, lerp_angle, smoothstep, wrap

P = H._pose


def _fk_dz(pose, top):
    """dz that puts the lowest body point of `pose` at height `top` above the floor."""
    p = list(pose)
    p[H.DZ] = 0.0
    low = H.lowest_body_z(p)
    return top - low - H.ROOT_HEIGHT


# ----------------------------------------------------------------------------- extra poses
LIE_BED_RAW = P(pitch=-math.pi / 2, leftArmAngle=0.10, rightArmAngle=0.10, leftLowerArmAngle=-0.25,
                rightLowerArmAngle=-0.25, leftLegAngle=-0.02, rightLegAngle=0.02, leftLowerLegAngle=0.08,
                rightLowerLegAngle=0.06, leftFootAngle=0.15, rightFootAngle=0.15, headAngle=0.30)
BED_TOP = 0.47           # mattress top above the floor (generator/arch.py bed)


def bed_pose(top=BED_TOP + 0.01):
    p = list(LIE_BED_RAW)
    p[H.DZ] = _fk_dz(p, top)
    return p


LIE_BED = bed_pose()
RECLINE = P(pitch=-0.95, leftLegAngle=-1.15, rightLegAngle=-1.05, leftLowerLegAngle=0.9, rightLowerLegAngle=0.8,
            leftArmAngle=0.55, rightArmAngle=0.55, leftLowerArmAngle=-0.2, rightLowerArmAngle=-0.2, headAngle=0.25)
RECLINE[H.DZ] = _fk_dz(RECLINE, BED_TOP)
SIT_EDGE = H.sit_pose(BED_TOP)
KNEEL_CARE = P(pitch=0.22, dz=H.FLOOR, leftLegAngle=0.0, rightLegAngle=-0.9, leftLowerLegAngle=1.6,
               rightLowerLegAngle=1.55, leftFootAngle=1.2, rightFootAngle=0.25, leftArmAngle=-0.85,
               rightArmAngle=-0.6, leftLowerArmAngle=-0.55, rightLowerArmAngle=-0.7, headAngle=0.55)
WORK = P(pitch=0.06, leftArmAngle=-0.45, rightArmAngle=-0.5, leftLowerArmAngle=-1.15, rightLowerArmAngle=-1.2,
         leftHandAngle=0.2, rightHandAngle=0.2, headAngle=0.38)
HANDOVER = P(pitch=0.04, leftArmAngle=-1.15, rightArmAngle=-1.1, leftLowerArmAngle=-0.35, rightLowerArmAngle=-0.4,
             headAngle=0.12)
LOOK_DOWN = P(pitch=0.32, leftArmAngle=-0.25, rightArmAngle=-0.55, leftLowerArmAngle=-0.5, rightLowerArmAngle=-0.9,
              headAngle=0.45, leftLegAngle=-0.12, leftLowerLegAngle=0.2, rightLegAngle=0.05)
LEAN_FENCE = P(pitch=0.10, leftArmAngle=-0.75, rightArmAngle=-0.75, leftLowerArmAngle=-0.9, rightLowerArmAngle=-0.9,
               headAngle=0.1)
DESK = P(leftArmAngle=-0.55, rightArmAngle=-0.6, leftLowerArmAngle=-0.9, rightLowerArmAngle=-0.85, headAngle=0.3)
READ = P(leftArmAngle=-0.5, rightArmAngle=-0.5, leftLowerArmAngle=-1.45, rightLowerArmAngle=-1.45,
         leftHandAngle=-0.3, rightHandAngle=-0.3, headAngle=0.5)
VIEW = P(leftArmAngle=0.25, rightArmAngle=0.25, leftLowerArmAngle=-0.35, rightLowerArmAngle=-0.35, headAngle=-0.08)
for _p in (WORK, HANDOVER, LOOK_DOWN, LEAN_FENCE):
    _p[H.DZ] = -H.lowest_sole_z(_p, _p[H.PITCH])[0] - H.ROOT_HEIGHT


def with_arms(pose, ik):
    p = list(pose)
    if ik:
        p[H.L_ARM], p[H.L_FOREARM] = ik
        p[H.R_ARM], p[H.R_FOREARM] = ik
    return p


ROLL_IK = H.arm_ik(0.27, -0.35)
ROLL_STAND = with_arms(H.STAND, ROLL_IK)


def rollator_gait():
    g = H.Gait('rollator_hold', stride=0.8, speed=0.5, leg_amp=0.45, arm_amp=0.0, lean=0.04, head=0.1)
    for row in g.table:
        row[H.L_ARM], row[H.L_FOREARM] = ROLL_IK
        row[H.R_ARM], row[H.R_FOREARM] = ROLL_IK
    return g


GAITS = dict(H.GAITS)
GAITS['rollator_hold'] = rollator_gait()


# ----------------------------------------------------------------------------- actions
class PWalk(H._Action):
    """Walk one leg.  `owner` (the Person) provides speed_mod (0..1) and side_off (m, + = right)."""
    blend = 0.35
    prop_follow = True
    slow = False

    def __init__(self, owner, leg, speed, gait, activity='walking'):
        self.owner = owner
        self.leg = leg
        self.speed = speed
        self.gait = GAITS[gait] if isinstance(gait, str) else gait
        self.activity = activity

    def begin(self, h, t):
        L = self.leg
        xy = [(p[0], p[1]) for p in L.pts]
        zs = [p[2] for p in L.pts]
        lanes = list(L.lanes)
        halfs = list(L.halfs)
        if math.hypot(h.x - xy[0][0], h.y - xy[0][1]) > 0.08:
            xy.insert(0, (h.x, h.y))
            # from where the feet are now (e.g. half-way down a stair flight), not from the floor level
            gz = h.ground_z if isinstance(h.ground_z, float) and abs(h.ground_z - zs[0]) < 2.0 else zs[0]
            zs.insert(0, gz)
            lanes.insert(0, 0.0)
            halfs.insert(0, 0.6)
        # drop zero-length segments (Path needs distinct points)
        X, Z, LA, HA = [xy[0]], [zs[0]], [], []
        for i in range(1, len(xy)):
            if math.hypot(xy[i][0] - X[-1][0], xy[i][1] - X[-1][1]) < 0.02:
                continue
            X.append(xy[i])
            Z.append(zs[i])
            LA.append(lanes[i - 1] if i - 1 < len(lanes) else 0.0)
            HA.append(halfs[i - 1] if i - 1 < len(halfs) else 0.6)
        if len(X) < 2:
            X.append((X[0][0] + 1e-3, X[0][1]))
            Z.append(Z[0])
            LA.append(0.0)
            HA.append(0.6)
        self.path = Path(X)
        self.z = Z
        self.lanes = LA
        self.halfs = HA
        self.s = 0.0
        self.v = 0.0
        self.extra = 0.0
        self.seg = 0

    def remaining(self):
        return self.path.length - self.s

    def side_range(self):
        """Allowed sideways offset (relative to the walked line) on the current segment."""
        return self.side_range_at(self.seg)

    def side_range_at(self, i):
        i = max(0, min(i, len(self.halfs) - 1))
        half, lane = self.halfs[i], self.lanes[i]
        lo = -half + 0.35 - lane
        hi = half - 0.35 - lane
        return (min(0.0, lo), max(0.0, hi))

    def path_block(self, x, y, clear, ahead=3.5):
        """Closest approach of the point (x, y) to the rest of this walk (the next `ahead` m):
        (distance along the walk, signed offset from the walked line (+ = right), segment index) when it
        comes within `clear` m, else None."""
        p = self.path
        pts, cum = p.pts, p.cum
        s0 = self.s
        i = min(self.seg, len(pts) - 2)
        n = len(pts) - 1
        best = None
        while i < n and cum[i] < s0 + ahead:
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            dx, dy = bx - ax, by - ay
            L = cum[i + 1] - cum[i]
            if L > 1e-9:
                tt = ((x - ax) * dx + (y - ay) * dy) / (L * L)
                tmin = (s0 - cum[i]) / L if cum[i] < s0 else 0.0
                tt = min(1.0, max(tmin, tt))
                px, py = ax + tt * dx, ay + tt * dy
                d = math.hypot(x - px, y - py)
                if d < clear:
                    s = cum[i] + tt * L - s0
                    if s <= ahead and (best is None or s < best[0]):
                        best = (s, ((x - px) * dy - (y - py) * dx) / L, i)
            i += 1
        return best

    def step(self, h, t, dt, out):
        o = self.owner
        p = self.path
        remaining = p.length - self.s
        v_t = self.speed * h.speed_scale * (o.speed_mod if o is not None else 1.0)
        v_t = min(v_t, math.sqrt(max(0.0, 2.0 * 0.9 * remaining)))
        if self.v < v_t:
            self.v = min(v_t, self.v + 1.0 * dt)
        else:
            self.v = max(v_t, self.v - 2.5 * dt)
        ds = self.v * dt
        self.s += ds
        h.phase += ds / self.gait.stride
        x, y, _ = p.point(self.s)
        i = p._seg
        self.seg = i
        seg_len = p.cum[i + 1] - p.cum[i]
        r = (self.s - p.cum[i]) / seg_len if seg_len > 1e-9 else 0.0
        h.ground_z = self.z[i] + (self.z[i + 1] - self.z[i]) * clamp(r, 0.0, 1.0)
        hd = p.heading(self.s)
        target = o.side_off if o is not None else 0.0
        if target or self.extra:
            lo, hi = self.side_range()
            target = clamp(target, lo, hi)
            if remaining < 1.5:
                target = target * remaining / 1.5
            self.extra += clamp(target - self.extra, -0.7 * dt, 0.7 * dt)
            if abs(self.extra) > 1e-4:
                x += self.extra * math.sin(hd)
                y -= self.extra * math.cos(hd)
        h.x, h.y = x, y
        h.yaw = lerp_angle(h.yaw, hd, min(1.0, 8.0 * dt))
        self.gait.sample(h.phase, out)
        w = smoothstep(self.v / max(0.15, 0.5 * self.speed))
        if w < 1.0:
            rest = h.rest
            for j in range(H.POSE_LEN):
                out[j] = rest[j] + (out[j] - rest[j]) * w
        return remaining <= 0.01


class PTurn(H._Action):
    blend = 0.3
    prop_follow = True

    def __init__(self, heading, gait='senior', rate=1.6, activity=None):
        self.heading = heading
        self.rate = rate
        self.gait = GAITS[gait] if isinstance(gait, str) else gait
        self.activity = activity

    def step(self, h, t, dt, out):
        d = wrap(self.heading - h.yaw)
        stepd = clamp(d, -self.rate * dt, self.rate * dt)
        h.yaw += stepd
        h.phase += abs(stepd) * 0.25 / self.gait.stride
        self.gait.sample(h.phase, out)
        rest = h.rest
        for j in range(H.POSE_LEN):
            out[j] = rest[j] + (out[j] - rest[j]) * 0.6
        return abs(d) < 0.03


class Jump(H._Action):
    blend = 0.0
    prop_follow = True

    def __init__(self, x, y, z, yaw=None, activity=None):
        self.to = (x, y, z, yaw)
        self.activity = activity

    def begin(self, h, t):
        x, y, z, yaw = self.to
        h.x, h.y, h.ground_z = x, y, z
        if yaw is not None:
            h.yaw = yaw

    def step(self, h, t, dt, out):
        out[:] = h.pose
        return True


class PoseMove(H._Action):
    """keys: [(pose, seconds, (x, y) or None, yaw or None)] from the current pose and position."""
    blend = 0.0

    def __init__(self, keys, clamp_floor=False, activity=None):
        self.keys = keys
        self.clamp = clamp_floor
        self.activity = activity

    def begin(self, h, t):
        self.t0 = t
        self.start = (list(h.pose), (h.x, h.y), h.yaw)

    def step(self, h, t, dt, out):
        el = t - self.t0
        prev_pose, prev_xy, prev_yaw = self.start
        acc = 0.0
        for pose, dur, xy, yaw in self.keys:
            xy = xy if xy is not None else prev_xy
            yaw = yaw if yaw is not None else prev_yaw
            if el < acc + dur:
                s = smoothstep((el - acc) / dur)
                for j in range(H.POSE_LEN):
                    out[j] = prev_pose[j] + (pose[j] - prev_pose[j]) * s
                h.x = lerp(prev_xy[0], xy[0], s)
                h.y = lerp(prev_xy[1], xy[1], s)
                h.yaw = lerp_angle(prev_yaw, yaw, s)
                return False
            prev_pose, prev_xy, prev_yaw, acc = pose, xy, yaw, acc + dur
        out[:] = prev_pose
        h.x, h.y, h.yaw = prev_xy[0], prev_xy[1], prev_yaw
        return True


class Hold(H._Action):
    """Hold `pose` (breathing, small head motion).  motion: 'work' | 'exercise' | 'wave_small' | None."""

    def __init__(self, pose, duration=None, motion=None, clamp_floor=False, blend=0.6, activity=None, slow=True):
        self.pose = pose
        self.duration = duration
        self.open_ended = duration is None
        self.motion = motion
        self.clamp = clamp_floor
        self.blend = blend
        self.activity = activity
        self.slow = slow and motion is None

    def begin(self, h, t):
        self.t0 = t

    def step(self, h, t, dt, out):
        out[:] = self.pose
        r = h.rnd
        out[H.DZ] += 0.003 * math.sin(2 * math.pi * 0.25 * t + r[0])
        out[H.HEAD] += 0.05 * math.sin(2 * math.pi * 0.07 * t + r[5])
        m = self.motion
        if m == 'work':
            w = 2 * math.pi * 1.6 * t
            out[H.R_FOREARM] += 0.16 * math.sin(w)
            out[H.L_FOREARM] += 0.06 * math.sin(0.5 * w + 1.0)
        elif m == 'exercise':
            ph = (t - self.t0) * 0.22 + r[1]
            s = 0.5 - 0.5 * math.cos(2 * math.pi * ph)
            out[H.L_ARM] = -2.6 * s
            out[H.R_ARM] = -2.6 * s
            out[H.L_FOREARM] = -0.2 * s
            out[H.R_FOREARM] = -0.2 * s
            k = 0.5 - 0.5 * math.cos(4 * math.pi * ph)
            out[H.L_LEG] = -0.35 * k
            out[H.R_LEG] = -0.35 * k
            out[H.L_KNEE] = 0.7 * k
            out[H.R_KNEE] = 0.7 * k
            out[H.L_FOOT] = -0.35 * k
            out[H.R_FOOT] = -0.35 * k
            out[H.DZ] = -0.06 * k
        elif m == 'nod':
            out[H.HEAD] += 0.12 * math.sin(2 * math.pi * 0.5 * t + r[2])
        return self.duration is not None and t - self.t0 >= self.duration


class FallKeys(H.Keyframes):
    """The fall choreography; a rollator in front is pushed away (forward and aside) by the fall."""
    prop_follow = False

    def begin(self, h, t):
        H.Keyframes.begin(self, h, t)
        pr = h.prop
        self.p0 = pr.last if pr is not None and pr.last is not None else None
        if self.p0 is not None:
            c, s = math.cos(h.yaw), math.sin(h.yaw)
            side = 0.55 if (h.index % 2) else -0.55
            self.p1 = (h.x + 1.25 * c - side * s, h.y + 1.25 * s + side * c, self.p0[3] + (0.7 if side > 0 else -0.7))

    def step(self, h, t, dt, out):
        done = H.Keyframes.step(self, h, t, dt, out)
        pr = h.prop
        if pr is not None and self.p0 is not None:
            k = smoothstep((t - self.t0) / 0.7)
            x = lerp(self.p0[0], self.p1[0], k)
            y = lerp(self.p0[1], self.p1[1], k)
            yaw = lerp_angle(self.p0[3], self.p1[2], k)
            pr.f_trans.setSFVec3f([float(x), float(y), float(self.p0[2])])
            pr.f_rot.setSFRotation([0.0, 0.0, 1.0, float(yaw)])
            pr.last = (x, y, self.p0[2], yaw)
        return done


class ParkProp(H._Action):
    """Push the person's prop (rollator) to (x, y, yaw) over `dur` s while the person stands still,
    e.g. out of the way before sitting down at a table, and back in front before walking off."""
    blend = 0.4
    prop_follow = False

    def __init__(self, x, y, yaw, dur=0.8, activity=None, front=False):
        self.to = (x, y, yaw)
        self.dur = dur
        self.activity = activity
        self.front = front

    def begin(self, h, t):
        self.t0 = t
        pr = h.prop
        if self.front:
            fx = h.x + pr.forward * math.cos(h.yaw) if pr else h.x
            fy = h.y + pr.forward * math.sin(h.yaw) if pr else h.y
            self.to = (fx, fy, h.yaw)
        if pr is None or pr.last is None:
            self.p0 = None
        else:
            self.p0 = (pr.last[0], pr.last[1], pr.last[3])

    def step(self, h, t, dt, out):
        out[:] = h.rest if self.front else H.STAND
        pr = h.prop
        if pr is None or self.p0 is None:
            return True
        s = smoothstep((t - self.t0) / self.dur)
        x = lerp(self.p0[0], self.to[0], s)
        y = lerp(self.p0[1], self.to[1], s)
        yaw = lerp_angle(self.p0[2], self.to[2], s)
        g = h.ground_z() if callable(h.ground_z) else h.ground_z
        pr.f_trans.setSFVec3f([float(x), float(y), float(g + pr.z)])
        pr.f_rot.setSFRotation([0.0, 0.0, 1.0, float(yaw)])
        pr.last = (x, y, g + pr.z, yaw)
        return s >= 1.0


class Hidden(H._Action):
    """Off site: under the ground at (x, y), standing still (the change thresholds stop the writes)."""
    blend = 0.0
    open_ended = True
    slow = True

    def __init__(self, x, y):
        self.at = (x, y)
        self.activity = 'away'

    def begin(self, h, t):
        h.x, h.y = self.at
        h.ground_z = -30.0

    def step(self, h, t, dt, out):
        out[:] = H.STAND
        return False


class HiddenWait(Hidden):
    """Still off site for `duration` s, then the queue goes on (staggered arrivals: one after the other)."""
    open_ended = False

    def __init__(self, x, y, duration):
        Hidden.__init__(self, x, y)
        self.duration = duration

    def begin(self, h, t):
        Hidden.begin(self, h, t)
        self.t0 = t

    def step(self, h, t, dt, out):
        out[:] = H.STAND
        return t - self.t0 >= self.duration


def mark(action, activity):
    action.activity = activity
    return action


def lie_down_bed(bed, side, activity='sleeping'):
    """Actions from standing beside the bed (at bed.approach(side), any heading) to lying in it."""
    edge = bed.edge(side)
    out_yaw = bed.side_yaw(side)
    root = bed.lie_root()
    mid = (0.5 * (edge[0] + root[0]), 0.5 * (edge[1] + root[1]))
    acts = [mark(PTurn(out_yaw, 'senior'), 'going to bed'),
            mark(H.Sit(edge, out_yaw, BED_TOP, duration=1.2), 'going to bed'),
            PoseMove([(RECLINE, 1.6, mid, lerp_angle(out_yaw, bed.yaw, 0.55)),
                      (LIE_BED, 1.8, root, bed.yaw)], activity='going to bed'),
            Hold(LIE_BED, None, activity=activity, blend=0.2)]
    return acts


def get_up_bed(bed, side, rest):
    edge = bed.edge(side)
    out_yaw = bed.side_yaw(side)
    mid = (0.5 * (edge[0] + bed.lie_root()[0]), 0.5 * (edge[1] + bed.lie_root()[1]))
    stand = bed.approach(side, 0.42)
    return [PoseMove([(RECLINE, 1.7, mid, lerp_angle(out_yaw, bed.yaw, 0.45)),
                      (SIT_EDGE, 1.5, edge, out_yaw),
                      (rest, 1.3, stand, out_yaw)], activity='getting up')]
