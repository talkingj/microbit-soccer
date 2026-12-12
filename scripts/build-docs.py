#!/usr/bin/env python3
"""Build site/index.html, the one-page README-style docs around the board viewer (site/board/).

Python stdlib only. Needs kicad-cli on PATH to export the netlist, so the
pinout and connection tables always match Untitled.kicad_sch.

    python3 scripts/build-docs.py

Does not touch site/board/.
"""
import csv
import html
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from urllib.parse import quote
from urllib.request import urlopen

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")
SCH = os.path.join(ROOT, "Untitled.kicad_sch")
PROJECT = "RCJA micro:bit soccer robot"


# PCF8574A 7-bit base address (NXP datasheet: 0111 A2 A1 A0).
PCF8574A_BASE = 0x38

e = html.escape


# ---------------------------------------------------------------- helpers

def run(cmd):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)


# Public mirror the site links to. Override with RCJA_REPO / RCJA_BRANCH.
PUBLIC_REPO = "https://github.com/talkingj/microbit-soccer"


def git_info():
    if os.environ.get("RCJA_REPO", PUBLIC_REPO):
        return os.environ.get("RCJA_REPO", PUBLIC_REPO), os.environ.get("RCJA_BRANCH", "main")
    r = run(["git", "remote", "get-url", "origin"])
    url = r.stdout.strip() if r.returncode == 0 else ""
    m = re.match(r"(?:git@github\.com:|https://github\.com/)(.+?)(?:\.git)?$", url)
    repo = "https://github.com/" + m.group(1) if m else ""
    b = run(["git", "rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() or "main"
    return repo, b


REPO, BRANCH = git_info()


def repo_link(path, text=None):
    text = text or path
    if not REPO:
        return "<code>%s</code>" % e(text)
    return '<a href="%s/blob/%s/%s"><code>%s</code></a>' % (
        REPO, quote(BRANCH), quote(path), e(text))


def ref(r, text=None):
    return '<a class="m" href="board/#%s">%s</a>' % (quote(r, safe=""), e(text or r))


def net(n, text=None):
    if text is None:
        text = n
    return '<a class="m" href="board/#net=%s">%s</a>' % (quote(n, safe=""), e(text))


def refs(*rs):
    return ", ".join(ref(r) for r in rs)


def table(head, rows, cls=""):
    out = ['<div class="tw"><table%s><thead><tr>' % (' class="%s"' % cls if cls else "")]
    out += ["<th>%s</th>" % h for h in head]
    out.append("</tr></thead><tbody>")
    for row in rows:
        out.append("<tr>" + "".join("<td>%s</td>" % c for c in row) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def copy(src, dst_rel):
    src = os.path.join(ROOT, src)
    dst = os.path.join(SITE, dst_rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
    return dst_rel


def size(path):
    n = os.path.getsize(os.path.join(ROOT, path))
    if n >= 1 << 20:
        return "%.1f MB" % (n / (1 << 20))
    return "%d kB" % max(1, round(n / 1024))


# ---------------------------------------------------------------- netlist

class Netlist:
    def __init__(self, path):
        root = ET.parse(path).getroot()
        self.comps = {}
        for c in root.find("components"):
            props = {p.get("name"): p.get("value") for p in c.findall("property")}
            self.comps[c.get("ref")] = {
                "value": c.findtext("value") or "",
                "footprint": c.findtext("footprint") or "",
                "props": props,
            }
        self.nets = {}      # name -> [(ref, pin, pinfunction)]
        self.pin_net = {}   # (ref, pin) -> net name
        self.pin_fn = {}    # (ref, pin) -> pin function
        for n in root.find("nets"):
            name = n.get("name")
            nodes = []
            for x in n.findall("node"):
                fn = clean_fn(x.get("pinfunction") or "")
                nodes.append((x.get("ref"), x.get("pin"), fn))
                self.pin_net[(x.get("ref"), x.get("pin"))] = name
                self.pin_fn[(x.get("ref"), x.get("pin"))] = fn
            self.nets[name] = nodes

    def net_of(self, r, pin):
        return self.pin_net.get((r, str(pin)))

    def pin_by_fn(self, r, fn):
        for (rr, p), f in self.pin_fn.items():
            if rr == r and f == fn:
                return p
        return None

    def others(self, name, exclude=()):
        return [(r, p, f) for r, p, f in self.nets.get(name, []) if r not in exclude]


def clean_fn(fn):
    # KiCad appends _<pin>[_<pin>] to some pin names on export: strip it.
    fn = re.sub(r"(_\d+)+$", "", fn)
    return fn


def export_netlist(tmp):
    out = os.path.join(tmp, "net.xml")
    r = run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml", "-o", out, SCH])
    if r.returncode != 0 or not os.path.exists(out):
        sys.exit("kicad-cli netlist export failed:\n" + r.stderr)
    return Netlist(out)


def mb_pin(fn):
    """micro:bit pin label from a J2 pin function, e.g. 'P0_1/AIN' -> 'P0'."""
    first = fn.split("/")[0]
    m = re.match(r"(P\d+)(_\d+)?$", first)
    if m:
        return m.group(1)
    m = re.search(r"/(P\d+)$", fn)       # SCL/P19
    if m:
        return m.group(1)
    if fn.startswith("+3V3"):
        return "3V"
    if fn.startswith("GND"):
        return "GND"
    return first


def node_text(nl, r, p, f):
    label = "%s.%s" % (r, p)
    if f and not f.isdigit() and f != "Pin":
        label += " (%s)" % f
    return '<a class="m" href="board/#%s">%s</a>' % (quote(r, safe=""), e(label))


# ---------------------------------------------------------------- derived facts

def derive(nl):
    d = {}
    # micro:bit pin for every net on J2
    j2 = {}
    for (r, p), n in nl.pin_net.items():
        if r == "J2" and p.isdigit():
            j2[int(p)] = (nl.pin_fn[(r, p)], n)
    d["j2"] = j2

    def mb_of_net(name):
        pins = sorted(p for p, (f, n) in j2.items() if n == name)
        if not pins:
            return None, []
        return mb_pin(j2[pins[0]][0]), pins
    d["mb_of_net"] = mb_of_net

    # IR sensors
    ir = []
    for i in range(1, 7):
        name = "/IR_%d" % i
        sensor = [r for r, p, f in nl.nets.get(name, []) if r.startswith("U") and f == "OUT"]
        mbp, pads = mb_of_net(name)
        ir.append({"n": i, "net": name, "sensor": sensor[0] if sensor else "?",
                   "mb": mbp, "pads": pads})
    d["ir"] = ir

    # Motor connectors -> driver channel -> PWM micro:bit pin and PCF bits
    motors = []
    for j in ("J3", "J4", "J5", "J6"):
        drv, ch = None, None
        pads = {}
        for pad in ("1", "2"):
            n = nl.net_of(j, pad)
            for r, p, f in nl.nets.get(n, []):
                m = re.match(r"([AB])O([12])$", f)
                if r != j and m:
                    drv, ch = r, m.group(1)
                    pads[pad] = f
        pwm_net = nl.net_of(drv, nl.pin_by_fn(drv, "PWM" + ch))
        mbp, mbpads = mb_of_net(pwm_net)
        bits = {}
        for k in ("1", "2"):
            in_net = nl.net_of(drv, nl.pin_by_fn(drv, ch + "IN" + k))
            pcf = [(r, f) for r, p, f in nl.nets.get(in_net, []) if r == "U14"]
            bit = int(pcf[0][1][1:]) if pcf else None
            bits[k] = (in_net, bit)
        motors.append({"j": j, "drv": drv, "ch": ch, "pads": pads, "pwm_net": pwm_net,
                       "pwm_mb": mbp, "pwm_pads": mbpads, "in1": bits["1"], "in2": bits["2"]})
    d["motors"] = motors

    # PCF8574A address from A0-A2
    addr_bits = []
    ok = True
    for a in ("A0", "A1", "A2"):
        n = nl.net_of("U14", nl.pin_by_fn("U14", a))
        if n == "GND":
            addr_bits.append((a, n, 0))
        elif n in ("+3V3",):
            addr_bits.append((a, n, 1))
        else:
            addr_bits.append((a, n, None))
            ok = False
    d["addr_bits"] = addr_bits
    d["addr"] = (PCF8574A_BASE | sum((b or 0) << i for i, (_, _, b) in enumerate(addr_bits))) if ok else None
    return d



def natkey(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]




# ---------------------------------------------------------------- MakeCode extension sources

EXT_REPO = "https://github.com/talkingj/pxt-rcja-soccer"
EXT_RAW = "https://raw.githubusercontent.com/talkingj/pxt-rcja-soccer/main/"
EXT_FILES = ("tank.ts", "irball.ts", "heading.ts", "pxt.json")


MAKECODE = "https://makecode.microbit.org/"
EXT_PACKAGE = "rcja-soccer=github:talkingj/pxt-rcja-soccer"

def load_ext():
    """Extension sources: $RCJA_PXT_DIR, ../pxt-rcja-soccer, else fetched from GitHub."""
    dirs = [os.environ.get("RCJA_PXT_DIR", ""), os.path.join(os.path.dirname(ROOT), "pxt-rcja-soccer")]
    for dname in dirs:
        if dname and all(os.path.exists(os.path.join(dname, f)) for f in EXT_FILES):
            print("extension sources from " + dname)
            return {f: open(os.path.join(dname, f), encoding="utf-8").read() for f in EXT_FILES}
    try:
        src = {f: urlopen(EXT_RAW + f, timeout=15).read().decode("utf-8") for f in EXT_FILES}
        print("extension sources from " + EXT_RAW)
        return src
    except Exception as ex:
        sys.exit("cannot read the MakeCode extension sources (%s); set RCJA_PXT_DIR" % ex)


def snake(name):
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def ext_blocks(src):
    """(category, namespace, [blocks]) from one extension .ts file."""
    m = re.search(r'//%[^\n]*block="([^"]+)"[^\n]*\n(?://%[^\n]*\n)*namespace (\w+)', src)
    cat, ns = (m.group(1), m.group(2)) if m else ("?", "?")
    blocks = []
    pat = re.compile(r"/\*\*((?:(?!\*/).)*)\*/\s*((?://%[^\n]*\n\s*)+)export function (\w+)\(([^)]*)\)", re.S)
    for bm in pat.finditer(src):
        doc, attrs, fn = bm.group(1), bm.group(2), bm.group(3)
        blk = re.search(r'block="([^"]*)"', attrs)
        if not blk:
            continue
        eg = dict(re.findall(r"@param (\w+)[^\n]*?eg:\s*([^\s,]+)", doc))
        text = re.sub(r"\$(\w+)", lambda x: "(%s)" % eg.get(x.group(1), x.group(1)), blk.group(1))
        lines = [re.sub(r"^\s*\*\s?", "", l).strip() for l in doc.strip().split("\n")]
        desc = " ".join(l for l in lines if l and not l.startswith("@"))
        blocks.append({"block": text.replace("\\\\", "\\"), "fn": fn, "desc": desc,
                       "advanced": "advanced=true" in attrs})
    return cat, ns, blocks


def ext_arr(src, name, kind=int):
    m = re.search(name + r"\s*=\s*\[(.*?)\]", src, re.S)
    if not m:
        return None
    if kind is int:
        return [int(x) for x in re.findall(r"-?\d+", m.group(1))]
    return re.findall(kind + r"\.(P\d+)", m.group(1))




def motor_ports(tank_src):
    """MotorPort enum: index -> (member, block label)."""
    out = {}
    m = re.search(r"enum MotorPort \{(.*?)\}", tank_src, re.S)
    if m:
        for lbl, name, val in re.findall(r'block="([^"]+)"\s*\n\s*(\w+)\s*=\s*(\d+)', m.group(1)):
            out[int(val)] = (name, lbl)
    return out


# ---------------------------------------------------------------- MakeCode block dictionary

# Example program(s) shown after the block dictionary. Add or swap entries here.
EXAMPLES = [
    {
        "title": "Chase the ball",
        "js": """heading.setTarget()
basic.forever(function () {
    if (irBall.ballSeen()) {
        if (irBall.direction() > 20) {
            tank.drive(300, 0)
        } else if (irBall.direction() < -20) {
            tank.drive(0, 300)
        } else {
            tank.drive(400, 400)
        }
    } else {
        tank.stop()
    }
})
""",
        "py": """heading.set_target()

def on_forever():
    if irBall.ball_seen():
        if irBall.direction() > 20:
            tank.drive(300, 0)
        elif irBall.direction() < -20:
            tank.drive(0, 300)
        else:
            tank.drive(400, 400)
    else:
        tank.stop()
basic.forever(on_forever)
""",
    },
]

# Sample argument per parameter type, for rendering one block on its own.
ENUM_SAMPLE = {"MotorPort": "MotorPort.J3", "IrSensor": "IrSensor.S1", "DigitalPin": "DigitalPin.P6"}


def dictionary(src):
    """(category, [entry]) for one extension file, in source order."""
    m = re.search(r'//%[^\n]*block="([^"]+)"[^\n]*\n(?://%[^\n]*\n)*namespace (\w+)', src)
    cat, ns = m.group(1), m.group(2)
    out = []
    pat = re.compile(r"/\*\*((?:(?!\*/).)*)\*/\s*((?://%[^\n]*\n\s*)+)export function (\w+)\(([^)]*)\)\s*:\s*(\w+)", re.S)
    for bm in pat.finditer(src):
        doc, attrs, fn, params, ret = bm.groups()
        if not re.search(r'block="', attrs):
            continue
        eg = dict(re.findall(r"@param (\w+)[^\n]*?eg:\s*([^\s,]+)", doc))
        args_js, args_py = [], []
        for p in [x.strip() for x in params.split(",") if x.strip()]:
            name, typ = [t.strip() for t in p.split(":")]
            if typ == "number":
                v = eg.get(name, "0")
                args_js.append(v); args_py.append(v)
            elif typ == "boolean":
                args_js.append("true"); args_py.append("True")
            else:
                v = ENUM_SAMPLE.get(typ, typ)
                if typ == "MotorPort" and name == "right":
                    v = "MotorPort.J4"
                args_js.append(v); args_py.append(v)
        call_js = "%s.%s(%s)" % (ns, fn, ", ".join(args_js))
        call_py = "%s.%s(%s)" % (ns, snake(fn), ", ".join(args_py))
        render = call_js  # snippetMode renders reporters on their own too
        lines = [re.sub(r"^\s*\*\s?", "", l).strip() for l in doc.strip().split("\n")]
        desc = " ".join(l for l in lines if l and not l.startswith("@"))
        # first sentence or two, terse
        sents = re.split(r"(?<=\.)\s+", desc)
        short = sents[0] if len(sents[0]) > 40 or len(sents) == 1 else " ".join(sents[:2])
        out.append({"js": call_js, "py": call_py, "render": render, "desc": short,
                    "advanced": "advanced=true" in attrs})
    return cat, out


def render_blocks(codes, whole=()):
    """PNG per code string via scripts/render-blocks.mjs, cached by sha1 in site/img/blocks/.
    Returns {code: (file, width, height)} for those rendered."""
    import hashlib
    outdir = os.path.join(SITE, "img", "blocks")
    os.makedirs(outdir, exist_ok=True)
    keys = {c: hashlib.sha1(c.encode()).hexdigest()[:16] for c in codes}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        # snippetMode drops the "on start" wrapper around a single block, where the renderer supports it
        json.dump([{"key": k, "code": c, "snippetMode": c not in whole} for c, k in keys.items()], f)
    r = run(["node", os.path.join(ROOT, "scripts", "render-blocks.mjs"), f.name, outdir])
    os.unlink(f.name)
    sys.stderr.write(r.stdout + r.stderr)
    for name in os.listdir(outdir):
        if name.endswith(".png") and name[:-4] not in keys.values():
            os.remove(os.path.join(outdir, name))
    out = {}
    for c, k in keys.items():
        p = os.path.join(outdir, k + ".png")
        if os.path.exists(p):
            with open(p, "rb") as fh:
                w, h = struct.unpack(">II", fh.read(24)[16:24])
            out[c] = ("img/blocks/%s.png" % k, w // 4, h // 4)   # renderer output is 4x
    return out


def block_img(r, alt):
    if not r:
        return ""
    return '<img class="blk" src="%s" width="%d" height="%d" alt="%s">' % (r[0], r[1], r[2], e(alt))


# ---------------------------------------------------------------- sections

def pin_use(nl, d, name):
    """Short use text for a net on J2, or None if the board doesn't use it."""
    m = re.match(r"/IR_(\d)$", name)
    if m:
        s = d["ir"][int(m.group(1)) - 1]
        return "IR sensor %s (%s)" % (m.group(1), ref(s["sensor"]))
    for mo in d["motors"]:
        if mo["pwm_net"] == name:
            return "Motor %s speed (PWM)" % ref(mo["j"])
    if name == "/SDA":
        return "I2C SDA (%s)" % ref("U14")
    if name == "/SCL":
        return "I2C SCL (%s)" % ref("U14")
    if name == "/BATT":
        return "Battery voltage / 3 (%s, %s)" % (ref("R6"), ref("R7"))
    if name == "+3V3":
        return "3.3 V in, from %s" % ref("U10")
    if name == "GND":
        return "Ground"
    return None


def sec_pinout(nl, d):
    rows, seen = [], set()
    for p in sorted(d["j2"]):
        fn, n = d["j2"][p]
        k = (mb_pin(fn), n)
        if k in seen:
            continue
        seen.add(k)
        use = pin_use(nl, d, n)
        if use:
            rows.append((k[0], use, n))
    rows.sort(key=lambda r: (r[0] in ("3V", "GND"), natkey(r[0])))
    return ['<h2 id="pinout">Pinout</h2>',
            "<p>micro:bit pins used by the board.</p>",
            table(["Pin", "Use", "Net"], [[e(a), u, net(n)] for a, u, n in rows])]


def sec_motors(d, ext):
    ports = motor_ports(ext["tank.ts"])
    rows = []
    for i, m in enumerate(d["motors"]):
        ch = m["ch"]
        dirs = ["%s = P%d (%d)" % (net(n, "%sIN%s" % (ch, k)), bit, 1 << bit)
                for k, (n, bit) in (("1", m["in1"]), ("2", m["in2"]))]
        pm = ports.get(i)
        rows.append([ref(m["j"]), "%s PWM%s" % (ref(m["drv"]), ch),
                     "%s (%s)" % (e(m["pwm_mb"]), net(m["pwm_net"])),
                     "<br>".join(dirs),
                     "<code>MotorPort.%s</code>" % e(pm[0]) if pm else ""])
    return ['<h2 id="motors">Motors</h2>',
            "<p>Speed is a PWM pin. Direction is two bits on %s (PCF8574A, I2C address <code>0x%02X</code>): "
            "one bit high for each direction, both high to brake.</p>" % (ref("U14"), d["addr"]),
            table(["Connector", "Driver", "Speed pin", "Direction bits (U14)", "MakeCode"], rows)]


def sec_makecode(ext):
    meta = json.loads(ext["pxt.json"])
    cats = [dictionary(ext[f]) for f in ("tank.ts", "irball.ts", "heading.ts")]
    codes = [x["render"] for _, entries in cats for x in entries] + [ex["js"] for ex in EXAMPLES]
    imgs = render_blocks(codes, whole=[ex["js"] for ex in EXAMPLES])
    b = ['<h2 id="makecode">MakeCode</h2>',
         "<ol><li>Open a project at <a href=\"%s\">makecode.microbit.org</a>.</li>"
         "<li>Click Extensions, paste <code>%s</code> and press Enter.</li>"
         "<li>Click <b>%s</b>.</li></ol>" % (MAKECODE, e(EXT_REPO), e(meta.get("name", "rcja-soccer"))),
         "<p>The LED display turns off at the first IR Ball block, as the IR sensors share its pins. "
         "Set the heading target before any IR Ball block.</p>"]
    for cat, entries in cats:
        b.append('<h3 id="mc-%s">%s</h3>' % (re.sub(r"\W+", "-", cat.lower()), e(cat)))
        b.append("<dl>")
        for adv in (False, True):
            for x in entries:
                if x["advanced"] != adv:
                    continue
                b.append("<dt>%s</dt>" % (block_img(imgs.get(x["render"]), x["js"]) or "<code>%s</code>" % e(x["js"])))
                if x["js"] == x["py"]:
                    calls = "<br>JavaScript and Python: <code>%s</code>" % e(x["js"])
                else:
                    calls = "<br>JavaScript: <code>%s</code><br>Python: <code>%s</code>" % (e(x["js"]), e(x["py"]))
                b.append("<dd>%s%s%s</dd>" % (e(x["desc"]), " Under more." if adv else "", calls))
        b.append("</dl>")
    for ex in EXAMPLES:
        b.append('<h3 id="mc-example">Example: %s</h3>' % e(ex["title"].lower()))
        b.append("<p>%s</p>" % block_img(imgs.get(ex["js"]), ex["title"]))
        b.append("<p>JavaScript</p><pre>%s</pre>" % e(ex["js"].rstrip("\n")))
        b.append("<p>Python</p><pre>%s</pre>" % e(ex["py"].rstrip("\n")))
    return b


def sec_case():
    src = os.path.join(ROOT, "shell", "fusion")
    items = []
    for f in sorted(os.listdir(src)):
        if f.endswith(".stl") and not f.startswith("_"):
            copy(os.path.join("shell", "fusion", f), "files/case/" + f)
            items.append('<li><a href="files/case/%s">%s</a> (%s)</li>'
                         % (quote(f), e(f), size(os.path.join("shell", "fusion", f))))
    return ['<h2 id="case">Case</h2>', "<p>3D printed parts, STL.</p>", "<ul>%s</ul>" % "".join(items)]


def expand_refs(s):
    out = []
    for part in s.split(","):
        part = part.strip()
        m = re.match(r"([A-Z]+)(\d+)-[A-Z]*(\d+)$", part)
        if m:
            out += ["%s%d" % (m.group(1), i) for i in range(int(m.group(2)), int(m.group(3)) + 1)]
        elif part:
            out.append(part)
    return out


def sec_bom():
    rows_in = list(csv.DictReader(open(os.path.join(ROOT, "docs", "bom.csv"), encoding="utf-8")))
    rows, total = [], 0
    for r in rows_in:
        rr = expand_refs(r["References"])
        lc = r["LCSC Part"].strip()
        lcl = '<a href="https://www.lcsc.com/product-detail/%s.html">%s</a>' % (quote(lc), e(lc)) if lc else ""
        ds = r["Datasheet"].strip()
        dsl = '<a href="%s">Datasheet</a>' % e(ds) if ds.startswith("http") else ""
        total += int(r["Qty"] or 0)
        rows.append([" ".join(ref(x) for x in rr), e(r["Value"]), e(r["Qty"]), e(r["Manufacturer"]),
                     e(r["MPN"]), lcl, dsl])
    return ['<h2 id="bom">BOM</h2>',
            "<p>%d lines, %d parts.</p>" % (len(rows_in), total),
            table(["Refs", "Value", "Qty", "Manufacturer", "MPN", "LCSC", "Datasheet"], rows)]


def sec_downloads():
    items = [
        ("docs/schematic.pdf", "schematic.pdf", "Schematic"),
        ("docs/bom.csv", "bom.csv", "Bill of materials"),
        ("docs/bom-jlcpcb.csv", "bom-jlcpcb.csv", "BOM for JLCPCB"),
        ("docs/cpl-jlcpcb.csv", "cpl-jlcpcb.csv", "Placement file for JLCPCB"),
        ("docs/board-outline.step", "board-outline.step", "Board outline (STEP)"),
    ]
    li = []
    for src, name, desc in items:
        if os.path.exists(os.path.join(ROOT, src)):
            copy(src, "files/" + name)
            li.append('<li><a href="files/%s">%s</a>: %s (%s)</li>' % (quote(name), e(name), e(desc), size(src)))
    return ['<h2 id="downloads">Downloads</h2>', "<ul>%s</ul>" % "".join(li)]


# ---------------------------------------------------------------- page

TOC = [("board-viewer", "Board viewer"), ("model", "3D model"), ("pinout", "Pinout"), ("motors", "Motors"),
       ("makecode", "MakeCode"), ("case", "Case"), ("bom", "BOM"), ("downloads", "Downloads")]


def board_image():
    """site/img/board.jpg (a real photo) wins; otherwise the KiCad top render."""
    if os.path.exists(os.path.join(SITE, "img", "board.jpg")):
        return "img/board.jpg"
    copy("docs/render-top.png", "img/board.png")
    return "img/board.png"


def build(nl, d, ext):
    desc = ("Carrier board for a RoboCup Junior Australia soccer robot built on a BBC micro:bit: "
            "motor drivers, IR ball sensors and power.")
    b = ["<h1>%s</h1>" % e(PROJECT),
         "<p>A carrier PCB that turns a BBC micro:bit into a RoboCup Junior soccer robot.</p>",
         '<p><img class="photo" src="%s" width="1600" height="1200" alt="The board, top side"></p>' % board_image(),
         "<ul>%s</ul>" % "".join('<li><a href="#%s">%s</a></li>' % (a, t) for a, t in TOC),
         '<h2 id="board-viewer">Board viewer</h2>',
         '<iframe class="viewer" src="board/" title="Schematic and PCB viewer"></iframe>',
         '<p><a href="board/">Open full screen</a></p>',
         '<h2 id="model">3D model</h2>',
         '<iframe class="model" src="board/robot.html" title="3D model of the robot"></iframe>']
    b += sec_pinout(nl, d)
    b += sec_motors(d, ext)
    b += sec_makecode(ext)
    b += sec_case()
    b += sec_bom()
    b += sec_downloads()
    foot = ""
    if REPO:
        foot = '<footer><p><a href="%s">Source on GitHub</a>. MIT licence.</p></footer>' % REPO
    doc = """<!doctype html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%s</title>
<meta name="description" content="%s">
<link rel="stylesheet" href="docs.css">
</head>
<body>
<main>
%s
</main>
%s
</body>
</html>
""" % (e(PROJECT), e(desc), "\n".join(b), foot)
    with open(os.path.join(SITE, "index.html"), "w", encoding="utf-8") as f:
        f.write(doc)
    print("wrote site/index.html")


# ---------------------------------------------------------------- main

STALE = ["hardware.html", "firmware.html", "pinout.html", "makecode.html", "case.html", "bom.html",
         "downloads.html", "img/render-top.png", "img/render-iso.png", "img/shell-preview.png",
         "files/soccer_main.py", "files/step1_ir_test.py", "files/ir-ball.ts",
         "files/microbit_soccer_shell.scad", "files/board_outline_only.stl"]


def clean():
    for f in STALE + [f for f in os.listdir(SITE) if f.startswith("fw-") and f.endswith(".html")]:
        path = os.path.join(SITE, f)
        if os.path.exists(path):
            os.remove(path)
            print("removed site/" + f)


def main():
    os.makedirs(os.path.join(SITE, "files", "case"), exist_ok=True)
    os.makedirs(os.path.join(SITE, "img"), exist_ok=True)
    clean()
    with tempfile.TemporaryDirectory() as tmp:
        nl = export_netlist(tmp)
    d = derive(nl)
    ext = load_ext()
    build(nl, d, ext)


if __name__ == "__main__":
    main()
