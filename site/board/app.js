/* micro:bit soccer robot - schematic/PCB viewer. Vanilla JS, no build step. */
(function () {
  'use strict';

  var SVGNS = 'http://www.w3.org/2000/svg';
  var BASE = /(^|[?&])mock\b/.test(location.search) ? '_mock/' : '';
  var DRAG_PX = 4;
  var TOL_PX = { pcb: 3, sch: 4 };   // hit tolerance around tracks / wires, CSS px
  // Highlight colours for copper, per layer (board.svg draws them at 0.6 opacity).
  var CU = { 'F.Cu': '#d81e1e', 'B.Cu': '#1f62d6' };

  var data = null;
  var views = {};          // sch, pcb -> Viewer
  var selection = null;    // {type:'part', ref} | {type:'net', name}
  var geom = {};           // net -> {tracks, vias, zones, sch_wires} from nets-geom.json
  var index = { pcb: null, sch: null };  // flat hit-test tables per pane
  var hoverKey = '';       // what the hover overlay currently shows
  var tip = document.getElementById('tip');
  var statusEl = document.getElementById('status');
  var statusIdle = statusEl.innerHTML;

  function el(tag, attrs, parent) {
    var e = document.createElementNS(SVGNS, tag);
    for (var k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function h(tag, cls, text, parent) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    if (parent) parent.appendChild(e);
    return e;
  }

  /* ---------- Viewer: one pane, pan/zoom via viewBox ---------- */

  function Viewer(name, container) {
    this.name = name;
    this.box = container;
    this.svg = null;
    this.content = null;   // [x, y, w, h] fit target
    this.cx = 0; this.cy = 0; this.s = 1;  // centre (user units) and user units per CSS px
    this.W = 1; this.H = 1;
    this.raf = 0;
    this.sel = null;
    this.hov = null;
    this.dim = null;
  }

  Viewer.prototype.mount = function (svgText, viewBox) {
    var doc = new DOMParser().parseFromString(svgText, 'image/svg+xml');
    var src = doc.documentElement;
    if (!src || src.nodeName.toLowerCase() !== 'svg') throw new Error('not an SVG');
    var svg = document.importNode(src, true);
    svg.removeAttribute('width');
    svg.removeAttribute('height');
    svg.setAttribute('preserveAspectRatio', 'none');
    if (!viewBox) {
      var vb = (svg.getAttribute('viewBox') || '').split(/[\s,]+/).map(Number);
      viewBox = vb.length === 4 && vb.every(isFinite) ? vb : [0, 0, 100, 100];
    }
    this.content = viewBox;
    this.box.textContent = '';
    this.box.appendChild(svg);
    this.svg = svg;
    var ov = el('g', { 'class': 'ov' }, svg);
    var pad = Math.max(viewBox[2], viewBox[3]) * 4;
    this.dim = el('rect', { 'class': 'ov-dim', x: viewBox[0] - pad, y: viewBox[1] - pad,
      width: viewBox[2] + 2 * pad, height: viewBox[3] + 2 * pad }, ov);
    this.dim.style.display = 'none';
    this.sel = el('g', { 'class': 'ov-sel' }, ov);
    this.hov = el('g', { 'class': 'ov-hov' }, ov);
    this.measure();
    this.fit();
    var self = this;
    new ResizeObserver(function () { self.measure(); self.apply(); }).observe(this.box);
    this.bind();
  };

  Viewer.prototype.measure = function () {
    var r = this.box.getBoundingClientRect();
    this.W = Math.max(1, r.width); this.H = Math.max(1, r.height);
  };

  Viewer.prototype.vb = function () {
    var w = this.W * this.s, hh = this.H * this.s;
    return [this.cx - w / 2, this.cy - hh / 2, w, hh];
  };

  Viewer.prototype.apply = function () {
    if (!this.svg) return;
    var v = this.vb();
    this.svg.setAttribute('viewBox', v[0] + ' ' + v[1] + ' ' + v[2] + ' ' + v[3]);
  };

  Viewer.prototype.schedule = function () {
    if (this.raf) return;
    var self = this;
    this.raf = requestAnimationFrame(function () { self.raf = 0; self.apply(); });
  };

  Viewer.prototype.fitBox = function (b, margin) {
    margin = margin == null ? 0.04 : margin;
    var w = Math.max(b[2], 1e-6), hh = Math.max(b[3], 1e-6);
    this.cx = b[0] + b[2] / 2; this.cy = b[1] + b[3] / 2;
    this.s = Math.max(w / this.W, hh / this.H) * (1 + 2 * margin);
    this.schedule();
  };

  Viewer.prototype.fit = function () { if (this.content) this.fitBox(this.content); };

  // Pan (and zoom out if needed) so box b is in view. Leaves view alone if already visible.
  Viewer.prototype.reveal = function (b) {
    var v = this.vb();
    var inside = b[0] >= v[0] && b[1] >= v[1] && b[0] + b[2] <= v[0] + v[2] && b[1] + b[3] <= v[1] + v[3];
    if (inside) return;
    var need = Math.max(b[2] / this.W, b[3] / this.H) * 1.3;
    if (need > this.s) this.s = need;
    this.cx = b[0] + b[2] / 2; this.cy = b[1] + b[3] / 2;
    this.schedule();
  };

  Viewer.prototype.toUser = function (clientX, clientY) {
    var r = this.box.getBoundingClientRect();
    var v = this.vb();
    return [v[0] + (clientX - r.left) * this.s, v[1] + (clientY - r.top) * this.s];
  };

  Viewer.prototype.zoomAt = function (clientX, clientY, factor) {
    var p = this.toUser(clientX, clientY);
    var c = this.content || [0, 0, 1, 1];
    var maxS = Math.max(c[2] / this.W, c[3] / this.H) * 8;
    var minS = maxS / 20000;
    var ns = Math.min(maxS, Math.max(minS, this.s / factor));
    var k = ns / this.s;
    this.cx = p[0] + (this.cx - p[0]) * k;
    this.cy = p[1] + (this.cy - p[1]) * k;
    this.s = ns;
    this.schedule();
  };

  Viewer.prototype.panPx = function (dx, dy) {
    this.cx -= dx * this.s; this.cy -= dy * this.s;
    this.schedule();
  };

  Viewer.prototype.bind = function () {
    var self = this, box = this.box;
    var ptrs = new Map();
    var downHit = null, moved = false, start = null, pinch = null;

    box.addEventListener('wheel', function (e) {
      e.preventDefault();
      var d = e.deltaY * (e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1);
      if (e.ctrlKey) d *= 3; // trackpad pinch arrives as ctrl+wheel with small deltas
      self.zoomAt(e.clientX, e.clientY, Math.exp(-d * 0.0015));
      if (!ptrs.size) hover(self, e);
    }, { passive: false });

    box.addEventListener('pointerdown', function (e) {
      if (e.button !== 0 && e.button !== 1) return;
      if (e.button === 1) e.preventDefault();
      try { box.setPointerCapture(e.pointerId); } catch (err) { /* synthetic or already released pointer */ }
      ptrs.set(e.pointerId, [e.clientX, e.clientY]);
      if (ptrs.size === 1) {
        downHit = hitTest(self, e.clientX, e.clientY);
        moved = false;
        start = [e.clientX, e.clientY];
      } else if (ptrs.size === 2) {
        moved = true; downHit = null;
        pinch = pinchState(ptrs);
      }
    });

    box.addEventListener('pointermove', function (e) {
      var prev = ptrs.get(e.pointerId);
      if (!prev) { if (e.pointerType === 'mouse') hover(self, e); return; }
      var cur = [e.clientX, e.clientY];
      ptrs.set(e.pointerId, cur);
      if (ptrs.size >= 2) {
        var p = pinchState(ptrs);
        if (pinch) {
          self.panPx(p.mx - pinch.mx, p.my - pinch.my);
          if (pinch.d > 0) self.zoomAt(p.mx, p.my, p.d / pinch.d);
        }
        pinch = p;
        return;
      }
      if (!moved && Math.hypot(cur[0] - start[0], cur[1] - start[1]) > DRAG_PX) {
        moved = true;
        box.classList.add('dragging');
        clearHover();
      }
      if (moved) self.panPx(cur[0] - prev[0], cur[1] - prev[1]);
    });

    function end(e) {
      if (!ptrs.has(e.pointerId)) return;
      ptrs.delete(e.pointerId);
      if (ptrs.size === 1) { pinch = null; return; }
      if (ptrs.size > 0) return;
      box.classList.remove('dragging');
      pinch = null;
      if (!moved && e.type === 'pointerup' && e.button === 0) {
        if (downHit && downHit.type === 'pad') select({ type: 'part', ref: downHit.ref }, self.name);
        else if (downHit) select(downHit, self.name);
        else select(null);
      }
    }
    box.addEventListener('pointerup', end);
    box.addEventListener('pointercancel', end);
    box.addEventListener('pointerleave', function (e) { if (!ptrs.size) clearHover(); });
    box.addEventListener('auxclick', function (e) { if (e.button === 1) e.preventDefault(); });
    box.addEventListener('dblclick', function (e) { e.preventDefault(); self.fit(); });
    box.addEventListener('mouseenter', function () { activeView = self; });
  };

  function pinchState(ptrs) {
    var a = Array.from(ptrs.values());
    return { mx: (a[0][0] + a[1][0]) / 2, my: (a[0][1] + a[1][1]) / 2,
             d: Math.hypot(a[0][0] - a[1][0], a[0][1] - a[1][1]) };
  }

  var activeView = null;

  /* ---------- hit testing ---------- */

  // Squared distance from (px, py) to segment (ax, ay)-(bx, by).
  function segDist2(px, py, ax, ay, bx, by) {
    var dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy, t = 0;
    if (l2 > 0) t = Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l2));
    var qx = ax + t * dx - px, qy = ay + t * dy - py;
    return qx * qx + qy * qy;
  }

  // Flatten geometry into arrays once; a few thousand items is fine to scan per move.
  function buildIndex() {
    var segs = [], vias = [], pads = [], wires = [];
    Object.keys(data.nets).forEach(function (name) {
      var g = geom[name] || {};
      (g.tracks || []).forEach(function (t) {
        for (var i = 0; i + 1 < t.pts.length; i++)
          segs.push({ x1: t.pts[i][0], y1: t.pts[i][1], x2: t.pts[i + 1][0], y2: t.pts[i + 1][1],
                      hw: t.w / 2, net: name, layer: t.layer, w: t.w });
      });
      (g.vias || []).forEach(function (v) { vias.push({ x: v.x, y: v.y, r: v.d / 2, net: name }); });
      (g.sch_wires || []).forEach(function (w) { wires.push({ x1: w[0], y1: w[1], x2: w[2], y2: w[3], net: name }); });
      (data.nets[name].pads || []).forEach(function (p) { pads.push({ p: p, net: name }); });
    });
    function parts(key) {
      var list = [];
      for (var ref in data.parts) {
        var b = data.parts[ref][key];
        if (b && b.w > 0 && b.h > 0) list.push({ ref: ref, b: b });
      }
      list.sort(function (a, b) { return a.b.w * a.b.h - b.b.w * b.b.h; });  // smallest wins
      return list;
    }
    index.pcb = { segs: segs, vias: vias, pads: pads, parts: parts('pcb') };
    index.sch = { wires: wires, parts: parts('sch') };
  }

  function layerShown(name) {
    var g = layerGroups[name];
    return !g || g.style.display !== 'none';
  }

  function partAt(list, x, y) {
    for (var i = 0; i < list.length; i++) {
      var b = list[i].b;
      if (x >= b.x && x <= b.x + b.w && y >= b.y && y <= b.y + b.h) return { type: 'part', ref: list[i].ref };
    }
    return null;
  }

  function padAt(list, x, y) {
    for (var i = 0; i < list.length; i++) {
      var p = list[i].p, w = +p.w || 0, hh = +p.h || 0;
      var dx = x - p.x, dy = y - p.y;
      if (Math.abs(dx) > w + hh || Math.abs(dy) > w + hh) continue;
      var a = -(p.rot || 0) * Math.PI / 180, c = Math.cos(a), sn = Math.sin(a);
      var lx = dx * c - dy * sn, ly = dx * sn + dy * c;   // into the pad's own frame
      var inside = (p.shape === 'circle') ? lx * lx + ly * ly <= Math.pow(Math.max(w, hh) / 2, 2)
        : Math.abs(lx) <= w / 2 && Math.abs(ly) <= hh / 2;
      if (inside) return { type: 'pad', ref: p.ref, num: p.num, net: list[i].net };
    }
    return null;
  }

  // What is under the cursor: {type:'net', name, layer?} | {type:'pad', ref, num, net} | {type:'part', ref} | null
  function hitTest(view, clientX, clientY) {
    var ix = index[view.name];
    if (!ix || !view.svg) return null;
    var u = view.toUser(clientX, clientY), x = u[0], y = u[1];
    var tol = TOL_PX[view.name] * view.s, i;
    if (view.name === 'sch') {
      var bw = null, bd = tol * tol;
      for (i = 0; i < ix.wires.length; i++) {
        var w = ix.wires[i], d = segDist2(x, y, w.x1, w.y1, w.x2, w.y2);
        if (d <= bd) { bd = d; bw = w; }
      }
      if (bw) return { type: 'net', name: bw.net };
      return partAt(ix.parts, x, y);
    }
    var cu = layerShown('F.Cu') || layerShown('B.Cu');
    if (cu) {
      for (i = 0; i < ix.vias.length; i++) {
        var v = ix.vias[i];
        if (Math.hypot(x - v.x, y - v.y) <= v.r + tol * 0.5) return { type: 'net', name: v.net, layer: 'via' };
      }
      var pad = padAt(ix.pads, x, y);
      if (pad) return pad;
    }
    var best = null, bs = Infinity;
    for (i = 0; i < ix.segs.length; i++) {
      var sg = ix.segs[i];
      if (!layerShown(sg.layer)) continue;
      var dd = Math.sqrt(segDist2(x, y, sg.x1, sg.y1, sg.x2, sg.y2)) - sg.hw;
      if (dd > tol) continue;
      var sc = dd <= 0 ? (sg.layer === 'F.Cu' ? -2 : -1) : dd;   // on copper: top layer first
      if (sc < bs) { bs = sc; best = sg; }
    }
    if (best) return { type: 'net', name: best.net, layer: best.layer, w: best.w };
    return partAt(ix.parts, x, y);
  }

  /* ---------- hover ---------- */

  function hover(view, e) {
    var hit = hitTest(view, e.clientX, e.clientY);
    if (!hit) { clearHover(); return; }
    tip.textContent = '';
    if (hit.type === 'net') {
      h('span', null, hit.name, tip);
      if (hit.layer) h('span', 'dim', '  ' + hit.layer + (hit.w ? ' ' + fmt(hit.w) + ' mm' : ''), tip);
      setHover({ net: hit.name });
    } else if (hit.type === 'pad') {
      h('span', null, hit.ref + '.' + hit.num, tip);
      h('span', 'dim', '  ' + hit.net, tip);
      setHover({ net: hit.net, ref: hit.ref, view: view.name });
    } else {
      var p = data.parts[hit.ref];
      tip.textContent = hit.ref + (p && p.value ? '  ' + p.value : '');
      setHover({ ref: hit.ref, view: view.name });
    }
    tip.hidden = false;
    var x = e.clientX + 12, y = e.clientY + 14;
    var tw = tip.offsetWidth;
    if (x + tw > innerWidth - 4) x = e.clientX - tw - 8;
    tip.style.left = x + 'px';
    tip.style.top = y + 'px';
  }
  function hideTip() { tip.hidden = true; }
  function clearHover() { hideTip(); setHover(null); }

  // Thin preview: a net in both panes, or a part outline in one pane.
  function setHover(hv) {
    var key = hv ? (hv.net || '') + '|' + (hv.ref || '') + '|' + (hv.view || '') : '';
    if (key === hoverKey) return;
    hoverKey = key;
    for (var k in views) if (views[k].hov) views[k].hov.textContent = '';
    if (!hv) return;
    if (hv.ref && views[hv.view] && data.parts[hv.ref][hv.view]) {
      var b = data.parts[hv.ref][hv.view];
      el('rect', { 'class': 'hov-part', x: b.x, y: b.y, width: b.w, height: b.h,
        'vector-effect': 'non-scaling-stroke' }, views[hv.view].hov);
    }
    if (hv.net) drawNet(hv.net, true);
  }

  function fmt(v) { return (Math.round(v * 100) / 100).toString(); }

  /* ---------- overlay ---------- */

  function boxOf(b) { return [b.x, b.y, b.w, b.h]; }
  function union(boxes) {
    if (!boxes.length) return null;
    var x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    boxes.forEach(function (b) {
      x0 = Math.min(x0, b[0]); y0 = Math.min(y0, b[1]);
      x1 = Math.max(x1, b[0] + b[2]); y1 = Math.max(y1, b[1] + b[3]);
    });
    return [x0, y0, x1 - x0, y1 - y0];
  }

  function drawPart(view, b, weak) {
    el('rect', { 'class': 'part' + (weak ? ' weak' : ''), x: b.x, y: b.y, width: b.w, height: b.h,
      'vector-effect': 'non-scaling-stroke' }, view.sel);
  }

  // data.json pad rot is already in SVG rotate() convention (clockwise degrees).
  function drawPad(view, p, root, thin) {
    var w = +p.w || 0, hh = +p.h || 0, shape = (p.shape || 'rect').toLowerCase();
    var g = el('g', { transform: 'translate(' + p.x + ' ' + p.y + ')' + (p.rot ? ' rotate(' + p.rot + ')' : '') }, root || view.sel);
    var a = { 'class': thin ? 'pad-hov' : 'pad', 'vector-effect': 'non-scaling-stroke' };
    if (shape === 'circle') {
      a.cx = 0; a.cy = 0; a.r = Math.max(w, hh) / 2;
      el('circle', a, g);
      return;
    }
    a.x = -w / 2; a.y = -hh / 2; a.width = w; a.height = hh;
    if (shape === 'oval') a.rx = a.ry = Math.min(w, hh) / 2;
    else if (shape === 'roundrect') a.rx = a.ry = Math.min(w, hh) * 0.25;
    el('rect', a, g);
  }

  function clearOverlay() {
    for (var k in views) {
      if (views[k].sel) views[k].sel.textContent = '';
      if (views[k].dim) views[k].dim.style.display = 'none';
    }
  }

  // Draw a net's copper and wires. thin = hover preview (centrelines only).
  // Returns the boxes drawn per pane, for reveal().
  function drawNet(name, thin) {
    var n = data.nets[name], g = geom[name] || {};
    var out = { pcb: [], sch: [] };
    if (!n) return out;
    var pcb = views.pcb, sch = views.sch;
    if (pcb && pcb.svg) {
      var root = thin ? pcb.hov : pcb.sel;
      if (!thin) {
        (g.zones || []).forEach(function (z) {
          var d = 'M';
          for (var i = 0; i < z.pts.length; i += 2) d += (i ? 'L' : '') + z.pts[i] + ' ' + z.pts[i + 1];
          el('path', { 'class': 'zone', d: d + 'Z', fill: CU[z.layer] || '#888' }, root);
        });
      }
      // one path per layer and width; B.Cu under F.Cu
      var paths = {};
      (g.tracks || []).forEach(function (t) {
        var k = (t.layer === 'F.Cu' ? '1' : '0') + '|' + t.layer + '|' + (thin ? 0 : t.w);
        var d = 'M' + t.pts.map(function (p) { return p[0] + ' ' + p[1]; }).join('L');
        paths[k] = (paths[k] || '') + d;
        t.pts.forEach(function (p) { out.pcb.push([p[0], p[1], 0, 0]); });
      });
      Object.keys(paths).sort().forEach(function (k) {
        var parts = k.split('|');
        if (thin) {
          el('path', { 'class': 'trk-hov', d: paths[k], 'vector-effect': 'non-scaling-stroke' }, root);
          return;
        }
        // true width, plus a 2px floor so thin tracks still read when zoomed out
        el('path', { 'class': 'trk trk-min', d: paths[k], stroke: CU[parts[1]] || '#888',
          'vector-effect': 'non-scaling-stroke' }, root);
        el('path', { 'class': 'trk', d: paths[k], stroke: CU[parts[1]] || '#888', 'stroke-width': parts[2] }, root);
      });
      (g.vias || []).forEach(function (v) {
        if (thin) {
          el('circle', { 'class': 'via-hov', cx: v.x, cy: v.y, r: v.d / 2, 'vector-effect': 'non-scaling-stroke' }, root);
        } else {
          el('circle', { 'class': 'via', cx: v.x, cy: v.y, r: v.d / 2 }, root);
          el('circle', { 'class': 'drill', cx: v.x, cy: v.y, r: (v.dr || v.d / 2) / 2 }, root);
        }
        out.pcb.push([v.x - v.d / 2, v.y - v.d / 2, v.d, v.d]);
      });
      (n.pads || []).forEach(function (p) {
        drawPad(pcb, p, root, thin);
        var r = Math.max(+p.w || 0, +p.h || 0) / 2;
        out.pcb.push([p.x - r, p.y - r, 2 * r, 2 * r]);
      });
    }
    if (sch && sch.svg) {
      var sroot = thin ? sch.hov : sch.sel;
      var d = '';
      (g.sch_wires || []).forEach(function (w) {
        d += 'M' + w[0] + ' ' + w[1] + 'L' + w[2] + ' ' + w[3];
        out.sch.push([Math.min(w[0], w[2]), Math.min(w[1], w[3]), Math.abs(w[2] - w[0]), Math.abs(w[3] - w[1])]);
      });
      if (d) el('path', { 'class': thin ? 'wire-hov' : 'wire', d: d, 'vector-effect': 'non-scaling-stroke' }, sroot);
      var c = sch.content;
      var r = Math.max(c[2], c[3]) * (thin ? 0.0015 : 0.0025);
      (n.sch || []).forEach(function (pt) {
        el('circle', { 'class': thin ? 'dot-hov' : 'dot', cx: pt.x, cy: pt.y, r: r, 'vector-effect': 'non-scaling-stroke' }, sroot);
        out.sch.push([pt.x - r, pt.y - r, 2 * r, 2 * r]);
      });
    }
    return out;
  }

  /* ---------- selection ---------- */

  function select(s, fromView, opts) {
    opts = opts || {};
    if (s && s.type === 'part' && !data.parts[s.ref]) s = null;
    if (s && s.type === 'net' && !data.nets[s.name]) s = null;
    selection = s;
    clearHover();
    clearOverlay();
    if (!s) {
      statusEl.innerHTML = statusIdle;
      setHash('');
      return;
    }
    if (s.type === 'part') showPart(s.ref, fromView);
    else showNet(s.name, fromView);
    setHash(s.type === 'part' ? s.ref : 'net=' + encodeURIComponent(s.name));
  }

  function showPart(ref, fromView) {
    var p = data.parts[ref];
    ['sch', 'pcb'].forEach(function (k) {
      var v = views[k];
      if (!v || !v.svg || !p[k]) return;
      drawPart(v, p[k]);
      if (k !== fromView) v.reveal(boxOf(p[k]));
    });
    statusEl.textContent = '';
    field('', ref, true);
    field('Value', p.value);
    field('Footprint', p.footprint);
    field('LCSC', p.lcsc);
    if (p.pcb && p.pcb.side) field('Side', p.pcb.side === 'B' ? 'bottom' : 'top');
    if (p.description) field('', p.description);
    if (!p.sch) field('', 'not in schematic view', false, true);
    if (!p.pcb) field('', 'not on board', false, true);
    var pins = (p.pins || []).slice().sort(pinOrder);
    if (pins.length) {
      var list = h('div', 'list', null, statusEl);
      pins.forEach(function (pin) {
        var label = pin.num + (pin.name && pin.name !== '~' && pin.name !== pin.num ? ' ' + pin.name : '');
        if (pin.net && !/^unconnected-/.test(pin.net)) {
          var b = h('button', 'lnk', label + ' \u2192 ' + pin.net, list);
          b.type = 'button';
          b.title = 'Select net ' + pin.net;
          b.addEventListener('click', function () { setHover(null); select({ type: 'net', name: pin.net }, null); });
          b.addEventListener('mouseenter', function () { setHover({ net: pin.net }); });
          b.addEventListener('mouseleave', function () { setHover(null); });
        } else {
          h('span', 'nc', label + ' \u2192 unconnected', list);
        }
      });
    }
  }

  function showNet(name, fromView) {
    var n = data.nets[name];
    var refs = {};
    (n.nodes || []).forEach(function (node) { refs[nodeRef(node)] = 1; });
    (n.pads || []).forEach(function (p) { refs[p.ref] = 1; });

    // touching parts first (under the copper), then the net itself
    ['sch', 'pcb'].forEach(function (k) {
      var v = views[k];
      if (!v || !v.svg) return;
      Object.keys(refs).forEach(function (ref) {
        var p = data.parts[ref];
        if (p && p[k]) drawPart(v, p[k], true);
      });
    });
    if (views.pcb && views.pcb.dim) views.pcb.dim.style.display = '';
    var boxes = drawNet(name, false);
    ['sch', 'pcb'].forEach(function (k) {
      var v = views[k], ub = union(boxes[k]);
      if (v && v.svg && ub && fromView !== k) v.reveal(ub);
    });

    statusEl.textContent = '';
    field('Net', name, true);
    var nodes = (n.nodes || []).slice().sort(nodeOrder);
    field('', nodes.length + (nodes.length === 1 ? ' node' : ' nodes'), false, true);
    if (n.len) field('', fmt(n.len) + ' mm track', false, true);
    if (n.nvias) field('', n.nvias + (n.nvias === 1 ? ' via' : ' vias'), false, true);
    if (n.layers && n.layers.length) field('', n.layers.join(', '), false, true);
    if (!(geom[name] && geom[name].sch_wires && geom[name].sch_wires.length) && !n.len) field('', 'no wires or tracks', false, true);
    var list = h('div', 'list', null, statusEl);
    nodes.forEach(function (node) {
      var ref = nodeRef(node);
      var pin = node.slice(ref.length + 1);
      var part = data.parts[ref];
      var pinName = '';
      if (part) (part.pins || []).forEach(function (pp) { if (String(pp.num) === pin && pp.name && pp.name !== '~' && pp.name !== pp.num) pinName = pp.name; });
      var b = h('button', 'lnk', node + (pinName ? ' ' + pinName : ''), list);
      b.type = 'button';
      b.title = part ? ref + ' ' + (part.value || '') : ref;
      b.addEventListener('click', function () { select({ type: 'part', ref: ref }, null); });
    });
  }

  function field(label, value, bold, dim) {
    if (value == null || value === '') return;
    var s = h('span', 'f' + (dim ? ' dim' : ''), null, statusEl);
    if (label) h('span', 'dim', label + ' ', s);
    h(bold ? 'b' : 'span', null, String(value), s);
  }


  // "U1.12" -> "U1"; refs never contain dots but pin numbers can.
  function nodeRef(node) {
    var i = node.indexOf('.');
    return i < 0 ? node : node.slice(0, i);
  }
  function natCmp(a, b) { return String(a).localeCompare(String(b), undefined, { numeric: true }); }
  function pinOrder(a, b) { return natCmp(a.num, b.num); }
  function nodeOrder(a, b) { return natCmp(a, b); }

  /* ---------- hash ---------- */

  var hashLock = false;
  function setHash(hs) {
    var want = hs ? '#' + hs : '';
    if (location.hash === want || (!want && !location.hash)) return;
    hashLock = true;
    history.replaceState(null, '', location.pathname + location.search + want);
    hashLock = false;
  }
  function fromHash() {
    var hs = decodeURIComponent(location.hash.slice(1));
    if (!hs) { select(null); return; }
    if (hs.indexOf('net=') === 0) select({ type: 'net', name: hs.slice(4) }, null);
    else select({ type: 'part', ref: hs }, null);
  }
  window.addEventListener('hashchange', function () { if (!hashLock && data) fromHash(); });

  /* ---------- search ---------- */

  var search = document.getElementById('search');
  var results = document.getElementById('results');
  var matches = [], cursor = 0;

  function runSearch() {
    var q = search.value.trim().toLowerCase();
    matches = [];
    if (!q || !data) { results.hidden = true; return; }
    var scored = [];
    for (var ref in data.parts) {
      var p = data.parts[ref], r = ref.toLowerCase(), v = String(p.value || '').toLowerCase();
      var sc = r === q ? 0 : r.indexOf(q) === 0 ? 1 : v === q ? 3 : v.indexOf(q) >= 0 ? 4 : r.indexOf(q) >= 0 ? 5 : -1;
      if (sc >= 0) scored.push([sc, { type: 'part', ref: ref }, 'part', ref, p.value || '']);
    }
    for (var name in data.nets) {
      var nl = name.toLowerCase();
      var sn = nl === q ? 0 : nl.indexOf(q) === 0 ? 2 : nl.indexOf(q) >= 0 ? 6 : -1;
      if (sn >= 0) scored.push([sn, { type: 'net', name: name }, 'net', name, (data.nets[name].nodes || []).length + ' nodes']);
    }
    scored.sort(function (a, b) { return a[0] - b[0] || natCmp(a[3], b[3]); });
    matches = scored.slice(0, 50);
    cursor = 0;
    results.textContent = '';
    if (!matches.length) {
      var li = h('li', null, null, results);
      h('span', 'v', 'No matches', li);
      results.hidden = false;
      return;
    }
    matches.forEach(function (m, i) {
      var li = h('li', i === 0 ? 'on' : '', null, results);
      li.setAttribute('role', 'option');
      h('span', 'k', m[2], li);
      h('span', null, m[3], li);
      h('span', 'v', m[4], li);
      li.addEventListener('mousedown', function (e) { e.preventDefault(); pick(i); });
    });
    results.hidden = false;
  }
  function moveCursor(d) {
    if (!matches.length) return;
    cursor = (cursor + d + matches.length) % matches.length;
    Array.prototype.forEach.call(results.children, function (li, i) { li.classList.toggle('on', i === cursor); });
    var on = results.children[cursor];
    if (on) on.scrollIntoView({ block: 'nearest' });
  }
  function pick(i) {
    var m = matches[i];
    if (!m) return;
    results.hidden = true;
    search.value = m[3];
    search.blur();
    select(m[1], null);
  }
  search.addEventListener('input', runSearch);
  search.addEventListener('focus', function () { if (search.value) runSearch(); });
  search.addEventListener('blur', function () { results.hidden = true; });
  search.addEventListener('keydown', function (e) {
    if (e.key === 'ArrowDown') { e.preventDefault(); moveCursor(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); moveCursor(-1); }
    else if (e.key === 'Enter') { e.preventDefault(); pick(cursor); }
    else if (e.key === 'Escape') {
      e.preventDefault();
      if (!results.hidden) results.hidden = true;
      else { search.value = ''; search.blur(); select(null); }
    }
  });

  /* ---------- keys, fit, layers ---------- */

  document.addEventListener('keydown', function (e) {
    if (e.target === search || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'Escape') { select(null); search.value = ''; }
    else if (e.key === 'f' || e.key === 'F') {
      if (activeView && activeView.box.matches(':hover')) activeView.fit();
      else fitAll();
    } else if (e.key === '/') { e.preventDefault(); search.focus(); search.select(); }
  });
  document.getElementById('fit').addEventListener('click', fitAll);
  function fitAll() { for (var k in views) views[k].fit(); }

  var layerGroups = {};
  function buildLayers(layers) {
    var wrap = document.getElementById('layers');
    wrap.textContent = '';
    var svg = views.pcb && views.pcb.svg;
    (layers || []).forEach(function (name) {
      var g = svg && svg.querySelector('[id="layer-' + cssEsc(name) + '"]');
      if (g) layerGroups[name] = g;
      var lab = h('label', null, null, wrap);
      var cb = h('input', null, null, lab);
      cb.type = 'checkbox';
      cb.checked = !g || g.style.display !== 'none';
      cb.disabled = !g;
      h('span', null, name, lab);
      cb.addEventListener('change', function () { if (g) g.style.display = cb.checked ? '' : 'none'; });
    });
  }
  function cssEsc(s) { return String(s).replace(/["\\]/g, '\\$&'); }

  /* ---------- load ---------- */

  function get(url, type) {
    return fetch(BASE + url, { cache: 'no-cache' }).then(function (r) {
      if (!r.ok) throw new Error(url + ': HTTP ' + r.status);
      return type === 'json' ? r.json() : r.text();
    });
  }

  function fail(box, msg) {
    box.textContent = '';
    h('div', 'msg', msg, box);
  }

  Promise.all([
    get('data.json', 'json').catch(function (e) { return e; }),
    get('schematic.svg').catch(function (e) { return e; }),
    get('board.svg').catch(function (e) { return e; }),
    get('nets-geom.json', 'json').catch(function (e) { return e; })
  ]).then(function (res) {
    var schBox = document.getElementById('view-sch'), pcbBox = document.getElementById('view-pcb');
    if (res[0] instanceof Error) {
      fail(schBox, 'Could not load data.json'); fail(pcbBox, 'Could not load data.json');
      console.error(res[0]);
      return;
    }
    data = res[0];
    data.parts = data.parts || {};
    data.nets = data.nets || {};
    if (res[3] instanceof Error) console.warn('nets-geom.json not loaded, no tracks or wires', res[3]);
    else geom = res[3] || {};
    buildIndex();

    [['sch', schBox, res[1], 'schematic.svg'], ['pcb', pcbBox, res[2], 'board.svg']].forEach(function (it) {
      var key = it[0], box = it[1], text = it[2];
      var v = new Viewer(key, box);
      views[key] = v;
      if (text instanceof Error) { fail(box, 'Could not load ' + it[3]); console.error(text); return; }
      try {
        v.mount(text, data[key] && data[key].viewBox);
      } catch (err) {
        fail(box, 'Could not read ' + it[3]); console.error(err);
        v.svg = null;
      }
    });
    buildLayers(data.pcb && data.pcb.layers);
    if (location.hash) fromHash();
  });
})();
