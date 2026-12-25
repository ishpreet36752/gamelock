'use strict';
/* Game Lock core: data stream, routing, formatting, top strip, rail, annunciators, the lock control
   and the one animation loop (locked to the screen's refresh, nothing drawn while hidden). Instruments are in instruments.js,
   the circuit board in board.js, pages in hw.js / pages.js / net.js / log.js. Vanilla JS, works offline. */

// ================================================================== basics
const qs = new URLSearchParams(location.search);
let TOKEN = qs.get('t') || '';
try { if (TOKEN) sessionStorage.setItem('gl_t', TOKEN); else TOKEN = sessionStorage.getItem('gl_t') || ''; } catch (e) {}
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const api = (path, body) => fetch(path, { method: body ? 'POST' : 'GET', headers: { 'X-Token': TOKEN, 'Content-Type': 'application/json' },
  body: body ? JSON.stringify(body) : undefined }).then(r => r.json());
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} },
};
const bad = v => v == null || (typeof v === 'number' && isNaN(v));
const n0 = v => bad(v) ? '--' : Math.round(v).toLocaleString();
const n1 = v => bad(v) ? '--' : (+v).toFixed(1);
const n2 = v => bad(v) ? '--' : (+v).toFixed(2);
const GB = b => b == null ? '--' : (b / 1073741824).toFixed(b >= 10 * 1073741824 ? 1 : 2);
function rate(mbps) {
  if (bad(mbps)) return '--';
  if (mbps >= 1024) return (mbps / 1024).toFixed(mbps >= 10240 ? 1 : 2) + ' GB/s';
  if (mbps >= 1) return mbps.toFixed(mbps >= 100 ? 0 : 1) + ' MB/s';
  if (mbps * 1024 >= 1) return (mbps * 1024).toFixed(0) + ' KB/s';
  return mbps > 0 ? '<1 KB/s' : '0';
}
const watts = w => bad(w) ? '--' : (w >= 10 ? w.toFixed(0) : w.toFixed(1)) + ' W';
const ST = { measured: 'm', estimated: 'e', unavailable: 'u' };
const badge = st => `<span class="badge ${ST[st] || 'u'}" title="${esc(st)}">${(ST[st] || 'u').toUpperCase()}</span>`;
const lerp = (a, b, t) => a + (b - a) * t;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const avg = a => { const x = a.filter(v => v != null); return x.length ? x.reduce((p, c) => p + c, 0) / x.length : null; };
const hms = s => { s = Math.max(0, Math.floor(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60; return (h ? h + ':' : '') + String(m).padStart(h ? 2 : 1, '0') + ':' + String(x).padStart(2, '0'); };
/* Canvas CSS sizes are measured once per resize / tab switch: reading clientWidth after DOM writes on every
   update forced a synchronous layout per canvas. */
let RESIZE_N = 0;
window.addEventListener('resize', () => { RESIZE_N++; kick(); });
const CANVAS_RO = typeof ResizeObserver === 'function' ? new ResizeObserver(es => { for (const e of es) e.target._rn = -1; kick(); }) : null;
function sizeCanvas(c) {
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  if (c._h === undefined) { c._h = +c.getAttribute('height') || 0; if (c._h) c.style.height = c._h + 'px'; if (CANVAS_RO) CANVAS_RO.observe(c); }
  if (c._rn !== RESIZE_N || !c._cw) { c._cw = c.clientWidth; c._ch = c._h || c.clientHeight; c._rn = RESIZE_N; }
  const w = c._cw, h = c._ch;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); c._resized = true; }
  const ctx = c.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return [ctx, w, h];
}
/* Canvas has no tabular figures: draw digits in fixed cells so numbers do not jitter as they change. */
const CHARW = new Map();               // font -> {char: width}: measuring text on every frame was the slowest part of a redraw
function tnum(ctx, text, x, y, align) {
  text = String(text);
  const font = ctx.font; let W = CHARW.get(font); if (!W) CHARW.set(font, W = {});
  const cw = ch => W[ch] ?? (W[ch] = ctx.measureText(ch).width), digit = ch => ch >= '0' && ch <= '9', dw = cw('0');
  let total = 0; for (const ch of text) total += digit(ch) ? dw : cw(ch);
  let cx = align === 'right' ? x - total : align === 'center' ? x - total / 2 : x;
  const prev = ctx.textAlign; ctx.textAlign = 'left';
  for (const ch of text) { const d = digit(ch); if (ch !== ' ') ctx.fillText(ch, d ? cx + (dw - cw(ch)) / 2 : cx, y); cx += d ? dw : cw(ch); }
  ctx.textAlign = prev;
  return total;
}
const FONT = (w, px, cond) => `${w} ${cond ? 'condensed ' : ''}${px}px Bahnschrift, "Segoe UI", sans-serif`;
const COL = { ink: '#ecebe6', ink2: '#c2c0b8', ink3: '#9d9a92', ink4: '#76746d', hair: '#242429', hair2: '#303036', hair3: '#45454d',
  grn: '#5ee38b', amb: '#ffb224', red: '#ff4d4f', mag: '#df6cff', cya: '#56cdf0', cu: '#b98a4e', cu2: '#e8bb7c', bg: '#0a0a0c', bg1: '#121215', bg2: '#1a1a1e', well: '#0c0c0e' };

const TABS = ['overview', 'cpu', 'gpu', 'ram', 'nvme', 'power', 'net', 'lock', 'frames', 'log', 'bench', 'settings'];
let INFO = null, S = null;
let TAB = TABS.includes(location.hash.slice(1)) ? location.hash.slice(1) : store.get('gl_tab3', 'overview');
let PROCS = { candidates: [], competitors: [], windows: [] };
let SEL = new Set(), SEL_GAME = null, OPTS = {};
let LOWFX = store.get('gl_lowfx', false);
const HN = 150;
const H = { cpu: [], cpuT: [], cpuW: [], cpuMhz: [], gpu: [], gpuT: [], gpuW: [], gpuClk: [], vram: [], mem: [], fps: [], disk: {},
  rx: [], tx: [], pw: [], dr: [], dw: [] };
const push = (arr, v) => { arr.push(v); if (arr.length > HN + 3) arr.shift(); };   // 3 spare points: strips glide a little behind the newest
/* The main GPU: an awake NVIDIA card, else any graphics card, else the graphics built into the CPU. */
const dgpu = () => (S.snap.gpus.find(x => x.nv) || S.snap.gpus.find(x => x.kind === 'discrete') || S.snap.gpus[0] || {});
const igpu = () => S.snap.gpus.find(x => x.kind === 'integrated') || null;
const isNvidia = g => /nvidia|geforce|quadro/i.test(g.name || '');
const gpuOn = g => !!(g.nv || (g.name && !isNvidia(g)));          // an NVIDIA GPU without NVML readings is asleep
const gpuMem = g => g.kind === 'integrated' ? [(g.ded_used || 0) + (g.sh_used || 0), (g.ded_total || 0) + (g.sh_total || 0)] : [g.ded_used, g.ded_total];
const cpuShort = n => (n || 'CPU').replace(/\((R|TM)\)/gi, '').replace(/\d+(st|nd|rd|th) Gen|CPU @.*$|\d+-Core|Processor|(with|w\/) Radeon.*$|\bAMD\b|\bIntel\b/gi, ' ')
  .replace(/Core\s+(i\d)/, '$1').replace(/\s+/g, ' ').trim() || 'CPU';
const isDesktop = () => ((S.sensors || {}).battery || {}).present === false;
const joinOk = (...a) => a.filter(x => x != null && x !== '' && x !== '--').join(' · ');
const sumW = p => p.cpu_w == null && p.gpu_w == null ? null : (p.cpu_w || 0) + (p.gpu_w || 0);
const sumLabel = p => p.gpu_w == null && p.cpu_w != null ? 'CPU' : p.cpu_w == null && p.gpu_w != null ? 'GPU' : 'CPU + GPU';
/* Full scale of the power meters: a laptop's 160 W, or what this graphics card may draw plus a CPU. */
const powerScale = () => Math.max(160, (((S.sensors || {}).gpu_limits || {}).enforced_limit_w || 0) + 160, ...H.pw.map(v => (v || 0) * 1.05));

/* Where every core of this CPU goes on a drawing of the chip: performance cores left, efficiency cores and the built-in
   GPU right. Works for any count; one cell per physical core, split into its threads. */
const DIE_MEMO = new Map();
function dieLayout(x, y, w, h, g) {
  const ig = !!igpu(), all = INFO.cores.length ? INFO.cores : S.snap.cpu.cores, key = [x, y, w, h, g, ig, all.length].join();
  if (DIE_MEMO.has(key)) return DIE_MEMO.get(key);
  if (DIE_MEMO.size > 12) DIE_MEMO.clear();
  const group = cls => { const m = new Map(); for (const c of all) if (c.cls === cls) { const k = c.core ?? c.i; m.has(k) ? m.get(k).push(c.i) : m.set(k, [c.i]); } return [...m.values()]; };
  const P = group('P'), E = group('E'), out = [];
  const grid = (list, name, kind, x, y, w, h) => {
    const n = list.length; let cols = 1, best = 1e9;
    for (let c = 1; c <= n; c++) { const r = Math.ceil(n / c), q = Math.abs(Math.log((w / c) / (h / r) / 1.2)) + (c * r - n) / n; if (q < best) { best = q; cols = c; } }
    const rows = Math.ceil(n / cols), cw = (w - g * (cols - 1)) / cols, ch = (h - g * (rows - 1)) / rows;
    list.forEach((t, i) => out.push({ kind, name: name + i, threads: t, x: x + (i % cols) * (cw + g), y: y + Math.floor(i / cols) * (ch + g), w: cw, h: ch }));
  };
  const share = E.length ? clamp(0.78 - 0.03 * E.length, 0.5, 0.66) : ig ? 0.8 : 1, pw = share < 1 ? w * share - g / 2 : w, rx = x + pw + g, rw = w - pw - g;
  grid(P, E.length ? 'P' : 'C', 'P', x, y, pw, h);
  const ih = !ig ? 0 : !E.length ? h : E.length > 4 ? h * 0.2 : (h - g * 2) / 3;
  if (E.length) grid(E, 'E', 'E', rx, y, rw, ig ? h - ih - g : h);
  if (ig) out.push({ kind: 'ig', name: 'iGPU', threads: [null], x: rx, y: y + h - ih, w: rw, h: ih });
  DIE_MEMO.set(key, out);
  return out;
}
const dieLoads = cells => { const by = {}, ig = igpu(); for (const c of S.snap.cpu.cores) by[c.i] = c; return cells.flatMap(c => c.threads.map(t => t == null ? (ig ? ig.util : 0) : (by[t] || {}).load)); };
const primaryDisplay = () => (S && S.display) || (INFO.displays || []).find(d => d.primary) || (INFO.displays || [])[0] || {};
const onBattery = () => { const b = (S.sensors || {}).battery || {}; return !!(b.present && !b.ac); };

// ================================================================== animation registry (one loop)
/* Each animator's draw(dt) says how much it still has to move: 0 nothing, 1 slow drift (half rate is plenty), 2 or
   true full rate. The loop draws on every n-th refresh of the screen, never "about every 33 ms": 60 a second on a
   180, 120 or 60 Hz screen, 72 on 144 Hz, so every frame stays up equally long and motion looks even. Between
   frames it sleeps, and with nothing to move it stops until kick() (new data, a tab switch, the mouse). */
const ANIM = {};                       // tab -> [{draw(dt, now) -> 0 | 1 | 2, soft: half rate, gone: remove me}]
function anim(tab, obj) { (ANIM[tab] = ANIM[tab] || []).push(obj); return obj; }
let lastT = performance.now(), animOn = false, minGap = 0;
/* Calm mode: while a game is selected and another window has focus, nothing moves between data updates. Pulses,
   easing and blinking stop and the page redraws only when new data arrives, so the UI on a second monitor costs the
   game as little as possible. Without a game there is nothing to protect: an unfocused window just moves at half rate. */
let CALM_ON = store.get('gl_calm', true), CALM = false;
const isCalm = () => CALM_ON && !document.hasFocus() && !!(S && S.target);
window.addEventListener('focus', () => kick());
window.addEventListener('blur', () => kick());
function kick() {
  if (animOn || document.hidden) return;
  animOn = true; minGap = 0; requestAnimationFrame(now => { lastT = now - 16; animLoop(now); });
}
function animLoop(now) {
  if (now - lastT < minGap) { requestAnimationFrame(animLoop); return; }      // a refresh too early: take the next one
  const dt = clamp((now - lastT) / 1000, 0.001, 0.1); lastT = now;
  CALM = isCalm();
  let need = 0;
  if (!document.hidden && S) {
    stepStrip(dt);
    if (stepEase(dt)) need = 2;
    const list = ANIM[TAB] || [];
    for (let i = list.length - 1; i >= 0; i--) {
      const o = list[i];
      if (o.gone) { list.splice(i, 1); continue; }
      if (o.soft && now - (o.at || 0) < 24) { need = Math.max(need, 1); continue; }
      const odt = o.soft ? Math.min(0.1, (now - (o.at || now - 33)) / 1000) : dt; o.at = now;
      try { const r = o.draw(odt, now); need = Math.max(need, r === true ? 2 : r || 0); } catch (e) { console.error(e); }
    }
  }
  if (!need || document.hidden || CALM) { animOn = false; return; }
  const fps = (need > 1 ? 60 : 30) / (LOWFX || onBattery() ? 2 : 1) / (document.hasFocus() ? 1 : 2);
  minGap = 780 / fps;                                         // the first refresh after 78 % of a frame: always the same one
  const wait = minGap - (performance.now() - now) - 8;        // sleep until shortly before it, then let the browser align it
  if (wait < 2) requestAnimationFrame(animLoop); else setTimeout(() => requestAnimationFrame(animLoop), wait);
}

// ------------------------------------------------------------------ easing: values glide to where they belong
/* ease(holder, to, apply): the holder (an element or any object) remembers where it is, so a new target continues
   from there. The curve depends on time, not on the frame rate. */
const EASING = new Set();
const approach = (dt, speed) => 1 - Math.exp(-dt * speed);
function ease(h, to, apply, speed = 9) {
  to = +to || 0;
  const e = h._ez;
  if (!e) { h._ez = { cur: to, to, apply, speed }; apply(to); return; }
  e.apply = apply;
  if (e.to !== to) { e.to = to; EASING.add(e); }
}
function stepEase(dt) {
  for (const e of EASING) {
    const d = e.to - e.cur;
    if (CALM || Math.abs(d) < 0.0015) { e.cur = e.to; EASING.delete(e); } else e.cur += d * approach(dt, e.speed);
    e.apply(e.cur);
  }
  return EASING.size > 0;
}
/* Panels re-render as HTML; children marked data-g="key" data-to="0..1" data-css="left|width" keep gliding across that. */
function glide(box) {
  const mem = box._g || (box._g = {});
  for (const n of box.querySelectorAll('[data-g]')) {
    const m = mem[n.dataset.g] || (mem[n.dataset.g] = {}), had = m._ez; m.n = n; m.p = n.dataset.css;
    ease(m, +n.dataset.to, v => { m.n.style[m.p] = (v * 100).toFixed(2) + '%'; });
    if (had) had.apply(had.cur);
  }
}
/* Arrays of values (die tiles): returns true while any of them still moves. */
function easeArr(cur, to, dt, speed = 9, eps = 0.4) {
  let moving = false; const k = approach(dt, speed); cur.length = to.length;
  for (let i = 0; i < to.length; i++) {
    const t = to[i] || 0;
    if (cur[i] == null || CALM || Math.abs(t - cur[i]) < eps) cur[i] = t; else { cur[i] += (t - cur[i]) * k; moving = true; }
  }
  return moving;
}

// ------------------------------------------------------------------ strip charts: one paper speed for all of them
/* Samples arrive in steps (every 500 ms), but the paper moves evenly: STRIP.head runs towards the newest sample at
   the measured pace and charts are drawn that fraction of a step behind. */
const STRIP = { head: 0, T: 500, at: 0 };
function stripSample() {
  const n = performance.now(), d = n - STRIP.at; STRIP.at = n;
  if (d < 5000) STRIP.T = lerp(STRIP.T, clamp(d, 50, 4000), 0.2); else STRIP.head = frameN;
}
function stepStrip(dt) {
  const lag = frameN - STRIP.head;
  STRIP.head = CALM || lag > 3 ? frameN : Math.min(frameN, STRIP.head + dt * 1000 / STRIP.T * clamp(1 + 0.5 * (lag - 0.6), 0.5, 2));
}
const stripLag = () => frameN - STRIP.head;
/* paint(c, lag, dt) runs now and then keeps running at half rate while the paper moves. */
function strip(c, paint) {
  c._paint = paint;
  if (!c._strip) c._strip = anim(TAB, { soft: true, draw(dt) {
    if (!c.isConnected) { this.gone = true; return 0; }
    c._paint(c, stripLag(), dt); return stripLag() > 0.001 ? 1 : 0;
  } });
}

// ================================================================== routing
function showTab(t) {
  if (!TABS.includes(t)) t = 'overview';
  TAB = t; store.set('gl_tab3', t); RESIZE_N++;
  if (location.hash.slice(1) !== t) history.replaceState(null, '', '#' + t + location.search.replace(/^[^?]*/, ''));
  document.querySelectorAll('#tabs button').forEach(b => b.classList.toggle('on', b.dataset.tab === t));
  placeMark();
  document.querySelectorAll('.tab').forEach(s => s.classList.toggle('on', s.id === 'tab-' + t));
  $('shell').scrollTop = 0;
  if (['lock', 'cpu', 'gpu', 'ram', 'nvme'].includes(t)) loadProcs();
  if (t === 'bench') loadHistory();
  if (t === 'net' && window.openNet) openNet();
  if (t === 'nvme') loadNvme();
  if (t === 'ram') loadRam();
  if (t === 'cpu' || t === 'gpu') loadTuning();
  if (t === 'overview' || t === 'lock') loadPreflight();
  if (t === 'log') loadSessions();
  if (t === 'overview' || t === 'power') pollExtras();
  if (S) render();
  kick();
}
function placeMark() {
  const b = document.querySelector('#tabs button.on'), m = $('railMark'); if (!b || !m) return;
  m.style.transform = `translateY(${b.offsetTop}px)`; m.style.height = b.offsetHeight + 'px';
}
window.addEventListener('resize', placeMark);
document.addEventListener('click', e => {
  const b = e.target.closest('#tabs button'); if (b) return showTab(b.dataset.tab);
  const g = e.target.closest('[data-go]'); if (g) showTab(g.dataset.go);
});
document.addEventListener('keydown', e => {
  if (e.ctrlKey || e.altKey || e.metaKey || /INPUT|SELECT|TEXTAREA/.test((e.target.tagName || ''))) return;
  const i = '1234567890-='.indexOf(e.key);
  if (i >= 0 && i < TABS.length) { showTab(TABS[i]); e.preventDefault(); }
  if (e.key === 'Escape') closeModal();
});
$('targetChip').addEventListener('click', () => showTab('lock'));

function banner(html, cls = '') { const b = $('banner'); b.innerHTML = html; b.className = 'banner ' + cls; b.hidden = false; }
let toastT = 0, lastToast = '';
function toast(msg) {
  if (msg === lastToast && performance.now() - toastT < 3500) return;
  lastToast = msg; toastT = performance.now();
  const t = $('toast'); t.textContent = msg; t.hidden = false;
  clearTimeout(t._h); t._h = setTimeout(() => t.hidden = true, 2600);
}
function modal(html) { $('modalBox').innerHTML = html; $('modal').hidden = false; }
function closeModal() { $('modal').hidden = true; }
$('modal').addEventListener('click', e => { if (e.target.id === 'modal') closeModal(); });

// ================================================================== boot & stream
async function boot() {
  document.body.classList.toggle('lowfx', LOWFX);
  initTop(); initAnn();
  if (!TOKEN) { banner('Please start Game Lock itself instead of opening this address in a browser.'); return; }
  try { INFO = await api('/api/info'); } catch (e) { banner('Game Lock is not running. Start it again.'); return; }
  if (INFO.error) { banner('This window belongs to an earlier run. Close it and start Game Lock again.'); return; }
  OPTS = Object.assign({}, INFO.default_opts, INFO.settings.opts || {});
  const steps = [initRate, initOpts, initSettings, initBench, initOverview, initPages, initLog];
  for (const f of steps) { try { f(); } catch (e) { console.error('init', f.name, e); } }
  const notes = [];
  if (!INFO.admin) notes.push('Running without administrator rights: frame timing, drive health, RAM cleaning and limiting some apps will not work. To get them, quit Game Lock (Settings), start it again and accept the Windows prompt.');
  if (INFO.recovery && INFO.recovery.length) notes.push('Recovered from an unfinished lock (crash or power loss) and restored your settings: ' + INFO.recovery.join(' · '));
  if (notes.length) banner(notes.join('<br>'), !INFO.admin ? '' : 'info');
  showTab(TAB);
  connect();
  setInterval(() => { if (!document.hidden && ['lock', 'cpu', 'gpu', 'ram', 'nvme'].includes(TAB)) loadProcs(); }, 2000);
  setInterval(() => { if (!document.hidden && TAB === 'nvme') loadNvme(); if (!document.hidden && TAB === 'ram') loadRam(); }, 30000);
  setInterval(() => { if (!document.hidden && document.hasFocus() && (TAB === 'overview' || TAB === 'lock')) loadPreflight(); }, 10000);
  setInterval(pollExtras, 2000);
  // Minimised: the stream stops, but a tiny heartbeat keeps the backend (hotkeys, black box) alive.
  setInterval(() => { if (document.hidden) api('/api/hb').catch(() => {}); }, 15000);
  setInterval(tickClock, 1000); tickClock();
  kick();
}
let es = null, lastMsg = 0;
function connect() {
  if (es) return;
  es = new EventSource('/api/stream?t=' + encodeURIComponent(TOKEN));
  es.onmessage = e => { lastMsg = performance.now(); try { S = JSON.parse(e.data); onFrame(); } catch (err) { console.error(err); } };
  es.onerror = () => { $('targetDot').className = 'dot warn'; };
}
function disconnect() { if (es) { es.close(); es = null; } }
document.addEventListener('visibilitychange', () => { if (document.hidden) disconnect(); else if (INFO) { connect(); pollExtras(); kick(); } });
setInterval(() => { if (!document.hidden && lastMsg && performance.now() - lastMsg > 6000) { $('targetName').textContent = 'Backend not responding'; $('targetSub').textContent = 'start Game Lock again'; } }, 2000);

let frameN = 0;
function onFrame() {
  frameN++; stripSample();
  const s = S.snap, se = S.sensors || {}, g = dgpu(), st = (S.frames || {}).stats || {}, pw = se.power || {};
  push(H.cpu, s.cpu.total ?? 0); push(H.cpuT, se.cpu_temp ?? null); push(H.cpuW, s.cpu.pkg_w ?? null);
  push(H.cpuMhz, avg(s.cpu.cores.map(c => c.mhz)));
  push(H.gpu, g.util ?? null); push(H.gpuT, se.gpu_temp ?? null); push(H.gpuW, (se.power || {}).gpu_w ?? null); push(H.gpuClk, (g.nv || {}).gfx_clock ?? null); push(H.vram, gpuMem(g)[0] ?? null);
  push(H.mem, s.mem.load ?? 0);
  push(H.rx, s.net.rx_mbps); push(H.tx, s.net.tx_mbps); push(H.pw, sumW(pw));
  push(H.dr, s.disks.reduce((a, d) => a + d.read_mbps, 0)); push(H.dw, s.disks.reduce((a, d) => a + d.write_mbps, 0));
  push(H.fps, S.target && S.frames.status === 'running' && !S.frames.stale ? st.avg_fps ?? null : null);
  for (const d of s.disks) { const h = H.disk[d.num] || (H.disk[d.num] = { r: [], w: [] }); push(h.r, d.read_mbps); push(h.w, d.write_mbps); }
  try { renderTop(); renderRail(); renderAnn(); } catch (e) { console.error(e); }
  try { render(); } catch (e) { console.error(e); }
  if (S.toast) toast(S.toast.msg);
  kick();
}
function render() {
  const f = { overview: renderOverview, cpu: renderCpu, gpu: renderGpu, ram: renderRam, nvme: renderNvmeLive, power: renderPower,
    lock: renderLockPage, frames: renderFrames, log: renderLogLive, bench: renderBenchLive, settings: renderSettings }[TAB];
  if (f) f();
}
function tickClock() {
  const d = new Date();
  const el = document.querySelector('#sideFoot .clock');
  if (el) el.textContent = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });
  if (S && S.lock && S.lock.locked) renderLockBtn();
}

// ================================================================== top strip
const TOPS = [['fps', 'FPS'], ['low', '1% low'], ['ft', 'Frame'], ['cpu', 'CPU'], ['gpu', 'GPU'], ['ram', 'RAM'], ['ping', 'Ping']];
function initTop() {
  $('topStats').innerHTML = TOPS.map(([k, l]) => `<div class="ts" id="ts-${k}"><span class="l">${l}</span><span class="v">--</span></div>`).join('');
  $('sideFoot').innerHTML = `<div class="clock">--:--:--</div>
    <div class="rf" id="sfFans" hidden><span>Fans</span><b id="sfFan">--</b></div><div class="rf"><span>State</span><b id="sfState">--</b></div>
    <div class="rf" title="Calm: animations pause while your game has focus"><span>Motion</span><b id="sfUi">live</b></div>`;
}
const setTs = (k, html, cls) => { const el = $('ts-' + k).lastElementChild, c = 'v' + (cls ? ' ' + cls : ''); if (el._h !== html) { el.innerHTML = html; el._h = html; } if (el.className !== c) el.className = c; };
function renderTop() {
  const t = S.target, f = S.frames, st = f.stats || {}, se = S.sensors || {}, g = dgpu(), live = t && f.status === 'running' && !f.stale;
  const txt = (id, v) => { const e = $(id); if (e.textContent !== v) e.textContent = v; };
  txt('targetName', t ? t.name : 'No game selected');
  txt('targetSub', t ? (live ? `capturing · ${f.meta.runtime || 'frames'}` : f.status === 'error' ? 'capture error' : f.stale ? 'no frames (minimised?)' : 'starting capture') + (t.auto ? ' · auto' : '')
    : (INFO.settings.auto_detect ? 'auto-detect on' : 'auto-detect off'));
  const dc = 'dot ' + (t ? (live ? 'live' : 'warn') : ''); if ($('targetDot').className !== dc) $('targetDot').className = dc;
  const ct = se.cpu_temp, gt = se.gpu_temp, pw = se.power || {};
  setTs('fps', live ? n0(st.avg_fps) : '--');
  setTs('low', live ? n0(st.low1_fps) : '--');
  setTs('ft', live && st.avg_fps ? n2(1000 / st.avg_fps) + '<small>ms</small>' : '--');
  const cw = pw.cpu_w ?? S.snap.cpu.pkg_w;
  setTs('cpu', `${ct != null ? ct + '°' : n0(S.snap.cpu.total) + '%'}${cw != null ? `<small>${watts(cw)}</small>` : ''}`, ct >= 95 ? 'c-red' : ct >= 90 ? 'c-amb' : '');
  setTs('gpu', gpuOn(g) ? `${gt != null ? gt + '°' : n0(g.util) + '%'}${pw.gpu_w != null ? `<small>${watts(pw.gpu_w)}</small>` : ''}` : '<small style="margin:0">asleep</small>', gt >= 87 ? 'c-amb' : '');
  setTs('ram', n0(S.snap.mem.load) + '<small>%</small>', S.snap.mem.load >= 90 ? 'c-amb' : '');
  const p = NETMINI && NETMINI.ping;
  setTs('ping', p && p.n ? (p.now == null ? 'lost' : p.now + '<small>ms</small>') : '--', p && p.n && (p.now == null || p.now > 80) ? 'c-amb' : '');
  renderLockBtn();
}
function renderLockBtn() {
  const L = S.lock, locked = L.locked, btn = $('lockBtn');
  if (btn._locked !== undefined && btn._locked !== locked) { btn.classList.remove('sweep'); void btn.offsetWidth; btn.classList.add('sweep'); }
  btn._locked = locked;
  btn.classList.toggle('locked', locked); btn.classList.toggle('ready', !locked && !!S.target);
  const set = (e, v) => { if (e.textContent !== v) e.textContent = v; };
  set($('lockLabel'), locked ? 'Locked' : 'Lock game');
  set($('lockSub'), locked ? `${L.game.name} · ${hms(Date.now() / 1000 - L.started)}` : (S.target ? S.target.name : 'pick a game first'));
  const tt = locked ? 'Release the lock (Ctrl+Alt+U)' : 'Lock the selected game (Ctrl+Alt+L)'; if (btn.title !== tt) btn.title = tt;
}

// ================================================================== rail (live mini values + caution pips)
function railSet(k, txt, frac, pip, mcls) {
  const v = document.querySelector(`[data-rv="${k}"]`), m = document.querySelector(`[data-rm="${k}"]`), p = document.querySelector(`[data-rp="${k}"]`);
  if (v && v._t !== txt) { v.textContent = txt; v._t = txt; }
  if (m) {
    const c = 'm' + (mcls ? ' ' + mcls : '') + (frac == null ? ' none' : ''), bar = m.firstElementChild; if (m.className !== c) m.className = c;
    ease(m, frac == null ? 0 : clamp(frac, 0, 1), v => { bar.style.transform = `scaleX(${v.toFixed(4)})`; });
  }
  if (p) { const c = 'pip' + (pip ? ' ' + pip : ''); if (p.className !== c) p.className = c; }
}
function renderRail() {
  const s = S.snap, se = S.sensors || {}, g = dgpu(), pw = se.power || {}, st = S.frames.stats || {}, live = S.target && S.frames.status === 'running' && !S.frames.stale;
  const lvl = annLevel();
  railSet('overview', live ? `${n0(st.avg_fps)} fps · ${S.target.name}` : S.target ? S.target.name : 'no game', null, lvl);
  const ct = se.cpu_temp;
  railSet('cpu', joinOk(n0(s.cpu.total) + '%', ct != null ? ct + '°C' : '', watts(s.cpu.pkg_w)), s.cpu.total / 100, ct >= 95 ? 'red' : ct >= 90 ? 'amb' : '', ct >= 90 ? 'amb' : '');
  const thr = (se.gpu_limits || {}).throttle || [];
  railSet('gpu', !g.name ? 'not found' : gpuOn(g) ? joinOk(n0(g.util) + '%', se.gpu_temp != null ? se.gpu_temp + '°C' : '', watts(pw.gpu_w)) : 'asleep', gpuOn(g) ? (g.util || 0) / 100 : 0,
    thr.some(t => /thermal|slowdown/.test(t)) ? 'amb' : '');
  railSet('ram', `${n0(s.mem.load)}% · ${GB(s.mem.in_use ?? s.mem.used)} GB`, s.mem.load / 100, s.mem.load >= 95 ? 'red' : s.mem.load >= 88 ? 'amb' : '', s.mem.load >= 88 ? 'amb' : '');
  const r = s.disks.reduce((a, d) => a + d.read_mbps, 0), w = s.disks.reduce((a, d) => a + d.write_mbps, 0), busy = Math.max(0, ...s.disks.map(d => d.busy || 0));
  railSet('nvme', `R ${rate(r)} · W ${rate(w)}`, busy / 100, busy >= 80 ? 'amb' : '');
  const tot = sumW(pw), batt = onBattery();
  railSet('power', batt ? `battery ${(se.battery || {}).percent ?? '--'}% · ${watts(pw.total_w)}` : tot == null ? 'not reported' : `${watts(tot)} ${sumLabel(pw)}`, (tot || 0) / powerScale(), batt ? 'amb' : '');
  const p = NETMINI && NETMINI.ping;
  railSet('net', p && p.n ? `${p.now == null ? 'lost' : p.now + ' ms'} · ▼ ${rate(s.net.rx_mbps)}` : `▼ ${rate(s.net.rx_mbps)} ▲ ${rate(s.net.tx_mbps)}`, null,
    p && p.n && (p.now == null || p.now > 80) ? 'amb' : '');
  railSet('lock', S.lock.locked ? `locked · ${hms(Date.now() / 1000 - S.lock.started)}` : S.target ? 'ready' : 'no game selected', S.lock.locked ? 1 : 0, S.lock.locked ? 'grn' : '');
  railSet('frames', live ? `${n0(st.avg_fps)} fps · 1% ${n0(st.low1_fps)}` : S.target ? 'waiting for frames' : 'no game', live ? clamp(st.avg_fps / (primaryDisplay().hz || 60), 0, 1) : 0, '');
  const rec = S.rec || {};
  railSet('log', rec.active ? `REC ${hms(rec.seconds)} · ${rec.game}` : 'standby', rec.active ? 1 : 0, rec.active ? 'red' : '');
  const b = S.bench || {};
  railSet('bench', b.state === 'running' ? `run ${b.run || 1}/${b.runs || '?'} · ${(b.mode || '').toUpperCase()}` : b.state === 'done' ? 'result ready' : 'idle', null, b.state === 'running' ? 'wht' : '');
  railSet('settings', `sample ${INFO.settings.interval_ms} ms`, null, '');
  const set = (id, v, c) => { const e = $(id); if (e.textContent !== v) e.textContent = v; if (c !== undefined && e.className !== c) e.className = c; };
  const f = se.fans || {};
  $('sfFans').hidden = f.cpu == null && f.gpu == null; set('sfFan', `${f.cpu ?? '--'} / ${f.gpu ?? '--'} rpm`);
  set('sfState', S.lock.locked ? 'locked' : rec.active ? 'recording' : 'ready', S.lock.locked ? 'c-grn' : rec.active ? 'c-red' : '');
  const calm = isCalm(), ui = $('sfUi');
  if (ui.textContent !== (calm ? 'calm' : 'live')) { ui.textContent = calm ? 'calm' : 'live'; ui.className = calm ? 'c-cya' : ''; }
}

// ================================================================== annunciators
const ANN = [
  ['locked', 'Locked'], ['applock', 'App lock'], ['rec', 'Rec'],
  ['cpub', 'CPU bound'], ['gpub', 'GPU bound'], ['cap', 'Capped'],
  ['thermal', 'Thermal'], ['pwr', 'Power limit'], ['batt', 'Battery'], ['hz', 'Low Hz'], ['paging', 'Paging'], ['lag', 'Net lag'],
];
const ANN_TIP = {
  locked: 'Game Lock is on', applock: 'App lock is blocking new apps',
  rec: 'Black box is recording this session', cpub: 'Limiter: CPU busy ≥ 85% of each frame', gpub: 'Limiter: GPU busy ≥ 85% of each frame',
  cap: 'Frame rate held by a cap or VSync', thermal: 'CPU ≥ 95 °C or NVIDIA thermal slowdown', pwr: 'GPU at its power limit (NVML)',
  batt: 'On battery: much lower power limits', hz: 'Display below its highest refresh rate', paging: 'Hard page faults: RAM is being paged from disk',
  lag: 'Internet ping over 80 ms or lost',
};
function initAnn() {
  $('ann').innerHTML = ANN.map(([k, l]) => `<div class="an" id="an-${k}" title="${esc(ANN_TIP[k] || '')}">${k === 'rec' ? '<i class="rd"></i>' : ''}${l}</div>`).join('');
}
let ANN_STATE = {};
function annCompute() {
  const se = S.sensors || {}, ins = S.insight || {}, thr = (se.gpu_limits || {}).throttle || [], g = dgpu(), d = primaryDisplay();
  const fl = new Set((ins.flags || []).map(f => f.k + ':' + f.lvl));
  const p = NETMINI && NETMINI.ping;
  const hot = (se.cpu_temp ?? 0) >= 98 || thr.some(t => /hardware thermal|hardware slowdown/.test(t));
  return {
    locked: S.lock.locked ? 'grn' : '', applock: S.applock && S.applock.active ? 'grn' : '',
    rec: S.rec && S.rec.active ? 'rec' : '',
    cpub: ins.code === 'cpu' ? 'wht' : '', gpub: ins.code === 'gpu' ? 'wht' : '', cap: ins.code === 'cap' || ins.code === 'vsync' ? 'wht' : '',
    thermal: hot ? 'red' : ((se.cpu_temp ?? 0) >= 95 || thr.some(t => /thermal|slowdown/.test(t))) ? 'amb' : '',
    pwr: thr.some(t => /power/.test(t)) && (g.util || 0) >= 50 ? 'amb' : '',
    batt: onBattery() ? 'amb' : '', hz: d.hz && d.max_hz && d.hz < d.max_hz ? 'amb' : '',
    paging: (S.snap.mem.hard_faults_mbps || 0) > 5 ? 'amb' : '',
    lag: p && p.n && (p.now == null || p.now > 80) ? (p.now == null || p.now > 150 ? 'red' : 'amb') : '',
  };
}
function annLevel() {
  const v = Object.entries(ANN_STATE).filter(([k]) => !['locked', 'applock', 'rec', 'cpub', 'gpub', 'cap'].includes(k)).map(([, x]) => x);
  return v.includes('red') ? 'red' : v.includes('amb') ? 'amb' : '';
}
function renderAnn() {
  ANN_STATE = annCompute();
  for (const [k] of ANN) {
    const el = $('an-' + k), v = ANN_STATE[k];
    const cls = 'an' + (v ? ' on-' + v : '');
    if (el.className !== cls) el.className = cls;
  }
}

// ================================================================== lock control
$('lockBtn').addEventListener('click', () => doLockToggle());
async function doLockToggle() {
  if (!S) return;
  if (S.lock.locked) { await api('/api/unlock', {}); toast('Lock released'); return; }
  if (!S.target) { toast('Pick a game first'); showTab('lock'); return; }
  const al = S.applock_cfg || {};
  if (al.enabled) {   // ask whether to close apps that are already open
    const plan = await api('/api/applock/plan');
    const apps = (plan.apps || []);
    if (apps.length) {
      modal(`<h2>App lock is armed</h2><p class="hint">New apps will be blocked while you play. These apps are already open and are not on your allowed list${al.dry_run ? ' (dry run: nothing will actually close)' : ''}:</p>
        <div class="table-wrap" style="max-height:260px"><table class="tbl"><tbody>${apps.map(a => `<tr><td><b>${esc(a.name)}</b>${a.pids.length > 1 ? ' ×' + a.pids.length : ''}</td><td class="note">${esc(a.windows[0] || a.path)}</td></tr>`).join('')}</tbody></table></div>
        <p class="hint">Closing asks each window to close first (so apps can save), then ends what is left after 4 seconds. Unsaved work in them may be lost.</p>
        <div class="row"><button class="btn primary" id="mClose">Lock and close them</button><button class="btn" id="mKeep">Lock, keep them open</button><button class="btn ghost" id="mCancel">Cancel</button></div>`);
      $('mCancel').onclick = closeModal;
      $('mKeep').onclick = () => { closeModal(); lockNow(false); };
      $('mClose').onclick = () => { closeModal(); lockNow(true); };
      return;
    }
  }
  lockNow(false);
}
async function lockNow(closeRunning) {
  const r = await api('/api/lock', { pid: S.target.pid, limit: [...SEL], opts: OPTS, close_running: closeRunning });
  toast(r.ok ? 'Game locked' : ('Lock failed: ' + (r.error || '?')));
}
function initRate() {
  const v = INFO.settings.interval_ms;
  $('rate2').value = v; $('rate2Out').textContent = v + ' ms';
  $('rate2').addEventListener('input', e => { $('rate2Out').textContent = e.target.value + ' ms'; });
  $('rate2').addEventListener('change', e => { INFO.settings.interval_ms = +e.target.value; api('/api/settings', { interval_ms: +e.target.value }); });
  $('lowFx').checked = LOWFX;
  $('lowFx').onchange = e => { LOWFX = e.target.checked; store.set('gl_lowfx', LOWFX); document.body.classList.toggle('lowfx', LOWFX); };
  $('calmOn').checked = CALM_ON;
  $('calmOn').onchange = e => { CALM_ON = e.target.checked; store.set('gl_calm', CALM_ON); kick(); };
}

// ================================================================== small polls shared by pages
let NETMINI = null, extrasBusy = false;
async function pollExtras() {
  if (extrasBusy || document.hidden || !INFO) return;
  extrasBusy = true;
  try {
    try { NETMINI = await api('/api/net/mini'); } catch (e) {}   // ping for the top strip and the NET LAG light
  } finally { extrasBusy = false; }
}
let PRE = null, preBusy = false;
async function loadPreflight(force) {
  if (preBusy || !INFO) return; preBusy = true;
  try { PRE = await api('/api/preflight' + (force ? '?f=1' : '')); renderPreflight(); } catch (e) {} finally { preBusy = false; }
}
