"""Preview of the window with made-up data: no game, no admin rights, nothing on this PC is read or changed.

    python tests\\ui_demo.py                 a gaming laptop (Intel + NVIDIA)
    python tests\\ui_demo.py --pc desktop    Ryzen + Radeon desktop, one drive, no battery
    python tests\\ui_demo.py --pc big        24-core desktop with four drives
    python tests\\ui_demo.py --pc office     4-core laptop with built-in graphics only

Then open the address it prints. Use it to check the layout on hardware you do not own.
Frame data has the exact format of PresentMon, so the Frames page runs its real code.
"""
import argparse
import math
import os
import random
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("GAMELOCK_DATA", os.path.join(tempfile.gettempdir(), "gamelock-demo"))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "app"))
sys.path.insert(0, HERE)

import disks  # noqa: E402
import insights  # noqa: E402
import netmon  # noqa: E402
import recorder  # noqa: E402
import sensors  # noqa: E402
import server  # noqa: E402
import tuning  # noqa: E402
import win  # noqa: E402
from test_core import V2_HEADER, v2_row  # noqa: E402

GB = 1 << 30
NV, AMD, INTEL = 0x10DE, 0x1002, 0x8086
PCS = {
    "laptop": dict(cpu="13th Gen Intel(R) Core(TM) i7-13700H", p=6, e=8, smt=True, ram=(2, 8, "DDR5", 4800), battery=True, asus=True,
                   ghz=(4.4, 3.4), gpus=[("NVIDIA GeForce RTX 4060 Laptop GPU", "discrete", NV, 8), ("Intel(R) Iris(R) Xe Graphics", "integrated", INTEL, 0.125)],
                   disks=[("NVMe", "Demo NVMe SSD 1TB", 1000), ("NVMe", "Demo NVMe SSD 2TB", 2000)], display=("Built-in display", 1920, 1080, 144)),
    "desktop": dict(cpu="AMD Ryzen 7 7800X3D 8-Core Processor", p=8, e=0, smt=True, ram=(2, 16, "DDR5", 6000), battery=False, asus=False,
                    ghz=(4.8, 0), gpus=[("AMD Radeon RX 7800 XT", "discrete", AMD, 16), ("AMD Radeon(TM) Graphics", "integrated", AMD, 0.5)],
                    disks=[("SATA", "Demo SATA SSD 1TB", 1000)], display=("27-inch monitor", 2560, 1440, 165)),
    "big": dict(cpu="Intel(R) Core(TM) i9-14900K", p=8, e=16, smt=True, ram=(4, 16, "DDR5", 5600), battery=False, asus=False,
                ghz=(5.6, 4.3), gpus=[("NVIDIA GeForce RTX 4080", "discrete", NV, 16), ("Intel(R) UHD Graphics 770", "integrated", INTEL, 0.125)],
                disks=[("NVMe", "Demo NVMe SSD 2TB", 2000), ("NVMe", "Demo NVMe SSD 1TB", 1000), ("SATA", "Demo SATA SSD 1TB", 1000), ("SATA", "Demo hard disk 8TB", 8000)],
                display=("32-inch monitor", 3840, 2160, 240)),
    "office": dict(cpu="Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz", p=4, e=0, smt=True, ram=(1, 8, "DDR4", 2400), battery=True, asus=False,
                   ghz=(3.1, 0), gpus=[("Intel(R) UHD Graphics 620", "integrated", INTEL, 0.125)],
                   disks=[("NVMe", "Demo NVMe SSD 256GB", 256)], display=("Built-in display", 1920, 1080, 60)),
}
APPS = [("chrome.exe", 1.6, 1.1, 1400, 0.3, 9), ("discord.exe", 0.9, 0.8, 420, 0.1, 4), ("steam.exe", 0.4, 0.2, 310, 0.6, 3), ("spotify.exe", 0.5, 0.3, 260, 0.05, 2),
        ("onedrive.exe", 0.3, 0, 140, 1.4, 1), ("code.exe", 0.6, 0.2, 780, 0.1, 5), ("dwm.exe", 0.7, 2.4, 160, 0, 1), ("audiodg.exe", 0.4, 0, 30, 0, 1),
        ("svchost.exe", 0.5, 0, 620, 0.2, 40), ("msmpeng.exe", 0.6, 0, 240, 0.4, 1)]


def feed(pm):
    pm._line(V2_HEADER)
    while True:
        ft = max(3.0, random.gauss(6.94, 0.35))
        if random.random() < 0.0015:
            ft *= random.uniform(1.8, 3.0)
        click = round(random.gauss(22, 2), 2) if random.random() < 0.05 else "NA"
        inp = click if click != "NA" else (round(random.gauss(21, 2), 2) if random.random() < 0.1 else "NA")
        pm._line(v2_row(round(ft, 3), cpu_busy=round(random.gauss(3.6, 0.3), 3), cpu_wait=round(ft - 4.2, 3),
                        gpu=round(random.gauss(6.6, 0.3), 3), disp=round(random.gauss(10.8, 0.8), 3), click=click, inp=inp))
        time.sleep(ft / 1000)


class FakePC:
    """Replaces every reading of the backend with a made-up one."""

    def __init__(self, app, name):
        pc = self.pc = PCS[name]
        self.app, self.t0 = app, time.time()
        smt = 2 if pc["smt"] else 1
        self.cores = [{"i": c * smt + k, "cls": "P", "core": c} for c in range(pc["p"]) for k in range(smt)]
        n = len(self.cores)
        self.cores += [{"i": n + k, "cls": "E", "core": pc["p"] + k} for k in range(pc["e"])]
        self.nv = any(g[2] == NV for g in pc["gpus"])
        self.gpu_w = {"laptop": 96, "big": 262}.get(name)
        self.cpu_w = 45 if name == "laptop" else 118 if name == "big" else 11 if name == "office" else None
        tm = app.tm
        app.settings["applock"]["allow"] = [{"name": "Discord", "match": ["discord.exe"]}, {"name": "Steam", "match": ["steam.exe"]}]
        app.applock.start = app.applock.plan_close = lambda *a, **k: []      # a preview must not act on this PC
        app.lock.lock = app.lock.unlock = lambda *a, **k: {"ok": False, "error": "this is a preview"}
        app.ram_clean = lambda action: {"ok": False, "results": [{"ok": False, "error": "this is a preview"}]}
        tuning.write_cpu = tuning.restore_cpu = netmon.nic_apply = netmon.nic_restore = lambda *a: {"ok": False, "error": "this is a preview"}
        app.open_uri = lambda key: {"ok": False, "error": "this is a preview"}
        tm.nv.available = self.nv
        tm.start = app._sensor_loop = app._start_watchdog = lambda: None
        tm.adapters = [{"name": g[0], "kind": g[1], "vendor": g[2], "luid": str(i), "dedicated_total": int(g[3] * GB),
                        "shared_total": 8 * GB} for i, g in enumerate(pc["gpus"])]
        d = pc["display"]
        tm.displays = [{"device": "D1", "gpu": pc["gpus"][-1][0] if pc["battery"] else pc["gpus"][0][0], "primary": True, "name": d[0], "vendor": "",
                        "pnp": "", "width": d[1], "height": d[2], "hz": d[3], "max_hz": d[3], "edid_max_hz": d[3], "year": 2024, "x": 0, "y": 0,
                        "frame_ms": round(1000 / d[3], 3)}]
        tm.refresh_displays = lambda: None
        tm.disks = [{"number": i, "bus": b, "model": m, "size": s * 10 ** 9} for i, (b, m, s) in enumerate(pc["disks"])]
        tm.nvme_health = {i: self.health(s) for i, (b, _m, s) in enumerate(pc["disks"]) if b == "NVMe"}
        tm.static_info = lambda: {
            "cpu": pc["cpu"], "cores": self.cores, "adapters": tm.adapters, "nvml": self.nv,
            "nv_name": pc["gpus"][0][0] if self.nv else None, "peak_vram_gbps": 256 if self.nv else None, "pcie_max": "PCIe 4.0 x8" if self.nv else None,
            "displays": tm.displays, "disks": tm.disks, "admin": True, "missing_counters": []}
        tm.snapshot, tm.process_table = self.snapshot, self.processes
        tm.game_candidates = lambda rows=None: [{"pid": os.getpid(), "name": "demo-game.exe", "title": "Demo Game", "path": "", "score": 160,
                                                 "reasons": ["heavy 3D GPU use", "fullscreen window"], "gpu3d": 92}]
        app.game_display = lambda: tm.displays[0]
        app.lock.game_tree = lambda pid, rows: {pid}
        count, size, typ, speed = pc["ram"]
        app._modules = [{"slot": "DIMM %d" % (i + 1), "bank": "", "size_mb": size * 1024, "type": typ, "speed": speed, "configured_speed": speed,
                         "maker": "Demo", "part": "Memory module"} for i in range(count)]
        disks.volumes = lambda: [{"letter": "CDEF"[i], "disk": i, "total": int(s * 0.93e9), "free": int(s * (0.21 + 0.12 * i) * 1e9)}
                                 for i, (_b, _m, s) in enumerate(pc["disks"])]
        disks.system_storage_settings = lambda: {"trim_enabled": True, "hibernate": 0, "pagefiles": []}
        insights.system_flags = lambda max_age=30: {"game_mode": 1, "hags": 2, "dvr": 0, "capture": 0, "hvci": 1}
        tuning.ghelper = lambda: {"found": False}
        tuning.read_cpu = lambda: {"scheme": "", "has_original": False, "values": {
            "max_state": {"v": 100}, "min_state": {"v": 5}, "epp": {"v": 33}, **({"epp_e": {"v": 50}} if pc["e"] else {}),
            "boost": {"v": 2, "name": "Aggressive"}}}
        win.list_schemes = lambda: [{"guid": "a", "name": "Balanced"}, {"guid": "b", "name": "High performance"}]
        win.active_scheme = lambda: "a"
        netmon.nic_read = lambda: {"ok": True, "adapter": "Ethernet", "has_original": False, "error": None, "props": [
            {"key": "*EEE", "name": "Energy-Efficient Ethernet", "value": "1", "low_latency": False},
            {"key": "*InterruptModeration", "name": "Interrupt Moderation", "value": "1", "low_latency": False}]}
        keys = [dict(k) for k in app.inp.snapshot()["hotkeys"]]
        app.inp.start, app.inp.on_hotkey = lambda: None, lambda *a: None
        app.inp.snapshot = lambda: {"ok": True, "error": None, "hotkeys": keys, "clicks_10s": 14, "keys_10s": 38,
                                    "mice": [{"name": "Gaming mouse", "vid": "", "pid": "", "vendor": "Demo", "events": 90412, "idle_s": 0.1, "moving": True,
                                              "hz": 1000, "interval_ms": 1.0, "poll_delay_ms": 0.5, "samples": 900, "nearest_std": 1000}],
                                    "keyboards": [{"name": "Keyboard", "vid": "", "pid": "", "vendor": "Demo", "events": 2114, "idle_s": 0.3}]}
        app.net.pinger, app.net.find_gateway, app.net.traffic = self, lambda: "10.0.0.1", lambda: (random.uniform(0.5, 4), random.choice([0.4, 0.6, 18]))
        app.net.gateway, app.net.gateway_t = "10.0.0.1", time.time() + 9e9
        for k in range(110):
            app.net.add_ping(self.ping("1.1.1.1"), self.ping("10.0.0.1"))
        for k, s in enumerate(app.net.spikes):
            s["t"] -= 14 + 31 * k
        self.batt = ({"present": True, "ac": True, "percent": 80, "volts": 15.9, "rate_w": 0.0, "charging": False, "discharging": False, "design_mwh": 90000,
                      "full_mwh": 86400, "capacity_mwh": 69100, "health_pct": 96.0, "cycles": 112} if pc["battery"] else {"ac": True, "present": False, "percent": None})
        app.energy.update(wh_cpu=31.0 if self.cpu_w else 0, wh_gpu=64.0 if self.gpu_w else 0, since=time.time() - 2900)
        app.sens.update(battery=self.batt)
        threading.Thread(target=self.sensors, daemon=True).start()

    # ---- readings
    def wave(self, mid, amp, k=0.0):
        t = time.time() - self.t0
        return mid + amp * (0.6 * math.sin(t / 7 + k) + 0.4 * math.sin(t / 2.3 + 2 * k)) + random.uniform(-amp, amp) * 0.15

    def ping(self, addr, timeout_ms=900):
        if addr != "1.1.1.1":
            return random.choice([1, 1, 2, 2, 3])
        return int(random.uniform(60, 130)) if random.random() < 0.02 else int(random.gauss(17, 1.6))

    @staticmethod
    def health(size):
        return {"percent_used": 4, "spare": 100, "spare_threshold": 10, "critical_warning": 0, "temp_c": 46, "tb_written": round(size * 0.0213, 2),
                "tb_read": round(size * 0.0301, 2), "host_writes": 1, "host_reads": 1, "busy_minutes": 1, "power_on_hours": 3120, "power_cycles": 1460,
                "unsafe_shutdowns": 21, "media_errors": 0, "error_log_entries": 0, "warn_temp_minutes": 0, "crit_temp_minutes": 0, "sensors_c": [],
                "model": "Demo NVMe SSD %s" % ("%dTB" % (size // 1000) if size >= 1000 else "%dGB" % size), "firmware": "1.0", "serial": "",
                "warn_temp_c": 83, "crit_temp_c": 88, "capacity_gb": size}

    def sensors(self):
        while True:
            cw, gw = (w and max(1, self.wave(w, w * 0.12, k)) for w, k in ((self.cpu_w, 1), (self.gpu_w, 2)))
            self.app.sens["power"] = sensors.power_summary(cw, gw, self.batt)
            self.app.sens["atk"] = ({"ok": True, "cpu_temp": round(self.wave(82, 3)), "fans": {"cpu": 4300, "gpu": 4500}} if self.pc["asus"]
                                    else {"ok": False, "error": "not an ASUS laptop"})
            if self.nv:
                self.app.tm.data["nv"] = {"temp": round(self.wave(71, 2)), "power_w": gw}
                lim = 115 if self.pc["battery"] else 320
                self.app.nv_limits = {"power_limit_w": lim, "enforced_limit_w": lim, "default_limit_w": lim, "limit_min_w": 5, "limit_max_w": lim * 1.2,
                                      "max_gfx_clock": 3105, "max_mem_clock": 8001, "slowdown_temp": 87, "throttle": []}
            time.sleep(1)

    def snapshot(self):
        pc, total = self.pc, 0
        cores = []
        for c in self.cores:
            load = max(1, min(100, self.wave(52 if c["cls"] == "P" else 24, 22, c["i"] * 1.7)))
            ghz = pc["ghz"][0] if c["cls"] == "P" else pc["ghz"][1]
            cores.append({"i": c["i"], "cls": c["cls"], "load": round(load, 1), "mhz": round(self.wave(ghz * 1000, 90, c["core"]))})
            total += load
        ram = pc["ram"][0] * pc["ram"][1] * GB * 0.985
        use = ram * self.wave(0.61, 0.01)
        cache, mod = ram * 0.27, ram * 0.02
        gpus = []
        for i, (name, kind, vendor, mem) in enumerate(pc["gpus"]):
            busy = i == 0
            g = {"name": name, "kind": kind, "luid": str(i), "util": round(min(99, self.wave(95, 3)) if busy else self.wave(6, 3), 1), "src": "demo",
                 "ded_used": mem * GB * (0.68 if busy else 0.4), "ded_total": mem * GB, "sh_used": 0.4 * GB, "sh_total": 8 * GB}
            g["engines"] = {"3D": g["util"], "Copy": round(self.wave(4, 3), 1) if busy else 0, "VideoDecode": 0, "VideoEncode": 0}
            if vendor == NV:
                g["nv"] = {"util": g["util"], "mem_busy": 41, "gfx_clock": round(self.wave(2520, 40)), "mem_clock": 8001, "temp": self.app.tm.data["nv"].get("temp"),
                           "power_w": self.app.tm.data["nv"].get("power_w"), "pcie_gen": 4, "pcie_width": 8, "vram_used": g["ded_used"], "vram_total": g["ded_total"]}
            gpus.append(g)
        dd = []
        for i, d in enumerate(self.app.tm.disks):
            r, w = (max(0.0, self.wave(a, a, i + k)) for a, k in ((38 / (i + 1), 0), (6 / (i + 1), 3)))
            dd.append({"num": i, "inst": "%d %s:" % (i, "CDEF"[i]), "model": d["model"], "bus": d["bus"], "read_mbps": r, "write_mbps": w, "read_iops": r * 14,
                       "write_iops": w * 20, "queue": 0, "avg_queue": 0.04, "read_lat_ms": 0.12, "write_lat_ms": 0.05, "busy": min(99, r / 4), "health": None})
        return {"t": time.time(), "interval_ms": self.app.tm.interval_ms,
                "cpu": {"cores": cores, "total": round(total / len(cores), 1), "utility": None, "src": "demo",
                        "pkg_w": self.app.sens.get("power", {}).get("cpu_w")},
                "mem": {"total": ram, "avail": ram - use, "used": use, "load": round(100 * use / ram), "in_use": use - mod, "modified": mod, "standby_all": cache,
                        "free": ram - use - cache, "commit": use * 1.4, "commit_limit": ram * 1.6, "standby": cache, "compressed": 0, "hard_faults_mbps": 0.02,
                        "page_out_mbps": 0, "src": "demo"},
                "gpus": gpus, "disks": dd, "net": {"rx_mbps": max(0, self.wave(0.3, 0.2)), "tx_mbps": max(0, self.wave(0.05, 0.03))},
                "_nv_raw": {"pcie_rx_mbps": self.wave(820, 300), "pcie_tx_mbps": self.wave(120, 60), "vram_est_gbps": self.wave(105, 10),
                            "vram_now_peak_gbps": 256, "peak_vram_gbps": 256} if self.nv else {}}

    def processes(self):
        me = os.getpid()
        row = lambda pid, name, cpu, gpu, mem, io, **k: dict(
            {"pid": pid, "ppid": 0, "name": name, "path": "", "cpu": cpu, "mem": mem * 1048576, "io_r": io * 700000, "io_w": io * 300000, "access": True, "session": 1,
             "ctime": 1, "window": "", "win_area": 0, "hwnd": None, "fg": False, "gpu3d": gpu, "gpu_copy": 0, "gpu_video": 0, "gpu": gpu, "vram": gpu * 90 * 1048576}, **k)
        rows = [row(me, "demo-game.exe", 34, 92, 5200, 30, window="Demo Game", win_area=9, fg=True, gpu_copy=4, vram=5.1 * GB)]
        n = 1
        for name, cpu, gpu, mem, io, count in APPS:
            for k in range(count):
                n += 1
                rows.append(row(0x7FFF0000 + n * 4, name, round(abs(self.wave(cpu, cpu * 0.3, n)) / count, 2), round(gpu / count, 1), mem / count, io / count,
                                window=name[:-4].title() if k == 0 and mem > 200 else "", win_area=5 if k == 0 and mem > 200 else 0))
        return rows


def demo_session(folder):
    """One finished 40-minute recording for the Black box page."""
    rec = recorder.Recorder(folder)
    if rec.list():
        return
    t0 = time.time() - 9000
    for i in range(2400):
        s = {k: None for k in recorder.FIELDS}
        heat = min(1, i / 500)
        s.update(fps=round(140 + 6 * math.sin(i / 60) + random.gauss(0, 2), 1), maxft=round(random.uniform(8, 11) if random.random() > 0.006 else random.uniform(30, 75), 1),
                 p99=9.1, stut=0, cpub=52, gpub=95, cpu=round(random.gauss(41, 4)), cpumax=80, mhz=4300, cpuw=round(random.gauss(44, 3), 1),
                 cput=round(58 + 26 * heat + random.gauss(0, 1)), gpu=95, gput=round(52 + 19 * heat + random.gauss(0, 1)), gpuw=round(random.gauss(95, 4), 1),
                 mem=62, ping=random.randint(90, 150) if random.random() < 0.002 else round(random.gauss(17, 1.5)), lock=int(i > 20), thr=0, lim=recorder.LIM.index("gpu"))
        rec.tick(s, True, "demo-game.exe", t0 + i)
        for _ in range(140):
            rec.on_frame(random.gauss(7.0, 0.4))
    rec.finish()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pc", choices=sorted(PCS), default="laptop")
    ap.add_argument("--port", type=int, default=8872)
    ap.add_argument("--locked", action="store_true", help="show the page as if the lock were on")
    a = ap.parse_args()
    app = server.App(a.port)
    app.settings["auto_detect"] = False
    demo_session(os.path.join(server.DATA, "sessions"))
    FakePC(app, a.pc)
    me = os.getpid()
    app.target = {"pid": me, "name": "demo-game.exe", "path": "", "ctime": win.create_time(me), "auto": False, "title": "Demo Game"}
    app.pm.target = {"pid": me, "name": "demo-game.exe"}
    if a.locked:
        names, t = ["chrome.exe", "code.exe", "onedrive.exe", "spotify.exe"], time.time() - 754
        app.lock.public_state = lambda: {"locked": True, "game": {"pid": me, "name": "demo-game.exe"}, "started": t, "opts": app.settings["opts"],
                                         "limit_names": names, "limited_count": 17, "power": {"from": "a"}, "log": [{"t": t, "msg": "Locked demo-game.exe (preview)"}]}
    threading.Thread(target=feed, args=(app.pm,), daemon=True).start()
    srv = server.QuietServer(("127.0.0.1", a.port), server.make_handler(app))
    app.start()
    print("demo: http://127.0.0.1:%d/?t=%s" % (a.port, app.token), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
