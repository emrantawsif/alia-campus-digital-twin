"""Material library of the campus world.

Each material becomes one ``DEF MAT_<KEY> PBRAppearance`` the first time it is written and a
``USE MAT_<KEY>`` afterwards, so twin_core can restyle a whole material at runtime (wet paving,
snow on roofs, glowing atrium fins at night) by changing one node.
"""

# Webots R2025a resolves webots:// to the local installation, which (on a default Windows install)
# holds no textures: they are fetched from the release on GitHub and cached on first use.
WEBOTS_ASSETS = 'https://raw.githubusercontent.com/cyberbotics/webots/R2025a/projects/'
TEX = WEBOTS_ASSETS + 'appearances/protos/textures/'


def _t(name, kind):
    return TEX + '%s/%s_%s.jpg' % (name, name, kind)


# key: dict(color, rough, metal, tex (folder name or None), uv (TextureTransform scale), transparency,
#           emissive, normal (bool: use normal map), ibl)
MATERIALS = {
    # architecture
    'plaster': dict(color=(0.95, 0.94, 0.90), rough=0.92),
    'plaster_warm': dict(color=(0.97, 0.93, 0.86), rough=0.92),
    'wood': dict(color=(1.0, 0.86, 0.68), rough=0.75, tex='rough_pine', uv=(0.5, 0.5), normal=True),
    'wood_dark': dict(color=(0.62, 0.48, 0.36), rough=0.75, tex='rough_pine', uv=(0.5, 0.5), normal=True),
    'stone': dict(color=(0.80, 0.79, 0.76), rough=0.9, tex='formed_concrete', uv=(0.35, 0.35), normal=True),
    'red': dict(color=(0.70, 0.17, 0.14), rough=0.6),
    'glass_facade': dict(color=(0.86, 0.88, 0.90), rough=0.5),
    'concrete': dict(color=(0.72, 0.71, 0.69), rough=0.95, tex='formed_concrete', uv=(0.4, 0.4)),
    'green_roof': dict(color=(0.72, 0.80, 0.55), rough=1.0, texpath=TEX + 'grass/grass_mossy_base_color.jpg',
                       uv=(0.25, 0.25)),
    'deck': dict(color=(0.86, 0.70, 0.52), rough=0.7, tex='varnished_pine', uv=(0.6, 0.6)),
    'plaza': dict(color=(0.86, 0.82, 0.76), rough=0.45),
    'gallery': dict(color=(0.91, 0.89, 0.85), rough=0.5),
    'canopy': dict(color=(0.62, 0.64, 0.68), rough=0.4, metal=0.5),
    'steel': dict(color=(0.62, 0.64, 0.68), rough=0.35, metal=0.85),
    'steel_dark': dict(color=(0.20, 0.21, 0.23), rough=0.4, metal=0.7),
    'glass_clear': dict(color=(0.80, 0.90, 0.95), rough=0.05, metal=0.1, transparency=0.78),
    'glass_rail': dict(color=(0.70, 0.85, 0.92), rough=0.05, metal=0.1, transparency=0.7),
    'dome': dict(color=(0.78, 0.90, 0.96), rough=0.04, metal=0.2, transparency=0.72),
    'window': dict(color=(0.30, 0.38, 0.44), rough=0.08, metal=0.35, transparency=0.35),
    'pv': dict(color=(0.30, 0.34, 0.50), rough=0.2, metal=0.4, texpath=TEX + 'solar_cell/solar_cell_base_color.jpg',
               uv=(0.5, 0.5)),
    'door_leaf': dict(color=(0.83, 0.71, 0.56), rough=0.6),
    # floors (room finishes)
    'floor_corridor': dict(color=(0.86, 0.86, 0.83), rough=0.45),
    'floor_care': dict(color=(0.86, 0.74, 0.58), rough=0.6, texpath=TEX +
                       'parquetry/light_strip_parquetry_base_color.jpg', uv=(0.5, 0.5)),
    'floor_apartment': dict(color=(0.74, 0.60, 0.46), rough=0.6, texpath=TEX +
                            'parquetry/light_strip_parquetry_base_color.jpg', uv=(0.5, 0.5)),
    'floor_common': dict(color=(0.93, 0.80, 0.62), rough=0.55, texpath=TEX +
                         'parquetry/light_strip_parquetry_base_color.jpg', uv=(0.5, 0.5)),
    'floor_tile': dict(color=(0.88, 0.88, 0.86), rough=0.4, texpath=TEX + 'cement_tiles/cement_tiles_base_color.jpg',
                       uv=(0.5, 0.5)),
    'floor_kiga': dict(color=(0.98, 0.80, 0.55), rough=0.5),
    'floor_blue': dict(color=(0.70, 0.80, 0.90), rough=0.5),
    'floor_green': dict(color=(0.74, 0.86, 0.74), rough=0.5),
    'floor_tech': dict(color=(0.60, 0.62, 0.64), rough=0.7),
    'floor_robothub': dict(color=(0.32, 0.36, 0.42), rough=0.5),
    # furniture
    'furn_wood': dict(color=(0.78, 0.60, 0.42), rough=0.6),
    'furn_white': dict(color=(0.94, 0.94, 0.93), rough=0.5),
    'furn_linen': dict(color=(0.97, 0.97, 0.98), rough=0.9),
    'furn_blue': dict(color=(0.24, 0.40, 0.62), rough=0.9),
    'furn_green': dict(color=(0.36, 0.56, 0.40), rough=0.9),
    'furn_orange': dict(color=(0.93, 0.55, 0.25), rough=0.8),
    'furn_metal': dict(color=(0.35, 0.36, 0.38), rough=0.4, metal=0.6),
    'screen': dict(color=(0.05, 0.08, 0.12), rough=0.2, emissive=(0.10, 0.30, 0.55)),
    'plant': dict(color=(0.25, 0.52, 0.22), rough=0.9),
    'awning_red': dict(color=(0.85, 0.22, 0.20), rough=0.8),
    'awning_yellow': dict(color=(0.95, 0.78, 0.25), rough=0.8),
    'awning_blue': dict(color=(0.20, 0.45, 0.75), rough=0.8),
    # landscape
    'grass': dict(color=(0.74, 0.80, 0.62), rough=1.0, texpath=TEX + 'grass/grass_maintained_base_color.jpg',
                  uv=(0.12, 0.12)),
    'meadow': dict(color=(0.86, 0.88, 0.62), rough=1.0, texpath=TEX + 'grass/grass_prickly_base_color.jpg',
                   uv=(0.2, 0.2)),
    'asphalt': dict(color=(0.85, 0.85, 0.85), rough=0.85, texpath=TEX + 'asphalt/asphalt_base_color.jpg',
                    uv=(0.15, 0.15)),
    'path': dict(color=(0.93, 0.88, 0.78), rough=0.85, texpath=TEX + 'sandy_ground/sandy_ground_base_color.jpg',
                 uv=(0.3, 0.3)),
    'paving': dict(color=(0.80, 0.78, 0.74), rough=0.75),
    'road_line': dict(color=(0.95, 0.95, 0.92), rough=0.6),
    'water': dict(color=(0.16, 0.32, 0.40), rough=0.03, metal=0.25, transparency=0.12),
    'shore': dict(color=(0.55, 0.47, 0.36), rough=1.0),
    'fence_wood': dict(color=(0.55, 0.40, 0.26), rough=0.8),
    'house': dict(color=(0.97, 0.97, 0.96), rough=0.9),
    'house_roof': dict(color=(0.86, 0.86, 0.86), rough=0.9),
    'market': dict(color=(0.90, 0.90, 0.92), rough=0.6),
    'sign_yellow': dict(color=(1.0, 0.85, 0.10), rough=0.4, emissive=(0.25, 0.2, 0.0)),
    'lamp_head': dict(color=(1.0, 0.95, 0.85), rough=0.3, emissive=(0.0, 0.0, 0.0)),
    'parking_line': dict(color=(0.95, 0.95, 0.95), rough=0.6),
    'locker': dict(color=(0.98, 0.80, 0.10), rough=0.4),
    'soil': dict(color=(0.45, 0.33, 0.24), rough=1.0),
    'flowers_pink': dict(color=(0.95, 0.45, 0.70), rough=0.9),
    'flowers_purple': dict(color=(0.60, 0.45, 0.85), rough=0.9),
    'flowers_yellow': dict(color=(0.98, 0.85, 0.30), rough=0.9),
}

# rainbow fins of the atrium (the colourful vertical stripes of the Marktplatz in the rendering)
FIN_COLORS = [(0.91, 0.22, 0.22), (0.97, 0.52, 0.18), (0.98, 0.80, 0.20), (0.55, 0.78, 0.25),
              (0.18, 0.66, 0.55), (0.20, 0.55, 0.85), (0.40, 0.36, 0.80), (0.78, 0.32, 0.70)]
for i, c in enumerate(FIN_COLORS):
    MATERIALS['fin%d' % i] = dict(color=c, rough=0.35, metal=0.1)

# which floor material each room kind uses
FLOOR_OF_KIND = {
    'care': 'floor_care', 'apartment': 'floor_apartment', 'lab_apartment': 'floor_apartment', 'daycare': 'floor_common',
    'kiga': 'floor_kiga', 'seminar': 'floor_blue', 'common': 'floor_common', 'wing_supply': 'floor_tile',
    'robot_hub': 'floor_robothub', 'store': 'floor_tech', 'pharmacy': 'floor_tile', 'doctor': 'floor_tile',
    'cafe': 'floor_common', 'hairdresser': 'floor_tile', 'physio': 'floor_green', 'stairs': 'floor_tech',
    'hall': 'floor_common', 'foyer': 'plaza', 'kitchen': 'floor_tile', 'laundry': 'floor_tile', 'nurse': 'floor_blue',
    'office': 'floor_corridor', 'supply': 'floor_tech', 'staff': 'floor_common', 'library': 'floor_apartment',
    'therapy': 'floor_green', 'gym': 'floor_green', 'meeting': 'floor_common', 'guest': 'floor_apartment',
    'lounge': 'floor_common', 'control': 'floor_blue', 'quiet': 'floor_care', 'tech': 'floor_tech',
    'corridor': 'floor_corridor',
}

FACADE_OF = {'wood': 'wood', 'wood_dark': 'wood_dark', 'stone': 'stone', 'red': 'red', 'glass': 'glass_facade'}


def fmt(v):
    s = ('%.4f' % v).rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s


def vec(*vs):
    return ' '.join(fmt(v) for v in vs)


class MaterialWriter:
    """Writes each material once as DEF and as USE afterwards."""

    def __init__(self):
        self.defined = set()

    def __call__(self, key, override=None):
        name = 'MAT_' + key.upper()
        if key in self.defined and override is None:
            return 'USE ' + name
        m = dict(MATERIALS[key])
        if override:
            m.update(override)
            name = override.get('def', name)
        else:
            self.defined.add(key)
        return 'DEF %s %s' % (name, pbr(m))


def pbr(m):
    parts = ['PBRAppearance {', '  baseColor %s' % vec(*m['color']), '  roughness %s' % fmt(m.get('rough', 0.8)),
             '  metalness %s' % fmt(m.get('metal', 0.0))]
    tex = m.get('texpath')
    if tex is None and m.get('tex'):
        tex = _t(m['tex'], 'base_color')
    if tex:
        parts.append('  baseColorMap ImageTexture { url [ "%s" ] filtering 5 }' % tex)
        if m.get('normal') and m.get('tex'):
            parts.append('  normalMap ImageTexture { url [ "%s" ] filtering 5 }' % _t(m['tex'], 'normal'))
    if m.get('uv') and tex:
        parts.append('  textureTransform TextureTransform { scale %s }' % vec(*m['uv']))
    if m.get('transparency'):
        parts.append('  transparency %s' % fmt(m['transparency']))
    if m.get('emissive'):
        parts.append('  emissiveColor %s' % vec(*m['emissive']))
        parts.append('  emissiveIntensity %s' % fmt(m.get('emissive_intensity', 1.0)))
    parts.append('}')
    return '\n'.join(parts)
