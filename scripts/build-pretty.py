"""Blender (background) step of scripts/build-3d.py: assemble site/board/models/robot.glb.

blender -b --factory-startup -P scripts/build-pretty.py -- board.glb parts.obj parts.json robot.glb

  board.glb   KiCad export (node names = part refs; kept so the viewer can pick parts)
  parts.obj   case, J2, micro:bit and extra parts in board-frame mm (o = object name, usemtl = material key)
  parts.json  {"objects": {name: {"group", "smooth"}}, "colors": {material key: [r, g, b] 0-255}}

  parts.json "screws": [{x, y, z (head seat), dir (head direction, default +Z), size, length, group}] from build-3d.py's hole search

Output nodes (glTF root): board (KiCad parts + J2), microbit, case-body, case-lid, case-other, case-frame,
screws (screws-board, screws-body, ...: ISO 7380 button heads on flat washers, one shared mesh per size/length).
Y-up metres like the KiCad export, Draco compressed.
"""
import json
import math
import os
import sys

import bmesh
import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index('--') + 1:]
BOARD, PARTS, MANIFEST, OUT = argv[:4]


def srgb(h):
    """'#rrggbb' or (r, g, b) 0-255 -> linear RGBA for Principled BSDF."""
    if isinstance(h, str):
        h = h.lstrip('#')
        h = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    lin = [(c / 255) / 12.92 if c / 255 <= 0.04045 else ((c / 255 + 0.055) / 1.055) ** 2.4 for c in h]
    return (*lin, 1.0)


# Material key -> look. colour sRGB; rough/metal 0-1; coat = clearcoat weight.
STYLE = {
    'case_body': {'color': '#1d1d1f', 'rough': 0.55, 'coat': 0.15, 'coat_rough': 0.35},
    'case_lid': {'color': '#1d1d1f', 'rough': 0.55, 'coat': 0.15, 'coat_rough': 0.35},
    'case_frame': {'color': '#2a2a2d', 'rough': 0.55},
    'screw': {'color': '#c4c6ca', 'rough': 0.32, 'metal': 1},
    'metal': {'color': '#c9c9c9', 'rough': 0.3, 'metal': 1},
    'gold': {'color': '#d8b25c', 'rough': 0.28, 'metal': 1},
    'j2_housing': {'color': '#1a1a1a', 'rough': 0.5},
    'pcb_black': {'color': '#161616', 'rough': 0.6, 'coat': 0.3, 'coat_rough': 0.4},
    'black_plastic': {'color': '#1b1b1b', 'rough': 0.45},
    'component': {'color': '#2b2b2b', 'rough': 0.45},
    'silk': {'color': '#3b3b3b', 'rough': 0.6},
    'led': {'color': '#f3f1ea', 'rough': 0.25},
    'jst_white': {'color': '#ece6d8', 'rough': 0.5},
}
LIGHT_LID = {'rough': 0.42, 'coat': 0.0}   # satin finish when the Fusion lid colour is light


def make_material(key, colors):
    st = dict(STYLE.get(key) or {})
    if key.startswith('plastic_'):            # other Fusion colours: plain satin plastic
        st = {'color': tuple(int(x) for x in key.split('_')[1:4]), 'rough': 0.5}
    if key in colors and key != 'case_lid':
        st['color'] = tuple(colors[key])
    if not st:
        st = {'color': '#808080', 'rough': 0.5}
    mat = bpy.data.materials.new('m_' + key)
    bsdf = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = srgb(st['color'])
    bsdf.inputs['Roughness'].default_value = st.get('rough', 0.5)
    bsdf.inputs['Metallic'].default_value = st.get('metal', 0)
    if st.get('coat'):
        bsdf.inputs['Coat Weight'].default_value = st['coat']
        bsdf.inputs['Coat Roughness'].default_value = st.get('coat_rough', 0.3)
    return mat


def group(name, cache={}):
    if name not in cache:
        o = bpy.data.objects.new(name, None)
        bpy.context.scene.collection.objects.link(o)
        cache[name] = o
    return cache[name]


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    man = json.load(open(MANIFEST))
    colors = man.get('colors', {})

    # KiCad board: keep its node names (refs) and materials.
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=BOARD)
    board = [o for o in bpy.data.objects if o not in before]
    g = group('board')
    for o in board:
        if o.parent is None:
            o.parent = g
    for m in bpy.data.materials:              # KiCad metals look like chrome; tone them down a little
        b = next((n for n in m.node_tree.nodes if n.type == 'BSDF_PRINCIPLED'), None) if m.node_tree else None
        if b and b.inputs['Roughness'].default_value < 0.25:
            b.inputs['Roughness'].default_value = 0.25
    refs = [o.name for o in board if o.type == 'MESH' and o.name[:1].isalpha() and o.name[-1:].isdigit()]
    print('  board: %d objects, e.g. %s' % (len(board), ', '.join(sorted(refs)[:8])))

    # Case, J2, micro:bit, extras.
    before = set(bpy.data.objects)
    bpy.ops.wm.obj_import(filepath=PARTS, forward_axis='Y', up_axis='Z', global_scale=0.001,
                          use_split_objects=True, use_split_groups=False)
    mats = {}
    for o in [o for o in bpy.data.objects if o not in before]:
        info = man['objects'].get(o.name)
        if info is None:
            print('  unexpected object ' + o.name)
            continue
        if o.name == info['group']:
            o.name = o.name + '-mesh'          # the group node gets the plain name
        me = o.data
        for i, slot in enumerate(me.materials):
            key = slot.name.split('.')[0] if slot else 'component'
            if key not in mats:
                mats[key] = make_material(key, colors)
            me.materials[i] = mats[key]
        if info.get('smooth'):
            bm = bmesh.new()                   # mesher output can have flipped faces: make them consistent
            bm.from_mesh(me)
            bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
            bm.to_mesh(me)
            bm.free()
            me.shade_smooth()
            me.set_sharp_from_angle(angle=math.radians(32))
            flat_faces(me, ('pcb_black',))
        o.parent = group(info['group'])
        print('  %-14s -> %-10s %7d tris, %s' % (o.name, info['group'], sum(len(p.vertices) - 2 for p in me.polygons),
                                                ', '.join(sorted(mats_of(me)))))

    # A lid with a chosen Fusion colour keeps it (light colours get a satin finish); otherwise house black.
    if 'case_lid' in mats and 'case_lid' in colors:
        rgb = colors['case_lid']
        b = next(n for n in mats['case_lid'].node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
        b.inputs['Base Color'].default_value = srgb(rgb)
        if sum(rgb) / 3 > 90:
            b.inputs['Roughness'].default_value = LIGHT_LID['rough']
            b.inputs['Coat Weight'].default_value = LIGHT_LID['coat']

    add_screws(man.get('screws', []), colors)

    bpy.ops.export_scene.gltf(
        filepath=OUT, export_format='GLB', export_yup=True, export_apply=False,
        export_texcoords=False, export_normals=True, export_tangents=False, export_vertex_color='NONE',
        export_materials='EXPORT', export_cameras=False, export_lights=False, export_extras=False,
        export_animations=False, export_skins=False, export_morph=False,
        export_draco_mesh_compression_enable=True, export_draco_mesh_compression_level=7,
        export_draco_position_quantization=14, export_draco_normal_quantization=10)
    print('  wrote %s (%.1f MB)' % (OUT, os.path.getsize(OUT) / 1e6))


ISO7380 = {3.0: (5.7, 1.65, 2.0, 1.04), 2.5: (4.7, 1.5, 1.5, 0.9)}   # d -> dk, k, s (hex key), t (socket depth)
SEG = 36                                                            # multiple of 6 so the hex corners land on a ring


def screw_mesh(size, length):
    """ISO 7380 button head screw, head seat at z=0, shaft down -Z, mm. Plain shaft (no thread), hex socket."""
    dk, k, s, t = ISO7380[size]
    r = size / 2
    rh = dk / 2
    hex_r = lambda a: (s / 2) / math.cos(((a % (math.pi / 3)) - math.pi / 6))   # hexagon, corners at 0, 60, ...
    # Outer profile, top (just outside the socket) -> tip: (radius or 'hex', z)
    prof = [('hex', k)]
    for f in (0.0, 0.25, 0.5, 0.7, 0.85, 1.0):                      # dome: flat top blending into the rim
        a = f * math.pi / 2
        prof.append((s / 2 * 1.25 + (rh - s / 2 * 1.25) * math.sin(a), 0.25 + (k - 0.25) * math.cos(a)))
    prof += [(rh, 0.0), (r, 0.0), (r, -length + 0.35), (r - 0.35, -length)]
    socket = [('hex', k - t)]                                       # socket walls, then a cone bottom
    bm = bmesh.new()
    rings = []
    for rad, z in prof[::-1] + socket:                              # tip -> rim -> top -> socket bottom
        ring = []
        for i in range(SEG):
            a = 2 * math.pi * i / SEG
            rr = hex_r(a) if rad == 'hex' else rad
            ring.append(bm.verts.new((rr * math.cos(a) * 1e-3, rr * math.sin(a) * 1e-3, z * 1e-3)))
        rings.append(ring)
    for r0, r1 in zip(rings, rings[1:]):
        for i in range(SEG):
            j = (i + 1) % SEG
            bm.faces.new((r0[i], r0[j], r1[j], r1[i]))
    tip = bm.verts.new((0, 0, -length * 1e-3))
    for i in range(SEG):
        bm.faces.new((rings[0][(i + 1) % SEG], rings[0][i], tip))
    cone = bm.verts.new((0, 0, (k - t - s * 0.29) * 1e-3))
    for i in range(SEG):
        bm.faces.new((rings[-1][i], rings[-1][(i + 1) % SEG], cone))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new('screw-M%g-%d' % (size, length))
    bm.to_mesh(me)
    bm.free()
    me.shade_smooth()
    me.set_sharp_from_angle(angle=math.radians(35))
    return me


def washer_mesh(di, do, t):
    """Flat washer, bottom face at z=0, axis +Z, mm -> m. Small edge chamfers so the rims catch the light."""
    c = 0.08
    prof = [(di / 2, 0), (do / 2 - c, 0), (do / 2, c), (do / 2, t - c), (do / 2 - c, t), (di / 2 + c, t),
            (di / 2, t - c)]
    bm = bmesh.new()
    rings = [[bm.verts.new((r * math.cos(2 * math.pi * i / SEG) * 1e-3, r * math.sin(2 * math.pi * i / SEG) * 1e-3,
                            z * 1e-3)) for i in range(SEG)] for r, z in prof]
    for a, b in zip(rings, rings[1:] + rings[:1]):
        for i in range(SEG):
            j = (i + 1) % SEG
            bm.faces.new((a[i], a[j], b[j], b[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new('washer-%g-%g' % (di, do))
    bm.to_mesh(me)
    bm.free()
    me.shade_smooth()
    me.set_sharp_from_angle(angle=math.radians(35))
    return me


def add_screws(screws, colors):
    if not screws:
        return
    mat = make_material('screw', colors)
    meshes = {}
    root = group('screws')
    for i, sc in enumerate(screws):
        key = (sc['size'], sc['length'])
        if key not in meshes:                                       # linked duplicates -> one glTF mesh each
            meshes[key] = screw_mesh(*key)
            meshes[key].materials.append(mat)
        d = Vector(sc.get('dir') or (0, 0, 1))                     # head faces d (side screws: outward)
        seat = Vector((sc['x'], sc['y'], sc['z'])) * 1e-3
        rot = Vector((0, 0, 1)).rotation_difference(d)
        g = group(sc['group'])
        g.parent = root
        w = sc.get('washer')
        if w:
            wkey = ('washer', w['id'], w['od'], w['t'])
            if wkey not in meshes:
                meshes[wkey] = washer_mesh(w['id'], w['od'], w['t'])
                meshes[wkey].materials.append(mat)
            wo = bpy.data.objects.new('washer-%d' % (i + 1), meshes[wkey])
            bpy.context.scene.collection.objects.link(wo)
            wo.location = seat
            wo.rotation_mode = 'QUATERNION'
            wo.rotation_quaternion = rot
            wo.parent = g
            seat = seat + d * (w['t'] * 1e-3)                       # head sits on the washer
        o = bpy.data.objects.new('screw-%d' % (i + 1), meshes[key])
        bpy.context.scene.collection.objects.link(o)
        o.location = seat
        o.rotation_mode = 'QUATERNION'
        o.rotation_quaternion = rot
        o.parent = g
    print('  screws: %d (%s), washers: %d' % (len(screws), ', '.join('M%g x %d' % k for k in meshes if k[0] != 'washer'),
                                              sum(1 for sc in screws if sc.get('washer'))))


def flat_faces(me, keys):
    """Flat-shade faces with these materials (PCB plates: all planar, and their thin raised print
    areas otherwise smear the smoothed normals)."""
    idx = {i for i, m in enumerate(me.materials) if m and m.name[2:] in keys}
    if not idx:
        return
    attr = me.attributes.get('sharp_edge') or me.attributes.new('sharp_edge', 'BOOLEAN', 'EDGE')
    edge_of = {}
    for e in me.edges:
        edge_of[tuple(sorted(e.vertices))] = e.index
    for p in me.polygons:
        if p.material_index in idx:
            for k in p.edge_keys:
                attr.data[edge_of[k]].value = True


def mats_of(me):
    return {m.name[2:] for m in me.materials if m}


main()
