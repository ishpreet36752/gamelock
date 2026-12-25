'use strict';
/* The circuit board: a black PCB drawing of the PC with live data on its copper.
   Static parts (board, chips, silkscreen, dark copper) are drawn once per size into an offscreen canvas;
   each frame only adds lit copper, light pulses, die tiles, LEDs and value tags.
   Honesty rules, as everywhere in Game Lock: measured traces are solid copper, estimated traces are
   stitched (dashed) and unavailable traces stay dark with an "N/C" mark and never carry pulses.
   Die tiles show per-thread LOAD (no per-core temperature exists); RAM and VRAM show totals only. */

// ------------------------------------------------------------------ geometry helpers
function polyLen(pts) { const L = [0]; for (let i = 1; i < pts.length; i++) L.push(L[i - 1] + Math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1])); return L; }
function polyAt(pts, L, s) {
  s = clamp(s, 0, L[L.length - 1]);
  let i = 1; while (i < L.length - 1 && L[i] < s) i++;
  const seg = L[i] - L[i - 1] || 1, t = (s - L[i - 1]) / seg;
  return [lerp(pts[i - 1][0], pts[i][0], t), lerp(pts[i - 1][1], pts[i][1], t), i];
}
function polySub(pts, L, s0, s1) {
  const a = polyAt(pts, L, s0), b = polyAt(pts, L, s1), out = [[a[0], a[1]]];
  for (let i = a[2]; i < b[2]; i++) out.push(pts[i]);
  out.push([b[0], b[1]]);
  return out;
}
/* Offset a polyline sideways (miter joins). Segments are horizontal, vertical or 45 deg, so miters stay short. */
function polyOffset(pts, d) {
  const N = []; for (let i = 1; i < pts.length; i++) { const dx = pts[i][0] - pts[i - 1][0], dy = pts[i][1] - pts[i - 1][1], l = Math.hypot(dx, dy) || 1; N.push([-dy / l, dx / l]); }
  const out = [[pts[0][0] + N[0][0] * d, pts[0][1] + N[0][1] * d]];
  for (let i = 1; i < pts.length - 1; i++) {
    const a = N[i - 1], b = N[i], m = [a[0] + b[0], a[1] + b[1]], ml = Math.hypot(...m) || 1, cos = (a[0] * b[0] + a[1] * b[1]);
    const k = d / Math.max(0.35, Math.sqrt((1 + cos) / 2));
    out.push([pts[i][0] + m[0] / ml * k, pts[i][1] + m[1] / ml * k]);
  }
  const l = N[N.length - 1], p = pts[pts.length - 1]; out.push([p[0] + l[0] * d, p[1] + l[1] * d]);
  return out;
}
function rr(ctx, x, y, w, h, r) { ctx.beginPath(); ctx.roundRect(x, y, w, h, r); }
function distSeg(px, py, a, b) {
  const dx = b[0] - a[0], dy = b[1] - a[1], l2 = dx * dx + dy * dy || 1, t = clamp(((px - a[0]) * dx + (py - a[1]) * dy) / l2, 0, 1);
  return Math.hypot(px - a[0] - t * dx, py - a[1] - t * dy);
}
const MASK = '#0d0e0d', COPPER_DIM = '#2a2117', GOLD = '#b8924f', SILK = 'rgba(232,228,218,.78)', SILK_DIM = 'rgba(232,228,218,.46)';

// ------------------------------------------------------------------ the board renderer
class Board {
  /* layout: {w, h, parts: [...], buses: [...], tagMode}; data(): live values. */
  constructor(canvas, tipId, layout, tab) {
    this.c = canvas; this.L = layout; this.tip = tipId ? $(tipId) : null; this.mouse = null; this.state = {}; this.cache = null; this.hover = null;
    this.buses = layout.buses.map(b => this.prepBus(b));
    canvas.addEventListener('mousemove', e => { const r = canvas.getBoundingClientRect(); this.mouse = [e.clientX - r.left, e.clientY - r.top]; this.mouseMoved = true; kick(); });
    canvas.addEventListener('mouseleave', () => { this.mouse = null; this.mouseMoved = true; if (this.tip) this.tip.hidden = true; kick(); });
    canvas.addEventListener('click', () => { if (this.hoverPart && this.hoverPart.go) showTab(this.hoverPart.go); });
    anim(tab, this);
  }
  prepBus(b) {
    if (b.multi) return Object.assign({}, b, { traces: b.multi.map((pts, i) => ({ id: b.ids[i], pts, L: polyLen(pts) })) });
    const traces = (b.pair ? [[b.ids[0], -b.pair], [b.ids[1], b.pair]] : b.ids.map((id, i) => [id, b.offsets ? b.offsets[i] : 0]))
      .map(([id, off]) => { const pts = off ? polyOffset(b.pts, off) : b.pts; return { id, pts, L: polyLen(pts), rev: false }; });
    return Object.assign({}, b, { traces });
  }
  // map design units -> canvas pixels, keeping the aspect ratio (letterboxed)
  fit(W, Hh) { const s = Math.min(W / this.L.w, Hh / this.L.h); return { s, ox: (W - this.L.w * s) / 2, oy: (Hh - this.L.h * s) / 2 }; }
  drawStatic(W, Hh, dpr) {
    const key = W + 'x' + Hh + 'x' + dpr + (this.L.key ? this.L.key() : '');
    if (this.cache && this.cache.key === key) return this.cache.cv;
    const cv = document.createElement('canvas'); cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr);
    const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
    const f = this.fit(W, Hh); g.translate(f.ox, f.oy); g.scale(f.s, f.s);
    const L = this.L;
    // board
    rr(g, 4, 4, L.w - 8, L.h - 8, 14); g.fillStyle = MASK; g.fill();
    g.strokeStyle = '#1d1f1c'; g.lineWidth = 1.5; g.stroke();
    g.save(); rr(g, 4, 4, L.w - 8, L.h - 8, 14); g.clip();
    g.fillStyle = 'rgba(255,255,255,.018)';
    for (let x = 18; x < L.w; x += 20) for (let y = 18; y < L.h; y += 20) g.fillRect(x, y, 1, 1);   // via field
    g.restore();
    for (const [x, y] of [[20, 20], [L.w - 20, 20], [20, L.h - 20], [L.w - 20, L.h - 20]]) {   // mounting holes
      g.beginPath(); g.arc(x, y, 7, 0, 7); g.fillStyle = '#060606'; g.fill(); g.strokeStyle = GOLD; g.lineWidth = 2.2; g.stroke();
    }
    // dark copper (every trace, also the unavailable ones)
    for (const b of this.buses) if (!b.show || b.show()) for (const t of b.traces) {
      g.beginPath(); t.pts.forEach((p, i) => i ? g.lineTo(p[0], p[1]) : g.moveTo(p[0], p[1]));
      g.strokeStyle = COPPER_DIM; g.lineWidth = b.width || 3; g.lineCap = 'round'; g.lineJoin = 'round';
      if (b.st === 'unavailable') { g.setLineDash([2, 5]); g.strokeStyle = '#2a2a28'; }
      g.stroke(); g.setLineDash([]);
      for (const p of [t.pts[0], t.pts[t.pts.length - 1]]) { g.beginPath(); g.arc(p[0], p[1], (b.width || 3) * 0.9, 0, 7); g.fillStyle = b.st === 'unavailable' ? '#2a2a28' : '#4a3a24'; g.fill(); }
    }
    for (const p of L.parts) if (!p.show || p.show()) this.drawPart(g, p);
    for (const s of L.silk || []) { g.fillStyle = s.dim ? SILK_DIM : SILK; g.font = FONT(600, s.size || 10.5, true); g.textAlign = s.align || 'left'; g.letterSpacing = '.5px'; g.fillText(typeof s.t === 'function' ? s.t() : s.t, s.x, s.y); g.letterSpacing = '0px'; }
    g.textAlign = 'left';
    this.cache = { key, cv };
    return cv;
  }
  drawPart(g, p) {
    const { x, y, w, h } = p;
    g.save();
    if (p.kind === 'cpu' || p.kind === 'gpu') {
      rr(g, x, y, w, h, 6); g.fillStyle = '#121513'; g.fill(); g.strokeStyle = '#262a26'; g.lineWidth = 1; g.stroke();   // substrate
      g.fillStyle = 'rgba(184,146,79,.22)';                                                                            // capacitor pads
      for (let i = 0; i < 10; i++) { g.fillRect(x + 10 + i * (w - 20) / 10, y + h - 9, 5, 3); }
      const d = p.die; rr(g, d.x, d.y, d.w, d.h, 3); g.fillStyle = '#0b0b0c'; g.fill(); g.strokeStyle = '#34342f'; g.stroke();
    } else if (p.kind === 'dimm') {
      rr(g, x, y, w, h, 3); g.fillStyle = '#101211'; g.fill(); g.strokeStyle = '#2a2d29'; g.stroke();
      g.fillStyle = GOLD; for (let i = 0; i < 58; i++) g.fillRect(x + 8 + i * (w - 16) / 58, y + h - 6, 2.6, 5);       // gold fingers
      g.fillStyle = MASK; g.fillRect(x + w * 0.42, y + h - 7, 5, 7);                                                   // key notch
      for (let i = 0; i < 4; i++) { rr(g, x + 14 + i * (w - 28) / 4, y + 6, (w - 28) / 4 - 10, h - 17, 2); g.fillStyle = '#18181b'; g.fill(); g.strokeStyle = '#2b2b30'; g.stroke(); }
    } else if (p.kind === 'm2') {
      rr(g, x, y, w, h, 3); g.fillStyle = '#101211'; g.fill(); g.strokeStyle = '#2a2d29'; g.stroke();
      g.fillStyle = GOLD; for (let i = 0; i < 16; i++) g.fillRect(x + 1, y + 5 + i * (h - 10) / 16, 6, 1.6);           // edge connector
      g.beginPath(); g.arc(x + w - 7, y + h / 2, 4, 0, 7); g.strokeStyle = GOLD; g.lineWidth = 1.6; g.stroke();         // screw notch
      if (p.nand) {
        rr(g, x + 16, y + 10, 28, h - 20, 2); g.fillStyle = '#1a1a1d'; g.fill(); g.strokeStyle = '#303035'; g.lineWidth = 1; g.stroke();   // controller
        rr(g, x + 50, y + 7, 40, h - 14, 2); g.fillStyle = '#16161a'; g.fill(); g.strokeStyle = '#2a2a2f'; g.stroke();                       // NAND
      } else {
        rr(g, x + 16, y + 12, 44, h - 24, 2); g.fillStyle = '#18181b'; g.fill(); g.strokeStyle = '#2c2c31'; g.lineWidth = 1; g.stroke();
        for (const cx of [x + w - 46, x + w - 24]) {
          g.beginPath(); g.arc(cx, y + 16, 5, 0, 7); g.strokeStyle = GOLD; g.lineWidth = 1.6; g.stroke();
          g.beginPath(); g.moveTo(cx, y + 11); g.bezierCurveTo(cx, y - 8, cx + 14, y - 10, cx + 18, y - 22); g.strokeStyle = 'rgba(184,146,79,.35)'; g.lineWidth = 1.2; g.stroke();
        }
      }
    } else if (p.kind === 'chip') {
      rr(g, x, y, w, h, 2); g.fillStyle = '#17171a'; g.fill(); g.strokeStyle = '#2d2d32'; g.lineWidth = 1; g.stroke();
      g.fillStyle = 'rgba(184,146,79,.45)';
      for (let i = 0; i < 6; i++) { g.fillRect(x - 3, y + 4 + i * (h - 8) / 6, 3, 1.5); g.fillRect(x + w, y + 4 + i * (h - 8) / 6, 3, 1.5); }
    }
    if (p.label) { g.fillStyle = SILK; g.font = FONT(600, p.lsize || 11.5, true); g.letterSpacing = '.6px'; g.fillText(typeof p.label === 'function' ? p.label() : p.label, p.lx ?? x, p.ly ?? y - 7); g.letterSpacing = '0px'; }
    g.restore();
  }
  pxRect(p, f) { return [f.ox + p.x * f.s, f.oy + p.y * f.s, p.w * f.s, p.h * f.s]; }
  /* Two layers: the slow layer (board, lit copper, chip text, die tiles, value tags) is re-rendered only when a
     new data frame arrives or the hover changes; every animation frame just blits it and adds pulses and LEDs. */
  draw(dt) {
    if (!S) return false;
    if (this._fn !== frameN) { this._fn = frameN; this.D = this.L.data(); }
    const D = this.D; if (!D) return false;
    const [ctx, W, Hh] = sizeCanvas(this.c), dpr = Math.min(2, window.devicePixelRatio || 1);
    const f = this.fit(W, Hh), hoverId = this.hover && this.hover.id;
    const key = frameN + '|' + W + 'x' + Hh + 'x' + dpr + '|' + hoverId;
    const fresh = this.slowKey !== key;
    if (fresh) { this.drawSlow(W, Hh, dpr, f, D, hoverId); this.slowKey = key; }
    if (!fresh && (!this.busy || CALM) && !this.mouseMoved) return false;    // nothing moving (or calm): skip the frame
    this.mouseMoved = false; dt = fresh && !this.busy ? Math.min(dt, 0.02) : dt;
    ctx.clearRect(0, 0, W, Hh);
    ctx.drawImage(this.slowCv, 0, 0, W, Hh);
    ctx.save(); ctx.translate(f.ox, f.oy); ctx.scale(f.s, f.s);
    let busy = false;
    if (!CALM) for (const b of this.buses) {
      if (b.show && !b.show()) continue;
      const live = D.links[b.key] || {};
      b.traces.forEach((t, ti) => {
        const v = (live.values || [])[ti] ?? 0, st = live.st || b.st || 'measured', id = t.id;
        const S0 = this.state[id] || (this.state[id] = { v: 0, parts: [], acc: 0, n: ti });
        if (st === 'unavailable') { S0.parts.length = 0; S0.v = 0; return; }   // dead copper never carries pulses
        S0.v += (v - S0.v) * approach(dt, 3);
        const col = b.color || COL.cu2, wdt = b.width || 3, lv = Math.log10(1 + Math.max(0, S0.v)), total = t.L[t.L.length - 1];
        const spawn = S0.v > (b.minV ?? 0.005) ? (LOWFX ? 0.4 : 0.9) + (LOWFX ? 1 : 2.6) * lv : 0;
        S0.acc += spawn * dt;
        while (S0.acc >= 1) { S0.acc -= 1; S0.parts.push({ s: 0, back: !!b.bidir && (S0.n++ % 2 === 1) }); }
        if (!S0.parts.length) return;
        busy = true;
        const len = Math.min(34, total * 0.7), speed = (80 + 45 * lv) * (b.bidir ? 0.45 : 1);   // one speed per trace: an even stream, nobody overtakes
        for (const p of S0.parts) p.s += speed * dt;
        S0.parts = S0.parts.filter(p => p.s < total + len);
        if (S0.parts.length > 40) S0.parts.splice(0, S0.parts.length - 40);
        for (const p of S0.parts) {
          // a light with a tail: three stretches, each brighter towards the head; it fades in at the start and out at the end
          const head = p.back ? total - p.s : p.s, dir = p.back ? 1 : -1, fade = clamp(Math.min(p.s / 24, (total - p.s) / 24 + 1), 0, 1);
          ctx.strokeStyle = st === 'estimated' ? COL.amb : '#ffe9c9'; ctx.lineWidth = wdt; ctx.lineCap = 'butt'; ctx.lineJoin = 'round';
          for (let k = 0; k < 3; k++) {
            const s1 = clamp(head + dir * len * k / 3, 0, total), s2 = clamp(head + dir * len * (k + 1) / 3, 0, total); if (Math.abs(s1 - s2) < 0.05) continue;
            const seg = polySub(t.pts, t.L, Math.min(s1, s2), Math.max(s1, s2));
            ctx.globalAlpha = fade * [0.95, 0.45, 0.16][k]; ctx.beginPath(); seg.forEach((q, i) => i ? ctx.lineTo(q[0], q[1]) : ctx.moveTo(q[0], q[1])); ctx.stroke();
          }
          if (p.s <= total) { const hp = polyAt(t.pts, t.L, head); ctx.globalAlpha = fade; ctx.fillStyle = st === 'estimated' ? COL.amb : '#fff6e6'; ctx.beginPath(); ctx.arc(hp[0], hp[1], wdt * 0.6 + 0.4, 0, 7); ctx.fill(); }
        }
        ctx.globalAlpha = 1;
      });
    }
    for (const p of this.L.parts) if (p.fast && (!p.show || p.show()) && p.fast(ctx, D, p, dt)) busy = true;   // die tiles, drive LEDs
    ctx.restore();
    this.busy = busy;
    this.hit(f, D, this.tagRects || []);
    return busy;
  }
  drawSlow(W, Hh, dpr, f, D, hoverId) {
    const cv = this.slowCv || (this.slowCv = document.createElement('canvas'));
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(Hh * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr); }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, Hh);
    ctx.drawImage(this.drawStatic(W, Hh, dpr), 0, 0, W, Hh);
    ctx.save(); ctx.translate(f.ox, f.oy); ctx.scale(f.s, f.s);
    // lit copper: brightness follows the measured value (log scale), unavailable stays dark
    for (const b of this.buses) {
      if (b.show && !b.show()) continue;
      const live = D.links[b.key] || {};
      b.traces.forEach((t, ti) => {
        const v = (live.values || [])[ti] ?? 0, st = live.st || b.st || 'measured', id = t.id;
        const lvl = st === 'unavailable' ? 0 : clamp(Math.log10(1 + Math.max(0, v)) / Math.log10(1 + (b.peak || 1000)), 0, 1);
        const col = b.color || COL.cu2, wdt = b.width || 3;
        if (st === 'unavailable' || (lvl <= 0.003 && id !== hoverId)) return;
        ctx.beginPath(); t.pts.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
        ctx.lineCap = 'round'; ctx.lineJoin = 'round';
        if (st === 'estimated') ctx.setLineDash([6, 5]);
        if (!LOWFX && lvl > 0.05) { ctx.strokeStyle = col; ctx.globalAlpha = 0.10 + 0.18 * lvl; ctx.lineWidth = wdt + 6; ctx.stroke(); }
        ctx.globalAlpha = id === hoverId ? 1 : 0.25 + 0.7 * lvl; ctx.strokeStyle = col; ctx.lineWidth = wdt; ctx.stroke();
        ctx.setLineDash([]); ctx.globalAlpha = 1;
      });
      if ((b.st || live.st) === 'unavailable' && b.nc) {   // N/C mark on dead traces
        const [x, y] = b.nc; ctx.fillStyle = '#0b0b0c'; ctx.strokeStyle = '#3a3a3a'; ctx.lineWidth = 1; rr(ctx, x - 13, y - 7, 26, 14, 2); ctx.fill(); ctx.stroke();
        ctx.fillStyle = COL.ink3; ctx.font = FONT(700, 9, true); ctx.textAlign = 'center'; ctx.fillText('N/C', x, y + 3); ctx.textAlign = 'left';
      }
    }
    for (const p of this.L.parts) if (p.live && (!p.show || p.show())) p.live(ctx, D, p);
    // value tags with the measured / estimated / unavailable badge
    const tagRects = [];
    for (const b of this.buses) {
      const live = D.links[b.key]; if (!live || !b.tag || (b.show && !b.show())) continue;
      const [tx, ty, align] = b.tag;
      const st = live.st || b.st, lines = String(live.text || '').split('\n');
      ctx.font = FONT(600, 12.5, true);
      const tw = Math.max(...lines.map(l => ctx.measureText(l).width), lines.length > 1 ? 52 : 0) + 36, th = 9 + 15 * lines.length, x0 = align === 'r' ? tx - tw : align === 'c' ? tx - tw / 2 : tx;
      ctx.fillStyle = 'rgba(8,8,9,.95)'; ctx.strokeStyle = st === 'unavailable' ? '#333' : 'rgba(232,187,124,.42)'; ctx.lineWidth = 1;
      rr(ctx, x0, ty - th / 2, tw, th, 2); ctx.fill(); ctx.stroke();
      const bc = { measured: COL.ink, estimated: COL.amb, unavailable: COL.ink4 }[st] || COL.ink;
      if (st === 'measured') { ctx.fillStyle = bc; ctx.fillRect(x0 + 6, ty - 6.5, 13, 13); ctx.fillStyle = '#0b0b0c'; }
      else { ctx.strokeStyle = bc; if (st === 'unavailable') ctx.setLineDash([2, 2]); ctx.strokeRect(x0 + 6.5, ty - 6, 12, 12); ctx.setLineDash([]); ctx.fillStyle = bc; }
      ctx.font = FONT(700, 9); ctx.textAlign = 'center'; ctx.fillText(ST[st].toUpperCase(), x0 + 12.5, ty + 3.2); ctx.textAlign = 'left';
      ctx.fillStyle = st === 'unavailable' ? COL.ink3 : COL.ink; ctx.font = FONT(600, 12.5, true);
      lines.forEach((l, k) => tnum(ctx, l, x0 + 26, ty - th / 2 + 16 + k * 15));
      tagRects.push({ b, r: [x0, ty - th / 2, tw, th] });
    }
    ctx.restore();
    this.tagRects = tagRects;
  }
  hit(f, D, tagRects) {
    if (!this.tip) return;
    this.hover = null; this.hoverPart = null;
    if (!this.mouse) { if (this.c.style.cursor) this.c.style.cursor = ''; if (!this.tip.hidden) this.tip.hidden = true; return; }
    const mx = (this.mouse[0] - f.ox) / f.s, my = (this.mouse[1] - f.oy) / f.s;
    let best = null, bd = 9;
    for (const { b, r } of tagRects) if (mx >= r[0] && mx <= r[0] + r[2] && my >= r[1] && my <= r[1] + r[3]) { best = { b, t: b.traces[0], ti: 0 }; bd = 0; }
    if (!best) for (const b of this.buses) if (!b.show || b.show()) b.traces.forEach((t, ti) => {
      for (let i = 1; i < t.pts.length; i++) { const d = distSeg(mx, my, t.pts[i - 1], t.pts[i]); if (d < bd) { bd = d; best = { b, t, ti }; } }
    });
    let html = '';
    if (best) {
      this.hover = best.t;
      const live = D.links[best.b.key] || {}, info = (live.info || [])[best.ti] || live.info0 || {};
      const st = info.st || live.st || best.b.st;
      html = `<b>${esc(info.label || best.b.key)}</b> ${badge(st)}<div class="tv">${esc(st === 'unavailable' ? 'unavailable' : info.value || '')}</div><span>${esc(info.src || '')}</span>
        ${info.op ? `<br>Operation: <b>${esc(info.op)}</b>` : ''}${info.procs && info.procs.length ? `<br>Processes ${badge(info.proc_st)}: ${info.procs.map(p => `<b>${esc(p.name)}</b> ${n1(p.v)}`).join(', ')}` : ''}
        ${info.proc_note ? `<br><span style="color:var(--ink3)">${esc(info.proc_note)}</span>` : ''}`;
    } else {
      for (const p of this.L.parts) if (p.tip && (!p.show || p.show()) && mx >= p.x && mx <= p.x + p.w && my >= p.y - 10 && my <= p.y + p.h) { this.hoverPart = p; break; }
      if (this.hoverPart) html = this.hoverPart.tip(D);
    }
    const cur = this.hoverPart && this.hoverPart.go ? 'pointer' : '';
    if (this.c.style.cursor !== cur) this.c.style.cursor = cur;
    if (!html) { if (!this.tip.hidden) this.tip.hidden = true; return; }
    if (this.tip._h !== html) { this.tip.innerHTML = html; this.tip._h = html; }
    this.tip.hidden = false;
    const wrap = this.c.getBoundingClientRect();
    this.tip.style.left = Math.min(this.mouse[0] + 16, wrap.width - 370) + 'px';
    this.tip.style.top = Math.max(4, Math.min(this.mouse[1] + 16, wrap.height - this.tip.offsetHeight - 6)) + 'px';
  }
}

// ------------------------------------------------------------------ shared live data for the boards
function linkById(id) { return ((S.flow || {}).links || []).find(l => l.id === id) || null; }
function linkInfo(L, value, label) {
  if (!L) return { st: 'unavailable', label: label || '', value: 'unavailable' };
  return { st: L.st, label: label || L.label, value: L.st === 'unavailable' ? 'unavailable' : (L.fmt || rate)(value ?? L.mbps), src: L.src, op: L.op, procs: L.procs, proc_st: L.proc_st, proc_note: L.proc_note };
}
const shortGpu = n => (n || 'GPU').replace(/\((R|TM)\)/gi, '').replace(/NVIDIA (GeForce )?|AMD (Radeon (?=RX|Pro))?|Intel |Laptop GPU/g, '').replace(/\s+/g, ' ').trim();
/* RAM as printed on the box, from the firmware's module list: "DDR5-4800 · 2 × 8 GB". */
const gpuLabel = () => { const g = dgpu(); return (g.kind === 'integrated' ? 'Built-in GPU · ' : 'GPU · ') + shortGpu(g.name || INFO.nv_name); };
const vramLabel = () => dgpu().kind === 'integrated' ? 'Shared RAM' : 'VRAM';
function ramLabel() {
  const m = (INFO.modules || []).filter(x => x.size_mb); if (!m.length) return 'Memory';
  const sp = m[0].configured_speed || m[0].speed, same = m.every(x => x.size_mb === m[0].size_mb), gb = x => +(x / 1024).toFixed(1);
  return `${m[0].type}${sp ? '-' + sp : ''} · ${same ? `${m.length} × ${gb(m[0].size_mb)}` : gb(m.reduce((a, x) => a + x.size_mb, 0))} GB`;
}
const diskName = i => { const d = diskByIdx(i); return d ? `${d.bus === 'NVMe' ? 'NVMe' : 'Drive'} ${d.num}` : ''; };
const hasDisk = i => () => !!diskByIdx(i);
const diskKey = () => (S.snap.disks || []).map(d => d.num + d.bus).join() + '|' + (dgpu().name || '') + '|' + (INFO.modules || []).length;
function diskByIdx(i) { return (S.snap.disks || [])[i] || null; }
function diskLabel(d) { if (!d) return 'Drive'; const m = (d.model || 'Drive').split(' ')[0]; return /^CT\d/i.test(m) ? 'Crucial' : /^samsung/i.test(m) ? 'Samsung' : m.length > 9 ? m.slice(0, 8) + '…' : m; }
function diskLetters(d) { return d ? d.inst.split(' ').slice(1).join(' ') : ''; }

function boardData() {
  if (!S || !S.flow) return null;
  const s = S.snap, se = S.sensors || {}, g = dgpu(), links = {};
  const rd = linkById('disk_read'), wr = linkById('disk_write'), pg = linkById('paging');
  [0, 1].forEach(i => {
    const d = diskByIdx(i); if (!d) return;
    links['disk' + i] = { st: 'measured', values: [d.read_mbps, d.write_mbps], text: `R ${rate(d.read_mbps)}\nW ${rate(d.write_mbps)}`,
      info: [Object.assign(linkInfo(rd, d.read_mbps), { label: `Disk ${d.num} reads → RAM · ${d.model}`, src: 'PDH PhysicalDisk (this drive). Processes are across all drives.' }),
             Object.assign(linkInfo(wr, d.write_mbps), { label: `RAM → disk ${d.num} writes · ${d.model}`, src: 'PDH PhysicalDisk (this drive). Processes are across all drives.' })] };
  });
  if (pg) links.paging = { st: pg.st, values: [pg.mbps], text: '', info: [Object.assign(linkInfo(pg), { label: 'Hard page faults: paging in from disk (all drives; the pagefile is on C: by default)' })] };
  const rx = linkById('net_rx'), tx = linkById('net_tx');
  links.net = { st: 'measured', values: [s.net.rx_mbps, s.net.tx_mbps], text: `RX ${rate(s.net.rx_mbps)}\nTX ${rate(s.net.tx_mbps)}`, info: [linkInfo(rx), linkInfo(tx)] };
  const up = linkById('pcie_up'), dn = linkById('pcie_down'), pst = up ? up.st : 'unavailable';
  links.pcie = { st: pst, values: [up ? up.mbps : 0, dn ? dn.mbps : 0], text: pst === 'unavailable' ? (gpuOn(g) || !g.name ? 'PCIe: not reported' : 'PCIe: GPU asleep') : `UP ${rate(up.mbps)}\nDN ${rate(dn.mbps)}`,
    info: [linkInfo(up), linkInfo(dn)] };
  const vr = linkById('vram');
  links.vram = { st: vr ? vr.st : 'unavailable', values: [0, 1, 2, 3].map(() => vr ? vr.mbps / 4 : 0), text: vr && vr.st !== 'unavailable' ? '≈ ' + rate(vr.mbps) : 'VRAM n/a',
    info0: Object.assign(linkInfo(vr), { label: 'GPU ↔ video memory. The value is the total, drawn across all four lines.' }) };
  const cr = linkById('cpu_ram');
  links.cpu_ram = { st: 'unavailable', values: [0], text: 'not exposed', info0: linkInfo(cr) };
  return { links, s, se, g };
}

// ------------------------------------------------------------------ live part painters
function tileText(ctx, txt, x, y, col, px, align) { ctx.fillStyle = col; ctx.font = FONT(600, px, true); tnum(ctx, txt, x, y, align || 'left'); }
/* Die tiles: one level per thread, gliding to the newest load. Returns true while a level moves. */
function fastCpu(ctx, D, p, dt) {
  const d = p.die, pad = 7, cells = dieLayout(d.x + pad, d.y + pad, d.w - pad * 2, d.h - pad * 2, INFO.cores.length > 40 ? 3 : 6);
  const cur = p._cur || (p._cur = []), moving = easeArr(cur, dieLoads(cells), dt);
  let k = 0;
  for (const c of cells) {
    const n = c.threads.length, tw = (c.w - 1.5 * (n - 1)) / n, text = c.w >= 26 && c.h >= 18, two = text && c.w < 52 && c.h >= 36;
    const now = avg(cur.slice(k, k + n));
    for (let j = 0; j < n; j++) levelCell(ctx, c.x + j * (tw + 1.5), c.y, tw, c.h, cur[k++], c.kind === 'ig' ? COL.cya : null, text ? c.y + 3 : null, c.y + (two ? 30 : 16));
    if (!text) continue;
    tileText(ctx, c.name, c.x + 5, c.y + 14, COL.ink3, 11);
    if (c.w >= 52) tileText(ctx, Math.round(now || 0) + '%', c.x + c.w - 5, c.y + 14, COL.ink, 11, 'right');
    else if (two) tileText(ctx, Math.round(now || 0) + '%', c.x + 5, c.y + 28, COL.ink, 11);
  }
  return moving;
}
function liveCpu(ctx, D, p) {
  const se = D.se, ct = se.cpu_temp;
  tileText(ctx, joinOk(n0(D.s.cpu.total) + '%', ct != null ? ct + '°C' : '', watts(D.s.cpu.pkg_w)), p.x + p.w / 2, p.y + p.h - 16, ct >= 95 ? COL.red : ct >= 90 ? COL.amb : COL.ink, 14, 'center');
}
/* 24 shader blocks light up one after the other with the whole-GPU load; a busy GPU is good news, so never amber. */
function fastGpu(ctx, D, p, dt) {
  const g = D.g, d = p.die, on = gpuOn(g), eng = g.engines || {};
  const cur = p._cur || (p._cur = []), moving = easeArr(cur, on ? [g.util, eng.Copy, eng.VideoDecode, eng.VideoEncode] : [0, 0, 0, 0], dt, 7);
  const cols = 6, rows = 4, gx = 3, sw = (d.w - 14 - gx * (cols - 1)) / cols, sh = (d.h * 0.68 - 8 - gx * (rows - 1)) / rows, lit = clamp(cur[0] / 100, 0, 1) * cols * rows;
  for (let r = 0; r < rows; r++) for (let c = 0; c < cols; c++) {
    const x = d.x + 7 + c * (sw + gx), y = d.y + 7 + r * (sh + gx), k = clamp(lit - ((rows - 1 - r) * cols + c), 0, 1);
    ctx.fillStyle = '#1b1b1f'; ctx.fillRect(x, y, sw, sh);
    if (k > 0) { ctx.globalAlpha = k; ctx.fillStyle = '#d9d7d0'; ctx.fillRect(x, y, sw, sh); ctx.globalAlpha = 1; }
  }
  const by = d.y + d.h * 0.68 + 3, bw = (d.w - 14 - 2 * 3) / 3, bh = d.y + d.h - 7 - by;
  ['Copy', 'Dec', 'Enc'].forEach((n, i) => { const x = d.x + 7 + i * (bw + 3); levelCell(ctx, x, by, bw, bh, cur[i + 1], COL.cya, by + bh / 2 - 6, by + bh / 2 + 6); tileText(ctx, n, x + bw / 2, by + bh / 2 + 4, COL.ink2, 10.5, 'center'); });
  if (!on) {
    ctx.fillStyle = 'rgba(10,10,11,.72)'; ctx.fillRect(d.x + 1, d.y + 1, d.w - 2, d.h - 2);
    tileText(ctx, g.name ? 'Asleep' : 'No GPU', d.x + d.w / 2, d.y + d.h / 2 + 4, COL.ink, 15, 'center');
  }
  return moving;
}
function liveGpu(ctx, D, p) {
  const g = D.g, on = gpuOn(g), util = on ? (g.util || 0) : 0;
  const gt = D.se.gpu_temp, pw = (D.se.power || {}).gpu_w;
  tileText(ctx, on ? joinOk(n0(util) + '%', gt != null ? gt + '°C' : '', watts(pw)) : g.name ? 'powered down' : '', p.x + p.w / 2, p.y + p.h - 13, gt >= 87 ? COL.amb : COL.ink, 13, 'center');
}
function liveVram(ctx, D, p) {
  const g = D.g, [used, tot] = gpuMem(g), f = used != null && tot ? clamp(used / tot, 0, 1) : 0;
  const x = p.x, y = p.y + p.h + 10, w = p.w;
  ctx.fillStyle = '#141416'; ctx.fillRect(x, y, w, 6);
  ctx.fillStyle = f > 0.9 ? COL.amb : COL.ink; ctx.fillRect(x, y, w * f, 6);
  tileText(ctx, gpuOn(g) && used != null ? `${n1(used / 1073741824)} / ${n1(tot / 1073741824)} GB` : g.name ? 'asleep' : '', x + w / 2, y + 22, COL.ink2, 11.5, 'center');
}
function liveDimms(ctx, D, p) {
  const m = D.s.mem, x = p.x, y = p.y + p.h + 10, w = p.w, T = m.total || 1;
  let cx = x;
  for (const [v, c] of [[m.in_use, COL.ink], [m.modified, COL.amb], [m.standby_all, '#4a4945'], [m.free, '#18181a']]) {
    const ww = w * clamp((v || 0) / T, 0, 1); ctx.fillStyle = c; ctx.fillRect(cx, y, ww, 6); cx += ww;
  }
  tileText(ctx, `${n1(m.in_use / 1073741824)} GB in use · ${n1(m.standby_all / 1073741824)} cache · ${n1(m.free / 1073741824)} free`, x + w / 2, y + 23, COL.ink2, 12.5, 'center');
}
function liveM2(ctx, D, p) {
  const d = diskByIdx(p.disk); if (!d) return;
  const t = (D.se.disk_temps || {})[d.num];
  tileText(ctx, diskLabel(d), p.x + 98, p.y + 17, COL.ink, 12.5);
  tileText(ctx, diskLetters(d), p.x + 98, p.y + 32, COL.cya, 11.5);
  tileText(ctx, `${n0(d.busy)}%${t != null ? ' · ' + t + '°C' : ' active'}`, p.x + 98, p.y + 47, t >= 70 ? COL.amb : COL.ink3, 11.5);
}
/* Activity LEDs (read, write): they breathe, faster with more IOPS. Returns true while one is active. */
function fastM2(ctx, D, p, dt) {
  const d = diskByIdx(p.disk); if (!d) return false;
  p._led = p._led || {};
  let on = false;
  for (const [k, iops, col, dx] of [['r', d.read_iops, COL.ink, 0], ['w', d.write_iops, COL.cya, 12]]) {
    const L = p._led[k] || (p._led[k] = { ph: 0, a: 0 }), rateHz = iops > 0.5 ? 0.8 + Math.min(4.2, Math.log2(1 + iops) * 0.45) : 0;
    L.ph = (L.ph + dt * rateHz) % 1;
    const goal = rateHz ? CALM ? 0.8 : 0.35 + 0.65 * (0.5 + 0.5 * Math.sin(L.ph * Math.PI * 2)) : 0, lx = p.x + p.w - 36 + dx, ly = p.y + 13;
    L.a = CALM ? goal : lerp(L.a, goal, approach(dt, 14)); if (rateHz || L.a > 0.01) on = !CALM || on;
    ctx.beginPath(); ctx.arc(lx, ly, 3, 0, 7); ctx.fillStyle = '#2a2a2e'; ctx.fill(); ctx.fillStyle = col;
    if (!LOWFX) { ctx.globalAlpha = 0.22 * L.a; ctx.beginPath(); ctx.arc(lx, ly, 7, 0, 7); ctx.fill(); }
    ctx.globalAlpha = L.a; ctx.beginPath(); ctx.arc(lx, ly, 3, 0, 7); ctx.fill(); ctx.globalAlpha = 1;
  }
  return on;
}
function liveNet(ctx, D, p) {
  const pm = NETMINI && NETMINI.ping;
  tileText(ctx, pm && pm.n ? (pm.now == null ? 'Ping lost' : `Ping ${pm.now} ms`) : 'Network', p.x + 68, p.y + 31, pm && pm.n && (pm.now == null || pm.now > 80) ? COL.amb : COL.ink, 13);
  tileText(ctx, `▼ ${rate(D.s.net.rx_mbps)}`, p.x + 68, p.y + 49, COL.ink2, 12);
  tileText(ctx, `▲ ${rate(D.s.net.tx_mbps)}`, p.x + 68, p.y + 65, COL.cya, 12);
}

// ------------------------------------------------------------------ layouts
/* "6 performance + 4 efficiency cores, 16 threads" */
function coreText() {
  const n = cls => new Set(INFO.cores.filter(c => c.cls === cls).map(c => c.core ?? c.i)).size, P = n('P'), E = n('E'), T = INFO.cores.length;
  return `${E ? `${P} performance + ${E} efficiency cores` : `${P} cores`}, ${T} threads`;
}
function tipCpu(D) {
  const c = D.s.cpu, se = D.se;
  return `<b>${esc(INFO.cpu)}</b><div class="tv">${n0(c.total)}% load</div>${coreText()}<br>
    ${se.cpu_temp != null ? `Temperature <b>${se.cpu_temp} °C</b> (one sensor for the package) · ` : ''}package <b>${watts(c.pkg_w)}</b><br>
    Clocks <b>${n0(avg(c.cores.map(x => x.mhz)))}</b> MHz avg, <b>${n0(Math.max(...c.cores.map(x => x.mhz || 0)))}</b> max<br><span style="color:var(--ink3)">Each level = the load of one thread (PDH). Click for the processor page.</span>`;
}
function tipGpu(D) {
  const g = D.g, se = D.se, nv = g.nv || {};
  if (!g.name) return '<b>GPU</b><div class="tv">not found</div>Windows reports no graphics card.';
  if (!gpuOn(g)) return `<b>${esc(INFO.nv_name || g.name)}</b><div class="tv">asleep</div>The laptop has powered this GPU down; it wakes when a game or app uses it, and the readings return.`;
  if (!g.nv) return `<b>${esc(g.name)}</b><div class="tv">${n0(g.util)}% load</div>Memory in use <b>${GB(gpuMem(g)[0])} / ${GB(gpuMem(g)[1])} GB</b><br><span style="color:var(--ink3)">Load and memory come from Windows. Clocks, temperature and power need an NVIDIA GPU.</span>`;
  return `<b>${esc(g.name)}</b><div class="tv">${n0(g.util)}% load</div>Core <b>${n0(nv.gfx_clock)}</b> MHz · memory <b>${n0(nv.mem_clock)}</b> MHz<br>
    Temperature <b>${se.gpu_temp ?? '--'} °C</b> · power <b>${watts((se.power || {}).gpu_w)}</b><br>PCIe Gen ${nv.pcie_gen ?? '?'} x${nv.pcie_width ?? '?'}<br><span style="color:var(--ink3)">The blocks show whole-GPU load (load per block is not exposed). Engine blocks are measured per engine.</span>`;
}
function tipRam(D) {
  const m = D.s.mem;
  return `<b>Memory · ${GB(m.total)} GB</b><div class="tv">${n0(m.load)}% in use</div>In use <b>${GB(m.in_use)}</b> · modified <b>${GB(m.modified)}</b> · cache <b>${GB(m.standby_all)}</b> · free <b>${GB(m.free)}</b> GB<br>
    Committed <b>${GB(m.commit)} / ${GB(m.commit_limit)}</b> GB · paging <b>${rate(m.hard_faults_mbps)}</b><br><span style="color:var(--ink3)">Totals for all modules (Windows does not report per-module use).</span>`;
}
function tipDisk(i) {
  return D => {
    const d = diskByIdx(i); if (!d) return '';
    const t = (D.se.disk_temps || {})[d.num];
    return `<b>${esc(d.model)}</b> <span class="tag">${esc(diskLetters(d))}</span><div class="tv">R ${rate(d.read_mbps)} · W ${rate(d.write_mbps)}</div>
      ${n0(d.read_iops)} / ${n0(d.write_iops)} IOPS · queue ${n2(d.avg_queue)} · latency ${n2(d.read_lat_ms)} / ${n2(d.write_lat_ms)} ms<br>Active ${n0(d.busy)}%${t != null ? ' · ' + t + ' °C' : ''}
      <br><span style="color:var(--ink3)">The two lights (read, write) pulse faster with more I/O operations. Click for drive health.</span>`;
  };
}
function tipNet() {
  const pm = NETMINI && NETMINI.ping, n = S.snap.net;
  return `<b>Network</b><div class="tv">▼ ${rate(n.rx_mbps)} · ▲ ${rate(n.tx_mbps)}</div>${pm && pm.n ? `Ping to 1.1.1.1 <b>${pm.now == null ? 'lost' : pm.now + ' ms'}</b> · jitter ${pm.jitter ?? '--'} ms · loss ${pm.loss ?? '--'}%` : 'Ping not measured yet.'}
    <br><span style="color:var(--ink3)">All adapters (PDH Network Interface). Click for the Network page.</span>`;
}
function tipVram(D) {
  const g = D.g;
  const m = gpuMem(g);
  return `<b>Video memory</b><div class="tv">${gpuOn(g) ? GB(m[0]) + ' / ' + GB(m[1]) + ' GB' : 'asleep'}</div>${g.kind === 'integrated' ? 'Built-in graphics borrow this from system RAM' : 'Dedicated memory in use'} (PDH GPU Adapter Memory).`;
}

const LAYOUT_MAIN = {
  w: 900, h: 500,
  key: diskKey,
  data: boardData,
  parts: [
    { kind: 'm2', x: 30, y: 54, w: 184, h: 80, label: 'Network card', live: liveNet, tip: tipNet, go: 'net' },
    { kind: 'cpu', x: 320, y: 30, w: 290, h: 196, die: { x: 334, y: 46, w: 262, h: 146 }, label: () => 'CPU · ' + cpuShort(INFO.cpu), ly: 22, live: liveCpu, fast: fastCpu, tip: tipCpu, go: 'cpu' },
    { kind: 'dimm', x: 330, y: 292, w: 270, h: 46, label: ramLabel, lx: 484, ly: 283, tip: tipRam, go: 'ram' },
    { kind: 'dimm', x: 330, y: 352, w: 270, h: 46, live: liveDimms, tip: tipRam, go: 'ram' },
    { kind: 'm2', nand: true, disk: 0, show: hasDisk(0), x: 30, y: 280, w: 200, h: 54, label: () => diskName(0), live: liveM2, fast: fastM2, tip: tipDisk(0), go: 'nvme' },
    { kind: 'm2', nand: true, disk: 1, show: hasDisk(1), x: 30, y: 364, w: 200, h: 54, label: () => diskName(1), live: liveM2, fast: fastM2, tip: tipDisk(1), go: 'nvme' },
    { kind: 'gpu', x: 650, y: 148, w: 140, h: 164, die: { x: 663, y: 162, w: 114, h: 118 }, label: gpuLabel, ly: 141, live: liveGpu, fast: fastGpu, tip: tipGpu, go: 'gpu' },
    { kind: 'chip', x: 830, y: 150, w: 50, h: 30, label: vramLabel, ly: 143 },
    { kind: 'chip', x: 830, y: 192, w: 50, h: 30 },
    { kind: 'chip', x: 830, y: 234, w: 50, h: 30 },
    { kind: 'chip', x: 830, y: 276, w: 50, h: 30, live: liveVram, tip: tipVram, go: 'gpu' },
  ],
  buses: [
    { key: 'net', ids: ['net_rx', 'net_tx'], pair: 5, pts: [[214, 94], [262, 94], [276, 108], [276, 248], [290, 262], [372, 262], [386, 276], [386, 292]], peak: 120, tag: [266, 190, 'r'] },
    { key: 'cpu_ram', ids: ['cpu_ram_a', 'cpu_ram_b', 'cpu_ram_c', 'cpu_ram_d'], offsets: [-21, -7, 7, 21], pts: [[465, 226], [465, 292]], st: 'unavailable', width: 2, tag: [500, 255, 'l'] },
    { key: 'disk0', show: hasDisk(0), ids: ['d0r', 'd0w'], pair: 5, pts: [[230, 307], [262, 307], [270, 315], [330, 315]], peak: 3000, tag: [280, 352, 'c'] },
    { key: 'paging', show: hasDisk(0), ids: ['pg'], pts: [[230, 324], [264, 324], [271, 331], [330, 331]], color: COL.amb, width: 2, peak: 200, minV: 0.05 },
    { key: 'disk1', show: hasDisk(1), ids: ['d1r', 'd1w'], pair: 5, pts: [[230, 391], [262, 391], [278, 375], [330, 375]], peak: 3000, tag: [280, 446, 'c'] },
    { key: 'pcie', ids: ['pcie_up', 'pcie_down'], pair: 5, pts: [[600, 330], [624, 330], [640, 314], [640, 240], [648, 232], [650, 232]], peak: 8000, tag: [668, 371, 'l'] },
    { key: 'vram', ids: ['v0', 'v1', 'v2', 'v3'], multi: [165, 207, 249, 291].map(y => [[790, y], [830, y]]), bidir: true, peak: 64000, tag: [886, 112, 'r'] },
  ],
  silk: [
    { t: () => INFO.pcie_max || 'PCIe', x: 668, y: 408, dim: true },
    { t: () => { const n = (S.snap.disks || []).length - 2; return n > 0 ? `+ ${n} more on the Drives page` : ''; }, x: 30, y: 474, dim: true },
  ],
};

// smaller boards for the GPU and NVMe pages (same renderer, fewer parts)
const LAYOUT_GPU = {
  w: 420, h: 300, data: boardData,
  parts: [
    { kind: 'dimm', x: 46, y: 48, w: 150, h: 40, label: 'System RAM', ly: 40, tip: tipRam, go: 'ram' },
    { kind: 'gpu', x: 150, y: 112, w: 140, h: 156, die: { x: 163, y: 125, w: 114, h: 112 }, label: 'GPU', ly: 105, live: liveGpu, fast: fastGpu, tip: tipGpu },
    { kind: 'chip', x: 334, y: 102, w: 62, h: 28, label: vramLabel, ly: 96 }, { kind: 'chip', x: 334, y: 140, w: 62, h: 28 },
    { kind: 'chip', x: 334, y: 178, w: 62, h: 28 }, { kind: 'chip', x: 334, y: 216, w: 62, h: 28, live: liveVram, tip: tipVram },
  ],
  buses: [
    { key: 'pcie', ids: ['g_up', 'g_dn'], pair: 6, pts: [[196, 68], [210, 68], [220, 78], [220, 112]], peak: 8000, tag: [234, 34, 'l'] },
    { key: 'vram', ids: ['gv0', 'gv1', 'gv2', 'gv3'], multi: [122, 154, 192, 230].map(y => [[290, y], [334, y]]), bidir: true, peak: 64000, tag: [398, 70, 'r'] },
  ],
};
const LAYOUT_NVME = {
  w: 600, h: 260, data: boardData, key: diskKey,
  parts: [
    { kind: 'm2', nand: true, disk: 0, show: hasDisk(0), x: 24, y: 50, w: 220, h: 56, label: () => diskName(0), ly: 42, live: liveM2, fast: fastM2, tip: tipDisk(0) },
    { kind: 'm2', nand: true, disk: 1, show: hasDisk(1), x: 24, y: 160, w: 220, h: 56, label: () => diskName(1), ly: 152, live: liveM2, fast: fastM2, tip: tipDisk(1) },
    { kind: 'dimm', x: 384, y: 64, w: 190, h: 44, label: 'RAM', ly: 56, tip: tipRam, go: 'ram' },
    { kind: 'dimm', x: 384, y: 124, w: 190, h: 44, live: liveDimms, tip: tipRam, go: 'ram' },
  ],
  buses: [
    { key: 'disk0', show: hasDisk(0), ids: ['n0r', 'n0w'], pair: 5, pts: [[244, 78], [300, 78], [308, 86], [384, 86]], peak: 3000, tag: [314, 44, 'c'] },
    { key: 'paging', show: hasDisk(0), ids: ['npg'], pts: [[244, 96], [330, 96], [344, 110], [344, 136], [384, 136]], color: COL.amb, width: 2, peak: 200, minV: 0.05 },
    { key: 'disk1', show: hasDisk(1), ids: ['n1r', 'n1w'], pair: 5, pts: [[244, 188], [320, 188], [340, 168], [340, 154], [348, 146], [384, 146]], peak: 3000, tag: [300, 232, 'c'] },
  ],
};

// ------------------------------------------------------------------ power one-line diagram
class PowerDiagram {
  constructor(canvas, tipId) { this.c = canvas; this.tip = $(tipId); this.mouse = null; this.phase = {}; this.cache = null;
    canvas.addEventListener('mousemove', e => { const r = canvas.getBoundingClientRect(); this.mouse = [e.clientX - r.left, e.clientY - r.top]; kick(); });
    canvas.addEventListener('mouseleave', () => { this.mouse = null; this.tip.hidden = true; kick(); });
    anim('power', this);
  }
  data() {
    const se = S.sensors || {}, p = se.power || {}, b = se.battery || {}, onAc = !!b.ac, chg = p.charge_w || 0, pc = isDesktop();
    const wires = [
      { id: 'wall', pts: [[150, 200], [250, 200]], v: 0, st: 'unavailable', label: pc ? 'Wall → power supply' : 'Wall → charger', val: 'not measurable here',
        src: 'A PC has no sensor on the mains side. A plug-in power meter shows this number.' },
      { id: 'chg', pts: [[370, 200], [470, 200]], v: 0, st: onAc || pc ? 'unavailable' : 'measured', label: pc ? 'Power supply → PC' : 'Charger → laptop', val: pc ? 'not reported' : onAc ? 'not reported on AC' : 'unplugged',
        src: pc ? 'The power supply does not report its output to Windows.' : onAc ? 'The charger does not report its output to Windows.' : 'Charger unplugged.' },
      ...(pc ? [] : [onAc ? { id: 'bat', pts: [[520, 260], [520, 330]], v: chg, st: 'measured', label: 'Charging the battery', val: watts(chg), src: 'Battery charge rate (battery IOCTL)' + (chg ? '' : ': 0 W = full or held at the charge limit'), dir: 1 }
           : { id: 'bat', pts: [[520, 330], [520, 260]], v: p.total_w || 0, st: p.total_w ? 'measured' : 'unavailable', label: 'Battery → laptop', val: watts(p.total_w), src: 'Battery discharge rate = everything the laptop uses right now' }]),
      { id: 'cpu', pts: [[570, 200], [640, 200], [660, 180], [660, 92], [680, 72], [790, 72]], v: p.cpu_w || 0, st: p.cpu_w != null ? 'measured' : 'unavailable', label: 'CPU package', val: watts(p.cpu_w), src: p.cpu_w != null ? "The CPU's own energy counter (PDH Energy Meter)" : 'This CPU or mainboard does not report its power to Windows.' },
      { id: 'gpu', pts: [[570, 200], [790, 200]], v: p.gpu_w || 0, st: p.gpu_w != null ? 'measured' : 'unavailable', label: 'GPU board', val: watts(p.gpu_w), src: dgpu().nv ? 'NVIDIA NVML power reading' : gpuOn(dgpu()) ? 'Only NVIDIA graphics cards report their power here.' : 'The GPU is asleep: about 0 W.' },
      { id: 'rest', pts: [[570, 200], [640, 200], [660, 220], [660, 308], [680, 328], [790, 328]], v: p.rest_w || 0, st: p.rest_w != null ? 'estimated' : 'unavailable', label: 'Screen, RAM, SSD, fans, Wi-Fi, losses', val: p.rest_w != null ? watts(p.rest_w) : pc ? 'not reported' : 'needs battery mode',
        src: p.rest_w != null ? 'Estimated: battery discharge − CPU − GPU' : pc ? 'Needs the total, which a desktop does not report.' : 'Only computable on battery, where the discharge rate gives the total' },
    ];
    wires.forEach(w => { w.L = polyLen(w.pts); });
    return { wires, se, p, b, onAc, pc };
  }
  drawStatic(g, D) {
    g.strokeStyle = COL.ink3; g.lineWidth = 1.5; g.fillStyle = COL.ink3;
    // AC source
    g.beginPath(); g.arc(110, 200, 38, 0, 7); g.stroke();
    g.beginPath(); for (let i = 0; i <= 40; i++) { const x = 92 + i * 0.9, y = 200 - Math.sin(i / 40 * Math.PI * 2) * 9; i ? g.lineTo(x, y) : g.moveTo(x, y); } g.stroke();
    // charger: transformer + rectifier box
    g.strokeRect(250.5, 156.5, 120, 88);
    for (const cx of [292, 328]) { g.beginPath(); for (let i = 0; i < 4; i++) g.arc(cx, 176 + i * 12, 6, -Math.PI / 2, Math.PI / 2, cx > 300); g.stroke(); }
    g.beginPath(); g.moveTo(310, 170); g.lineTo(310, 230); g.moveTo(314, 170); g.lineTo(314, 230); g.stroke();
    // DC bus bar
    g.fillStyle = COL.ink2; g.fillRect(470, 120, 6, 160); g.fillRect(564, 120, 6, 160);
    g.strokeStyle = COL.hair3; g.strokeRect(476.5, 140.5, 88, 120);
    // battery symbol
    if (!D.pc) for (let i = 0; i < 3; i++) { g.fillStyle = COL.ink2; g.fillRect(490, 334 + i * 14, 60, 3); g.fillRect(505, 341 + i * 14, 30, 3); }
    // loads: resistor zigzags + boxes
    for (const y of [72, 200, 328]) {
      g.strokeStyle = COL.ink3; g.beginPath(); g.moveTo(790, y); for (let i = 0; i < 6; i++) g.lineTo(798 + i * 8, y + (i % 2 ? 8 : -8)); g.lineTo(846, y); g.lineTo(858, y); g.stroke();
      g.strokeRect(858.5, y - 30.5, 118, 60);
    }
    const label = (t, x, y, sz, col, al) => { g.fillStyle = col || SILK; g.font = FONT(600, sz || 13, true); g.textAlign = al || 'center'; g.letterSpacing = '.3px'; g.fillText(t, x, y); g.letterSpacing = '0px'; };
    label('Mains', 110, 260); label(D.pc ? 'Power supply' : 'Charger', 310, 265); label(D.pc ? 'PC' : 'Laptop', 520, 110); if (!D.pc) label('Battery', 520, 394);
    label('CPU', 917, 34); label('GPU', 917, 162); label('Everything else', 917, 290);
    g.textAlign = 'left';
  }
  draw(dt) {
    if (!S) return false;
    if (this._fn !== frameN) { this._fn = frameN; this.D = this.data(); }
    const D = this.D, [ctx, W, Hh] = sizeCanvas(this.c), dpr = Math.min(2, window.devicePixelRatio || 1);
    const s = Math.min(W / 1000, Hh / 424), ox = (W - 1000 * s) / 2, oy = (Hh - 424 * s) / 2;
    const key = frameN + '|' + W + 'x' + Hh + 'x' + dpr;
    const fresh = this.slowKey !== key;
    if (fresh) { this.drawSlow(D, W, Hh, dpr, s, ox, oy); this.slowKey = key; }
    if (CALM && !fresh && !this.mouse) return false;
    ctx.clearRect(0, 0, W, Hh); ctx.drawImage(this.slowCv, 0, 0, W, Hh);
    ctx.save(); ctx.translate(ox, oy); ctx.scale(s, s);
    let hov = null, moving = false;
    const mx = this.mouse ? (this.mouse[0] - ox) / s : -1, my = this.mouse ? (this.mouse[1] - oy) / s : -1;
    for (const w of D.wires) {   // marching dashes only: speed follows watts
      if (this.mouse) for (let i = 1; i < w.pts.length; i++) if (distSeg(mx, my, w.pts[i - 1], w.pts[i]) < 10) hov = w;
      if (w.st === 'unavailable' || w.v <= 0.05 || CALM) continue;
      moving = true;
      const lw = clamp(1.5 + 1.6 * Math.sqrt(Math.max(0, w.v)), 2, 12);
      const ph = this.phase[w.id] = ((this.phase[w.id] || 0) + dt * (12 + 9 * Math.sqrt(Math.max(0, w.v)))) % 24;
      ctx.beginPath(); w.pts.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
      ctx.lineJoin = 'round'; ctx.lineCap = 'butt';
      ctx.setLineDash(w.st === 'estimated' ? [5, 7] : [10, 14]); ctx.lineDashOffset = -ph;
      ctx.strokeStyle = w.st === 'estimated' ? COL.amb : COL.ink; ctx.lineWidth = Math.max(2, lw * 0.45); ctx.stroke();
      ctx.setLineDash([]); ctx.lineDashOffset = 0;
    }
    ctx.restore();
    if (hov && this.mouse) {
      const html = `<b>${esc(hov.label)}</b> ${badge(hov.st)}<div class="tv">${esc(hov.val)}</div><span>${esc(hov.src)}</span>`;
      if (this.tip._h !== html) { this.tip.innerHTML = html; this.tip._h = html; }
      this.tip.hidden = false;
      const r = this.c.getBoundingClientRect();
      this.tip.style.left = Math.min(this.mouse[0] + 16, r.width - 370) + 'px'; this.tip.style.top = Math.min(this.mouse[1] + 16, r.height - this.tip.offsetHeight - 6) + 'px';
    } else if (!this.tip.hidden) this.tip.hidden = true;
    return moving;
  }
  /* Static symbols, wire bodies, value tags and readouts: redrawn once per data frame. */
  drawSlow(D, W, Hh, dpr, s, ox, oy) {
    const ckey = W + 'x' + Hh + 'x' + dpr + D.pc;
    if (!this.cache || this.cache.key !== ckey) {
      const cv = document.createElement('canvas'); cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr);
      const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0); g.translate(ox, oy); g.scale(s, s); this.drawStatic(g, D);
      this.cache = { key: ckey, cv };
    }
    const cv = this.slowCv || (this.slowCv = document.createElement('canvas'));
    if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(Hh * dpr)) { cv.width = Math.round(W * dpr); cv.height = Math.round(Hh * dpr); }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, Hh); ctx.drawImage(this.cache.cv, 0, 0, W, Hh);
    ctx.save(); ctx.translate(ox, oy); ctx.scale(s, s);
    for (const w of D.wires) {
      const lw = w.st === 'unavailable' ? 1.5 : clamp(1.5 + 1.6 * Math.sqrt(Math.max(0, w.v)), 2, 12);
      ctx.beginPath(); w.pts.forEach((p, i) => i ? ctx.lineTo(p[0], p[1]) : ctx.moveTo(p[0], p[1]));
      ctx.lineJoin = 'round'; ctx.lineCap = 'butt';
      if (w.st === 'unavailable') { ctx.setLineDash([2, 6]); ctx.strokeStyle = COL.ink4; ctx.lineWidth = 1.5; ctx.stroke(); ctx.setLineDash([]); }
      else { ctx.strokeStyle = w.id === 'rest' ? 'rgba(255,178,36,.25)' : 'rgba(236,235,230,.16)'; ctx.lineWidth = lw; ctx.stroke(); }
      if (w.id === 'cpu' || w.id === 'gpu' || (w.id === 'rest' && w.st !== 'unavailable')) continue;   // the box at the end already shows it
      const mid = polyAt(w.pts, w.L, w.L[w.L.length - 1] * (w.id === 'rest' ? 0.8 : 0.5));
      const txt = w.val; ctx.font = FONT(600, 12.5, true); ctx.lineWidth = 1;
      const tw = ctx.measureText(txt).width + 32;
      const bx = w.id === 'bat' ? mid[0] + 14 : w.id === 'chg' ? Math.min(mid[0] - tw / 2, 462 - tw) : mid[0] - tw / 2, by = w.id === 'bat' ? mid[1] - 9 : w.id === 'rest' ? mid[1] - 30 : mid[1] - 76;
      ctx.fillStyle = 'rgba(8,8,9,.94)'; ctx.strokeStyle = COL.hair3; rr(ctx, bx, by, tw, 18, 2); ctx.fill(); ctx.stroke();
      const bc = { measured: COL.ink, estimated: COL.amb, unavailable: COL.ink4 }[w.st];
      if (w.st === 'measured') { ctx.fillStyle = bc; ctx.fillRect(bx + 5, by + 3, 12, 12); ctx.fillStyle = '#0b0b0c'; }
      else { ctx.strokeStyle = bc; if (w.st === 'unavailable') ctx.setLineDash([2, 2]); ctx.strokeRect(bx + 5.5, by + 3.5, 11, 11); ctx.setLineDash([]); ctx.fillStyle = bc; }
      ctx.font = FONT(700, 8.5); ctx.textAlign = 'center'; ctx.fillText(ST[w.st].toUpperCase(), bx + 11, by + 12); ctx.textAlign = 'left';
      ctx.fillStyle = w.st === 'unavailable' ? COL.ink3 : COL.ink; ctx.font = FONT(600, 12.5, true); tnum(ctx, txt, bx + 23, by + 13.5);
    }
    const t = (txt, x, y, sz, col) => { ctx.fillStyle = col || COL.ink; ctx.font = FONT(500, sz, true); tnum(ctx, txt, x, y, 'center'); };
    if (!D.pc) t(D.onAc ? 'plugged in' : 'unplugged', 310, 284, 12.5, COL.ink3);
    t(watts(D.p.total_w || sumW(D.p)), 520, 200, 25);
    t(D.p.total_w ? 'total' : sumLabel(D.p), 520, 220, 12, COL.ink3);
    if (!D.pc) t(`${D.b.percent ?? '--'}%  ·  ${D.b.volts ? D.b.volts.toFixed(2) + ' V' : '--'}`, 520, 413, 13, COL.ink2);
    t(watts(D.p.cpu_w), 917, 80, 23); t(watts(D.p.gpu_w), 917, 208, 23); t(D.p.rest_w != null ? watts(D.p.rest_w) : '?', 917, 336, 23, D.p.rest_w != null ? COL.amb : COL.ink4);
    ctx.restore();
  }
}
