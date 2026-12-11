#!/usr/bin/env python3
"""Rotate every item on a KiCad PCB by a given angle around the board outline's
center, and save the result to a new file. Requires KiCad's bundled pcbnew
Python module (run via KiCad's own Python interpreter, not system python3).

Usage:
    rotate_board.py INPUT.kicad_pcb OUTPUT.kicad_pcb ANGLE_DEG [CENTER_X_MM CENTER_Y_MM]

If CENTER_X_MM/CENTER_Y_MM are omitted, the center of the board edge
(Edge.Cuts) bounding box is used.
"""
import sys

import pcbnew

infile = sys.argv[1]
outfile = sys.argv[2]
angle_deg = float(sys.argv[3])

board = pcbnew.LoadBoard(infile)

if len(sys.argv) >= 6:
    cx_mm, cy_mm = float(sys.argv[4]), float(sys.argv[5])
else:
    bbox = board.ComputeBoundingBox(aBoardEdgesOnly=True)
    center_iu = bbox.GetCenter()
    cx_mm = pcbnew.ToMM(center_iu.x)
    cy_mm = pcbnew.ToMM(center_iu.y)

center = pcbnew.VECTOR2I(pcbnew.FromMM(cx_mm), pcbnew.FromMM(cy_mm))
angle = pcbnew.EDA_ANGLE(angle_deg)

count = 0
for fp in board.GetFootprints():
    fp.Rotate(center, angle)
    count += 1
for t in board.GetTracks():
    t.Rotate(center, angle)
    count += 1
for z in board.Zones():
    z.Rotate(center, angle)
    count += 1
for d in board.GetDrawings():
    d.Rotate(center, angle)
    count += 1

pcbnew.SaveBoard(outfile, board)
print(f"Rotated {count} items by {angle_deg} deg around ({cx_mm:.4f}, {cy_mm:.4f}) mm")
print(f"Saved to {outfile}")
