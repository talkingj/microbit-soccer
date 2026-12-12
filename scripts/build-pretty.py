"""Blender (background) step of scripts/build-3d.py: assemble site/board/models/robot.glb.

blender -b --factory-startup -P scripts/build-pretty.py -- board.glb parts.obj parts.json robot.glb

  board.glb   KiCad export (node names = part refs; kept so the viewer can pick parts)
  parts.obj   case, J2, micro:bit and extra parts in board-frame mm (o = object name, usemtl = material key)
  parts.json  {"objects": {name: {"group", "smooth"}}, "colors": {material key: [r, g, b] 0-255}}

Output nodes (glTF root): board (KiCad parts + J2), microbit, case-body, case-lid, case-screws, case-other,
case-top. Y-up metres like the KiCad export, Draco compressed.
"""
import json
import math
import os
import sys

import bmesh
import bpy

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
    'case_top': {'color': '#2a2a2d', 'rough': 0.55},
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

    bpy.ops.export_scene.gltf(
        filepath=OUT, export_format='GLB', export_yup=True, export_apply=False,
        export_texcoords=False, export_normals=True, export_tangents=False, export_vertex_color='NONE',
        export_materials='EXPORT', export_cameras=False, export_lights=False, export_extras=False,
        export_animations=False, export_skins=False, export_morph=False,
        export_draco_mesh_compression_enable=True, export_draco_mesh_compression_level=7,
        export_draco_position_quantization=14, export_draco_normal_quantization=10)
    print('  wrote %s (%.1f MB)' % (OUT, os.path.getsize(OUT) / 1e6))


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
