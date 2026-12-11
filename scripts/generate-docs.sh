#!/usr/bin/env bash
# Regenerates board renders, schematic PDF/overview, and BOM in docs/.
# Requires kicad-cli (KiCad 9+) and rsvg-convert on PATH.
set -euo pipefail

cd "$(dirname "$0")/.."

PCB="Untitled.kicad_pcb"
SCH="Untitled.kicad_sch"
OUT="docs"

mkdir -p "$OUT"

echo "==> Rendering PCB top view"
kicad-cli pcb render \
  --side top --quality high --floor --background opaque \
  --width 1600 --height 1200 \
  -o "$OUT/render-top.png" "$PCB"

echo "==> Rendering PCB bottom view"
kicad-cli pcb render \
  --side bottom --quality high --floor --background opaque \
  --width 1600 --height 1200 \
  -o "$OUT/render-bottom.png" "$PCB"

echo "==> Rendering PCB isometric view"
kicad-cli pcb render \
  --quality high --floor --background opaque --perspective \
  --rotate "-30,0,-45" --zoom 1.1 \
  --width 1600 --height 1200 \
  -o "$OUT/render-iso.png" "$PCB"

echo "==> Exporting schematic PDF"
kicad-cli sch export pdf -o "$OUT/schematic.pdf" "$SCH"

echo "==> Rendering schematic overview PNG"
TMP_SVG_DIR="$(mktemp -d)"
kicad-cli sch export svg -o "$TMP_SVG_DIR" "$SCH"
rsvg-convert -w 2400 "$TMP_SVG_DIR"/*.svg -o "$OUT/schematic-overview.png"
rm -rf "$TMP_SVG_DIR"

echo "==> Exporting BOM"
kicad-cli sch export bom \
  --fields "Reference,Value,Footprint,QUANTITY,Manufacturer,MPN,LCSC Part,Datasheet" \
  --labels "References,Value,Footprint,Qty,Manufacturer,MPN,LCSC Part,Datasheet" \
  --group-by "Value,Footprint,MPN" \
  --sort-field "Reference" \
  -o "$OUT/bom.csv" "$SCH"

echo "==> Building Markdown BOM table"
python3 - "$OUT/bom.csv" "$OUT/bom.md" <<'PY'
import csv, sys

src, dst = sys.argv[1], sys.argv[2]
with open(src, newline="") as f:
    rows = list(csv.reader(f))

header, body = rows[0], rows[1:]
total_qty = sum(int(r[3]) for r in body)

with open(dst, "w") as f:
    f.write(f"Line items: {len(body)} &nbsp;|&nbsp; Total parts: {total_qty}\n\n")
    f.write("| " + " | ".join(header) + " |\n")
    f.write("|" + "|".join(["---"] * len(header)) + "|\n")
    for r in body:
        cells = [c.replace("|", "\\|") for c in r]
        f.write("| " + " | ".join(cells) + " |\n")
PY

echo "==> Splicing BOM table into README.md"
python3 - "$OUT/bom.md" "README.md" <<'PY'
import sys

bom_path, readme_path = sys.argv[1], sys.argv[2]
start, end = "<!-- BOM_TABLE_START -->", "<!-- BOM_TABLE_END -->"

with open(bom_path) as f:
    bom = f.read().rstrip("\n")
with open(readme_path) as f:
    readme = f.read()

i, j = readme.index(start), readme.index(end)
readme = readme[: i + len(start)] + "\n" + bom + "\n" + readme[j:]

with open(readme_path, "w") as f:
    f.write(readme)
PY

echo "==> Exporting JLCPCB-style BOM (docs/bom-jlcpcb.csv, DNP/unsourced parts excluded, refs range-compressed)"
kicad-cli sch export bom \
  --fields "Reference,Value,Footprint,LCSC Part,DNP" \
  --labels "Ref,Value,Footprint,LCSC,DNP" \
  --ref-range-delimiter "" \
  -o /tmp/generate-docs-ungrouped-bom.csv "$SCH"

python3 - /tmp/generate-docs-ungrouped-bom.csv "$OUT/bom-jlcpcb.csv" <<'PY'
import csv, re, sys

src, dst = sys.argv[1], sys.argv[2]

def natkey(ref):
    m = re.match(r'([A-Za-z]+)(\d+)', ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)

def compress_refs(refs):
    groups = {}
    for r in refs:
        m = re.match(r'([A-Za-z]+)(\d+)', r)
        prefix, num = m.group(1), int(m.group(2))
        groups.setdefault(prefix, []).append(num)
    parts = []
    for prefix, nums in groups.items():
        nums = sorted(nums)
        i = 0
        while i < len(nums):
            j = i
            while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                j += 1
            parts.append(f"{prefix}{nums[i]}-{prefix}{nums[j]}" if j > i else f"{prefix}{nums[i]}")
            i = j + 1
    return parts

with open(src, newline="") as f:
    rows = list(csv.DictReader(f))

groups = {}
for r in rows:
    if r["DNP"].strip() or not r["LCSC"].strip():
        continue
    key = (r["Value"], r["Footprint"], r["LCSC"])
    groups.setdefault(key, []).append(r["Ref"])

ordered = sorted(groups.items(), key=lambda kv: natkey(sorted(kv[1], key=natkey)[0]))

with open(dst, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Designator", "Comment", "Footprint", "LCSC Part #"])
    for (value, footprint, lcsc), refs in ordered:
        w.writerow([",".join(compress_refs(sorted(refs, key=natkey))), value, footprint, lcsc])
PY

echo "==> Exporting JLCPCB-style CPL (docs/cpl-jlcpcb.csv, DNP parts excluded)"
kicad-cli pcb export pos \
  --output /tmp/generate-docs-pos-raw.csv \
  --side both --format csv --units mm --use-drill-file-origin --exclude-dnp \
  "$PCB"

python3 - /tmp/generate-docs-pos-raw.csv "$OUT/cpl-jlcpcb.csv" <<'PY'
import csv, re, sys

src, dst = sys.argv[1], sys.argv[2]

def natkey(ref):
    m = re.match(r'([A-Za-z]+)(\d+)', ref)
    return (m.group(1), int(m.group(2))) if m else (ref, 0)

with open(src, newline="") as f:
    rows = list(csv.DictReader(f))

with open(dst, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
    for r in sorted(rows, key=lambda r: natkey(r["Ref"])):
        w.writerow([r["Ref"], r["PosX"], r["PosY"], r["Side"], r["Rot"]])
PY

rm -f /tmp/generate-docs-ungrouped-bom.csv /tmp/generate-docs-pos-raw.csv

echo "==> Done. Outputs in $OUT/"
