#!/usr/bin/env python3
"""Generate the ALIA campus digital-twin world.

    python generator/build_world.py

Outputs
    worlds/alia_campus.wbt         the Webots world
    worlds/meshes/*.obj            baked architecture and landscape meshes
    worlds/textures/*.png          generated textures (sky, rain, snow, signage)
    data/campus.json               the campus model for controllers and the dashboard
"""

import json
import math
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))
sys.path.insert(0, HERE)

import site_model as sm  # noqa: E402
from arch import Baker  # noqa: E402
from landscape import Landscape, proto_instance  # noqa: E402
from materials import MaterialWriter, MATERIALS, pbr, vec, fmt  # noqa: E402
from mesh import Mesh  # noqa: E402
from aliatwin import geom  # noqa: E402
import world_parts as parts  # noqa: E402

WORLD = os.path.join(ROOT, 'worlds', 'alia_campus.wbt')
MESH_DIR = os.path.join(ROOT, 'worlds', 'meshes')
CAMPUS_JSON = os.path.join(ROOT, 'data', 'campus.json')

R = 'https://raw.githubusercontent.com/cyberbotics/webots/R2025a/projects/'
PROTO_URLS = {
    'Oak': R + 'objects/trees/protos/Oak.proto',
    'Sassafras': R + 'objects/trees/protos/Sassafras.proto',
    'BigSassafras': R + 'objects/trees/protos/BigSassafras.proto',
    'Pine': R + 'objects/trees/protos/Pine.proto',
    'Cypress': R + 'objects/trees/protos/Cypress.proto',
    'Forest': R + 'objects/trees/protos/Forest.proto',
    'Pergolas': R + 'objects/garden/protos/Pergolas.proto',
    'Slide': R + 'objects/garden/protos/Slide.proto',
    'Swing': R + 'objects/garden/protos/Swing.proto',
    'Bench': R + 'objects/street_furniture/protos/Bench.proto',
    'BusStop': R + 'objects/street_furniture/protos/BusStop.proto',
    'StoneFountain': R + 'objects/street_furniture/protos/StoneFountain.proto',
    'PottedTree': R + 'objects/plants/protos/PottedTree.proto',
    'TeslaModel3Simple': R + 'vehicles/protos/tesla/TeslaModel3Simple.proto',
    'CitroenCZeroSimple': R + 'vehicles/protos/citroen/CitroenCZeroSimple.proto',
    'ToyotaPriusSimple': R + 'vehicles/protos/toyota/ToyotaPriusSimple.proto',
    'BmwX5Simple': R + 'vehicles/protos/bmw/BmwX5Simple.proto',
    'MercedesBenzSprinterSimple': R + 'vehicles/protos/mercedes_benz/MercedesBenzSprinterSimple.proto',
    'BusSimple': R + 'vehicles/protos/generic/BusSimple.proto',
    'Pedestrian': R + 'humans/pedestrian/protos/Pedestrian.proto',
    'Sheep': R + 'objects/animals/protos/Sheep.proto',
    'Dog': R + 'objects/animals/protos/Dog.proto',
    'AliaBot': '../protos/AliaBot.proto',
    'PhysicsElevator': '../protos/PhysicsElevator.proto',
}


def shape(appearance, geometry, cast_shadows=True, def_name=None):
    head = 'DEF %s ' % def_name if def_name else ''
    s = '%sShape {\n  appearance %s\n  geometry %s\n' % (head, _indent(appearance, 1).lstrip(), _indent(geometry, 1).lstrip())
    if not cast_shadows:
        s += '  castShadows FALSE\n'
    return s + '}'


def _indent(text, n):
    pad = '  ' * n
    return '\n'.join(pad + line if line else line for line in text.split('\n'))


def _subtract_rect(r, h):
    """Axis-aligned rectangle r minus rectangle h -> list of up to 4 rectangles."""
    x0, y0, x1, y1 = r
    hx0, hy0, hx1, hy1 = max(x0, h[0]), max(y0, h[1]), min(x1, h[2]), min(y1, h[3])
    if hx0 >= hx1 or hy0 >= hy1:
        return [r]
    out = []
    if hy0 > y0:
        out.append((x0, y0, x1, hy0))
    if hy1 < y1:
        out.append((x0, hy1, x1, y1))
    if hx0 > x0:
        out.append((x0, hy0, hx0, hy1))
    if hx1 < x1:
        out.append((hx1, hy0, x1, hy1))
    return out


def _split_boxes(boxes, limit=24):
    """Cut collision boxes into compact clusters of at most ``limit`` (recursive median split of their centres
    along the longer side), one static Solid each."""
    if len(boxes) <= limit:
        return [list(boxes)] if boxes else []
    xs = [b[0] for b in boxes]
    ys = [b[1] for b in boxes]
    axis = 0 if max(xs) - min(xs) >= max(ys) - min(ys) else 1
    ordered = sorted(boxes, key=lambda b: (b[axis], b[1 - axis]))
    half = len(ordered) // 2
    return _split_boxes(ordered[:half], limit) + _split_boxes(ordered[half:], limit)


def write_perspective(world, robot_names):
    """Hide the robots' screen overlays in the 3-D view (Webots keeps them in worlds/.<world>.wbproj as
    ``renderingDevicePerspectives: <robot>:<device>;<visible>;<scale>;<x>;<y>``): seven 160x96 screens stacked
    in the corner cover the HUD and end up in every screenshot and video. The screens on the robots stay."""
    path = os.path.join(os.path.dirname(world), '.' + os.path.splitext(os.path.basename(world))[0] + '.wbproj')
    lines = ['Webots Project File version R2025a']
    if os.path.exists(path):
        with open(path, encoding='utf-8') as fh:
            lines = [ln.rstrip('\n') for ln in fh if not ln.startswith('renderingDevicePerspectives:')]
    lines += ['renderingDevicePerspectives: %s:screen;0;1;0;0' % name for name in robot_names]
    # Webots marks the file hidden, and Windows refuses to open a hidden file with 'w': rewrite it in place
    with open(path, 'r+' if os.path.exists(path) else 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(lines) + '\n')
        fh.truncate()


def mesh_node(path_rel):
    return 'Mesh {\n  url [ "%s" ]\n}' % path_rel.replace('\\', '/')


# objects that should not cast shadows (cheaper, and they are mostly inside)
NO_SHADOW = {'plaster', 'floor_corridor', 'floor_care', 'floor_apartment', 'floor_common', 'floor_tile',
             'floor_kiga', 'floor_blue', 'floor_green', 'floor_tech', 'floor_robothub', 'furn_wood', 'furn_white',
             'furn_linen', 'furn_blue', 'furn_green', 'furn_orange', 'furn_metal', 'screen', 'door_leaf', 'plaza',
             'gallery', 'glass_clear', 'glass_rail', 'dome', 'window', 'grass', 'meadow', 'asphalt', 'path', 'paving',
             'road_line', 'parking_line', 'shore', 'soil', 'concrete'}


def wing_sector(x, y):
    """Building chunks: 8 polar sectors centred on the wing axes (W1 at 0 deg), hub slice included."""
    # '% 8': just below -22.5 deg, (-2e-14) % 360.0 is exactly 360.0, which made a ninth sector 's8'
    return 's%d' % (int(((math.degrees(math.atan2(y, x)) + 22.5) % 360.0) // 45.0) % 8)


def site_cell(x, y, size=40.0):
    """Outdoor chunks: a coarse grid."""
    return 'g%d_%d' % (int(math.floor(x / size)) + 50, int(math.floor(y / size)) + 50)


def write_meshes(groups, prefix, cell_of=None):
    """groups: {(level, mat): Mesh} -> {level: [(mat, relpath)]}.

    With ``cell_of`` every mesh is cut into spatial chunks (one file each): a campus-wide mesh is never
    frustum-culled, so each lidar sub-camera (8 m range) would draw the whole campus at every scan."""
    out = {}
    for (level, mat), mesh in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        if len(mesh) == 0:
            continue
        pieces = sorted(mesh.split(cell_of).items()) if cell_of else [('', mesh)]
        for cell, piece in pieces:
            fname = '%s%s_%s%s.obj' % (prefix, level, mat, '_' + cell if cell else '')
            piece.write_obj(os.path.join(MESH_DIR, fname))
            out.setdefault(level, []).append((mat, 'meshes/' + fname))
    return out


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--test', action='store_true', help='write worlds/_test_campus.wbt: snapshot controller, no machines')
    ap.add_argument('--test-controller', default='snapshot', help='controller of the test supervisor')
    ap.add_argument('--no-chunks', dest='chunks', action='store_false',
                    help='one mesh per level and material (no spatial chunks)')
    args = ap.parse_args()
    global WORLD
    if args.test:
        WORLD = os.path.join(ROOT, 'worlds', '_test_campus.wbt')
    random.seed(1)
    os.makedirs(MESH_DIR, exist_ok=True)
    for f in os.listdir(MESH_DIR):
        if f.endswith('.obj'):
            os.remove(os.path.join(MESH_DIR, f))
    site = sm.build()
    baker = Baker(site).bake()
    land = Landscape(site).build()
    mats = MaterialWriter()

    level_meshes = write_meshes(baker.meshes, 'L', wing_sector if args.chunks else None)
    site_meshes = write_meshes({('site', k): v for k, v in land.meshes.items()}, '', site_cell if args.chunks else None)
    parts.make_textures(os.path.join(ROOT, 'worlds', 'textures'))

    used_protos = set(land.proto_names) | {'StoneFountain', 'PottedTree', 'Pedestrian', 'Sheep', 'Dog',
                                           'MercedesBenzSprinterSimple', 'TeslaModel3Simple',
                                           'CitroenCZeroSimple', 'BusSimple'}
    used_protos |= {'PhysicsElevator'}
    if not args.test:
        used_protos |= {'AliaBot'}
    out = ['#VRML_SIM R2025a utf8', '']
    for name in sorted(used_protos):
        out.append('EXTERNPROTO "%s"' % PROTO_URLS[name])
    out.append('')
    out.append(parts.world_info())
    out.append(parts.viewpoint())
    out.append(parts.sky())
    out.append(parts.sun())
    out.append(parts.fog())

    # ---------------------------------------------------------------- site (always visible)
    site_shapes = []
    for mat, rel in site_meshes.get('site', []):
        site_shapes.append(shape(mats(mat), mesh_node(rel), cast_shadows=mat not in NO_SHADOW))
    # ground collision: one slab with holes under the elevator shafts (the cabins must not touch it)
    g = site.outdoor['ground']
    rects = [(g['xmin'], g['ymin'], g['xmax'], g['ymax'])]
    for e in site.elevators:
        hole = (e['x'] - 1.75, e['y'] - 1.75, e['x'] + 1.75, e['y'] + 1.75)
        rects = [piece for r in rects for piece in _subtract_rect(r, hole)]
    ground_boxes = []
    for (x0, y0, x1, y1) in rects:
        ground_boxes.append('Pose {\n  translation %s\n  children [\n    Box {\n      size %s\n    }\n  ]\n}'
                            % (vec((x0 + x1) / 2, (y0 + y1) / 2, -0.5), vec(x1 - x0, y1 - y0, 1.0)))
    # The holes are axis-aligned, the shafts are turned by 22.5 deg: without these boxes the hole reached past
    # the landing door and robots tipped into it while boarding. Fill the hole again around the shaft
    # footprint, in the elevator's own frame (PhysicsElevator: front = -y, sideGap/backGap 0.05, sill gap).
    for e in site.elevators:
        th = e['angle'] + math.pi / 2
        c, s = math.cos(th), math.sin(th)
        sx0, sx1 = -(sm.CABIN_W / 2 + 0.05), sm.CABIN_W / 2 + 0.05
        sy0, sy1 = -(sm.CABIN_D / 2 + sm.SILL_GAP), sm.CABIN_D / 2 + 0.05
        ext = 2.6                                   # covers the 3.5 m square hole in any orientation
        for (ax, bx, ay, by) in ((-ext, ext, -ext, sy0 - 0.002), (-ext, ext, sy1 + 0.03, ext),
                                 (-ext, sx0 - 0.03, sy0 - 0.002, sy1 + 0.03), (sx1 + 0.03, ext, sy0 - 0.002, sy1 + 0.03)):
            lx, ly = (ax + bx) / 2, (ay + by) / 2
            ground_boxes.append('Pose {\n  translation %s\n  rotation 0 0 1 %s\n  children [\n    Box {\n      size %s\n'
                                '    }\n  ]\n}' % (vec(e['x'] + c * lx - s * ly, e['y'] + s * lx + c * ly, -0.5), fmt(th),
                                                  vec(bx - ax, by - ay, 1.0)))
    out.append('DEF GROUND Solid {\n  children [\n%s\n  ]\n  name "ALIA-Areal ground"\n  contactMaterial "floor"\n'
               '  boundingObject Group {\n    children [\n%s\n    ]\n  }\n  locked TRUE\n}'
               % (_indent('\n'.join(site_shapes), 2), _indent('\n'.join(ground_boxes), 3)))
    # pond water: its own node so twin_core can raise it after heavy rain
    water = Mesh('pond')
    water.polygon(land.pond_poly, 0.0, True, uv=0.2)
    out.append('DEF POND_WATER Pose {\n  translation 0 0 0.03\n  children [\n%s\n  ]\n}'
               % _indent(shape(mats('water'), water.to_ifs(''), cast_shadows=False), 2))

    # ---------------------------------------------------------------- building levels
    for level in (0, 1, 2, 3):
        kids = []
        for mat, rel in level_meshes.get(level, []):
            kids.append(shape(mats(mat), mesh_node(rel), cast_shadows=mat not in NO_SHADOW))
        for (lvl, room), pane in sorted(baker.windows.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
            if lvl != level or len(pane) == 0:
                continue
            if room:
                app = mats('window', override={'def': 'WIN_' + room.replace('-', '_')})
            else:
                app = mats('window')
            kids.append(shape(app, pane.to_ifs(''), cast_shadows=False))
        kids += parts.smart_doors(site, level, mats)
        if level == 0:
            # the stations USE MAT_FURN_WHITE, which the furniture meshes of level 0 have defined above
            assert 'furn_white' in mats.defined
            kids += parts.dock_stations(site)
        out.append('DEF LEVEL_%d Pose {\n  children [\n%s\n  ]\n}' % (level, _indent('\n'.join(kids), 2)))

    # ---------------------------------------------------------------- collisions
    # Many small static Solids instead of one per floor: ODE tests a robot against every primitive of a Solid
    # whose bounding box it touches, so one floor-sized Solid made the physics step grow with the whole building.
    for f in sm.FLOORS:
        for i, cluster in enumerate(_split_boxes(baker.collision[f])):
            boxes = []
            for (cx, cy, cz, sx, sy, sz, yaw) in cluster:
                boxes.append('Pose {\n  translation %s\n  rotation 0 0 1 %s\n  children [\n    Box {\n      size %s\n'
                             '    }\n  ]\n}' % (vec(cx, cy, cz), fmt(yaw), vec(max(sx, 0.01), max(sy, 0.01), max(sz, 0.01))))
            out.append('DEF COLLIDER_F%d_%02d Solid {\n  name "collider F%d-%02d"\n  contactMaterial "floor"\n'
                       '  boundingObject Group {\n    children [\n%s\n    ]\n  }\n  locked TRUE\n}'
                       % (f, i, f, i, _indent('\n'.join(boxes), 3)))

    # ---------------------------------------------------------------- landscape PROTOs and lights
    out += land.protos
    out.append(parts.plaza_protos(site))
    out.append(parts.street_lamps(land.lamps, mats))
    out.append(parts.weather_station(site, mats))
    out.append(parts.flags(getattr(land, 'flagpoles', []), mats))
    out.append(parts.night_lights(site))
    out.append(parts.effects(mats))

    # ---------------------------------------------------------------- machines, people, animals
    if args.test:
        out.append(parts.elevators(site))
        if args.test_controller == 'twin_core':
            out += parts.supervisors(site)[:1]
        else:
            out.append('DEF TWIN_CORE Robot {\n  name "snapshot"\n  controller "%s"\n  supervisor TRUE\n}'
                       % args.test_controller)
        out += parts.humans(site)
        out += parts.animals(site)
        out += parts.vehicles(site)
    else:
        out.append(parts.elevators(site))
        out += parts.robots(site)
        out += parts.supervisors(site)
        out += parts.humans(site)
        out += parts.animals(site)
        out += parts.vehicles(site)

    os.makedirs(os.path.dirname(WORLD), exist_ok=True)
    with open(WORLD, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(out) + '\n')
    write_perspective(WORLD, [s['name'] for s in parts.ROBOT_SPECS] + ['ALIA-R1'])

    data = sm.to_json(site)
    data['levels'] = {str(k): 'LEVEL_%d' % k for k in (0, 1, 2, 3)}
    data['window_defs'] = sorted('WIN_' + r.replace('-', '_') for (lvl, r) in baker.windows if r)
    data['lamps'] = [[round(x, 2), round(y, 2), z] for x, y, z in land.lamps]
    data['robots'] = parts.ROBOT_SPECS
    data['humans'] = parts.HUMAN_SPECS
    data['generated_by'] = 'generator/build_world.py'
    os.makedirs(os.path.dirname(CAMPUS_JSON), exist_ok=True)
    with open(CAMPUS_JSON, 'w', encoding='utf-8') as fh:
        json.dump(data, fh, indent=1)
    n_faces = sum(len(m) for m in baker.meshes.values()) + sum(len(m) for m in land.meshes.values())
    size = os.path.getsize(WORLD) / 1e6
    print('world: %s (%.1f MB), %d mesh files, %d faces, %d rooms, %d nav nodes, %d windows groups, %d collider boxes'
          % (os.path.relpath(WORLD, ROOT), size, len(os.listdir(MESH_DIR)), n_faces, len(site.rooms),
             len(site.nav.nodes), len(baker.windows), sum(len(v) for v in baker.collision.values())))


if __name__ == '__main__':
    main()
