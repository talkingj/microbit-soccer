#!/usr/bin/env python3
"""Round the corners of a board's Edge.Cuts outline with a fixed radius.

Reads the closed loop of Edge.Cuts gr_line segments, and for each vertex
trims the two adjacent edges back and inserts a tangent arc of the given
radius, i.e. a standard polygon corner fillet. Only handles outlines made
of straight gr_line segments (this board's hex outline); arcs already on
Edge.Cuts are left alone and just re-added unchanged.

Run with KiCad's bundled Python (has the pcbnew module).

Usage:
    fillet_board_edges.py INPUT.kicad_pcb OUTPUT.kicad_pcb RADIUS_MM
"""
import math
import sys

import pcbnew

infile = sys.argv[1]
outfile = sys.argv[2]
radius_mm = float(sys.argv[3])

board = pcbnew.LoadBoard(infile)
edge_layer = pcbnew.Edge_Cuts

# Collect existing straight Edge.Cuts segments and any non-line Edge.Cuts
# items (arcs/circles), which we leave untouched.
lines = []
other_items = []
for d in list(board.GetDrawings()):
    if d.GetLayer() != edge_layer:
        continue
    if d.GetShape() == pcbnew.SHAPE_T_SEGMENT:
        lines.append(d)
    else:
        other_items.append(d)

if not lines:
    sys.exit("No straight Edge.Cuts segments found -- nothing to fillet.")

# Build the ordered vertex loop by chaining segment endpoints.
def pt(v):
    return (v.x, v.y)

segments = [(pt(l.GetStart()), pt(l.GetEnd())) for l in lines]
remaining = segments[1:]
loop = [segments[0][0], segments[0][1]]
while remaining:
    last = loop[-1]
    for i, (a, b) in enumerate(remaining):
        if a == last:
            loop.append(b)
            remaining.pop(i)
            break
        if b == last:
            loop.append(a)
            remaining.pop(i)
            break
    else:
        sys.exit("Edge.Cuts segments don't form a single closed loop.")

if loop[0] == loop[-1]:
    loop.pop()

n = len(loop)
radius_iu = pcbnew.FromMM(radius_mm)


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def norm(v):
    length = math.hypot(v[0], v[1])
    return (v[0] / length, v[1] / length)


def add(a, b):
    return (a[0] + b[0], a[1] + b[1])


def scale(v, s):
    return (v[0] * s, v[1] * s)


new_lines = []  # list of (start, end) in IU
new_arcs = []  # list of (start, mid, end) in IU

tangent_in = [None] * n  # tangent point on incoming edge, per vertex
tangent_out = [None] * n  # tangent point on outgoing edge, per vertex
arc_geom = [None] * n

for i in range(n):
    prev_v = loop[(i - 1) % n]
    v = loop[i]
    next_v = loop[(i + 1) % n]

    dir_in = norm(sub(prev_v, v))  # from v back towards prev
    dir_out = norm(sub(next_v, v))  # from v towards next

    dot = max(-1.0, min(1.0, dir_in[0] * dir_out[0] + dir_in[1] * dir_out[1]))
    theta = math.acos(dot)  # interior angle at this vertex
    half = theta / 2.0

    t = radius_iu / math.tan(half)
    dist_to_center = radius_iu / math.sin(half)

    bis = norm(add(dir_in, dir_out))
    center = add(v, scale(bis, dist_to_center))

    a_in = add(v, scale(dir_in, t))  # tangent point on the incoming edge
    a_out = add(v, scale(dir_out, t))  # tangent point on the outgoing edge

    tangent_in[i] = a_in
    tangent_out[i] = a_out

    # Midpoint of the arc: along the bisector direction from the vertex,
    # at distance (dist_to_center - radius) -- i.e. the point on the arc
    # closest to the vertex.
    mid = add(v, scale(bis, dist_to_center - radius_iu))
    arc_geom[i] = (a_in, mid, a_out)

for i in range(n):
    v = loop[i]
    next_v = loop[(i + 1) % n]
    # Edge from this vertex's outgoing tangent point to the next vertex's
    # incoming tangent point.
    new_lines.append((tangent_out[i], tangent_in[(i + 1) % n]))
    new_arcs.append(arc_geom[i])

for l in lines:
    board.Remove(l)

for start, end in new_lines:
    seg = pcbnew.PCB_SHAPE(board)
    seg.SetShape(pcbnew.SHAPE_T_SEGMENT)
    seg.SetStart(pcbnew.VECTOR2I(int(round(start[0])), int(round(start[1]))))
    seg.SetEnd(pcbnew.VECTOR2I(int(round(end[0])), int(round(end[1]))))
    seg.SetLayer(edge_layer)
    seg.SetWidth(pcbnew.FromMM(0.1))
    board.Add(seg)

for start, mid, end in new_arcs:
    arc = pcbnew.PCB_SHAPE(board)
    arc.SetShape(pcbnew.SHAPE_T_ARC)
    arc.SetArcGeometry(
        pcbnew.VECTOR2I(int(round(start[0])), int(round(start[1]))),
        pcbnew.VECTOR2I(int(round(mid[0])), int(round(mid[1]))),
        pcbnew.VECTOR2I(int(round(end[0])), int(round(end[1]))),
    )
    arc.SetLayer(edge_layer)
    arc.SetWidth(pcbnew.FromMM(0.1))
    board.Add(arc)

filler = pcbnew.ZONE_FILLER(board)
filler.Fill(board.Zones())

pcbnew.SaveBoard(outfile, board)
print(f"Filleted {n} corners with {radius_mm}mm radius; saved to {outfile}")
