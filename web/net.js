'use strict';
/* Network page: ping monitor, lag spikes with a likely cause, settings of the wired adapter.
   Polls /api/net only while the page is open and visible. */
let NET = null, netBusy = false;
const mbit = v => v == null ? '--' : v >= 10 ? v.toFixed(0) + ' Mbit/s' : v >= 0.05 ? v.toFixed(1) + ' Mbit/s' : '0';

/* Pings come once a second, the page asks every 1.5 s: count what is new and let the paper run evenly. */
class PingStrip {
  constructor(c, tab) { this.c = c; this.a = []; this.b = []; this.total = 0; this.head = 0; this.top = 60; this.soft = true; anim(tab, this); }
  set(a, b) {
    const o = this.a, fits = k => { for (let i = 0; i + k < o.length; i++) if (o[i + k] !== a[i]) return false; return true; };
    let k = Math.max(0, a.length - o.length);
    if (a.length === o.length) while (k < 8 && !fits(k)) k++;      // full buffer: how far has it shifted?
    this.a = a; this.b = b; this.total += k; if (this.total - this.head > 4) this.head = this.total;
    this.dirty = true;
  }
  draw(dt) {
    const lag = this.total - this.head; this.head = CALM ? this.total : Math.min(this.total, this.head + dt * clamp(1 + 0.5 * (lag - 1), 0.5, 2));
    const goal = Math.max(60, ...this.a.filter(v => v != null)) * 1.05, far = Math.abs(goal - this.top) > 0.3; this.top = CALM || !far ? goal : lerp(this.top, goal, approach(dt, 6));
    if (lag <= 0 && !far && !this.dirty) return 0; this.dirty = false;
    const s = { max: this.top, n: 117, fmt: v => v + ' ms' };
    paintChart(this.c, [{ data: this.b, color: COL.cya, label: 'router', ...s }, { data: this.a, color: COL.ink, label: 'internet', ...s }], [{ v: 80, label: '80 ms' }], this.total - this.head);
    return 1;
  }
}
let PINGS = null;

function openNet() { loadNet(); loadNic(); }
async function loadNet() {
  if (netBusy || !INFO) return; netBusy = true;
  try { NET = await api('/api/net'); renderNet(); } catch (e) {}
  netBusy = false;
}
const WHY = {
  router: () => 'the link between this PC and your router (Wi-Fi or cable)',
  upload: k => `this PC uploading ${mbit(k.up)}`,
  download: k => `this PC downloading ${mbit(k.down)}`,
  outside: () => 'beyond your router: another device at home, or your provider',
  unknown: () => 'not clear: your router does not answer pings',
};
function renderNet() {
  const n = NET, p = n.ping, g = n.router_ping, live = S && S.snap.net;
  kpis($('netKpis'), [['Ping', p.now != null ? p.now + '<small>ms</small>' : p.n ? 'lost' : '--', p.n && (p.now == null || p.now > 80) ? 'c-amb' : ''],
    ['Average', p.avg != null ? p.avg + '<small>ms</small>' : '--'], ['Jitter', p.jitter != null ? p.jitter + '<small>ms</small>' : '--'],
    ['Loss', p.loss == null ? '--' : p.loss + '<small>%</small>', p.loss ? 'c-amb' : ''], ['Router', g.avg != null ? g.avg + '<small>ms</small>' : '--'],
    ['Down', live ? rate(live.rx_mbps) : '--'], ['Up', live ? rate(live.tx_mbps) : '--']]);
  $('netNote').textContent = n.error ? 'Ping failed: ' + n.error
    : '1.1.1.1 and your router, once a second, last 2 minutes. The game server\'s own ping is not visible here.' + (n.gw_hist.length > 5 && !n.router_answers ? ' Your router does not answer pings, so its line stays empty.' : '');
  if (!PINGS) PINGS = new PingStrip($('netChart'), 'net');
  PINGS.set(n.hist, n.router_answers ? n.gw_hist : []); kick();
  const h = n.spikes.length ? `<div class="table-wrap" style="max-height:230px"><table class="tbl"><tbody>${n.spikes.map(k =>
    `<tr><td class="note">${new Date(k.t * 1000).toLocaleTimeString()}</td><td class="n ${k.ms == null || k.ms > 150 ? 'c-red' : 'c-amb'}">${k.ms == null ? 'lost' : k.ms + ' ms'}</td><td class="note">${esc((WHY[k.why] || WHY.unknown)(k))}</td></tr>`).join('')}</tbody></table></div>`
    : '<p class="hint">None seen while Game Lock has been open.</p>';
  if ($('netSpikes')._h !== h) { $('netSpikes').innerHTML = h; $('netSpikes')._h = h; }
}
async function loadNic() {
  $('nicList').innerHTML = '<p class="hint">Reading…</p>';
  try {
    const r = await api('/api/net/nic'), todo = r.ok && r.props.some(x => !x.low_latency);
    $('nicList').innerHTML = r.ok ? `<p class="hint" style="margin-top:0">${esc(r.adapter)}. These driver settings trade a little response time for lower power and CPU use.</p>` + r.props.map(x => `<div class="row" style="margin-top:6px"><span class="tag ${x.low_latency ? 'good' : 'caution'}">${x.low_latency ? 'off · good' : 'on'}</span> ${esc(x.name)}</div>`).join('')
      : `<p class="hint" style="margin-top:0">${r.error === 'no wired adapter is connected' ? 'No network cable is connected, so there is nothing to set here. A cable usually gives a steadier ping than Wi-Fi.' : 'Nothing to set: ' + esc(r.error || 'unknown')}</p>`;
    $('nicApply').hidden = !todo; $('nicRestore').hidden = !(r.ok && r.has_original); $('nicFoot').hidden = !todo && !(r.ok && r.has_original);
  } catch (e) {}
}
async function setNic(body) {
  $('nicApply').hidden = $('nicRestore').hidden = true;
  $('nicList').innerHTML = '<p class="hint">Applying… the network drops for a few seconds.</p>';
  const r = await api('/api/net/nic', body);
  toast(r.ok ? (body.restore ? 'Original adapter settings restored' : 'Low-latency settings applied') : r.error || 'Could not apply');
  setTimeout(loadNic, r.ok ? 6000 : 0);
}
$('nicApply').addEventListener('click', () => setNic({}));
$('nicRestore').addEventListener('click', () => setNic({ restore: true }));
window.openNet = openNet;
setInterval(() => { if (!document.hidden && TAB === 'net') loadNet(); }, 1500);
