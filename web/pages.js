'use strict';
/* Lock (arming sequence + app lock), Frames & latency (scope, limiter, distribution, pipeline), Benchmark, Settings. */

// ================================================================== LOCK page
const OPTDEF = [
  { k: 'game_priority', label: 'Game CPU priority', type: 'select', ch: [['high', 'High'], ['above_normal', 'Above normal'], ['none', 'Leave as is']],
    d: 'The game\'s threads get scheduled ahead of normal apps. Never Realtime, which can starve input and audio.' },
  { k: 'game_qos', label: 'Full speed when Alt+Tabbed', type: 'bool',
    d: 'Turns power throttling off for the game and keeps its timer-resolution requests while its window is in the background.' },
  { k: 'bg_priority', label: 'Ticked apps: priority', type: 'select', ch: [['below_normal', 'Below normal'], ['idle', 'Idle (strongest)'], ['none', 'Leave as is']],
    d: 'Lower priority means they only run when the game leaves CPU time free.' },
  { k: 'bg_ecoqos', label: 'Ticked apps: EcoQoS', type: 'bool', d: 'Windows runs them at efficient, lower clocks.' },
  { k: 'bg_memlow', label: 'Ticked apps: low memory priority', type: 'bool', d: 'Their memory is trimmed first when RAM runs short, so the game keeps its working set.' },
  { k: 'bg_ecores', label: 'Ticked apps: move to E-cores', type: 'bool', d: 'Pins them to the efficiency cores so the P-cores are left for the game. Only on CPUs that have both kinds of core.' },
  { k: 'power_plan', label: 'High / Ultimate performance power plan', type: 'bool', d: 'Restored to your current plan on unlock.' },
  { k: 'gpu_pref', label: 'Set "High performance" GPU for the game', type: 'bool', d: 'Windows graphics setting. Takes effect the next time the game starts. Restored on unlock.' },
  { k: 'auto_unlock', label: 'Unlock when the game closes', type: 'bool', d: '' },
  { k: 'reapply', label: 'Keep enforcing while locked', type: 'bool', d: 'Limits new copies of ticked apps and re-applies the game priority if something resets it.' },
];
function initOpts() {
  const hybrid = INFO.cores.some(c => c.cls === 'E');
  $('opts').innerHTML = OPTDEF.filter(o => o.k !== 'bg_ecores' || hybrid).map(o => o.type === 'bool'
    ? `<label class="opt"><span class="switch"><input type="checkbox" data-k="${o.k}" ${OPTS[o.k] ? 'checked' : ''}><span></span></span><span>${o.label}</span>${o.d ? `<span class="d">${o.d}</span>` : ''}</label>`
    : `<div class="opt"><select data-k="${o.k}">${o.ch.map(([v, l]) => `<option value="${v}" ${OPTS[o.k] === v ? 'selected' : ''}>${l}</option>`).join('')}</select><span>${o.label}</span><span class="d">${o.d}</span></div>`
  ).join('');
  $('opts').addEventListener('change', e => {
    const k = e.target.dataset.k; if (!k) return;
    OPTS[k] = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    renderArm();
  });
  $('autoDetect').checked = !!INFO.settings.auto_detect;
  $('autoDetect').addEventListener('change', e => { INFO.settings.auto_detect = e.target.checked; api('/api/settings', { auto_detect: e.target.checked }); });
  $('pickBtn').addEventListener('click', () => { const v = +$('windowPick').value; if (v) selectGame(v); });
  $('selSuggested').addEventListener('click', () => { SEL = new Set(PROCS.competitors.filter(c => c.suggested).map(c => c.key)); renderComp(); renderArm(); });
  $('selNone').addEventListener('click', () => { SEL.clear(); renderComp(); renderArm(); });
  $('showProtected').checked = store.get('gl_showprot', false);
  $('showProtected').addEventListener('change', e => { store.set('gl_showprot', e.target.checked); renderComp(); });
  $('compTable').addEventListener('change', e => {
    const k = e.target.dataset.key; if (!k) return;
    e.target.checked ? SEL.add(k) : SEL.delete(k);
    renderArm();
  });
  $('pfRefresh').onclick = () => { PRE = null; loadPreflight(true); toast('Re-checking'); };
}
async function selectGame(pid) {
  const r = await api('/api/target', { pid });
  if (!r.ok) toast(r.error || 'Could not select');
  loadProcs();
}
let procBusy = false;
async function loadProcs() {
  if (procBusy || !INFO) return; procBusy = true;
  try { PROCS = await api('/api/processes' + (S && S.target ? '?game=' + S.target.pid : '')); } catch (e) {}
  procBusy = false;
  syncSelection();
  if (TAB === 'lock') { renderCands(); renderComp(); renderArm(); }
  onProcs();
}
function syncSelection() {
  const game = S && S.target ? S.target.name.toLowerCase() : null;
  if (game === SEL_GAME) return;
  SEL_GAME = game;
  const saved = game && INFO.settings.limit && INFO.settings.limit[game];
  SEL = new Set(saved && saved.length ? saved : PROCS.competitors.filter(c => c.suggested).map(c => c.key));
}
function renderCands() {
  const tgt = S && S.target;
  const c = PROCS.candidates || [];
  $('candidates').innerHTML = c.length ? c.slice(0, 4).map(x => `
    <button class="cand ${tgt && tgt.pid === x.pid ? 'sel' : ''}" data-pid="${x.pid}">
      <div><div class="nm">${esc(x.name)}</div><div class="sub">${esc(x.title || '')}${x.reasons.length ? ' · ' + esc(x.reasons.join(', ')) : ''}</div></div>
      <div class="score">GPU ${n1(x.gpu3d)}%</div>
    </button>`).join('') : '<div class="empty">No running game detected yet. Start your game, or choose its window below.</div>';
  $('candidates').querySelectorAll('.cand').forEach(b => b.onclick = () => selectGame(+b.dataset.pid));
  const sel = $('windowPick'), cur = sel.value;
  const opts = (PROCS.windows || []).map(w => `<option value="${w.pid}">${esc(w.name)} — ${esc((w.title || '').slice(0, 60))}</option>`).join('');
  if (sel._last !== opts) { sel.innerHTML = '<option value="">Choose a window manually…</option>' + opts; sel.value = cur; sel._last = opts; }
  $('targetInfo').innerHTML = tgt ? `<span class="lbl">Selected</span> <b>${esc(tgt.name)}</b> <span class="c-dim">PID ${tgt.pid}</span>${tgt.path ? '<br><span class="c-dim" style="font-size:11.5px">' + esc(tgt.path) + '</span>' : ''}
    <button class="btn ghost sm" id="clearTarget" style="margin-left:8px">Clear</button>` : '';
  const ct = $('clearTarget'); if (ct) ct.onclick = () => api('/api/target', {}).then(loadProcs);
}
function catTag(c) {
  if (c.limited) return '<span class="tag limited">limited</span>';
  if (c.category === 'anti-cheat') return '<span class="tag anti">anti-cheat</span>';
  if (c.protected) return `<span class="tag prot">${esc(c.category)}</span>`;
  if (c.category === 'caution') return '<span class="tag caution">caution</span>';
  return `<span class="tag">${esc(c.category)}</span>`;
}
function renderComp() {
  const show = $('showProtected').checked;
  const rows = (PROCS.competitors || []).filter(c => show || !c.protected).slice(0, 120);
  const locked = S && S.lock.locked;
  $('compTable').querySelector('tbody').innerHTML = rows.map(c => `
    <tr class="${c.protected ? 'prot' : ''}">
      <td>${c.protected ? '<span class="c-dim">—</span>' : `<input type="checkbox" data-key="${esc(c.key)}" ${SEL.has(c.key) ? 'checked' : ''} ${locked ? 'disabled' : ''}>`}</td>
      <td>${esc(c.name)}${c.count > 1 ? ` <span class="c-dim">×${c.count}</span>` : ''}</td>
      <td>${catTag(c)}</td>
      <td class="n">${n1(c.cpu)}%</td><td class="n">${n1(c.gpu)}%</td>
      <td class="n">${c.mem ? (c.mem / 1048576).toFixed(0) + ' MB' : '--'}</td>
      <td class="n">${rate(c.io_mbps)}</td>
      <td class="note">${esc(c.note || (c.suggested ? 'suggested: using resources' : ''))}</td>
    </tr>`).join('') || '<tr><td colspan="8" class="empty">Loading…</td></tr>';
}
function renderArm() {
  if (!S || !INFO) return;
  const L = S.lock, locked = L.locked, al = alCfg(), o = OPTS;
  const pr = { high: 'High', above_normal: 'Above normal', none: 'unchanged' };
  const bg = { below_normal: 'Below normal', idle: 'Idle', none: 'priority unchanged' };
  const bgFx = [bg[o.bg_priority], o.bg_ecoqos && 'EcoQoS', o.bg_memlow && 'low mem priority', o.bg_ecores && INFO.cores.some(c => c.cls === 'E') && 'E-cores'].filter(Boolean).join(' · ');
  const n = locked ? L.limited_count : SEL.size;
  const items = [
    ['Game priority', S.target ? S.target.name : 'no game', pr[o.game_priority] || '--', o.game_priority !== 'none'],
    ['Alt+Tab full speed', 'power throttling off, timer kept', o.game_qos ? 'on' : 'off', !!o.game_qos],
    [`${n} background app${n === 1 ? '' : 's'}`, locked ? (L.limit_names || []).slice(0, 4).join(', ') : [...SEL].slice(0, 4).join(', ') || 'none ticked', n ? bgFx : 'none', n > 0],
    ['Power plan', locked && L.power ? 'switched' : 'High / Ultimate while locked', o.power_plan ? 'performance' : 'unchanged', !!o.power_plan],
    ['GPU preference', 'Windows graphics setting', o.gpu_pref ? 'high perf.' : 'unchanged', !!o.gpu_pref],
    ['App lock', al.enabled ? 'blocks new apps' : 'new apps allowed', al.enabled ? (al.dry_run ? 'dry run' : 'armed') : 'off', !!al.enabled],
    ['Black box', 'records the session', INFO.settings.record === false ? 'off' : 'records', INFO.settings.record !== false],
    ['Auto-unlock', 'when the game closes', o.auto_unlock ? 'on' : 'off', !!o.auto_unlock],
  ];
  const h = items.map(([t, s, to, on], i) => `<div class="arm-i ${on ? '' : 'off'}"><span><b>${esc(t)}</b> <span class="c-dim">${esc(s)}</span></span><span class="to">${locked && on ? '✓ ' : ''}${esc(to)}</span></div>`).join('');
  if ($('armList')._h !== h) { $('armList').innerHTML = h; $('armList')._h = h; }
  $('armState').innerHTML = locked ? '<span class="c-grn">locked</span>' : S.target ? 'ready' : 'select a game';
  $('armPnl').classList.toggle('lit', locked);
}
function renderLock() {
  const L = S.lock;
  $('lockLog').textContent = (L.log || []).map(l => new Date(l.t * 1000).toLocaleTimeString() + '  ' + l.msg).join('\n') || 'Not locked.';
  const el = $('lockLog'); el.scrollTop = el.scrollHeight;
  kpis($('lockKpis'), [['Game', S.target ? esc(S.target.name) : '--'], ['State', L.locked ? 'locked' : 'not locked', L.locked ? 'c-grn' : ''],
    ['Limited apps', L.locked ? L.limited_count : '--'], ['Locked for', L.locked ? hms(Date.now() / 1000 - L.started) : '--']]);
  renderArm();
}
function renderLockPage() { renderLock(); renderAppLock(); }

// ---- app lock
function alCfg() { return S && S.applock_cfg ? S.applock_cfg : (INFO.settings.applock || {}); }
function initAppLock() {
  $('alOn').onchange = e => api('/api/applock/settings', { enabled: e.target.checked }).then(() => toast(e.target.checked ? 'App lock arms with the next lock' : 'App lock off'));
  $('alDry').onchange = e => api('/api/applock/settings', { dry_run: e.target.checked });
  $('alAddBtn').onclick = () => {
    const v = $('alAdd').value.trim(); if (!v) return;
    const allow = (alCfg().allow || []).slice();
    allow.push({ name: v.replace(/^.*[\\/](?=[^\\/]+[\\/]?$)/, '').replace(/[\\/]$/, '') || v, match: [v.toLowerCase().endsWith('.exe') ? v : (v.endsWith('\\') ? v : v + '\\')] });
    api('/api/applock/settings', { allow }).then(() => { $('alAdd').value = ''; toast('Allowed: ' + v); });
  };
  $('alReset').onclick = () => api('/api/applock/settings', { reset_allow: true }).then(() => toast('Allowed apps reset'));
  $('alPreview').onclick = async () => {
    const r = await api('/api/applock/plan');
    if (!r.ok) { toast(r.error); return; }
    modal(`<h2>What app lock would close right now</h2><p class="hint">Only used if you choose “close them” when locking. Everything not listed (Windows, drivers, security, anti-cheat, audio, input, Store apps, your allowed apps and the game) stays.</p>
      ${r.apps.length ? `<div class="table-wrap" style="max-height:320px"><table class="tbl"><tbody>${r.apps.map(a => `<tr><td><b>${esc(a.name)}</b>${a.pids.length > 1 ? ' ×' + a.pids.length : ''}</td><td class="note">${esc(a.windows[0] || a.path)}</td></tr>`).join('')}</tbody></table></div>` : '<p>Nothing: all open apps are allowed or protected.</p>'}
      <div class="row"><button class="btn" id="mOk">OK</button></div>`);
    $('mOk').onclick = closeModal;
  };
}
function renderAppLock() {
  const c = alCfg(), a = S.applock || {};
  if (document.activeElement !== $('alOn')) $('alOn').checked = !!c.enabled;
  if (document.activeElement !== $('alDry')) $('alDry').checked = !!c.dry_run;
  const chips = (c.allow || []).map((e, i) => `<span class="chip">${esc(e.name)} <small>${esc((e.match || []).slice(0, 2).join(', '))}</small><button data-rm="${i}" title="remove">×</button></span>`).join('')
    + '<span class="chip sys">the game &amp; its folder <small>always</small></span>';
  if ($('alAllow')._last !== chips) { $('alAllow').innerHTML = chips; $('alAllow')._last = chips;
    $('alAllow').querySelectorAll('[data-rm]').forEach(b => b.onclick = () => { const allow = (alCfg().allow || []).filter((_, i) => i !== +b.dataset.rm); api('/api/applock/settings', { allow }); }); }
  $('alLog').textContent = (a.log || []).map(l => new Date(l.t * 1000).toLocaleTimeString() + '  ' + l.msg).join('\n') || (c.enabled ? 'Armed: starts when you engage the lock.' : 'App lock is off.');
}

// ================================================================== FRAMES & LATENCY
let lastGraphKey = '';
function renderFrames() {
  const f = S.frames, st = f.stats || {}, disp = primaryDisplay();
  const hz = disp.hz || 60, frameMs = 1000 / hz, live = S.target && f.status === 'running' && !f.stale;
  let status;
  if (!f.available) status = '<span class="tag bad">missing</span><span class="bad">PresentMon missing from tools/presentmon.</span>';
  else if (!S.target) status = '<span class="tag">standby</span>Pick a game on the Lock page (or start one with auto-detect on) to see frame timing.';
  else if (f.status === 'error') status = `<span class="tag bad">error</span><span class="bad">Frame capture error: ${esc(f.error)}</span>`;
  else if (f.status === 'starting') status = `<span class="tag caution">starting</span>Starting PresentMon for <b>${esc(S.target.name)}</b>…`;
  else if (f.stale) status = `<span class="tag caution">no frames</span><b>${esc(S.target.name)}</b> has not presented a frame for 2 s (minimised or loading?).`;
  else status = `<span class="tag good">live</span>Capturing <b>${esc(S.target.name)}</b> · ${esc(f.meta.runtime || '')} · ${esc(f.meta.mode || '')} · window ${INFO.settings.frame_window_s || 10} s · source: Intel PresentMon (ETW, measured)`;
  if ($('pmStatus')._h !== status) { $('pmStatus').innerHTML = status; $('pmStatus')._h = status; }
  const ft = st.avg_fps ? 1000 / st.avg_fps : null;
  const tile = (k, v, unit, s, cls) => `<div class="tile"><div class="k">${k}</div><div class="v ${cls || ''}">${v}<small>${unit}</small></div><div class="s">${s}</div></div>`;
  $('frameTiles').innerHTML = [
    tile('Average FPS', n0(st.avg_fps), '', 'frames ÷ time'),
    tile('1% low', n0(st.low1_fps), 'fps', 'mean of slowest 1%'),
    tile('0.1% low', n0(st.low01_fps), 'fps', 'mean of slowest 0.1%'),
    tile('p99 frame', n1(st.p99_ms), 'ms', `median ${n1(st.p50_ms)} · σ ${n2(st.ft_std_ms)}`),
    tile('CPU busy', n1(st.cpu_busy_ms), 'ms', `frame incl. wait ${n1(st.cpu_ms)} ms`),
    tile('GPU busy', n1(st.gpu_busy_ms ?? st.gpu_ms), 'ms', ft && (st.gpu_busy_ms ?? st.gpu_ms) ? `${n0(100 * (st.gpu_busy_ms ?? st.gpu_ms) / ft)}% of each frame` : ''),
    tile('Displayed FPS', n0(st.displayed_fps), '', `display ${hz} Hz`),
    tile('Stutters', n0(st.stutters), '', '> 2× median frame time', st.stutters > 5 ? 'c-amb' : ''),
  ].join('');
  const key = (f.graph.ft || []).length + ':' + (f.graph.ft || []).slice(-3).join(',');
  if (!SCOPE) SCOPE = new Scope($('ftCanvas'), 'frames');
  if (key !== lastGraphKey || distSize !== RESIZE_N) { lastGraphKey = key; distSize = RESIZE_N; SCOPE.feed(f.graph, frameMs); drawDist(f.graph.ft || [], frameMs, st); }
  renderMeas(frameMs, st);
  renderFrLimiter(st, frameMs, live);
  renderPipeline(st, disp, frameMs);
  renderDisplay(disp, f.meta);
  renderInput();
}
function niceDiv(max) { for (const d of [0.25, 0.5, 1, 2, 2.5, 5, 10, 20, 25, 50]) if (d * 8 >= max) return d; return 100; }
/* The scope is a running strip: frames arrive in bundles with every data update, the trace moves on evenly at the
   game's own pace. Persistence = where frames keep landing glows (a band behind the trace). */
const SCOPE_N = 360;
class Scope {
  constructor(canvas, tab) { this.c = canvas; this.b = { ft: [], cpu: [], gpu: [] }; this.head = 0; this.v = 0; this.max = 0; this.div = 0; this.heat = []; this.dirty = true; anim(tab, this); }
  /* Append what is new: find the end of what we have inside the new bundle. */
  feed(g, frameMs) {
    const b = this.b, ft = g.ft || [], n = ft.length, K = 6; let from = -1;
    if (b.ft.length >= K && n >= K) for (let e = n; e >= K && from < 0; e--) { let k = 0; while (k < K && ft[e - 1 - k] === b.ft[b.ft.length - 1 - k]) k++; if (k === K) from = e; }
    if (from < 0) { b.ft = ft.slice(); b.cpu = (g.cpu || []).slice(); b.gpu = (g.gpu || []).slice(); this.head = n; this.v = 0; }
    else if (from < n) { b.ft.push(...ft.slice(from)); b.cpu.push(...(g.cpu || []).slice(from)); b.gpu.push(...(g.gpu || []).slice(from)); }
    const cut = b.ft.length - 1500; if (cut > 0) { b.ft.splice(0, cut); b.cpu.splice(0, cut); b.gpu.splice(0, cut); this.head -= cut; }
    const w = b.ft.slice(-SCOPE_N * 2), srt = w.slice().sort((x, y) => x - y), p99 = srt[Math.floor(srt.length * 0.99)] || frameMs, worst = srt[srt.length - 1] || 0;
    this.med = srt[srt.length >> 1] || frameMs; this.ms = frameMs;
    const div = niceDiv(Math.max(p99 * 1.5, this.med * 2.2, Math.min(worst * 1.1, p99 * 4), frameMs < p99 * 3 ? frameMs * 1.25 : 0, 4)), now = performance.now();   // fit the data, keep the refresh line if it is near
    if (div >= this.div || !this.div) { this.div = div; this.big = now; } else if (now - this.big > 4000) { this.div = div; this.big = now; }   // zoom in only after a calm while
    const bins = new Array(80).fill(0); for (const v of w) bins[Math.min(79, Math.floor(v / (this.div * 8) * 80))]++;
    const top = Math.max(1, ...bins); this.heat = bins.map((x, k) => (x * 2 + (bins[k - 1] || 0) + (bins[k + 1] || 0)) / 4 / top);
    this.dirty = true;
  }
  draw(dt) {
    const b = this.b, len = b.ft.length, lag = len - this.head, goal = this.div * 8 || 16;
    if (!this.max || CALM) this.max = goal; else if (Math.abs(goal - this.max) > goal * 0.002) { this.max = lerp(this.max, goal, approach(dt, 7)); this.dirty = true; } else this.max = goal;
    if (CALM || lag > SCOPE_N * 2) { this.head = len; this.v = 0; }
    else { this.v += (lag / 0.8 - this.v) * Math.min(1, dt * 2.5); this.head = Math.min(len, this.head + Math.max(0, this.v) * dt); }   // follows the arrivals without copying their steps
    if (lag < 0.5 && !this.dirty && !this.c._resized) return 0;
    this.dirty = false; this.c._resized = false; this.paint(); return CALM || len < 2 ? 0 : 2;
  }
  grid(w, h, L, R, T, B) {
    const dpr = Math.min(2, window.devicePixelRatio || 1), key = [w, h, dpr].join();
    if (this.gk === key) return this.gc; this.gk = key;
    const cv = this.gc = document.createElement('canvas'); cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    const x = cv.getContext('2d'); x.setTransform(dpr, 0, 0, dpr, 0, 0); x.fillStyle = '#090a0a'; x.fillRect(L, T, R - L, B - T);
    x.strokeStyle = 'rgba(255,255,255,.06)'; x.beginPath();
    for (let i = 0; i <= 10; i++) { const p = Math.round(L + (R - L) * i / 10) + 0.5; x.moveTo(p, T); x.lineTo(p, B); }
    for (let i = 0; i <= 8; i++) { const p = Math.round(T + (B - T) * i / 8) + 0.5; x.moveTo(L, p); x.lineTo(R, p); }
    x.stroke(); return cv;
  }
  paint() {
    const [ctx, w, h] = sizeCanvas(this.c), b = this.b, L = 48, R = w - 14, T = 34, B = h - 14, max = this.max, n = b.ft.length;
    const Y = v => B - Math.min(1, v / max) * (B - T), step = (R - L) / (SCOPE_N - 1), X = i => R - (this.head - 1 - i) * step;
    ctx.clearRect(0, 0, w, h); ctx.drawImage(this.grid(w, h, L, R, T, B), 0, 0, w, h);
    ctx.fillStyle = COL.ink3; ctx.font = FONT(500, 11.5); for (let i = 0; i <= 8; i += 2) tnum(ctx, String(this.div * i), L - 8, B - (B - T) * i / 8 + 4, 'right');
    ctx.font = FONT(600, 12); ctx.fillText('ms', L - 24, 20);
    ctx.fillStyle = COL.ink3; ctx.font = FONT(500, 12); ctx.fillText(n < 2 ? 'No frames yet' : `last ${SCOPE_N} frames`, L, 20);
    const ms = this.ms || 16.7, over = ms > this.div * 8;
    ctx.fillStyle = COL.mag; ctx.textAlign = 'right'; ctx.fillText(`${over ? '▲ ' : ''}one refresh at ${Math.round(1000 / ms)} Hz = ${n2(ms)} ms`, R, 20); ctx.textAlign = 'left';
    ctx.save(); ctx.beginPath(); ctx.rect(L, T, R - L, B - T); ctx.clip();
    if ($('showPers').checked && !LOWFX && n > 1) { const bh = (B - T) / 80; ctx.fillStyle = COL.grn; this.heat.forEach((a, k) => { if (a > 0.01) { ctx.globalAlpha = 0.17 * Math.sqrt(a); ctx.fillRect(L, B - (k + 1) * bh, R - L, bh + 0.5); } }); ctx.globalAlpha = 1; }
    if (!over) { ctx.setLineDash([6, 5]); ctx.strokeStyle = COL.mag; ctx.lineWidth = 1; ctx.beginPath(); ctx.moveTo(L, Y(ms)); ctx.lineTo(R, Y(ms)); ctx.stroke(); ctx.setLineDash([]); }
    const i0 = Math.max(0, Math.floor(this.head - SCOPE_N) - 1), i1 = Math.min(n - 1, Math.ceil(this.head));
    const line = (d, col, lw, al) => { ctx.beginPath(); let on = false; for (let i = i0; i <= i1; i++) { const v = d[i]; if (v == null) { on = false; continue; } on ? ctx.lineTo(X(i), Y(v)) : (ctx.moveTo(X(i), Y(v)), on = true); } ctx.globalAlpha = al; ctx.strokeStyle = col; ctx.lineWidth = lw; ctx.lineJoin = 'round'; ctx.stroke(); ctx.globalAlpha = 1; };
    if (n > 1) {
      if ($('showGpu').checked) line(b.gpu, COL.cya, 1.1, 0.7);
      if ($('showCpu').checked) line(b.cpu, COL.ink2, 1.1, 0.55);
      line(b.ft, COL.grn, 1.6, 1);
      ctx.fillStyle = COL.red; for (let i = i0; i <= i1; i++) if (b.ft[i] > 2 * this.med && b.ft[i] > 8) { ctx.beginPath(); ctx.arc(X(i), Y(b.ft[i]), 3.2, 0, 7); ctx.fill(); }
    }
    ctx.restore();
  }
}
let SCOPE = null, distSize = -1;
function renderMeas(frameMs, st) {
  const ftm = st.avg_fps ? 1000 / st.avg_fps : null, gb = st.gpu_busy_ms ?? st.gpu_ms;
  const meas = [[COL.grn, 'Frame time', ftm != null ? n2(ftm) + '<small>ms</small>' : '--', `p99 ${n1(st.p99_ms)} · max ${n1(st.max_ms)}`],
    [COL.cya, 'GPU busy', n2(gb) + '<small>ms</small>', ftm && gb ? n0(100 * gb / ftm) + '% of frame' : ''],
    [COL.ink2, 'CPU busy', n2(st.cpu_busy_ms) + '<small>ms</small>', ftm && st.cpu_busy_ms ? n0(100 * st.cpu_busy_ms / ftm) + '% of frame' : ''],
    [COL.mag, 'Refresh', Math.round(1000 / frameMs) + '<small>Hz</small>', n2(frameMs) + ' ms per refresh']];
  const h = meas.map(([c2, l, v, s]) => `<div><span class="ch"><i style="background:${c2}"></i>${l}</span><span class="rd-s">${v}</span><span class="note-s">${s}</span></div>`).join('');
  if ($('scopeMeas')._h !== h) { $('scopeMeas').innerHTML = h; $('scopeMeas')._h = h; }
}
function drawDist(ft, frameMs, st) {
  const c = $('distCanvas'), [ctx, w, h] = sizeCanvas(c);
  ctx.clearRect(0, 0, w, h);
  if (ft.length < 10) { ctx.fillStyle = COL.ink3; ctx.font = FONT(500, 13); ctx.fillText('No frames yet', 8, 24); $('distNote').textContent = ''; return; }
  const srt = [...ft].sort((a, b) => a - b), p995 = srt[Math.floor(srt.length * 0.995)], hi = Math.max(p995 * 1.25, srt[srt.length >> 1] * 2, frameMs < p995 * 2.5 ? frameMs * 1.2 : 0);
  const nb = 48, bw = hi / nb, bins = new Array(nb).fill(0);
  for (const v of ft) bins[Math.min(nb - 1, Math.floor(v / bw))]++;
  const mx = Math.max(...bins), left = 4, right = w - 4, bottom = h - 18, top = 8, colW = (right - left) / nb, segs = 18, segH = (bottom - top) / segs;
  for (let i = 0; i < nb; i++) {
    const lit = Math.round(bins[i] / mx * segs), x = left + i * colW, v = (i + 0.5) * bw;
    for (let k = 0; k < segs; k++) {
      const y = bottom - (k + 1) * segH;
      ctx.fillStyle = k < lit ? (v > frameMs * 2 ? COL.red : v > frameMs * 1.25 ? COL.amb : COL.ink) : '#19191c';
      ctx.fillRect(x + 1, y + 1, colW - 2, segH - 2);
    }
  }
  const X = v => left + v / hi * (right - left);
  const mark = (v, col, lbl, dy) => { if (v == null || v > hi) return; ctx.strokeStyle = col; ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(Math.round(X(v)) + 0.5, top); ctx.lineTo(Math.round(X(v)) + 0.5, bottom); ctx.stroke(); ctx.setLineDash([]); ctx.fillStyle = col; ctx.font = FONT(600, 12, true); const lw = ctx.measureText(lbl).width; ctx.fillStyle = COL.bg1; ctx.fillRect(X(v) + 3, top + (dy || 0), lw + 6, 15); ctx.fillStyle = col; ctx.fillText(lbl, X(v) + 6, top + 12 + (dy || 0)); };
  mark(frameMs, COL.mag, `${Math.round(1000 / frameMs)} Hz`);
  mark(srt[Math.floor(srt.length / 2)], COL.ink, 'median', 17);
  mark(srt[Math.floor(srt.length * 0.99)], COL.amb, 'p99', 34);
  ctx.fillStyle = COL.ink3; ctx.font = FONT(500, 11.5);
  for (let k = 0; k <= 4; k++) { const v = hi * k / 4; ctx.textAlign = k === 0 ? 'left' : k === 4 ? 'right' : 'center'; ctx.fillText(n1(v) + ' ms', X(v), h - 4); }
  ctx.textAlign = 'left';
  $('distNote').textContent = `last ${ft.length} frames · ${(100 * ft.filter(v => v <= frameMs).length / ft.length).toFixed(0)}% within one refresh`;
}
function renderFrLimiter(st, frameMs, live) {
  const el = $('frLimiter');
  const ft = st.avg_fps ? 1000 / st.avg_fps : null, gb = st.gpu_busy_ms ?? st.gpu_ms, cb = st.cpu_busy_ms;
  const bar = (lbl, v, col) => {
    const f = ft && v != null ? clamp(v / ft, 0, 1.2) : 0, r = ft ? clamp(frameMs / ft, 0, 1.2) : null;
    return `<div class="lbl" style="margin-top:12px;display:flex;justify-content:space-between"><span>${lbl}</span><span class="num" style="color:var(--ink)">${v != null ? n2(v) + ' ms' : '--'}${ft && v != null ? ` · ${n0(100 * v / ft)}%` : ''}</span></div>
      <div style="position:relative;height:12px;margin-top:5px;background:#141416;border:1px solid var(--hair)"><i data-g="${lbl}" data-css="width" data-to="${Math.min(1, f).toFixed(4)}" style="position:absolute;left:0;top:0;bottom:0;background:${col}"></i>
      ${r != null && r <= 1.2 ? `<i style="position:absolute;top:-3px;bottom:-3px;width:2px;left:calc(${Math.min(100, r * 100)}% - 1px);background:var(--mag)"></i>` : ''}</div>`;
  };
  const host = el.firstElementChild ? el : (el.innerHTML = '<div id="frLimA"></div><div id="frLimB"></div>', el);
  renderLimiter($('frLimA'), false);
  const b = `<div style="margin-top:6px">${bar('GPU busy per frame', live ? gb : null, COL.cya)}${bar('CPU busy per frame', live ? cb : null, COL.ink)}</div>
    <p class="foot">Bars: busy time as a share of the average frame (${ft ? n2(ft) + ' ms' : '--'}). Magenta: one refresh interval. A side near 100% is the limit; both low means a cap, VSync or the game's own pacing.</p>`;
  if ($('frLimB')._h !== b) { $('frLimB').innerHTML = b; $('frLimB')._h = b; glide($('frLimB')); }
  return host;
}
function renderPipeline(st, disp, frameMs) {
  const mouse = (S.input.mice || []).find(m => m.hz) || null;
  const inputMs = st.input_ms ?? st.click_ms;
  // PresentMon 2.6 default CSV gives MsUntilDisplayed (Present() call -> scanout);
  // --v2_metrics gives DisplayLatency (frame CPU start -> scanout). Label whichever we got.
  const dcol = (S.frames.cols || {}).disp_lat || '';
  const fromStart = /^(Ms)?DisplayLatency$/i.test(dcol);
  const dispLbl = fromStart ? 'Render + present → scanout' : 'Present() → scanout';
  const preLbl = fromStart ? 'Input → game frame start' : 'Input → game calls Present()';
  const parts = [];
  parts.push({ k: 'Mouse internals', v: null, st: 'unavailable', src: 'Sensor, MCU and wireless link delay inside the mouse are not visible to the PC. Needs an external tester (NVIDIA LDAT / Reflex Latency Analyzer).' });
  parts.push({ k: 'USB poll wait', v: mouse ? mouse.poll_delay_ms : null, st: mouse ? 'estimated' : 'unavailable',
    src: mouse ? `Half the polling interval (${mouse.hz} reports/s measured with Raw Input → ${n2(mouse.interval_ms)} ms).` : 'Move the mouse quickly to measure its polling rate.' });
  if (inputMs != null && st.disp_lat_ms != null && inputMs > st.disp_lat_ms) {
    parts.push({ k: preLbl, v: inputMs - st.disp_lat_ms, st: 'measured', src: `PresentMon input-to-photon minus ${dcol || 'display latency'}: the game picking up the input and ${fromStart ? 'waiting for the next frame' : 'simulating + rendering the frame'}.` });
    parts.push({ k: dispLbl, v: st.disp_lat_ms, st: 'measured', src: `PresentMon ${dcol || 'display latency'}: ${fromStart ? 'frame CPU start' : 'Present() call'} → scanout start (includes GPU render${fromStart ? ', queue' : ' still pending, queue'} and flip).` });
  } else {
    parts.push({ k: 'OS input → scanout', v: inputMs, st: inputMs != null ? 'measured' : 'unavailable',
      src: inputMs != null ? `PresentMon ${st.click_ms != null && st.input_ms == null ? 'click' : 'all-input'}-to-photon (OS input event → scanout start), ${st.input_n || st.click_n} frames.` : 'Click or press keys in game: PresentMon measures input-to-photon from those events.' });
  }
  parts.push({ k: 'Scanout to screen centre', v: frameMs / 2, st: 'estimated', src: `Half of one refresh at ${Math.round(1000 / frameMs)} Hz (${n2(frameMs)} ms per frame).` });
  parts.push({ k: 'Panel pixel response', v: null, st: 'unavailable', src: 'Pixel transition time is not reported by monitors (not in EDID) and cannot be measured by software. Needs a photodiode, LDAT, or a Reflex Latency Analyzer monitor.' });
  const known = parts.filter(p => p.v != null).reduce((a, p) => a + p.v, 0);
  $('pipeNote').textContent = `known parts ${n1(known)} ms · estimated end-to-end, excludes unavailable parts`;
  const ph = parts.map(p => `<div class="pseg ${ST[p.st]}" style="flex:${p.v != null ? Math.max(0.6, p.v) : 0.9} 1 0" title="${esc(p.src)}"><b>${p.v != null ? n1(p.v) + ' ms' : '?'}</b><span>${esc(p.k)}</span></div>`).join('');
  if ($('pipeline')._h !== ph) { $('pipeline').innerHTML = ph; $('pipeline')._h = ph; }
  const cards = parts.map(p => ({ h: p.k, v: p.v != null ? n2(p.v) + ' ms' : 'unavailable', st: p.st, src: p.src }));
  if (st.pcl_ms != null) cards.push({ h: 'PC latency (Reflex markers)', v: n2(st.pcl_ms) + ' ms', st: 'measured', src: 'PresentMon PC latency from the game\'s NVIDIA Reflex / PCL markers.' });
  cards.push({ h: 'Presentation latency', v: st.disp_lat_ms != null ? n2(st.disp_lat_ms) + ' ms' : 'unavailable', st: st.disp_lat_ms != null ? 'measured' : 'unavailable', src: `PresentMon ${dcol || ''}: ${fromStart ? 'frame start' : 'Present() call'} → displayed.` });
  cards.push({ h: 'Measured click-to-photon (hardware)', v: 'unavailable', st: 'unavailable', src: 'True end-to-end needs light-sensor hardware. Windows exposes no API to read a monitor\'s Reflex Latency Analyzer; its numbers only appear in the NVIDIA overlay.' });
  const ch = cards.map(c => `<div class="pc"><div class="h">${badge(c.st)}${esc(c.h)}<span class="val">${c.v}</span></div><div class="src">${esc(c.src)}</div></div>`).join('');
  if ($('pipeCards')._h !== ch) { $('pipeCards').innerHTML = ch; $('pipeCards')._h = ch; }
}
const MODES = {
  'Hardware: Independent Flip': 'Best: the game\'s frames go straight to the display, DWM is bypassed.',
  'Hardware Composed: Independent Flip': 'Very good: hardware overlay plane, DWM bypassed.',
  'Hardware: Legacy Flip': 'Exclusive fullscreen: lowest latency, but overlays cannot draw on top.',
  'Composed: Flip': 'DWM composes the frame: usually adds up to one refresh of latency. Try fullscreen or disable overlays.',
  'Composed: Copy with GPU GDI': 'Composed copy: highest latency. Use fullscreen/borderless with a flip-model game.',
  'Composed: Copy with CPU GDI': 'Composed copy: highest latency.',
};
function renderDisplay(d, meta) {
  if (!d || !d.name) { $('displayCard').innerHTML = '<div class="empty">No display information.</div>'; return; }
  const warn = d.max_hz && d.hz < d.max_hz ? `<p class="hint c-amb">Running at ${d.hz} Hz but this resolution supports ${d.max_hz} Hz: raise it for lower latency. <button class="btn sm" data-open="display">Display settings</button></p>` : '';
  const h = `<div class="dev"><div class="nm">${esc(d.vendor)} ${esc(d.name)} ${S.display ? '<span class="tag good">game is here</span>' : '<span class="tag">primary</span>'}</div>
    <div class="sub">${d.width}×${d.height} · driven by ${esc(d.gpu)} · EDID ${esc(d.pnp)}${d.year ? ' (' + d.year + ')' : ''}</div></div>
    <div class="kv lead"><span>Refresh (current / max)</span><b class="${d.hz < d.max_hz ? 'c-amb' : ''}">${d.hz} / ${d.max_hz} Hz</b><span>One refresh (scanout)</span><b>${n2(d.frame_ms)} ms</b>
      <span>Present mode</span><b>${esc(meta.mode || '--')}</b><span>Tearing allowed</span><b>${esc(meta.tearing ?? '--')}</b><span>Sync interval (0 = VSync off)</span><b>${esc(meta.sync ?? '--')}</b></div>
    ${meta.mode && MODES[meta.mode] ? `<p class="hint">${esc(MODES[meta.mode])}</p>` : ''}${warn}
    <div class="row"><button class="btn ghost sm" id="dispRefresh">Re-detect displays</button></div>`;
  if ($('displayCard')._h !== h) { $('displayCard').innerHTML = h; $('displayCard')._h = h;
    $('dispRefresh').onclick = () => api('/api/displays/refresh', {}).then(r => { INFO.displays = r.displays; toast('Displays re-detected'); }); }
}
function renderInput() {
  const I = S.input;
  if (!I.ok) { $('inputCard').innerHTML = `<div class="empty">Raw input unavailable: ${esc(I.error)}</div>`; return; }
  const mice = I.mice.filter(m => m.events > 0), kbs = I.keyboards.filter(k => k.events > 0);
  const h = `<div class="grid g2" style="margin:0"><div>${mice.length ? mice.slice(0, 3).map(m => `<div class="dev"><div class="row sp" style="margin:0">
      <div><div class="nm">${esc(m.name)}</div><div class="sub">${esc(m.vendor || '')} ${m.vid ? 'VID ' + m.vid + ' PID ' + m.pid : ''} · ${m.events.toLocaleString()} reports</div></div>
      <div style="text-align:right"><div class="hz ${m.hz && m.hz < 900 ? 'c-amb' : ''}">${m.hz ? m.hz + '<span class="unit">Hz</span>' : '—'}</div><div class="sub">${m.hz ? `≈ ${m.nearest_std} Hz setting · ${n2(m.interval_ms)} ms per report` : 'move the mouse quickly to measure'}</div></div></div>
      ${m.hz ? `<div class="sub" style="margin-top:6px">${badge('measured')} reports per second in the busiest 300 ms of the last 3 s (Raw Input) · ${badge('estimated')} average poll wait ${n2(m.poll_delay_ms)} ms. Slow movement reads low: move fast in circles.</div>` : ''}</div>`).join('')
      : '<div class="empty">Move your mouse to detect it.</div>'}</div>
    <div>${kbs.length ? kbs.slice(0, 2).map(k => `<div class="dev"><div class="nm">${esc(k.name)}</div>
      <div class="sub">${esc(k.vendor || '')} ${k.vid ? 'VID ' + k.vid + ' PID ' + k.pid : ''} · ${k.events.toLocaleString()} key events</div>
      <div class="sub" style="margin-top:6px">${badge('unavailable')} polling rate and switch-to-PC latency: keyboards only send a report when a key changes, so software cannot see their polling clock. Key presses still count in PresentMon's input-to-photon.</div></div>`).join('')
      : '<div class="empty">Press a key to detect your keyboard.</div>'}</div></div>
    <p class="foot">Raw Input with RIDEV_INPUTSINK: read-only, does not intercept or change what the game receives.</p>`;
  if ($('inputCard')._h !== h) { $('inputCard').innerHTML = h; $('inputCard')._h = h; }
}

// ================================================================== BENCHMARK
function initBench() {
  const b = INFO.settings.bench;
  $('bScene').value = b.scene || ''; $('bDur').value = b.duration; $('bWarm').value = b.warmup; $('bRounds').value = b.rounds;
  $('bStart').onclick = async () => {
    const r = await api('/api/bench/start', { scene: $('bScene').value, duration: +$('bDur').value, warmup: +$('bWarm').value,
      rounds: +$('bRounds').value, limit: [...SEL], opts: OPTS });
    toast(r.ok ? 'Benchmark started: switch to the game' : (r.error || 'Could not start'));
  };
  $('bStop').onclick = () => api('/api/bench/stop', {});
}
let lastBenchState = '';
function abbaHtml(b) {
  const runs = b.runs || 2 * (+$('bRounds').value || 2), order = [];
  for (let i = 0; i < runs; i++) order.push(['OFF', 'ON', 'ON', 'OFF'][i % 4]);
  const done = (b.runs_done || []).length;
  return `<div class="abba">${order.map((m, i) => `<span class="${m === 'ON' ? 'on' : 'off'} ${i < done ? 'done' : ''} ${b.state === 'running' && i === (b.run || 1) - 1 ? 'cur' : ''}">${i + 1} · ${m}</span>`).join('')}</div>`;
}
function renderBenchLive() {
  const b = S.bench || {}, el = $('bLive');
  if (b.state === 'running') {
    const total = (b.cfg.duration + b.cfg.warmup), done = b.phase === 'capturing' ? b.cfg.warmup + (b.cfg.duration - b.remaining) : (b.cfg.warmup - (b.remaining || 0));
    el.innerHTML = `${abbaHtml(b)}<div>Run <b>${b.run || 1}/${b.runs || '?'}</b> · Game Lock <b>${(b.mode || '').toUpperCase()}</b> · ${esc(b.phase)} · ${n0(b.remaining)} s left</div>
      <div class="prog"><i data-g="p" data-css="width" data-to="${clamp(done / total, 0, 1).toFixed(4)}"></i></div>
      ${(b.runs_done || []).map(r => `<div class="hint" style="margin:4px 0 0">Run ${r.i} (${r.mode}): ${n1(r.stats.avg_fps)} FPS avg · ${n1(r.stats.low1_fps)} 1% low</div>`).join('')}`;
    glide(el);
  } else if (b.state === 'error') el.innerHTML = `<div class="c-red">Stopped: ${esc(b.error)}</div>`;
  else if (b.state === 'aborted') el.innerHTML = '<div class="hint">Benchmark stopped.</div>';
  else el.innerHTML = abbaHtml({ runs: 2 * (+$('bRounds').value || 2) });
  if (b.state !== lastBenchState) {
    lastBenchState = b.state;
    if (b.state === 'done') { showResult(b.result); loadHistory(); }
  }
  $('bStart').disabled = b.state === 'running';
}
function showResult(r) {
  if (!r) return;
  const S2 = r.summary, rows = Object.entries(S2);
  const vcls = v => v.startsWith('better') ? 'verdict-better' : v.startsWith('worse') ? 'verdict-worse' : 'verdict-noise';
  const cmp = ['avg_fps', 'low1_fps', 'low01_fps'].filter(k => S2[k]).map(k => {
    const m = Math.max(S2[k].off, S2[k].on) || 1;
    return `<span>${esc(S2[k].label)}</span><div class="bars"><div class="b off" style="width:${100 * S2[k].off / m}%">OFF ${n1(S2[k].off)}</div><div class="b on" style="width:${100 * S2[k].on / m}%">ON ${n1(S2[k].on)}</div></div>`;
  }).join('');
  $('bResult').innerHTML = `<div class="hint" style="margin-top:0">${esc(r.game)}${r.scene ? ' · ' + esc(r.scene) : ''} · ${new Date(r.finished * 1000).toLocaleString()} · ${r.runs.length} runs (${r.order.join(', ')}) · ${r.cfg.duration} s each</div>
    <div class="cmp">${cmp}</div>
    <div class="table-wrap"><table class="tbl"><thead><tr><th>Metric</th><th class="n">OFF</th><th class="n">ON</th><th class="n">Change</th><th class="n">Noise</th><th>Verdict</th></tr></thead><tbody>
    ${rows.map(([k, m]) => `<tr><td>${esc(m.label)}</td><td class="n">${n2(m.off)}</td><td class="n">${n2(m.on)}</td>
      <td class="n">${m.diff > 0 ? '+' : ''}${n2(m.diff)}${m.pct != null ? ` (${m.pct > 0 ? '+' : ''}${m.pct}%)` : ''}</td><td class="n">${m.spread != null ? '±' + n2(m.spread) : '--'}</td>
      <td class="${vcls(m.verdict)}">${esc(m.verdict)}</td></tr>`).join('')}</tbody></table></div>
    <p class="foot">A change counts as real only when it is larger than the biggest run-to-run spread inside either mode. Per-run values are saved in data/benchmarks/${esc(r.id)}.json.</p>`;
}
async function loadHistory() {
  if (!INFO) return;
  const list = await api('/api/bench/list');
  $('bHistory').innerHTML = list.length ? list.map((r, i) => {
    const a = r.summary.avg_fps, l = r.summary.low1_fps;
    return `<div class="hist" data-i="${i}"><b>${esc(r.game)}</b><span class="c-dim">${esc(r.scene || '')}</span>
      <span class="c-dim">${new Date(r.finished * 1000).toLocaleString()}</span>
      <span style="margin-left:auto" class="num">${a ? `avg ${a.pct > 0 ? '+' : ''}${a.pct}%` : ''} ${l ? `· 1% low ${l.pct > 0 ? '+' : ''}${l.pct}%` : ''}</span></div>`;
  }).join('') : '<div class="empty">No benchmarks yet.</div>';
  $('bHistory').querySelectorAll('.hist').forEach(el => el.onclick = () => showResult(list[+el.dataset.i]));
  if (list.length && $('bResult').textContent.includes('No result')) showResult(list[0]);
}

// ================================================================== SETTINGS
function initSettings() {
  const s = INFO.settings;
  $('fWin').value = String(s.frame_window_s || 10);
  $('fWin').onchange = e => { INFO.settings.frame_window_s = +e.target.value; api('/api/settings', { frame_window_s: +e.target.value }); };
  $('ovOn').checked = !!s.overlay;
  $('ovOn').onchange = e => api('/api/settings', { overlay: e.target.checked });
  $('ovCorner').value = s.overlay_corner || 'top-left';
  $('ovCorner').onchange = e => api('/api/settings', { overlay_corner: e.target.value });
  $('ovScale').value = s.overlay_scale || 1;
  $('ovScale').onchange = e => api('/api/settings', { overlay_scale: +e.target.value });
  $('quitBtn').onclick = () => {
    modal(`<h2>Quit Game Lock?</h2><p class="hint">Releases the lock (if it is on), saves the black-box session and closes the backend.</p>
      <div class="row"><button class="btn danger" id="mQuit">Unlock &amp; quit</button><button class="btn ghost" id="mStay">Cancel</button></div>`);
    $('mStay').onclick = closeModal;
    $('mQuit').onclick = async () => { closeModal(); await api('/api/quit', {}); document.body.innerHTML = '<p style="padding:40px;font:500 16px Bahnschrift;color:#c2c0b8">Game Lock is closed. You can close this window.</p>'; };
  };
}
function renderSettings() {
  $('ovOn').checked = S.overlay;
  const hk = (S.input.hotkeys || []).map(h => { const [k, ...rest] = h.label.split(/\s{2,}/); return `<div class="dev row sp" style="margin:0"><span><kbd>${esc(k)}</kbd> <span style="margin-left:8px">${esc(rest.join(' '))}</span></span>
    <span class="tag ${h.registered ? 'good' : 'caution'}">${h.registered ? 'active' : 'taken by another app'}</span></div>`; }).join('');
  if ($('hotkeys')._h !== hk) { $('hotkeys').innerHTML = hk; $('hotkeys')._h = hk; }
  const schemes = (INFO.power_schemes || []).map(p => p.name + (p.guid === INFO.active_scheme ? ' (active at start)' : '')).join(', ');
  const si = `<div class="kv lead" style="margin-top:0">
    <span>Administrator</span><b class="${INFO.admin ? 'c-grn' : 'c-amb'}">${INFO.admin ? 'yes' : 'no: limited'}</b>
    <span>Frame timing</span><b>${esc(INFO.presentmon || 'missing')}</b>
    <span>NVIDIA NVML</span><b>${INFO.nvml ? esc(INFO.nv_name) : 'not available'}</b>
    <span>CPU</span><b>${INFO.cores.filter(c => c.cls === 'P').length}P + ${INFO.cores.filter(c => c.cls === 'E').length}E threads</b>
    <span>Power plans</span><b style="white-space:normal">${esc(schemes)}</b>
    <span>Displays</span><b style="white-space:normal">${(INFO.displays || []).map(d => esc(d.name) + ' ' + d.hz + ' Hz').join(', ')}</b>
    <span>Missing counters</span><b>${(INFO.missing_counters || []).join(', ') || 'none'}</b></div>`;
  if ($('sysInfo')._h !== si) { $('sysInfo').innerHTML = si; $('sysInfo')._h = si; }
}
