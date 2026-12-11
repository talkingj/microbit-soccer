#!/bin/sh
# Build site/board/models/ (3D tab assets). See scripts/build-3d.py for details.
# Needs kicad-cli, openscad, python3 + numpy; gmsh for shell/fusion/*.step.
set -e
cd "$(dirname "$0")/.."
PY=python3
"$PY" -c 'import numpy' 2>/dev/null || PY=/usr/bin/python3
exec "$PY" scripts/build-3d.py "$@"
