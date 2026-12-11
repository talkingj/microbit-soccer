# micro:bit soccer robot shell

Parametric OpenSCAD shell for the RCJA micro:bit soccer carrier board
(`../Untitled.kicad_pcb`). Two parts: a hexagonal **base tray** the board
mounts into on printed standoffs, and a **top cover** with a central opening
for the upright micro:bit plus cutouts for the header/display.

![preview](preview.png)

## Files

- `microbit_soccer_shell.scad` — the parametric source. All dimensions and
  component positions are named parameters at the top of the file, taken
  directly from `Untitled.kicad_pcb` (`Edge.Cuts` hexagon vertices, and
  `at x y rot` for J2, U1–U6, SW1, LED1, J8, J12, J1/J3–J6, and mounting holes
  H1–H4). If the board layout changes, update the corresponding parameter
  block rather than re-deriving geometry.
- `preview.png` — rendered preview of both parts (tray + cover).

## Rendering

Requires `openscad` on `PATH` (tested with 2021.01).

```sh
# render both parts to STL (side by side, as laid out for printing)
openscad -o shell.stl microbit_soccer_shell.scad

# render just the tray or just the cover
openscad -D 'part="tray"'  -o tray.stl  microbit_soccer_shell.scad
openscad -D 'part="cover"' -o cover.stl microbit_soccer_shell.scad

# re-render the preview image
openscad --render --autocenter --viewall --projection=ortho \
  --imgsize=1600,1200 -o preview.png microbit_soccer_shell.scad
```

`openscad -o /path.stl microbit_soccer_shell.scad` with no warnings/errors and
`Simple: yes` in the STL export summary is the compile-clean check (both
`tray` and `cover` render to a single manifold solid each — CGAL reports
`Volumes: 2`, i.e. one solid + the unbounded outer space, which is correct for
an open-top/simple slab; `Volumes: 3` when rendering `part="both"` together is
also correct, since that's two disconnected solids).

## Print orientation

- **Tray**: print floor-down (as modelled) — flat hexagonal floor on the bed,
  walls and standoffs point up. No supports needed; standoffs and screw bosses
  are short verticals.
- **Cover**: print flat, opening-side either way — it's a simple slab with
  through-cuts, no overhangs.
- Both parts are laid out side-by-side (`part="both"`, the default) at a
  fixed offset so they can be sliced together on one bed if it's large enough
  (hex is ~104 mm point-to-point, so plan for a bed ≥ 230 mm in one axis, or
  slice the two STLs separately).

## Tolerance & fit

- `tolerance = 0.3` mm is applied per surface (board-to-cavity gap, screw
  boss clearance-hole growth) — a reasonable FDM default for 0.4 mm nozzles.
  Tighten to ~0.15–0.2 mm for a resin printer, loosen to ~0.4–0.5 mm if your
  printer runs oversized.
- `boss_id = 2.6` mm pilot holes are sized for **M3 self-tapping** into
  the printed boss (`boss_od = 6.5` mm gives enough wall around the pilot
  hole for FDM plastics). If you'd rather use heat-set inserts, resize
  `boss_id`/`boss_od` to match your insert's spec.

## Standoff height

`standoff_h = 12` mm, set to clear the tallest components on the board's
underside (electrolytic caps ~10 mm + margin) per `docs/review.md`. If the BOM
changes and a taller part ends up on the mounting face, bump `standoff_h`
accordingly — everything else (wall height, cover fit) derives from it.

## Openings — what's cut and why

| Opening | Component(s) | Where |
|---|---|---|
| `ir_windows` (×6) | U1–U6 IR receivers | tray wall, radially aligned to each receiver's outward face (60° spacing) |
| `switch_cutout` | SW1 power rocker | tray wall |
| `jst_exits` (×5) | J1, J3, J4, J5, J6 | tray wall (currently one slot per connector; J3/J4 and J5/J6 are adjacent enough to merge into two wider slots if you want fewer wall features — see `jst_positions` loop) |
| `microbit_slot` | J2 + upright micro:bit | top cover, centred on J2 |
| `header_windows` | J8 (2×5), J12 (2×4) | top cover |
| `display_window` | LED1 3-digit 7-seg | top cover |

Every opening is driven by the same `at x y rot` values used in the KiCad
file, via `translate()`/`rotate()`, so the shell and board can't drift apart —
edit the parameter, re-render, done.

## Known simplifications (tune before printing)

- `switch_w`/`switch_h`, `display_w`/`display_h`, `jst_slot_w`/`jst_slot_h`,
  and `ir_window_w`/`ir_window_h` are reasonable placeholder sizes, not
  measured against the exact part packages (KCD1 rocker, XL-SB2301SRWC,
  JST-XH housings, IRM-V838M3). Measure your actual parts and adjust before
  the final print.
- `attach_mode = "screw"` (6 bosses at the hexagon vertices, self-tapped M3);
  `attach_mode = "snap"` is named as a parameter for a future snap-fit variant
  but not yet implemented — screw bosses are the only working attach mode
  right now.
- No ventilation cutouts are modelled for the XL6008 boost converter / AMS1117
  LDO thermal load (see review.md H3) — add slots near U11/U10 if thermal
  testing shows they're needed.

## Physical fit

This has been verified to **compile cleanly and render as a valid manifold
solid** with all openings present and the outline matching the board's
hexagon. It has **not** been test-printed — check standoff height, opening
sizes, and the micro:bit slot fit against real parts before committing to a
final print.
