"""Background samplers that build one live snapshot of the machine.

Each value carries where it came from. Status words used everywhere:
  measured    - read directly from an OS / driver counter
  estimated   - derived from measured values with a stated formula
  unavailable - Windows does not expose it (reason given)
"""
import re
import threading
import time

import disks
import displays
import dxgi
import pdh
import win
from nvml import NVML

ENGINE_RE = re.compile(r"pid_(\d+)_(luid_0x[0-9a-f]+_0x[0-9a-f]+)_phys_\d+_eng_(\d+)_engtype_(.*)$", re.I)
PROCMEM_RE = re.compile(r"pid_(\d+)_(luid_0x[0-9a-f]+_0x[0-9a-f]+)_phys", re.I)
ADAPTER_RE = re.compile(r"(luid_0x[0-9a-f]+_0x[0-9a-f]+)_phys", re.I)

GAME_DIRS = re.compile(r"steamapps\\common|\\epic games\\|riot games|xboxgames|ubisoft game|"
                       r"\\ea games\\|electronic arts|battle\.net|gog galaxy\\games|\\games\\|rockstar games|"
                       r"\\steamlibrary\\|minecraft|roblox", re.I)
STORE_DIR = re.compile(r"\\windowsapps\\", re.I)      # Store games live here, but so do mail, chat and photo apps
NOT_GAMES = {"explorer.exe", "brave.exe", "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "vivaldi.exe",
             "code.exe", "gamelock.exe", "discord.exe", "steam.exe", "steamwebhelper.exe", "epicgameslauncher.exe",
             "applicationframehost.exe", "systemsettings.exe", "textinputhost.exe", "searchhost.exe",
             "startmenuexperiencehost.exe", "shellexperiencehost.exe", "windowsterminal.exe", "powershell.exe",
             "cmd.exe", "python.exe", "pythonw.exe", "obs64.exe", "spotify.exe", "whatsapp.exe", "telegram.exe",
             "notepad.exe", "taskmgr.exe", "nvidia app.exe", "nvidia overlay.exe", "ghelper.exe", "lockapp.exe"}


def is_library(path, gpu3d, fullscreen):
    """Does this path say 'game'? Store apps only count when they also behave like one."""
    if GAME_DIRS.search(path or ""):
        return True
    return bool(STORE_DIR.search(path or "") and gpu3d > 25 and fullscreen)


def M(value, source, status="measured", **extra):
    d = {"v": value, "src": source, "st": status}
    d.update(extra)
    return d


class Telemetry:
    def __init__(self, interval_ms=500):
        self.interval_ms = interval_ms
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.classes = win.core_classes()
        self.core_of = win.core_index()
        self.cpu_name = win.cpu_name()
        self.adapters = dxgi.adapters()
        self.adapter_by_luid = {a["luid"]: a for a in self.adapters}
        self.nv = NVML()
        self.displays = displays.list_displays()
        self.disks = disks.list_disks()
        self.nvme_health = {}
        self.fast = pdh.Query({
            "cpu_time": r"\Processor Information(*)\% Processor Time",
            "cpu_perf": r"\Processor Information(*)\% Processor Performance",
            "cpu_freq": r"\Processor Information(*)\Processor Frequency",
            "cpu_util": r"\Processor Information(_Total)\% Processor Utility",
            "d_rb": r"\PhysicalDisk(*)\Disk Read Bytes/sec",
            "d_wb": r"\PhysicalDisk(*)\Disk Write Bytes/sec",
            "d_r": r"\PhysicalDisk(*)\Disk Reads/sec",
            "d_w": r"\PhysicalDisk(*)\Disk Writes/sec",
            "d_q": r"\PhysicalDisk(*)\Current Disk Queue Length",
            "d_aq": r"\PhysicalDisk(*)\Avg. Disk Queue Length",
            "d_lr": r"\PhysicalDisk(*)\Avg. Disk sec/Read",
            "d_lw": r"\PhysicalDisk(*)\Avg. Disk sec/Write",
            "d_idle": r"\PhysicalDisk(*)\% Idle Time",
            "n_rx": r"\Network Interface(*)\Bytes Received/sec",
            "n_tx": r"\Network Interface(*)\Bytes Sent/sec",
            "g_ded": r"\GPU Adapter Memory(*)\Dedicated Usage",
            "g_sh": r"\GPU Adapter Memory(*)\Shared Usage",
            "pg_in": r"\Memory\Pages Input/sec",
            "pg_out": r"\Memory\Pages Output/sec",
            "commit": r"\Memory\Committed Bytes",
            "commit_lim": r"\Memory\Commit Limit",
            "standby": r"\Memory\Standby Cache Normal Priority Bytes",
            "standby_core": r"\Memory\Standby Cache Core Bytes",
            "standby_res": r"\Memory\Standby Cache Reserve Bytes",
            "modified": r"\Memory\Modified Page List Bytes",
            "freezero": r"\Memory\Free & Zero Page List Bytes",
            "compressed": r"\Memory\Compressed Page Size",
            "power": r"\Energy Meter(*)\Power",
        })
        self.slow = pdh.Query({
            "eng": r"\GPU Engine(*)\Utilization Percentage",
            "pmem": r"\GPU Process Memory(*)\Dedicated Usage",
            "pmem_sh": r"\GPU Process Memory(*)\Shared Usage",
        })
        self.data = {"fast": {}, "slow": {}, "nv": {}, "procs": {}, "t": 0}
        self._handles = {}  # pid -> [h, ctime, name, path, last_cpu, last_io_r, last_io_w, last_t]
        self.procs = []     # latest process table
        self.windows = {}
        self.ncpu = max(1, len(self.classes) or 1)

    # ------------------------------------------------------------ lifecycle
    def start(self):
        for fn, name in ((self._fast_loop, "tm-fast"), (self._slow_loop, "tm-slow"),
                         (self._nv_loop, "tm-nvml"), (self._proc_loop, "tm-procs"), (self._disk_loop, "tm-disk")):
            threading.Thread(target=fn, name=name, daemon=True).start()

    def stop(self):
        self.stop_evt.set()

    def set_interval(self, ms):
        self.interval_ms = max(100, min(5000, int(ms)))

    def _sleep(self, ms):
        self.stop_evt.wait(ms / 1000)

    # ------------------------------------------------------------ loops
    def _fast_loop(self):
        while not self.stop_evt.is_set():
            t0 = time.perf_counter()
            try:
                self.fast.collect()
                q = self.fast
                f = {k: q.values(k) for k in q.counters}
                m = win.memory_status()
                f["mem"] = {"total": m.ullTotalPhys, "avail": m.ullAvailPhys, "load": m.dwMemoryLoad,
                            "commit_total": m.ullTotalPageFile, "commit_avail": m.ullAvailPageFile}
                with self.lock:
                    self.data["fast"] = f
                    self.data["t"] = time.time()
            except Exception as e:  # never let a counter hiccup kill the loop
                self.data["fast_err"] = repr(e)
            self._sleep(max(20, self.interval_ms - (time.perf_counter() - t0) * 1000))

    def _slow_loop(self):
        while not self.stop_evt.is_set():
            try:
                self.slow.collect()
                eng = self.slow.values("eng")
                pmem = self.slow.values("pmem")
                pmem_sh = self.slow.values("pmem_sh")
                engines, per_proc = {}, {}
                for inst, val in eng.items():
                    mm = ENGINE_RE.match(inst)
                    if not mm:
                        continue
                    pid, luid, idx, typ = int(mm.group(1)), mm.group(2).lower(), mm.group(3), mm.group(4)
                    e = engines.setdefault((luid, idx), {"type": typ, "util": 0.0})
                    e["util"] += val
                    if val > 0.01:
                        pp = per_proc.setdefault(pid, {})
                        key = (luid, typ)
                        pp[key] = pp.get(key, 0.0) + val
                vram = {}
                for inst, val in pmem.items():
                    mm = PROCMEM_RE.match(inst)
                    if mm and val > 0:
                        pid = int(mm.group(1))
                        vram[pid] = vram.get(pid, 0) + val
                shared = {}
                for inst, val in pmem_sh.items():
                    mm = PROCMEM_RE.match(inst)
                    if mm and val > 0:
                        pid = int(mm.group(1))
                        shared[pid] = shared.get(pid, 0) + val
                with self.lock:
                    self.data["slow"] = {"engines": engines, "per_proc": per_proc, "vram": vram, "shared": shared}
            except Exception as e:
                self.data["slow_err"] = repr(e)
            self._sleep(max(500, self.interval_ms))

    def _nv_loop(self):
        while not self.stop_evt.is_set() and self.nv.available:
            try:
                s = self.nv.sample(0)
                with self.lock:
                    self.data["nv"] = s
            except Exception as e:
                self.data["nv_err"] = repr(e)
            self._sleep(max(250, self.interval_ms))

    def _disk_loop(self):
        while not self.stop_evt.is_set():
            for d in self.disks:
                if d["bus"] == "NVMe":
                    try:
                        self.nvme_health[d["number"]] = disks.nvme_health(d["number"])
                    except Exception as e:
                        self.nvme_health[d["number"]] = {"error": repr(e)}
            self._sleep(60000)

    def _proc_loop(self):
        while not self.stop_evt.is_set():
            try:
                self._sample_processes()
            except Exception as e:
                self.data["proc_err"] = repr(e)
            self._sleep(1000)

    def _sample_processes(self):
        now = time.perf_counter()
        plist = win.list_processes()
        alive = set()
        rows = []
        try:
            wins = win.windows_by_pid()
        except Exception:
            wins = {}
        fg_pid, _ = win.foreground_pid()
        for p in plist:
            pid = p["pid"]
            if pid in (0, 4):
                continue
            alive.add(pid)
            ent = self._handles.get(pid)
            if ent is None:
                h = win.open_process(pid, win.PROCESS_QUERY_LIMITED_INFORMATION)
                if not h:
                    rows.append({"pid": pid, "ppid": p["ppid"], "name": p["name"], "path": "", "cpu": 0.0,
                                 "mem": 0, "io_r": 0.0, "io_w": 0.0, "access": False})
                    continue
                times = win.process_times(h)
                io = win.io_counters(h)
                ent = [h, times[0] if times else 0, p["name"], win.image_path(h),
                       (times[1] + times[2]) if times else 0,
                       io.ReadTransferCount if io else 0, io.WriteTransferCount if io else 0, now,
                       win.session_id(pid)]
                self._handles[pid] = ent
                cpu = io_r = io_w = 0.0
            else:
                h = ent[0]
                times = win.process_times(h)
                io = win.io_counters(h)
                dt = max(1e-3, now - ent[7])
                tot = (times[1] + times[2]) if times else ent[4]
                cpu = max(0.0, (tot - ent[4]) / 1e7 / dt / self.ncpu * 100)
                r = io.ReadTransferCount if io else ent[5]
                w = io.WriteTransferCount if io else ent[6]
                io_r, io_w = max(0, r - ent[5]) / dt, max(0, w - ent[6]) / dt
                ent[4], ent[5], ent[6], ent[7] = tot, r, w, now
            w_list = wins.get(pid, [])
            rows.append({"pid": pid, "ppid": p["ppid"], "name": ent[2], "path": ent[3], "cpu": round(cpu, 2),
                         "mem": win.private_bytes(ent[0]), "io_r": io_r, "io_w": io_w, "access": True,
                         "session": ent[8], "ctime": ent[1],
                         "window": max(w_list, key=lambda x: x[2])[1] if w_list else "",
                         "win_area": max((x[2] for x in w_list), default=0),
                         "hwnd": max(w_list, key=lambda x: x[2])[0] if w_list else None,
                         "fg": pid == fg_pid})
        for pid in list(self._handles):
            if pid not in alive:
                win.close(self._handles.pop(pid)[0])
        with self.lock:
            self.procs = rows
            self.windows = wins

    # ------------------------------------------------------------ views
    def process_table(self):
        """Processes enriched with GPU engine + VRAM numbers."""
        with self.lock:
            rows = [dict(r) for r in self.procs]
            slow = self.data.get("slow", {})
        per_proc, vram = slow.get("per_proc", {}), slow.get("vram", {})
        for r in rows:
            pp = per_proc.get(r["pid"], {})
            r["gpu3d"] = round(sum(v for (l, t), v in pp.items() if t.lower() == "3d"), 1)
            r["gpu_copy"] = round(sum(v for (l, t), v in pp.items() if t.lower() == "copy"), 1)
            r["gpu_video"] = round(sum(v for (l, t), v in pp.items() if t.lower().startswith("video")), 1)
            r["gpu"] = round(sum(pp.values()), 1)
            r["vram"] = vram.get(r["pid"], 0)
        return rows

    def game_candidates(self, rows=None):
        rows = rows or self.process_table()
        out = []
        for r in rows:
            name = r["name"].lower()
            if not r.get("win_area") or name in NOT_GAMES or r["pid"] == win.SELF_PID:
                continue
            score = r["gpu3d"] * 2 + min(r["cpu"], 30)
            reasons, fullscreen = [], False
            if r["gpu3d"] > 10:
                reasons.append("heavy 3D GPU use")
            if r.get("hwnd"):
                dev, rect = win.monitor_of_window(r["hwnd"])
                with self.lock:
                    wl = self.windows.get(r["pid"], [])
                wrect = max(wl, key=lambda x: x[2])[3] if wl else None
                if rect and wrect and wrect == rect:
                    fullscreen = True
                    score += 30
                    reasons.append("fullscreen window")
            if is_library(r.get("path", ""), r["gpu3d"], fullscreen):
                score += 60
                reasons.append("installed in a game library")
            if r.get("fg"):
                score += 5
            if score >= 20:
                out.append({"pid": r["pid"], "name": r["name"], "title": r["window"], "path": r["path"],
                            "score": round(score), "reasons": reasons, "gpu3d": r["gpu3d"]})
        out.sort(key=lambda x: -x["score"])
        return out

    def static_info(self):
        return {
            "cpu": self.cpu_name, "cores": [{"i": i, "cls": self.classes.get(i, "P"), "core": self.core_of.get(i, i)} for i in sorted(self.classes)],
            "adapters": [{k: v for k, v in a.items()} for a in self.adapters],
            "nvml": self.nv.available, "nv_name": self.nv.devices[0]["name"] if self.nv.available else None,
            "peak_vram_gbps": self.nv.devices[0].get("peak_vram_gbps") if self.nv.available else None,
            "pcie_max": self.nv.devices[0].get("pcie_max") if self.nv.available else None,
            "displays": self.displays, "disks": self.disks, "admin": win.is_admin(),
            "missing_counters": self.fast.missing + self.slow.missing,
        }

    def refresh_displays(self):
        self.displays = displays.list_displays()

    def snapshot(self):
        with self.lock:
            f = dict(self.data.get("fast", {}))
            s = dict(self.data.get("slow", {}))
            nv = dict(self.data.get("nv", {}))
            t = self.data.get("t", 0)
        snap = {"t": t, "interval_ms": self.interval_ms}
        snap["cpu"] = self._cpu(f)
        snap["mem"] = self._mem(f)
        snap["gpus"] = self._gpus(f, s, nv)
        snap["disks"] = self._disks(f)
        snap["net"] = self._net(f)
        snap["_nv_raw"] = nv
        return snap

    def _cpu(self, f):
        ct, cp, cf = f.get("cpu_time", {}), f.get("cpu_perf", {}), f.get("cpu_freq", {})
        by_idx = {}
        for inst in set(ct) | set(cp):
            try:
                by_idx[int(inst.split(",")[1])] = inst
            except (IndexError, ValueError):
                continue
        cores = []
        for idx in sorted(set(by_idx) | set(self.classes)):
            inst = by_idx.get(idx, "0,%d" % idx)
            load, base, perf = ct.get(inst), cf.get(inst), cp.get(inst)
            mhz = round(base * perf / 100) if base and perf is not None else None
            cores.append({"i": idx, "load": round(min(100, load), 1) if load is not None else None,
                          "mhz": mhz, "cls": self.classes.get(idx, "P")})
        total = ct.get("_Total") or ct.get("0,_Total")
        pw = f.get("power", {})
        pkg = next((v for k, v in pw.items() if k.endswith("PKG")), None)
        return {"cores": cores, "total": round(total, 1) if total is not None else None,
                "utility": round(f["cpu_util"].get("_Total", 0), 1) if f.get("cpu_util") else None,
                "pkg_w": round(pkg / 1000, 1) if pkg else None,
                "src": "PDH Processor Information (% Processor Time; clock = Processor Frequency x % Processor Performance)"}

    def _mem(self, f):
        m = f.get("mem", {})
        if not m:
            return {}
        one = lambda k: next(iter(f.get(k, {}).values()), None)
        standby = sum(one(k) or 0 for k in ("standby", "standby_core", "standby_res"))
        modified = one("modified") or 0
        return {"total": m["total"], "avail": m["avail"], "used": m["total"] - m["avail"], "load": m["load"],
                "in_use": max(0, m["total"] - m["avail"] - modified), "modified": modified,
                "standby_all": standby, "free": one("freezero"),
                "commit": one("commit"), "commit_limit": one("commit_lim"), "standby": one("standby"),
                "compressed": one("compressed"),
                "hard_faults_mbps": (one("pg_in") or 0) * 4096 / 1048576,
                "page_out_mbps": (one("pg_out") or 0) * 4096 / 1048576,
                "src": "GlobalMemoryStatusEx + PDH Memory"}

    def _gpus(self, f, s, nv):
        engines = s.get("engines", {})
        ded, sh = f.get("g_ded", {}), f.get("g_sh", {})
        ded_l = {ADAPTER_RE.match(k).group(1).lower(): v for k, v in ded.items() if ADAPTER_RE.match(k)}
        sh_l = {ADAPTER_RE.match(k).group(1).lower(): v for k, v in sh.items() if ADAPTER_RE.match(k)}
        out = []
        for a in self.adapters:
            luid = a["luid"]
            by_type = {}
            for (l, idx), e in engines.items():
                if l == luid:
                    by_type[e["type"]] = max(by_type.get(e["type"], 0), min(100, e["util"]))
            util = max(by_type.values()) if by_type else 0
            g = {"name": a["name"], "kind": a["kind"], "luid": luid,
                 "util": round(util, 1), "engines": {k: round(v, 1) for k, v in by_type.items()},
                 "ded_used": ded_l.get(luid), "ded_total": a["dedicated_total"],
                 "sh_used": sh_l.get(luid), "sh_total": a["shared_total"],
                 "src": "PDH GPU Engine / GPU Adapter Memory (same source as Task Manager)"}
            if a["vendor"] == 0x10DE and nv:
                g["nv"] = {k: nv.get(k) for k in ("util", "mem_busy", "gfx_clock", "mem_clock", "temp", "power_w",
                                                   "pcie_gen", "pcie_width", "vram_used", "vram_total")}
            out.append(g)
        return out

    def _disks(self, f):
        names = {d["number"]: d for d in self.disks}
        out = []
        for inst, rb in f.get("d_rb", {}).items():
            if inst == "_Total":
                continue
            try:
                num = int(inst.split()[0])
            except (ValueError, IndexError):
                continue
            g = lambda k: f.get(k, {}).get(inst)
            info = names.get(num, {})
            out.append({
                "num": num, "inst": inst, "model": info.get("model", "Disk %d" % num), "bus": info.get("bus", ""),
                "read_mbps": rb / 1048576, "write_mbps": (g("d_wb") or 0) / 1048576,
                "read_iops": g("d_r") or 0, "write_iops": g("d_w") or 0,
                "queue": g("d_q") or 0, "avg_queue": g("d_aq") or 0,
                "read_lat_ms": (g("d_lr") or 0) * 1000, "write_lat_ms": (g("d_lw") or 0) * 1000,
                "busy": max(0.0, 100 - (g("d_idle") or 100)),
                "health": self.nvme_health.get(num),
            })
        out.sort(key=lambda d: d["num"])
        return out

    def _net(self, f):
        rx, tx = f.get("n_rx", {}), f.get("n_tx", {})
        skip = ("loopback", "isatap", "teredo", "6to4", "pseudo")
        rx_t = sum(v for k, v in rx.items() if not any(s in k.lower() for s in skip))
        tx_t = sum(v for k, v in tx.items() if not any(s in k.lower() for s in skip))
        return {"rx_mbps": rx_t / 1048576, "tx_mbps": tx_t / 1048576}
