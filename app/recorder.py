"""Black-box session recorder.

While the selected game is presenting frames, one compact sample per second is
kept in memory: FPS and the worst frame of that second, CPU/GPU busy share,
load, temperatures, power, clocks, RAM, disk and network rates, ping, lock
state and the limiter verdict. Every frame time is also counted into a 0.1 ms
histogram, so whole-session 1% / 0.1% lows are exact to the bin width.

Disk writes are kept tiny on purpose (the owner tracks NVMe wear): a session is
written once when the game stops, plus a checkpoint every 15 minutes so a crash
loses at most that. Only the newest MAX_KEEP sessions are kept.
"""
import json
import math
import os
import threading
import time

FIELDS = ["fps", "maxft", "p99", "stut", "cpub", "gpub", "cpu", "cpumax", "mhz", "cpuw", "cput",
          "gpu", "gput", "gpuw", "gclk", "vram", "ram", "dr", "dw", "rx", "tx", "ping", "lock", "lim", "thr"]
LIM = ["idle", "gpu", "cpu", "cap", "vsync", "mixed"]          # stored as an index
THR_PWR, THR_GTH, THR_CTH, THR_BATT = 1, 2, 4, 8               # bit flags per second
BIN_MS = 0.1
NBINS = 3000                 # 0..300 ms, last bin = 300 ms and slower
MIN_SAMPLES = 60             # shorter sessions are not saved
IDLE_END_S = 45              # no frames for this long ends the session
CHECKPOINT_S = 900
MAX_SAMPLES = 6 * 3600       # 6 h cap per session
MAX_KEEP = 40


def _r(v, nd=1):
    if v is None:
        return None
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if math.isnan(v) or math.isinf(v):
        return None
    return round(v, nd) if nd else int(round(v))


# ---------------------------------------------------------------- pure analysis
def hist_stats(counts):
    """counts: {bin: n}. -> frames, seconds, avg_fps, low1, low01, worst_ms (bin-exact)."""
    items = sorted((int(b), int(n)) for b, n in counts.items() if int(n) > 0)
    total = sum(n for _, n in items)
    if total < 2:
        return {"frames": total}
    mid = lambda b: (b + 0.5) * BIN_MS
    secs = sum(mid(b) * n for b, n in items) / 1000

    def slow_mean(frac):
        k = max(1, math.ceil(total * frac))
        acc, s = 0, 0.0
        for b, n in reversed(items):
            take = min(n, k - acc)
            s += mid(b) * take
            acc += take
            if acc >= k:
                break
        return s / k

    med_k, acc, med = total / 2, 0, None
    for b, n in items:
        acc += n
        if acc >= med_k:
            med = mid(b)
            break
    return {"frames": total, "seconds": round(secs, 1), "avg_fps": round(total / secs, 1) if secs else None,
            "low1_fps": round(1000 / slow_mean(0.01), 1), "low01_fps": round(1000 / slow_mean(0.001), 1),
            "median_ms": round(med, 2), "worst_ms": round(mid(items[-1][0]), 1)}


def _col(sess, k):
    return sess["cols"].get(k) or []


def _vals(sess, k):
    return [v for v in _col(sess, k) if v is not None]


def summarize(sess):
    t = sess.get("t") or []
    s = {"game": sess.get("game"), "started": sess.get("started"), "ended": sess.get("ended"),
         "samples": len(t), "duration_s": (t[-1] + 1) if t else 0}
    s.update(hist_stats(sess.get("hist") or {}))
    stut = _vals(sess, "stut")
    s["stutters"] = int(sum(stut)) if stut else None
    for k, name in (("cput", "cpu_temp"), ("gput", "gpu_temp"), ("cpuw", "cpu_w"), ("gpuw", "gpu_w"),
                    ("cpu", "cpu_load"), ("gpu", "gpu_load"), ("ping", "ping"), ("ram", "ram"), ("fps", "fps_sec")):
        v = [x for x in _vals(sess, k) if x >= 0]
        if v:
            s[name + "_avg"] = round(sum(v) / len(v), 1)
            s[name + "_max"] = round(max(v), 1)
    w = [(a or 0) + (b or 0) for a, b in zip(_col(sess, "cpuw"), _col(sess, "gpuw"))]
    s["energy_wh"] = round(sum(w) / 3600, 1) if w else None
    pings = _col(sess, "ping")
    s["ping_lost"] = sum(1 for p in pings if p == -1)
    s["lag_spikes"] = sum(1 for p in pings if p is not None and p > 80)
    lim = [v for v in _col(sess, "lim") if v is not None]
    if lim:
        s["limiter_share"] = {LIM[i]: round(100 * lim.count(i) / len(lim), 1) for i in range(len(LIM)) if lim.count(i)}
    thr = [v or 0 for v in _col(sess, "thr")]
    if thr:
        s["thr_power_s"] = sum(1 for v in thr if v & THR_PWR)
        s["thr_gpu_thermal_s"] = sum(1 for v in thr if v & THR_GTH)
        s["thr_cpu_hot_s"] = sum(1 for v in thr if v & THR_CTH)
        s["battery_s"] = sum(1 for v in thr if v & THR_BATT)
    lk = [v for v in _col(sess, "lock") if v is not None]
    s["locked_pct"] = round(100 * sum(lk) / len(lk), 1) if lk else None
    return s


def events(sess, limit=60):
    """Notable moments in time order: hitches, FPS drops, heat, throttling, lag, lock changes."""
    t = sess.get("t") or []
    if not t:
        return []
    n = len(t)
    col = lambda k: (_col(sess, k) + [None] * n)[:n]
    fps, maxft, cput, thr, ping, lock = col("fps"), col("maxft"), col("cput"), col("thr"), col("ping"), col("lock")
    good = sorted(v for v in fps if v)
    med_fps = good[len(good) // 2] if good else None
    med_ft = 1000 / med_fps if med_fps else None
    out, last = [], {}

    def add(i, kind, lvl, text, v=None, gap=0):
        if i - last.get(kind, -10 ** 9) < gap:
            return
        last[kind] = i
        out.append({"t": t[i], "i": i, "kind": kind, "lvl": lvl, "text": text, "v": v})

    for i in range(n):
        mf = maxft[i]
        if mf and med_ft and mf > max(3 * med_ft, 25):
            add(i, "hitch", "red" if mf > 60 else "amb", "Hitch: one frame took %.0f ms (normal %.1f ms)" % (mf, med_ft), mf, 5)
        f, f2 = fps[i], fps[i + 1] if i + 1 < n else None
        if f and f2 and med_fps and f < 0.6 * med_fps and f2 < 0.6 * med_fps:
            add(i, "drop", "amb", "FPS dropped to %.0f (session median %.0f)" % (f, med_fps), f, 20)
        if cput[i] is not None and cput[i] >= 95:
            add(i, "heat", "red" if cput[i] >= 98 else "amb", "CPU reached %d \u00b0C" % cput[i], cput[i], 60)
        th, prev = thr[i] or 0, (thr[i - 1] or 0) if i else 0
        if th & THR_PWR and not prev & THR_PWR:
            add(i, "power", "amb", "GPU hit its power limit", None, 60)
        if th & THR_GTH and not prev & THR_GTH:
            add(i, "gputherm", "red", "GPU thermal slowdown", None, 60)
        pv = ping[i]
        if pv is not None and pv > 80:
            add(i, "lag", "amb" if pv < 150 else "red", "Ping spike %d ms" % pv, pv, 10)
        elif pv == -1:
            add(i, "lost", "red", "Ping lost (no reply)", None, 10)
        if i and lock[i] is not None and lock[i - 1] is not None and lock[i] != lock[i - 1]:
            add(i, "lock", "grn" if lock[i] else "wht", "Game Lock " + ("engaged" if lock[i] else "released"))
    if len(out) > limit:   # keep every non-hitch event and the worst hitches
        hitches = sorted((e for e in out if e["kind"] == "hitch"), key=lambda e: -(e["v"] or 0))
        keep = set(id(e) for e in hitches[:max(10, limit - (len(out) - len(hitches)))])
        out = [e for e in out if e["kind"] != "hitch" or id(e) in keep][:limit]
    return out


# ---------------------------------------------------------------- recorder
class Recorder:
    def __init__(self, folder, enabled=lambda: True):
        self.folder = folder
        self.enabled = enabled
        self.cur = None
        self.lock = threading.Lock()
        self.last_save = 0.0
        self.saved = None          # id of the last finished session (UI shows "saved")

    # called from PresentMon's reader thread for each main-swap-chain frame
    def on_frame(self, ft_ms):
        c = self.cur
        if c is None or not ft_ms or ft_ms <= 0:
            return
        b = min(NBINS, int(ft_ms / BIN_MS))
        with self.lock:
            if self.cur is c:
                c["hist"][b] = c["hist"].get(b, 0) + 1

    def _start(self, game, now):
        sid = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + "-" + "".join(
            ch for ch in game.lower().replace(".exe", "") if ch.isalnum())[:24]
        self.cur = {"v": 1, "id": sid, "game": game, "started": now, "ended": now, "t": [],
                    "cols": {k: [] for k in FIELDS}, "hist": {}, "idle": 0}
        self.last_save = now

    def tick(self, sample, presenting, game, now=None):
        """Once a second. sample: {field: value}; presenting: the game drew frames in the last 2 s."""
        now = now or time.time()
        finish = False
        with self.lock:
            if presenting and game and self.enabled():
                if self.cur is not None and self.cur["game"] != game:
                    finish = True
                else:
                    if self.cur is None:
                        self._start(game, now)
                    c = self.cur
                    c["idle"] = 0
                    c["ended"] = now
                    c["t"].append(int(round(now - c["started"])))
                    for k in FIELDS:
                        c["cols"][k].append(sample.get(k))
                    if len(c["t"]) >= MAX_SAMPLES:
                        finish = True
            elif self.cur is not None:
                self.cur["idle"] += 1
                if self.cur["idle"] >= IDLE_END_S or not self.enabled():
                    finish = True
        if finish:
            self.finish()
            if presenting and game and self.enabled():
                self.tick(sample, presenting, game, now)
            return
        if self.cur is not None and now - self.last_save >= CHECKPOINT_S and len(self.cur["t"]) >= MIN_SAMPLES:
            self.last_save = now
            self._write(self.cur, partial=True)

    def finish(self):
        with self.lock:
            c, self.cur = self.cur, None
        if c and len(c["t"]) >= MIN_SAMPLES:
            self._write(c, partial=False)
            self.saved = c["id"]
            self._prune()
        elif c:
            self._remove(c["id"])     # a checkpoint of a session that ended up too short

    def status(self):
        c = self.cur
        if not c:
            return {"active": False, "saved": self.saved}
        return {"active": True, "game": c["game"], "started": c["started"], "seconds": len(c["t"]),
                "id": c["id"], "idle": c["idle"]}

    # ------------------------------------------------------------ files
    def _path(self, sid):
        safe = "".join(ch for ch in sid if ch.isalnum() or ch in "-_")
        return os.path.join(self.folder, safe + ".json")

    def _build(self, c, partial):
        with self.lock:
            sess = {"v": 1, "id": c["id"], "game": c["game"], "started": c["started"], "ended": c["ended"],
                    "partial": partial, "fields": FIELDS, "lim_codes": LIM, "t": list(c["t"]),
                    "cols": {k: list(v) for k, v in c["cols"].items()},
                    "hist": {"bin_ms": BIN_MS, "counts": dict(c["hist"])}}
        flat = dict(sess, hist=sess["hist"]["counts"])
        sess["summary"] = summarize(flat)
        sess["events"] = events(flat)
        return sess

    def snapshot(self):
        """The session being recorded right now, in the saved-file format (nothing is written)."""
        c = self.cur
        if not c or not c["t"]:
            return None
        sess = self._build(c, partial=True)
        sess["live"] = True
        return sess

    def _write(self, c, partial):
        os.makedirs(self.folder, exist_ok=True)
        sess = self._build(c, partial)
        tmp = self._path(c["id"]) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(sess, f, separators=(",", ":"))
        os.replace(tmp, self._path(c["id"]))

    def _remove(self, sid):
        try:
            os.remove(self._path(sid))
        except OSError:
            pass

    def _files(self):
        try:
            names = [n for n in os.listdir(self.folder) if n.endswith(".json")]
        except OSError:
            return []
        return sorted(names, reverse=True)

    def _prune(self):
        for n in self._files()[MAX_KEEP:]:
            try:
                os.remove(os.path.join(self.folder, n))
            except OSError:
                pass

    def list(self):
        out = []
        for n in self._files():
            try:
                with open(os.path.join(self.folder, n), encoding="utf-8") as f:
                    s = json.load(f)
            except (OSError, ValueError):
                continue
            out.append({"id": s.get("id"), "game": s.get("game"), "partial": s.get("partial"),
                        "summary": s.get("summary", {}), "events": len(s.get("events") or [])})
        return out

    def load(self, sid):
        try:
            with open(self._path(sid), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def delete(self, sid):
        if self.cur and self.cur["id"] == sid:
            return False
        self._remove(sid)
        return True


def make_sample(stats, snap, sensors, limiter_code, ping, locked, throttle, on_battery):
    """One recorder row from the live readings (any of them may be missing)."""
    st = stats or {}
    cpu = (snap or {}).get("cpu", {})
    cores = [c for c in cpu.get("cores", []) if c.get("load") is not None]
    mhz = [c["mhz"] for c in cpu.get("cores", []) if c.get("mhz")]
    gpus = (snap or {}).get("gpus", [])
    g = next((x for x in gpus if x.get("nv")), None) \
        or next((x for x in gpus if x.get("kind") == "discrete"), None) or (gpus[0] if gpus else {})
    nv = g.get("nv") or {}
    pw = (sensors or {}).get("power", {})
    mem = (snap or {}).get("mem", {})
    disks = (snap or {}).get("disks", [])
    net = (snap or {}).get("net", {})
    fps = st.get("avg_fps")
    thr = set(throttle or [])
    flags = 0
    if thr & {"power limit", "power brake"} and (g.get("util") or 0) >= 50:
        flags |= THR_PWR
    if thr & {"software thermal limit", "hardware thermal limit", "hardware slowdown"}:
        flags |= THR_GTH
    ct = (sensors or {}).get("cpu_temp")
    if ct is not None and ct >= 95:
        flags |= THR_CTH
    if on_battery:
        flags |= THR_BATT
    ft = 1000 / fps if fps else None
    return {
        "fps": _r(fps), "maxft": _r(st.get("max_ms")), "p99": _r(st.get("p99_ms"), 2), "stut": st.get("stutters"),
        "cpub": _r(100 * st["cpu_busy_ms"] / ft, 0) if ft and st.get("cpu_busy_ms") is not None else None,
        "gpub": _r(100 * (st.get("gpu_busy_ms") or st.get("gpu_ms")) / ft, 0)
        if ft and (st.get("gpu_busy_ms") or st.get("gpu_ms")) is not None else None,
        "cpu": _r(cpu.get("total")), "cpumax": _r(max((c["load"] for c in cores if c["load"] is not None), default=None)),
        "mhz": _r(sum(mhz) / len(mhz), 0) if mhz else None, "cpuw": _r(pw.get("cpu_w")), "cput": ct,
        "gpu": _r(g.get("util")), "gput": nv.get("temp"), "gpuw": _r(pw.get("gpu_w")), "gclk": nv.get("gfx_clock"),
        "vram": _r((g.get("ded_used") or 0) / 1073741824, 2) if g else None, "ram": mem.get("load"),
        "dr": _r(sum(d.get("read_mbps", 0) for d in disks), 2), "dw": _r(sum(d.get("write_mbps", 0) for d in disks), 2),
        "rx": _r(net.get("rx_mbps"), 3), "tx": _r(net.get("tx_mbps"), 3), "ping": _r(ping, 0),
        "lock": 1 if locked else 0, "lim": LIM.index(limiter_code) if limiter_code in LIM else None, "thr": flags,
    }
