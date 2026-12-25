'use strict';
/* Instruments: moving tape (with trend vector), LED segment meters with peak hold, stacked telemetry strips,
   a race-style timing tower for "who is using it", the RAM memory map, sparklines and band scales.
   Everything animates through the single loop in core.js and stops drawing once settled. */

// ================================================================== LED segment meter (DOM)
/* <div class="seg"><i class="f"></i><i class="p"></i></div>. frac 0..1. Segments light one after the other; the
   peak holds for 2 s, then falls. Panels that re-render as HTML pass a key so the meter keeps its place. */
function segHtml(cls = '', a = 80, r = 92, n = 30) {
  return `<div class="seg ${cls}" style="--a:${a}%;--r:${r}%;--n:${n}"><i class="f"></i><i class="p"></i></div>`;
}
const SEGMEM = {};
function segSet(el, frac, key) {
  if (!el) return;
  const h = key ? (SEGMEM[key] || (SEGMEM[key] = {})) : el;
  if (h.seg !== el) {
    h.seg = el; h.f = el.firstElementChild; h.p = el.lastElementChild; h.lit = -1;
    const v = k => parseFloat(el.style.getPropertyValue(k)); h.n = v('--n') || 30; h.a = v('--a') / 100 || 0.8; h.r = v('--r') / 100 || 0.92;
    if (h._ez) h._ez.apply(h._ez.cur);
  }
  const f = frac == null || isNaN(frac) ? 0 : clamp(frac, 0, 1), now = performance.now(), to = Math.ceil(f * h.n - 0.001) / h.n;
  if (h.pk == null || to >= h.pk) { h.pk = to; h.pkt = now; }
  else if (now - h.pkt > 2000) h.pk = Math.max(to, h.pk - 1 / h.n);      // the peak falls one segment per update
  h.to = to;
  ease(h, f, v => {
    const lit = Math.ceil(v * h.n - 0.001) / h.n; if (lit === h.lit) return;   // snap to whole segments
    h.lit = lit; h.f.style.clipPath = `inset(0 ${(100 - lit * 100).toFixed(2)}% 0 0)`;
  }, 8);
  h.p.style.opacity = h.pk > to + 0.001 ? 1 : 0;
  h.p.style.left = `calc(${(h.pk * 100).toFixed(2)}% - 4px)`;
  h.p.style.background = h.pk > h.r ? COL.red : h.pk > h.a ? COL.amb : COL.ink3;
}

// ================================================================== band scale (DOM): zones + pointer
/* With a key the pointer glides (call glide(box) after setting the HTML). */
function bandHtml(lo, hi, zones, v, key) {
  const P = x => clamp((x - lo) / (hi - lo) * 100, 0, 100);
  return `<div class="band">${zones.map(z => `<i class="bz" style="left:${P(z[0])}%;width:${P(z[1]) - P(z[0])}%;background:${z[2]}"></i>`).join('')}
    ${v != null ? `<i class="bp" ${key ? `data-g="${key}" data-css="left" data-to="${(P(v) / 100).toFixed(4)}"` : ''} style="left:${P(v)}%"></i>` : ''}</div>`;
}

// ================================================================== moving tape (canvas)
class Tape {
  /* opts: span (units visible), minor, major, min, max, fmt(v) for labels, read(v) for the box, bands: () => [[from, to, color]],
     bugs: () => [{v, color, label}], caution: v => '' | 'amb' | 'red' */
  constructor(canvas, opts) { this.c = canvas; this.o = opts; this.cur = null; this.target = null; this.hist = []; this.dirty = 2; this.trend = 0; this.tv = 0; }
  set(v) {
    const now = performance.now();
    if (v == null || isNaN(v)) { if (this.target !== null) { this.target = null; this.dirty = 2; } return; }
    this.hist.push([now, v]); while (this.hist.length > 12) this.hist.shift();
    const h = this.hist, old = h.find(x => now - x[0] <= 6000) || h[0];
    const ds = (now - old[0]) / 1000;
    this.trend = ds > 0.8 ? (v - old[1]) / ds * 6 : 0;     // where the value will be in 6 s at this rate
    if (this.cur == null) this.cur = v;
    if (v !== this.target) { this.target = v; this.dirty = 2; }
  }
  draw(dt) {
    const eps = (this.o.minor || 1) * 0.004;
    const settled = (this.cur == null || this.target == null || Math.abs(this.cur - this.target) < eps) && Math.abs(this.trend - this.tv) < eps * 10;
    if (settled && this.dirty <= 0 && !this.c._resized) return 0;
    this.dirty--; this.c._resized = false;
    if (this.target != null) this.cur = settled || CALM ? this.target : lerp(this.cur, this.target, approach(dt, 5));
    this.tv = settled || CALM ? this.trend : lerp(this.tv, this.trend, approach(dt, 4));
    const [ctx, W, Hh] = sizeCanvas(this.c), o = this.o;
    ctx.clearRect(0, 0, W, Hh);
    ctx.fillStyle = COL.well; ctx.fillRect(0, 0, W, Hh);
    ctx.strokeStyle = COL.hair2; ctx.lineWidth = 1; ctx.strokeRect(0.5, 0.5, W - 1, Hh - 1);
    const live = this.target != null, cur = live ? this.cur : (o.idle ?? o.min ?? 0);
    const ppu = Hh / o.span, cy = Hh / 2, Y = v => cy - (v - cur) * ppu;
    const vmin = cur - o.span / 2 - o.major, vmax = cur + o.span / 2 + o.major;
    // zone strip on the scale edge
    for (const [a, b, col] of (live && o.bands ? o.bands() : [])) {
      const y1 = clamp(Y(Math.min(b, vmax)), 0, Hh), y0 = clamp(Y(Math.max(a, vmin)), 0, Hh);
      if (y0 - y1 > 0) { ctx.fillStyle = col; ctx.fillRect(W - 4, y1, 3, y0 - y1); }
    }
    // limits / targets: parked at the edge while off the scale; a scale number under a label gives way
    const bugs = (live && o.bugs ? o.bugs() : []).filter(b => b.v != null).map(b => ({ ...b, y: clamp(Y(b.v), 11, Hh - 11) }));
    // ticks + labels (not rounded to whole pixels: rounding made the scale stutter while it moved)
    ctx.font = FONT(500, 12); ctx.textBaseline = 'middle';
    const start = Math.ceil(vmin / o.minor) * o.minor;
    for (let v = start; v <= vmax; v += o.minor) {
      if ((o.min != null && v < o.min) || (o.max != null && v > o.max)) continue;
      const y = Y(v), major = Math.abs(v / o.major - Math.round(v / o.major)) < 1e-6;
      ctx.strokeStyle = major ? COL.ink3 : COL.hair3; ctx.beginPath(); ctx.moveTo(W - 6 - (major ? 8 : 4), y); ctx.lineTo(W - 6, y); ctx.stroke();
      if (major && !bugs.some(b => b.label && Math.abs(b.y - y) < 14)) { ctx.fillStyle = live ? COL.ink2 : COL.ink4; tnum(ctx, o.fmt ? o.fmt(v) : String(v), W - 18, y, 'right'); }
    }
    // trend vector
    if (live && Math.abs(this.tv) * ppu > 3 && !LOWFX) {
      const y2 = clamp(cy - this.tv * ppu, 4, Hh - 4);
      ctx.strokeStyle = COL.grn; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(W - 13, cy); ctx.lineTo(W - 13, y2); ctx.stroke();
      ctx.beginPath(); ctx.moveTo(W - 17, y2); ctx.lineTo(W - 9, y2); ctx.stroke(); ctx.lineWidth = 1;
    }
    // fades
    const gTop = ctx.createLinearGradient(0, 0, 0, 30); gTop.addColorStop(0, COL.well); gTop.addColorStop(1, 'rgba(12,12,14,0)');
    ctx.fillStyle = gTop; ctx.fillRect(1, 1, W - 2, 30);
    const gBot = ctx.createLinearGradient(0, Hh - 30, 0, Hh); gBot.addColorStop(0, 'rgba(12,12,14,0)'); gBot.addColorStop(1, COL.well);
    ctx.fillStyle = gBot; ctx.fillRect(1, Hh - 30, W - 2, 29);
    for (const b of bugs) {
      const y = b.y;
      ctx.fillStyle = b.color || COL.mag;
      ctx.beginPath(); ctx.moveTo(W - 2, y - 6); ctx.lineTo(W - 9, y); ctx.lineTo(W - 2, y + 6); ctx.closePath(); ctx.fill();
      if (b.label && Math.abs(y - cy) > 24) {
        ctx.font = FONT(600, 11, true); const tw = ctx.measureText(b.label).width;
        ctx.fillStyle = COL.well; ctx.fillRect(W - 16 - tw - 4, y - 8, tw + 6, 16);
        ctx.fillStyle = b.color || COL.mag; ctx.textAlign = 'right'; ctx.fillText(b.label, W - 13, y + 0.5); ctx.textAlign = 'left';
      }
    }
    // readout box with a notch pointing at the scale
    const caution = live && o.caution ? o.caution(this.target) : '', bc = caution === 'red' ? COL.red : caution === 'amb' ? COL.amb : COL.ink;
    const bx = 3, bw = W - 22, bh = 32;
    ctx.fillStyle = '#060607'; ctx.strokeStyle = bc; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(bx, cy - bh / 2); ctx.lineTo(bx + bw, cy - bh / 2); ctx.lineTo(bx + bw, cy - 6); ctx.lineTo(bx + bw + 8, cy); ctx.lineTo(bx + bw, cy + 6);
    ctx.lineTo(bx + bw, cy + bh / 2); ctx.lineTo(bx, cy + bh / 2); ctx.closePath(); ctx.fill(); ctx.stroke(); ctx.lineWidth = 1;
    ctx.fillStyle = live ? bc : COL.ink4; ctx.font = FONT(600, 19, true);
    tnum(ctx, live ? (o.read ? o.read(this.target) : Math.round(this.target)) : '--', bx + bw / 2, cy + 1, 'center');
    ctx.textBaseline = 'alphabetic';
    return (!settled && !CALM) || this.dirty > 0 ? 2 : 0;
  }
}

// ================================================================== stacked telemetry strips (canvas)
/* A polyline whose colour follows the value, stroked in runs of one colour. */
function strokeByValue(ctx, data, X, Y, colOf) {
  let col = null, open = false;
  for (let i = 1; i < data.length; i++) {
    const a = data[i - 1], b = data[i];
    if (a == null || b == null) { if (open) { ctx.stroke(); open = false; col = null; } continue; }
    const c = colOf(Math.max(a, b));
    if (c !== col) { if (open) ctx.stroke(); ctx.strokeStyle = col = c; ctx.beginPath(); ctx.moveTo(X(i - 1), Y(a)); open = true; }
    ctx.lineTo(X(i), Y(b));
  }
  if (open) ctx.stroke();
}
/* lanes: [{label, data, max, min, fmt, warn, crit, limit, limitLabel, color, unit}] sharing one time axis. */
function drawLanes(c, lanes, intervalMs) { strip(c, (cv, lag) => paintLanes(cv, lanes, intervalMs, lag)); }
function paintLanes(c, lanes, intervalMs, lag) {
  const [ctx, W, Hh] = sizeCanvas(c);
  ctx.clearRect(0, 0, W, Hh);
  const axis = 18, gap = 8, lh = (Hh - axis - gap * (lanes.length - 1)) / lanes.length, left = 0, right = W - 68;
  lanes.forEach((L, li) => {
    const top = li * (lh + gap), bot = top + lh, min = L.min ?? 0;
    const data = L.data || [];
    let peak = 1, seen = 0; for (const v of data) if (v != null) { seen++; if (v > peak) peak = v; }
    const max = L.max || peak * 1.2;
    const Y = v => bot - 3 - clamp((v - min) / (max - min), 0, 1) * (lh - 22);       // the top 19 px belong to the labels
    ctx.fillStyle = COL.well; ctx.fillRect(left, top, right - left, lh);
    if (L.limit != null && L.limit <= max) {
      const y = Math.round(Y(L.limit)) + 0.5; ctx.setLineDash([4, 4]); ctx.strokeStyle = COL.mag; ctx.globalAlpha = 0.7; ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke(); ctx.setLineDash([]); ctx.globalAlpha = 1;
    }
    if (seen >= 2) {
      const step = (right - left) / (HN - 1), off = right - (data.length - 1 - lag) * step, X = i => off + i * step;
      ctx.save(); ctx.beginPath(); ctx.rect(left, top, right - left, lh); ctx.clip();
      ctx.beginPath(); let st = false, first = 0, lastX = right;
      for (let i = 0; i < data.length; i++) { const v = data[i]; if (v == null) continue; lastX = X(i); if (!st) { ctx.moveTo(lastX, Y(v)); st = true; first = lastX; } else ctx.lineTo(lastX, Y(v)); }
      ctx.lineTo(lastX, bot); ctx.lineTo(first, bot); ctx.closePath();
      const g = ctx.createLinearGradient(0, top, 0, bot); g.addColorStop(0, 'rgba(236,235,230,.13)'); g.addColorStop(1, 'rgba(236,235,230,.01)');
      ctx.fillStyle = g; ctx.fill();
      ctx.lineWidth = 1.6; ctx.lineJoin = 'round';     // ink, amber over warn, red over crit
      strokeByValue(ctx, data, X, Y, v => L.crit != null && v >= L.crit ? COL.red : L.warn != null && v >= L.warn ? COL.amb : (L.color || COL.ink));
      ctx.lineWidth = 1; ctx.restore();
    }
    ctx.strokeStyle = COL.hair2; ctx.strokeRect(left + 0.5, top + 0.5, right - left - 1, lh - 1);
    ctx.font = FONT(600, 11.5); ctx.fillStyle = COL.ink2; ctx.textAlign = 'left'; ctx.fillText(L.label, left + 9, top + 15);
    if (L.limitLabel && L.limit != null && L.limit <= max) { ctx.fillStyle = COL.mag; ctx.font = FONT(600, 11, true); ctx.textAlign = 'right'; ctx.fillText(L.limitLabel, right - 8, top + 15); }
    let last = null; for (let i = data.length - 1; i >= 0 && last == null; i--) last = data[i];
    ctx.textAlign = 'right';
    ctx.fillStyle = last == null ? COL.ink4 : L.crit != null && last >= L.crit ? COL.red : L.warn != null && last >= L.warn ? COL.amb : COL.ink;
    ctx.font = FONT(500, 19); tnum(ctx, last == null ? '--' : (L.fmt ? L.fmt(last) : Math.round(last)), W - 2, top + lh / 2 + 2, 'right');
    ctx.fillStyle = COL.ink3; ctx.font = FONT(500, 11); ctx.fillText(L.unit || '', W - 2, top + lh / 2 + 17);
    ctx.textAlign = 'left';
  });
  const secs = (HN - 1) * (intervalMs || 500) / 1000;
  ctx.fillStyle = COL.ink4; ctx.font = FONT(500, 11);
  for (let k = 0; k <= 4; k++) { const x = left + (right - left) * k / 4; ctx.textAlign = k === 0 ? 'left' : k === 4 ? 'right' : 'center'; ctx.fillText(k === 4 ? 'now' : '−' + Math.round(secs * (1 - k / 4)) + ' s', x, Hh - 3); }
  ctx.textAlign = 'left';
}

// ================================================================== simple multi-series chart (net ping) + sparkline
function paintChart(c, series, limits, lag) {
  const [ctx, w, h] = sizeCanvas(c);
  ctx.clearRect(0, 0, w, h);
  const top = 28, bottom = h - 8, left = 0, right = w;
  ctx.fillStyle = COL.well; ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = 'rgba(255,255,255,.05)'; ctx.lineWidth = 1;
  for (let i = 0; i <= 3; i++) { const y = Math.round(top + (bottom - top) * i / 3) + 0.5; ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke(); }
  const max0 = series[0] && series[0].max;
  for (const L of limits || []) {
    if (!max0 || L.v > max0) continue;
    const y = Math.round(bottom - L.v / max0 * (bottom - top)) + 0.5;
    ctx.setLineDash([4, 4]); ctx.strokeStyle = COL.mag; ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke(); ctx.setLineDash([]);
    ctx.fillStyle = COL.mag; ctx.font = FONT(600, 11, true); ctx.fillText(L.label, left + 8, y - 5);
  }
  let lx = right - 10;
  series.forEach(s => {
    const d = s.data; if (d.length < 2) return;
    const max = s.max || Math.max(1, ...d.filter(v => v != null)) * 1.2;
    const step = (right - left) / ((s.n || HN) - 1), off = right - (d.length - 1 - lag) * step;
    const Y = v => bottom - clamp(v / max, 0, 1) * (bottom - top);
    ctx.beginPath(); let st = false;
    d.forEach((v, i) => { if (v == null) { st = false; return; } const x = off + i * step; st ? ctx.lineTo(x, Y(v)) : (ctx.moveTo(x, Y(v)), st = true); });
    ctx.strokeStyle = s.color; ctx.lineWidth = 1.7; ctx.lineJoin = 'round'; ctx.stroke();
    d.forEach((v, i) => { if (v == null) { ctx.fillStyle = COL.red; ctx.fillRect(off + i * step - 1, bottom - 6, 2, 6); } });
    const last = [...d].reverse().find(v => v != null);
    if (last != null) { ctx.fillStyle = s.color; ctx.font = FONT(600, 12); ctx.textAlign = 'right'; const t = `${s.label} ${s.fmt ? s.fmt(last) : n0(last)}`; ctx.fillText(t, lx, 18); lx -= ctx.measureText(t).width + 16; ctx.textAlign = 'left'; }
  });
}
function drawSpark(c, series, max) { if (c) strip(c, (cv, lag, dt) => paintSpark(cv, series, max, lag, dt)); }
function paintSpark(c, series, max, lag, dt) {
  const [ctx, w, h] = sizeCanvas(c);
  ctx.clearRect(0, 0, w, h);
  let peak = 1e-6; if (!max) for (const s of series) for (const v of s.data) if (v != null && v > peak) peak = v;
  const goal = max || peak * 1.15; c._m = c._m == null || CALM ? goal : lerp(c._m, goal, approach(dt || 0.03, 6));   // the scale breathes instead of jumping
  ctx.strokeStyle = COL.hair2; ctx.beginPath(); ctx.moveTo(0, h - 0.5); ctx.lineTo(w, h - 0.5); ctx.stroke();
  for (const s of series) {
    const d = s.data; if (d.length < 2) continue;
    const step = w / (HN - 1), off = w - (d.length - 1 - lag) * step;
    ctx.beginPath(); let st = false, first = 0, x = 0;
    for (let i = 0; i < d.length; i++) { const v = d[i]; if (v == null) continue; x = off + i * step; const y = h - 2 - Math.min(1, v / c._m) * (h - 4); st ? ctx.lineTo(x, y) : (ctx.moveTo(x, y), st = true, first = x); }
    ctx.strokeStyle = s.color; ctx.lineWidth = 1.4; ctx.lineJoin = 'round'; ctx.stroke();
    if (s.fill !== false) { ctx.lineTo(x, h); ctx.lineTo(first, h); ctx.closePath(); const gr = ctx.createLinearGradient(0, 0, 0, h); gr.addColorStop(0, s.color + '33'); gr.addColorStop(1, s.color + '00'); ctx.fillStyle = gr; ctx.fill(); }
  }
}

// ================================================================== timing tower ("who is using it")
/* The places 1, 2, 3 stand still; the apps move between them. Rows are opaque and a climbing row passes in front,
   so two names are never readable on top of each other. New apps fade in at their place, gone ones fade out. */
class Tower {
  constructor(el, fmt, tab, n = 10) {
    this.fmt = fmt; this.n = n; this.rows = new Map(); this.rh = 32; this.moving = false; el.style.height = n * this.rh + 'px';
    el.innerHTML = `<div class="tw-slots">${Array.from({ length: n }, (_, i) => `<span style="top:${i * this.rh}px">${i + 1}</span>`).join('')}</div><div class="tw-rows"></div><div class="tw-empty">Waiting for process data…</div>`;
    this.slots = [...el.firstElementChild.children]; this.el = el.children[1]; this.none = el.children[2]; anim(tab, this);
  }
  update(list) {
    const top = list.slice(0, this.n), max = Math.max(1e-9, ...top.map(x => x.value)), seen = new Set();
    this.none.hidden = !!(top.length || this.rows.size);
    this.slots.forEach((s, i) => s.classList.toggle('on', i < top.length));
    top.forEach((x, i) => {
      seen.add(x.key);
      let r = this.rows.get(x.key);
      if (!r) {
        const el = document.createElement('div'); el.className = 'tw-row';
        el.innerHTML = '<div class="tw-nm"><b></b><div class="tw-bar"><i></i></div></div><div class="tw-v"></div>';
        this.el.appendChild(el);
        r = { el, y: i * this.rh, o: 0, nm: el.firstElementChild.firstElementChild, bar: el.querySelector('i'), v: el.lastElementChild, idx: i };
        el.style.opacity = 0; el.style.transform = `translateY(${r.y}px)`;
        this.rows.set(x.key, r);
      }
      r.el.style.zIndex = i < r.idx ? 3 : r.dead ? 1 : 2;
      r.idx = i; r.ty = i * this.rh; r.dead = false;
      const name = x.label.replace(/\.exe$/i, ''); if (r.name !== name) { r.nm.textContent = r.name = name; r.el.title = x.label + (x.sub ? ' · ' + x.sub : ''); }
      const v = this.fmt(x.value); if (r.txt !== v) r.v.textContent = r.txt = v;
      ease(r, x.value / max, f => { r.bar.style.transform = `scaleX(${f.toFixed(4)})`; });
    });
    for (const [k, r] of this.rows) if (!seen.has(k)) { r.dead = true; r.el.style.zIndex = 1; }
    this.moving = true;
  }
  draw(dt) {
    if (!this.moving) return 0;
    let active = false;
    for (const [k, r] of this.rows) {
      const to = r.dead ? 0 : 1, o = CALM || Math.abs(to - r.o) < 0.02 ? to : lerp(r.o, to, approach(dt, 12));
      if (o !== r.o) { r.o = o; r.el.style.opacity = o.toFixed(3); }
      if (!r.dead) {
        const y = CALM || Math.abs(r.ty - r.y) < 0.2 ? r.ty : lerp(r.y, r.ty, approach(dt, 10));
        if (y !== r.y) { r.y = y; r.el.style.transform = `translateY(${y.toFixed(2)}px)`; }
      }
      if (r.dead && o === 0) { r.el.remove(); this.rows.delete(k); } else if (o !== to || (!r.dead && r.y !== r.ty)) active = true;
    }
    this.moving = active;
    return active ? 2 : 0;
  }
}

// ================================================================== memory map (defrag style)
class MemMap {
  constructor(canvas, tab) { this.c = canvas; this.cells = []; this.dirty = 2; this.cols = 32; anim(tab, this); }
  update(m) {
    const MB64 = 64 * 1048576, total = m.total || 1, n = Math.max(1, Math.ceil(total / MB64));
    const parts = [['use', m.in_use], ['mod', m.modified], ['sby', m.standby_all], ['free', m.free]];
    const target = []; let acc = 0;
    for (const [k, v] of parts) { const c = Math.round(((v || 0) + acc) / MB64) - Math.round(acc / MB64); for (let i = 0; i < c; i++) target.push(k); acc += v || 0; }
    while (target.length < n) target.push('free'); target.length = n;
    if (this.cells.length !== n) {
      this.cells = target.map(k => ({ cat: k, old: k, next: k, delay: 0, mix: 1, flash: 0 }));
      const gapOf = c => (c - n % c) % c; this.cols = 32;      // as many columns as leave the last row full
      for (let c = 25; c <= 40; c++) if (gapOf(c) < gapOf(this.cols)) this.cols = c;
    }
    const wave = target.reduce((a, k, i) => a + (this.cells[i].next !== k ? 1 : 0), 0) > 8;
    target.forEach((k, i) => {
      const cell = this.cells[i];
      if (cell.next !== k) { cell.next = k; const col = i % this.cols, row = Math.floor(i / this.cols); cell.wave = wave; cell.delay = wave && !LOWFX ? (col + row * 2) * 0.014 : 0; }
    });
    this.dirty = Math.max(this.dirty, 1);
  }
  draw(dt) {
    let active = false;
    for (const c of this.cells) {
      if (c.cat !== c.next) { c.delay -= CALM ? 99 : dt; if (c.delay <= 0) { c.old = c.cat; c.cat = c.next; c.mix = CALM ? 1 : 0; c.flash = CALM || !c.wave ? 0 : 1; } active = true; }
      if (c.mix < 1) { c.mix = CALM ? 1 : Math.min(1, c.mix + dt * 4); active = true; }
      if (c.flash > 0) { c.flash = CALM ? 0 : Math.max(0, c.flash - dt * 2.2); active = true; }
    }
    if (!active && this.dirty <= 0 && !this.c._resized) return 0;
    this.dirty--; this.c._resized = false;
    const [ctx, W, Hh] = sizeCanvas(this.c), cols = this.cols, rows = Math.ceil(this.cells.length / cols) || 1;
    ctx.clearRect(0, 0, W, Hh);
    const g = 3, cw = (W - g * (cols - 1)) / cols, ch = (Hh - g * (rows - 1)) / rows;
    const fill = { use: '#d9d7d0', mod: COL.amb, sby: '#4b4a46', free: '#19191c' };
    this.cells.forEach((c, i) => {
      const x = (i % cols) * (cw + g), y = Math.floor(i / cols) * (ch + g);
      ctx.fillStyle = fill[c.mix < 1 ? c.old : c.cat]; ctx.fillRect(x, y, cw, ch);
      if (c.mix < 1) { ctx.globalAlpha = c.mix; ctx.fillStyle = fill[c.cat]; ctx.fillRect(x, y, cw, ch); ctx.globalAlpha = 1; }
      if (c.flash > 0) { ctx.fillStyle = `rgba(94,227,139,${(c.flash * 0.85).toFixed(3)})`; ctx.fillRect(x, y, cw, ch); }
    });
    return active ? 2 : 0;
  }
}

// ================================================================== level cells (processor threads)
/* A cell fills from the bottom with the load. The text on top always stays light on dark, at any load. */
/* The level line leaves out the band [from, to] where the number stands. */
function levelCell(ctx, x, y, w, h, load, col, from, to, half) {
  ctx.fillStyle = '#1b1b1f'; ctx.fillRect(x, y, w, h);
  if (load == null) return;
  const f = clamp(load / 100, 0, 1), fh = h * f, hot = load >= 97 && !col;
  ctx.fillStyle = col ? col + '66' : hot ? 'rgba(255,178,36,.42)' : `rgba(236,235,230,${(0.14 + 0.2 * f).toFixed(3)})`; ctx.fillRect(x, y + h - fh, w, fh);
  if (fh > 1) {
    const ly = y + h - fh, lh = Math.min(fh, 1.6); ctx.fillStyle = col || (hot ? COL.amb : COL.ink);
    if (from != null && ly > from && ly < to) { const side = half == null ? 0 : w / 2 - half; if (side > 2) { ctx.fillRect(x, ly, side, lh); ctx.fillRect(x + w - side, ly, side, lh); } }
    else ctx.fillRect(x, ly, w, lh);
  }
}
