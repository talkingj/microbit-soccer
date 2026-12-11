#!/usr/bin/env bash
# Rotates a copy of the board (so the round outline packs into a 100x100mm
# JLCPCB pricing tile) and exports JLCPCB-ready gerbers, drill files, BOM,
# and CPL/placement file. The source Untitled.kicad_pcb/.kicad_sch are never
# touched -- all work happens on a temp copy.
#
# Usage: scripts/export-jlcpcb.sh [ANGLE_DEG] [OUTPUT_DIR]
#   ANGLE_DEG   default 15 (the angle that packs this board's hex outline
#               into a 100x100mm square -- recompute if the outline changes)
#   OUTPUT_DIR  default ~/Downloads/microbit-soccer-jlcpcb
#
# Requires kicad-cli (KiCad 10+) and KiCad's bundled Python (for pcbnew).
set -euo pipefail

cd "$(dirname "$0")/.."

ANGLE="${1:-15}"
OUT="${2:-$HOME/Downloads/microbit-soccer-jlcpcb}"

PCB="Untitled.kicad_pcb"
SCH="Untitled.kicad_sch"
PROJ="Untitled.kicad_pro"
DRU="Untitled.kicad_dru"
PRL="Untitled.kicad_prl"
FPLIB="fp-lib-table"

# KiCad's bundled Python is what has the pcbnew module -- system python3 doesn't.
KICAD_PY=""
for candidate in \
  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/Current/bin/python3 \
  /Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/Versions/*/bin/python3
do
  if [ -x "$candidate" ]; then
    KICAD_PY="$candidate"
    break
  fi
done
if [ -z "$KICAD_PY" ]; then
  echo "Could not find KiCad's bundled Python (needed for pcbnew). Is KiCad installed in /Applications?" >&2
  exit 1
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

echo "==> Copying project context (design rules, netclasses) into scratch dir"
cp "$PROJ" "$WORK/$PROJ"
cp "$DRU" "$WORK/$DRU" 2>/dev/null || true
cp "$PRL" "$WORK/$PRL" 2>/dev/null || true
cp "$FPLIB" "$WORK/$FPLIB" 2>/dev/null || true
mkdir -p "$WORK/Untitled"
cp -R "Untitled/local_footprints.pretty" "$WORK/Untitled/local_footprints.pretty" 2>/dev/null || true

echo "==> Rotating a copy of the board by ${ANGLE} deg"
"$KICAD_PY" scripts/rotate_board.py "$PCB" "$WORK/$PCB" "$ANGLE"

echo "==> Running DRC on the rotated copy"
DRC_REPORT="$WORK/drc-report.txt"
kicad-cli pcb drc --exit-code-violations -o "$DRC_REPORT" "$WORK/$PCB" || true
UNEXPECTED=$(awk '/^\[/ && !/\[lib_footprint_mismatch\]/' "$DRC_REPORT" | wc -l | tr -d ' ')
if [ "$UNEXPECTED" != "0" ]; then
  echo "!! DRC found violations beyond the usual lib_footprint_mismatch warnings:"
  grep '^\[' "$DRC_REPORT" | grep -v '\[lib_footprint_mismatch\]'
  echo "!! Full report: $DRC_REPORT (not cleaned up -- inspect before trusting the export)"
  trap - EXIT
  exit 1
fi
echo "    DRC clean (only expected lib_footprint_mismatch warnings, if any)."

mkdir -p "$OUT"
GERBER_DIR="$WORK/gerbers"
mkdir -p "$GERBER_DIR"

echo "==> Exporting gerbers"
kicad-cli pcb export gerbers \
  --output "$GERBER_DIR" \
  --layers "F.Cu,B.Cu,F.Paste,B.Paste,F.Silkscreen,B.Silkscreen,F.Mask,B.Mask,Edge.Cuts" \
  --use-drill-file-origin \
  --check-zones \
  "$WORK/$PCB"

echo "==> Exporting drill files"
kicad-cli pcb export drill \
  --output "$GERBER_DIR/" \
  --format excellon \
  --drill-origin absolute \
  --excellon-zeros-format decimal \
  --excellon-units mm \
  --excellon-separate-th \
  "$WORK/$PCB"

echo "==> Zipping gerbers + drill files"
rm -f "$OUT/microbit-soccer_Gerbers.zip"
(cd "$GERBER_DIR" && zip -j -q "$OUT/microbit-soccer_Gerbers.zip" ./*)

echo "==> Exporting CPL / placement file (rotated positions, SMD parts only)"
RAW_POS="$WORK/pos-raw.csv"
kicad-cli pcb export pos \
  --output "$RAW_POS" \
  --side both --format csv --units mm --use-drill-file-origin --smd-only --exclude-dnp \
  "$WORK/$PCB"

# JLCPCB's CPL importer wants an exact "Designator,Mid X,Mid Y,Layer,Rotation"
# header, rotation normalized to [0, 360), and Layer as Top/Bottom -- KiCad's
# raw export ("Ref,Val,Package,PosX,PosY,Rot,Side" with signed rotation and
# lowercase side) makes JLC's uploader fail with "error processing CPL file".
python3 - "$RAW_POS" "$OUT/CPL.csv" <<'PY'
import csv, sys

src, dst = sys.argv[1], sys.argv[2]
with open(src, newline="") as f:
    rows = list(csv.reader(f))

header, body = rows[0], rows[1:]
idx = {name: i for i, name in enumerate(header)}

with open(dst, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
    for r in body:
        rot = float(r[idx["Rot"]]) % 360.0
        layer = r[idx["Side"]].strip().capitalize()  # top/bottom -> Top/Bottom
        w.writerow([r[idx["Ref"]], r[idx["PosX"]], r[idx["PosY"]], layer, f"{rot:.4f}"])
PY

echo "==> Exporting BOM (from the original, un-rotated schematic)"
# --ref-range-delimiter '' is required: JLCPCB's BOM/CPL cross-check does not
# expand "C1-C6"-style ranges, it treats the whole range as one literal
# (nonexistent) designator, so every grouped reference must be spelled out.
kicad-cli sch export bom \
  --output "$OUT/BOM.csv" \
  --fields 'Reference,Value,Footprint,LCSC Part,QUANTITY,DNP' \
  --labels 'Designator,Value,Footprint,LCSC Part #,Qty,DNP' \
  --group-by 'Value,Footprint,LCSC Part' \
  --ref-range-delimiter '' \
  "$SCH"

echo "==> Filtering BOM to designators that actually appear in the CPL"
# JLCPCB requires every designator in BOM.csv to also appear in CPL.csv.
# The schematic BOM naturally includes hand-solder parts (DNP'd SMD parts,
# and all through-hole connectors/switches, which CPL always excludes since
# it's an SMT-only placement file) -- those must be dropped here or JLCPCB's
# importer rejects the whole assembly with "designators don't exist in CPL".
python3 - "$OUT/CPL.csv" "$OUT/BOM.csv" <<'PY'
import csv, sys

cpl_path, bom_path = sys.argv[1], sys.argv[2]

with open(cpl_path, newline="") as f:
    cpl_refs = {row["Designator"] for row in csv.DictReader(f)}

with open(bom_path, newline="") as f:
    rows = list(csv.reader(f))
header, body = rows[0], rows[1:]
designator_idx = header.index("Designator")

kept = []
dropped = []
for r in body:
    refs = [x for x in r[designator_idx].split(",") if x]
    keep_refs = [x for x in refs if x in cpl_refs]
    if keep_refs:
        r = list(r)
        r[designator_idx] = ",".join(keep_refs)
        kept.append(r)
    dropped.extend(x for x in refs if x not in cpl_refs)

with open(bom_path, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(header)
    w.writerows(kept)

if dropped:
    print(f"    Dropped {len(dropped)} hand-solder/DNP designators from BOM.csv: {','.join(sorted(dropped))}")
PY

echo "==> Done. JLCPCB-ready files in $OUT/"
ls -la "$OUT"
