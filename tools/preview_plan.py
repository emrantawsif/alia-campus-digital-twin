"""Render the campus model as an HTML page of SVG floor plans (for checking the layout).

    python tools/preview_plan.py            -> data/plan_preview.html
"""

import html
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'generator'))
sys.path.insert(0, os.path.join(ROOT, 'libraries', 'python'))

import site_model as sm  # noqa: E402

COLORS = {
    'care': '#f3e3c8', 'apartment': '#e9dcc4', 'lab_apartment': '#d9e6f5', 'daycare': '#f6e7b8', 'kiga': '#f8d2c4',
    'seminar': '#e6e0f2', 'common': '#fbd9a8', 'wing_supply': '#d6d6d6', 'robot_hub': '#bfe3cf', 'store': '#d9d4c7',
    'pharmacy': '#f5c6c6', 'doctor': '#f9dede', 'cafe': '#fde3a7', 'hairdresser': '#f2d6ea', 'physio': '#d7eedf',
    'stairs': '#9aa3ad', 'hall': '#e1e6f9', 'foyer': '#e8f1f8', 'kitchen': '#fcd5a5', 'laundry': '#d4e4f7',
    'nurse': '#c9ecf2', 'office': '#e4e4e4', 'supply': '#dcdcdc', 'staff': '#e8e2d6', 'library': '#efe3c9',
    'therapy': '#d8efe2', 'gym': '#d1ecd5', 'meeting': '#eadff0', 'guest': '#f0e6d8', 'lounge': '#f7e1bf',
    'control': '#c8d5f2', 'quiet': '#e9eef3', 'tech': '#cfcfcf', 'corridor': '#f7f7f4',
}


def svg_floor(site, f, scale=7.0, size=760):
    cx = cy = size / 2

    def P(p):
        return '%.1f,%.1f' % (cx + p[0] * scale, cy - p[1] * scale)

    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" style="background:#eef3ea">' % (size, size)]
    # footprints
    for (zone, fl), poly in site.footprints.items():
        if fl == f:
            out.append('<polygon points="%s" fill="#ffffff" stroke="#999" stroke-width="0.5"/>' % ' '.join(P(p) for p in poly))
    for c in site.corridors:
        if c['floor'] == f:
            out.append('<polygon points="%s" fill="%s" stroke="none"/>' % (' '.join(P(p) for p in c['poly']), COLORS['corridor']))
    for r in site.rooms:
        if r.floor != f:
            continue
        col = COLORS.get(r.kind, '#ddd')
        out.append('<polygon points="%s" fill="%s" stroke="#bbb" stroke-width="0.4"><title>%s %s (%s)</title></polygon>'
                   % (' '.join(P(p) for p in r.poly), col, html.escape(r.id), html.escape(r.name_en), r.kind))
    for w in site.walls:
        if w.floor != f and not (w.kind in ('parapet', 'rail') and w.floor == f):
            continue
        col = {'ext': '#5a4a3a', 'int': '#777', 'glass': '#5aa0d0', 'rail': '#7fb7da', 'parapet': '#b08f6a'}[w.kind]
        sw = max(1.0, w.thick * scale)
        # draw solid parts between openings
        L = w.length
        cuts = sorted((o.t0, o.t1, o.kind) for o in w.openings)
        t = 0.0
        segs = []
        for t0, t1, k in cuts:
            if t0 > t:
                segs.append((t, t0, 'solid'))
            segs.append((t0, t1, k))
            t = t1
        if t < L:
            segs.append((t, L, 'solid'))
        for t0, t1, k in segs:
            a = w.point_at(t0)
            b = w.point_at(t1)
            if k == 'solid':
                out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="%.1f"/>'
                           % (cx + a[0] * scale, cy - a[1] * scale, cx + b[0] * scale, cy - b[1] * scale, col, sw))
            elif k == 'window':
                out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#58b4e8" stroke-width="%.1f"/>'
                           % (cx + a[0] * scale, cy - a[1] * scale, cx + b[0] * scale, cy - b[1] * scale, max(1.0, sw * 0.6)))
            elif k == 'smartdoor':
                out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#e0218a" stroke-width="2.5"/>'
                           % (cx + a[0] * scale, cy - a[1] * scale, cx + b[0] * scale, cy - b[1] * scale))
    # nav
    nodes = site.nav.nodes
    for e in site.nav.edges:
        a, b = nodes[e['a']], nodes[e['b']]
        if a['floor'] != f or b['floor'] != f:
            continue
        col = {'ring': '#2a6', 'corridor': '#2a6', 'door': '#c60', 'spur': '#d33', 'room': '#36c',
               'elevator_door': '#a0f', 'outdoor': '#480'}.get(e['kind'], '#888')
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="0.9" opacity="0.8"/>'
                   % (cx + a['x'] * scale, cy - a['y'] * scale, cx + b['x'] * scale, cy - b['y'] * scale, col))
    for n in nodes.values():
        if n['floor'] != f:
            continue
        r = 2.4 if n['kind'] in ('dock', 'poi', 'elevator_cabin') else 1.3
        col = {'dock': '#0a0', 'poi': '#f80', 'elevator_cabin': '#a0f', 'elevator_landing': '#a0f',
               'door': '#d33'}.get(n['kind'], '#164')
        out.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="%s"><title>%s</title></circle>'
                   % (cx + n['x'] * scale, cy - n['y'] * scale, r, col, html.escape(n['id'])))
    for e in site.elevators:
        fr = sm.Frame(e['angle'])
        pts = [fr.to_world(sm.ELEVATOR_R + du, dv) for du, dv in
               ((-1.0, -0.95), (1.0, -0.95), (1.0, 0.95), (-1.0, 0.95))]
        out.append('<polygon points="%s" fill="none" stroke="#a0f" stroke-width="1.5"/>' % ' '.join(P(p) for p in pts))
    for fu in site.furniture:
        if fu.get('level', 0) != f or 'x' not in fu:
            continue
        out.append('<rect x="%.1f" y="%.1f" width="3" height="3" fill="#8b6b4a" opacity="0.6"><title>%s</title></rect>'
                   % (cx + fu['x'] * scale - 1.5, cy - fu['y'] * scale - 1.5, fu['kind']))
    out.append('<text x="10" y="20" font-family="sans-serif" font-size="14">Floor %d - %s</text>' % (f, sm.FLOOR_NAMES[f]))
    out.append('</svg>')
    return '\n'.join(out)


def svg_site(site, scale=1.7, size=760):
    cx, cy = size / 2, size / 2 - 40

    def P(p):
        return '%.1f,%.1f' % (cx + p[0] * scale, cy - p[1] * scale)

    o = site.outdoor
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" style="background:#cfe3b9">' % (size, size)]
    for fz in o['forest']:
        out.append('<polygon points="%s" fill="#3d6b3a" opacity="0.6"/>' % ' '.join(P(p) for p in fz['poly']))
    for rd in o['roads']:
        a, b = rd['pts']
        out.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="#555" stroke-width="%.1f"/>'
                   % (cx + a[0] * scale, cy - a[1] * scale, cx + b[0] * scale, cy - b[1] * scale, rd['width'] * scale))
    out.append('<polygon points="%s" fill="none" stroke="#fff" stroke-dasharray="4 3"/>' % ' '.join(P(p) for p in o['site']))
    for name, pts in o['paths'].items():
        out.append('<polyline points="%s" fill="none" stroke="#e8dcc0" stroke-width="%.1f"/>'
                   % (' '.join(P(p) for p in pts), 2.4 * scale))
    pd = o['pond']
    out.append('<ellipse cx="%.1f" cy="%.1f" rx="%.1f" ry="%.1f" fill="#4a90c0" transform="rotate(%.1f %.1f %.1f)"/>'
               % (cx + pd['cx'] * scale, cy - pd['cy'] * scale, pd['rx'] * scale, pd['ry'] * scale,
                  -math.degrees(pd['angle']), cx + pd['cx'] * scale, cy - pd['cy'] * scale))
    out.append('<polygon points="%s" fill="#a7c97f" stroke="#7a5" stroke-width="1"/>' % ' '.join(P(p) for p in o['pasture']))
    for (zone, f), poly in site.footprints.items():
        if f == 0:
            out.append('<polygon points="%s" fill="#d9c6a5" stroke="#6b5a45" stroke-width="0.8"/>' % ' '.join(P(p) for p in poly))
    for t in o['trees']:
        out.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="#2f5d2c" opacity="0.8"/>' % (cx + t['x'] * scale, cy - t['y'] * scale, 3 * scale))
    for h in o['houses']:
        out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#fafafa" stroke="#999" transform="rotate(%.1f %.1f %.1f)"/>'
                   % (cx + (h['x'] - h['w'] / 2) * scale, cy - (h['y'] + h['d'] / 2) * scale, h['w'] * scale, h['d'] * scale,
                      -math.degrees(h['yaw']), cx + h['x'] * scale, cy - h['y'] * scale))
    for key in ('parcel_station', 'bus_stop', 'weather_station', 'assembly_point', 'shelter'):
        p = o[key]
        out.append('<circle cx="%.1f" cy="%.1f" r="4" fill="#e33"><title>%s</title></circle>' % (cx + p['x'] * scale, cy - p['y'] * scale, key))
    for key in ('sensory_garden', 'playground'):
        p = o[key]
        out.append('<circle cx="%.1f" cy="%.1f" r="%.1f" fill="none" stroke="#c39" stroke-width="2"><title>%s</title></circle>'
                   % (cx + p['cx'] * scale, cy - p['cy'] * scale, p['r'] * scale, key))
    pk = o['parking']
    out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#888" transform="rotate(%.1f %.1f %.1f)"/>'
               % (cx + (pk['cx'] - pk['w'] / 2) * scale, cy - (pk['cy'] + pk['h'] / 2) * scale, pk['w'] * scale, pk['h'] * scale,
                  -math.degrees(pk['angle']), cx + pk['cx'] * scale, cy - pk['cy'] * scale))
    sp = o['supermarket']
    out.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="#bbb" transform="rotate(%.1f %.1f %.1f)"/>'
               % (cx + (sp['x'] - sp['w'] / 2) * scale, cy - (sp['y'] + sp['d'] / 2) * scale, sp['w'] * scale, sp['d'] * scale,
                  -math.degrees(sp['yaw']), cx + sp['x'] * scale, cy - sp['y'] * scale))
    out.append('<text x="10" y="20" font-family="sans-serif" font-size="14">Site plan</text></svg>')
    return '\n'.join(out)


def main():
    site = sm.build()
    parts = ['<!doctype html><meta charset="utf-8"><title>ALIA plan preview</title>',
             '<body style="font-family:sans-serif;margin:8px;background:#fff">',
             '<div style="display:flex;flex-wrap:wrap;gap:8px">']
    parts.append(svg_site(site))
    for f in sm.FLOORS:
        parts.append(svg_floor(site, f))
    for f in sm.FLOORS:
        parts.append(svg_floor(site, f, scale=24.0, size=1300))
    parts.append('</div></body>')
    out = os.path.join(ROOT, 'data', 'plan_preview.html')
    with open(out, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(parts))
    print('wrote', out)


if __name__ == '__main__':
    main()
