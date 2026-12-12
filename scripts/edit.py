#!/usr/bin/env python3
"""Editor for the docs site: edit content/*.md with a live preview.

    python3 scripts/edit.py            then open http://localhost:8790/

Stdlib only. Binds to 127.0.0.1. The preview uses the same render code as
scripts/build-docs.py, so {{ markers }} and programs show as they will on the site.
"""
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PORT = int(os.environ.get("PORT", "8790"))

spec = importlib.util.spec_from_file_location("build_docs", os.path.join(HERE, "build-docs.py"))
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)

STATE = {"ctx": None, "drafts": {}, "rendering": set(), "lock": threading.Lock()}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css", ".js": "text/javascript", ".json": "application/json",
         ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".svg": "image/svg+xml",
         ".glb": "model/gltf-binary", ".wasm": "application/wasm", ".stl": "model/stl", ".webp": "image/webp"}


def ctx():
    if STATE["ctx"] is None:
        STATE["ctx"] = bd.make_ctx(bd.load_pages(), render=False)
    return STATE["ctx"]


def pages_with_drafts():
    pages = bd.load_pages()
    for p in pages:
        if p["src"] in STATE["drafts"]:
            q = bd.page_from(p["src"], STATE["drafts"][p["src"]])
            p.update(q)
    return pages


def render_missing(codes):
    """Render block images for new programs in the background."""
    with STATE["lock"]:
        todo = [c for c in codes if c not in STATE["rendering"]]
        STATE["rendering"].update(todo)
    if not todo:
        return

    def work():
        try:
            bd.render_blocks(todo, whole=todo, prune=False)
            ctx()["imgs"].update(bd.block_lookup(todo))
        finally:
            with STATE["lock"]:
                STATE["rendering"].difference_update(todo)
    threading.Thread(target=work, daemon=True).start()


def safe_join(base, rel):
    path = os.path.realpath(os.path.join(base, rel))
    if path != base and not path.startswith(base + os.sep):
        return None
    return path


def md_name_ok(name):
    return bool(re.match(r"^[\w.-]+\.md$", name)) and os.path.dirname(name) == ""


def run_cmd(args):
    r = subprocess.run(args, cwd=ROOT, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    out = "\n".join(l for l in out.splitlines() if not l.startswith("Fontconfig"))
    return r.returncode, out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def static(self, base, rel):
        path = safe_join(base, rel)
        if not path or not os.path.isfile(path):
            return self.send(404, "not found", "text/plain")
        with open(path, "rb") as f:
            self.send(200, f.read(), TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream"))

    # ---- GET
    def do_GET(self):
        u = urlparse(self.path)
        path = unquote(u.path)
        q = parse_qs(u.query)
        if path == "/":
            return self.static(os.path.join(HERE, "editor"), "index.html")
        if path.startswith("/editor/"):
            return self.static(os.path.join(HERE, "editor"), path[len("/editor/"):])
        if path == "/api/pages":
            return self.send(200, [{"src": p["src"], "title": p["title"], "group": p["group"], "file": p["file"]}
                                   for p in bd.load_pages()])
        if path == "/api/page":
            name = q.get("name", [""])[0]
            if not md_name_ok(name):
                return self.send(400, {"error": "bad name"})
            with open(os.path.join(bd.CONTENT, name), encoding="utf-8") as f:
                return self.send(200, {"name": name, "text": f.read()})
        if path == "/api/markers":
            return self.send(200, [{"marker": k, "label": v} for k, v in bd.MARKERS.items()])
        if path.startswith("/preview/"):
            rel = path[len("/preview/"):] or "index.html"
            pages = pages_with_drafts()
            page = next((p for p in pages if p["file"] == rel), None)
            if page:
                c = ctx()
                missing = [x for x in bd.programs_in(page["md"]) if x not in c["imgs"]]
                if missing:
                    c["imgs"].update(bd.block_lookup(missing))
                    missing = [x for x in missing if x not in c["imgs"]]
                    render_missing(missing)
                html = bd.render_page(page, pages, c, bd.load_site())
                if missing:
                    html = html.replace("</body>", '<script>window.blocksPending = %d;</script></body>' % len(missing))
                return self.send(200, html, TYPES[".html"])
            return self.static(bd.SITE, rel)
        return self.send(404, "not found", "text/plain")

    # ---- POST
    def do_POST(self):
        u = urlparse(self.path)
        path = u.path
        if path == "/api/draft":
            d = self.body_json()
            if not md_name_ok(d.get("name", "")):
                return self.send(400, {"error": "bad name"})
            STATE["drafts"][d["name"]] = d.get("text", "")
            p = bd.page_from(d["name"], d.get("text", ""))
            return self.send(200, {"file": p["file"]})
        if path == "/api/save":
            d = self.body_json()
            if not md_name_ok(d.get("name", "")):
                return self.send(400, {"error": "bad name"})
            with open(os.path.join(bd.CONTENT, d["name"]), "w", encoding="utf-8") as f:
                f.write(d.get("text", ""))
            STATE["drafts"].pop(d["name"], None)
            return self.send(200, {"saved": d["name"]})
        if path == "/api/new":
            d = self.body_json()
            title = (d.get("title") or "New page").strip()
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "page"
            nums = [int(m.group(1)) for f in os.listdir(bd.CONTENT) for m in [re.match(r"(\d+)-", f)] if m]
            name = "%02d-%s.md" % (max(nums + [0]) + 1, slug)
            text = "---\ntitle: %s\ngroup: %s\nslug: %s\n---\nWrite here.\n" % (title, (d.get("group") or "").strip(), slug)
            with open(os.path.join(bd.CONTENT, name), "w", encoding="utf-8") as f:
                f.write(text)
            return self.send(200, {"name": name})
        if path == "/api/upload":
            q = parse_qs(u.query)
            raw = os.path.basename(q.get("name", ["image.png"])[0])
            stem, ext = os.path.splitext(raw)
            ext = ext.lower()
            if ext not in (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"):
                return self.send(400, {"error": "images only"})
            stem = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-") or "image"
            name, n = stem + ext, 2
            while os.path.exists(os.path.join(bd.SITE, "img", name)):
                name, n = "%s-%d%s" % (stem, n, ext), n + 1
            size = int(self.headers.get("Content-Length") or 0)
            with open(os.path.join(bd.SITE, "img", name), "wb") as f:
                f.write(self.rfile.read(size))
            return self.send(200, {"md": "![%s](img/%s)" % (stem.replace("-", " "), name)})
        if path == "/api/build":
            code, out = run_cmd([sys.executable, os.path.join(HERE, "build-docs.py")])
            STATE["ctx"] = None
            return self.send(200, {"ok": code == 0, "output": out})
        if path == "/api/publish":
            code, out = run_cmd([sys.executable, os.path.join(HERE, "build-docs.py")])
            if code == 0:
                code2, out2 = run_cmd(["bash", os.path.join(HERE, "publish-public.sh"), "--no-build"])
                code, out = code2, out + "\n\n" + out2
            return self.send(200, {"ok": code == 0, "output": out})
        return self.send(404, {"error": "not found"})


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    url = "http://localhost:%d/" % PORT
    print("Editor running at", url, "(Ctrl+C to stop)")
    if "--no-open" not in sys.argv:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
