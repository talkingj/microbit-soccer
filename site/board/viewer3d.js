/* micro:bit soccer robot - 3D view (board + case). three.js, loaded on first show.
   Scene is driven by models/models.json. Board frame: mm, X right, Y = -KiCad y, Z up, Z=0 = board bottom.
   API: window.Viewer3D = { mount(container), show(), hide(), select(ref) }
   Emits: window 'viewer3d:pick' CustomEvent {detail:{ref}} when a part is clicked. */

const BASE = 'models/';
const SEL_EMISSIVE = 0x2b8fe0;   // light blue tint on the selected part(s)
const DRAG_PX = 4;
const PRESETS = {
  top: [0, -0.0001, 1],
  bottom: [0, -0.0001, -1],
  iso: [0.85, -1.35, 1.15]
};

let T = null;                 // three namespace + addons, once loaded
let container = null;
let loading = null;           // promise of first load
let visible = false;
let ui = {};
let st = null;                // scene state
let data = null;              // data.json (refs, values, nets)
let pending = null;           // selection requested before models finished loading

/* ---------- public API ---------- */

const Viewer3D = {
  mount(el) {
    if (container) return;
    container = el;
    buildUI();
  },
  show() {
    if (!container) Viewer3D.mount(document.getElementById('view-3d'));
    visible = true;
    container.hidden = false;
    if (!loading) loading = init().catch((err) => { console.error(err); msg('Could not load 3D view: ' + err.message); });
    else if (st) { resize(); render(); }
  },
  hide() {
    visible = false;
    if (container) container.hidden = true;
  },
  select(ref) {
    applySelection(ref ? new Set([ref]) : new Set());
  }
};
window.Viewer3D = Viewer3D;

/* ---------- UI ---------- */

function h(tag, cls, text, parent) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  if (parent) parent.appendChild(e);
  return e;
}

function buildUI() {
  container.textContent = '';
  ui.msg = h('div', 'msg', 'Loading 3D model...', container);
  ui.bar = h('div', 'v3-bar', null, container);
  ui.bar.hidden = true;
  const views = h('span', 'v3-group', null, ui.bar);
  [['Fit', () => fit()], ['Top', () => preset('top')], ['Bottom', () => preset('bottom')], ['Iso', () => preset('iso')]]
    .forEach(([label, fn]) => { const b = h('button', 'v3-btn', label, views); b.type = 'button'; b.addEventListener('click', fn); });
  ui.models = h('span', 'v3-group', null, ui.bar);
  const sliders = h('span', 'v3-group', null, ui.bar);
  ui.opacity = slider(sliders, 'Case', 0.1, 1, 0.05, 1, () => applyOpacity());
  ui.explode = slider(sliders, 'Explode', 0, 60, 1, 0, () => applyExplode());
  ui.hover = h('div', 'v3-hover', null, container);
}

function slider(parent, label, min, max, step, value, fn) {
  const l = h('label', 'v3-range', null, parent);
  h('span', null, label, l);
  const r = h('input', null, null, l);
  Object.assign(r, { type: 'range', min, max, step, value });
  r.addEventListener('input', fn);
  return r;
}

function msg(text) {
  if (!ui.msg) return;
  ui.msg.hidden = !text;
  ui.msg.textContent = text || '';
}

/* ---------- load ---------- */

async function loadThree() {
  const [three, oc, gltf, stl, obj, vrml] = await Promise.all([
    import('three'),
    import('three/addons/controls/OrbitControls.js'),
    import('three/addons/loaders/GLTFLoader.js'),
    import('three/addons/loaders/STLLoader.js'),
    import('three/addons/loaders/OBJLoader.js'),
    import('three/addons/loaders/VRMLLoader.js')
  ]);
  T = Object.assign({}, three, {
    OrbitControls: oc.OrbitControls, GLTFLoader: gltf.GLTFLoader, STLLoader: stl.STLLoader,
    OBJLoader: obj.OBJLoader, VRMLLoader: vrml.VRMLLoader
  });
}

async function init() {
  msg('Loading 3D model...');
  const [, list, d] = await Promise.all([
    loadThree(),
    fetch(BASE + 'models.json', { cache: 'no-cache' }).then((r) => { if (!r.ok) throw new Error('models.json: HTTP ' + r.status); return r.json(); }),
    fetch('data.json', { cache: 'no-cache' }).then((r) => r.ok ? r.json() : null).catch(() => null)
  ]);
  data = d;
  setupScene();
  const entries = (list.models || list).filter((e) => e && e.file);
  const prog = {};
  const progress = () => {
    let a = 0, b = 0;
    for (const k in prog) { a += prog[k][0]; b += prog[k][1]; }
    msg(b ? 'Loading 3D model... ' + Math.min(99, Math.round(100 * a / b)) + '%' : 'Loading 3D model... ' + (a / 1e6).toFixed(1) + ' MB');
  };
  const failed = [];
  entries.forEach((e, i) => { e._i = i; });
  await Promise.all(entries.map((e) => loadEntry(e, (ev) => { prog[e.id] = [ev.loaded, ev.total || ev.loaded]; progress(); })
    .catch((err) => { console.error(e.file, err); failed.push(e.file); })));
  buildModelToggles();
  applyOpacity();
  applyExplode();
  msg(failed.length ? 'Could not load ' + failed.join(', ') : '');
  ui.bar.hidden = false;
  preset('iso');
  syncFromHash();
  if (pending) { applySelection(pending); pending = null; }
}

function setupScene() {
  const renderer = new T.WebGLRenderer({ antialias: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0xffffff, 1);
  renderer.outputColorSpace = T.SRGBColorSpace;
  container.insertBefore(renderer.domElement, container.firstChild);
  renderer.domElement.className = 'v3-canvas';

  const scene = new T.Scene();
  const camera = new T.PerspectiveCamera(35, 1, 1, 5000);
  camera.up.set(0, 0, 1);
  camera.position.set(150, -230, 200);
  scene.add(new T.HemisphereLight(0xffffff, 0x8a8a8a, 2.2));
  const key = new T.DirectionalLight(0xffffff, 1.4);
  key.position.set(0.4, -0.6, 1);
  camera.add(key);                      // light follows the view, so every side reads
  scene.add(camera);
  const fill = new T.DirectionalLight(0xffffff, 0.5);
  fill.position.set(-1, 1, 0.6);
  scene.add(fill);

  const controls = new T.OrbitControls(camera, renderer.domElement);
  controls.enableDamping = false;
  controls.screenSpacePanning = true;
  controls.zoomToCursor = true;
  controls.addEventListener('change', render);

  st = { renderer, scene, camera, controls, models: [], refs: new Map(), selected: new Set(), raf: 0 };
  new ResizeObserver(() => { resize(); render(); }).observe(container);
  bindPointer(renderer.domElement);
  resize();
}

function loaderFor(file) {
  const ext = file.split('.').pop().toLowerCase();
  if (ext === 'glb' || ext === 'gltf') return ['gltf', new T.GLTFLoader()];
  if (ext === 'stl') return ['stl', new T.STLLoader()];
  if (ext === 'obj') return ['obj', new T.OBJLoader()];
  if (ext === 'wrl') return ['wrl', new T.VRMLLoader()];
  throw new Error('unsupported file type: ' + file);
}

const isRef = (name) => !!name && (data && data.parts ? !!data.parts[name] : /^[A-Z]{1,4}\d+$/.test(name));

async function loadEntry(e, onProgress) {
  const [kind, loader] = loaderFor(e.file);
  const res = await loader.loadAsync(BASE + e.file, onProgress);
  let obj;
  if (kind === 'stl') {
    obj = new T.Mesh(res, new T.MeshStandardMaterial({ color: e.color || '#cccccc', roughness: 0.75, metalness: 0 }));
  } else if (kind === 'gltf') {
    obj = res.scene;
  } else {
    obj = res;
  }
  const units = { m: 1000, cm: 10, in: 25.4, mm: 1 }[e.units || 'mm'] || 1;
  const inner = new T.Group();
  inner.scale.setScalar(units);
  if (e.up === 'y') inner.rotation.x = Math.PI / 2;   // Y-up file -> Z-up board frame
  inner.add(obj);
  const outer = new T.Group();
  outer.name = e.id;
  outer.add(inner);
  const p = e.position || [0, 0, 0], r = e.rotation || [0, 0, 0], s = e.scale == null ? 1 : e.scale;
  outer.position.set(p[0], p[1], p[2]);
  outer.rotation.set(r[0] * Math.PI / 180, r[1] * Math.PI / 180, r[2] * Math.PI / 180);
  if (Array.isArray(s)) outer.scale.set(s[0], s[1], s[2]); else outer.scale.setScalar(s);

  const m = { e, outer, meshes: [], base: outer.position.clone(), visible: e.visible !== false };
  outer.traverse((o) => {
    if (!o.isMesh) return;
    const mats = (Array.isArray(o.material) ? o.material : [o.material]).map((mat) => {
      const c = mat.clone();
      if ('metalness' in c) { c.metalness = Math.min(c.metalness, 0.2); c.roughness = Math.max(c.roughness, 0.45); }
      if (e.color && kind !== 'stl' && c.color) c.color.set(e.color);
      c.userData.baseOpacity = c.opacity;
      c.userData.baseTransparent = c.transparent;
      if (c.emissive) c.userData.emissive = c.emissive.clone();
      return c;
    });
    o.material = Array.isArray(o.material) ? mats : mats[0];
    let ref = e.ref || null;
    if (!ref && kind === 'gltf') {
      for (let a = o; a && a !== outer; a = a.parent) if (isRef(a.name)) { ref = a.name; break; }
    }
    if (ref) {
      o.userData.ref = ref;
      if (!st.refs.has(ref)) st.refs.set(ref, []);
      st.refs.get(ref).push(o);
    }
    m.meshes.push(o);
  });
  st.models.push(m);
  st.models.sort((a, b) => a.e._i - b.e._i);
  st.scene.add(outer);
  updateVisibility();
}

/* ---------- model controls ---------- */

function buildModelToggles() {
  ui.models.textContent = '';
  const order = new Map();
  st.models.forEach((m) => order.set(m.e.id, m));
  const entries = [...order.values()].filter((m) => !m.e.group);
  entries.sort((a, b) => listIndex(a) - listIndex(b));
  entries.forEach((m) => {
    const l = h('label', 'v3-check', null, ui.models);
    const cb = h('input', null, null, l);
    cb.type = 'checkbox';
    cb.checked = m.visible;
    h('span', null, m.e.label || m.e.id, l);
    cb.addEventListener('change', () => { m.visible = cb.checked; updateVisibility(); render(); });
  });
}
function listIndex(m) { return m.e._i; }

function modelById(id) { return st.models.find((m) => m.e.id === id); }

function updateVisibility() {
  st.models.forEach((m) => {
    const g = m.e.group ? modelById(m.e.group) : null;
    m.outer.visible = m.visible && (!m.e.group || !g || g.visible);
  });
}

function applyOpacity() {
  if (!st) return;
  const k = +ui.opacity.value;
  st.models.forEach((m) => {
    if (!m.e.case) return;
    const op = (m.e.opacity == null ? 1 : m.e.opacity) * k;
    m.meshes.forEach((o) => [].concat(o.material).forEach((c) => {
      c.opacity = op;
      c.transparent = op < 0.999;
      c.depthWrite = op >= 0.999;
      c.needsUpdate = true;
    }));
    m.outer.renderOrder = op < 0.999 ? 2 : 0;
    m.meshes.forEach((o) => { o.renderOrder = m.outer.renderOrder; });
  });
  render();
}

function applyExplode() {
  if (!st) return;
  const v = +ui.explode.value;
  st.models.forEach((m) => { m.outer.position.z = m.base.z + (m.e.explode || 0) * v; });
  render();
}

/* ---------- camera ---------- */

function visibleBox() {
  const box = new T.Box3();
  st.models.forEach((m) => { if (m.outer.visible) box.expandByObject(m.outer); });
  if (box.isEmpty()) box.set(new T.Vector3(-60, -60, -20), new T.Vector3(60, 60, 20));
  return box;
}

function fit(dir) {
  if (!st) return;
  const { camera, controls } = st;
  const box = visibleBox();
  const c = box.getCenter(new T.Vector3());
  const r = box.getBoundingSphere(new T.Sphere()).radius;
  const d = dir ? new T.Vector3().fromArray(dir).normalize() : camera.position.clone().sub(controls.target).normalize();
  const vfov = camera.fov * Math.PI / 180;
  const hfov = 2 * Math.atan(Math.tan(vfov / 2) * camera.aspect);
  const dist = r / Math.sin(Math.min(vfov, hfov) / 2) * 1.02;
  controls.target.copy(c);
  camera.position.copy(c).addScaledVector(d, dist);
  camera.near = Math.max(0.5, dist - r * 2);
  camera.far = dist + r * 4;
  camera.updateProjectionMatrix();
  controls.update();
  render();
}

function preset(name) { fit(PRESETS[name]); }

function resize() {
  if (!st) return;
  const w = container.clientWidth, hgt = container.clientHeight;
  if (!w || !hgt) return;
  st.renderer.setSize(w, hgt, false);
  st.camera.aspect = w / hgt;
  st.camera.updateProjectionMatrix();
}

function render() {
  if (!st || st.raf) return;
  st.raf = requestAnimationFrame(() => {
    st.raf = 0;
    if (visible) st.renderer.render(st.scene, st.camera);
  });
}

/* ---------- picking ---------- */

const ray = { caster: null, ndc: null };

function pickAt(clientX, clientY) {
  if (!ray.caster) { ray.caster = new T.Raycaster(); ray.ndc = new T.Vector2(); }
  const rect = st.renderer.domElement.getBoundingClientRect();
  ray.ndc.set(((clientX - rect.left) / rect.width) * 2 - 1, -((clientY - rect.top) / rect.height) * 2 + 1);
  ray.caster.setFromCamera(ray.ndc, st.camera);
  const targets = [];
  st.models.forEach((m) => { if (m.outer.visible && !m.e.case) targets.push(...m.meshes); });
  const hit = ray.caster.intersectObjects(targets, false)[0];
  return hit ? (hit.object.userData.ref || '') : null;
}

function bindPointer(el) {
  let down = null, hoverRaf = 0, lastMove = null;
  el.addEventListener('pointerdown', (e) => { down = { x: e.clientX, y: e.clientY, b: e.button }; });
  el.addEventListener('pointerup', (e) => {
    if (!down || down.b !== 0) { down = null; return; }
    const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y) > DRAG_PX;
    down = null;
    if (moved) return;
    const ref = pickAt(e.clientX, e.clientY);
    if (ref) {
      window.dispatchEvent(new CustomEvent('viewer3d:pick', { detail: { ref } }));
      setHash(ref);
    } else if (st.selected.size) {
      setHash('');
    }
  });
  el.addEventListener('pointermove', (e) => {
    if (e.buttons) { ui.hover.hidden = true; return; }
    lastMove = e;
    if (hoverRaf) return;
    hoverRaf = requestAnimationFrame(() => {
      hoverRaf = 0;
      const ref = pickAt(lastMove.clientX, lastMove.clientY);
      el.style.cursor = ref ? 'pointer' : '';
      const part = ref && data && data.parts && data.parts[ref];
      ui.hover.textContent = ref ? ref + (part && part.value ? '  ' + part.value : '') : '';
      ui.hover.hidden = !ref;
    });
  });
  el.addEventListener('pointerleave', () => { ui.hover.hidden = true; });
  el.addEventListener('dblclick', () => fit());
}

/* ---------- selection / hash ---------- */

// app.js listens for hashchange; replaceState + a synthetic event avoids piling up history entries.
function setHash(ref) {
  const want = ref ? '#' + encodeURIComponent(ref) : '';
  if (location.hash !== want) origReplace.call(history, history.state, '', location.pathname + location.search + want);
  window.dispatchEvent(new HashChangeEvent('hashchange'));
}

function refsFromHash() {
  const hs = decodeURIComponent(location.hash.slice(1));
  if (!hs) return new Set();
  if (hs.indexOf('net=') !== 0) return new Set([hs]);
  const net = data && data.nets && data.nets[hs.slice(4)];
  const out = new Set();
  if (net) {
    (net.nodes || []).forEach((n) => out.add(String(n).replace(/\.[^.]*$/, '')));
    (net.pads || []).forEach((p) => out.add(p.ref));
  }
  return out;
}

function syncFromHash() { applySelection(refsFromHash()); }

function applySelection(refs) {
  if (!st || !st.models.length) { pending = refs; return; }
  st.selected.forEach((ref) => tint(ref, false));
  st.selected = new Set([...refs].filter((r) => st.refs.has(r)));
  st.selected.forEach((ref) => tint(ref, true));
  render();
}

function tint(ref, on) {
  (st.refs.get(ref) || []).forEach((o) => [].concat(o.material).forEach((c) => {
    if (!c.emissive) return;
    if (on) { c.emissive.setHex(SEL_EMISSIVE); c.emissiveIntensity = 0.65; }
    else { c.emissive.copy(c.userData.emissive); c.emissiveIntensity = 1; }
  }));
}

window.addEventListener('hashchange', () => { if (st) syncFromHash(); });
// app.js updates the hash with history.replaceState (no hashchange), so follow that too.
const origReplace = history.replaceState;
history.replaceState = function () {
  const r = origReplace.apply(this, arguments);
  if (st) syncFromHash();
  return r;
};

/* ---------- tabs (PCB | 3D) ---------- */

function setView(v) {
  const is3d = v === '3d';
  document.querySelectorAll('#pcb-tabs [data-view]').forEach((b) => {
    b.classList.toggle('on', b.dataset.view === v);
    b.setAttribute('aria-selected', b.dataset.view === v ? 'true' : 'false');
  });
  const pcb = document.getElementById('view-pcb');
  if (pcb) pcb.style.visibility = is3d ? 'hidden' : '';   // keep its size so the SVG viewer state survives
  if (is3d) Viewer3D.show(); else Viewer3D.hide();
  const q = new URLSearchParams(location.search);
  if (is3d) q.set('view', '3d'); else q.delete('view');
  const qs = q.toString();
  origReplace.call(history, history.state, '', location.pathname + (qs ? '?' + qs : '') + location.hash);
}

document.querySelectorAll('#pcb-tabs [data-view]').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
const fitBtn = document.getElementById('fit');
if (fitBtn) fitBtn.addEventListener('click', () => { if (visible) fit(); });
document.addEventListener('keydown', (e) => {
  if (!visible || e.metaKey || e.ctrlKey || e.altKey || /^(INPUT|TEXTAREA)$/.test(e.target.tagName)) return;
  if ((e.key === 'f' || e.key === 'F') && container && container.matches(':hover')) fit();
});
if (new URLSearchParams(location.search).get('view') === '3d') setView('3d');
