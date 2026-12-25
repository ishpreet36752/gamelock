'use strict';
/* Black box: the flight log of recorded sessions and a per-session report
   (summary, limiter share, throttling, events and a stacked timeline with a hover cursor). Ends with boot(). */

let SESS = { sessions: [], rec: {} }, CUR_SESS = null, sessBusy = false, TL = { i: null };
function initLog() {
  $('recOn').checked = INFO.settings.record !== false;
  $('recOn').onchange = e => { INFO.settings.record = e.target.checked; api('/api/settings', { record: e.target.checked }); toast(e.target.checked ? 'Black box will record games' : 'Black box off'); };
  const c = $('repBody');
  c.addEventListener('mousemove', e => { if (e.target.id !== 'tlCanvas') return; const r = e.target.getBoundingClientRect(); tlHover(e.clientX - r.left); });
  c.addEventListener('mouseleave', () => { if (TL.i != null) { TL.i = null; drawTimeline(); } });
  c.addEventListener('click', e => { const ev = e.target.closest('[data-ev]'); if (ev) { TL.i = +ev.dataset.ev; TL.pin = true; drawTimeline(); } });
}
async function loadSessions() {
  if (sessBusy || !INFO) return; sessBusy = true;
  try { SESS = await api('/api/sessions'); renderSessList(); if (!CUR_SESS) { if (SESS.rec && SESS.rec.active) openSession('live', true); else if (SESS.sessions.length) openSession(SESS.sessions[0].id); } } catch (e) {} finally { sessBusy = false; }
}
const fmtDate = t => new Date(t * 1000).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
function renderSessList() {
  const rec = (S && S.rec) || SESS.rec || {};
  const live = rec.active ? `<div class="ss live ${CUR_SESS && CUR_SESS.live ? 'on' : ''}" data-sid="live"><div><div class="g">${esc(rec.game)}</div><div class="d">recording · ${hms(rec.seconds)}</div></div><div><div class="f c-red">REC</div><div class="l">click to watch live</div></div></div>` : '';
  const h = live + (SESS.sessions.map(s => {
    const m = s.summary || {};
    return `<div class="ss ${CUR_SESS && CUR_SESS.id === s.id ? 'on' : ''}" data-sid="${esc(s.id)}"><div><div class="g">${esc(s.game || '?')}</div><div class="d">${m.started ? fmtDate(m.started) : ''} · ${hms(m.duration_s || 0)}${s.partial ? ' · partial' : ''}</div></div>
      <div><div class="f">${n0(m.avg_fps)}<small>fps</small></div><div class="l">1% ${n0(m.low1_fps)} · ${s.events} events</div></div></div>`;
  }).join('') || (rec.active ? '' : '<div class="empty" style="padding:14px">No sessions yet. With a game selected, Game Lock records automatically while the game draws frames (at least 60 s).</div>'));
  if ($('ssList')._h !== h) { $('ssList').innerHTML = h; $('ssList')._h = h; $('ssList').querySelectorAll('[data-sid]').forEach(el => el.onclick = () => openSession(el.dataset.sid)); }
  const tot = SESS.sessions.reduce((a, s) => a + ((s.summary || {}).duration_s || 0), 0);
  kpis($('logKpis'), [['Sessions', SESS.sessions.length], ['Recorded', hms(tot)], ['State', rec.active ? 'REC' : INFO.settings.record === false ? 'off' : 'standby', rec.active ? 'c-red' : '']]);
}
let lastRecActive = false, liveT = 0;
function renderLogLive() {
  const rec = S.rec || {};
  if (lastRecActive && !rec.active) { if (CUR_SESS && CUR_SESS.live) CUR_SESS = null; setTimeout(loadSessions, 1500); }   // a session just finished: show it
  lastRecActive = !!rec.active;
  renderSessList();
  if (CUR_SESS && CUR_SESS.live && rec.active && performance.now() - liveT > 5000 && !TL.pin && TL.i == null) { liveT = performance.now(); openSession('live', true); }
}
async function openSession(id, quiet) {
  const s = await api('/api/session?id=' + encodeURIComponent(id));
  if (!s || s.error) { if (!quiet) toast(id === 'live' ? 'Recording has not collected samples yet' : 'Session not found'); return; }
  CUR_SESS = s; TL = { i: null };
  renderSessList(); renderReport();
}
const LIMC = { gpu: ['GPU', COL.ink], cpu: ['CPU', COL.cya], cap: ['capped', '#a5a29a'], vsync: ['VSync', '#8f8c84'], mixed: ['mixed', '#7b7971'], idle: ['idle', '#5a5852'] };
function renderReport() {
  const s = CUR_SESS, m = s.summary || {};
  $('repTitle').textContent = `${s.game} · ${fmtDate(s.started)}${s.live ? ' · live' : ''}`;
  $('repActs').innerHTML = s.live ? '<span class="tag bad">● REC · refreshes every 5 s</span>' : `<button class="btn ghost sm" id="repDel">Delete</button>`;
  if (!s.live) $('repDel').onclick = async () => { const r = await api('/api/session/delete', { id: s.id }); if (r.ok) { CUR_SESS = null; $('repBody').innerHTML = '<div class="empty" style="padding:14px">Deleted.</div>'; loadSessions(); } };
  const cell = (l, v, u, cls) => `<div class="cell"><span class="lbl">${l}</span><span class="rd-m ${cls || ''}">${v}<small>${u || ''}</small></span></div>`;
  const share = Object.entries(m.limiter_share || {}).sort((a, b) => b[1] - a[1]);
  const thr = [['GPU power limit', m.thr_power_s], ['GPU thermal', m.thr_gpu_thermal_s], ['CPU ≥ 95 °C', m.thr_cpu_hot_s], ['On battery', m.battery_s]].filter(x => x[1]);
  const evs = s.events || [];
  $('repBody').innerHTML = `
    <div class="rep-grid">${cell('Duration', hms(m.duration_s || 0))}${cell('Avg FPS', n0(m.avg_fps))}${cell('1% low', n0(m.low1_fps), ' fps')}${cell('0.1% low', n0(m.low01_fps), ' fps')}
      ${cell('Worst frame', n1(m.worst_ms), ' ms', m.worst_ms > 50 ? 'c-red' : '')}${cell('Stutters', n0(m.stutters), '', m.stutters > 20 ? 'c-amb' : '')}</div>
    <div class="rep-grid">${cell('CPU max', m.cpu_temp_max != null ? n0(m.cpu_temp_max) : '--', ' °C', m.cpu_temp_max >= 95 ? 'c-red' : m.cpu_temp_max >= 90 ? 'c-amb' : '')}${cell('GPU max', m.gpu_temp_max != null ? n0(m.gpu_temp_max) : '--', ' °C', m.gpu_temp_max >= 87 ? 'c-amb' : '')}
      ${cell('CPU+GPU avg', n0((m.cpu_w_avg || 0) + (m.gpu_w_avg || 0)), ' W')}${cell('Energy', n1(m.energy_wh), ' Wh')}
      ${cell('Ping avg / max', `${m.ping_avg != null ? n0(m.ping_avg) : '--'}/${m.ping_max != null ? n0(m.ping_max) : '--'}`, ' ms', m.ping_max > 80 ? 'c-amb' : '')}${cell('Lag / lost', `${n0(m.lag_spikes)}/${n0(m.ping_lost)}`, '', (m.ping_lost || 0) > 0 ? 'c-amb' : '')}</div>
    <div class="bd">
      <div class="grid g2" style="margin:0"><div><span class="lbl">What limited the frame rate</span> <span class="badge e">E</span>
        <div class="share">${share.map(([k, v]) => `<div style="flex:${v} 1 0;background:${(LIMC[k] || ['?', '#333'])[1]}" title="${esc(k)} ${v}%">${v >= 9 ? (LIMC[k] || [k])[0] + ' ' + Math.round(v) + '%' : ''}</div>`).join('') || '<div style="flex:1;background:#1a1a1d;color:var(--ink3)">no data</div>'}</div>
        <div class="hint" style="margin:4px 0 0">Per-second limiter verdicts from busy times (see the Frames page for the rule).</div></div>
        <div><span class="lbl">Throttling &amp; power</span>
        <div class="kv lead">${thr.map(([l, v]) => `<span>${l}</span><b class="c-amb">${hms(v)}</b>`).join('') || '<span>No throttling recorded</span><b class="c-grn">clean</b>'}
          <span>Locked for</span><b>${m.locked_pct != null ? m.locked_pct + '%' : '--'} of the session</b></div></div></div>
    </div>
    <div class="bd" style="padding-top:0"><canvas id="tlCanvas" class="timeline"></canvas></div>
    <div class="bd" style="padding-top:0"><span class="lbl">Events · ${evs.length}</span><div class="ev-list" id="evList">${evs.map(e => `<div class="ev ${e.lvl}" data-ev="${e.i}"><span class="tm">${hms(e.t)}</span><span class="lt"></span><span>${esc(e.text)}</span></div>`).join('') || '<div class="empty">Nothing notable: no hitches, heat or lag spikes.</div>'}</div>
      <p class="foot">Recorded once a second while the game drew frames${s.partial ? ' (partial: checkpoint of a session that did not finish cleanly)' : ''}. 1% / 0.1% lows come from every frame (0.1 ms histogram), not from the per-second samples.</p></div>`;
  requestAnimationFrame(drawTimeline);
}
function tlHover(x) {
  const s = CUR_SESS; if (!s || !s.t.length) return;
  const c = $('tlCanvas'), W = c.clientWidth, left = 6, right = W - 92, t0 = s.t[0], t1 = s.t[s.t.length - 1] || 1;
  const tt = t0 + clamp((x - left) / (right - left), 0, 1) * (t1 - t0);
  let best = 0, bd = 1e9; s.t.forEach((t, i) => { const d = Math.abs(t - tt); if (d < bd) { bd = d; best = i; } });
  if (TL.i !== best) { TL.i = best; TL.pin = false; drawTimeline(); }
}
function drawTimeline() {
  const s = CUR_SESS, c = $('tlCanvas'); if (!s || !c) return;
  const [ctx, W, Hh] = sizeCanvas(c), t = s.t, C = s.cols, n = t.length;
  ctx.clearRect(0, 0, W, Hh);
  if (n < 2) return;
  const left = 6, right = W - 92, evH = 14, axis = 16, lanes = [
    { k: 'FPS', series: [['fps', COL.ink]], min: 0, max: Math.max(60, ...C.fps.filter(v => v != null)) * 1.1, fmt: v => n0(v), unit: 'fps', ticks: 'maxft' },
    { k: 'Load', series: [['cpu', COL.ink], ['gpu', COL.cya]], min: 0, max: 100, fmt: v => n0(v), unit: '%' },
    { k: 'Temp', series: [['cput', COL.ink], ['gput', COL.cya]], min: 30, max: 105, fmt: v => n0(v), unit: '°C', limit: 100, warn: 90 },
    { k: 'Power', series: [['cpuw', COL.ink], ['gpuw', COL.cya]], min: 0, max: Math.max(40, ...C.cpuw.filter(v => v != null), ...C.gpuw.filter(v => v != null)) * 1.15, fmt: v => n0(v), unit: 'W' },
    { k: 'Ping', series: [['ping', COL.ink]], min: 0, max: Math.max(60, ...C.ping.filter(v => v != null && v >= 0)) * 1.15, fmt: v => v < 0 ? 'lost' : n0(v), unit: 'ms', limit: 80 },
  ];
  const gap = 6, lh = (Hh - evH - axis - gap * lanes.length) / lanes.length, t0 = t[0], t1 = t[n - 1] || 1;
  const X = tt => left + (tt - t0) / (t1 - t0 || 1) * (right - left);
  // event strip
  ctx.fillStyle = '#0c0c0e'; ctx.fillRect(left, 0, right - left, evH);
  for (const e of s.events || []) { ctx.fillStyle = { red: COL.red, amb: COL.amb, grn: COL.grn }[e.lvl] || COL.ink3; ctx.fillRect(Math.round(X(e.t)) - 1, 2, 2, evH - 4); }
  const idx = TL.i;
  lanes.forEach((L, li) => {
    const top = evH + gap + li * (lh + gap), bot = top + lh;
    const Y = v => bot - 2 - clamp((v - L.min) / (L.max - L.min), 0, 1) * (lh - 21);
    ctx.fillStyle = '#0c0c0e'; ctx.fillRect(left, top, right - left, lh); ctx.strokeStyle = COL.hair; ctx.strokeRect(left + 0.5, top + 0.5, right - left - 1, lh - 1);
    if (L.limit != null && L.limit <= L.max) { const y = Math.round(Y(L.limit)) + 0.5; ctx.setLineDash([4, 4]); ctx.strokeStyle = COL.mag; ctx.beginPath(); ctx.moveTo(left, y); ctx.lineTo(right, y); ctx.stroke(); ctx.setLineDash([]); }
    for (const [key, col] of L.series) {
      const d = C[key] || [];
      ctx.beginPath(); let st = false;
      for (let i = 0; i < n; i++) {
        const v = d[i];
        if (v == null || v < 0 || (i && t[i] - t[i - 1] > 3)) { st = false; if (v == null || v < 0) continue; }
        const x = X(t[i]), y = Y(v); st ? ctx.lineTo(x, y) : (ctx.moveTo(x, y), st = true);
      }
      ctx.strokeStyle = col; ctx.lineWidth = 1.3; ctx.stroke();
      if (key === 'ping') for (let i = 0; i < n; i++) if (d[i] === -1) { ctx.fillStyle = COL.red; ctx.fillRect(X(t[i]) - 1, bot - 8, 2, 7); }
    }
    if (L.ticks) {   // hitches: red ticks where the worst frame of a second is far above normal
      const mf = C[L.ticks] || [], good = C.fps.filter(v => v).sort((a, b) => a - b), med = good[good.length >> 1], nft = med ? 1000 / med : null;
      if (nft) for (let i = 0; i < n; i++) if (mf[i] && mf[i] > Math.max(3 * nft, 25)) { ctx.fillStyle = mf[i] > 60 ? COL.red : COL.amb; ctx.fillRect(X(t[i]) - 1, top + 1, 2, 8); }
    }
    ctx.fillStyle = COL.ink2; ctx.font = FONT(600, 11.5); ctx.fillText(L.k, left + 8, top + 14);
    // values: at the cursor, else session average
    const vals = L.series.map(([key, col]) => {
      const d = (C[key] || []);
      let v; if (idx != null) v = d[idx]; else { const a = d.filter(x => x != null && x >= 0); v = a.length ? a.reduce((p, q) => p + q, 0) / a.length : null; }
      return [v, col];
    });
    ctx.textAlign = 'right';
    vals.forEach(([v, col], k) => { ctx.fillStyle = v == null ? COL.ink4 : col; ctx.font = FONT(500, 15); tnum(ctx, v == null ? '--' : L.fmt(v), W - 4, top + 15 + k * 17, 'right'); });
    ctx.fillStyle = COL.ink3; ctx.font = FONT(500, 11); ctx.fillText((idx != null ? '' : 'avg ') + L.unit, W - 4, bot - 4);
    ctx.textAlign = 'left';
  });
  // cursor
  if (idx != null) {
    const x = Math.round(X(t[idx])) + 0.5;
    ctx.strokeStyle = 'rgba(236,235,230,.55)'; ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, Hh - axis); ctx.stroke();
    ctx.fillStyle = COL.ink; ctx.font = FONT(600, 10); const lbl = hms(t[idx] - t0);
    const tw = ctx.measureText(lbl).width + 10; ctx.fillRect(clamp(x - tw / 2, left, right - tw), Hh - axis + 1, tw, 14);
    ctx.fillStyle = '#0b0b0c'; ctx.textAlign = 'center'; ctx.fillText(lbl, clamp(x, left + tw / 2, right - tw / 2), Hh - 4); ctx.textAlign = 'left';
  }
  ctx.fillStyle = COL.ink3; ctx.font = FONT(500, 11);
  for (let k = 0; k <= 5; k++) { const tt = t0 + (t1 - t0) * k / 5; if (idx != null && Math.abs(X(tt) - X(t[idx])) < 40) continue; ctx.textAlign = k === 0 ? 'left' : k === 5 ? 'right' : 'center'; ctx.fillText(hms(tt - t0), X(tt), Hh - 4); }
  ctx.textAlign = 'left';
}

boot();
