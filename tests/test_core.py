"""Unit tests for the parts that don't need admin or a running game.

Run:  python -m unittest discover -s tests -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import bench  # noqa: E402
import displays  # noqa: E402
import flow  # noqa: E402
import gamelock  # noqa: E402
import presentmon  # noqa: E402

# Exact headers from PresentMon v2.6.0 source (PresentMon/CsvOutput.cpp, WriteCsvHeader<FrameMetrics>),
# default flags (display, GPU and input tracking on; frame type off).
V2_HEADER = ("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,"
             "PresentMode,TimeInSeconds,MsBetweenSimulationStart,MsBetweenPresents,MsBetweenDisplayChange,"
             "MsInPresentAPI,MsRenderPresentLatency,MsUntilDisplayed,CPUStartTimeInSeconds,MsBetweenAppStart,"
             "MsCPUBusy,MsCPUWait,MsGPULatency,MsGPUTime,MsGPUBusy,MsGPUWait,MsAnimationError,AnimationTime,"
             "MsFlipDelay,MsAllInputToPhotonLatency,MsClickToPhotonLatency")
# Same source with --v2_metrics.
V2M_HEADER = ("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,"
              "PresentMode,CPUStartTime,FrameTime,CPUBusy,CPUWait,GPULatency,GPUTime,GPUBusy,GPUWait,"
              "DisplayLatency,DisplayedTime,AnimationError,AnimationTime,MsFlipDelay,"
              "AllInputToPhotonLatency,ClickToPhotonLatency")


def make_row(header, ft, cpu_busy=4.0, cpu_wait=1.0, gpu=5.0, disp=12.0, click="NA", inp="NA", swap="0x1"):
    v = {"Application": "cs2.exe", "ProcessID": "1234", "SwapChainAddress": swap, "PresentRuntime": "DXGI",
         "SyncInterval": "0", "PresentFlags": "0", "AllowsTearing": "1", "PresentMode": "Hardware: Independent Flip",
         "MsBetweenPresents": ft, "FrameTime": ft, "MsBetweenAppStart": ft, "MsBetweenDisplayChange": ft,
         "DisplayedTime": ft, "MsCPUBusy": cpu_busy, "CPUBusy": cpu_busy, "MsCPUWait": cpu_wait, "CPUWait": cpu_wait,
         "MsGPUTime": gpu, "GPUTime": gpu, "MsGPUBusy": gpu, "GPUBusy": gpu, "MsUntilDisplayed": disp,
         "DisplayLatency": disp, "MsAllInputToPhotonLatency": inp, "AllInputToPhotonLatency": inp,
         "MsClickToPhotonLatency": click, "ClickToPhotonLatency": click}
    return ",".join(str(v.get(h, "0.1")) for h in header.split(","))


def v2_row(ft, **kw):
    return make_row(V2_HEADER, ft, **kw)


class FrameStats(unittest.TestCase):
    def test_constant_frames(self):
        st = presentmon.frame_stats([{"ft": 5.0}] * 200)
        self.assertAlmostEqual(st["avg_fps"], 200.0)
        self.assertAlmostEqual(st["low1_fps"], 200.0)
        self.assertEqual(st["stutters"], 0)

    def test_one_percent_low_is_mean_of_slowest_one_percent(self):
        frames = [{"ft": 5.0}] * 990 + [{"ft": 20.0}] * 10   # slowest 1% = ten 20 ms frames
        st = presentmon.frame_stats(frames)
        self.assertAlmostEqual(st["low1_fps"], 50.0)
        self.assertAlmostEqual(st["avg_fps"], round(1000 * 1000 / (990 * 5 + 10 * 20), 1))
        self.assertEqual(st["stutters"], 10)
        self.assertAlmostEqual(st["low01_fps"], 50.0)

    def test_empty(self):
        self.assertEqual(presentmon.frame_stats([])["frames"], 0)


class PresentMonParsing(unittest.TestCase):
    def test_v2_columns_and_main_swapchain(self):
        pm = presentmon.PresentMon()
        pm._line(V2_HEADER + "\n")
        self.assertEqual(pm.status, "running")
        for _ in range(300):
            pm._line(v2_row(6.94, click="25.5", inp="24.0") + "\n")
        for _ in range(20):  # a second, minor swap chain (e.g. a launcher overlay) must be ignored
            pm._line(v2_row(33.3, swap="0x2") + "\n")
        live = pm.live(10)
        st = live["stats"]
        self.assertAlmostEqual(st["avg_fps"], 144.1, places=1)
        self.assertAlmostEqual(st["cpu_ms"], 5.0)
        self.assertAlmostEqual(st["gpu_ms"], 5.0)
        self.assertAlmostEqual(st["disp_lat_ms"], 12.0)
        self.assertAlmostEqual(st["click_ms"], 25.5)
        self.assertAlmostEqual(st["input_ms"], 24.0)
        self.assertEqual(live["meta"]["mode"], "Hardware: Independent Flip")
        self.assertTrue(live["has"]["click"])
        self.assertEqual(live["cols"]["disp_lat"], "MsUntilDisplayed")
        self.assertEqual(live["cols"]["ft"], "MsBetweenPresents")

    def test_v2_metrics_flag_columns(self):
        pm = presentmon.PresentMon()
        pm._line(V2M_HEADER)
        for _ in range(200):
            pm._line(make_row(V2M_HEADER, 5.0, cpu_busy=3.0, cpu_wait=2.0, gpu=4.0, disp=9.0, inp="15.0"))
        live = pm.live(10)
        st = live["stats"]
        self.assertAlmostEqual(st["avg_fps"], 200.0)
        self.assertAlmostEqual(st["cpu_ms"], 5.0)
        self.assertAlmostEqual(st["gpu_ms"], 4.0)
        self.assertAlmostEqual(st["disp_lat_ms"], 9.0)
        self.assertAlmostEqual(st["input_ms"], 15.0)
        self.assertEqual(live["cols"]["ft"], "FrameTime")
        self.assertEqual(live["cols"]["disp_lat"], "DisplayLatency")

    def test_v1_columns(self):
        pm = presentmon.PresentMon()
        pm._line("Application,ProcessID,SwapChainAddress,Runtime,SyncInterval,PresentFlags,AllowsTearing,PresentMode,"
                 "Dropped,TimeInSeconds,msInPresentAPI,msBetweenPresents,msUntilRenderComplete,msUntilDisplayed,msGPUActive\n")
        for _ in range(100):
            pm._line("game.exe,1,0x1,DXGI,0,0,0,Composed: Flip,0,1.0,0.1,10.0,8.0,16.0,7.5\n")
        st = pm.live()["stats"]
        self.assertAlmostEqual(st["avg_fps"], 100.0)
        self.assertAlmostEqual(st["gpu_ms"], 7.5)
        self.assertAlmostEqual(st["disp_lat_ms"], 16.0)

    def test_capture_window(self):
        pm = presentmon.PresentMon()
        pm._line(V2_HEADER)
        pm._line(v2_row(10))
        pm.begin_capture()
        for _ in range(50):
            pm._line(v2_row(8))
        cap = pm.end_capture()
        self.assertEqual(len(cap), 50)


class Bench(unittest.TestCase):
    def test_abba_order(self):
        self.assertEqual(bench.order(2), ["off", "on", "on", "off"])

    def test_verdicts(self):
        mk = lambda mode, fps, low: {"mode": mode, "stats": {"avg_fps": fps, "low1_fps": low}}
        runs = [mk("off", 100, 70), mk("on", 110, 71), mk("on", 111, 69), mk("off", 101, 71)]
        s = bench.summarize(runs)
        self.assertEqual(s["avg_fps"]["verdict"], "better with Game Lock")
        self.assertEqual(s["low1_fps"]["verdict"], "within run-to-run noise")
        single = bench.summarize([mk("off", 100, 70), mk("on", 120, 90)])
        self.assertEqual(single["avg_fps"]["verdict"], "need 2+ runs per mode to judge")


class Classify(unittest.TestCase):
    def test_protected(self):
        for name, cat in [("MsMpEng.exe", "security"), ("audiodg.exe", "audio"), ("EasyAntiCheat_EOS.exe", "anti-cheat"),
                          ("vgc.exe", "anti-cheat"), ("BEService.exe", "anti-cheat"), ("steamwebhelper.exe", "game launcher / overlay"),
                          ("dwm.exe", "system"), ("NVDisplay.Container.exe", "driver / hardware"), ("ctfmon.exe", "input"),
                          ("RazerAppEngine.exe", "driver / hardware")]:
            prot, c, _ = gamelock.classify(name)
            self.assertTrue(prot, name)
            self.assertEqual(c, cat, name)

    def test_limitable(self):
        self.assertEqual(gamelock.classify("brave.exe")[:2], (False, "app"))
        self.assertEqual(gamelock.classify("Discord.exe")[:2], (False, "caution"))
        self.assertEqual(gamelock.classify("SearchIndexer.exe", session=0)[:2], (False, "service"))
        self.assertTrue(gamelock.classify("anything.exe", game_tree=True)[0])


class Edid(unittest.TestCase):
    def test_parse(self):
        e = bytearray(128)
        e[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
        m = ((ord("S") - 64) << 10) | ((ord("A") - 64) << 5) | (ord("M") - 64)
        e[8:10] = m.to_bytes(2, "big")
        e[10:12] = (0x7393).to_bytes(2, "little")
        e[17] = 2023 - 1990
        e[54:72] = b"\x00\x00\x00\xfc\x00" + b"Odyssey G50SF\n"[:13]
        e[72:90] = b"\x00\x00\x00\xfd\x00" + bytes([48, 180 - 255 + 255, 30, 230, 25]) + b"\x00" * 8
        d = displays.parse_edid(bytes(e))
        self.assertEqual(d["mfg"], "SAM")
        self.assertEqual(d["name"], "Odyssey G50SF")
        self.assertEqual(d["year"], 2023)
        self.assertEqual(d["product_code"], "7393")

    def test_live_displays(self):
        ds = displays.list_displays()
        self.assertTrue(ds and all(d["hz"] > 0 for d in ds))


class Liveness(unittest.TestCase):
    """Regression: an exited game stayed 'alive' while PresentMon held a handle to it,
    so Lock kept targeting the dead PID after the game restarted (2026-11-19)."""

    def test_exited_process_with_open_handle_is_dead(self):
        import subprocess
        import time
        import win
        p = subprocess.Popen([r"C:\Windows\System32\PING.EXE", "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL)
        time.sleep(0.5)
        ct = win.create_time(p.pid)
        self.assertIsNotNone(ct)
        self.assertTrue(win.is_alive(p.pid, ct))
        held = win.open_process(p.pid)          # what PresentMon effectively did
        try:
            p.kill()
            p.wait()
            self.assertIsNotNone(win.open_process(p.pid), "precondition: dead PID still opens while a handle is held")
            self.assertIsNone(win.create_time(p.pid))
            self.assertFalse(win.is_alive(p.pid, ct))
            self.assertIsNone(win.proc_info(p.pid))
        finally:
            win.close(held)


class OwnWindow(unittest.TestCase):
    """Regression: ticking brave.exe in the lock list also throttled Game Lock's own
    Brave window (2026-12-04)."""

    def test_only_our_profile_counts(self):
        import subprocess
        import time
        from paths import DATA

        def stand_in(profile):
            return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "--user-data-dir=" + profile])

        ours = stand_in(os.path.join(DATA, "ui-profile"))
        other = stand_in(os.path.join(DATA, "someone-elses-profile"))
        try:
            time.sleep(0.5)
            self.assertTrue(gamelock.is_own_window(ours.pid))
            self.assertFalse(gamelock.is_own_window(other.pid))
        finally:
            for p in (ours, other):
                p.kill()
                p.wait()


class AppLockScoped(unittest.TestCase):
    """App lock with the test scope hook (only_names): it can only ever touch copies of ping.exe
    named gl_standin*.exe in a temp folder - nothing else on the machine matches."""

    @classmethod
    def setUpClass(cls):
        import shutil
        import tempfile
        cls.dir = tempfile.mkdtemp(prefix="gl_applock_")
        cls.exe = os.path.join(cls.dir, "gl_standin.exe")
        cls.ok_exe = os.path.join(cls.dir, "gl_standin_ok.exe")
        shutil.copy(r"C:\Windows\System32\PING.EXE", cls.exe)
        shutil.copy(r"C:\Windows\System32\PING.EXE", cls.ok_exe)

    def _spawn(self, exe):
        import subprocess
        return subprocess.Popen([exe, "-n", "30", "127.0.0.1"], stdout=subprocess.DEVNULL, creationflags=0x08000000)

    def _cfg(self, **kw):
        c = {"allow": [{"name": "OK", "match": ["gl_standin_ok.exe"]}], "only_names": {"gl_standin.exe", "gl_standin_ok.exe"}}
        c.update(kw)
        return c

    def test_dry_run_only_logs(self):
        import time
        import applock
        al = applock.AppLock()
        al.start(0, "", self._cfg(dry_run=True))
        p = self._spawn(self.exe)
        try:
            time.sleep(2.0)
            self.assertIsNone(p.poll(), "dry run must not kill")
            self.assertTrue(any("would block gl_standin.exe" in l["msg"] for l in al.public()["log"]))
        finally:
            al.stop()
            p.kill()

    def test_blocks_new_launch_allows_allowed_and_stops(self):
        import time
        import applock
        al = applock.AppLock()
        al.start(0, "", self._cfg())
        bad, good = self._spawn(self.exe), self._spawn(self.ok_exe)
        try:
            time.sleep(2.0)
            self.assertIsNotNone(bad.poll(), "not-allowed app should be closed within ~1 s")
            self.assertIsNone(good.poll(), "allowed app must keep running")
            al.stop()
            time.sleep(1.0)
            after = self._spawn(self.exe)
            time.sleep(1.6)
            self.assertIsNone(after.poll(), "after unlock apps may start again")
            after.kill()
        finally:
            al.stop()
            good.kill()
            bad.kill() if bad.poll() is None else None

    def test_close_running_is_opt_in(self):
        import time
        import applock
        p = self._spawn(self.exe)
        time.sleep(0.5)
        al = applock.AppLock()
        try:
            al.start(0, "", self._cfg())                    # default: existing apps untouched
            time.sleep(1.2)
            self.assertIsNone(p.poll())
            plan = al.plan_close(0, "", self._cfg())
            self.assertEqual([g["name"].lower() for g in plan], ["gl_standin.exe"])
            al.start(0, "", self._cfg(), close_running=True)  # opt-in: closes it
            for _ in range(20):
                if p.poll() is not None:
                    break
                time.sleep(0.1)
            self.assertIsNotNone(p.poll(), ("pid %d" % p.pid, [l["msg"] for l in al.public()["log"]]))
        finally:
            al.stop()
            if p.poll() is None:
                p.kill()

    def test_never_touches_windows_or_self(self):
        import applock
        import win
        al = applock.AppLock()
        al.cfg = {"allow": []}                              # no allow list, no test scope
        al.game = {}
        procs = {p["name"].lower(): p for p in win.list_processes()}
        for name in ("explorer.exe", "dwm.exe", "svchost.exe", "csrss.exe"):
            if name in procs:
                self.assertNotEqual(al.evaluate(procs[name])[0], "block", name)
        me = next(p for p in win.list_processes() if p["pid"] == win.SELF_PID)
        self.assertNotEqual(al.evaluate(me)[0], "block")


class MousePolling(unittest.TestCase):
    P = staticmethod(lambda ev, now: __import__("inputmon").InputMonitor._poll_stats(ev, now))

    def test_steady_1000hz(self):
        ev = [i * 1_000_000 for i in range(2000)]          # every 1 ms for 2 s
        self.assertEqual(self.P(ev, ev[-1])["nearest_std"], 1000)
        self.assertAlmostEqual(self.P(ev, ev[-1])["hz"], 1000, delta=15)

    def test_steady_8000hz(self):
        ev = [i * 125_000 for i in range(16000)]           # every 0.125 ms
        self.assertEqual(self.P(ev, ev[-1])["nearest_std"], 8000)

    def test_bursty_delivery_still_1000hz(self):
        # GIL contention: 5 reports handled 0.01 ms apart, then a 5 ms gap (still 1000 reports/s)
        ev, t = [], 0
        for _ in range(400):
            for k in range(5):
                ev.append(t + k * 10_000)
            t += 5_000_000
        r = self.P(ev, ev[-1])
        self.assertAlmostEqual(r["hz"], 1000, delta=20)

    def test_slow_motion_reads_low_but_no_crash(self):
        ev = [i * 8_000_000 for i in range(300)]           # 125 reports/s
        self.assertEqual(self.P(ev, ev[-1])["nearest_std"], 125)

    def test_idle(self):
        self.assertIsNone(self.P([1, 2, 3], 10))


class Flow(unittest.TestCase):
    def test_statuses(self):
        snap = {"disks": [{"read_mbps": 10, "write_mbps": 2, "busy": 5}], "net": {"rx_mbps": 1, "tx_mbps": 0.5},
                "mem": {"load": 50, "hard_faults_mbps": 0}, "cpu": {"total": 10},
                "gpus": [{"name": "RTX", "kind": "discrete", "util": 50, "ded_used": 1e9, "ded_total": 8e9, "nv": {"mem_busy": 20}}],
                "_nv_raw": {"pcie_rx_mbps": 300.0, "pcie_tx_mbps": 50.0, "vram_est_gbps": 40.0, "peak_vram_gbps": 256, "vram_now_peak_gbps": 200}}
        rows = [{"name": "cs2.exe", "pid": 1, "io_r": 0, "io_w": 0, "gpu_copy": 3.0, "gpu3d": 90.0, "vram": 3e9, "cpu": 40}]
        f = flow.build(snap, rows)
        L = {l["id"]: l for l in f["links"]}
        self.assertEqual(L["pcie_up"]["st"], "measured")
        self.assertAlmostEqual(L["pcie_up"]["mbps"], 300.0)
        self.assertIn("cs2.exe", L["pcie_up"]["op"])
        self.assertEqual(L["vram"]["st"], "estimated")
        self.assertEqual(L["cpu_ram"]["st"], "unavailable")
        self.assertAlmostEqual(L["vram"]["mbps"], 40 * 1024)


if __name__ == "__main__":
    unittest.main()
