"""animals.py - cheap wander/graze/follow animation of static animal PROTOs from ONE supervisor.

The Webots animal PROTOs (projects/objects/animals/protos: Sheep, Dog, Cow, Horse, Deer, ...) are
static meshes (a Solid, no joints): only translation/rotation can be animated.  This module gives
them believable behaviour with at most 2 field writes per moving animal per step (0 when still):

  * graze   : stand still, slow heading drift, rare one-step shuffles (sheep, cows)
  * wander  : walk to random targets inside a polygon (paddock), turn-rate limited, gait bob
  * follow  : keep a given offset behind/next to a moving target (dog with its owner)
  * keep-out: animals avoid each other (min distance) and stay inside the polygon

World file (no controller needed, the animal is a plain Solid):
    DEF SHEEP1 Sheep { translation 1 2 0 rotation 0 0 1 0.5 name "sheep1" }
Supervisor:
    from animals import Herd
    herd = Herd(sup, area=[(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
    herd.add('SHEEP1', 'sheep');  herd.add('DOG1', 'dog')
    ...  each step:  herd.update(sup.getTime())
"""
import math
import random

from .kin import FastSetter, clamp, rotation_ypr, wrap

# Per-species parameters.  speed m/s, turn rad/s, bob = vertical gait bounce (m), cadence Hz,
# graze = (min, max) seconds standing, hop = (min, max) metres per wander leg, radius = personal space.
SPECIES = {
    'sheep': dict(speed=0.35, turn=1.0, bob=0.012, cadence=2.2, graze=(4.0, 14.0), hop=(0.6, 3.5),
                  radius=0.75, pitch_walk=0.015, length=0.95),
    'dog': dict(speed=1.1, turn=3.0, bob=0.02, cadence=3.2, graze=(0.8, 4.0), hop=(2.0, 7.0),
                radius=0.6, pitch_walk=0.025, length=0.9),
    'cow': dict(speed=0.45, turn=0.6, bob=0.015, cadence=1.6, graze=(6.0, 20.0), hop=(1.0, 4.0),
                radius=1.3, pitch_walk=0.01, length=2.2),
    'horse': dict(speed=0.9, turn=0.9, bob=0.02, cadence=1.8, graze=(4.0, 15.0), hop=(2.0, 8.0),
                  radius=1.3, pitch_walk=0.012, length=2.3),
}


def point_in_poly(x, y, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


class Animal:
    def __init__(self, node, species, rng, ground_z=0.0):
        self.node = node
        self.p = SPECIES[species] if isinstance(species, str) else species
        self.species = species
        self.f_trans = node.getField('translation')
        self.f_rot = node.getField('rotation')
        x, y, z = self.f_trans.getSFVec3f()
        ax, ay, az, a = self.f_rot.getSFRotation()
        self.x, self.y, self.yaw = x, y, (a if az >= 0 else -a)
        self.ground_z = ground_z
        self.rng = rng
        self.state = 'graze'
        self.t_state = 0.0
        self.t_until = rng.uniform(*self.p['graze'])
        self.target = None
        self.follow = None            # (Human-like object with x, y, yaw, offset_back, offset_side)
        self.phase = rng.uniform(0, 1)
        self.v = 0.0
        self.z_off = 0.0
        self.pitch = 0.0
        self.graze_turn = None
        self.last = None

    # ------------------------------------------------------------------ behaviours
    def follow_target(self, obj, back=0.9, side=0.5):
        """Follow obj (anything with .x .y .yaw, e.g. a humans.Human) at an offset."""
        self.follow = (obj, back, side)
        self.state = 'follow'

    def stop_following(self):
        self.follow = None
        self.state = 'graze'
        self.t_until = 0.0

    def _pick_target(self, herd):
        p = self.p
        for _ in range(20):
            d = self.rng.uniform(*p['hop'])
            a = self.yaw + self.rng.uniform(-1.6, 1.6)
            tx, ty = self.x + d * math.cos(a), self.y + d * math.sin(a)
            if herd.area and not point_in_poly(tx, ty, herd.area_inner):
                continue
            if any(o is not self and math.hypot(o.x - tx, o.y - ty) < p['radius'] + o.p['radius']
                   for o in herd.animals):
                continue
            return tx, ty
        return None

    def step(self, t, dt, herd):
        p = self.p
        self.t_state += dt
        speed_goal = 0.0
        heading_goal = self.yaw
        if self.state == 'follow' and self.follow:
            obj, back, side = self.follow
            gx = obj.x - back * math.cos(obj.yaw) - side * math.sin(obj.yaw)
            gy = obj.y - back * math.sin(obj.yaw) + side * math.cos(obj.yaw)
            dist = math.hypot(gx - self.x, gy - self.y)
            if dist > 0.15:
                heading_goal = math.atan2(gy - self.y, gx - self.x)
                speed_goal = clamp(1.6 * dist, 0.0, p['speed'] * 2.0)
            else:
                heading_goal = obj.yaw
        elif self.state == 'graze':
            # still most of the time (0 writes); now and then a small re-orientation while eating
            if self.graze_turn is None and self.rng.random() < dt / 3.0:
                self.graze_turn = wrap(self.yaw + self.rng.uniform(-0.5, 0.5))
            if self.graze_turn is not None:
                heading_goal = self.graze_turn
                if abs(wrap(self.graze_turn - self.yaw)) < 0.01:
                    self.graze_turn = None
            if self.t_state >= self.t_until:
                tgt = self._pick_target(herd)
                if tgt:
                    self.target, self.state, self.t_state = tgt, 'walk', 0.0
                else:
                    self.t_state, self.t_until = 0.0, self.rng.uniform(*p['graze'])
        elif self.state == 'walk':
            tx, ty = self.target
            dist = math.hypot(tx - self.x, ty - self.y)
            heading_goal = math.atan2(ty - self.y, tx - self.x)
            speed_goal = p['speed'] * clamp(dist / 0.6, 0.25, 1.0)
            if abs(wrap(heading_goal - self.yaw)) > 0.8:      # turn on the spot first
                speed_goal *= 0.2
            blocked = any(o is not self and math.hypot(o.x - self.x, o.y - self.y) < p['radius'] and
                          ((o.x - self.x) * math.cos(self.yaw) + (o.y - self.y) * math.sin(self.yaw)) > 0
                          for o in herd.animals)
            if dist < 0.1 or blocked or self.t_state > 30.0:
                self.state, self.t_state = 'graze', 0.0
                self.t_until = self.rng.uniform(*p['graze'])
                speed_goal = 0.0
        # turn-rate limited heading, accelerate/decelerate smoothly
        dyaw = clamp(wrap(heading_goal - self.yaw), -p['turn'] * dt, p['turn'] * dt)
        self.yaw = wrap(self.yaw + dyaw)
        self.v += clamp(speed_goal - self.v, -1.5 * dt, 1.0 * dt)
        self.x += self.v * math.cos(self.yaw) * dt
        self.y += self.v * math.sin(self.yaw) * dt
        if herd.area and self.state != 'follow':
            # the whole body (nose and tail ~half a body length from the origin) stays inside
            hx = 0.5 * p.get('length', 1.0) * math.cos(self.yaw)
            hy = 0.5 * p.get('length', 1.0) * math.sin(self.yaw)
            if not (point_in_poly(self.x + hx, self.y + hy, herd.area_body) and
                    point_in_poly(self.x - hx, self.y - hy, herd.area_body)):
                self.x -= self.v * math.cos(self.yaw) * dt
                self.y -= self.v * math.sin(self.yaw) * dt
                self.v = 0.0
                if self.state == 'walk':
                    self.state, self.t_state, self.t_until = 'graze', 0.0, self.rng.uniform(*p['graze'])
        # soft separation: never stand inside each other
        for o in herd.animals:
            if o is self:
                continue
            dx, dy = self.x - o.x, self.y - o.y
            d = math.hypot(dx, dy)
            lim = 0.6 * (p['radius'] + o.p['radius'])
            if 1e-6 < d < lim:
                push = min(0.3 * dt, lim - d) / d
                self.x += dx * push
                self.y += dy * push
        # gait bounce + tiny pitch rocking proportional to speed
        self.phase += p['cadence'] * dt * clamp(self.v / max(p['speed'], 1e-3), 0.0, 2.0)
        k = clamp(self.v / max(p['speed'], 1e-3), 0.0, 1.0)
        s = math.sin(2 * math.pi * self.phase)
        self.z_off = p['bob'] * k * abs(s)
        self.pitch = p['pitch_walk'] * k * math.sin(4 * math.pi * self.phase)

    def write(self, fs):
        g = self.ground_z() if callable(self.ground_z) else self.ground_z
        cur = (self.x, self.y, g + self.z_off, self.yaw, self.pitch)
        if self.last is not None and max(abs(a - b) for a, b in zip(cur, self.last)) < 5e-4:
            return 0
        self.last = cur
        r = rotation_ypr(self.yaw, self.pitch)
        if fs:
            fs.v3(self.f_trans, cur[0], cur[1], cur[2])
            fs.rot(self.f_rot, r[0], r[1], r[2], r[3])
        else:
            self.f_trans.setSFVec3f([cur[0], cur[1], cur[2]])
            self.f_rot.setSFRotation(r)
        return 2


class Herd:
    """All animals of one supervisor.  area: optional polygon [(x, y), ...] they must stay in;
    margin keeps wander targets away from the fence."""

    def __init__(self, supervisor, area=None, margin=0.6, seed=3, fast=True):
        self.sup = supervisor
        self.animals = []
        self.area = area
        self.area_inner = self._shrink(area, margin) if area else None      # wander targets
        self.area_body = self._shrink(area, 0.15) if area else None         # nose/tail limit
        self.rng = random.Random(seed)
        self.fs = FastSetter() if fast else None
        self.t_last = None
        self.writes = 0

    @staticmethod
    def _shrink(poly, m):
        cx = sum(p[0] for p in poly) / len(poly)
        cy = sum(p[1] for p in poly) / len(poly)
        out = []
        for x, y in poly:
            d = math.hypot(x - cx, y - cy)
            f = max(0.0, (d - m * 1.41) / d) if d > 0 else 0.0
            out.append((cx + (x - cx) * f, cy + (y - cy) * f))
        return out

    def add(self, def_name, species, ground_z=0.0):
        node = self.sup.getFromDef(def_name)
        if node is None:
            raise KeyError('no node DEF %s' % def_name)
        a = Animal(node, species, random.Random(self.rng.random()), ground_z)
        self.animals.append(a)
        return a

    def update(self, t):
        dt = 0.0 if self.t_last is None else t - self.t_last
        self.t_last = t
        for a in self.animals:
            a.step(t, dt, self)
            self.writes += a.write(self.fs)
