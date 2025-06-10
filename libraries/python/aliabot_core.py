"""aliabot_core - navigation core of the AliaBot indoor delivery robot (Webots R2025a, Python stdlib only).

Pure-Python layers (testable without Webots):
  PathPlan     polyline of waypoints -> filleted centreline -> right-hand lane offset with tapers -> dense reference
               (x, y, heading, curvature, arc length) + speed profile (v_max, lateral-acceleration, yaw-rate,
               per-waypoint speed zones, deceleration to the goal)
  PathTracker  curvature feed-forward + Samson-type lateral/heading feedback (unicycle), acceleration-limited
               speed, creep + precise stop on the goal, rotate-in-place to a final heading
  LidarSafety  swept-corridor check of lidar points along the planned path (or a plain forward rectangle),
               free distance -> v_safe (latency + braking distance), 'blocked' state with hysteresis + duration
  Hmi          160x96 Display UI and RGB LED ring colours per state
Webots glue:
  AliaBotController  devices, radio JSON protocol, state machine, CPU timing statistics

Conventions: ENU world, z up, yaw 0 = +x, counter-clockwise positive. Lateral error e > 0 = robot left of path.
"""
import bisect
import json
import math
import os
import time

TAU = 2.0 * math.pi
INF = float('inf')

# AliaBot geometry (must match protos/AliaBot.proto)
WHEEL_RADIUS = 0.08
TRACK = 0.42
ROBOT_RADIUS = 0.28
LIDAR_MOUNT_X = 0.215
WHEEL_MAX_SPEED = 14.0  # rad/s, PROTO maxVelocity is 15

NAVY = 0x27347F


def wrap(a):
    """Wrap an angle to [-pi, pi)."""
    return (a + math.pi) % TAU - math.pi


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def ramp(u):
    """Cosine ramp 0..1 -> 0..1 (zero slope at both ends)."""
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    return 0.5 - 0.5 * math.cos(math.pi * u)


def _norm_wp(w):
    """Waypoint as dict: x, y and optional offset (anchor), lane (sticky lane offset), v (speed zone), r (radius)."""
    if isinstance(w, dict):
        d = dict(w)
    else:
        d = {'x': float(w[0]), 'y': float(w[1])}
        if len(w) > 2 and isinstance(w[2], dict):
            d.update(w[2])
    d['x'] = float(d['x'])
    d['y'] = float(d['y'])
    return d


class PathPlan:
    """Dense reference path from a polyline of centreline waypoints.

    waypoints: [[x, y], [x, y, {opts}], ...] or dicts. Options per waypoint:
      offset : lane-offset anchor at this waypoint (e.g. 0 at doors); default None (free) except endpoints = 0
      lane   : right-hand lane offset for the segments starting here (sticky); default = lane_offset
      v      : speed limit [m/s] within v_zone metres of this waypoint (doors, lifts)
      r      : corner (fillet) radius at this waypoint; default = corner_radius
    Corners are filleted with r, limited so each fillet uses at most half of the adjacent segments.
    Offset changes are cosine tapers of length `taper` placed on the straight parts (outside fillets); next to an
    anchored waypoint the anchor value is held for `settle` metres (straight, centred approach to doors / goals).
    Segments shorter than 2*(taper+settle)+min_lane between two anchored waypoints get no lane excursion.
    """

    def __init__(self, waypoints, lane_offset=0.45, corner_radius=1.5, v_max=1.0, a_lat=0.5, a_dec=0.4,
                 w_max=0.9, ds=0.05, taper=2.5, offset_endpoints=True, v_zone=1.0, final_heading=None,
                 min_lane=1.0, settle=0.8):
        wps = []
        for w in waypoints:
            w = _norm_wp(w)
            if wps and math.hypot(w['x'] - wps[-1]['x'], w['y'] - wps[-1]['y']) < 1e-6:
                continue
            wps.append(w)
        if len(wps) < 2:
            raise ValueError('a path needs at least 2 distinct waypoints')
        self.waypoints = wps
        self.final_heading = final_heading
        self.warnings = []
        n = len(wps)
        P = [(w['x'], w['y']) for w in wps]
        L = [math.hypot(P[k + 1][0] - P[k][0], P[k + 1][1] - P[k][1]) for k in range(n - 1)]
        U = [((P[k + 1][0] - P[k][0]) / L[k], (P[k + 1][1] - P[k][1]) / L[k]) for k in range(n - 1)]
        lanes, cur = [], lane_offset
        for k in range(n - 1):
            if wps[k].get('lane') is not None:
                cur = float(wps[k]['lane'])
            lanes.append(cur)
        anchors = [None if w.get('offset') is None else float(w['offset']) for w in wps]
        if offset_endpoints:
            anchors[0] = 0.0 if anchors[0] is None else anchors[0]
            anchors[-1] = 0.0 if anchors[-1] is None else anchors[-1]
        # ---- fillets
        fil = [None] * n
        for i in range(1, n - 1):
            ux, uy = U[i - 1]
            vx, vy = U[i]
            phi = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
            if abs(phi) < 1e-3:
                continue
            r = float(wps[i].get('r', corner_radius))
            tan_half = math.tan(abs(phi) / 2.0)
            t = r * tan_half
            t_max = 0.5 * min(L[i - 1], L[i])
            if t > t_max:
                t = t_max
                r = t / tan_half
            fil[i] = (t, r, phi)
        # ---- sample the filleted centreline
        cx, cy, cth, ck, zone = [], [], [], [], []
        wp_int = [None] * n  # (s_start, s_end) of each waypoint (fillet extent for corners)

        def push(x, y, th, k, z):
            cx.append(x)
            cy.append(y)
            cth.append(th)
            ck.append(k)
            zone.append(z)

        sc = [0.0]

        def add_line(ax, ay, bx, by, th, k_seg):
            ln = math.hypot(bx - ax, by - ay)
            if ln < 1e-9:
                return
            m = max(1, int(math.ceil(ln / ds)))
            for j in range(1 if cx else 0, m + 1):
                u = j / m
                push(ax + u * (bx - ax), ay + u * (by - ay), th, 0.0, ('line', k_seg))

        def add_arc(ax, ay, th0, r, phi, i_wp):
            sgn = 1.0 if phi > 0 else -1.0
            ccx = ax - sgn * r * math.sin(th0)
            ccy = ay + sgn * r * math.cos(th0)
            ln = r * abs(phi)
            m = max(2, int(math.ceil(ln / ds)))
            for j in range(1, m + 1):
                th = th0 + phi * j / m
                push(ccx + sgn * r * math.sin(th), ccy - sgn * r * math.cos(th), th, sgn / r, ('arc', i_wp))
            return cx[-1], cy[-1]

        curx, cury = P[0]
        push(curx, cury, math.atan2(U[0][1], U[0][0]), 0.0, ('line', 0))
        for i in range(1, n):
            k = i - 1
            th = math.atan2(U[k][1], U[k][0])
            if i < n - 1 and fil[i] is not None:
                t, r, phi = fil[i]
                ex, ey = P[i][0] - t * U[k][0], P[i][1] - t * U[k][1]
                add_line(curx, cury, ex, ey, th, k)
                curx, cury = add_arc(ex, ey, th, r, phi, i)
            else:
                add_line(curx, cury, P[i][0], P[i][1], th, k)
                curx, cury = P[i]
        # centreline arc length
        for j in range(1, len(cx)):
            sc.append(sc[-1] + math.hypot(cx[j] - cx[j - 1], cy[j] - cy[j - 1]))
        # waypoint intervals on the centreline
        first = {}
        last = {}
        for j, z in enumerate(zone):
            if z[0] == 'arc':
                first.setdefault(z[1], j)
                last[z[1]] = j
        wp_int[0] = (0.0, 0.0)
        wp_int[-1] = (sc[-1], sc[-1])
        # straight-part extents per segment
        seg_first, seg_last = {}, {}
        for j, z in enumerate(zone):
            if z[0] == 'line':
                seg_first.setdefault(z[1], j)
                seg_last[z[1]] = j
        for i in range(1, n - 1):
            if i in first:
                wp_int[i] = (sc[max(0, first[i] - 1)], sc[last[i]])
            else:
                # collinear waypoint: position = end of segment i-1
                jj = seg_last.get(i - 1, 0)
                wp_int[i] = (sc[jj], sc[jj])
        # ---- lane offset per sample (arc-length based, tapers may span several polyline segments)
        m_c = len(cx)
        base = [0.0] * m_c
        for j, z in enumerate(zone):
            if z[0] == 'line':
                base[j] = lanes[z[1]]
            else:  # fillet of waypoint i: blend lanes[i-1] -> lanes[i] across the arc
                i = z[1]
                a0, a1 = wp_int[i]
                u = (sc[j] - a0) / (a1 - a0) if a1 > a0 else 1.0
                base[j] = lanes[i - 1] + (lanes[i] - lanes[i - 1]) * ramp(u)
        for k in range(n - 1):
            # short segment between two anchored waypoints (e.g. corridor point -> door): no lane excursion
            if anchors[k] is not None and anchors[k + 1] is not None:
                e0, b1 = wp_int[k][1], wp_int[k + 1][0]
                if b1 - e0 < 2.0 * (taper + settle) + min_lane:
                    for j, z in enumerate(zone):
                        if z == ('line', k):
                            u = (sc[j] - e0) / (b1 - e0) if b1 > e0 else 1.0
                            base[j] = anchors[k] + (anchors[k + 1] - anchors[k]) * ramp(u)
        # anchors pull the offset to their value: weight 1 on the anchor (whole fillet for corners) and within
        # 'settle' metres of it, cosine fade to 0 over the following 'taper' metres
        anchor_iv = [(wp_int[i][0], wp_int[i][1], anchors[i]) for i in range(n) if anchors[i] is not None]
        d = [0.0] * m_c
        for j in range(m_c):
            s = sc[j]
            w_best, a_best = 0.0, 0.0
            for a0, a1, val in anchor_iv:
                dist = a0 - s if s < a0 else (s - a1 if s > a1 else 0.0)
                if dist <= settle:
                    w = 1.0
                elif dist < settle + taper:
                    w = ramp(1.0 - (dist - settle) / taper)
                else:
                    continue
                if w > w_best:
                    w_best, a_best = w, val
            d[j] = base[j] * (1.0 - w_best) + a_best * w_best
        # inner-turn guard: offset must stay below the fillet radius on the inside of a turn
        for j in range(len(cx)):
            if 1.0 + ck[j] * d[j] < 0.25:
                dj = math.copysign(0.75 / abs(ck[j]), d[j])
                self.warnings.append('offset %.2f clipped to %.2f at s=%.1f (corner radius too small)' % (d[j], dj, sc[j]))
                d[j] = dj
        # ---- offset path
        xs = [cx[j] + d[j] * math.sin(cth[j]) for j in range(len(cx))]
        ys = [cy[j] - d[j] * math.cos(cth[j]) for j in range(len(cx))]
        m = len(xs)
        s = [0.0] * m
        for j in range(1, m):
            s[j] = s[j - 1] + math.hypot(xs[j] - xs[j - 1], ys[j] - ys[j - 1])
        th = [0.0] * m
        for j in range(m):
            a = max(0, j - 1)
            b = min(m - 1, j + 1)
            th[j] = math.atan2(ys[b] - ys[a], xs[b] - xs[a]) if b > a else cth[j]
        kap = [0.0] * m
        for j in range(1, m - 1):
            dsj = s[j + 1] - s[j - 1]
            kap[j] = wrap(th[j + 1] - th[j - 1]) / dsj if dsj > 1e-9 else 0.0
        # light smoothing of the numeric curvature (+-3 samples)
        ks = [0.0] * m
        for j in range(m):
            a = max(0, j - 3)
            b = min(m, j + 4)
            ks[j] = sum(kap[a:b]) / (b - a)
        self.xs, self.ys, self.th, self.kappa, self.s, self.offset = xs, ys, th, ks, s, d
        self.length = s[-1]
        self.lanes, self.anchors = lanes, anchors
        # ---- speed profile
        vl = [v_max] * m
        for j in range(m):
            k = abs(ks[j])
            if k > 1e-6:
                vl[j] = min(vl[j], math.sqrt(a_lat / k), w_max / k)
        for i, w in enumerate(wps):
            if w.get('v') is not None:
                vz = float(w['v'])
                px, py = P[i]
                for j in range(m):
                    if (cx[j] - px) ** 2 + (cy[j] - py) ** 2 <= v_zone * v_zone:
                        vl[j] = min(vl[j], vz)
        vp = vl[:]
        vp[-1] = 0.0
        for j in range(m - 2, -1, -1):
            vp[j] = min(vl[j], math.sqrt(vp[j + 1] ** 2 + 2.0 * a_dec * (s[j + 1] - s[j])))
        self.v_limit = vl
        self.v_profile = vp

    # ---- queries
    def index_at(self, s):
        j = bisect.bisect_right(self.s, s) - 1
        return clamp(j, 0, len(self.s) - 2)

    def point_at(self, s):
        j = self.index_at(s)
        ds = self.s[j + 1] - self.s[j]
        u = clamp((s - self.s[j]) / ds, 0.0, 1.0) if ds > 1e-12 else 0.0
        return (self.xs[j] + u * (self.xs[j + 1] - self.xs[j]), self.ys[j] + u * (self.ys[j + 1] - self.ys[j]))

    def project(self, x, y, j_lo=0, j_hi=None):
        """Closest point on the path within sample window [j_lo, j_hi]: (j, u, s, e_signed, theta_ref, dist)."""
        xs, ys = self.xs, self.ys
        if j_hi is None:
            j_hi = len(xs) - 2
        j_lo = max(0, j_lo)
        j_hi = min(len(xs) - 2, j_hi)
        best = INF
        bj, bu = j_lo, 0.0
        for j in range(j_lo, j_hi + 1):
            ax = xs[j]
            ay = ys[j]
            dx = xs[j + 1] - ax
            dy = ys[j + 1] - ay
            l2 = dx * dx + dy * dy
            if l2 < 1e-18:
                continue
            u = ((x - ax) * dx + (y - ay) * dy) / l2
            if u < 0.0:
                u = 0.0
            elif u > 1.0:
                u = 1.0
            ex = ax + u * dx - x
            ey = ay + u * dy - y
            d2 = ex * ex + ey * ey
            if d2 < best:
                best, bj, bu = d2, j, u
        j, u = bj, bu
        ax, ay = xs[j], ys[j]
        dx, dy = xs[j + 1] - ax, ys[j + 1] - ay
        ln = math.hypot(dx, dy) or 1e-9
        e = (dx * (y - ay) - dy * (x - ax)) / ln
        th = self.th[j] + u * wrap(self.th[j + 1] - self.th[j])
        s = self.s[j] + u * (self.s[j + 1] - self.s[j])
        return j, u, s, e, th, math.sqrt(best)

    def lateral_error(self, x, y):
        """Unwindowed signed lateral error to the whole path (for ground-truth evaluation)."""
        _, _, s, e, _, _ = self.project(x, y)
        return s, e


class PathTracker:
    """Unicycle path follower: v from the speed profile (acceleration-limited), omega from
    omega = v*k*cos(te)/(1-k*e) - k1*v*e*sinc(te) - k2*|v|*te  (Samson), k = curvature fed forward."""

    def __init__(self, plan, v_max=1.0, k1=1.2, k2=1.8, a_acc=0.5, a_dec=0.5, a_emg=1.5, w_max=0.9,
                 alpha_max=3.0, v_creep=0.04, stop_tol=0.0015, heading_tol=math.radians(0.25),
                 w_rot_max=0.6, w_rot_min=0.03, k_rot=1.5, tau_ff=0.15, align_tol=0.35,
                 dock_dist=0.4, k_dock=2.0):
        self.plan = plan
        self.v_max = v_max
        self.k1, self.k2 = k1, k2
        self.a_acc, self.a_dec, self.a_emg = a_acc, a_dec, a_emg
        self.w_max, self.alpha_max = w_max, alpha_max
        self.v_creep, self.stop_tol, self.heading_tol = v_creep, stop_tol, heading_tol
        self.w_rot_max, self.w_rot_min, self.k_rot = w_rot_max, w_rot_min, k_rot
        self.tau_ff = tau_ff
        self.align_tol = align_tol
        self.dock_dist, self.k_dock = dock_dist, k_dock
        self.j = 0
        self.v = 0.0
        self.w = 0.0
        self.phase = 'START'
        self.s = 0.0
        self.e = 0.0
        self.te = 0.0
        self.v_ref = 0.0
        n = len(plan.xs)
        self.end_x, self.end_y = plan.xs[-1], plan.ys[-1]
        th_end = math.atan2(plan.ys[-1] - plan.ys[n - 2], plan.xs[-1] - plan.xs[n - 2])
        self.end_tx, self.end_ty = math.cos(th_end), math.sin(th_end)
        self.d_goal = plan.length

    def _rate(self, target, dt, emergency=False):
        dv = target - self.v
        if dv > 0:
            dv = min(dv, self.a_acc * dt)
        else:
            dv = max(dv, -(self.a_emg if emergency else self.a_dec) * dt)
        self.v += dv

    def _rot(self, err):
        w = clamp(self.k_rot * err, -self.w_rot_max, self.w_rot_max)
        if abs(w) < self.w_rot_min:
            w = math.copysign(self.w_rot_min, err)
        return w

    def update(self, x, y, yaw, dt, v_safe=INF):
        plan = self.plan
        if self.phase == 'START':
            j, u, s, e, th, dist = plan.project(x, y, 0, min(len(plan.xs) - 2, 200))
            self.j = j
            self.phase = 'ALIGN' if abs(wrap(yaw - th)) > self.align_tol else 'TRACK'
        j, u, s, e, th, dist = plan.project(x, y, self.j - 10, self.j + 80)
        self.j, self.s, self.e = j, s, e
        te = wrap(yaw - th)
        self.te = te
        self.d_goal = (self.end_x - x) * self.end_tx + (self.end_y - y) * self.end_ty
        if self.phase == 'ALIGN':
            self.v = 0.0
            if abs(te) < 0.05:
                self.phase = 'TRACK'
            else:
                self.w = self._rot(-te)
                return 0.0, self.w
        if self.phase == 'TRACK':
            vp = plan.v_profile[j] + u * (plan.v_profile[j + 1] - plan.v_profile[j])
            near_goal = (plan.length - s) < 0.6
            if near_goal:
                vp = max(vp, self.v_creep)
            self.v_ref = min(vp, self.v_max)
            target = min(self.v_ref, v_safe)
            gx, gy = self.end_x - x, self.end_y - y
            dist_goal = math.hypot(gx, gy)
            docking = (plan.length - s) < self.dock_dist
            passed = gx * math.cos(yaw) + gy * math.sin(yaw) <= 0.0
            if near_goal and (dist_goal <= self.stop_tol or (docking and dist_goal < 0.05 and passed)
                              or self.d_goal <= -0.02):
                self.v = 0.0
                self.w = 0.0
                self.phase = 'ROTATE' if plan.final_heading is not None else 'DONE'
                return 0.0, 0.0
            if near_goal and self.v < self.v_creep and target >= self.v_creep:
                self.v = min(self.v_creep, target)  # no slow ramp-up from rest for the creep phase
            self._rate(target, dt, emergency=v_safe < self.v)
            v = self.v
            if docking:
                # final approach: steer at the goal point itself (removes the residual lateral error),
                # steering frozen in the last 3 cm; the final heading is set by the ROTATE phase
                w = clamp(self.k_dock * wrap(math.atan2(gy, gx) - yaw), -0.4, 0.4) if dist_goal > 0.03 else 0.0
                dw = clamp(w - self.w, -self.alpha_max * dt, self.alpha_max * dt)
                self.w += dw
                return self.v, self.w
            # curvature feed-forward, evaluated slightly ahead to compensate actuator lag
            jf = plan.index_at(s + max(0.0, v) * self.tau_ff)
            k = plan.kappa[jf]
            den = 1.0 - k * e
            if den < 0.2:
                den = 0.2
            sinc = math.sin(te) / te if abs(te) > 1e-6 else 1.0
            w = v * k * math.cos(te) / den - self.k1 * v * e * sinc - self.k2 * abs(v) * te
            w = clamp(w, -self.w_max, self.w_max)
            dw = clamp(w - self.w, -self.alpha_max * dt, self.alpha_max * dt)
            self.w += dw
            return self.v, self.w
        if self.phase == 'ROTATE':
            self.v = 0.0
            err = wrap(plan.final_heading - yaw)
            if abs(err) < self.heading_tol:
                self.phase = 'DONE'
                self.w = 0.0
                return 0.0, 0.0
            self.w = self._rot(err)
            return 0.0, self.w
        self.v = 0.0
        self.w = 0.0
        return 0.0, 0.0

    def ahead_world(self, x, y, length, step=0.1):
        """Planned path ahead of the robot (world frame): [(x, y, s_rel)], starts at the robot position."""
        plan = self.plan
        out = [(x, y, 0.0)]
        s0 = self.s
        s_end = min(plan.length, s0 + length)
        s = s0 + 0.25
        while s < s_end:
            px, py = plan.point_at(s)
            out.append((px, py, s - s0))
            s += step
        px, py = plan.point_at(s_end)
        if s_end - s0 > 0.05:
            out.append((px, py, s_end - s0))
        return out


def wheel_speeds(v, w, r=WHEEL_RADIUS, b=TRACK, w_lim=WHEEL_MAX_SPEED):
    """Differential drive inverse kinematics with curvature-preserving saturation -> (left, right) rad/s."""
    wl = (v - w * b / 2.0) / r
    wr = (v + w * b / 2.0) / r
    m = max(abs(wl), abs(wr))
    if m > w_lim:
        wl *= w_lim / m
        wr *= w_lim / m
    return wl, wr


class LidarSafety:
    """Forward collision check on a single-layer lidar.

    mode 'path': points are tested against the corridor swept by the robot disk (radius + margin) along the
                 planned path ahead (handles curves and doorways; side walls in lane never intersect it).
    mode 'rect': plain forward rectangle |y| < half_width, x > 0 (length = check length).
    free distance d_free = travel of the robot centre until the inflated disk touches the first point.
    Robustness: rays on the internal camera seams (+-45 deg, +-135 deg) are kept only when a neighbour agrees
    (Webots renders wide lidars with several cameras and the seam rays can return phantom short ranges);
    the obstacle position along the path is min-held for `hold` s (walking legs flicker in a 2D scan) and
    its approach speed v_obs (person walking towards the robot) is estimated over `track_window` s.
    v_safe: largest v with v*t_lat + v^2/(2a) + v_obs*(t_lat + v/a) <= d_free - d_stop.
    """

    def __init__(self, fov, n, max_range, min_range, mount_x=LIDAR_MOUNT_X, mount_y=0.0, angle0=None, dangle=None,
                 robot_radius=ROBOT_RADIUS, margin=0.08, d_stop=0.30, a_brake=0.5, t_lat=0.3, extra=1.0,
                 mode='path', release_margin=0.25, release_time=1.0, hold=0.35, track_window=1.0,
                 v_obs_max=1.5, seam_tol=0.15, v_obs_min=0.5):
        self.n = n
        self.fov = fov
        # ray i at angle fov/2 - (i + 0.5) * fov/n (index 0 = leftmost), verified against the point cloud
        if angle0 is None:
            angle0 = fov / 2.0
        if dangle is None:
            dangle = fov / n
        self.angles = [angle0 - (i + 0.5) * dangle if n > 1 else 0.0 for i in range(n)]
        self.cos = [math.cos(a) for a in self.angles]
        self.sin = [math.sin(a) for a in self.angles]
        seams = [a * math.pi / 4.0 for a in (-3, -1, 1, 3)]
        self.seam_rays = set(i for i, a in enumerate(self.angles)
                             if any(abs(a - sa) <= 0.75 * dangle for sa in seams) and 0 < i < n - 1)
        self.seam_tol = seam_tol
        self.hold = hold
        self.track_window = track_window
        self.v_obs_max = v_obs_max
        self.hist = []      # [(t, p_obs)] closest obstacle position along the path (robot-centre travel coordinate)
        self.vel_hist = []  # [(t, c_obs)] obstacle centre along the path, for the approach speed
        self.v_obs = 0.0
        self.v_obs_min = v_obs_min
        self.obs_center = None
        self.n_seam_rejected = 0
        self.max_range = max_range
        self.min_range = min_range
        self.mx, self.my = mount_x, mount_y
        self.R = robot_radius
        self.hw = robot_radius + margin
        self.d_stop = d_stop
        self.a_brake = a_brake
        self.t_lat = t_lat
        self.extra = extra
        self.mode = mode
        self.release_margin = release_margin
        self.release_time = release_time
        self.blocked = False
        self.blocked_since = None
        self.clear_since = None
        self.d_free = INF
        self.n_points = 0
        self.n_tested = 0
        self.closest = None
        self.pt_index = []

    def v_obs_eff(self):
        """Approach speed used for braking: measured, but never below v_obs_min (unknown obstacles may walk
        towards the robot; a 2D scan of a walking person mostly shows the planted, static leg)."""
        return max(self.v_obs, self.v_obs_min)

    def check_length(self, v):
        """How far ahead (centre travel) the corridor is checked at speed v."""
        vo = self.v_obs_eff()
        return (self.d_stop + v * self.t_lat + v * v / (2.0 * self.a_brake) + vo * (self.t_lat + v / self.a_brake)
                + self.extra + self.R)

    def points(self, ranges):
        """Valid lidar returns as robot-frame points."""
        pts = []
        rmax = self.max_range * 0.999
        rmin = self.min_range
        cs, sn, mx, my = self.cos, self.sin, self.mx, self.my
        idx = []
        seams = self.seam_rays
        tol = self.seam_tol
        for i, r in enumerate(ranges):
            if rmin <= r <= rmax:
                if i in seams and abs(r - ranges[i - 1]) > tol and abs(r - ranges[i + 1]) > tol:
                    self.n_seam_rejected += 1
                    continue
                pts.append((mx + r * cs[i], my + r * sn[i]))
                idx.append(i)
        self.n_points = len(pts)
        self.pt_index = idx
        return pts

    def track(self, t, s_scan, d_free_scan):
        """Record a scan: closest obstacle position along the path (min-held for `hold` s against leg flicker)
        and the object's centre (both legs of a walking person) whose slope over `track_window` s gives the
        approach speed v_obs. A single 2D leg is static during stance, so the closest point alone moves in
        steps; the centre of all nearby hits moves smoothly."""
        self.hist = [h for h in self.hist if t - h[0] <= self.hold]
        self.vel_hist = [h for h in self.vel_hist if t - h[0] <= self.track_window]
        if d_free_scan == INF:
            if not self.hist:
                self.v_obs = 0.0
            return
        self.hist.append((t, s_scan + d_free_scan))
        c = s_scan + (self.obs_center if self.obs_center is not None else d_free_scan)
        if self.vel_hist and abs(c - self.vel_hist[-1][1]) > 1.0:
            self.vel_hist = []  # a different object became the closest one
        self.vel_hist.append((t, c))
        h = self.vel_hist
        if len(h) >= 6 and h[-1][0] - h[0][0] >= 0.6:
            n = len(h)
            mt = sum(e[0] for e in h) / n
            mp = sum(e[1] for e in h) / n
            stt = sum((e[0] - mt) ** 2 for e in h)
            slope = sum((e[0] - mt) * (e[1] - mp) for e in h) / stt if stt > 1e-9 else 0.0
            self.v_obs = clamp(-slope, 0.0, self.v_obs_max)
        elif not self.hist:
            self.v_obs = 0.0

    def effective(self, t, s_now):
        """Min-held free distance (odometry-corrected to the current path position s_now)."""
        best = INF
        for th, p in self.hist:
            if t - th <= self.hold + 1e-9:
                best = min(best, p - s_now)
        return best

    def free_distance(self, pts, path_rf, s_limit=INF):
        """pts: robot-frame points. path_rf: [(x, y, s_rel)] in robot frame starting near (0, 0)."""
        hw = self.hw
        hw2 = hw * hw
        if len(path_rf) < 2:
            return INF
        segs = []
        minx = miny = INF
        maxx = maxy = -INF
        for k in range(len(path_rf) - 1):
            ax, ay, sa = path_rf[k]
            bx, by, sb = path_rf[k + 1]
            dx, dy = bx - ax, by - ay
            l2 = dx * dx + dy * dy
            if l2 < 1e-12:
                continue
            segs.append((ax, ay, dx, dy, l2, sa, sb - sa))
            minx = min(minx, ax, bx)
            maxx = max(maxx, ax, bx)
            miny = min(miny, ay, by)
            maxy = max(maxy, ay, by)
        minx -= hw
        maxx += hw
        miny -= hw
        maxy += hw
        best = INF
        tested = 0
        closest = None
        hits = []
        for k_pt, (px, py) in enumerate(pts):
            if px < minx or px > maxx or py < miny or py > maxy:
                continue
            tested += 1
            p_best = INF
            p_sp = 0.0
            for ax, ay, dx, dy, l2, sa, ls in segs:
                u = ((px - ax) * dx + (py - ay) * dy) / l2
                if u < 0.0:
                    u = 0.0
                elif u > 1.0:
                    u = 1.0
                ex = ax + u * dx - px
                ey = ay + u * dy - py
                d2 = ex * ex + ey * ey
                if d2 < hw2:
                    sp = sa + u * ls
                    if sp > s_limit:
                        continue
                    sh = sp - math.sqrt(hw2 - d2)
                    if sh < p_best:
                        p_best = sh
                        p_sp = sp
            if p_best < INF:
                hits.append((p_best, p_sp))
                if p_best < best:
                    best = p_best
                    closest = (px, py, k_pt)
        self.n_tested = tested
        self.closest = closest
        # centre of the closest object (all hits within 0.8 m behind the closest one, e.g. both legs of a person)
        if hits:
            cl = [sp for sh, sp in hits if sh < best + 0.8]
            self.obs_center = sum(cl) / len(cl)
        else:
            self.obs_center = None
        return best

    def margin_left(self, d_free, v_obs=0.0):
        """Free distance left after the stop buffer and the obstacle's own motion during the latency."""
        return d_free - self.d_stop - v_obs * self.t_lat

    def v_safe(self, d_free, v_obs=0.0):
        x = self.margin_left(d_free, v_obs)
        if x <= 0.0:
            return 0.0
        a = self.a_brake
        b = self.t_lat + v_obs / a
        return a * (-b + math.sqrt(b * b + 2.0 * x / a))

    def update_state(self, now, d_free, v_obs=0.0):
        """Blocked when the free distance is used up; released after release_time of clear readings."""
        self.d_free = d_free
        x = self.margin_left(d_free, v_obs)
        if not self.blocked:
            if x < 0.03:
                self.blocked = True
                self.blocked_since = now
                self.clear_since = None
        else:
            if x > self.release_margin:
                if self.clear_since is None:
                    self.clear_since = now
                elif now - self.clear_since >= self.release_time:
                    self.blocked = False
                    self.blocked_since = None
                    self.clear_since = None
            else:
                self.clear_since = None
        return self.blocked

    def blocked_for(self, now):
        return (now - self.blocked_since) if self.blocked and self.blocked_since is not None else 0.0


class Hmi:
    """Front screen (Display 160x96) + RGB LED ring."""
    LED = {'IDLE': 0x2050FF, 'ALIGN': 0x00D060, 'DRIVING': 0x00D060, 'SLOWING': 0xFFA000,
           'BLOCKED': 0xFF1500, 'DOCKING': 0x00B8FF, 'ARRIVED': 0xFFFFFF, 'STOPPED': 0xFFA000, 'ERROR': 0xFF00C0}
    LABEL = {'IDLE': 'Bereit', 'ALIGN': 'Starte', 'DRIVING': 'Unterwegs', 'SLOWING': 'Vorsicht',
             'BLOCKED': 'Bitte Weg frei', 'DOCKING': 'Ankunft', 'ARRIVED': 'Angekommen', 'STOPPED': 'Angehalten',
             'ERROR': 'Stoerung'}
    BLINK = {'BLOCKED': 2.0, 'ERROR': 4.0}

    def __init__(self, display, led, name):
        self.d = display
        self.led = led
        self.name = name
        self.w = display.getWidth() if display else 160
        self.h = display.getHeight() if display else 96
        self.key = None
        self.led_val = None
        self.last_progress_draw = -1.0
        self.header = None          # image of the fixed top of the screen (see _make_header)

    def set_led(self, now, state):
        c = self.LED.get(state, 0x2050FF)
        hz = self.BLINK.get(state)
        if hz and int(now * hz * 2) % 2 == 1:
            c = 0x200000
        if c != self.led_val and self.led:
            self.led.set(c)
            self.led_val = c

    def draw(self, now, state, dest, progress, remaining, force=False):
        if not self.d:
            return
        key = (state, dest)
        if key == self.key and not force and now - self.last_progress_draw < 1.0:
            return
        d, w, h = self.d, self.w, self.h
        if self.header is None:
            self._make_header()
        if key != self.key or force:
            d.setColor(0x0A1030)
            d.fillRectangle(0, 34, w, 38)
            d.imagePaste(self.header, 0, 0, False)
            d.setColor(0xFFFFFF)
            d.drawText((dest or '-')[:20], 6, 35)
            col = self.LED.get(state, 0x2050FF)
            d.setColor(col)
            d.fillRectangle(6, 56, 8, 12)
            d.setColor(0xFFFFFF)
            d.drawText(self.LABEL.get(state, state), 19, 55)
            self.key = key
        # progress bar + remaining distance
        d.setColor(0x0A1030)
        d.fillRectangle(0, 72, w, h - 72)
        d.setColor(0x2A3466)
        d.fillRectangle(6, 76, w - 12, 6)
        d.setColor(0x34D3FF)
        d.fillRectangle(6, 76, int((w - 12) * clamp(progress, 0.0, 1.0)), 6)
        d.setColor(0x8C96C0)
        d.drawText('%3.0f m' % max(0.0, remaining), w - 48, 83)
        self.last_progress_draw = now

    def _make_header(self):
        """Draw the fixed top of the screen once (logo, robot name, 'Ziel' caption), keep it as an image and
        leave the display on the one font that every later draw uses. Webots R2025a leaks about 0.6 MB in
        webots-bin at every Display.setFont() call (measured: 7 robots redrawing on each state change grew it
        by ~80 MB per simulated second), so fonts are set here only, never per redraw."""
        d, w = self.d, self.w
        d.setColor(0x0A1030)
        d.fillRectangle(0, 0, w, self.h)
        d.setColor(NAVY)
        d.fillRectangle(0, 0, w, 19)
        d.setColor(0xFFFFFF)
        d.setFont('Arial Black', 12, True)
        d.drawText('ALIA', 5, 2)
        d.setFont('Arial', 9, True)
        d.setColor(0xB8C4FF)
        d.drawText(self.name, w - 6 - 6 * len(self.name), 5)
        d.setColor(0x8C96C0)
        d.drawText('Ziel', 6, 23)
        self.header = d.imageCopy(0, 0, w, 34)
        d.setFont('Arial', 12, True)


class TimingStats:
    """Per-step CPU time statistics (bounded memory: exact mean/max, percentiles from the last `keep` samples)."""

    def __init__(self, keep=20000):
        self.samples = []
        self.keep = keep
        self.n = 0
        self.total = 0.0
        self.max = 0.0

    def add(self, dt):
        self.n += 1
        self.total += dt
        if dt > self.max:
            self.max = dt
        self.samples.append(dt)
        if len(self.samples) > 2 * self.keep:
            del self.samples[:self.keep]

    def summary(self):
        v = sorted(self.samples[-self.keep:])
        if not v:
            return {}
        n = len(v)
        return {'n': self.n, 'mean_ms': 1000.0 * self.total / self.n, 'p50_ms': 1000.0 * v[n // 2],
                'p95_ms': 1000.0 * v[min(n - 1, int(0.95 * n))], 'p99_ms': 1000.0 * v[min(n - 1, int(0.99 * n))],
                'max_ms': 1000.0 * self.max}


class AliaBotController:
    """Webots glue. Radio protocol (JSON, UTF-8 bytes) on the PROTO 'channel':
      -> {"to": name|"*", "cmd": "goto", "id": 1, "dest": "Zimmer 214", "path": [[x, y], [x, y, {"offset": 0, "v": 0.4}]],
          "heading": rad|null, "v_max": 1.0, "lane": 0.45, "corner_radius": 1.5, "safety": "path"|"rect"|"off"}
      -> {"to": name, "cmd": "stop"} | {"cmd": "stats"} | {"cmd": "safety", "mode": "rect"}
      <- {"from": name, "type": "status", ...} (status_hz) and {"type": "event", "event": "arrived"|"blocked"|...}
    """

    def __init__(self, robot, args=None):
        args = args or []
        self.robot = robot
        self.step_ms = int(robot.getBasicTimeStep())
        self.dt = self.step_ms / 1000.0
        self.name = robot.getName()
        opt = {}
        for a in args:
            if a.startswith('--'):
                k, _, v = a[2:].partition('=')
                opt[k] = v if v else '1'
        self.opt = opt
        self.use_lidar = opt.get('lidar', '1') != '0'
        self.lidar_period = int(opt.get('lidar-period', '96'))
        self.status_period = float(opt.get('status-period', '0.25'))
        self.verbose = opt.get('verbose', '0') == '1'
        g = robot.getDevice
        self.ml = g('left wheel motor')
        self.mr = g('right wheel motor')
        for m in (self.ml, self.mr):
            m.setPosition(INF)
            m.setVelocity(0.0)
        self.el = g('left wheel sensor')
        self.er = g('right wheel sensor')
        self.el.enable(self.step_ms)
        self.er.enable(self.step_ms)
        self.gps = g('gps')
        self.gps.enable(self.step_ms)
        self.imu = g('inertial unit')
        self.imu.enable(self.step_ms)
        self.lidar = g('lidar')
        self.lidar_idle_off = opt.get('lidar-idle-off', '1') == '1'
        self.lidar_on = False
        self.lidar_enabled_ms = 0
        self.first_scan_done = False
        if self.use_lidar and not self.lidar_idle_off:
            self.lidar.enable(self.lidar_period)
            self.lidar_on = True
        self.emitter = g('emitter')
        self.receiver = g('receiver')
        self.receiver.enable(self.step_ms)
        self.hmi = Hmi(g('screen'), g('status led'), self.name)
        self.safety = LidarSafety(self.lidar.getFov(), self.lidar.getHorizontalResolution(),
                                  self.lidar.getMaxRange(), self.lidar.getMinRange(),
                                  mode=opt.get('safety', 'path'),
                                  v_obs_min=float(opt.get('v-obs-min', '0.5')),
                                  d_stop=float(opt.get('d-stop', '0.30')))
        self.plan = None
        self.tracker = None
        self.mission = None
        self.state = 'IDLE'
        self.dest = opt.get('dest', '')
        self.t_last_status = -1.0
        self.t_last_scan = -1.0
        self.last_scan_k = None
        self.scan_s = 0.0
        self.d_free_scan = INF
        self.prev_enc = None
        self.v_meas = 0.0
        self.w_meas = 0.0
        self.x = self.y = self.yaw = 0.0
        self.stats = TimingStats()
        self.lidar_stats = TimingStats()
        self.events = []
        self.first_limit_logged = False
        self.manual_stop = False
        self.arrived_at = None
        self.pending_dump = None
        self.safety_log = None
        self.scan_log = open(opt['log-scans'], 'w', encoding='utf-8') if opt.get('log-scans') else None
        if opt.get('log-safety'):
            self.safety_log = open(opt['log-safety'], 'w', encoding='utf-8', buffering=1)
            self.safety_log.write('t,x,y,v_cmd,d_free_scan,n_points,n_tested,closest_x,closest_y,extra\n')

    # ---------------------------------------------------------------- radio
    def send(self, msg):
        msg['from'] = self.name
        self.emitter.send(json.dumps(msg).encode('utf-8'))  # bytes: str would be truncated for non-ASCII

    def event(self, name, **kw):
        m = {'type': 'event', 'event': name, 't': round(self.robot.getTime(), 3),
             'mission': self.mission.get('id') if self.mission else None}
        m.update(kw)
        self.send(m)

    def poll_radio(self):
        r = self.receiver
        while r.getQueueLength() > 0:
            try:
                msg = json.loads(r.getBytes().decode('utf-8'))
            except Exception:
                msg = None
            r.nextPacket()
            if not isinstance(msg, dict) or msg.get('from') == self.name:
                continue
            if msg.get('to') not in (self.name, '*'):
                continue
            self.handle(msg)

    def handle(self, msg):
        cmd = msg.get('cmd')
        if cmd == 'goto':
            self.start_mission(msg)
        elif cmd == 'stop':
            self.manual_stop = True
        elif cmd == 'resume':
            self.manual_stop = False
        elif cmd == 'safety':
            self.safety.mode = msg.get('mode', 'path')
        elif cmd == 'stats':
            self.send({'type': 'stats', 'cpu': self.stats.summary(), 'lidar_cpu': self.lidar_stats.summary(),
                       'lidar_enabled': self.use_lidar, 'step_ms': self.step_ms,
                       'process_cpu_s': round(time.process_time(), 3)})
        elif cmd == 'reset_stats':
            self.stats = TimingStats()
            self.lidar_stats = TimingStats()
        elif cmd == 'dump':
            self.dump_scan(msg.get('file'))

    def dump_scan(self, path):
        """Debug: write the current range image + Webots point cloud + pose to a JSON file."""
        if not self.use_lidar or not path:
            return
        if not self.lidar.isPointCloudEnabled():
            self.lidar.enablePointCloud()
            self.pending_dump = (path, self.robot.getTime())  # cloud valid after the next lidar updates
            return
        pc = self.lidar.getPointCloud()
        data = {'t': self.robot.getTime(), 'pose': [self.x, self.y, self.yaw],
                'fov': self.lidar.getFov(), 'n': self.lidar.getHorizontalResolution(),
                'ranges': [r if r != INF else -1 for r in self.lidar.getRangeImage()],
                'cloud': [[p.x, p.y, p.z] for p in pc], 'angles_model': self.safety.angles}
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)   # data/logs/ is not in the repo
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(data, f)
        self.pending_dump = None
        self.lidar.disablePointCloud()

    def start_mission(self, msg):
        p = msg.get('plan', {})
        self.plan = PathPlan(msg['path'], lane_offset=float(msg.get('lane', 0.45)),
                             corner_radius=float(msg.get('corner_radius', 1.5)),
                             v_max=float(msg.get('v_max', 1.0)), final_heading=msg.get('heading'),
                             taper=float(p.get('taper', 2.5)), a_lat=float(p.get('a_lat', 0.5)),
                             a_dec=float(p.get('a_dec', 0.4)), w_max=float(p.get('w_max', 0.9)),
                             v_zone=float(p.get('v_zone', 1.0)),
                             offset_endpoints=bool(p.get('offset_endpoints', True)))
        tp = msg.get('tracker', {})
        self.tracker = PathTracker(self.plan, v_max=float(msg.get('v_max', 1.0)), **tp)
        # safety mode is per mission (falls back to the controllerArgs default, not to the previous mission)
        self.safety.mode = msg.get('safety') or self.opt.get('safety', 'path')
        self.mission = msg
        self.dest = msg.get('dest', '')
        self.first_limit_logged = False
        self.manual_stop = False
        self.arrived_at = None
        self.safety.blocked = False
        self.safety.blocked_since = None
        self.safety.hist = []
        self.safety.vel_hist = []
        self.safety.v_obs = 0.0
        self.last_scan_k = None
        self.set_lidar(True)
        self.event('accepted', length=round(self.plan.length, 3), warnings=self.plan.warnings)

    def start_turn(self, heading=None, msg=None):
        """Mission whose goal is where the robot already stands (no path to plan): replace the running one,
        turn on the spot to `heading` (rad, None = keep the current yaw) and report 'arrived' from the tick,
        as at the end of any mission. The tracker runs in its ROTATE phase on a 5 cm stub plan ending at the
        robot, so the progress reads 100 %."""
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        self.plan = PathPlan([[self.x - 0.05 * c, self.y - 0.05 * s], [self.x, self.y]],
                             final_heading=self.yaw if heading is None else float(heading))
        self.tracker = PathTracker(self.plan)
        self.tracker.phase = 'ROTATE'
        self.tracker.s = self.plan.length
        self.ml.setVelocity(0.0)
        self.mr.setVelocity(0.0)
        self.mission = msg if msg is not None else {}
        self.dest = self.mission.get('dest', '')
        self.manual_stop = False
        self.arrived_at = None
        self.safety.blocked = False
        self.safety.blocked_since = None
        self.safety.clear_since = None
        self.event('accepted', length=0.0, warnings=[])

    def set_lidar(self, on):
        """Lidar power management: rendering a 240 deg lidar costs Webots CPU/GPU even when nobody reads it,
        so it is only enabled during missions (--lidar-idle-off=1, default). Driving waits for the first scan."""
        if not self.use_lidar:
            return
        if on and not self.lidar_on:
            self.lidar.enable(self.lidar_period)
            self.lidar_enabled_ms = int(round(self.robot.getTime() * 1000.0))
            self.first_scan_done = False
            self.last_scan_k = None
            self.lidar_on = True
        elif not on and self.lidar_on and self.lidar_idle_off:
            self.lidar.disable()
            self.lidar_on = False

    # ---------------------------------------------------------------- sensing
    def read_pose(self):
        g = self.gps.getValues()
        self.x, self.y = g[0], g[1]
        self.yaw = self.imu.getRollPitchYaw()[2]
        el, er = self.el.getValue(), self.er.getValue()
        if self.prev_enc is not None:
            dl = (el - self.prev_enc[0]) * WHEEL_RADIUS
            dr = (er - self.prev_enc[1]) * WHEEL_RADIUS
            self.v_meas = 0.5 * (dl + dr) / self.dt
            self.w_meas = (dr - dl) / TRACK / self.dt
        self.prev_enc = (el, er)

    def process_lidar(self, now):
        """New scan every lidar_period: free distance along the path (or rectangle)."""
        if not self.use_lidar or self.safety.mode == 'off':
            self.d_free_scan = INF
            return
        # process exactly on the steps where Webots refreshed the scan: multiples of the sampling period after
        # the (re-)enable time; nothing valid before the first period has elapsed
        dt_ms = int(round(now * 1000.0)) - self.lidar_enabled_ms
        if dt_ms < self.lidar_period:
            return
        k = dt_ms // self.lidar_period
        if k == self.last_scan_k:
            return
        self.last_scan_k = k
        self.first_scan_done = True
        t0 = time.perf_counter()
        self.t_last_scan = now
        ranges = self.lidar.getRangeImage()
        if self.scan_log is not None:
            self.scan_log.write(json.dumps({'t': round(now, 3), 'pose': [round(self.x, 4), round(self.y, 4),
                                            round(self.yaw, 5)], 'r': [round(r, 3) if r != INF else -1 for r in ranges]}) + '\n')
        pts = self.safety.points(ranges)
        v = max(0.0, self.tracker.v if self.tracker else 0.0)
        length = self.safety.check_length(max(v, 0.3))
        c, s = math.cos(self.yaw), math.sin(self.yaw)
        s_limit = INF
        if self.safety.mode == 'rect' or self.tracker is None:
            if self.tracker is not None:
                length = min(length, self.plan.length - self.tracker.s + 0.02)
            path_rf = [(0.0, 0.0, 0.0), (max(0.05, length), 0.0, max(0.05, length))]
        else:
            path_rf = []
            for (px, py, sr) in self.tracker.ahead_world(self.x, self.y, length):
                dx, dy = px - self.x, py - self.y
                path_rf.append((c * dx + s * dy, -s * dx + c * dy, sr))
            s_limit = self.plan.length - self.tracker.s + 0.02
        self.d_free_scan = self.safety.free_distance(pts, path_rf, s_limit)
        self.scan_s = self.tracker.s if self.tracker else 0.0
        self.safety.track(now, self.scan_s, self.d_free_scan)
        self.lidar_stats.add(time.perf_counter() - t0)
        if self.safety_log is not None:
            c = self.safety.closest
            extra = ''
            if c:
                i = self.safety.pt_index[c[2]]
                rpy = self.imu.getRollPitchYaw()
                cw, sw = math.cos(self.yaw), math.sin(self.yaw)
                extra = 'ray=%d;r=%s;roll=%.4f;pitch=%.4f;yaw=%.4f;world=(%.3f %.3f);path_rf=%s' % (
                    i, '/'.join('%.3f' % ranges[k] for k in range(max(0, i - 2), min(len(ranges), i + 3))), rpy[0],
                    rpy[1], self.yaw, self.x + cw * c[0] - sw * c[1], self.y + sw * c[0] + cw * c[1],
                    ' '.join('%.2f/%.2f' % (q[0], q[1]) for q in path_rf[::5]))
            self.safety_log.write('%.3f,%.4f,%.4f,%.3f,%.3f,%d,%d,%s,%s,%s;v_obs=%.2f;seam_rej=%d\n' % (
                now, self.x, self.y, v, min(self.d_free_scan, 99.0), self.safety.n_points, self.safety.n_tested,
                '%.3f' % c[0] if c else '', '%.3f' % c[1] if c else '', extra, self.safety.v_obs,
                self.safety.n_seam_rejected))

    # ---------------------------------------------------------------- main loop
    def tick(self):
        now = self.robot.getTime()
        self.read_pose()
        self.poll_radio()
        if self.pending_dump and now - self.pending_dump[1] > 0.25:
            self.dump_scan(self.pending_dump[0])
        tr = self.tracker
        if tr is not None and tr.phase != 'DONE':
            self.process_lidar(now)
            # min-held obstacle position along the path, odometry-corrected to the current s
            d_free = self.safety.effective(now, tr.s)
            v_obs = self.safety.v_obs_eff()
            blocked = self.safety.update_state(now, d_free, v_obs) if self.use_lidar and self.safety.mode != 'off' else False
            v_safe = 0.0 if (blocked or self.manual_stop) else self.safety.v_safe(d_free, v_obs)
            if self.use_lidar and self.safety.mode != 'off' and not self.first_scan_done:
                v_safe = 0.0  # lidar just (re-)enabled: no valid scan yet (<= one sampling period)
            if tr.phase in ('ROTATE', 'ALIGN'):
                v_safe = INF  # rotating in place is always allowed
            v, w = tr.update(self.x, self.y, self.yaw, self.dt, v_safe)
            wl, wr = wheel_speeds(v, w)
            self.ml.setVelocity(wl)
            self.mr.setVelocity(wr)
            # state machine
            prev = self.state
            if tr.phase == 'DONE':
                self.state = 'ARRIVED'
            elif tr.phase in ('ROTATE',) or (tr.plan.length - tr.s) < 0.6:
                self.state = 'DOCKING'
            elif tr.phase == 'ALIGN':
                self.state = 'ALIGN'
            elif self.manual_stop:
                self.state = 'STOPPED'
            elif blocked:
                self.state = 'BLOCKED'
            elif v_safe < tr.v_ref - 0.05 and (self.first_scan_done or not self.use_lidar):
                self.state = 'SLOWING'
            else:
                self.state = 'DRIVING'
            if self.state != prev:
                if self.state == 'BLOCKED':
                    self.event('blocked', d_free=round(d_free, 3), x=round(self.x, 3), y=round(self.y, 3))
                elif prev == 'BLOCKED':
                    self.event('unblocked', x=round(self.x, 3), y=round(self.y, 3))
            if (not self.first_limit_logged and v_safe < tr.v_ref - 0.05 and tr.phase == 'TRACK'
                    and (self.first_scan_done or not self.use_lidar)):
                self.first_limit_logged = True
                self.event('first_limit', d_free=round(d_free, 3), v=round(tr.v, 3), v_safe=round(v_safe, 3))
            if tr.phase == 'DONE':
                self.ml.setVelocity(0.0)
                self.mr.setVelocity(0.0)
                self.arrived_at = now
                self.set_lidar(False)
                self.event('arrived', x=self.x, y=self.y, yaw=self.yaw, e_lat=tr.e, d_goal=tr.d_goal)
        elif self.state == 'ARRIVED' and self.arrived_at is not None and now - self.arrived_at > 3.0:
            self.state = 'IDLE'
        if tr is not None:
            prog = tr.s / tr.plan.length if tr.plan.length > 0 else 1.0
            rem = tr.plan.length - tr.s
        else:
            prog, rem = 0.0, 0.0
        if self.state == 'ARRIVED':
            prog, rem = 1.0, 0.0
        self.hmi.set_led(now, self.state)
        self.hmi.draw(now, self.state, self.dest, prog, rem)
        if now - self.t_last_status >= self.status_period - 1e-9:
            self.t_last_status = now
            st = {'type': 'status', 't': round(now, 3), 'state': self.state, 'x': round(self.x, 4),
                  'y': round(self.y, 4), 'yaw': round(self.yaw, 4), 'v': round(self.v_meas, 3),
                  'blocked': self.safety.blocked, 'blocked_for': round(self.safety.blocked_for(now), 2),
                  'mission': self.mission.get('id') if self.mission else None}
            if tr is not None:
                st.update({'s': round(tr.s, 3), 'len': round(tr.plan.length, 3), 'e': round(tr.e, 4),
                           'v_cmd': round(tr.v, 3), 'd_free': round(min(self.safety.d_free, 99.0), 3),
                           'v_obs': round(self.safety.v_obs, 2)})
            self.send(st)

    def run(self):
        robot = self.robot
        perf = time.perf_counter
        self.hmi.set_led(0.0, 'IDLE')
        self.hmi.draw(0.0, 'IDLE', self.dest, 0.0, 0.0, force=True)
        while robot.step(self.step_ms) != -1:
            t0 = perf()
            self.tick()
            self.stats.add(perf() - t0)
