#!/usr/bin/env python3
"""Build the 3D assets for site/board/ (the "3D" tab).

Outputs into site/board/models/:
  board.glb        KiCad GLB export (components, copper, silk, mask), primitives merged per part/material
  case-tray.stl    OpenSCAD shell tray, moved into the board frame
  case-cover.stl   OpenSCAD shell cover, moved into the board frame
  microbit.stl     micro:bit reference model, standing upright in J2
  J2.wrl           J2 edge connector (hidden in KiCad, so not in the GLB)
  fusion-<name>.stl Fusion 360 case parts from shell/fusion/ (body, lid, battery-frame, mount)
  models.json      scene list; created if missing, new entries added, existing entries keep hand edits

Board frame (used by models.json): mm, origin = KiCad origin (board centre),
X right, Y up the screen in KiCad's top view (= -KiCad y), Z up, Z=0 = board bottom face.
The Fusion exports already use this frame (checked against shell/fusion/_board-reference.stl).

Fusion drop-in: put <name>.stl (or .step/.stp, .glb, .obj) in shell/fusion/ and re-run. Each file
becomes models/fusion-<name>.stl and a models.json entry with id <name>. Files starting with _
are not published. STEP is meshed with gmsh (PATH or ~/miniforge3/bin/gmsh). Exports in a
different frame: set "align": "auto" on the entry (guesses units, Y/Z-up, hex orientation and
centres on the board) and/or set position/rotation/scale, which are applied on top.

Usage: scripts/build-3d.sh (or python3 scripts/build-3d.py) [--skip-board] [--skip-case]
"""
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get('BUILD3D_OUT') or os.path.join(ROOT, 'site', 'board', 'models')
PCB = os.path.join(ROOT, 'Untitled.kicad_pcb')
SCAD = os.path.join(ROOT, 'shell', 'microbit_soccer_shell.scad')
MICROBIT = os.path.join(ROOT, 'shell', 'STLs', 'microbit_v1.5_reference (mechanically compatible with v2).stl')
J2_WRL = os.path.join(ROOT, 'Untitled', 'lcsc_lib.3dshapes', 'CONN-SMD_80P-P1.27_HEV80LP03BK.wrl')
FUSION = os.environ.get('BUILD3D_FUSION') or os.path.join(ROOT, 'shell', 'fusion')


def which(*names):
    for n in names:
        p = shutil.which(n) or (n if os.path.isabs(n) and os.access(n, os.X_OK) else None)
        if p:
            return p
    return None


def run(cmd):
    print('  $ ' + ' '.join(cmd))
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        print(r.stdout)
        sys.exit('command failed: ' + cmd[0])
    return r.stdout


def size(p):
    return '%.1f MB' % (os.path.getsize(p) / 1e6)


# ---------- GLB ----------

def read_glb(path):
    b = open(path, 'rb').read()
    magic, ver, total = struct.unpack('<III', b[:12])
    assert magic == 0x46546C67, 'not a GLB'
    off, js, bin_ = 12, None, b''
    while off < total:
        ln, typ = struct.unpack('<II', b[off:off + 8])
        chunk = b[off + 8:off + 8 + ln]
        if typ == 0x4E4F534A:
            js = json.loads(chunk)
        elif typ == 0x004E4942:
            bin_ = chunk
        off += 8 + ln
    return js, bin_


def write_glb(path, js, bin_):
    j = json.dumps(js, separators=(',', ':')).encode()
    j += b' ' * (-len(j) % 4)
    bin_ += b'\0' * (-len(bin_) % 4)
    total = 12 + 8 + len(j) + 8 + len(bin_)
    with open(path, 'wb') as f:
        f.write(struct.pack('<III', 0x46546C67, 2, total))
        f.write(struct.pack('<II', len(j), 0x4E4F534A) + j)
        f.write(struct.pack('<II', len(bin_), 0x004E4942) + bin_)


CT = {5126: np.float32, 5125: np.uint32, 5123: np.uint16, 5121: np.uint8}
NC = {'SCALAR': 1, 'VEC2': 2, 'VEC3': 3, 'VEC4': 4}


def merge_glb(src, dst):
    """Merge every mesh's primitives by material. KiCad emits one primitive per
    face set (~16k primitives), which makes a huge JSON header and thousands of draw calls."""
    js, bin_ = read_glb(src)
    acc, bvs = js['accessors'], js['bufferViews']

    def get(i):
        a = acc[i]
        bv = bvs[a['bufferView']]
        dt = CT[a['componentType']]
        n = NC[a['type']]
        start = bv.get('byteOffset', 0) + a.get('byteOffset', 0)
        stride = bv.get('byteStride', 0)
        item = np.dtype(dt).itemsize * n
        if stride and stride != item:
            raw = np.frombuffer(bin_, np.uint8, count=stride * (a['count'] - 1) + item, offset=start)
            idx = np.arange(a['count'])[:, None] * stride + np.arange(item)[None, :]
            return raw[idx].copy().view(dt).reshape(a['count'], n)
        return np.frombuffer(bin_, dt, count=a['count'] * n, offset=start).reshape(a['count'], n)

    out_bin = bytearray()
    out_acc, out_bv = [], []

    def put(arr, target, minmax=False):
        arr = np.ascontiguousarray(arr)
        while len(out_bin) % 4:
            out_bin.append(0)
        out_bv.append({'buffer': 0, 'byteOffset': len(out_bin), 'byteLength': arr.nbytes, 'target': target})
        out_bin.extend(arr.tobytes())
        ct = {np.dtype(np.float32): 5126, np.dtype(np.uint32): 5125, np.dtype(np.uint16): 5123}[arr.dtype]
        a = {'bufferView': len(out_bv) - 1, 'componentType': ct, 'count': arr.shape[0],
             'type': 'VEC3' if arr.ndim == 2 else 'SCALAR'}
        if minmax:
            a['min'] = arr.min(0).tolist()
            a['max'] = arr.max(0).tolist()
        out_acc.append(a)
        return len(out_acc) - 1

    before = sum(len(m['primitives']) for m in js['meshes'])
    for m in js['meshes']:
        groups = {}
        for p in m['primitives']:
            groups.setdefault((p.get('material'), p.get('mode', 4)), []).append(p)
        prims = []
        for (mat, mode), ps in groups.items():
            pos, nor, ind, base = [], [], [], 0
            for p in ps:
                P = get(p['attributes']['POSITION']).astype(np.float32)
                pos.append(P)
                nor.append(get(p['attributes']['NORMAL']).astype(np.float32) if 'NORMAL' in p['attributes']
                           else np.zeros_like(P))
                I = get(p['indices']).reshape(-1).astype(np.uint32) if 'indices' in p else np.arange(len(P), dtype=np.uint32)
                ind.append(I + base)
                base += len(P)
            P = np.concatenate(pos)
            N = np.concatenate(nor)
            I = np.concatenate(ind)
            if base < 65536:
                I = I.astype(np.uint16)
            prim = {'attributes': {'POSITION': put(P, 34962, True), 'NORMAL': put(N, 34962)},
                    'indices': put(I, 34963), 'mode': mode}
            if mat is not None:
                prim['material'] = mat
            prims.append(prim)
        m['primitives'] = prims
    js['accessors'] = out_acc
    js['bufferViews'] = out_bv
    js['buffers'] = [{'byteLength': len(out_bin)}]
    after = sum(len(m['primitives']) for m in js['meshes'])
    write_glb(dst, js, bytes(out_bin))
    names = [n.get('name') for n in js['nodes'] if n.get('name') and not n['name'].startswith('=>')]
    print('  primitives %d -> %d, %d named part nodes' % (before, after, len(names)))


def build_board():
    kc = which('kicad-cli', '/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli')
    if not kc:
        sys.exit('kicad-cli not found')
    with tempfile.TemporaryDirectory() as td:
        raw = os.path.join(td, 'board.glb')
        run([kc, 'pcb', 'export', 'glb', '-f', '--subst-models', '--include-tracks', '--include-pads',
             '--include-silkscreen', '--include-soldermask', '-o', raw, PCB])
        print('  raw GLB ' + size(raw))
        dst = os.path.join(OUT, 'board.glb')
        merge_glb(raw, dst)
        print('  board.glb ' + size(dst))


# ---------- STL ----------

STL_DT = np.dtype([('n', '<3f4'), ('v', '<9f4'), ('a', '<u2')])


def read_stl(path):
    b = open(path, 'rb').read()
    n = struct.unpack('<I', b[80:84])[0] if len(b) >= 84 else 0
    if len(b) == 84 + n * 50:
        return np.frombuffer(b[84:], STL_DT)['v'].reshape(-1, 3, 3).astype(np.float64)
    tris = re.findall(rb'vertex\s+(\S+)\s+(\S+)\s+(\S+)', b)
    return np.array(tris, dtype=np.float64).reshape(-1, 3, 3)


def write_stl(path, tris):
    tris = tris.astype(np.float32)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    ln = np.linalg.norm(n, axis=1, keepdims=True)
    n = n / np.where(ln == 0, 1, ln)
    rec = np.zeros(len(tris), STL_DT)
    rec['n'] = n
    rec['v'] = tris.reshape(-1, 9)
    with open(path, 'wb') as f:
        f.write(b'build-3d.py'.ljust(80, b' '))
        f.write(struct.pack('<I', len(tris)))
        f.write(rec.tobytes())


def transform(tris, M, t):
    """Apply 3x3 M and translation t; flip winding if M mirrors."""
    out = tris @ np.asarray(M, float).T + np.asarray(t, float)
    if np.linalg.det(M) < 0:
        out = out[:, ::-1, :]
    return out


def scad_param(src, name):
    m = re.search(r'^\s*%s\s*=\s*([-\d.]+)\s*;' % re.escape(name), src, re.M)
    return float(m.group(1))


def build_case():
    oscad = which('openscad', '/opt/homebrew/bin/openscad', '/Applications/OpenSCAD.app/Contents/MacOS/OpenSCAD')
    if not oscad:
        sys.exit('openscad not found')
    src = open(SCAD).read()
    floor_t, standoff_h = scad_param(src, 'floor_t'), scad_param(src, 'standoff_h')
    board_t, lip_h = scad_param(src, 'board_t'), scad_param(src, 'lip_h')
    # The scad uses raw KiCad x/y (y down) in a Z-up frame, i.e. it is mirrored in Y
    # relative to the board frame. Board bottom sits on the standoffs at z = floor_t + standoff_h.
    mirror = [[1, 0, 0], [0, -1, 0], [0, 0, 1]]
    z_board = floor_t + standoff_h
    z_cover = floor_t + standoff_h + board_t + lip_h  # cover rests on the wall top
    with tempfile.TemporaryDirectory() as td:
        for part, dz in (('tray', -z_board), ('cover', z_cover - z_board)):
            raw = os.path.join(td, part + '.stl')
            run([oscad, '-D', 'part="%s"' % part, '--export-format', 'binstl', '-o', raw, SCAD])
            dst = os.path.join(OUT, 'case-%s.stl' % part)
            write_stl(dst, transform(read_stl(raw), mirror, [0, 0, dz]))
            print('  case-%s.stl %s (z offset %+.1f mm)' % (part, size(dst), dz))


def build_microbit():
    if not os.path.exists(MICROBIT):
        print('  micro:bit STL missing, skipped')
        return
    # Reference STL: X = height (edge connector at max X), Y = thickness (front +Y), Z = width (centred).
    # J2 (vertical card-edge socket) is at KiCad (0, -7) -> board frame (0, 7); slot floor 3.85 mm above board top.
    t = read_stl(MICROBIT)
    x_edge = t[..., 0].max()
    card_mid_y = 0.8                       # approx micro:bit PCB mid-plane in the STL
    z_floor = 1.6 + 3.85                   # board top + socket base (see J2.wrl)
    M = [[0, 0, 1], [0, 1, 0], [-1, 0, 0]]
    dst = os.path.join(OUT, 'microbit.stl')
    write_stl(dst, transform(t, M, [0, 7 - card_mid_y, z_floor + x_edge]))
    print('  microbit.stl ' + size(dst))
    if os.path.exists(J2_WRL):
        shutil.copyfile(J2_WRL, os.path.join(OUT, 'J2.wrl'))
        print('  J2.wrl copied')


def board_info():
    """Board outline centre / thickness in the board frame, from board.glb's PCB body."""
    path = os.path.join(OUT, 'board.glb')
    info = {'centre': [0.0, 0.0], 'top': 1.6, 'max': [51.3, 44.83]}
    if not os.path.exists(path):
        return info
    js, _ = read_glb(path)
    for n in js['nodes']:
        if 'mesh' not in n or not str(js['meshes'][n['mesh']].get('name', '')).endswith('_PCB'):
            continue
        lo = np.min([js['accessors'][p['attributes']['POSITION']]['min'] for p in js['meshes'][n['mesh']]['primitives']], 0)
        hi = np.max([js['accessors'][p['attributes']['POSITION']]['max'] for p in js['meshes'][n['mesh']]['primitives']], 0)
        t = n.get('translation', [0, 0, 0])
        lo, hi = (lo + t) * 1000, (hi + t) * 1000          # glTF: metres, Y up, Z = KiCad y
        info = {'centre': [round((lo[0] + hi[0]) / 2, 3), round(-(lo[2] + hi[2]) / 2, 3)], 'top': round(hi[1], 3),
                'max': [hi[0], -lo[2]]}
    return info


def auto_align(tris, board, z_bottom):
    """Guess units, up axis and hex orientation of a CAD export and centre it on the board.
    Returns (tris, description). Manual position/rotation in models.json is applied on top."""
    notes = []
    ext = tris.reshape(-1, 3).ptp(0)
    k = 1.0
    while max(ext) * k < 50:                # metres / cm -> mm
        k *= 10
    while max(ext) * k > 1000:
        k /= 10
    if k != 1:
        tris = tris * k
        notes.append('scale x%g' % k)
    ext = tris.reshape(-1, 3).ptp(0)
    up = int(np.argmin(ext))                # a robot case is much wider than tall
    if up == 1:                             # Y up -> Z up
        tris = transform(tris, [[1, 0, 0], [0, 0, -1], [0, 1, 0]], [0, 0, 0])
        notes.append('Y-up -> Z-up')
    elif up == 0:
        tris = transform(tris, [[0, 0, -1], [0, 1, 0], [1, 0, 0]], [0, 0, 0])
        notes.append('X-up -> Z-up')
    ext = tris.reshape(-1, 3).ptp(0)
    if ext[1] > ext[0] * 1.04:              # board hex is wider in X (points at +-X)
        tris = transform(tris, [[0, -1, 0], [1, 0, 0], [0, 0, 1]], [0, 0, 0])
        notes.append('rotate 90 about Z')
    lo, hi = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
    off = [board['centre'][0] - (lo[0] + hi[0]) / 2, board['centre'][1] - (lo[1] + hi[1]) / 2, z_bottom - lo[2]]
    tris = tris + off
    notes.append('centred on board, bottom at z=%.1f' % z_bottom)
    return tris, ', '.join(notes)


FUSION_DEFAULTS = {   # id: (label, colour, opacity, explode)
    'body': ('Body', '#d0d0d0', 1, 0),
    'lid': ('Lid', '#e4e4e4', 0.5, 1.2),
    'battery-frame': ('Battery frame', '#b9c2cb', 1, 2),
    'mount': ('Mount', '#b9c2cb', 1, 2),
}


def check_reference(path):
    """_board-reference.stl is the PCB as placed in the Fusion frame. Compare its outline with the
    KiCad board so a frame change in Fusion gets noticed. Positive edges (+X, +Y) are used because
    connectors poke past the outline on the other sides."""
    board = board_info()
    ref = read_stl(path).reshape(-1, 3)
    hi = ref.max(0)
    d = [hi[0] - board['max'][0], hi[1] - board['max'][1]]
    ok = max(abs(d[0]), abs(d[1])) < 0.5
    print('  %s: +X/+Y edge offset vs KiCad board %.2f, %.2f mm -> %s' % (
        os.path.basename(path), d[0], d[1], 'same frame' if ok else 'FRAME DIFFERS, set position in models.json'))


def build_fusion(models):
    """Copy/convert shell/fusion/* into models/. Files starting with _ are references, not published.
    Returns [(id, file, note)]."""
    found = []
    if not os.path.isdir(FUSION):
        return found
    gmsh = which('gmsh', os.path.expanduser('~/miniforge3/bin/gmsh'))
    board = board_info()
    src = open(SCAD).read()
    z_bottom = -(scad_param(src, 'floor_t') + scad_param(src, 'standoff_h'))
    for p in sorted(glob.glob(os.path.join(FUSION, '*'))):
        base, ext = os.path.splitext(os.path.basename(p))
        ext = ext.lower()
        if base.startswith('_'):
            if ext == '.stl' and 'reference' in base:
                check_reference(p)
            continue
        mid = re.sub(r'[^a-z0-9]+', '-', base.lower()).strip('-')
        entry = next((m for m in models if m['id'] == mid), {})
        align = entry.get('align', 'none')
        if ext in ('.glb', '.gltf', '.obj'):
            name = 'fusion-%s%s' % (mid, ext)
            shutil.copyfile(p, os.path.join(OUT, name))
            note = 'copied as-is'
        elif ext in ('.stl', '.step', '.stp'):
            name = 'fusion-%s.stl' % mid
            dst = os.path.join(OUT, name)
            if ext == '.stl':
                tris = read_stl(p)
            else:
                if not gmsh:
                    print('  %s: no STEP converter (gmsh) found; export STL from Fusion instead' % os.path.basename(p))
                    continue
                with tempfile.TemporaryDirectory() as td:
                    raw = os.path.join(td, 'mesh.stl')
                    run([gmsh, p, '-2', '-format', 'stl', '-bin', '-setnumber', 'Mesh.MeshSizeFromCurvature', '6',
                         '-setnumber', 'Mesh.MeshSizeMin', '0.4', '-setnumber', 'Mesh.MeshSizeMax', '6',
                         '-setnumber', 'Mesh.Algorithm', '6', '-o', raw])
                    tris = read_stl(raw)
            if align == 'auto':
                tris, note = auto_align(tris, board, z_bottom)
            else:
                note = 'file coordinates (Fusion frame = board frame)'
            write_stl(dst, tris)
        else:
            continue
        print('  %s %s: %s' % (name, size(os.path.join(OUT, name)), note))
        found.append((mid, base, name, note))
    return found


# ---------- models.json ----------

DEFAULT_MODELS = [
    {"id": "board", "label": "Board", "file": "board.glb", "units": "m", "up": "y", "pick": True,
     "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": 1, "visible": True, "explode": 0.5},
    {"id": "j2", "label": "J2", "file": "J2.wrl", "ref": "J2", "group": "board",
     "position": [0, 7, 1.6], "rotation": [0, 0, 180], "scale": 1, "visible": True, "explode": 0.5},
    {"id": "microbit", "label": "micro:bit", "file": "microbit.stl", "color": "#3a3a3a",
     "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": 1, "visible": True, "explode": 0.5},
    {"id": "tray", "label": "OpenSCAD tray", "file": "case-tray.stl", "color": "#d8d8d8", "opacity": 1, "case": True,
     "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": 1, "visible": True, "explode": -1},
    {"id": "cover", "label": "OpenSCAD cover", "file": "case-cover.stl", "color": "#d8d8d8", "opacity": 0.6,
     "case": True, "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": 1, "visible": True, "explode": 1},
]


def load_models():
    path = os.path.join(OUT, 'models.json')
    if os.path.exists(path):
        return json.load(open(path))
    return {"frame": "mm, origin = KiCad origin, X right, Y = -KiCad y, Z up, Z=0 = board bottom face",
            "models": json.loads(json.dumps(DEFAULT_MODELS))}


def write_models(doc, fusion):
    """Existing entries keep any hand edits; only 'file' is refreshed. The first time Fusion parts
    appear they become the visible case and the OpenSCAD tray/cover are hidden."""
    models = doc['models']
    ids = {m['id'] for m in models}
    if any(f[0] not in ids for f in fusion):
        for x in models:
            if x['id'] in ('tray', 'cover'):
                x['visible'] = False
    order = list(FUSION_DEFAULTS)
    fusion = sorted(fusion, key=lambda f: order.index(f[0]) if f[0] in order else len(order))
    for mid, base, name, note in fusion:
        m = next((x for x in models if x['id'] == mid), None)
        if m is None:
            label, color, opacity, explode = FUSION_DEFAULTS.get(mid, (base, '#cfd6dd', 1, 1))
            m = {"id": mid, "label": label, "file": name, "color": color, "opacity": opacity, "case": True,
                 "position": [0, 0, 0], "rotation": [0, 0, 0], "scale": 1, "visible": True, "explode": explode}
            i = next((k for k, x in enumerate(models) if x['id'] in ('tray', 'cover')), len(models))
            models.insert(i, m)
            print('  models.json: added %s' % mid)
        m['file'] = name
    text = json.dumps(doc, indent=2)
    text = re.sub(r'\[\s*([-\d.e]+),\s*([-\d.e]+),\s*([-\d.e]+)\s*\]', r'[\1, \2, \3]', text)
    with open(os.path.join(OUT, 'models.json'), 'w') as f:
        f.write(text + '\n')


def main():
    os.makedirs(OUT, exist_ok=True)
    if '--skip-board' not in sys.argv:
        print('board')
        build_board()
    if '--skip-case' not in sys.argv:
        print('case')
        build_case()
    print('micro:bit')
    build_microbit()
    print('fusion')
    doc = load_models()
    fusion = build_fusion(doc['models'])
    write_models(doc, fusion)
    total = sum(os.path.getsize(p) for p in glob.glob(os.path.join(OUT, '*')))
    print('models/ total %.1f MB' % (total / 1e6))


if __name__ == '__main__':
    main()
