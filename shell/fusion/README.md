# Fusion case exports

`scripts/build-3d.sh` turns these into `site/board/models/robot.glb` (the 3D tab and `site/board/robot.html`).
Re-export from Fusion, drop the file here and re-run the script.

| File | Part |
| --- | --- |
| test12.obj | Full Fusion assembly (OBJ, any name; newest .obj wins). Case parts come from here; its PCB and components are dropped and the KiCad board is used instead. Frame and units are found from its board solid. |
| microbit-edge-connector-J2.step | micro:bit edge connector at J2, board frame (GPL, from anthonykirby/kicad_microbit_connector) |
| body.stl, lid.stl | Older separate exports (Oct 2026). Skipped when the assembly has the same part. |
| battery-frame.stl, mount.stl | Battery frame and mount, not in the assembly yet: shown as "Top frame" (off by default) |
| _board-reference.stl | Board in the old export frame, not used |

The separate STLs share an older frame, 1 mm lower and 0.3 mm off in Y; the build matches body.stl to the
assembly body and shifts them to suit. Motor brackets were exported in their own local frame, so they're not included.
