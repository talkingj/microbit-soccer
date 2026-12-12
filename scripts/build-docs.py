#!/usr/bin/env python3
"""Build the docs site in site/ from the Markdown pages in content/, for teachers and students.

Python stdlib only, plus node + Chrome for scripts/render-blocks.mjs (block images,
cached in site/img/blocks/). Block facts come from the rcja-soccer MakeCode extension
($RCJA_PXT_DIR, or a git clone of it in build/).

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

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")
SCH = os.path.join(ROOT, "Untitled.kicad_sch")
PROJECT = "RCJA micro:bit IR sensor"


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
EXT_GIT = "https://github.com/talkingj/pxt-rcja-soccer.git"
EXT_FILES = ("tank.ts", "irball.ts", "heading.ts", "pxt.json")


MAKECODE = "https://makecode.microbit.org/"
EXT_PACKAGE = "rcja-soccer=github:talkingj/pxt-rcja-soccer"
EXT_VERSION = ""  # from the extension's pxt.json; pins block renders to tag v<version>


def ext_package():
    return EXT_PACKAGE + ("#v" + EXT_VERSION if EXT_VERSION else "")

def load_ext():
    """Extension sources: $RCJA_PXT_DIR, else a fresh git clone of main in build/pxt-rcja-soccer."""
    dname = os.environ.get("RCJA_PXT_DIR", "")
    if not dname:
        dname = os.path.join(ROOT, "build", "pxt-rcja-soccer")
        if os.path.isdir(os.path.join(dname, ".git")):
            r = run(["git", "-C", dname, "pull", "-q", "--ff-only"])
        else:
            os.makedirs(os.path.dirname(dname), exist_ok=True)
            r = run(["git", "clone", "-q", "--depth", "1", EXT_GIT, dname])
        if r.returncode != 0:
            sys.stderr.write("git: " + r.stderr)
    if not all(os.path.exists(os.path.join(dname, f)) for f in EXT_FILES):
        sys.exit("cannot read the MakeCode extension sources from %s; set RCJA_PXT_DIR" % dname)
    print("extension sources from " + dname)
    src = {f: open(os.path.join(dname, f), encoding="utf-8").read() for f in EXT_FILES}
    global EXT_VERSION
    EXT_VERSION = json.loads(src["pxt.json"]).get("version", "")
    return src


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

# Sample argument per parameter type, for rendering one block on its own.
ENUM_SAMPLE = {"MotorPort": "MotorPort.Port1", "IrSensor": "IrSensor.S1", "DigitalPin": "DigitalPin.P6"}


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
                    v = "MotorPort.Port2"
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


def render_blocks(codes, whole=(), prune=True):
    """PNG per code string via scripts/render-blocks.mjs, cached by sha1 in site/img/blocks/.
    Returns {code: (file, width, height)} for those rendered."""
    import hashlib
    outdir = os.path.join(SITE, "img", "blocks")
    os.makedirs(outdir, exist_ok=True)
    keys = {c: block_key(c) for c in codes}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        # snippetMode drops the "on start" wrapper around a single block, where the renderer supports it
        json.dump([{"key": k, "code": c, "snippetMode": c not in whole} for c, k in keys.items()], f)
    r = subprocess.run(["node", os.path.join(ROOT, "scripts", "render-blocks.mjs"), f.name, outdir],
                       cwd=ROOT, capture_output=True, text=True, env=dict(os.environ, RCJA_PKG=ext_package()))
    os.unlink(f.name)
    sys.stderr.write(r.stdout + r.stderr)
    if prune:
        for name in os.listdir(outdir):
            if name.endswith(".png") and name[:-4] not in keys.values():
                os.remove(os.path.join(outdir, name))
    return block_lookup(codes)


def block_key(c):
    """Cache key: the code plus the extension version, so a new version re-renders."""
    import hashlib
    return hashlib.sha1((EXT_VERSION + "\n" + c).encode()).hexdigest()[:16]


def block_lookup(codes):
    """{code: (file, width, height)} for block images already rendered."""
    outdir = os.path.join(SITE, "img", "blocks")
    keys = {c: block_key(c) for c in codes}
    out = {}
    for c, k in keys.items():
        p = os.path.join(outdir, k + ".png")
        if os.path.exists(p):
            with open(p, "rb") as fh:
                w, h = struct.unpack(">II", fh.read(24)[16:24])
            out[c] = ("img/blocks/%s.png" % k, w // 4, h // 4)   # renderer output is 4x
    return out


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
EXTRA_LINKS = {"direction": ['<a href="ir-sensor.html#ball-sensors">ball sensor directions</a>'],
               "sensorReading": ['<a href="ir-sensor.html#ball-sensors">ball sensor directions</a>']}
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
        rng = {"left": "motor port 1 to 4 for the left wheel", "right": "motor port 1 to 4 for the right wheel"}.get(
            pm["name"], "motor port 1 to 4")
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
    links += EXTRA_LINKS.get(x["fn"], [])
    if links:
        rows.append(("See also", ", ".join(links)))
    return ('<h2 id="%s"><code>%s.%s</code></h2>\n<dl class="man">%s</dl>'
            % (entry_id(x), e(x["ns"]), e(x["fn"]),
               "".join("<dt>%s</dt><dd>%s</dd>" % (k, v) for k, v in rows)))


# ---------------------------------------------------------------- sensor diagram

SENSORS_PNG = os.path.join(SITE, "img", "sensors-top.png")
SENSORS_GLB = os.path.join(SITE, "board", "models", "robot.glb")
SENSORS_MM = 140          # the render covers SENSORS_MM x SENSORS_MM, centred on the board origin
BLENDER = os.environ.get("BLENDER", "/Applications/Blender.app/Contents/MacOS/Blender")


def render_sensors():
    """Top-down render of the IR sensor for the ball sensor diagram (scripts/render-sensors.py), only when stale."""
    if not os.path.exists(SENSORS_GLB):
        return
    if os.path.exists(SENSORS_PNG) and os.path.getmtime(SENSORS_PNG) >= os.path.getmtime(SENSORS_GLB):
        return
    r = run([BLENDER, "-b", "-P", os.path.join(ROOT, "scripts", "render-sensors.py"), "--",
             SENSORS_GLB, SENSORS_PNG, str(SENSORS_MM), "1000"])
    if not os.path.exists(SENSORS_PNG):
        sys.stderr.write("render-sensors failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])


HERO_PNG = os.path.join(SITE, "img", "robot.png")


def render_hero():
    """Three-quarter render of the IR sensor for the home page (scripts/render-hero.py), only when stale."""
    if not os.path.exists(SENSORS_GLB):
        return
    if os.path.exists(HERO_PNG) and os.path.getmtime(HERO_PNG) >= os.path.getmtime(SENSORS_GLB):
        return
    r = run([BLENDER, "-b", "-P", os.path.join(ROOT, "scripts", "render-hero.py"), "--",
             SENSORS_GLB, HERO_PNG, "1600"])
    if not os.path.exists(HERO_PNG):
        sys.stderr.write("render-hero failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])


PORTS_PREFIX = os.path.join(SITE, "img", "ports")
PORTS_VIEW = "front-left"
# Board ref -> the name used on the site.
PORT_NAMES = {"J2": "micro:bit slot", "J3": "Motor port 1", "J4": "Motor port 2", "J5": "Motor port 3",
              "J6": "Motor port 4", "J1": "Battery port", "SW1": "Power switch", "LED1": "Battery display"}


def render_ports():
    """Three-quarter render with port positions (scripts/render-ports.py), only when stale."""
    if not os.path.exists(SENSORS_GLB):
        return
    js = PORTS_PREFIX + ".json"
    if os.path.exists(js) and os.path.getmtime(js) >= os.path.getmtime(SENSORS_GLB):
        return
    r = run([BLENDER, "-b", "-P", os.path.join(ROOT, "scripts", "render-ports.py"), "--",
             SENSORS_GLB, PORTS_PREFIX, "1400"])
    if not os.path.exists(js):
        sys.stderr.write("render-ports failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])


MOTOR_PORTS = ("J3", "J4", "J5", "J6")   # Motor port 1 to 4


def ports_svg():
    """The render with the ports marked: numbered markers on the four motor ports, and labels
    with leader lines for the rest, in columns beside the case."""
    js = PORTS_PREFIX + ".json"
    if not os.path.exists(js):
        return ""
    view = json.load(open(js, encoding="utf-8")).get(PORTS_VIEW)
    if not view:
        return ""
    W, H = view["size"]
    x0, y0, x1, y1 = view["box"]
    cx = (x0 + x1) / 2
    gap, colw, step, pad = 40, 230, 70, 40
    ports = {r: xy for r, xy in view["ports"].items() if r in PORT_NAMES}
    labelled = [(xy, r) for r, xy in ports.items() if r not in MOTOR_PORTS]
    left = sorted([t for t in labelled if t[0][0] < cx], key=lambda t: t[0][1])
    right = sorted([t for t in labelled if t[0][0] >= cx], key=lambda t: t[0][1])

    def place(items):
        ys, last = [], -1e9
        for (x, y), _ in items:
            last = max(y, last + step)
            ys.append(last)
        if ys and ys[-1] > y1:
            shift = ys[-1] - y1
            ys = [v - shift for v in ys]
        return ys

    vx0, vx1 = x0 - gap - colw, x1 + gap + colw
    vy0, vy1 = y0 - pad, y1 + pad + 70
    out = ['<figure class="ports"><div class="ports-scroll"><svg viewBox="%g %g %g %g" role="img" '
           'aria-label="The IR sensor in its case, with each port labelled">' % (vx0, vy0, vx1 - vx0, vy1 - vy0)]
    out.append('<image href="img/ports-%s.png" x="0" y="0" width="%d" height="%d"/>' % (PORTS_VIEW, W, H))
    for items, side in ((left, -1), (right, 1)):
        for ((px, py), r), ly in zip(items, place(items)):
            tx = x0 - gap if side < 0 else x1 + gap          # text edge nearest the case
            path = "M%.1f %.1f L%.1f %.1f" % (tx + side * -10, ly, px, py)
            out.append('<path d="%s" class="lead-edge"/><path d="%s" class="lead"/>' % (path, path))
            out.append('<circle cx="%.1f" cy="%.1f" r="6" class="pin"/>' % (px, py))
            out.append('<text x="%.1f" y="%.1f" class="lbl" text-anchor="%s">%s</text>'
                       % (tx + side * 6, ly + 10, "end" if side < 0 else "start", e(PORT_NAMES[r])))
    # Motor ports: a numbered marker below each plug. Plugs closer together than a marker
    # are spread apart around their middle so the markers never touch.
    mp = [(ports[r][0], ports[r][1], n) for n, r in enumerate(MOTOR_PORTS, 1) if r in ports]
    R, space = 30, 78
    groups = []
    for t in sorted(mp):
        if groups and t[0] - groups[-1][-1][0] < space:
            groups[-1].append(t)
        else:
            groups.append([t])
    for g in groups:
        mid = sum(t[0] for t in g) / len(g)
        for i, (px, py, n) in enumerate(g):
            mx = mid + (i - (len(g) - 1) / 2) * space
            my = max(t[1] for t in g) + 86
            line = "M%.1f %.1f L%.1f %.1f" % (px, py, mx, my - R)
            out.append('<path d="%s" class="lead-edge"/><path d="%s" class="lead"/>' % (line, line))
            out.append('<circle cx="%.1f" cy="%.1f" r="6" class="pin"/>' % (px, py))
            out.append('<circle cx="%.1f" cy="%.1f" r="%d" class="num"/>' % (mx, my, R))
            out.append('<text x="%.1f" y="%.1f" class="numt" text-anchor="middle">%d</text>' % (mx, my + 13, n))
    out.append("</svg></div>")
    out.append('<figcaption>Motor ports: 1 left wheel, 2 right wheel, 3 and 4 spare.</figcaption></figure>')
    return "".join(out)


MICROBIT_PREFIX = os.path.join(SITE, "img", "microbit")
# Label -> (point on the 1200 px render, side the label sits on). Read off the renders of the
# micro:bit reference model; positions match the micro:bit V2 layout (microbit.org text tour).
MICROBIT_LABELS = {
    "front": [("LED display", (765, 450), 1), ("Button A", (205, 610), -1),
              ("Button B", (995, 610), 1), ("Gold edge", (300, 960), -1)],
    "back": [("Processor", (265, 413), -1), ("Compass and|accelerometer", (160, 690), -1),
             ("USB port", (600, 235), 1), ("Reset button", (800, 250), 1),
             ("Battery socket", (995, 260), 1)],
}


def render_microbit():
    """Front and back micro:bit renders (scripts/render-microbit.py), only when stale."""
    if not os.path.exists(SENSORS_GLB):
        return
    back = MICROBIT_PREFIX + "-back.png"
    if os.path.exists(back) and os.path.getmtime(back) >= os.path.getmtime(SENSORS_GLB):
        return
    r = run([BLENDER, "-b", "-P", os.path.join(ROOT, "scripts", "render-microbit.py"), "--",
             SENSORS_GLB, MICROBIT_PREFIX])
    if not os.path.exists(back):
        sys.stderr.write("render-microbit failed:\n" + r.stdout[-2000:] + r.stderr[-2000:])


def microbit_svg(side):
    """One side of the micro:bit with its key parts labelled, labels in columns either side."""
    if not os.path.exists("%s-%s.png" % (MICROBIT_PREFIX, side)):
        return ""
    bx0, by0, bx1, by1 = 80, 150, 1120, 1035          # the board in the render
    colw, gap, step = 460, 40, 120
    vx0, vx1 = bx0 - gap - colw, bx1 + gap + colw
    out = ['<figure class="ports mb"><div class="ports-scroll"><svg viewBox="%d %d %d %d" role="img" '
           'aria-label="The %s of the micro:bit with its key parts labelled">' % (vx0, by0 - 20, vx1 - vx0, by1 - by0 + 40, side)]
    out.append('<image href="img/microbit-%s.png" x="0" y="0" width="1200" height="1200"/>' % side)
    for col in (-1, 1):
        items = sorted([t for t in MICROBIT_LABELS[side] if t[2] == col], key=lambda t: t[1][1])
        last = -1e9
        for text, (px, py), _ in items:
            ly = max(py, last + step)
            last = ly
            tx = bx0 - gap if col < 0 else bx1 + gap
            line = "M%.1f %.1f L%.1f %.1f" % (tx - col * 10, ly, px, py)
            out.append('<path d="%s" class="lead-edge"/><path d="%s" class="lead"/>' % (line, line))
            out.append('<circle cx="%.1f" cy="%.1f" r="7" class="pin"/>' % (px, py))
            lines = text.split("|")                     # | splits a long label over lines
            x = tx + col * 6
            top = ly + 20 - (len(lines) - 1) * 34
            spans = "".join('<tspan x="%.1f" y="%.1f">%s</tspan>' % (x, top + k * 68, e(t)) for k, t in enumerate(lines))
            out.append('<text class="lbl" text-anchor="%s">%s</text>' % ("end" if col < 0 else "start", spans))
    out.append('</svg></div></figure>')
    return "".join(out)


def sensor_layout(ext):
    """[(sensor n, ref, u, v, angle)] in diagram mm: u right, v down, front up.
    Positions from the viewer's data.json (KiCad coords), angles from the extension."""
    data = json.load(open(os.path.join(SITE, "board", "data.json"), encoding="utf-8"))
    angles = ext_arr(ext["irball.ts"], "sensorAngles") or []
    out = []
    for i, a in enumerate(angles):
        r = "U%d" % (i + 1)
        pcb = data["parts"][r]["pcb"]
        x, y = pcb["x"] + pcb["w"] / 2, pcb["y"] + pcb["h"] / 2
        out.append((i + 1, r, -x, -y, a))      # image is turned 180 degrees so the front is at the top
    return out


def sensor_check(layout):
    """Angle between each sensor's facing and its outward direction from the board centre."""
    import math
    bad = []
    for n, r, u, v, a in layout:
        radial = math.degrees(math.atan2(u, -v)) % 360       # clockwise from up
        diff = abs((radial - a + 180) % 360 - 180)
        if diff > 10:
            bad.append("sensor %d (%s): faces %d, sits at %d" % (n, r, a, round(radial)))
    return bad


def sensor_svg(ext):
    import math
    layout = sensor_layout(ext)
    bad = sensor_check(layout)
    if bad:
        sys.stderr.write("WARNING sensor angles disagree with positions: %s\n" % "; ".join(bad))
    h = SENSORS_MM / 2
    out = ['<figure class="diagram"><svg viewBox="%g %g %g %g" role="img" '
           'aria-label="The IR sensor from above, with the six ball sensors numbered and the way each one faces">'
           % (-h, -h, SENSORS_MM, SENSORS_MM)]
    if os.path.exists(SENSORS_PNG):
        out.append('<image href="img/sensors-top.png" x="%g" y="%g" width="%g" height="%g"/>' % (-h, -h, SENSORS_MM, SENSORS_MM))
    out.append('<defs><marker id="tip" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" '
               'orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" class="tip"/></marker></defs>')
    out.append('<text x="0" y="%g" class="front">Front</text>' % (-h + 6))
    for n, r, u, v, a in layout:
        dx, dy = math.sin(math.radians(a)), -math.cos(math.radians(a))
        x1, y1 = u + dx * 2, v + dy * 2
        x2, y2 = u + dx * 13, v + dy * 13
        cx, cy = u - dx * 7, v - dy * 7
        out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" class="ray-edge"/>' % (x1, y1, x2, y2))
        out.append('<line x1="%.2f" y1="%.2f" x2="%.2f" y2="%.2f" class="ray" marker-end="url(#tip)"/>' % (x1, y1, x2, y2))
        out.append('<circle cx="%.2f" cy="%.2f" r="4.6" class="dot"/><text x="%.2f" y="%.2f" class="num">%d</text>'
                   % (cx, cy, cx, cy + 1.7, n))
    out.append("</svg></figure>")
    return "".join(out)


# ---------------------------------------------------------------- Markdown content
#
# One file per page in content/: NN-name.md, ordered by NN. Front matter between --- lines:
#   title, group (sidebar heading; blank = top), slug (output file name), lang_switch (true/false).
# content/_site.md holds the site name, the description and (as its body) the footer.
# Markdown is a small subset: ## and ### headings, paragraphs, - and 1. lists, **bold**,
# *italic*, `code`, [links](url), ![images](img/x.png), fenced code, and {{ markers }}.
# A ```js fence followed by a ```python fence is a program: blocks image + JavaScript + Python.

CONTENT = os.path.join(ROOT, "content")

# Marker -> what it inserts (also listed in the editor's Insert menu).
MARKERS = {
    "{{ robot-3d }}": "3D model of the IR sensor",
    "{{ ports-diagram }}": "Ports diagram (3D view with labels)",
    "{{ microbit-front }}": "micro:bit front, labelled",
    "{{ microbit-back }}": "micro:bit back, labelled",
    "{{ sensor-diagram }}": "Ball sensor diagram (top view)",
    "{{ blocks motors }}": "Motors blocks",
    "{{ blocks motors more }}": "Motors blocks, more",
    "{{ blocks ir-ball }}": "IR Ball blocks",
    "{{ blocks ir-ball more }}": "IR Ball blocks, more",
    "{{ blocks compass }}": "Compass blocks",
    "{{ blocks compass more }}": "Compass blocks, more",
}
BLOCK_FILES = {"motors": "tank.ts", "ir-ball": "irball.ts", "compass": "heading.ts"}


def read_front(text):
    meta, body = {}, text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end > 0:
            for line in text[3:end].strip().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    v = v.strip().strip('"').strip("'")
                    meta[k.strip()] = {"true": True, "false": False}.get(v.lower(), v)
            body = text[end + 4:].lstrip("\n")
    return meta, body


def load_site():
    path = os.path.join(CONTENT, "_site.md")
    meta, body = read_front(open(path, encoding="utf-8").read()) if os.path.exists(path) else ({}, "")
    return {"project": meta.get("project", PROJECT), "description": meta.get("description", ""), "footer": body}


def page_from(name, text):
    meta, body = read_front(text)
    slug = meta.get("slug") or re.sub(r"^\d+-", "", name[:-3])
    return {"src": name, "file": slug + ".html", "title": meta.get("title", slug), "group": meta.get("group", ""),
            "lang_switch": bool(meta.get("lang_switch")), "md": body}


def load_pages():
    names = sorted(f for f in os.listdir(CONTENT) if re.match(r"\d+.*\.md$", f))
    return [page_from(n, open(os.path.join(CONTENT, n), encoding="utf-8").read()) for n in names]


FENCE = re.compile(r"^```(\w*)\s*$")


def programs_in(md):
    """JavaScript of every program (```js fence followed by ```python fence) in a page."""
    out, blocks = [], fences(md)
    for (l1, c1), (l2, _) in zip(blocks, blocks[1:]):
        if l1 in ("js", "javascript") and l2 in ("python", "py"):
            out.append(c1)
    return out


def fences(md):
    out, lang, buf = [], None, []
    for line in md.split("\n"):
        m = FENCE.match(line)
        if lang is None and m:
            lang, buf = m.group(1).lower(), []
        elif lang is not None and line.strip() == "```":
            out.append((lang, "\n".join(buf) + "\n"))
            lang = None
        elif lang is not None:
            buf.append(line)
    return out


def image_size(path):
    try:
        with open(path, "rb") as f:
            head = f.read(26)
            if head[:8] == b"\x89PNG\r\n\x1a\n":
                return struct.unpack(">II", head[16:24])
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker, ln = struct.unpack(">2sH", f.read(4))
                    if marker[1] in (0xC0, 0xC1, 0xC2):
                        hgt, wid = struct.unpack(">xHH", f.read(5))
                        return wid, hgt
                    f.seek(ln - 2, 1)
    except Exception:
        pass
    return None


def md_inline(t):
    parts = re.split(r"(`[^`]+`)", t)
    out = []
    for p in parts:
        if p.startswith("`") and p.endswith("`") and len(p) > 1:
            out.append("<code>%s</code>" % e(p[1:-1]))
            continue
        s = e(p, quote=False)

        def img(m):
            alt, src = m.group(1), m.group(2)
            size = image_size(os.path.join(SITE, src))
            wh = ' width="%d" height="%d"' % size if size else ""
            return '<img src="%s"%s alt="%s">' % (src, wh, alt)
        s = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)\)", img, s)
        s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r'<a href="\2">\1</a>', s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", s)
        out.append(s)
    return "".join(out)


def slugify(text, used):
    s = re.sub(r"[^a-z0-9]+", "-", re.sub(r"<[^>]+>", "", text).lower()).strip("-") or "section"
    base, n = s, 2
    while s in used:
        s, n = "%s-%d" % (base, n), n + 1
    used.add(s)
    return s


def expand_marker(name, ctx):
    words = name.split()
    if words == ["robot-3d"]:
        return '<iframe class="model" src="board/robot.html" title="3D model of the IR sensor"></iframe>'
    if words == ["ports-diagram"]:
        return ports_svg()
    if words in (["microbit-front"], ["microbit-back"]):
        return microbit_svg(words[0].split("-")[1])
    if words == ["sensor-diagram"]:
        return sensor_svg(ctx["ext"])
    if words and words[0] == "blocks" and len(words) in (2, 3) and words[1] in BLOCK_FILES:
        _, entries = ctx["dict"][BLOCK_FILES[words[1]]]
        more = len(words) == 3 and words[2] == "more"
        return "\n".join(man_entry(x, ctx, ctx["by_fn"]) for x in entries if x["advanced"] == more)
    return '<p class="bad">Unknown marker: <code>%s</code></p>' % e("{{ %s }}" % name)


def md_render(md, ctx):
    lines = md.split("\n")
    out, used, i = [], set(), 0
    para, items, kind = [], [], None

    def flush():
        nonlocal para, items, kind
        if para:
            out.append("<p>%s</p>" % md_inline(" ".join(para)))
            para = []
        if items:
            out.append("<%s>%s</%s>" % (kind, "".join("<li>%s</li>" % md_inline(x) for x in items), kind))
            items, kind = [], None

    def read_fence(j):
        lang = FENCE.match(lines[j]).group(1).lower()
        buf, j = [], j + 1
        while j < len(lines) and lines[j].strip() != "```":
            buf.append(lines[j])
            j += 1
        return lang, "\n".join(buf) + "\n", j + 1

    while i < len(lines):
        line = lines[i]
        s = line.strip()
        if FENCE.match(line):
            flush()
            lang, code1, i = read_fence(i)
            j = i
            while j < len(lines) and not lines[j].strip():
                j += 1
            if lang in ("js", "javascript") and j < len(lines) and FENCE.match(lines[j]) \
                    and FENCE.match(lines[j]).group(1).lower() in ("python", "py"):
                _, code2, i = read_fence(j)
                out.append(langs(block_img(ctx["imgs"].get(code1), "MakeCode blocks"), code1, code2))
            else:
                out.append(code(code1))
            continue
        if s.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?[\s:|-]+\|?$", lines[i + 1].strip()):
            flush()                           # pipe table: header row, --- row, body rows
            cells = lambda row: [md_inline(c.strip()) for c in row.strip().strip("|").split("|")]
            head, rows, i = cells(s), [], i + 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(cells(lines[i]))
                i += 1
            out.append(table(head, rows))
            continue
        m = re.match(r"^\{\{\s*(.+?)\s*\}\}$", s)
        if m:
            flush()
            out.append(expand_marker(m.group(1), ctx))
        elif re.match(r"^#{1,3}\s", s):
            flush()
            level = 3 if s.startswith("###") else 2
            text = s.lstrip("#").strip()
            out.append('<h%d id="%s">%s</h%d>' % (level, slugify(text, used), md_inline(text), level))
        elif re.match(r"^[-*]\s+", s) or re.match(r"^\d+\.\s+", s):
            k = "ul" if s[0] in "-*" else "ol"
            if para or (kind and kind != k):
                flush()
            kind = k
            items.append(re.sub(r"^([-*]|\d+\.)\s+", "", s))
        elif not s:
            flush()
        elif s.startswith("<"):
            flush()
            out.append(line)
        elif items:
            items[-1] += " " + s              # continuation of a list item
        else:
            para.append(s)
        i += 1
    flush()
    return "\n".join(out)


# ---------------------------------------------------------------- site structure

def sidebar(cur, pages):
    out = ['<nav class="side" id="side" aria-label="Pages">']
    group = None
    for p in pages:
        if p["group"] != group:
            if group is not None:
                out.append("</ul>")
            group = p["group"]
            if group:
                out.append('<p class="group">%s</p>' % e(group))
            out.append("<ul>")
        here = ' aria-current="page"' if p["file"] == cur else ""
        out.append('<li><a href="%s"%s>%s</a></li>' % (p["file"], here, e(p["title"])))
    out.append("</ul></nav>")
    return "".join(out)


def on_this_page(html_body):
    hs = [(i, re.sub(r"<[^>]+>", "", t)) for i, t in re.findall(r'<h2 id="([^"]+)"[^>]*>(.*?)</h2>', html_body)]
    if len(hs) < 2:
        return ""
    return ('<nav class="toc" aria-label="On this page"><p class="group">On this page</p><ul>%s</ul></nav>'
            % "".join('<li><a href="#%s">%s</a></li>' % (i, t) for i, t in hs))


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


def render_page(p, pages, ctx, site):
    """Full HTML document for one page (used by the build and the editor preview)."""
    i = [q["file"] for q in pages].index(p["file"]) if p["file"] in [q["file"] for q in pages] else 0
    body = md_render(p["md"], ctx)
    if p["lang_switch"]:
        body = SWITCH + "\n" + body
    project = site["project"]
    title = project if p["file"] == "index.html" else "%s - %s" % (p["title"], project)
    h1 = project if p["file"] == "index.html" else p["title"]
    foot = md_inline(" ".join(site["footer"].split())) if site["footer"].strip() else ""
    return """<!doctype html>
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
<p class="foot">%(foot)s</p>
</main>
%(toc)s
</div>
</body>
</html>
""" % {"title": e(title), "desc": e(site["description"]), "project": e(project), "side": sidebar(p["file"], pages),
       "h1": e(h1), "body": body, "pn": prev_next(i, pages), "foot": foot, "toc": on_this_page(body)}


def make_ctx(pages, render=True):
    """Everything markers need. render=False only looks up block images already made (editor)."""
    ext = load_ext()
    dicts = {f: dictionary(ext[f]) for f in BLOCK_FILES.values()}
    programs = [c for p in pages for c in programs_in(p["md"])]
    codes = [x["render"] for _, entries in dicts.values() for x in entries] + programs
    imgs = render_blocks(codes, whole=programs) if render else block_lookup(codes)
    return {"ext": ext, "dict": dicts, "ports": motor_ports(ext["tank.ts"]), "programs": set(programs),
            "by_fn": {x["fn"]: x for _, entries in dicts.values() for x in entries}, "imgs": imgs}


# ---------------------------------------------------------------- main

def clean(keep):
    for f in os.listdir(SITE):
        if f.endswith(".html") and f not in keep:
            os.remove(os.path.join(SITE, f))
            print("removed site/" + f)


def main():
    os.makedirs(os.path.join(SITE, "img"), exist_ok=True)
    render_hero()
    render_microbit()
    render_sensors()
    render_ports()
    pages, site = load_pages(), load_site()
    clean({p["file"] for p in pages})
    ctx = make_ctx(pages)
    for p in pages:
        with open(os.path.join(SITE, p["file"]), "w", encoding="utf-8") as f:
            f.write(render_page(p, pages, ctx, site))
        print("wrote site/" + p["file"])


if __name__ == "__main__":
    main()
