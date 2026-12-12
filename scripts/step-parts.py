#!/usr/bin/env python3
"""Mesh a STEP file per solid with gmsh and save the triangles to an .npz.

Usage: python step-parts.py in.step out.npz [size_min size_max]
Needs the gmsh Python module (e.g. ~/miniforge3/bin/python). Called by build-3d.py.

out.npz: v<tag> = (n, 3, 3) float64 triangles in file units, names = solid names joined by newlines (same order as the v<tag> keys).
Triangles are wound outward (surface orientation taken from the solid's boundary).
"""
import sys

import gmsh
import numpy as np


def mesh_step(path, size_min=0.2, size_max=4.0):
    gmsh.initialize()
    gmsh.option.setNumber('General.Verbosity', 1)
    gmsh.option.setNumber('Mesh.MeshSizeFromCurvature', 24)
    gmsh.option.setNumber('Mesh.MeshSizeMin', size_min)
    gmsh.option.setNumber('Mesh.MeshSizeMax', size_max)
    gmsh.option.setNumber('Mesh.Algorithm', 6)
    gmsh.model.occ.importShapes(path)
    gmsh.model.occ.synchronize()
    gmsh.model.mesh.generate(2)
    tags, coords, _ = gmsh.model.mesh.getNodes()
    P = np.zeros((int(tags.max()) + 1, 3))
    P[tags.astype(int)] = coords.reshape(-1, 3)
    out = {}
    names = []
    for d, t in gmsh.model.getEntities(3):
        tris = []
        for _, s in gmsh.model.getBoundary([(d, t)], oriented=True, recursive=False):
            types, _, nodes = gmsh.model.mesh.getElements(2, abs(s))
            for ty, nd in zip(types, nodes):
                if ty != 2:          # 3-node triangles only
                    continue
                nd = np.asarray(nd, int).reshape(-1, 3)
                tris.append(nd[:, ::-1] if s < 0 else nd)
        if not tris:
            continue
        out['v%d' % t] = P[np.concatenate(tris)]
        names.append(gmsh.model.getEntityName(d, t))
    gmsh.finalize()
    return out, names


if __name__ == '__main__':
    a = sys.argv[1:]
    kw = {'size_min': float(a[2]), 'size_max': float(a[3])} if len(a) >= 4 else {}
    parts, names = mesh_step(a[0], **kw)
    np.savez_compressed(a[1], names=np.array('\n'.join(names)), **parts)
    print('  %s: %d solids, %d triangles' % (a[0].split('/')[-1], len(parts), sum(len(v) for v in parts.values())))
