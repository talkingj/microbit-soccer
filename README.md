# RCJA micro:bit IR sensor

Carrier PCB for a RoboCup Junior Australia soccer robot built around a BBC micro:bit: battery input, 9 V boost, two TB6612FNG motor drivers, six IR receivers for ball tracking and a 3-digit battery display.

Docs and interactive board viewer: **https://talkingj.github.io/microbit-soccer/**

![The micro:bit IR sensor in its case](site/img/robot.png)

## Contents

| Path | What |
| --- | --- |
| `Untitled.kicad_sch`, `Untitled.kicad_pcb` | KiCad 10 schematic and board |
| `Untitled/` | Project symbol, footprint and 3D model libraries |
| `docs/` | Schematic PDF, BOM, JLCPCB BOM/CPL, renders |
| `firmware/` | Early standalone MakeCode programs |
| `shell/` | Case: Fusion 360 STL exports and an older OpenSCAD shell |
| `content/` | Docs pages as Markdown (see `EDITING.md`) |
| `site/` | The docs site (built, served by GitHub Pages) |
| `scripts/` | Build scripts for the site, renders and JLCPCB exports |

Program the robot with the MakeCode extension: https://github.com/talkingj/pxt-rcja-soccer

## Rebuilding the site

Needs KiCad 10 (`kicad-cli`), Python 3 with numpy, and OpenSCAD and gmsh for the case models.

```sh
scripts/build-site.sh       # schematic, board, nets
scripts/build-3d.sh         # 3D board and case models
python3 scripts/build-docs.py
```

## Licence

Hardware (KiCad files, case models): CERN-OHL-P v2, see `LICENSE-HARDWARE`.
Code and docs: MIT, see `LICENSE`.
`shell/fusion/microbit-edge-connector-J2.step` is the 4UCON 17809 model by Ray Benitez from [anthonykirby/kicad_microbit_connector](https://github.com/anthonykirby/kicad_microbit_connector), GPL v3.
