"""World pieces that are not baked meshes: environment, dynamic nodes, machines, people, animals."""

import math
import os
import random

import site_model as sm
from aliatwin import geom
from aliatwin.png import write_png
from landscape import proto_instance
from materials import FIN_COLORS, MATERIALS, fmt, pbr, vec
from mesh import Mesh

CUBIC = 'https://raw.githubusercontent.com/cyberbotics/webots/R2025a/projects/default/worlds/textures/cubic/'
SKY_FACES = ('back', 'bottom', 'front', 'left', 'right', 'top')

# ------------------------------------------------------------------------ fleet & people specs
ROBOT_SPECS = [
    dict(name='ALIA-01', def_name='ALIA_01', dock='DOCK1', accent=(0.153, 0.204, 0.498), battery=0.92),
    dict(name='ALIA-02', def_name='ALIA_02', dock='DOCK2', accent=(0.10, 0.55, 0.55), battery=0.85),
    dict(name='ALIA-03', def_name='ALIA_03', dock='DOCK3', accent=(0.85, 0.42, 0.10), battery=0.78),
    dict(name='ALIA-04', def_name='ALIA_04', dock='DOCK4', accent=(0.55, 0.25, 0.65), battery=0.66),
    dict(name='ALIA-05', def_name='ALIA_05', dock='DOCK5', accent=(0.20, 0.55, 0.25), battery=0.58),
    dict(name='ALIA-06', def_name='ALIA_06', dock='DOCK6', accent=(0.80, 0.20, 0.30), battery=0.43),
]
ROVER_SPEC = dict(name='ALIA-R1', def_name='ALIA_R1', accent=(0.98, 0.75, 0.10), battery=0.9)

RESIDENT_NAMES = ['Frau Huber', 'Herr Maier', 'Frau Wimmer', 'Herr Pichler', 'Frau Wagner', 'Herr Lehner',
                  'Frau Fischer', 'Herr Weber', 'Frau Koch', 'Herr Wolf', 'Frau Graf', 'Herr Seidl']
STAFF = [('Pfleger Lukas', 'nurse'), ('Schwester Anna', 'nurse'), ('Pflegerin Mia', 'nurse'),
         ('Pfleger Jonas', 'nurse'), ('Koch Stefan', 'cook'), ('Empfang Sabine', 'reception'),
         ('Hausmeister Toni', 'caretaker')]
VISITORS = ['Besucherin Julia', 'Besucher Max', 'Besucherin Lena']
HUMAN_SPECS = []


def _human_specs(site):
    """Pick homes for residents and posts for staff from the campus model."""
    rnd = random.Random(42)
    specs = []
    beds = [p for p in site.places if p['kind'] == 'bed']
    rnd.shuffle(beds)
    skin = [(1.0, 0.82, 0.70), (0.95, 0.76, 0.62), (0.80, 0.60, 0.45), (0.60, 0.42, 0.30), (1.0, 0.86, 0.76)]
    n_ground = 0
    for i, name in enumerate(RESIDENT_NAMES):
        bed = beds[i]
        room = site.room(bed['room'])
        chair = next((p for p in site.places if p['room'] == bed['room'] and p['kind'] == 'chair'), bed)
        # rollator users live on the ground floor (barrier free, no stairs; people never use the robots' lifts)
        walker = room.floor == 0 and n_ground % 3 != 1
        n_ground += room.floor == 0
        specs.append(dict(id='H%02d' % (i + 1), def_name='HUMAN_%02d' % (i + 1), name=name, role='resident',
                          home=bed['room'], floor=room.floor, start=dict(x=chair['x'], y=chair['y'], yaw=chair['yaw']),
                          shirt=rnd.choice([(0.55, 0.35, 0.50), (0.40, 0.48, 0.62), (0.70, 0.62, 0.45),
                                            (0.45, 0.55, 0.40), (0.75, 0.45, 0.40), (0.60, 0.60, 0.66)]),
                          pants=rnd.choice([(0.25, 0.25, 0.30), (0.45, 0.38, 0.30), (0.30, 0.32, 0.45)]),
                          skin=skin[i % len(skin)], speed=0.55 + 0.1 * rnd.random(), walker=walker))
    nurses = [p for p in site.places if p['room'] and p['room'].startswith('H-') and 'NURSE' in p['room']]
    for j, (name, role) in enumerate(STAFF):
        if role == 'nurse':
            post = nurses[j % len(nurses)] if nurses else None
        elif role == 'cook':
            # behind the kitchen pass, out of the robots' way
            a = math.radians(292.5)
            fr = geom.Frame(a)
            p = fr.to_world(18.3, 0.8)
            post = dict(x=p[0], y=p[1], yaw=a + math.pi, floor=0, room='H-0-KITCHEN')
        elif role == 'reception':
            a = math.radians(sm.ENTRANCE_ANGLE)
            fr = geom.Frame(a)
            p = fr.to_world(18.0, -2.6)   # behind the reception desk (desk at u 17.4), facing the foyer
            post = dict(x=p[0], y=p[1], yaw=a + math.pi, floor=0, room='H-0-FOYER')
        else:
            post = dict(x=-14.0, y=-48.0, yaw=0.0, floor=0, room=None)
        floor = post.get('floor', 0) if post else 0
        if post and post.get('room') and post['room'].startswith('H-'):
            floor = int(post['room'].split('-')[1])
        shirt = {'nurse': (0.55, 0.78, 0.92), 'cook': (0.97, 0.97, 0.97), 'reception': (0.153, 0.204, 0.498),
                 'caretaker': (0.30, 0.45, 0.30)}[role]
        pants = {'nurse': (0.92, 0.94, 0.96), 'cook': (0.20, 0.20, 0.22), 'reception': (0.20, 0.20, 0.25),
                 'caretaker': (0.30, 0.25, 0.20)}[role]
        specs.append(dict(id='S%02d' % (j + 1), def_name='HUMAN_S%02d' % (j + 1), name=name, role=role,
                          home=post.get('room') if post else None, floor=floor,
                          start=dict(x=post['x'], y=post['y'], yaw=post.get('yaw', 0.0)) if post else dict(x=0, y=0, yaw=0),
                          shirt=shirt, pants=pants, skin=skin[(j + 2) % len(skin)], speed=1.05, walker=False))
    for k, name in enumerate(VISITORS):
        bench = [p for p in site.places if p['kind'] == 'bench' and p['zone'] == 'outdoor']
        b = bench[k % len(bench)] if bench else dict(x=-10.0, y=-40.0, yaw=0.0)
        specs.append(dict(id='V%02d' % (k + 1), def_name='HUMAN_V%02d' % (k + 1), name=name, role='visitor', home=None,
                          floor=0, start=dict(x=b['x'], y=b['y'], yaw=b['yaw']),
                          shirt=rnd.choice([(0.85, 0.30, 0.30), (0.25, 0.55, 0.75), (0.90, 0.75, 0.30)]),
                          pants=(0.20, 0.25, 0.40), skin=skin[(k + 1) % len(skin)], speed=1.1, walker=False))
    return specs


# ---------------------------------------------------------------------------------- textures
def make_textures(tex_dir):
    os.makedirs(tex_dir, exist_ok=True)
    rnd = random.Random(9)
    # rain streaks: 128 x 512 RGBA, thin bright streaks with soft alpha
    w, h = 128, 512
    px = bytearray(w * h * 4)
    for _ in range(140):
        x = rnd.randrange(w)
        y0 = rnd.randrange(h)
        L = rnd.randint(18, 60)
        a = rnd.randint(70, 170)
        for dy in range(L):
            y = (y0 + dy) % h
            k = (y * w + x) * 4
            fade = 1.0 - abs(dy - L / 2) / (L / 2)
            px[k:k + 4] = bytes((215, 225, 235, int(a * fade)))
    write_png(os.path.join(tex_dir, 'rain.png'), w, h, px)
    # snow flakes: 256 x 256 RGBA, soft dots
    w = h = 256
    px = bytearray(w * h * 4)
    for _ in range(170):
        cx, cy = rnd.randrange(w), rnd.randrange(h)
        r = rnd.uniform(1.2, 3.2)
        for y in range(int(cy - r - 1), int(cy + r + 2)):
            for x in range(int(cx - r - 1), int(cx + r + 2)):
                d = math.hypot(x - cx, y - cy)
                if d <= r:
                    k = ((y % h) * w + (x % w)) * 4
                    a = int(255 * (1 - d / r) ** 0.6)
                    if a > px[k + 3]:
                        px[k:k + 4] = bytes((255, 255, 255, a))
    write_png(os.path.join(tex_dir, 'snow.png'), w, h, px)
    # snow cover on the ground and roofs: white with a little blue-grey noise and sparkle
    n = 256
    px = bytearray(n * n * 3)
    for y in range(n):
        for x in range(n):
            v = 236 + int(10 * math.sin(x * 0.11) * math.sin(y * 0.13)) + rnd.randint(-7, 7)
            k = (y * n + x) * 3
            px[k:k + 3] = bytes((max(0, min(255, v - 6)), max(0, min(255, v - 3)), max(0, min(255, v + 4))))
    for _ in range(400):
        k = (rnd.randrange(n) * n + rnd.randrange(n)) * 3
        px[k:k + 3] = bytes((255, 255, 255))
    write_png(os.path.join(tex_dir, 'snow_ground.png'), n, n, px, alpha=False)
    # starry night sky cube map (RGB), 512 px faces
    n = 512
    for face in SKY_FACES:
        px = bytearray(n * n * 3)
        for y in range(n):
            for x in range(n):
                k = (y * n + x) * 3
                if face == 'top':
                    t = 1.0
                elif face == 'bottom':
                    t = 0.0
                else:
                    t = 1.0 - y / (n - 1)  # 1 at the top edge, 0 at the horizon/bottom
                r = int(6 + 10 * t)
                g = int(10 + 16 * t)
                b = int(24 + 34 * t)
                if face not in ('top', 'bottom') and t < 0.12:  # faint glow on the horizon
                    g += int(18 * (0.12 - t) / 0.12)
                    b += int(14 * (0.12 - t) / 0.12)
                    r += int(10 * (0.12 - t) / 0.12)
                px[k:k + 3] = bytes((r, g, b))
        if face != 'bottom':
            for _ in range(900 if face == 'top' else 520):
                x = rnd.randrange(n)
                y = rnd.randrange(n if face == 'top' else int(n * 0.85))
                k = (y * n + x) * 3
                v = rnd.randint(140, 255)
                tint = rnd.choice([(1, 1, 1), (1, 0.95, 0.85), (0.85, 0.9, 1)])
                px[k:k + 3] = bytes(tuple(min(255, int(v * c)) for c in tint))
                if v > 235 and x + 1 < n:
                    px[k + 3:k + 6] = bytes(tuple(min(255, int(v * 0.5 * c)) for c in tint))
        write_png(os.path.join(tex_dir, 'night_%s.png' % face), n, n, px, alpha=False)


# ---------------------------------------------------------------------------------- environment
def world_info():
    return '''WorldInfo {
  info [
    "ALIA Campus Digital Twin - Agil leben im Alter, Weiherhammer (Oberpfalz, Bavaria)"
    "A three-storey care campus after the ALIA-Areal design: eight terraced wings around the round Marktplatz."
    "Delivery robots ride panoramic elevators; residents, staff and visitors live their day; sun, weather and sensors drive the twin."
    "Generated by generator/build_world.py - do not edit by hand."
  ]
  title "ALIA Campus Digital Twin"
  basicTimeStep 32
  FPS 30
  optimalThreadCount 4
  coordinateSystem "ENU"
  contactProperties [
    ContactProperties {
      material1 "wheel"
      material2 "floor"
      coulombFriction [
        1
      ]
      bounce 0
      softERP 0.2
      softCFM 0.0001
      bumpSound ""
      rollSound ""
      slideSound ""
    }
    ContactProperties {
      material1 "caster"
      material2 "floor"
      coulombFriction [
        0
      ]
      bounce 0
      softERP 0.2
      softCFM 0.0001
      bumpSound ""
      rollSound ""
      slideSound ""
    }
  ]
}'''


def look_at_rotation(eye, target):
    dx, dy, dz = target[0] - eye[0], target[1] - eye[1], target[2] - eye[2]
    yaw = math.atan2(dy, dx)
    pitch = math.atan2(-dz, math.hypot(dx, dy))
    qz = (math.cos(yaw / 2), 0.0, 0.0, math.sin(yaw / 2))
    qy = (math.cos(pitch / 2), 0.0, math.sin(pitch / 2), 0.0)
    w = qz[0] * qy[0] - qz[3] * qy[3] * 0
    x = -qz[3] * qy[2]
    y = qz[0] * qy[2]
    z = qz[3] * qy[0]
    n = math.sqrt(w * w + x * x + y * y + z * z)
    w, x, y, z = w / n, x / n, y / n, z / n
    angle = 2 * math.acos(max(-1.0, min(1.0, w)))
    s = math.sqrt(max(1e-12, 1 - w * w))
    return (x / s, y / s, z / s, angle)


def viewpoint():
    eye = (-62.0, -88.0, 58.0)
    rot = look_at_rotation(eye, (2.0, -2.0, 4.0))
    return ('DEF VIEWPOINT Viewpoint {\n  fieldOfView 0.85\n  orientation %s\n  position %s\n  near 0.2\n  far 2500\n'
            '  exposure 1.0\n  bloomThreshold 21\n}' % (vec(*rot), vec(*eye)))


def sky():
    name = 'noon_cloudy_countryside'
    urls = []
    for face in SKY_FACES:
        urls.append('  %sUrl [\n    "%s%s_%s.jpg"\n  ]' % (face, CUBIC, name, face))
    for face in SKY_FACES:
        urls.append('  %sIrradianceUrl [\n    "%s%s_%s.hdr"\n  ]' % (face, CUBIC, name, face))
    return 'DEF SKY Background {\n  skyColor [\n    0.6 0.72 0.85\n  ]\n%s\n  luminosity 1\n}' % '\n'.join(urls)


def sun():
    return ('DEF SUN DirectionalLight {\n  ambientIntensity 0.35\n  color 1 0.96 0.9\n  direction -0.45 0.6 -0.66\n'
            '  intensity 2.2\n  castShadows TRUE\n}')


def fog():
    return 'DEF FOG Fog {\n  color 0.80 0.85 0.90\n  fogType "EXPONENTIAL"\n  visibilityRange 1600\n}'


# ---------------------------------------------------------------------------------- smart doors
def smart_doors(site, level, mats):
    out = []
    for d in site.smart_doors:
        if d['floor'] != level:
            continue
        did = 'DOOR_' + d['id'].replace('-', '_')
        w, h = d['width'], d['height']
        panel = 'Box {\n  size %s\n}' % vec(w / 2 + 0.04, 0.04, h)
        app = mats('glass_clear')
        frame_app = mats('steel_dark')
        leaf = []
        for side, sx in (('L', -1), ('R', 1)):
            leaf.append('DEF %s_%s Solid {\n  translation %s\n  children [\n    Shape {\n      appearance %s\n      geometry %s\n'
                        '    }\n    Pose {\n      translation %s\n      children [\n        Shape {\n          appearance %s\n'
                        '          geometry Box {\n            size 0.05 0.05 %s\n          }\n        }\n      ]\n    }\n  ]\n'
                        '  name "%s door %s"\n  boundingObject %s\n}'
                        % (did, side, vec(sx * w / 4, 0, h / 2), app, _ind(panel, 3).lstrip(), vec(-sx * (w / 4 - 0.02), 0, 0),
                           frame_app, fmt(h), d['id'], side.lower(), _ind(panel, 1).lstrip()))
        status = ('DEF %s_LED Shape {\n  appearance PBRAppearance {\n    baseColor 0.1 0.8 0.3\n    emissiveColor 0.1 0.8 0.3\n'
                  '    roughness 0.4\n    metalness 0\n  }\n  geometry Box {\n    size %s 0.06 0.05\n  }\n  castShadows FALSE\n}'
                  % (did, fmt(w * 0.5)))
        out.append('DEF %s Pose {\n  translation %s\n  rotation 0 0 1 %s\n  children [\n%s\n    Pose {\n      translation 0 0 %s\n'
                   '      children [\n%s\n      ]\n    }\n  ]\n}'
                   % (did, vec(d['x'], d['y'], d['z']), fmt(d['angle']), _ind('\n'.join(leaf), 2), fmt(h + 0.18),
                      _ind(status, 4)))
    return out


def _ind(text, n):
    pad = '  ' * n
    return '\n'.join(pad + line if line else line for line in text.split('\n'))


# ---------------------------------------------------------------------------------- plaza & lights
def plaza_protos(site):
    out = [proto_instance('StoneFountain', 0.0, 0.0, 0.0, 0.0, name='Marktplatz fountain')]
    for fu in site.furniture:
        if fu['kind'] == 'plaza_tree':
            out.append(proto_instance('PottedTree', fu['x'], fu['y'], 0.0, fu['yaw'],
                                      name='plaza tree %d' % len(out)))
    return '\n'.join(out)


def street_lamps(lamps, mats):
    heads = Mesh('lamp_heads')
    for (x, y, z) in lamps:
        heads.box((x, y, z), (0.5, 0.5, 0.18))
        heads.box((x, y, z + 0.14), (0.62, 0.62, 0.06))
    m = dict(MATERIALS['lamp_head'])
    app = 'DEF MAT_LAMP_HEAD ' + pbr(m)
    return ('DEF STREET_LAMPS Pose {\n  children [\n    Shape {\n      appearance %s\n      geometry %s\n      castShadows FALSE\n'
            '    }\n  ]\n}' % (_ind(app, 3).lstrip(), _ind(heads.to_ifs(''), 3).lstrip()))


def weather_station(site, mats):
    ws = site.outdoor['weather_station']
    x, y = ws['x'], ws['y']
    cups = []
    for k in range(3):
        a = 2 * math.pi * k / 3
        c = (0.28 * math.cos(a), 0.28 * math.sin(a))
        cups.append('Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_STEEL\n      geometry Box {\n'
                    '        size 0.28 0.02 0.02\n      }\n    }\n  ]\n  rotation 0 0 1 %s\n}' % (vec(c[0] / 2, c[1] / 2, 0), fmt(a)))
        cups.append('Pose {\n  translation %s\n  children [\n    Shape {\n      appearance PBRAppearance {\n        baseColor 0.9 0.9 0.9\n'
                    '        roughness 0.4\n        metalness 0\n      }\n      geometry Sphere {\n        radius 0.06\n        subdivision 2\n'
                    '      }\n    }\n  ]\n}' % vec(c[0], c[1], 0))
    anem = 'DEF ANEMOMETER Pose {\n  translation %s\n  children [\n%s\n  ]\n}' % (vec(x, y, 6.15), _ind('\n'.join(cups), 2))
    vane = ('DEF WIND_VANE Pose {\n  translation %s\n  children [\n    Pose {\n      translation 0.25 0 0\n      children [\n'
            '        Shape {\n          appearance PBRAppearance {\n            baseColor 0.85 0.25 0.2\n            roughness 0.5\n'
            '            metalness 0\n          }\n          geometry Box {\n            size 0.7 0.02 0.18\n          }\n        }\n'
            '      ]\n    }\n  ]\n}' % vec(x, y, 6.6))
    gauge = ('Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_STEEL\n      geometry Cylinder {\n'
             '        height 0.35\n        radius 0.1\n      }\n    }\n  ]\n}' % vec(x + 1.0, y - 0.6, 1.2))
    post = ('Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_STEEL\n      geometry Cylinder {\n'
            '        height 1.0\n        radius 0.03\n      }\n    }\n  ]\n}' % vec(x + 1.0, y - 0.6, 0.5))
    return 'DEF WEATHER_STATION Pose {\n  children [\n%s\n  ]\n}' % _ind('\n'.join([anem, vane, gauge, post]), 2)


def flags(poles, mats):
    out = []
    colors = [(0.153, 0.204, 0.498), (1.0, 1.0, 1.0), (0.15, 0.55, 0.85)]  # ALIA navy, white, Bavarian blue
    for k, (x, y, z) in enumerate(poles):
        out.append('DEF FLAG_%d Pose {\n  translation %s\n  children [\n    Pose {\n      translation 0.75 0 0\n      children [\n'
                   '        Shape {\n          appearance PBRAppearance {\n            baseColor %s\n            roughness 0.8\n'
                   '            metalness 0\n          }\n          geometry Box {\n            size 1.5 0.02 0.95\n          }\n'
                   '        }\n      ]\n    }\n  ]\n}' % (k, vec(x, y, z - 0.55), vec(*colors[k % 3])))
    return '\n'.join(out)


def night_lights(site):
    fr = geom.Frame(math.radians(sm.ENTRANCE_ANGLE))
    e = fr.to_world(sm.VESTIBULE_OUT_R + 4.0, 0.0)
    return ('DEF LIGHT_ATRIUM PointLight {\n  attenuation 0 0 0.02\n  color 1 0.85 0.65\n  intensity 0\n  location 0 0 8.5\n'
            '  radius 30\n  on FALSE\n}\nDEF LIGHT_ENTRANCE PointLight {\n  attenuation 0 0 0.05\n  color 1 0.85 0.6\n  intensity 0\n'
            '  location %s\n  radius 22\n  on FALSE\n}' % vec(e[0], e[1], 3.4))


def _inner_cylinder(radius, height, segments=28, reps=3):
    """Open cylinder whose faces point INWARDS, so it is visible from the camera at its centre."""
    m = Mesh('shell')
    for k in range(segments):
        a0 = 2 * math.pi * k / segments
        a1 = 2 * math.pi * (k + 1) / segments
        p0 = (radius * math.cos(a0), radius * math.sin(a0))
        p1 = (radius * math.cos(a1), radius * math.sin(a1))
        u0, u1 = reps * k / segments, reps * (k + 1) / segments
        # seen from inside: p1 is on the left, p0 on the right
        m.face([(p1[0], p1[1], -height / 2), (p0[0], p0[1], -height / 2), (p0[0], p0[1], height / 2),
                (p1[0], p1[1], height / 2)], [(u1, 0), (u0, 0), (u0, height / 10), (u1, height / 10)])
    return m.to_ifs('')


def effects(mats):
    """Rain and snow volumes (moved around the camera by twin_core), the moon, lightning flash."""
    shells = []
    for kind, tex, radii, height, reps in (('RAIN', 'textures/rain.png', (3.0, 7.0, 15.0), 28.0, (6, 12, 22)),
                                           ('SNOW', 'textures/snow.png', (3.0, 7.0, 15.0), 28.0, (5, 10, 18))):
        cyl = []
        for i, r in enumerate(radii):
            cyl.append('Shape {\n  appearance DEF MAT_%s_%d PBRAppearance {\n    baseColor 1 1 1\n'
                       '    baseColorMap ImageTexture {\n      url [\n        "%s"\n      ]\n    }\n    roughness 1\n'
                       '    metalness 0\n    transparency 0.0\n    emissiveColor 0.35 0.37 0.40\n'
                       '    textureTransform DEF %s_TT_%d TextureTransform {\n    }\n  }\n  geometry %s\n  castShadows FALSE\n}'
                       % (kind, i, tex, kind, i, _ind(_inner_cylinder(r, height, reps=reps[i]), 1).lstrip()))
        shells.append('DEF %s Pose {\n  translation 0 0 -300\n  children [\n%s\n  ]\n}' % (kind, _ind('\n'.join(cyl), 2)))
    moon = ('DEF MOON Pose {\n  translation 0 0 -900\n  children [\n    Shape {\n      appearance PBRAppearance {\n'
            '        baseColor 0.9 0.9 0.85\n        emissiveColor 0.85 0.85 0.8\n        emissiveIntensity 2\n        roughness 1\n'
            '        metalness 0\n      }\n      geometry Sphere {\n        radius 9\n        subdivision 3\n      }\n'
            '      castShadows FALSE\n    }\n  ]\n}')
    return '\n'.join(shells + [moon])


# ---------------------------------------------------------------------------------- elevators
def elevators(site):
    """Two PhysicsElevator robots (tested in the elevator spike): profiled S-curve cabin motion,
    door interlock, re-levelling. The open front (-y in the PROTO) faces the gallery."""
    out = []
    floors = ' '.join(fmt(sm.floor_z(f)) for f in sm.FLOORS)
    for e in site.elevators:
        out.append('DEF %s PhysicsElevator {\n  translation %s\n  rotation 0 0 1 %s\n  name "%s"\n  controller "elevator"\n'
                   '  controllerArgs [\n    "--id=%s"\n    "--ki-level=2"\n  ]\n  floorHeights [ %s ]\n'
                   '  cabinSize %s 2.3\n  pitDepth 0.25\n  headroom 2.6\n  channel 2\n  glassTransparency 0.62\n'
                   '  frameColor 0.62 0.64 0.68\n}'
                   % (e['id'], vec(e['x'], e['y'], 0.0), fmt(e['angle'] + math.pi / 2), e['id'], e['id'], floors,
                      vec(sm.CABIN_W, sm.CABIN_D)))
    return '\n'.join(out)


def elevators_legacy(site):
    """(unused) One Robot driving both elevators; kept for reference."""
    kids = ['Receiver {\n  name "receiver"\n  channel 2\n}', 'Emitter {\n  name "emitter"\n  channel 2\n}']
    floors = ','.join(fmt(sm.floor_z(f)) for f in sm.FLOORS)
    for e in site.elevators:
        eid = e['id']
        a = e['angle']
        W, D = sm.CABIN_W, sm.CABIN_D
        top = sm.CLERESTORY_TOP - 0.3
        shaft = []
        # four steel corner posts and glass panes around the shaft (open towards the landing, +x)
        for (px, py) in ((-D / 2 - 0.12, -W / 2 - 0.12), (-D / 2 - 0.12, W / 2 + 0.12), (D / 2 + 0.12, -W / 2 - 0.12),
                         (D / 2 + 0.12, W / 2 + 0.12)):
            shaft.append('Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_STEEL\n'
                         '      geometry Box {\n        size 0.12 0.12 %s\n      }\n    }\n  ]\n}' % (vec(px, py, top / 2 - 0.2), fmt(top + 0.4)))
        for (px, py, sx, sy) in ((-D / 2 - 0.12, 0, 0.02, W + 0.1), (0, -W / 2 - 0.12, D + 0.1, 0.02),
                                 (0, W / 2 + 0.12, D + 0.1, 0.02)):
            shaft.append('Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_GLASS_CLEAR\n'
                         '      geometry Box {\n        size %s\n      }\n      castShadows FALSE\n    }\n  ]\n}'
                         % (vec(px, py, top / 2), vec(sx, sy, top)))
        shaft.append('Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_STEEL_DARK\n'
                     '      geometry Box {\n        size %s\n      }\n    }\n  ]\n}' % (vec(0, 0, top + 0.25), vec(D + 0.5, W + 0.5, 0.5)))
        cabin_children = [
            # floor plate (top at z = 0)
            'Pose {\n  translation 0 0 -0.06\n  children [\n    Shape {\n      appearance USE MAT_STEEL_DARK\n'
            '      geometry Box {\n        size %s 0.12\n      }\n    }\n  ]\n}' % vec(D, W),
            # glass walls (back and sides), ceiling, handrail, light
            'Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_GLASS_CLEAR\n      geometry Box {\n'
            '        size 0.03 %s 2.3\n      }\n      castShadows FALSE\n    }\n  ]\n}' % (vec(-D / 2 + 0.03, 0, 1.15), fmt(W)),
            'Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_GLASS_CLEAR\n      geometry Box {\n'
            '        size %s 0.03 2.3\n      }\n      castShadows FALSE\n    }\n  ]\n}' % (vec(0, -W / 2 + 0.03, 1.15), fmt(D)),
            'Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_GLASS_CLEAR\n      geometry Box {\n'
            '        size %s 0.03 2.3\n      }\n      castShadows FALSE\n    }\n  ]\n}' % (vec(0, W / 2 - 0.03, 1.15), fmt(D)),
            'Pose {\n  translation 0 0 2.36\n  children [\n    Shape {\n      appearance USE MAT_STEEL\n      geometry Box {\n'
            '        size %s 0.1\n      }\n    }\n  ]\n}' % vec(D, W),
            'Pose {\n  translation 0 0 2.3\n  children [\n    Shape {\n      appearance DEF %s_CABIN_LIGHT PBRAppearance {\n'
            '        baseColor 1 1 1\n        emissiveColor 1 0.95 0.85\n        emissiveIntensity 1\n        roughness 0.4\n'
            '        metalness 0\n      }\n      geometry Box {\n        size %s 0.02\n      }\n      castShadows FALSE\n    }\n  ]\n}'
            % (eid, vec(D * 0.6, W * 0.6)),
            'Pose {\n  translation %s\n  children [\n    Shape {\n      appearance USE MAT_STEEL\n      geometry Box {\n'
            '        size 0.04 %s 0.04\n      }\n    }\n  ]\n}' % (vec(-D / 2 + 0.12, 0, 0.95), fmt(W - 0.2)),
        ]
        cabin_bo = ('Group {\n  children [\n    Pose {\n      translation 0 0 -0.06\n      children [\n        Box {\n'
                    '          size %s 0.12\n        }\n      ]\n    }\n    Pose {\n      translation %s\n      children [\n'
                    '        Box {\n          size 0.04 %s 1.2\n        }\n      ]\n    }\n    Pose {\n      translation %s\n'
                    '      children [\n        Box {\n          size %s 0.04 1.2\n        }\n      ]\n    }\n    Pose {\n'
                    '      translation %s\n      children [\n        Box {\n          size %s 0.04 1.2\n        }\n      ]\n'
                    '    }\n  ]\n}' % (vec(D, W), vec(-D / 2 + 0.03, 0, 0.6), fmt(W), vec(0, -W / 2 + 0.03, 0.6), fmt(D),
                                     vec(0, W / 2 - 0.03, 0.6), fmt(D)))
        slider = ('SliderJoint {\n  jointParameters JointParameters {\n    axis 0 0 1\n  }\n  device [\n'
                  '    LinearMotor {\n      name "%s cabin motor"\n      acceleration 0.8\n      maxVelocity 1.2\n'
                  '      minPosition -0.01\n      maxPosition %s\n      maxForce 60000\n    }\n    PositionSensor {\n'
                  '      name "%s cabin sensor"\n    }\n  ]\n  endPoint DEF %s_CABIN Solid {\n    children [\n%s\n    ]\n'
                  '    name "%s cabin"\n    contactMaterial "elevator_floor"\n    boundingObject %s\n'
                  '    physics Physics {\n      density -1\n      mass 400\n    }\n  }\n}'
                  % (eid, fmt(sm.floor_z(2) + 0.01), eid, eid, _ind('\n'.join(cabin_children), 3), eid,
                     _ind(cabin_bo, 2).lstrip()))
        doors = []
        for f in sm.FLOORS:
            z = sm.floor_z(f)
            for side, sy in (('L', 1), ('R', -1)):
                doors.append('SliderJoint {\n  jointParameters JointParameters {\n    axis 0 %s 0\n  }\n  device [\n'
                             '    LinearMotor {\n      name "%s door %d%s"\n      maxVelocity 0.6\n      minPosition 0\n'
                             '      maxPosition %s\n    }\n  ]\n  endPoint Solid {\n    translation %s\n    children [\n'
                             '      Shape {\n        appearance USE MAT_GLASS_CLEAR\n        geometry Box {\n          size 0.04 %s 2.25\n'
                             '        }\n        castShadows FALSE\n      }\n      Pose {\n        translation 0 %s 0\n        children [\n'
                             '          Shape {\n            appearance USE MAT_STEEL\n            geometry Box {\n'
                             '              size 0.06 0.05 2.25\n            }\n          }\n        ]\n      }\n    ]\n'
                             '    name "%s door %d%s"\n    boundingObject Box {\n      size 0.04 %s 2.25\n    }\n  }\n}'
                             % (fmt(sy), eid, f, side, fmt(W / 2 - 0.05), vec(D / 2 + 0.2, sy * W / 4, z + 1.13),
                                fmt(W / 2), fmt(-sy * (W / 4 - 0.03)), eid, f, side, fmt(W / 2)))
        kids.append('DEF %s_SHAFT Pose {\n  translation %s\n  rotation 0 0 1 %s\n  children [\n%s\n  ]\n}'
                    % (eid, vec(e['x'], e['y'], 0.0), fmt(a), _ind('\n'.join(shaft + [slider] + doors), 2)))
    return ('DEF ELEVATORS Robot {\n  children [\n%s\n  ]\n  name "elevator group"\n  controller "elevator_group"\n'
            '  controllerArgs [\n    "--floors=%s"\n    "--shafts=%s"\n  ]\n}'
            % (_ind('\n'.join(kids), 2), floors, ','.join(e['id'] for e in site.elevators)))


# ---------------------------------------------------------------------------------- robots
def robots(site):
    out = []
    for spec in ROBOT_SPECS:
        dock = next(d for d in site.docks if d['id'] == spec['dock'])
        node = site.nav.nodes[dock['node']]
        out.append('DEF %s AliaBot {\n  translation %s\n  rotation 0 0 1 %s\n  name "%s"\n  controller "alia_bot"\n'
                   '  controllerArgs [\n    "--dock=%s"\n    "--battery=%s"\n  ]\n  channel 1\n  accentColor %s\n'
                   '  casterMaterial "caster"\n  wheelMaterial "wheel"\n}'
                   % (spec['def_name'], vec(node['x'], node['y'], 0.01), fmt(0.0), spec['name'], spec['dock'],
                      fmt(spec['battery']), vec(*spec['accent'])))
    # the outdoor parcel rover: an AliaBot in signal yellow that only drives outside
    ps = site.nav.nodes['OUT:PARCEL']
    out.append('DEF %s AliaBot {\n  translation %s\n  rotation 0 0 1 %s\n  name "%s"\n  controller "alia_bot"\n'
               '  controllerArgs [\n    "--dock=PARCEL"\n    "--battery=%s"\n    "--outdoor"\n  ]\n  channel 1\n'
               '  bodyColor 0.98 0.80 0.12\n  accentColor 0.12 0.13 0.16\n  casterMaterial "caster"\n  wheelMaterial "wheel"\n}'
               % (ROVER_SPEC['def_name'], vec(ps['x'], ps['y'], 0.03), fmt(ps['heading'] or 0.0), ROVER_SPEC['name'],
                  fmt(ROVER_SPEC['battery'])))
    return out


def dock_stations(site):
    """Charging stations at the docks of the robot hub (glowing strip, ALIA navy band)."""
    out = []
    for d in site.docks:
        out.append('Pose {\n  translation %s\n  rotation 0 0 1 %s\n  children [\n'
                   '    Pose {\n      translation 0 0 0.3\n      children [\n        Shape {\n          appearance USE MAT_FURN_WHITE\n'
                   '          geometry Box {\n            size 0.22 0.62 0.6\n          }\n        }\n      ]\n    }\n'
                   '    Pose {\n      translation 0.0 0 0.48\n      children [\n        Shape {\n'
                   '          appearance PBRAppearance {\n            baseColor 0.153 0.204 0.498\n            roughness 0.4\n'
                   '            metalness 0\n          }\n          geometry Box {\n            size 0.23 0.63 0.08\n          }\n'
                   '        }\n      ]\n    }\n    Pose {\n      translation -0.115 0 0.3\n      children [\n'
                   '        Shape {\n          appearance PBRAppearance {\n            baseColor 0.1 0.9 0.4\n'
                   '            emissiveColor 0.1 0.9 0.4\n            roughness 0.3\n            metalness 0\n          }\n'
                   '          geometry Box {\n            size 0.01 0.4 0.03\n          }\n          castShadows FALSE\n        }\n'
                   '      ]\n    }\n    Pose {\n      translation -0.32 0 0.004\n      children [\n        Shape {\n'
                   '          appearance PBRAppearance {\n            baseColor 0.95 0.75 0.1\n            roughness 0.6\n'
                   '            metalness 0\n          }\n          geometry Box {\n            size 0.45 0.62 0.006\n'
                   '          }\n          castShadows FALSE\n        }\n      ]\n    }\n  ]\n}'
                   % (vec(d['x'] + 0.12, d['y'], 0.0), fmt(0.0)))
    return out


# ---------------------------------------------------------------------------------- supervisors
def supervisors(site):
    # no Camera/Display devices here: they would show as overlays in the 3-D view (exportImage
    # captures the view itself)
    core = ('DEF TWIN_CORE Robot {\n  translation 0 0 -2\n  children [\n    Receiver {\n      name "receiver"\n      channel -1\n'
            '    }\n    Emitter {\n      name "emitter"\n      channel 3\n    }\n  ]\n  name "twin core"\n  controller "twin_core"\n'
            '  supervisor TRUE\n}')
    fleet = ('DEF FLEET_MANAGER Robot {\n  translation 0 0 -2.5\n  children [\n    Receiver {\n      name "receiver"\n'
             '      channel -1\n    }\n    Emitter {\n      name "emitter"\n      channel 1\n    }\n  ]\n  name "fleet manager"\n'
             '  controller "fleet_manager"\n  supervisor TRUE\n}')
    life = ('DEF LIFE Robot {\n  translation 0 0 -3\n  children [\n    Receiver {\n      name "receiver"\n      channel 3\n    }\n'
            '    Emitter {\n      name "emitter"\n      channel 3\n    }\n  ]\n  name "life"\n  controller "life"\n  supervisor TRUE\n}')
    return [core, fleet, life]


# ---------------------------------------------------------------------------------- humans
_ROLLATOR_APP = {
    'FRAME': 'PBRAppearance {\n  baseColor 0.12 0.32 0.62\n  roughness 0.35\n  metalness 0.6\n}',
    'GRIP': 'PBRAppearance {\n  baseColor 0.08 0.08 0.08\n  roughness 0.9\n  metalness 0\n}',
    'TYRE': 'PBRAppearance {\n  baseColor 0.05 0.05 0.05\n  roughness 1\n  metalness 0\n}',
    'SEAT': 'PBRAppearance {\n  baseColor 0.1 0.1 0.12\n  roughness 0.8\n  metalness 0\n}',
}
# (translation, rotation, appearance, geometry) of a simple rollator: origin on the floor between the rear
# wheels, +x forward, handle grips at z 0.92 m, y +-0.27 m (the user stands behind it)
_ROLLATOR_PARTS = [
    ('0 0.27 0.505', '1 0 0 0', 'FRAME', 'Cylinder { height 0.83 radius 0.014 subdivision 12 }'),
    ('0.27 0.26 0.4', '-0.03997 -0.9992 0 0.76619', 'FRAME', 'Cylinder { height 0.7217 radius 0.013 subdivision 12 }'),
    ('-0.01 0.27 0.92', '0 1 0 1.5708', 'GRIP', 'Cylinder { height 0.16 radius 0.02 subdivision 12 }'),
    ('0.52 0.25 0.115', '1 0 0 0', 'FRAME', 'Cylinder { height 0.05 radius 0.012 subdivision 12 }'),
    ('0 0.3 0.09', '1 0 0 1.5708', 'TYRE', 'Cylinder { height 0.035 radius 0.09 subdivision 16 }'),
    ('0.52 0.275 0.09', '1 0 0 1.5708', 'TYRE', 'Cylinder { height 0.035 radius 0.09 subdivision 16 }'),
    ('0 -0.27 0.505', '1 0 0 0', 'FRAME', 'Cylinder { height 0.83 radius 0.014 subdivision 12 }'),
    ('0.27 -0.26 0.4', '0.03997 -0.9992 0 0.76619', 'FRAME', 'Cylinder { height 0.7217 radius 0.013 subdivision 12 }'),
    ('-0.01 -0.27 0.92', '0 1 0 1.5708', 'GRIP', 'Cylinder { height 0.16 radius 0.02 subdivision 12 }'),
    ('0.52 -0.25 0.115', '1 0 0 0', 'FRAME', 'Cylinder { height 0.05 radius 0.012 subdivision 12 }'),
    ('0 -0.3 0.09', '1 0 0 1.5708', 'TYRE', 'Cylinder { height 0.035 radius 0.09 subdivision 16 }'),
    ('0.52 -0.275 0.09', '1 0 0 1.5708', 'TYRE', 'Cylinder { height 0.035 radius 0.09 subdivision 16 }'),
    ('0 0 0.58', '1 0 0 1.5708', 'FRAME', 'Cylinder { height 0.54 radius 0.012 subdivision 12 }'),
    ('0.22 0 0.6', '0 0 1 0', 'SEAT', 'Box { size 0.3 0.48 0.025 }'),
    ('0.26 0 0.32', '0 0 1 0', 'SEAT', 'Box { size 0.26 0.4 0.12 }'),
]
# stools for the people at the round tables of the ground-floor hub rooms (arch.py bakes the tables only);
# the life controller looks them up by DEF name (STOOL_<place id>) and only lets people sit where one exists.
# Upper floors get none: loose props would float in the twin's cut-away views.
STOOL_ROOM_KINDS = ('cafe', 'library', 'lounge', 'staff', 'meeting', 'hall')
STOOL_TOP = 0.46


def _app(defined, key, prefix):
    name = '%s_%s' % (prefix, key)
    if name in defined:
        return 'USE %s' % name
    defined.add(name)
    return 'DEF %s %s' % (name, _ROLLATOR_APP.get(key) or key)


def _rollator_node(def_name, x, y, z, yaw, defined):
    kids = []
    for tr, rot, app, geo in _ROLLATOR_PARTS:
        kids.append('Pose {\n  translation %s\n  rotation %s\n  children [\n    Shape {\n      appearance %s\n'
                    '      geometry %s\n      castShadows FALSE\n    }\n  ]\n}'
                    % (tr, rot, _ind(_app(defined, app, 'LIFE_ROLLATOR'), 3).lstrip(), geo))
    return ('DEF %s Pose {\n  translation %s\n  rotation 0 0 1 %s\n  children [\n%s\n  ]\n}'
            % (def_name, vec(x, y, z), fmt(yaw), _ind('\n'.join(kids), 2)))


def _stool_node(def_name, x, y, z, defined):
    if 'LIFE_STOOL_SEAT' in defined:
        seat, metal = 'USE LIFE_STOOL_SEAT', 'USE LIFE_STOOL_METAL'
    else:
        defined.add('LIFE_STOOL_SEAT')
        seat = 'DEF LIFE_STOOL_SEAT PBRAppearance {\n  baseColor 0.85 0.45 0.15\n  roughness 0.6\n  metalness 0\n}'
        metal = 'DEF LIFE_STOOL_METAL PBRAppearance {\n  baseColor 0.55 0.56 0.58\n  roughness 0.3\n  metalness 0.8\n}'
    parts = [('0 0 %s' % fmt(STOOL_TOP - 0.025), seat, 'Cylinder { height 0.05 radius 0.2 subdivision 16 }'),
             ('0 0 %s' % fmt((STOOL_TOP - 0.05) / 2), metal, 'Cylinder { height %s radius 0.025 subdivision 8 }'
              % fmt(STOOL_TOP - 0.05)),
             ('0 0 0.01', 'USE LIFE_STOOL_METAL', 'Cylinder { height 0.02 radius 0.17 subdivision 16 }')]
    kids = ['Pose {\n  translation %s\n  children [\n    Shape {\n      appearance %s\n      geometry %s\n    }\n  ]\n}'
            % (tr, _ind(app, 3).lstrip(), geo) for tr, app, geo in parts]
    return 'DEF %s Pose {\n  translation %s\n  children [\n%s\n  ]\n}' % (def_name, vec(x, y, z), _ind('\n'.join(kids), 2))


def stool_def(place_id):
    return 'STOOL_' + ''.join(ch if ch.isalnum() else '_' for ch in place_id)


def humans(site):
    global HUMAN_SPECS
    HUMAN_SPECS[:] = _human_specs(site)
    out = []
    defined = set()
    for h in HUMAN_SPECS:
        z = sm.floor_z(h['floor']) + 1.27
        extra = ('controller "<none>"\n  controllerArgs [\n    "animated"\n  ]\n  shirtColor %s\n  pantsColor %s\n'
                 '  skinColor %s\n  shoesColor 0.2 0.15 0.1' % (vec(*h['shirt']), vec(*h['pants']), vec(*h['skin'])))
        out.append(proto_instance('Pedestrian', h['start']['x'], h['start']['y'], z, h['start']['yaw'], name=h['name'],
                                  extra=extra, def_name=h['def_name']))
        if h.get('walker'):
            # parked next to the start pose; the life controller moves it with its user (DEF ROLLATOR_<id>)
            yaw = h['start']['yaw']
            out.append(_rollator_node('ROLLATOR_%s' % h['id'], h['start']['x'] + 0.6 * math.cos(yaw),
                                      h['start']['y'] + 0.6 * math.sin(yaw), sm.floor_z(h['floor']), yaw, defined))
    stools = []
    room_kind = {r.id: r.kind for r in site.rooms}
    for p in site.places:
        rid = p.get('room')
        if p['kind'] != 'chair' or not rid or ':SEAT' not in p['id'] or p['floor'] != 0:
            continue
        if room_kind.get(rid) not in STOOL_ROOM_KINDS:
            continue
        stools.append(_stool_node(stool_def(p['id']), p['x'], p['y'], sm.floor_z(p['floor']), defined))
    if stools:
        out.append('DEF LIFE_STOOLS Group {\n  children [\n%s\n  ]\n}' % _ind('\n'.join(stools), 2))
    return out


GOATS = [((-50.0, -96.0), (0.42, 0.30, 0.19)), ((-28.0, -99.0), (0.16, 0.14, 0.13)),
         ((-38.0, -105.0), (0.86, 0.82, 0.74)), ((-57.0, -95.0), (0.55, 0.44, 0.33))]


def animals(site):
    out = []
    for i, s in enumerate(site.outdoor['sheep']):
        out.append(proto_instance('Sheep', s['x'], s['y'], 0.0, i * 1.1, name='sheep %d' % (i + 1),
                                  def_name='SHEEP_%d' % (i + 1)))
    # the pasture also keeps goats (ALIA-Areal plan): smaller, darker Sheep models, animated by life as GOAT_<n>
    pasture = site.outdoor.get('pasture') or []
    for i, ((x, y), col) in enumerate(GOATS):
        if pasture and not geom.point_in_polygon((x, y), [tuple(p) for p in pasture]):
            continue
        out.append(proto_instance('Sheep', x, y, 0.0, 0.7 + i * 1.7, name='goat %d' % (i + 1), def_name='GOAT_%d' % (i + 1),
                                  extra='scale 0.78\n  color %s' % vec(*col)))
    out.append(proto_instance('Dog', -10.0, -60.0, 0.0, 0.5, name='Bello', def_name='DOG',
                              extra='color 0.55 0.38 0.2'))
    return out


def vehicles(site):
    out = []
    a = site.outdoor['roads'][0]['pts']
    yaw = math.atan2(a[1][1] - a[0][1], a[1][0] - a[0][0])
    out.append(proto_instance('MercedesBenzSprinterSimple', a[0][0], a[0][1], 0.4, yaw, name='parcel van',
                              def_name='PARCEL_VAN', extra='color 0.98 0.80 0.05'))
    cars = [('TeslaModel3Simple', (0.8, 0.1, 0.1)), ('CitroenCZeroSimple', (0.9, 0.9, 0.9)),
            ('TeslaModel3Simple', (0.1, 0.2, 0.5))]
    for i, (model, col) in enumerate(cars):
        out.append(proto_instance(model, a[0][0] + 30 * i, a[0][1] + 15 * i, 0.4, yaw, name='traffic car %d' % i,
                                  def_name='TRAFFIC_%d' % i, extra='color %s' % vec(*col)))
    out.append(proto_instance('BusSimple', a[1][0], a[1][1], 0.4, yaw + math.pi, name='bus line 41', def_name='BUS'))
    return out
