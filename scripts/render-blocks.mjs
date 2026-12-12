#!/usr/bin/env node
// Render MakeCode snippets to PNG with MakeCode's own docs renderer, so the
// docs page can show blocks without loading the editor in every visitor's browser.
//
//   node scripts/render-blocks.mjs <snippets.json> <outdir>
//
// snippets.json: [{"key": "<sha1 of code>", "code": "..."}]
// Writes <outdir>/<key>.png. Existing files are skipped. Needs Google Chrome.
import http from "node:http";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";

const [, , listFile, outDir] = process.argv;
const PKG = process.env.RCJA_PKG || "rcja-soccer=github:talkingj/pxt-rcja-soccer";
const RENDERER = "https://makecode.microbit.org/--docs?render=1&lang=en";
const CHROME = process.env.CHROME || "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

const todo = JSON.parse(fs.readFileSync(listFile, "utf8"))
  .filter((s) => !fs.existsSync(path.join(outDir, s.key + ".png")));
if (!todo.length) { console.log("blocks: all up to date"); process.exit(0); }
fs.mkdirSync(outDir, { recursive: true });

// Host page: iframes the renderer and collects results into window.done.
const host = `<!doctype html><body><script>
window.done = {};
const todo = ${JSON.stringify(todo)};
const f = document.createElement('iframe');
f.src = ${JSON.stringify(RENDERER)};
document.body.appendChild(f);
addEventListener('message', (ev) => {
  const m = ev.data;
  if (!m || m.source !== 'makecode') return;
  if (m.type === 'renderready') todo.forEach((s) => f.contentWindow.postMessage(
    { type: 'renderblocks', id: s.key, code: s.code, options: { package: ${JSON.stringify(PKG)}, snippetMode: !!s.snippetMode } }, '*'));
  if (m.type === 'renderblocks') window.done[m.id] = m.error ? { error: String(m.error) } : { uri: m.uri };
});
</script>`;
const server = http.createServer((_, res) => { res.setHeader("content-type", "text/html"); res.end(host); });
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const hostUrl = `http://127.0.0.1:${server.address().port}/`;

const profile = fs.mkdtempSync(path.join(os.tmpdir(), "render-blocks-"));
const chrome = spawn(CHROME, ["--headless=new", "--disable-gpu", "--remote-debugging-port=0",
  `--user-data-dir=${profile}`, "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
const cleanup = async () => {
  const exited = new Promise((r) => chrome.once("exit", r));
  chrome.kill();
  await Promise.race([exited, new Promise((r) => setTimeout(r, 5000))]);
  server.close();
  try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 3 }); } catch {}
};

try {
  const wsUrl = await new Promise((resolve, reject) => {
    let buf = "";
    chrome.stderr.on("data", (d) => {
      buf += d;
      const m = buf.match(/DevTools listening on (ws:\S+)/);
      if (m) resolve(m[1]);
    });
    setTimeout(() => reject(new Error("Chrome did not start")), 15000);
  });
  const port = new URL(wsUrl).port;
  const pages = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const ws = new WebSocket(pages.find((p) => p.type === "page").webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r, { once: true }));
  let id = 0;
  const pending = new Map();
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { pending.get(m.id)(m.result); pending.delete(m.id); }
  });
  const send = (method, params = {}) => new Promise((r) => {
    pending.set(++id, r);
    ws.send(JSON.stringify({ id, method, params }));
  });
  const evalJs = async (expr) =>
    (await send("Runtime.evaluate", { expression: expr, returnByValue: true })).result.value;

  await send("Page.navigate", { url: hostUrl });
  const deadline = Date.now() + 120000;
  let done = {};
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 1000));
    done = (await evalJs("window.done")) || {};
    if (Object.keys(done).length >= todo.length) break;
  }
  let ok = 0;
  for (const s of todo) {
    const r = done[s.key];
    if (!r || r.error || !r.uri) { console.error(`blocks: ${s.key} failed: ${r ? r.error : "timeout"}`); continue; }
    const m = r.uri.match(/^data:image\/(png|svg\+xml);base64,(.*)$/);
    if (!m || m[1] !== "png") { console.error(`blocks: ${s.key} unexpected uri ${r.uri.slice(0, 40)}`); continue; }
    fs.writeFileSync(path.join(outDir, s.key + ".png"), Buffer.from(m[2], "base64"));
    ok++;
  }
  console.log(`blocks: rendered ${ok}/${todo.length}`);
  ws.close();
} finally {
  await cleanup();
}
