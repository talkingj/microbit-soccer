#!/usr/bin/env python3
"""Cut a small rectangular keying notch into a straight Edge.Cuts segment.

Finds the Edge.Cuts straight-line segment closest to a target point,
then replaces the portion of it centered near that point with an inward
rectangular notch (a simple U-shaped bite out of the board edge, for
orienting the board in a 3D-printed case).

Run with KiCad's bundled Python (has the pcbnew module).

Usage:
    add_edge_notch.py INPUT.kicad_pcb OUTPUT.kicad_pcb \\
        TARGET_X_MM TARGET_Y_MM WIDTH_MM DEPTH_MM
"""
import math
import sys

import pcbnew

infile = sys.argv[1]
outfile = sys.argv[2]
target = (float(sys.argv[3]), float(sys.argv[4]))
width_mm = float(sys.argv[5])
depth_mm = float(sys.argv[6])

board = pcbnew.LoadBoard(infile)
edge_layer = pcbnew.Edge_Cuts


def to_mm(v):
    return (pcbnew.ToMM(v.x), pcbnew.ToMM(v.y))


def from_mm(x, y):
    return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))


def dist_point_to_segment(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    cx, cy = ax + dx * t, ay + dy * t
    return math.hypot(px - cx, py - cy), t


candidates = []
for d in board.GetDrawings():
    if d.GetLayer() != edge_layer or d.GetShape() != pcbnew.SHAPE_T_SEGMENT:
        continue
    a, b = to_mm(d.GetStart()), to_mm(d.GetEnd())
    dist, t = dist_point_to_segment(target, a, b)
    candidates.append((dist, d, a, b, t))

if not candidates:
    sys.exit("No straight Edge.Cuts segments found.")

candidates.sort(key=lambda c: c[0])
dist, seg, a, b, t = candidates[0]
print(f"Closest edge segment: {a} -> {b}, target lands at t={t:.3f}, {dist:.3f}mm off the line")

ax, ay = a
bx, by = b
edge_len = math.hypot(bx - ax, by - ay)
ux, uy = (bx - ax) / edge_len, (by - ay) / edge_len  # tangent, a->b
# Inward normal: rotate tangent -90deg; verify it points toward board
# center (origin) and flip if not.
nx, ny = uy, -ux
mid_on_edge = (ax + ux * edge_len * t, ay + uy * edge_len * t)
if (nx * (0 - mid_on_edge[0]) + ny * (0 - mid_on_edge[1])) < 0:
    nx, ny = -nx, -ny

center_dist_along = edge_len * t
half_w = width_mm / 2.0

p1 = (ax + ux * (center_dist_along - half_w), ay + uy * (center_dist_along - half_w))
p2 = (p1[0] + nx * depth_mm, p1[1] + ny * depth_mm)
p3 = (ax + ux * (center_dist_along + half_w) + nx * depth_mm, ay + uy * (center_dist_along + half_w) + ny * depth_mm)
p4 = (ax + ux * (center_dist_along + half_w), ay + uy * (center_dist_along + half_w))

new_segments = [(a, p1), (p1, p2), (p2, p3), (p3, p4), (p4, b)]

board.Remove(seg)
for start, end in new_segments:
    line = pcbnew.PCB_SHAPE(board)
    line.SetShape(pcbnew.SHAPE_T_SEGMENT)
    line.SetStart(from_mm(*start))
    line.SetEnd(from_mm(*end))
    line.SetLayer(edge_layer)
    line.SetWidth(pcbnew.FromMM(0.1))
    board.Add(line)

filler = pcbnew.ZONE_FILLER(board)
filler.Fill(board.Zones())

pcbnew.SaveBoard(outfile, board)
print(f"Notch: {width_mm}mm wide x {depth_mm}mm deep, centered near ({target[0]:.2f}, {target[1]:.2f})")
print(f"Saved to {outfile}")
