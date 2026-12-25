"""Limiter verdicts, pre-flight checklist and the black-box recorder (no admin, no game needed)."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "app"))
os.environ.setdefault("GAMELOCK_DATA", tempfile.mkdtemp(prefix="gl-test-"))

import insights  # noqa: E402
import recorder  # noqa: E402


def stats(fps, cpu_busy=None, gpu_busy=None, gpu_ms=None, std=0.5, frames=600):
    ft = 1000 / fps
    return {"frames": frames, "avg_fps": fps, "p50_ms": ft, "ft_std_ms": std, "cpu_busy_ms": cpu_busy,
            "gpu_busy_ms": gpu_busy, "gpu_ms": gpu_ms, "cpu_ms": ft * 0.97}


class Limiter(unittest.TestCase):
    def test_gpu_bound(self):
        r = insights.limiter(stats(100, cpu_busy=4.0, gpu_busy=9.6), hz=144, sync="0", gpu_util=98)
        self.assertEqual(r["code"], "gpu")
        self.assertEqual(r["conf"], "high")
        self.assertEqual(r["st"], "estimated")
        self.assertIn("GPU busy", r["reasons"][0])

    def test_cpu_bound_uses_busy_not_cpu_frame_time(self):
        # cpu_ms (busy + wait) is ~ the whole frame in every case; only busy time may decide
        r = insights.limiter(stats(150, cpu_busy=3.0, gpu_busy=3.5), hz=144, sync="0")
        self.assertNotEqual(r["code"], "cpu")
        r = insights.limiter(stats(150, cpu_busy=6.4, gpu_busy=3.5), hz=144, sync="0")
        self.assertEqual(r["code"], "cpu")

    def test_vsync(self):
        r = insights.limiter(stats(144, cpu_busy=2.0, gpu_busy=3.0), hz=144, sync="1")
        self.assertEqual(r["code"], "vsync")

    def test_frame_cap(self):
        r = insights.limiter(stats(200, cpu_busy=2.0, gpu_busy=3.0, std=0.1), hz=144, sync="0")
        self.assertEqual(r["code"], "cap")

    def test_not_saturated_when_jittery(self):
        r = insights.limiter(stats(200, cpu_busy=2.0, gpu_busy=3.0, std=2.5), hz=144, sync="0")
        self.assertEqual(r["code"], "mixed")

    def test_gpu_time_fallback(self):
        r = insights.limiter(stats(100, gpu_ms=9.5), hz=144, sync="0")
        self.assertEqual(r["code"], "gpu")
        self.assertIn("GPU time", r["rule"])

    def test_no_frames(self):
        r = insights.limiter({"frames": 3}, hz=144)
        self.assertEqual(r["code"], "idle")
        r = insights.limiter(None)
        self.assertEqual(r["code"], "idle")

    def test_flags(self):
        r = insights.limiter(stats(100, gpu_busy=9.8), throttle=["power limit"], gpu_util=99, cpu_temp=97,
                             on_battery=True, top_bg={"name": "chrome.exe", "cpu": 12})
        kinds = {f["k"]: f["lvl"] for f in r["flags"]}
        self.assertEqual(kinds["pwr"], "amb")
        self.assertEqual(kinds["thermal"], "amb")
        self.assertIn("batt", kinds)
        self.assertIn("bg", kinds)
        r = insights.limiter(stats(100, gpu_busy=9.8), throttle=["power limit"], gpu_util=10)
        self.assertFalse(any(f["k"] == "pwr" for f in r["flags"]))   # idle GPU: power reason is meaningless


class Preflight(unittest.TestCase):
    def test_empty_context_does_not_crash(self):
        r = insights.preflight({})
        self.assertIn(r["verdict"], ("go", "caution", "nogo"))
        self.assertTrue(r["items"])

    def test_typical_battery_60hz(self):
        r = insights.preflight({
            "battery": {"present": True, "ac": False, "percent": 51},
            "display": {"name": "Built-in display", "hz": 60, "max_hz": 144},
            "scheme": "Balanced", "flags": {"game_mode": None, "hags": 2, "hvci": 1},
            "mem": {"total": 16e9, "avail": 4.7e9}, "bg": [{"name": "editor.exe", "cpu": 3}],
            "disk_busy": 9, "cpu_temp": 44, "min_state": 100, "ghelper": {"found": True, "mode_name": "Custom 1"},
            "nvml": False, "nvidia": True, "mouse_hz": None, "ping": {"n": 0}})
        by = {i["id"]: i for i in r["items"]}
        self.assertEqual(by["power"]["state"], "caution")
        self.assertEqual(by["refresh"]["state"], "caution")
        self.assertEqual(by["refresh"]["fix"]["key"], "display")
        self.assertEqual(by["minstate"]["state"], "caution")
        self.assertEqual(by["gamemode"]["state"], "go")
        self.assertEqual(by["dgpu"]["state"], "info")
        self.assertEqual(r["verdict"], "caution")
        for i in r["items"]:   # every fix points at an allowed target
            if i["fix"] and i["fix"]["kind"] == "open":
                self.assertIn(i["fix"]["key"], insights.OPEN_URIS)

    def test_desktop_with_radeon(self):
        r = insights.preflight({"battery": {"present": False, "ac": True}, "nvml": False, "nvidia": False,
                                "gpu": {"name": "AMD Radeon RX 7800 XT", "kind": "discrete"}})
        by = {i["id"]: i for i in r["items"]}
        self.assertNotIn("power", by)                    # no battery: nothing to say about a charger
        self.assertEqual(by["dgpu"]["state"], "go")
        self.assertIn("RX 7800 XT", by["dgpu"]["value"])

    def test_ping_states(self):
        good = insights.preflight({"ping": {"n": 30, "avg": 18, "loss": 0, "jitter": 2}})
        bad = insights.preflight({"ping": {"n": 30, "avg": 120, "loss": 0, "jitter": 2}})
        st = lambda r: next(i["state"] for i in r["items"] if i["id"] == "ping")
        self.assertEqual(st(good), "go")
        self.assertEqual(st(bad), "nogo")


class Recorder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="gl-rec-")

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def sample(self, fps=144.0, maxft=8.0, cput=70, ping=18, lock=1, thr=0):
        s = {k: None for k in recorder.FIELDS}
        s.update(fps=fps, maxft=maxft, cput=cput, ping=ping, lock=lock, thr=thr, cpuw=40.0, gpuw=80.0, stut=0, lim=1)
        return s

    def test_session_lifecycle_and_histogram_lows(self):
        r = recorder.Recorder(self.dir)
        t0 = 1_800_000_000.0
        for i in range(120):
            r.tick(self.sample(maxft=70.0 if i == 50 else 8.0, ping=-1 if i == 80 else 18), True, "cs2.exe", t0 + i)
            for _ in range(99):
                r.on_frame(6.9)
            r.on_frame(13.8 if i % 10 == 0 else 6.9)
        self.assertTrue(r.status()["active"])
        for i in range(recorder.IDLE_END_S):
            r.tick({}, False, "cs2.exe", t0 + 120 + i)
        self.assertFalse(r.status()["active"])
        lst = r.list()
        self.assertEqual(len(lst), 1)
        s = r.load(lst[0]["id"])
        self.assertFalse(s["partial"])
        self.assertEqual(len(s["t"]), 120)
        sm = s["summary"]
        self.assertEqual(sm["frames"], 120 * 100)
        self.assertAlmostEqual(sm["avg_fps"], 1000 / ((12 * 13.85 + 11988 * 6.95) / 12000), delta=1.5)
        self.assertLess(sm["low01_fps"], sm["avg_fps"])
        self.assertEqual(sm["ping_lost"], 1)
        self.assertAlmostEqual(sm["energy_wh"], 120 * 120 / 3600, delta=0.2)
        kinds = [e["kind"] for e in s["events"]]
        self.assertIn("hitch", kinds)
        self.assertIn("lost", kinds)
        json.dumps(s)   # serialisable

    def test_short_sessions_are_not_kept(self):
        r = recorder.Recorder(self.dir)
        for i in range(10):
            r.tick(self.sample(), True, "game.exe", 1000.0 + i)
        r.finish()
        self.assertEqual(r.list(), [])

    def test_game_switch_starts_a_new_session(self):
        r = recorder.Recorder(self.dir)
        for i in range(70):
            r.tick(self.sample(), True, "a.exe", 1000.0 + i)
        for i in range(70):
            r.tick(self.sample(), True, "b.exe", 1070.0 + i)
        r.finish()
        games = sorted(x["game"] for x in r.list())
        self.assertEqual(games, ["a.exe", "b.exe"])

    def test_disabled_records_nothing(self):
        r = recorder.Recorder(self.dir, enabled=lambda: False)
        for i in range(80):
            r.tick(self.sample(), True, "a.exe", 1000.0 + i)
        self.assertFalse(r.status()["active"])

    def test_make_sample_with_built_in_graphics_only(self):
        snap = {"cpu": {"total": 22, "cores": [{"load": 30, "mhz": 2400}, {"load": None, "mhz": None}]},
                "gpus": [{"name": "Intel(R) UHD Graphics", "kind": "integrated", "util": 6}],
                "mem": {"load": 71}, "disks": [{"read_mbps": 1, "write_mbps": 2}], "net": {"rx_mbps": 0.1, "tx_mbps": 0.01}}
        s = recorder.make_sample({"avg_fps": 142.6, "max_ms": 29.8, "p99_ms": 7.75, "stutters": 1, "cpu_busy_ms": 3.6,
                                  "gpu_busy_ms": 5.6}, snap, {"cpu_temp": 44, "power": {"cpu_w": 4.4}}, "gpu", None,
                                 False, None, True)
        self.assertEqual(s["gpu"], 6.0)          # the only GPU is the one that draws the game
        self.assertEqual(s["cpu"], 22.0)
        self.assertEqual(s["thr"], recorder.THR_BATT)
        self.assertEqual(s["lim"], recorder.LIM.index("gpu"))
        self.assertEqual(s["gpub"], 80)


if __name__ == "__main__":
    unittest.main()
