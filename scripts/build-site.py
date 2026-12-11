#!/usr/bin/env python3
"""Build the static schematic/PCB cross-probe site assets in site/.

Outputs:
  site/board/schematic.svg  kicad-cli schematic export, white background, no sheet border
  site/board/board.svg    selected PCB layers merged into one SVG, one <g id="layer-X"> per layer
  site/board/data.json      parts, nets, pads and bounding boxes in the SVGs' user units (mm)
  site/board/nets-geom.json per net: PCB tracks, vias, filled zones and schematic wire segments

Both SVGs use KiCad's native mm coordinates (page origin, Y down), so file
coordinates map 1:1 onto SVG user units. The board SVG keeps that coordinate
system and only crops the viewBox to the Edge.Cuts outline.

Python 3 stdlib only. Needs kicad-cli on PATH (or KICAD_CLI env var).
"""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCH = os.path.join(ROOT, "Untitled.kicad_sch")
PCB = os.path.join(ROOT, "Untitled.kicad_pcb")
OUT = os.path.join(ROOT, "site", "board")
KICAD_CLI = os.environ.get("KICAD_CLI") or shutil.which("kicad-cli") or "/opt/homebrew/bin/kicad-cli"

BOARD_MARGIN = 2.0  # mm around the Edge.Cuts outline (and any overhanging footprint)
SCH_MARGIN = 5.0  # mm around the schematic content

# Draw order bottom -> top. (layer, colour, group opacity)
PCB_LAYERS = [
    ("B.Silkscreen", "#8c7fae", 0.8),
    ("B.Cu", "#4d7fc4", 0.6),
    ("F.Cu", "#c83434", 0.6),
    ("F.Fab", "#9a9a9a", 0.8),
    ("F.Silkscreen", "#333333", 0.9),
    ("Edge.Cuts", "#8a6a10", 1.0),
]


# ---------------------------------------------------------------- s-expr

_TOK = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)


def parse_sexpr(text):
    stack = [[]]
    pos = 0
    n = len(text)
    while pos < n:
        m = _TOK.match(text, pos)
        if not m:
            if text[pos:].strip() == "":
                break
            raise ValueError("bad s-expr at %d" % pos)
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            lst = stack.pop()
            stack[-1].append(lst)
        elif m.group(3) is not None:
            s = m.group(3)
            if "\\" in s:
                s = re.sub(r"\\(.)", lambda mm: {"n": "\n", "t": "\t"}.get(mm.group(1), mm.group(1)), s)
            stack[-1].append(Str(s))
        else:
            stack[-1].append(m.group(4))
    return stack[0][0]


class Str(str):
    """Quoted string token (so it is never mistaken for a keyword)."""


def kids(node, name):
    return [c for c in node if isinstance(c, list) and c and c[0] == name and not isinstance(c[0], Str)]


def kid(node, name):
    for c in node:
        if isinstance(c, list) and c and c[0] == name and not isinstance(c[0], Str):
            return c
    return None


def num(node, name, idx=1, default=0.0):
    k = kid(node, name)
    if k is None or len(k) <= idx:
        return default
    try:
        return float(k[idx])
    except ValueError:
        return default


def xy(node, name):
    k = kid(node, name)
    if k is None:
        return None
    return (float(k[1]), float(k[2]))


def prop(node, key):
    for p in kids(node, "property"):
        if len(p) > 2 and p[1] == key:
            return str(p[2])
    return None


# ---------------------------------------------------------------- geometry helpers

def arc_points(s, m, e, steps=24):
    """Points along a 3-point arc (start, mid, end)."""
    ax, ay = s
    bx, by = m
    cx, cy = e
    d = 2 * (ax * (by - cy) + bx * (cy - ay) + cx * (ay - by))
    if abs(d) < 1e-12:
        return [s, m, e]
    ux = ((ax * ax + ay * ay) * (by - cy) + (bx * bx + by * by) * (cy - ay) + (cx * cx + cy * cy) * (ay - by)) / d
    uy = ((ax * ax + ay * ay) * (cx - bx) + (bx * bx + by * by) * (ax - cx) + (cx * cx + cy * cy) * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)
    a0 = math.atan2(ay - uy, ax - ux)
    a1 = math.atan2(by - uy, bx - ux)
    a2 = math.atan2(cy - uy, cx - ux)

    def norm(a):
        return a % (2 * math.pi)

    sweep = norm(a2 - a0)
    if norm(a1 - a0) > sweep:  # mid not on the ccw path, go the other way
        sweep = sweep - 2 * math.pi
    return [(ux + r * math.cos(a0 + sweep * i / steps), uy + r * math.sin(a0 + sweep * i / steps))
            for i in range(steps + 1)]


def circle_points(c, r, steps=24):
    return [(c[0] + r * math.cos(2 * math.pi * i / steps), c[1] + r * math.sin(2 * math.pi * i / steps))
            for i in range(steps)]


def bbox(points):
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return (min(xs), min(ys), max(xs), max(ys))


def rbox(b, nd=4):
    if b is None:
        return None
    return {"x": round(b[0], nd), "y": round(b[1], nd), "w": round(b[2] - b[0], nd), "h": round(b[3] - b[1], nd)}


def graphic_points(g, start="start", end="end"):
    """Sample points from an s-expr graphic item (lib symbol or footprint/board graphic)."""
    t = g[0]
    pts = []
    if t in ("rectangle", "fp_rect", "gr_rect"):
        a, b = xy(g, "start"), xy(g, "end")
        pts = [a, (b[0], a[1]), b, (a[0], b[1])]
    elif t in ("polyline", "fp_poly", "gr_poly", "bezier", "fp_curve", "gr_curve"):
        p = kid(g, "pts")
        if p:
            pts = [(float(q[1]), float(q[2])) for q in kids(p, "xy")]
    elif t in ("fp_line", "gr_line"):
        pts = [xy(g, "start"), xy(g, "end")]
    elif t in ("circle",):
        c = xy(g, "center")
        r = num(g, "radius")
        pts = circle_points(c, r)
    elif t in ("fp_circle", "gr_circle"):
        c, e = xy(g, "center"), xy(g, "end")
        pts = circle_points(c, math.hypot(e[0] - c[0], e[1] - c[1]))
    elif t in ("arc", "fp_arc", "gr_arc"):
        s, m, e = xy(g, "start"), xy(g, "mid"), xy(g, "end")
        if s and m and e:
            pts = arc_points(s, m, e)
    return [p for p in pts if p is not None]


# ---------------------------------------------------------------- kicad-cli

def run(cmd):
    print("+ " + " ".join(cmd), file=sys.stderr)
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode != 0:
        sys.stderr.write(r.stdout)
        raise SystemExit("command failed: %s" % " ".join(cmd))


def read_viewbox(svg_text):
    m = re.search(r'viewBox="([^"]+)"', svg_text)
    return [float(v) for v in m.group(1).split()]


def export_schematic(tmp, content_box):
    d = os.path.join(tmp, "sch")
    os.makedirs(d)
    run([KICAD_CLI, "sch", "export", "svg", "--exclude-drawing-sheet", "-o", d, SCH])
    src = [f for f in os.listdir(d) if f.endswith(".svg")]
    if len(src) != 1:
        raise SystemExit("expected one schematic SVG, got %r" % src)
    text = open(os.path.join(d, src[0]), encoding="utf-8").read()
    # Theme background (first full-page rect) -> white.
    text = re.sub(r'(<g style="fill:)#[0-9A-Fa-f]{6}(; fill-opacity:1\.0000; \s*stroke:)#[0-9A-Fa-f]{6}'
                  r'(; stroke-width:0\.0001;[^>]*>\s*<rect x="0\.000000" y="0\.000000")',
                  r"\1#FFFFFF\2#FFFFFF\3", text, count=1)
    text = re.sub(r"<title>.*?</title>", "<title>Schematic</title>", text, count=1, flags=re.S)
    # Crop to the drawn content (page coordinates are kept, only the viewBox moves).
    if content_box:
        x0, y0 = content_box[0] - SCH_MARGIN, content_box[1] - SCH_MARGIN
        w = content_box[2] - content_box[0] + 2 * SCH_MARGIN
        h = content_box[3] - content_box[1] + 2 * SCH_MARGIN
        text = re.sub(r'width="[^"]*" height="[^"]*" viewBox="[^"]*"',
                      'width="%.4fmm" height="%.4fmm" viewBox="%.4f %.4f %.4f %.4f"' % (w, h, x0, y0, w, h),
                      text, count=1)
        text = text.replace("</desc>", '</desc>\n<rect x="%.4f" y="%.4f" width="%.4f" height="%.4f" fill="#FFFFFF"/>'
                            % (x0, y0, w, h), 1)
    with open(os.path.join(OUT, "schematic.svg"), "w", encoding="utf-8") as f:
        f.write(text)
    return read_viewbox(text)


_COLOUR = re.compile(r"#[0-9A-Fa-f]{6}\b")


def export_board(tmp, edge_box):
    d = os.path.join(tmp, "pcb")
    os.makedirs(d)
    minx = edge_box[0] - BOARD_MARGIN
    miny = edge_box[1] - BOARD_MARGIN
    w = edge_box[2] - edge_box[0] + 2 * BOARD_MARGIN
    h = edge_box[3] - edge_box[1] + 2 * BOARD_MARGIN
    vb = [round(minx, 4), round(miny, 4), round(w, 4), round(h, 4)]
    groups = []
    for layer, colour, opacity in PCB_LAYERS:
        path = os.path.join(d, layer + ".svg")
        # page-size-mode 1 keeps the board's native page coordinates (no crop offset)
        run([KICAD_CLI, "pcb", "export", "svg", "--mode-single", "-l", layer,
             "--exclude-drawing-sheet", "--page-size-mode", "1", "-o", path, PCB])
        text = open(path, encoding="utf-8").read()
        m = re.search(r"</desc>(.*)</svg>", text, re.S)
        body = m.group(1) if m else ""

        def recolour(mm):
            c = mm.group(0).upper()
            return c if c == "#FFFFFF" else colour  # keep white drill holes

        body = _COLOUR.sub(recolour, body).strip()
        groups.append('<g id="layer-%s" style="opacity:%s">\n%s\n</g>' % (layer, opacity, body))
    svg = (
        '<?xml version="1.0" standalone="no"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1"\n'
        '  width="%.4fmm" height="%.4fmm" viewBox="%.4f %.4f %.4f %.4f">\n'
        "<title>Board</title>\n"
        '<rect x="%.4f" y="%.4f" width="%.4f" height="%.4f" fill="#FFFFFF"/>\n'
        "%s\n</svg>\n"
    ) % (w, h, vb[0], vb[1], vb[2], vb[3], vb[0], vb[1], vb[2], vb[3], "\n".join(groups))
    with open(os.path.join(OUT, "board.svg"), "w", encoding="utf-8") as f:
        f.write(svg)
    return vb


def export_netlist(tmp):
    path = os.path.join(tmp, "netlist.xml")
    run([KICAD_CLI, "sch", "export", "netlist", "--format", "kicadxml", "-o", path, SCH])
    return ET.parse(path).getroot()


# ---------------------------------------------------------------- schematic geometry

def sch_transform(at, rot, mirror):
    """Return f(lib_x, lib_y) -> schematic page coords (Y down)."""
    ox, oy = at
    a = math.radians(rot)
    ca, sa = round(math.cos(a), 9), round(math.sin(a), 9)

    def f(x, y):
        y = -y  # library is Y-up
        # rotation is counter-clockwise on screen (screen Y down)
        rx = x * ca + y * sa
        ry = -x * sa + y * ca
        if mirror == "x":
            ry = -ry
        elif mirror == "y":
            rx = -rx
        return (ox + rx, oy + ry)

    return f


def lib_units(libsym, unit, body_style):
    """Graphic items and pins for one unit/body style of a library symbol."""
    name = str(libsym[1]).split(":")[-1]
    items = []
    for sub in kids(libsym, "symbol"):
        m = re.match(r"^(.*)_(\d+)_(\d+)$", str(sub[1]))
        if not m:
            continue
        u, s = int(m.group(2)), int(m.group(3))
        if u not in (0, unit) or s not in (0, body_style):
            continue
        items.extend(c for c in sub if isinstance(c, list))
    return items


def schematic_geometry():
    tree = parse_sexpr(open(SCH, encoding="utf-8").read())
    libs = {str(s[1]): s for s in kids(kid(tree, "lib_symbols") or [], "symbol")}
    out = {}
    content = []  # every drawn thing, for cropping the SVG viewBox
    conn = {"wires": [], "junctions": [], "labels": [], "pins": []}
    for w in kids(tree, "wire"):
        p = kid(w, "pts")
        pts = [(float(q[1]), float(q[2])) for q in kids(p, "xy")] if p else []
        conn["wires"] += [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
    for j in kids(tree, "junction"):
        conn["junctions"].append(xy(j, "at"))
    for t in ("label", "global_label", "hierarchical_label"):
        for l in kids(tree, t):
            conn["labels"].append((str(l[1]), xy(l, "at")))
    for t in ("wire", "bus", "polyline"):
        for w in kids(tree, t):
            content += graphic_points(["polyline"] + w[1:])
    for t in ("label", "global_label", "hierarchical_label", "junction", "no_connect", "text", "text_box"):
        for l in kids(tree, t):
            a = kid(l, "at")
            if a:
                content.append((float(a[1]), float(a[2])))
    for sym in kids(tree, "symbol"):
        ref = prop(sym, "Reference") or ""
        for pr in kids(sym, "property"):
            a = kid(pr, "at")
            hk = kid(pr, "hide")
            hidden = (hk is not None and (len(hk) == 1 or hk[1] == "yes")) or "hide" in pr
            if a and not hidden and str(pr[2]):
                content.append((float(a[1]), float(a[2])))
        lib = libs.get(str(kid(sym, "lib_id")[1]))
        if lib is None:
            continue
        at = kid(sym, "at")
        rot = float(at[3]) if len(at) > 3 else 0.0
        mk = kid(sym, "mirror")
        f = sch_transform((float(at[1]), float(at[2])), rot, str(mk[1]) if mk else None)
        unit = int(num(sym, "unit", default=1))
        style = int(num(sym, "body_style", default=1)) or 1
        is_power = ref.startswith("#") and str(kid(sym, "lib_id")[1]).startswith("power:") or kid(lib, "power") is not None
        pts, pins = [], {}
        for it in lib_units(lib, unit, style):
            if it[0] == "pin":
                pa = kid(it, "at")
                px, py, pang = float(pa[1]), float(pa[2]), float(pa[3]) if len(pa) > 3 else 0.0
                ln = num(it, "length")
                ex = px + ln * math.cos(math.radians(pang))
                ey = py + ln * math.sin(math.radians(pang))
                p0, p1 = f(px, py), f(ex, ey)
                pts += [p0, p1]
                n = kid(it, "number")
                if n:
                    pins[str(n[1])] = p0
                    conn["pins"].append((p0, ref, str(n[1]), (prop(sym, "Value") or "") if is_power else None))
            else:
                pts += [f(x, y) for x, y in graphic_points(it)]
        b = bbox(pts)
        content += pts
        if ref.startswith("#"):
            continue
        if ref in out and out[ref]["bbox"] and b:  # multi-unit: union
            o = out[ref]["bbox"]
            b = (min(o[0], b[0]), min(o[1], b[1]), max(o[2], b[2]), max(o[3], b[3]))
            pins.update(out[ref]["pins"])
        out[ref] = {"bbox": b, "pins": pins}
    return out, bbox(content), conn


def _on_segment(p, a, b, tol=1e-3):
    """True if p lies on segment a-b (strictly inside, not at an end)."""
    (px, py), (ax, ay), (bx, by) = p, a, b
    if not (min(ax, bx) - tol <= px <= max(ax, bx) + tol and min(ay, by) - tol <= py <= max(ay, by) + tol):
        return False
    dx, dy = bx - ax, by - ay
    ln = math.hypot(dx, dy)
    if ln < tol:
        return False
    if abs((px - ax) * dy - (py - ay) * dx) / ln > tol:
        return False
    return math.hypot(px - ax, py - ay) > tol and math.hypot(px - bx, py - by) > tol


def schematic_nets(conn, pin_net, net_names):
    """Assign schematic wire segments to netlist nets.

    Union-find over connection points: wire ends, junctions, pin ends and label
    anchors at the same spot join; a point landing mid-wire joins that wire;
    labels with the same name join; power symbols with the same value join.
    Each group is then named by the netlist net of the pins it touches.
    Returns ({net: [[x1, y1, x2, y2], ...]}, [problems]).
    """
    parent = {}

    def key(p):
        return (round(p[0] * 1000), round(p[1] * 1000))

    def find(k):
        parent.setdefault(k, k)
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    wires = conn["wires"]
    for a, b in wires:
        union(key(a), key(b))
    points = [a for w in wires for a in w] + conn["junctions"] + [p for _, p in conn["labels"]] + \
        [p for p, _, _, _ in conn["pins"]]
    seen = set()
    for p in points:
        k = key(p)
        find(k)
        if k in seen:
            continue
        seen.add(k)
        for a, b in wires:
            if _on_segment(p, a, b):
                union(k, key(a))
    by_name = {}
    for name, p in conn["labels"]:
        by_name.setdefault(("label", name), []).append(key(p))
    for p, ref, pin, power in conn["pins"]:
        if power:
            by_name.setdefault(("power", power), []).append(key(p))
    for ks in by_name.values():
        for k in ks[1:]:
            union(ks[0], k)

    # name each group from the netlist nets of its pins
    votes, problems = {}, []
    for p, ref, pin, power in conn["pins"]:
        if ref.startswith("#"):
            continue
        nn = pin_net.get((ref, pin))
        if nn:
            votes.setdefault(find(key(p)), {}).setdefault(nn[0], 0)
            votes[find(key(p))][nn[0]] += 1
    group_net = {}
    for g, v in votes.items():
        best = max(v, key=v.get)
        group_net[g] = best
        if len(v) > 1:
            problems.append("group joins nets %s" % sorted(v))
    # groups with no part pins: fall back to label or power name
    for (kind, name), ks in by_name.items():
        g = find(ks[0])
        if g in group_net:
            continue
        for cand in (name, "/" + name):
            if cand in net_names:
                group_net[g] = cand
                break
    out = {}
    for a, b in wires:
        g = find(key(a))
        net = group_net.get(g)
        if net is None:
            problems.append("wire %.2f,%.2f-%.2f,%.2f has no net" % (a + b))
            continue
        out.setdefault(net, []).append([round(a[0], 3), round(a[1], 3), round(b[0], 3), round(b[1], 3)])
    # every netlist pin should sit in a group named after its own net
    for p, ref, pin, power in conn["pins"]:
        nn = pin_net.get((ref, pin))
        if nn and not nn[0].startswith("unconnected-") and group_net.get(find(key(p))) != nn[0]:
            problems.append("%s.%s on %s but group is %s" % (ref, pin, nn[0], group_net.get(find(key(p)))))
    return out, problems


# ---------------------------------------------------------------- pcb geometry

def fp_transform(at, rot):
    ox, oy = at
    a = math.radians(rot)
    ca, sa = math.cos(a), math.sin(a)

    def f(x, y):  # KiCad angles are counter-clockwise on screen (Y down)
        return (ox + x * ca + y * sa, oy - x * sa + y * ca)

    return f


def board_geometry():
    tree = parse_sexpr(open(PCB, encoding="utf-8").read())
    # Edge.Cuts outline (board-level + footprint-level)
    edge_pts = []
    for g in tree:
        if isinstance(g, list) and g and str(g[0]).startswith("gr_"):
            ly = kid(g, "layer")
            if ly and ly[1] == "Edge.Cuts":
                edge_pts += graphic_points(g)
    parts, pads_by_net = {}, {}
    for fp in kids(tree, "footprint"):
        ref = prop(fp, "Reference")
        if not ref:
            continue
        at = kid(fp, "at")
        frot = float(at[3]) if len(at) > 3 else 0.0
        f = fp_transform((float(at[1]), float(at[2])), frot)
        side = "B" if str(kid(fp, "layer")[1]).startswith("B.") else "F"
        crt, fab, padpts = [], [], []
        for g in fp:
            if not (isinstance(g, list) and g and str(g[0]).startswith("fp_") and g[0] != "fp_text"):
                continue
            ly = kid(g, "layer")
            lname = str(ly[1]) if ly else ""
            p = [f(x, y) for x, y in graphic_points(g)]
            if lname.endswith("CrtYd"):
                crt += p
            elif lname.endswith("Fab"):
                fab += p
            elif lname == "Edge.Cuts":
                edge_pts += p
        for pad in kids(fp, "pad"):
            pnum = str(pad[1])
            shape = str(pad[3]) if len(pad) > 3 else "rect"
            pa = kid(pad, "at")
            lx, ly_ = float(pa[1]), float(pa[2])
            pang = float(pa[3]) if len(pa) > 3 else 0.0  # absolute angle in KiCad 6+
            sz = kid(pad, "size")
            w, h = float(sz[1]), float(sz[2])
            cx, cy = f(lx, ly_)
            a = math.radians(pang)
            hw = abs(w / 2 * math.cos(a)) + abs(h / 2 * math.sin(a))
            hh = abs(w / 2 * math.sin(a)) + abs(h / 2 * math.cos(a))
            padpts += [(cx - hw, cy - hh), (cx + hw, cy + hh)]
            nk = kid(pad, "net")
            net = str(nk[-1]) if nk and len(nk) > 1 else ""
            if net and pnum:
                if shape not in ("rect", "circle", "oval", "roundrect"):
                    shape = "rect"
                pads_by_net.setdefault(net, []).append({
                    "ref": ref, "num": pnum,
                    "x": round(cx, 4), "y": round(cy, 4), "w": round(w, 4), "h": round(h, 4),
                    "shape": shape,
                    # SVG rotate() convention: clockwise degrees about (x, y)
                    "rot": round((-pang) % 360, 3),
                })
        b = bbox(crt) or bbox(padpts + fab)
        if ref in parts:  # duplicate ref: keep the first
            continue
        parts[ref] = {"bbox": b, "side": side}
    return bbox(edge_pts), parts, pads_by_net, board_copper(tree)


def _rdp(pts, eps):
    """Douglas-Peucker simplification of an open polyline."""
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (ax, ay), (bx, by) = pts[i], pts[j]
        dx, dy = bx - ax, by - ay
        ln = math.hypot(dx, dy)
        best, bi = -1.0, -1
        for k in range(i + 1, j):
            px, py = pts[k]
            d = abs((px - ax) * dy - (py - ay) * dx) / ln if ln > 1e-12 else math.hypot(px - ax, py - ay)
            if d > best:
                best, bi = d, k
        if best > eps:
            keep[bi] = True
            stack += [(i, bi), (bi, j)]
    return [p for p, k in zip(pts, keep) if k]


def board_copper(tree):
    """Per-net copper: tracks, vias and filled zone polygons (board coords, mm)."""
    out = {}

    def net_of(node):
        nk = kid(node, "net")
        return str(nk[-1]) if nk and len(nk) > 1 else ""

    def slot(net):
        return out.setdefault(net, {"tracks": [], "vias": [], "zones": [], "len": 0.0})

    for t in tree:
        if not (isinstance(t, list) and t and t[0] in ("segment", "arc")):
            continue
        net = net_of(t)
        if not net:
            continue
        if t[0] == "arc":
            pts = arc_points(xy(t, "start"), xy(t, "mid"), xy(t, "end"), 12)
        else:
            pts = [xy(t, "start"), xy(t, "end")]
        ln = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))
        s = slot(net)
        s["len"] += ln
        s["tracks"].append({"layer": str(kid(t, "layer")[1]), "w": round(num(t, "width"), 4),
                            "pts": [[round(x, 3), round(y, 3)] for x, y in pts]})
    for v in kids(tree, "via"):
        net = net_of(v)
        if not net:
            continue
        a = xy(v, "at")
        ly = kid(v, "layers")
        slot(net)["vias"].append({"x": round(a[0], 3), "y": round(a[1], 3), "d": round(num(v, "size"), 3),
                                  "dr": round(num(v, "drill"), 3),
                                  "layers": [str(l) for l in ly[1:]] if ly else ["F.Cu", "B.Cu"]})
    for z in kids(tree, "zone"):
        net = net_of(z)
        if not net or kid(z, "keepout") is not None:
            continue
        for fp in kids(z, "filled_polygon"):
            p = kid(fp, "pts")
            pts = [(float(q[1]), float(q[2])) for q in kids(p, "xy")] if p else []
            if len(pts) < 3:
                continue
            pts = _rdp(pts + [pts[0]], 0.01)[:-1]
            flat = []
            for x, y in pts:
                flat += [round(x, 3), round(y, 3)]
            slot(net)["zones"].append({"layer": str(kid(fp, "layer")[1]), "pts": flat})
    return out


# ---------------------------------------------------------------- main

def main():
    os.makedirs(OUT, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="build-site-")
    try:
        sch_geo, sch_box, sch_conn = schematic_geometry()
        sch_vb = export_schematic(tmp, sch_box)
        edge_box, fp_geo, pads_by_net, copper = board_geometry()
        if edge_box is None:
            raise SystemExit("no Edge.Cuts outline found")
        # grow the crop so footprints overhanging the board edge are not clipped
        view_box = edge_box
        for g in fp_geo.values():
            b = g["bbox"]
            if b:
                view_box = (min(view_box[0], b[0]), min(view_box[1], b[1]),
                            max(view_box[2], b[2]), max(view_box[3], b[3]))
        pcb_vb = export_board(tmp, view_box)
        netroot = export_netlist(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # library pin names
    libpins = {}
    for lp in netroot.iter("libpart"):
        key = (lp.get("lib"), lp.get("part"))
        libpins[key] = {p.get("num"): p.get("name") or "" for p in lp.iter("pin")}
        libpins[key]["__desc__"] = (lp.findtext("description") or "").strip()

    # nets
    pin_net, nets = {}, {}
    for n in netroot.iter("net"):
        name = n.get("name")
        nodes = []
        for nd in n.iter("node"):
            ref, pin = nd.get("ref"), nd.get("pin")
            if ref.startswith("#"):
                continue
            nodes.append("%s.%s" % (ref, pin))
            pin_net[(ref, pin)] = (name, nd.get("pinfunction") or "")
        sch_pts = []
        for node in nodes:
            ref, pin = node.split(".", 1)
            p = sch_geo.get(ref, {}).get("pins", {}).get(pin)
            if p:
                sch_pts.append({"x": round(p[0], 4), "y": round(p[1], 4)})
        nets[name] = {"nodes": nodes, "pads": pads_by_net.get(name, []), "sch": sch_pts}

    # copper and schematic wires per net (separate file, it is the bulk of the data)
    sch_wires, problems = schematic_nets(sch_conn, pin_net, set(nets))
    for pr in problems:
        print("schematic connectivity: " + pr, file=sys.stderr)
    geom = {}
    for name, n in nets.items():
        cu = copper.get(name, {})
        n["len"] = round(cu.get("len", 0.0), 2)
        n["nvias"] = len(cu.get("vias", []))
        layers = set(t["layer"] for t in cu.get("tracks", [])) | set(z["layer"] for z in cu.get("zones", []))
        for v in cu.get("vias", []):
            layers.update(v["layers"])
        n["layers"] = sorted(layers, key=lambda l: (l != "F.Cu", l))
        geom[name] = {"tracks": cu.get("tracks", []), "vias": cu.get("vias", []), "zones": cu.get("zones", []),
                      "sch_wires": sch_wires.get(name, [])}
    for name in copper:
        if name not in nets:
            print("pcb net not in schematic netlist: %s" % name, file=sys.stderr)

    parts = {}
    for c in netroot.iter("comp"):
        ref = c.get("ref")
        if ref.startswith("#"):
            continue
        fields = {f.get("name"): (f.text or "").strip() for f in c.iter("field")}
        ls = c.find("libsource")
        key = (ls.get("lib"), ls.get("part")) if ls is not None else (None, None)
        lpins = libpins.get(key, {})
        desc = fields.get("Description") or (ls.get("description") if ls is not None else "") or lpins.get("__desc__", "")
        lcsc = fields.get("LCSC Part") or fields.get("LCSC") or fields.get("JLCPCB Part") or ""
        pins = []
        nums = [k for k in lpins if k != "__desc__"]
        nums += [p for (r, p) in pin_net if r == ref and p not in lpins]

        def natkey(s):
            return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]

        for pn in sorted(set(nums), key=natkey):
            net, func = pin_net.get((ref, pn), ("", ""))
            pins.append({"num": pn, "name": lpins.get(pn) or func, "net": net})
        sg = sch_geo.get(ref)
        fg = fp_geo.get(ref)
        pcb = None
        if fg and fg["bbox"]:
            pcb = rbox(fg["bbox"])
            pcb["side"] = fg["side"]
        parts[ref] = {
            "value": c.findtext("value") or "",
            "footprint": c.findtext("footprint") or "",
            "description": desc or "",
            "lcsc": lcsc,
            "sch": rbox(sg["bbox"]) if sg else None,
            "pcb": pcb,
            "pins": pins,
        }

    data = {
        "sch": {"viewBox": [round(v, 4) for v in sch_vb]},
        "pcb": {"viewBox": pcb_vb, "layers": [l for l, _, _ in PCB_LAYERS]},
        "parts": parts,
        "nets": nets,
    }
    with open(os.path.join(OUT, "data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"), ensure_ascii=False)
    with open(os.path.join(OUT, "nets-geom.json"), "w", encoding="utf-8") as f:
        json.dump(geom, f, separators=(",", ":"), ensure_ascii=False)
    missing_sch = [r for r, p in parts.items() if p["sch"] is None]
    missing_pcb = [r for r, p in parts.items() if p["pcb"] is None]
    print("parts=%d nets=%d no-sch=%s no-pcb=%s" % (len(parts), len(nets), missing_sch, missing_pcb), file=sys.stderr)


if __name__ == "__main__":
    main()
