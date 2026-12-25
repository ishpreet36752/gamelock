"""Run Intel PresentMon (console, ETW based) and turn its CSV into live stats.

PresentMon reads the same ETW events Windows uses for presentation, so its
numbers are measured. Columns differ between PresentMon versions, so the
header is mapped by name with fallbacks.
"""
import collections
import glob
import math
import os
import subprocess
import threading
import time

from paths import TOOLS

CREATE_NO_WINDOW = 0x08000000

COLS = {
    "app": ["Application"],
    "swap": ["SwapChainAddress"],
    "runtime": ["PresentRuntime", "Runtime"],
    "mode": ["PresentMode"],
    "tearing": ["AllowsTearing"],
    "sync": ["SyncInterval"],
    "ft": ["MsBetweenPresents", "FrameTime", "msBetweenPresents"],
    "app_ft": ["MsBetweenAppStart"],
    "disp_ft": ["MsBetweenDisplayChange", "DisplayedTime", "MsDisplayedTime"],
    "cpu_busy": ["MsCPUBusy", "CPUBusy"],
    "cpu_wait": ["MsCPUWait", "CPUWait"],
    "gpu": ["MsGPUTime", "GPUTime", "MsGPUActive", "msGPUActive"],
    "gpu_busy": ["MsGPUBusy", "GPUBusy"],
    "gpu_lat": ["MsGPULatency", "GPULatency"],
    # 2.6 default CSV: MsUntilDisplayed (Present() call -> scanout). --v2_metrics: DisplayLatency (frame start -> scanout).
    "disp_lat": ["MsDisplayLatency", "DisplayLatency", "MsUntilDisplayed", "msUntilDisplayed"],
    "render_lat": ["MsRenderPresentLatency", "MsUntilRenderComplete", "msUntilRenderComplete"],
    "click": ["MsClickToPhotonLatency", "ClickToPhotonLatency", "MsClickToPhoton"],
    "input": ["MsAllInputToPhotonLatency", "AllInputToPhotonLatency", "MsAllInputToPhoton"],
    "pcl": ["MsPCLatency", "PCLatency"],
    "dropped": ["Dropped"],
    "frametype": ["FrameType"],
}


def find_exe():
    hits = sorted(glob.glob(os.path.join(TOOLS, "presentmon", "PresentMon*.exe")))
    return hits[-1] if hits else None


def _num(row, idx):
    if idx is None or idx >= len(row):
        return None
    v = row[idx]
    if not v or v in ("NA", "N/A", "nan"):
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def frame_stats(frames, display_hz=None):
    """Stats over a list of frame dicts. 1% low = 1000 / mean of the slowest 1% frame times."""
    fts = [f["ft"] for f in frames if f.get("ft") and f["ft"] > 0]
    n = len(fts)
    if n < 2:
        return {"frames": n}
    total = sum(fts)
    srt = sorted(fts, reverse=True)
    k1, k01 = max(1, math.ceil(n * 0.01)), max(1, math.ceil(n * 0.001))
    med = srt[n // 2]
    asc = srt[::-1]
    pct = lambda p: asc[min(n - 1, int(round(p / 100 * (n - 1))))]
    var = sum((x - total / n) ** 2 for x in fts) / n
    cpu = [((f["cpu_busy"] or 0) + (f["cpu_wait"] or 0)) if f.get("cpu_busy") is not None else f.get("app_ft")
           for f in frames]
    out = {
        "frames": n, "seconds": round(total / 1000, 2),
        "avg_fps": round(1000 * n / total, 1),
        "low1_fps": round(1000 / (sum(srt[:k1]) / k1), 1),
        "low01_fps": round(1000 / (sum(srt[:k01]) / k01), 1),
        "p99_ms": round(pct(99), 2), "p50_ms": round(med, 2), "max_ms": round(srt[0], 2),
        "ft_std_ms": round(math.sqrt(var), 3),
        "stutters": sum(1 for x in fts if x > 2 * med and x > 8),
        "cpu_ms": _mean(cpu), "cpu_busy_ms": _mean([f.get("cpu_busy") for f in frames]),
        "gpu_ms": _mean([f.get("gpu") for f in frames]), "gpu_busy_ms": _mean([f.get("gpu_busy") for f in frames]),
        "disp_lat_ms": _mean([f.get("disp_lat") for f in frames]),
        "render_lat_ms": _mean([f.get("render_lat") for f in frames]),
        "click_ms": _mean([f.get("click") for f in frames]),
        "click_n": sum(1 for f in frames if f.get("click") is not None),
        "input_ms": _mean([f.get("input") for f in frames]),
        "input_n": sum(1 for f in frames if f.get("input") is not None),
        "pcl_ms": _mean([f.get("pcl") for f in frames]),
    }
    disp = [f["disp_ft"] for f in frames if f.get("disp_ft")]
    if disp:
        out["displayed_fps"] = round(1000 * len(disp) / sum(disp), 1)
    for k, v in list(out.items()):
        if isinstance(v, float):
            out[k] = round(v, 2)
    return out


class PresentMon:
    def __init__(self):
        self.exe = find_exe()
        self.proc = None
        self.target = None
        self.status = "idle"
        self.error = ""
        self.stderr_tail = collections.deque(maxlen=12)
        self.frames = collections.deque(maxlen=30000)
        self.on_frame = None        # recorder hook: called with each main-swap-chain frame time
        self.swap_counts = collections.Counter()
        self.header = None
        self.idx = {}
        self.lock = threading.Lock()
        self.capture = None
        self.last_frame_t = 0
        self.meta = {}

    # ------------------------------------------------------------ control
    def start(self, pid, name):
        self.stop()
        if not self.exe:
            self.status, self.error = "error", "PresentMon.exe not found in tools/presentmon"
            return False
        self.target = {"pid": pid, "name": name}
        with self.lock:
            self.frames.clear()
            self.swap_counts.clear()
        self.header, self.idx, self.meta = None, {}, {}
        threading.Thread(target=self._run, args=(pid,), daemon=True, name="presentmon").start()
        return True

    def stop(self):
        p, self.proc = self.proc, None
        if p and p.poll() is None:
            try:
                p.terminate()
                p.wait(3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        self.status = "idle"
        self.target = None

    def _run(self, pid):
        # --terminate_on_proc_exit: PresentMon quits when the game closes instead of
        # keeping a handle to the dead process (which made it look alive).
        variants = [
            ["--process_id", str(pid), "--output_stdout", "--stop_existing_session",
             "--session_name", "GameLockFrames", "--no_console_stats", "--terminate_on_proc_exit"],
            ["--process_id", str(pid), "--output_stdout", "--stop_existing_session", "--session_name", "GameLockFrames",
             "--terminate_on_proc_exit"],
            ["--process_id", str(pid), "--output_stdout"],
        ]
        for args in variants:
            if self.target is None or self.target["pid"] != pid:
                return
            self.status, self.error = "starting", ""
            started = time.time()
            try:
                p = subprocess.Popen([self.exe] + args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     stdin=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW,
                                     text=True, encoding="utf-8", errors="replace", bufsize=1)
            except OSError as e:
                self.status, self.error = "error", "cannot start PresentMon: %s" % e
                return
            self.proc = p
            threading.Thread(target=self._read_err, args=(p,), daemon=True).start()
            for line in p.stdout:
                if self.proc is not p:
                    break
                self._line(line)
            rc = p.wait()
            if self.proc is not p:  # stopped on purpose
                return
            if time.time() - started > 5 or self.header:
                self.status = "idle"
                self.error = "PresentMon exited (code %s)" % rc
                return
            err = " ".join(self.stderr_tail).lower()
            if "admin" in err or "access" in err or "permission" in err or "elevat" in err:
                self.status, self.error = "error", "frame timing needs administrator rights: quit Game Lock, start it again and accept the Windows prompt"
                return
        self.status = "error"
        self.error = "PresentMon could not start: " + " | ".join(self.stderr_tail)

    def _read_err(self, p):
        for line in p.stderr:
            line = line.strip()
            if line:
                self.stderr_tail.append(line[:300])

    def _line(self, line):
        row = line.rstrip("\r\n").split(",")
        if self.header is None:
            if "Application" not in row and "ProcessID" not in row:
                return
            self.header = row
            low = {h.strip().lower(): i for i, h in enumerate(row)}
            self.idx = {k: next((low[c.lower()] for c in cands if c.lower() in low), None) for k, cands in COLS.items()}
            self.meta["columns"] = row
            self.status = "running"
            return
        g = lambda k: row[self.idx[k]] if self.idx.get(k) is not None and self.idx[k] < len(row) else None
        f = {k: _num(row, self.idx.get(k)) for k in ("ft", "app_ft", "disp_ft", "cpu_busy", "cpu_wait", "gpu",
                                                      "gpu_busy", "gpu_lat", "disp_lat", "render_lat",
                                                      "click", "input", "pcl")}
        if not f["ft"]:
            return
        f["swap"] = g("swap")
        f["t"] = time.time()
        self.meta.update({"app": g("app"), "runtime": g("runtime"), "mode": g("mode"),
                          "tearing": g("tearing"), "sync": g("sync")})
        with self.lock:
            self.frames.append(f)
            self.swap_counts[f["swap"]] += 1
            if self.capture is not None:
                self.capture.append(f)
            cb = self.on_frame
            if cb is not None and f["swap"] == self._main_swap():
                try:
                    cb(f["ft"])
                except Exception:
                    pass
        self.last_frame_t = f["t"]

    # ------------------------------------------------------------ views
    def _main_swap(self):
        return self.swap_counts.most_common(1)[0][0] if self.swap_counts else None

    def recent(self, seconds=10.0):
        """Frames of the main swap chain covering the last `seconds` of frame time."""
        with self.lock:
            main = self._main_swap()
            out, acc = [], 0.0
            for f in reversed(self.frames):
                if f["swap"] != main:
                    continue
                out.append(f)
                acc += f["ft"]
                if acc >= seconds * 1000:
                    break
        out.reverse()
        return out

    def live_has(self):
        return {k: self.idx.get(k) is not None for k in COLS} if self.header else {}

    def live(self, window_s=10.0, graph_n=360):
        fr = self.recent(window_s)
        st = frame_stats(fr)
        g = fr[-graph_n:]
        stale = self.last_frame_t and time.time() - self.last_frame_t > 2
        return {
            "status": self.status, "error": self.error, "target": self.target, "stale": bool(stale),
            "available": bool(self.exe), "meta": {k: v for k, v in self.meta.items() if k != "columns"},
            "has": {k: self.idx.get(k) is not None for k in COLS} if self.header else {},
            "cols": {k: self.header[i].strip() for k, i in self.idx.items() if i is not None} if self.header else {},
            "stats": st,
            "graph": {"ft": [round(f["ft"], 2) for f in g],
                      "cpu": [round((f["cpu_busy"] or 0) + (f["cpu_wait"] or 0), 2) if f["cpu_busy"] is not None else None for f in g],
                      "gpu": [round(f["gpu"], 2) if f["gpu"] is not None else None for f in g]},
            "stderr": list(self.stderr_tail)[-3:],
        }

    def begin_capture(self):
        with self.lock:
            self.capture = []

    def end_capture(self):
        with self.lock:
            cap, self.capture = self.capture or [], None
        if not cap:
            return []
        main = collections.Counter(f["swap"] for f in cap).most_common(1)[0][0]
        return [f for f in cap if f["swap"] == main]
