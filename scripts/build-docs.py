#!/usr/bin/env python3
"""Build the docs site in site/ (one HTML file per entry in PAGES) for teachers and students.

Python stdlib only, plus node + Chrome for scripts/render-blocks.mjs (block images,
cached in site/img/blocks/). Block facts come from the rcja-soccer MakeCode extension
($RCJA_PXT_DIR, ../pxt-rcja-soccer, or GitHub).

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
        label = re.search(r'block="([^"]*)"', attrs).group(1)
        label = re.sub(r"\$(\w+)", lambda x: "(%s)" % x.group(1), label).replace("\\\\", "\\")
        pinfo = []
        for p in [x.strip() for x in params.split(",") if x.strip()]:
            name, typ = [t.strip() for t in p.split(":")]
            pd = re.search(r"@param %s\b([^\n]*)" % name, doc)
            text = pd.group(1) if pd else ""
            meaning = re.sub(r",?\s*eg:.*$", "", text).strip(" ,")
            lo = re.search(r"\b%s\.min=(-?\d+)" % name, attrs)
            hi = re.search(r"\b%s\.max=(-?\d+)" % name, attrs)
            pinfo.append({"name": name, "type": typ, "meaning": meaning,
                          "min": lo.group(1) if lo else None, "max": hi.group(1) if hi else None,
                          "eg": eg.get(name)})
        out.append({"fn": fn, "ns": ns, "label": label, "js": call_js, "py": call_py, "render": render, "desc": short,
                    "sents": sents, "ret": ret, "params": pinfo, "advanced": "advanced=true" in attrs})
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
        return "<p><code>%s</code></p>" % e(alt)
    return '<img class="blk" src="%s" width="%d" height="%d" alt="%s">' % (r[0], r[1], r[2], e(alt))


def code(text):
    return '<div class="code"><pre><code>%s</code></pre></div>' % e(text.rstrip("\n"))


def langs(blocks_html, js, py):
    """One entry in all three languages; the switch shows one at a time."""
    return ('<div class="v v-blocks">%s</div><div class="v v-js">%s</div><div class="v v-py">%s</div>'
            % (blocks_html, code(js), code(py)))


SWITCH = ('<div class="switch" role="group" aria-label="Code language" hidden>'
          '<button type="button" data-lang="blocks" aria-pressed="true">Blocks</button>'
          '<button type="button" data-lang="js" aria-pressed="false">JavaScript</button>'
          '<button type="button" data-lang="py" aria-pressed="false">Python</button></div>')


# ---------------------------------------------------------------- man-page dictionary

# Plainer wording where the extension's own text uses jargon. Keyed by function name.
DESC_PLAIN = {
    "setAddress": "Set the address of the motor direction chip. Leave it at 56 on this board.",
    "update": "Read all six IR sensors now.",
}
# Related entries, by function name.
SEE_ALSO = {
    "drive": ["stop", "spin"], "stop": ["drive"], "spin": ["drive", "correction"],
    "setMotors": ["reverse", "setMotor"], "reverse": ["setMotors", "setMotor"], "setMotor": ["drive", "reverse"],
    "setAddress": [],
    "direction": ["strength", "ballSeen"], "strength": ["direction", "ballSeen"], "ballSeen": ["setThreshold", "strength"],
    "sensorReading": ["direction", "setSensor"], "update": ["direction"], "setSampleTime": ["update"],
    "setThreshold": ["ballSeen"], "setSensor": ["sensorReading"],
    "setTarget": ["error"], "error": ["setTarget", "correction"], "correction": ["error", "spin"],
}
NS_PAGE = {"tank": "blocks-motors.html", "irBall": "blocks-ir-ball.html", "heading": "blocks-compass.html"}


def code(text):
    return '<div class="code"><pre><code>%s</code></pre></div>' % e(text.rstrip("\n"))


def langs(blocks_html, js, py):
    """The same code in all three languages; the switch shows one at a time."""
    return ('<div class="v v-blocks">%s</div><div class="v v-js">%s</div><div class="v v-py">%s</div>'
            % (blocks_html, code(js), code(py)))


def block_img(r, alt):
    if not r:
        return "<code>%s</code>" % e(alt)
    return '<img class="blk" src="%s" width="%d" height="%d" alt="%s">' % (r[0], r[1], r[2], e(alt))


SWITCH = ('<div class="switch" role="group" aria-label="Show code as" hidden>'
          '<button type="button" data-lang="blocks" aria-pressed="true">Blocks</button>'
          '<button type="button" data-lang="js" aria-pressed="false">JavaScript</button>'
          '<button type="button" data-lang="py" aria-pressed="false">Python</button></div>')


def entry_id(x):
    return "%s-%s" % (x["ns"], x["fn"])


def param_text(pm, ctx):
    t = pm["type"]
    if t == "MotorPort":
        rng = ", ".join(lbl.split(" ")[0] for _, (_, lbl) in sorted(ctx["ports"].items()))
    elif t == "IrSensor":
        rng = "sensor 1 to 6"
    elif t == "DigitalPin":
        rng = "a micro:bit pin"
    elif t == "boolean":
        rng = "on or off"
    elif pm["min"] and pm["max"]:
        rng = "%s to %s" % (pm["min"], pm["max"])
    else:
        rng = "default %s" % pm["eg"] if pm["eg"] else ""
    return ", ".join(x for x in (rng, pm["meaning"]) if x)


def man_entry(x, ctx, by_fn):
    rows = [("Synopsis", langs(block_img(ctx["imgs"].get(x["render"]), x["js"]), x["js"], x["py"]))]
    if x["params"]:
        rows.append(("Parameters", "<dl class=\"params\">%s</dl>" % "".join(
            "<dt><code>%s</code></dt><dd>%s</dd>" % (e(pm["name"]), e(param_text(pm, ctx))) for pm in x["params"])))
    if x["ret"] != "void":
        kind = "True or false." if x["ret"] == "boolean" else "A number."
        extra = " ".join(x["sents"][1:])
        rows.append(("Returns", e((kind + " " + extra).strip())))
    rows.append(("Description", e(DESC_PLAIN.get(x["fn"], x["sents"][0]))))
    links = []
    for fn in SEE_ALSO.get(x["fn"], []):
        y = by_fn.get(fn)
        if y:
            here = NS_PAGE[y["ns"]] == NS_PAGE[x["ns"]]
            links.append('<a href="%s#%s"><code>%s.%s</code></a>'
                         % ("" if here else NS_PAGE[y["ns"]], entry_id(y), y["ns"], y["fn"]))
    if links:
        rows.append(("See also", ", ".join(links)))
    return ('<h2 id="%s"><code>%s.%s</code></h2>\n<dl class="man">%s</dl>'
            % (entry_id(x), e(x["ns"]), e(x["fn"]),
               "".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in rows)))


def dict_body(cat_file):
    def body(ctx):
        _, entries = ctx["dict"][cat_file]
        out = [SWITCH]
        main = [x for x in entries if not x["advanced"]]
        more = [x for x in entries if x["advanced"]]
        out += [man_entry(x, ctx, ctx["by_fn"]) for x in main]
        if more:
            out.append('<h2 id="more" class="group-head">More blocks</h2>')
            out += [man_entry(x, ctx, ctx["by_fn"]) for x in more]
        return out
    return body


# ---------------------------------------------------------------- pages

def body_overview(ctx):
    return ['<p><img class="photo" src="%s" width="1600" height="1200" alt="The robot board"></p>' % board_image(),
            "<p>A BBC micro:bit soccer robot for RoboCup Junior.</p>",
            '<p><a href="start.html">Getting started</a></p>']


def body_start(ctx):
    meta = json.loads(ctx["ext"]["pxt.json"])
    return ['<h2 id="add">Add the blocks</h2>',
            "<ol><li>Open <a href=\"%s\">makecode.microbit.org</a> and start a project.</li>"
            "<li>Click Extensions. Paste <code>%s</code> and press Enter.</li>"
            "<li>Click <b>%s</b>.</li></ol>"
            "<p>Motors, IR Ball and Compass appear in the block list.</p>"
            % (MAKECODE, e(EXT_REPO), e(meta.get("name", "rcja-soccer"))),
            '<h2 id="tips">Two things to know</h2>',
            "<ul><li>The LED screen turns off when you use an IR Ball block. The IR sensors use the same pins.</li>"
            "<li>Use <b>set heading target</b> before any IR Ball block. The compass needs the screen to set itself up.</li></ul>"]


def body_robot(ctx):
    irb = ctx["ext"]["irball.ts"]
    angles = ext_arr(irb, "sensorAngles") or []
    order = sorted(range(len(angles)), key=lambda i: angles[i])
    def faces(a):
        return {0: "0 (forward)", 180: "180 (back)"}.get(a, str(a))
    rows = [[str(i + 1), faces(angles[i])] for i in order]
    ports = ctx["ports"]
    left = right = None
    m = re.search(r"leftPort = MotorPort\.(\w+)", ctx["ext"]["tank.ts"])
    left = m.group(1) if m else None
    m = re.search(r"rightPort = MotorPort\.(\w+)", ctx["ext"]["tank.ts"])
    right = m.group(1) if m else None
    return ['<iframe class="model" src="board/robot.html" title="3D model of the robot"></iframe>',
            '<h2 id="parts">Parts</h2>',
            "<ul>"
            "<li><b>J2</b>: micro:bit slot</li>"
            "<li><b>%s</b>: left wheel motor</li>"
            "<li><b>%s</b>: right wheel motor</li>"
            "<li><b>%s</b>: spare motor plugs</li>"
            "<li><b>U1 to U6</b>: IR ball sensors 1 to 6</li>"
            "<li><b>SW1</b>: on/off switch</li>"
            "<li><b>J1</b>: battery plug</li>"
            "<li><b>LED1</b>: battery display</li>"
            "</ul>" % (left, right, ", ".join(p for _, (p, _) in sorted(ports.items()) if p not in (left, right))),
            '<h2 id="sensors">IR sensor directions</h2>',
            "<p>Degrees clockwise from forward, seen from above.</p>",
            table(["Sensor", "Faces"], rows)]


def body_setup(ctx):
    return ["<ol>"
            "<li>Run <b>motor J3 speed 300</b> on its own. The left wheel should go forward. Do the same for J4.</li>"
            "<li>Wheel goes backwards? Add <b>reverse motor</b>, set to on.</li>"
            "<li>Wheels on other plugs? Use <b>left wheel on ... right wheel on</b>.</li>"
            "<li>Show <b>ball direction</b> with Show data Device. Walk the ball around the robot: about 0 in front, 90 on the right, -90 on the left.</li>"
            "</ol>",
            '<p>Blocks: <a href="blocks-motors.html#tank-setMotor"><code>tank.setMotor</code></a>, '
            '<a href="blocks-motors.html#tank-reverse"><code>tank.reverse</code></a>, '
            '<a href="blocks-motors.html#tank-setMotors"><code>tank.setMotors</code></a>, '
            '<a href="blocks-ir-ball.html#irBall-direction"><code>irBall.direction</code></a>.</p>']


TRY_NEXT = [
    "Watch ball direction and ball strength in Show data Device as you move the ball.",
    "Turn more smoothly: left 300 + direction × 4, right 300 - direction × 4.",
    "Slow down when ball strength is high, so you don't push the ball away.",
    "Can't see the ball? Use heading error to turn back to face the goal.",
]


def body_example(ctx):
    out = [SWITCH]
    for ex in EXAMPLES:
        out.append(langs(block_img(ctx["imgs"].get(ex["js"]), ex["title"]), ex["js"], ex["py"]))
    out.append('<h2 id="try">Try next</h2>')
    out.append("<ul>%s</ul>" % "".join("<li>%s</li>" % e(t) for t in TRY_NEXT))
    return out


def board_image():
    """site/img/board.jpg (a real photo) wins; otherwise the KiCad top render."""
    if os.path.exists(os.path.join(SITE, "img", "board.jpg")):
        return "img/board.jpg"
    copy("docs/render-top.png", "img/board.png")
    return "img/board.png"


# ---------------------------------------------------------------- site structure

# (group, [page]); group None = top of the sidebar.
PAGES = [
    (None, [
        {"file": "index.html", "title": "Overview", "body": body_overview},
        {"file": "start.html", "title": "Getting started", "body": body_start},
    ]),
    ("Robot", [
        {"file": "your-robot.html", "title": "Your robot", "body": body_robot},
        {"file": "setup.html", "title": "Setting up a robot", "body": body_setup},
    ]),
    ("Blocks", [
        {"file": "blocks-motors.html", "title": "Motors", "body": dict_body("tank.ts")},
        {"file": "blocks-ir-ball.html", "title": "IR Ball", "body": dict_body("irball.ts")},
        {"file": "blocks-compass.html", "title": "Compass", "body": dict_body("heading.ts")},
    ]),
    ("Examples", [
        {"file": "example.html", "title": "Chase the ball", "body": body_example},
    ]),
]
HARDWARE_REPO = "https://github.com/talkingj/microbit-soccer"
DESC = "Blocks and guides for the RCJA micro:bit soccer robot, for teachers and students."


def flat_pages():
    return [p for _, ps in PAGES for p in ps]


def sidebar(cur):
    out = ['<nav class="side" id="side" aria-label="Pages">']
    for group, ps in PAGES:
        if group:
            out.append('<p class="group">%s</p>' % e(group))
        out.append("<ul>")
        for p in ps:
            here = ' aria-current="page"' if p["file"] == cur else ""
            out.append('<li><a href="%s"%s>%s</a></li>' % (p["file"], here, e(p["title"])))
        out.append("</ul>")
    out.append("</nav>")
    return "".join(out)


def on_this_page(html_body):
    hs = [(i, re.sub(r"<[^>]+>", "", t)) for i, t in re.findall(r'<h2 id="([^"]+)"[^>]*>(.*?)</h2>', html_body)]
    if len(hs) < 2:
        return ""
    return ('<nav class="toc" aria-label="On this page"><p class="group">On this page</p><ul>%s</ul></nav>'
            % "".join('<li><a href="#%s">%s</a></li>' % (i, e(t)) for i, t in hs))


def prev_next(i, seq):
    out = ['<nav class="pn" aria-label="Previous and next">']
    if i > 0:
        out.append('<a class="prev" href="%s"><span>Previous</span>%s</a>' % (seq[i - 1]["file"], e(seq[i - 1]["title"])))
    else:
        out.append("<span></span>")
    if i < len(seq) - 1:
        out.append('<a class="next" href="%s"><span>Next</span>%s</a>' % (seq[i + 1]["file"], e(seq[i + 1]["title"])))
    out.append("</nav>")
    return "".join(out)


def write_page(p, i, seq, ctx):
    body = "\n".join(p["body"](ctx))
    title = PROJECT if p["file"] == "index.html" else "%s - %s" % (p["title"], PROJECT)
    h1 = PROJECT if p["file"] == "index.html" else p["title"]
    doc = """<!doctype html>
<html lang="en-AU">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s</title>
<meta name="description" content="%(desc)s">
<link rel="stylesheet" href="docs.css">
<script>document.documentElement.classList.add('js');</script>
<noscript><style>.v-js, .v-py { display: block; }</style></noscript>
<script src="docs.js" defer></script>
</head>
<body>
<header class="top"><a class="site" href="index.html">%(project)s</a>
<button type="button" class="menu" aria-controls="side" aria-expanded="false">Menu</button></header>
<div class="layout">
%(side)s
<main>
<h1>%(h1)s</h1>
%(body)s
%(pn)s
<p class="foot">Hardware files (KiCad, case, parts list) are <a href="%(repo)s">on GitHub</a>.</p>
</main>
%(toc)s
</div>
</body>
</html>
""" % {"title": e(title), "desc": e(DESC), "project": e(PROJECT), "side": sidebar(p["file"]), "h1": e(h1),
       "body": body, "pn": prev_next(i, seq), "repo": HARDWARE_REPO, "toc": on_this_page(body)}
    with open(os.path.join(SITE, p["file"]), "w", encoding="utf-8") as f:
        f.write(doc)
    print("wrote site/" + p["file"])


# ---------------------------------------------------------------- main

def clean(keep):
    for f in os.listdir(SITE):
        if f.endswith(".html") and f not in keep:
            os.remove(os.path.join(SITE, f))
            print("removed site/" + f)
    for d in ("files",):
        path = os.path.join(SITE, d)
        if os.path.isdir(path):
            shutil.rmtree(path)
            print("removed site/" + d)
    for f in ("img/render-top.png", "img/render-iso.png", "img/shell-preview.png"):
        if os.path.exists(os.path.join(SITE, f)):
            os.remove(os.path.join(SITE, f))


def main():
    os.makedirs(os.path.join(SITE, "img"), exist_ok=True)
    seq = flat_pages()
    clean({p["file"] for p in seq})
    ext = load_ext()
    dicts = {f: dictionary(ext[f]) for f in ("tank.ts", "irball.ts", "heading.ts")}
    codes = [x["render"] for _, entries in dicts.values() for x in entries] + [ex["js"] for ex in EXAMPLES]
    ctx = {"ext": ext, "dict": dicts, "ports": motor_ports(ext["tank.ts"]),
           "by_fn": {x["fn"]: x for _, entries in dicts.values() for x in entries},
           "imgs": render_blocks(codes, whole=[ex["js"] for ex in EXAMPLES])}
    for i, p in enumerate(seq):
        write_page(p, i, seq, ctx)


if __name__ == "__main__":
    main()
