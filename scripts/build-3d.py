#!/usr/bin/env python3
"""Build the 3D model for site/board/ (the "3D" tab and robot.html).

Output: site/board/models/robot.glb (Draco compressed) + models.json.

Sources:
  Untitled.kicad_pcb               board and parts (kicad-cli GLB export; node names = part refs, so picking works)
  shell/fusion/*.obj               full Fusion assembly (export as OBJ, any name, newest wins). Case parts are
                                   taken from it; its PCB and components are dropped (the KiCad board replaces them).
  shell/fusion/*edge-connector*.step   micro:bit edge connector (J2), already in the board frame
  shell/STLs/microbit_v1.5_reference*.step   micro:bit, stood upright in J2's slot
  shell/fusion/*.stl, *.step       other Fusion parts; skipped when the assembly already has them,
                                   otherwise added as "Top frame" (hidden by default). Files starting with _ are ignored.

Board frame: mm, origin = KiCad origin, X right, Y = -KiCad y, Z up, Z = 0 at the board bottom face.
The assembly OBJ's frame is found by matching its board solid to the KiCad board outline; its units by
the board size. Separate Fusion STLs use an older frame, found by matching body.stl to the assembly body.

Steps: numpy prep here -> build/3d/parts.obj + parts.json -> Blender (scripts/build-pretty.py) imports
build/3d/board.glb + parts.obj, sets materials, exports robot.glb.

Needs kicad-cli, Blender, python3 + numpy + scipy, and a Python with gmsh (~/miniforge3/bin/python) for STEP.
Usage: scripts/build-3d.sh [--skip-board]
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
CACHE = os.path.join(ROOT, 'build', '3d')
PCB = os.path.join(ROOT, 'Untitled.kicad_pcb')
FUSION = os.environ.get('BUILD3D_FUSION') or os.path.join(ROOT, 'shell', 'fusion')
MICROBIT_STEP = os.path.join(ROOT, 'shell', 'STLs', 'microbit_v1.5_reference (mechanically compatible with v2).step')
J2_REF = 'J2'
# Files from older builds that robot.glb replaces.
OLD_OUTPUTS = ['board.glb', 'case-tray.stl', 'case-cover.stl', 'microbit.stl', 'J2.wrl', 'fusion-*.stl',
               'fusion-*.obj', 'fusion-*.glb']


def which(*names):
    for n in names:
        p = shutil.which(n) or (n if os.path.isabs(n) and os.access(n, os.X_OK) else None)
        if p:
            return p
    return None


def run(cmd, quiet=False):
    print('  $ ' + ' '.join(cmd))
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        print(r.stdout)
        sys.exit('command failed: ' + cmd[0])
    if not quiet:
        for line in r.stdout.splitlines():
            if line.startswith('  '):
                print(line)
    return r.stdout


def size(p):
    return '%.1f MB' % (os.path.getsize(p) / 1e6)


def fresh(dst, *srcs):
    """dst exists and is newer than every src (and this script)."""
    if not os.path.exists(dst):
        return False
    t = os.path.getmtime(dst)
    return all(os.path.getmtime(s) < t for s in srcs + (os.path.abspath(__file__),) if os.path.exists(s))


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


def pcb_copy(td):
    """Temp copy of the board with 3D model paths made absolute. Models referenced by an absolute path
    that can't be read (e.g. ~/Downloads under macOS privacy rules) fall back to the copies in
    Untitled/extra.3dshapes/ (the same copies publish-public.sh bundles)."""
    src = open(PCB, encoding='utf-8').read()
    extra = os.path.join(ROOT, 'Untitled', 'extra.3dshapes')

    def fix(m):
        p = m.group(1)
        if p.startswith('${KIPRJMOD}'):
            p = ROOT + p[len('${KIPRJMOD}'):]
        elif not p.startswith(('/', '$')):
            p = os.path.join(ROOT, p)
        elif p.startswith('/') and not os.access(p, os.R_OK):
            alt = os.path.join(extra, os.path.basename(p))
            if os.path.exists(alt):
                p = alt
        return '(model "%s"' % p

    dst = os.path.join(td, 'board.kicad_pcb')
    with open(dst, 'w', encoding='utf-8') as f:
        f.write(re.sub(r'\(model "([^"]+)"', fix, src))
    return dst


def build_board():
    kc = which('kicad-cli', '/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli')
    if not kc:
        sys.exit('kicad-cli not found')
    with tempfile.TemporaryDirectory() as td:
        raw = os.path.join(td, 'board.glb')
        run([kc, 'pcb', 'export', 'glb', '-f', '--subst-models', '--include-tracks', '--include-pads',
             '--include-silkscreen', '--include-soldermask', '-o', raw, pcb_copy(td)])
        print('  raw GLB ' + size(raw))
        dst = os.path.join(CACHE, 'board.glb')
        merge_glb(raw, dst)
        print('  build/3d/board.glb ' + size(dst))


def board_info():
    """Board outline box / thickness in the board frame, from board.glb's PCB body."""
    js, _ = read_glb(os.path.join(CACHE, 'board.glb'))
    for n in js['nodes']:
        if 'mesh' not in n or not str(js['meshes'][n['mesh']].get('name', '')).endswith('_PCB'):
            continue
        prims = js['meshes'][n['mesh']]['primitives']
        lo = np.min([js['accessors'][p['attributes']['POSITION']]['min'] for p in prims], 0)
        hi = np.max([js['accessors'][p['attributes']['POSITION']]['max'] for p in prims], 0)
        t = n.get('translation', [0, 0, 0])
        lo, hi = (lo + t) * 1000, (hi + t) * 1000          # glTF: metres, Y up, Z = KiCad y
        return {'lo': np.array([lo[0], -hi[2]]), 'hi': np.array([hi[0], -lo[2]]), 'top': hi[1]}
    sys.exit('board.glb: no *_PCB mesh')


# ---------- mesh helpers ----------

STL_DT = np.dtype([('n', '<3f4'), ('v', '<9f4'), ('a', '<u2')])


def read_stl(path):
    b = open(path, 'rb').read()
    n = struct.unpack('<I', b[80:84])[0] if len(b) >= 84 else 0
    if len(b) == 84 + n * 50:
        return np.frombuffer(b[84:], STL_DT)['v'].reshape(-1, 3, 3).astype(np.float64)
    tris = re.findall(rb'vertex\s+(\S+)\s+(\S+)\s+(\S+)', b)
    return np.array(tris, dtype=np.float64).reshape(-1, 3, 3)


def index_tris(tris):
    """(n,3,3) triangle soup -> (points, faces) with shared vertices, so smoothing by angle works."""
    P, inv = np.unique(tris.reshape(-1, 3).round(4), axis=0, return_inverse=True)
    return P, inv.reshape(-1, 3)


def orient_slab(tris, axis):
    """Flip faces of a flat plate (e.g. a PCB) whose big faces point into the plate. The micro:bit STEP has
    a few such faces (gmsh keeps the STEP's orientation), which show up as dark smears when smoothed."""
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    mid = (tris[..., axis].min() + tris[..., axis].max()) / 2
    side = np.sign(tris[..., axis].mean(1) - mid)
    bad = (np.abs(n[:, axis]) > 0.9) & (np.sign(n[:, axis]) != side)
    out = tris.copy()
    out[bad] = out[bad][:, ::-1]
    return out


def index_parts(parts):
    """Like index_tris, but vertices are only shared within a solid (touching solids keep their own
    vertices, so normals never blend across them). Faces keep the order of parts."""
    Ps, Fs, n = [], [], 0
    for tris in parts:
        P, F = index_tris(tris)
        Ps.append(P)
        Fs.append(F + n)
        n += len(P)
    return np.concatenate(Ps), np.concatenate(Fs)


def sample_surface(tris, n, rng):
    a, b, c = tris[:, 0], tris[:, 1], tris[:, 2]
    area = np.linalg.norm(np.cross(b - a, c - a), axis=1)
    i = rng.choice(len(tris), n, p=area / area.sum())
    r = rng.random((n, 2))
    m = r.sum(1) > 1
    r[m] = 1 - r[m]
    return a[i] + r[:, :1] * (b[i] - a[i]) + r[:, 1:] * (c[i] - a[i])


def match_translation(src, dst):
    """Translation t so src + t lies on dst (ICP, translation only). Returns (t, median distance)."""
    from scipy.spatial import cKDTree
    rng = np.random.default_rng(1)
    A, B = sample_surface(src, 60000, rng), sample_surface(dst, 120000, rng)
    tree = cKDTree(B)
    t = B.mean(0) - A.mean(0)
    for _ in range(40):
        d, i = tree.query(A + t)
        m = d < max(3 * np.median(d), 0.5)
        t = t + (B[i[m]] - (A[m] + t)).mean(0)
    d, _ = tree.query(A + t)
    return t, float(np.median(d))


def ray_down(tris, x, y, z0=1e3):
    """z of every triangle hit by a vertical ray at (x, y), top first."""
    o, d = np.array([x, y, z0]), np.array([0, 0, -1.0])
    v0, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    p = np.cross(d, e2)
    det = (e1 * p).sum(1)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1 / np.where(ok, det, 1), 0)
    s = o - v0
    u = (s * p).sum(1) * inv
    q = np.cross(s, e1)
    v = (q * d).sum(1) * inv
    t = (e2 * q).sum(1) * inv
    m = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 0)
    return z0 - np.sort(t[m])


# ---------- Fusion assembly OBJ ----------

def read_obj(path):
    """-> V (n,3), N (m,3), groups [{name, F (k,3), FN (k,3) or None, M (k,) material names}]"""
    V, N, groups = [], [], []
    cur, mat = None, None
    with open(path) as f:
        for line in f:
            c = line[:2]
            if c == 'v ':
                V.append(line[2:].split()[:3])
            elif c == 'vn':
                N.append(line[3:].split())
            elif c == 'f ':
                if cur is None:
                    cur = {'name': 'default', 'f': [], 'm': []}
                    groups.append(cur)
                t = [x.split('/') for x in line.split()[1:]]
                vi = [int(x[0]) for x in t]
                ni = [int(x[2]) if len(x) > 2 and x[2] else 0 for x in t]
                for k in range(1, len(vi) - 1):          # fan-triangulate polygons
                    cur['f'].append((vi[0], vi[k], vi[k + 1], ni[0], ni[k], ni[k + 1]))
                    cur['m'].append(mat)
            elif c == 'g ' or c == 'o ':
                cur = {'name': line[2:].strip(), 'f': [], 'm': []}
                groups.append(cur)
            elif line.startswith('usemtl'):
                mat = line.split(None, 1)[1].strip()
    V = np.array(V, float)
    N = np.array(N, float) if N else np.zeros((0, 3))
    out = []
    for g in groups:
        if not g['f']:
            continue
        a = np.array(g['f'], int)
        F = np.where(a[:, :3] < 0, a[:, :3] + len(V), a[:, :3] - 1)
        FN = np.where(a[:, 3:] < 0, a[:, 3:] + len(N), a[:, 3:] - 1)
        out.append({'name': g['name'], 'F': F, 'FN': FN if (FN >= 0).all() and len(N) else None,
                    'M': np.array(g['m'], dtype=object)})
    return V, N, out


def fusion_rgb(name):
    """Fusion OBJ material name -> (r, g, b) 0-255, e.g. Opaque(38,37,37), ABS_(White)."""
    m = re.search(r'\((\d+),(\d+),(\d+)\)', name or '')
    if m:
        return tuple(int(x) for x in m.groups())
    n = (name or '').lower()
    for word, rgb in (('white', (240, 240, 236)), ('black', (25, 25, 25)), ('grey', (128, 128, 128)),
                      ('gray', (128, 128, 128)), ('red', (200, 30, 30)), ('blue', (30, 60, 200))):
        if word in n:
            return rgb
    return (200, 200, 200)


# Fusion's default body appearance (ABS Plastic, white). Parts still on it have no chosen colour,
# so they get the house style (black) instead.
DEFAULT_APPEARANCE = re.compile(r'^ABS', re.I)


def is_metal_colour(rgb):
    r, g, b = rgb
    return max(rgb) - min(rgb) < 18 and 120 < r < 235


def classify_assembly(V, groups, board):
    """Find the OBJ frame (units + translation) from its board solid, then classify every group.
    Returns (scale, t, [cls per group]) with cls in pcb / body / lid / screws / other."""
    bw = board['hi'] - board['lo']
    best = None
    for gi, g in enumerate(groups):
        P = V[np.unique(g['F'])]
        ext = P.max(0) - P.min(0)
        if ext[2] <= 0:
            continue
        for k in (0.1, 1, 10, 25.4, 1000):           # m, mm, cm, in, km(!) -> mm
            e = ext * k
            err = np.abs(e[:2] - bw).max()
            if err < 1.0 and 1.2 < e[2] < 2.0 and (best is None or err < best[0]):
                best = (err, gi, k)
    if best is None:
        sys.exit('assembly OBJ: no solid matches the KiCad board outline (%.1f x %.1f mm)' % tuple(bw))
    _, bi, k = best
    P = V[np.unique(groups[bi]['F'])] * k
    lo, hi = P.min(0), P.max(0)
    t = np.array([(board['lo'][0] + board['hi'][0] - lo[0] - hi[0]) / 2,
                  (board['lo'][1] + board['hi'][1] - lo[1] - hi[1]) / 2, -lo[2]])
    print('  frame: board solid %s, units x%g -> mm, translate (%.3f, %.3f, %.3f) mm'
          % (groups[bi]['name'], k, t[0], t[1], t[2]))

    blo, bhi = board['lo'] - 2.5, board['hi'] + 2.5
    info = []
    for g in groups:
        P = V[np.unique(g['F'])] * k + t
        lo, hi = P.min(0), P.max(0)
        info.append((lo, hi))
    cls = []
    for (lo, hi), g in zip(info, groups):
        on_board = (lo[:2] >= blo).all() and (hi[:2] <= bhi).all() and lo[2] > -12 and hi[2] < 16
        cls.append('pcb' if on_board else None)
    mech = [i for i, c in enumerate(cls) if c is None]
    area = {i: np.prod((info[i][1] - info[i][0])[:2]) for i in mech}
    if mech:
        body = max((i for i in mech if info[i][0][2] < 0), key=lambda i: area[i], default=None)
        for i in mech:
            lo, hi = info[i]
            ext = hi - lo
            rgbs = {fusion_rgb(m) for m in set(groups[i]['M'])}
            if i == body:
                cls[i] = 'body'
            elif body is not None and area[i] > 0.4 * area[body] and lo[2] > 0:
                cls[i] = 'lid'
            elif max(ext) < 25 and all(is_metal_colour(c) for c in rgbs):
                cls[i] = 'screws'
            else:
                cls[i] = 'other'
    for c in ('body', 'lid', 'screws', 'other', 'pcb'):
        names = [g['name'] for g, x in zip(groups, cls) if x == c]
        if names:
            print('  %-6s %4d groups: %s' % (c, len(names), ', '.join(names[:6]) + (' ...' if len(names) > 6 else '')))
    return k, t, cls, info


# ---------- parts.obj writer ----------

class PartsWriter:
    """Writes objects (o name / usemtl key) in board-frame mm for Blender to import."""

    def __init__(self, path):
        self.f = open(path, 'w')
        self.nv = 0
        self.nn = 0
        self.objects = []

    def add(self, name, P, F, mats, N=None, FN=None):
        f = self.f
        f.write('o %s\n' % name)
        f.write(''.join('v %.5f %.5f %.5f\n' % tuple(p) for p in P))
        if N is not None:
            f.write(''.join('vn %.4f %.4f %.4f\n' % tuple(n) for n in N))
        mats = np.asarray(mats, dtype=object)
        order = np.argsort(mats, kind='stable')
        last = None
        for j in order:
            if mats[j] != last:
                last = mats[j]
                f.write('usemtl %s\n' % last)
            a = F[j] + 1 + self.nv
            if N is not None:
                b = FN[j] + 1 + self.nn
                f.write('f %d//%d %d//%d %d//%d\n' % (a[0], b[0], a[1], b[1], a[2], b[2]))
            else:
                f.write('f %d %d %d\n' % tuple(a))
        self.nv += len(P)
        self.nn += 0 if N is None else len(N)
        self.objects.append(name)

    def close(self):
        self.f.close()


def add_assembly(w, path, board, manifest):
    print('  reading %s (%s)' % (os.path.relpath(path, ROOT), size(path)))
    V, N, groups = read_obj(path)
    k, t, cls, info = classify_assembly(V, groups, board)
    Vb = V * k + t
    out = {}
    for g, c in zip(groups, cls):
        if c == 'pcb':
            continue
        out.setdefault(c, []).append(g)
    lid_rgb = None
    for c, gs in out.items():
        F = np.concatenate([g['F'] for g in gs])
        used, inv = np.unique(F, return_inverse=True)
        Fi = inv.reshape(-1, 3)
        mats = []
        for g in gs:
            for m in g['M']:
                rgb = fusion_rgb(m)
                if c == 'body':
                    mats.append('case_body')
                elif c == 'lid':
                    mats.append('case_lid')
                    if not DEFAULT_APPEARANCE.match(m or ''):
                        lid_rgb = lid_rgb or rgb
                elif c == 'screws':
                    mats.append('metal')
                else:
                    mats.append('plastic_%d_%d_%d' % rgb)
        if all(g['FN'] is not None for g in gs):
            FN = np.concatenate([g['FN'] for g in gs])
            nused, ninv = np.unique(FN, return_inverse=True)
            w.add('case-' + c, Vb[used], Fi, mats, N[nused], ninv.reshape(-1, 3))
        else:
            w.add('case-' + c, Vb[used], Fi, mats)
        manifest['objects']['case-' + c] = {'group': 'case-' + c, 'smooth': N is None or not len(N)}
    if lid_rgb:
        manifest['colors']['case_lid'] = lid_rgb
    body = [g for g, c in zip(groups, cls) if c == 'body']
    return (Vb[body[0]['F']] if body else None), info, cls


def step_parts(step, size_min=0.15, size_max=4.0):
    """Mesh a STEP per solid (cached). -> [(name, tris)]"""
    npz = os.path.join(CACHE, re.sub(r'[^A-Za-z0-9]+', '-', os.path.basename(step)).strip('-') + '.npz')
    if not fresh(npz, step, os.path.join(ROOT, 'scripts', 'step-parts.py')):
        py = None
        for cand in (sys.executable, os.path.expanduser('~/miniforge3/bin/python'), which('python3')):
            if cand and subprocess.run([cand, '-c', 'import gmsh'], capture_output=True).returncode == 0:
                py = cand
                break
        if not py:
            sys.exit('no Python with gmsh found (pip install gmsh), needed for %s' % step)
        run([py, os.path.join(ROOT, 'scripts', 'step-parts.py'), step, npz, str(size_min), str(size_max)])
    z = np.load(npz)
    names = str(z['names']).split('\n')
    keys = [k for k in z.files if k.startswith('v')]
    return list(zip(names, [z[k] for k in keys]))


def add_j2(w, path, manifest):
    parts = step_parts(path)
    housing = max(range(len(parts)), key=lambda i: len(parts[i][1]))
    mats = np.concatenate([np.full(len(p[1]), 'j2_housing' if i == housing else 'gold', dtype=object)
                           for i, p in enumerate(parts)])
    P, F = index_parts([p[1] for p in parts])
    w.add(J2_REF, P, F, mats)
    manifest['objects'][J2_REF] = {'group': 'board', 'smooth': True}
    H = parts[housing][1]
    lo, hi = H.reshape(-1, 3).min(0), H.reshape(-1, 3).max(0)
    cx, cy = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2
    z = ray_down(H, cx, cy)
    floor = z[0]                                   # first surface below the open top = slot floor
    print('  J2: %d solids, slot centre (%.2f, %.2f), slot floor z=%.2f' % (len(parts), cx, cy, floor))
    return cx, cy, floor


def microbit_material(name, T):
    """Material key for one solid of the micro:bit reference STEP (file frame: X = height, edge connector at
    max X; Y = thickness, front at +Y; Z = width)."""
    n = name.lower()
    lo, hi = T.reshape(-1, 3).min(0), T.reshape(-1, 3).max(0)
    e = hi - lo
    if 'main board' in n:
        return 'pcb_black'
    if 'button black' in n or 'chip' in n:
        return 'black_plastic'
    if 'metal plate' in n or 'usb' in n:
        return 'metal'
    if 'jst' in n:
        return 'jst_white'
    if 'antenna' in n:
        return 'gold'
    if e[1] < 0.15 and lo[0] > 8:                 # edge connector fingers
        return 'gold'
    if lo[1] >= 2.0 and abs(e[0] - 1.2) < 0.1 and abs(e[2] - 0.8) < 0.1:
        return 'led'                              # 5x5 LED matrix (front)
    if e[1] < 0.06:
        return 'silk'                             # flat print on the back
    return 'component'


def add_microbit(w, slot, manifest):
    if not os.path.exists(MICROBIT_STEP):
        print('  micro:bit STEP missing, skipped')
        return
    parts = step_parts(MICROBIT_STEP)
    board = next((p for p in parts if 'main board' in p[0].lower()), max(parts, key=lambda p: np.ptp(p[1])))
    B = board[1].reshape(-1, 3)
    x_edge = B[:, 0].max()
    mid_y = (B[:, 1].min() + B[:, 1].max()) / 2
    mid_z = (B[:, 2].min() + B[:, 2].max()) / 2
    cx, cy, floor = slot
    # STL X (height, edge at max X) -> board -Z; Y (thickness) -> Y; Z (width) -> X
    M = np.array([[0, 0, 1], [0, 1, 0], [-1, 0, 0]], float)
    off = np.array([cx - mid_z, cy - mid_y, floor + x_edge])
    mats = np.concatenate([np.full(len(p[1]), microbit_material(*p), dtype=object) for p in parts])
    solids = [p[1] for p in parts]
    bi = next(i for i, p in enumerate(parts) if p is board)
    solids[bi] = orient_slab(solids[bi], 1)
    P, F = index_parts([t @ M.T + off for t in solids])
    w.add('microbit', P, F, mats)
    manifest['objects']['microbit'] = {'group': 'microbit', 'smooth': True}
    used = sorted(set(mats))
    print('  micro:bit: %d solids, %d triangles, bottom edge at z=%.2f, materials %s'
          % (len(parts), len(F), floor, ', '.join(used)))


def add_extras(w, files, body_tris, info, cls, manifest):
    """Separate Fusion parts (STL/STEP). Older exports use their own frame: match body.stl to the assembly body."""
    legacy = np.zeros(3)
    body_stl = next((p for p in files if os.path.basename(p).lower() == 'body.stl'), None)
    if body_stl is not None and body_tris is not None:
        legacy, med = match_translation(read_stl(body_stl), body_tris)
        print('  separate parts frame: body.stl -> assembly body translate (%.3f, %.3f, %.3f) mm, median gap %.2f mm'
              % (legacy[0], legacy[1], legacy[2], med))
    mech = [info[i] for i, c in enumerate(cls) if c != 'pcb']
    for p in files:
        base, ext = os.path.splitext(os.path.basename(p))
        if ext.lower() == '.stl':
            tris = read_stl(p)
        else:
            tris = np.concatenate([t for _, t in step_parts(p, 0.3, 6)])
        tris = tris + legacy
        lo, hi = tris.reshape(-1, 3).min(0), tris.reshape(-1, 3).max(0)
        if any(max(np.abs(lo - a).max(), np.abs(hi - b).max()) < 2.5 for a, b in mech):
            print('  %s: already in the assembly, skipped' % os.path.basename(p))
            continue
        name = 'top-' + re.sub(r'[^a-z0-9]+', '-', base.lower()).strip('-')
        P, F = index_tris(tris)
        w.add(name, P, F, ['case_top'] * len(F))
        manifest['objects'][name] = {'group': 'case-top', 'smooth': True}
        print('  %s: added as %s (Top frame)' % (os.path.basename(p), name))


def build_robot():
    board = board_info()
    fusion = sorted(glob.glob(os.path.join(FUSION, '*')))
    pub = [p for p in fusion if not os.path.basename(p).startswith('_')]
    objs = sorted((p for p in pub if p.lower().endswith('.obj')), key=os.path.getmtime)
    j2 = next((p for p in pub if 'edge-connector' in p.lower() and p.lower().endswith(('.step', '.stp'))), None)
    extras = [p for p in pub if p.lower().endswith(('.stl', '.step', '.stp')) and p != j2]

    manifest = {'objects': {}, 'colors': {}}
    parts = os.path.join(CACHE, 'parts.obj')
    w = PartsWriter(parts)
    body_tris, info, cls = None, [], []
    if objs:
        body_tris, info, cls = add_assembly(w, objs[-1], board, manifest)
    else:
        print('  no assembly OBJ in shell/fusion/, case from separate parts only')
    slot = (0.0, 7.0, board['top'] + 3.85)          # fallback: KiCad J2 footprint position
    if j2:
        slot = add_j2(w, j2, manifest)
    add_microbit(w, slot, manifest)
    add_extras(w, extras, body_tris, info, cls, manifest)
    w.close()
    man = os.path.join(CACHE, 'parts.json')
    json.dump(manifest, open(man, 'w'), indent=1)

    blender = which('blender', '/Applications/Blender.app/Contents/MacOS/Blender')
    if not blender:
        sys.exit('Blender not found')
    dst = os.path.join(OUT, 'robot.glb')
    run([blender, '-b', '--factory-startup', '-noaudio', '-P', os.path.join(ROOT, 'scripts', 'build-pretty.py'),
         '--', os.path.join(CACHE, 'board.glb'), parts, man, dst])
    print('  robot.glb ' + size(dst))


# ---------- models.json ----------

GROUPS = [   # node in robot.glb -> viewer toggle
    {"id": "board", "node": "board", "label": "Board", "explode": 0.5},
    {"id": "microbit", "node": "microbit", "label": "micro:bit", "explode": 0.5},
    {"id": "body", "node": "case-body", "label": "Body", "case": True, "explode": 0},
    {"id": "lid", "node": "case-lid", "label": "Lid", "case": True, "explode": 1.2},
    {"id": "screws", "node": "case-screws", "label": "Screws", "explode": 1.2},
    {"id": "other", "node": "case-other", "label": "Other", "case": True, "explode": 0},
    {"id": "top", "node": "case-top", "label": "Top frame", "case": True, "explode": 2, "visible": False},
]


def write_models():
    """Existing group entries keep hand edits (label, colour, visible, explode); new groups are added."""
    path = os.path.join(OUT, 'models.json')
    old = json.load(open(path)) if os.path.exists(path) else {}
    old_robot = next((m for m in old.get('models', []) if m.get('file') == 'robot.glb'), {})
    old_groups = {g['id']: g for g in old_robot.get('groups', [])}
    js, _ = read_glb(os.path.join(OUT, 'robot.glb'))
    present = {n.get('name') for n in js['nodes']}
    groups = []
    for g in GROUPS:
        if g['node'] in present:
            groups.append(dict(g, **old_groups.get(g['id'], {})))
    robot = {"id": "robot", "file": "robot.glb", "units": "m", "up": "y", "pick": True, "groups": groups}
    doc = {"frame": "mm, origin = KiCad origin, X right, Y = -KiCad y, Z up, Z=0 = board bottom face",
           "models": [robot] + [m for m in old.get('models', []) if m.get('extra')]}
    with open(path, 'w') as f:
        f.write(json.dumps(doc, indent=1) + '\n')
    print('  models.json: ' + ', '.join(g['id'] for g in groups))


def clean_old():
    for pat in OLD_OUTPUTS:
        for p in glob.glob(os.path.join(OUT, pat)):
            os.remove(p)
            print('  removed old ' + os.path.relpath(p, ROOT))


def main():
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(CACHE, exist_ok=True)
    if '--skip-board' not in sys.argv or not os.path.exists(os.path.join(CACHE, 'board.glb')):
        print('board')
        build_board()
    print('robot')
    build_robot()
    write_models()
    clean_old()
    total = sum(os.path.getsize(p) for p in glob.glob(os.path.join(OUT, '*')))
    print('models/ total %.1f MB' % (total / 1e6))


if __name__ == '__main__':
    main()
