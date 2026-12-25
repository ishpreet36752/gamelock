"""Repeatable A/B benchmark: same scene, Game Lock OFF vs ON.

Runs alternate in ABBA order (off, on, on, off, ...) so slow drifts such as
heat soak hit both modes equally. Every run gets the same warm-up and
capture length. A difference is only called real when it is bigger than the
run-to-run spread inside each mode.
"""
import json
import os
import statistics
import threading
import time

from paths import DATA
from presentmon import frame_stats

BENCH_DIR = os.path.join(DATA, "benchmarks")
METRICS = [("avg_fps", "Average FPS", True), ("low1_fps", "1% low FPS", True), ("low01_fps", "0.1% low FPS", True),
           ("p99_ms", "99th pct frame time (ms)", False), ("ft_std_ms", "Frame-time std dev (ms)", False),
           ("stutters", "Stutters (>2x median)", False), ("cpu_ms", "CPU frame time (ms)", False),
           ("gpu_ms", "GPU frame time (ms)", False), ("disp_lat_ms", "Present-to-display latency (ms)", False),
           ("input_ms", "Input-to-photon latency (ms)", False)]


def order(rounds):
    seq = []
    for i in range(rounds):
        seq += ["off", "on"] if i % 2 == 0 else ["on", "off"]
    return seq


def summarize(runs):
    out = {}
    for key, label, higher_better in METRICS:
        vals = {m: [r["stats"].get(key) for r in runs if r["mode"] == m and r["stats"].get(key) is not None]
                for m in ("off", "on")}
        if not vals["off"] or not vals["on"]:
            continue
        a, b = statistics.mean(vals["off"]), statistics.mean(vals["on"])
        spread = max((max(v) - min(v)) for v in vals.values()) if all(len(v) > 1 for v in vals.values()) else None
        diff = b - a
        pct = (diff / a * 100) if a else None
        better = (diff > 0) == higher_better
        if spread is None:
            verdict = "need 2+ runs per mode to judge"
        elif abs(diff) <= spread:
            verdict = "within run-to-run noise"
        else:
            verdict = "better with Game Lock" if better else "worse with Game Lock"
        out[key] = {"label": label, "off": round(a, 2), "on": round(b, 2), "diff": round(diff, 2),
                    "pct": round(pct, 1) if pct is not None else None, "spread": round(spread, 2) if spread is not None else None,
                    "verdict": verdict, "higher_better": higher_better,
                    "runs_off": [round(x, 2) for x in vals["off"]], "runs_on": [round(x, 2) for x in vals["on"]]}
    return out


class Benchmark:
    def __init__(self, pm, lock_fn, unlock_fn, is_locked, restore_fn=None):
        self.pm = pm
        self.lock_fn, self.unlock_fn, self.is_locked = lock_fn, unlock_fn, is_locked
        self.restore_fn = restore_fn or lock_fn   # full re-lock (incl. app lock) after the benchmark
        self.status = {"state": "idle"}
        self._abort = threading.Event()
        self.thread = None

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def start(self, cfg):
        if self.running:
            return {"ok": False, "error": "a benchmark is already running"}
        if self.pm.status != "running":
            return {"ok": False, "error": "frame capture is not running - pick the game first (PresentMon: %s %s)"
                    % (self.pm.status, self.pm.error)}
        cfg = {"duration": max(10, min(600, int(cfg.get("duration", 60)))),
               "warmup": max(3, min(120, int(cfg.get("warmup", 10)))),
               "rounds": max(1, min(5, int(cfg.get("rounds", 2)))),
               "scene": (cfg.get("scene") or "")[:200],
               "game_pid": cfg["game_pid"], "game_name": cfg.get("game_name", ""),
               "limit": cfg.get("limit", []), "opts": cfg.get("opts", {})}
        self._abort.clear()
        self.thread = threading.Thread(target=self._run, args=(cfg,), daemon=True, name="bench")
        self.thread.start()
        return {"ok": True}

    def stop(self):
        self._abort.set()

    def _wait(self, seconds, phase, i, n, mode):
        end = time.time() + seconds
        while time.time() < end:
            if self._abort.is_set():
                return False
            self.status.update({"phase": phase, "remaining": round(end - time.time(), 1), "run": i + 1,
                                "runs": n, "mode": mode})
            time.sleep(0.2)
        return True

    def _run(self, cfg):
        seq = order(cfg["rounds"])
        runs = []
        was_locked = self.is_locked()
        self.status = {"state": "running", "cfg": cfg, "runs_done": [], "phase": "starting"}
        try:
            for i, mode in enumerate(seq):
                if mode == "on":
                    r = self.lock_fn(cfg["game_pid"], cfg["limit"], cfg["opts"])
                    if not r.get("ok"):
                        raise RuntimeError("lock failed: %s" % r.get("error"))
                else:
                    self.unlock_fn("benchmark")
                if not self._wait(cfg["warmup"], "warm-up", i, len(seq), mode):
                    raise InterruptedError
                self.pm.begin_capture()
                ok = self._wait(cfg["duration"], "capturing", i, len(seq), mode)
                frames = self.pm.end_capture()
                if not ok:
                    raise InterruptedError
                st = frame_stats(frames)
                if st.get("frames", 0) < 50:
                    raise RuntimeError("only %d frames captured in run %d - is the game in focus and rendering?"
                                       % (st.get("frames", 0), i + 1))
                run = {"i": i + 1, "mode": mode, "stats": st, "t": time.time()}
                runs.append(run)
                self.status["runs_done"] = runs
            result = {"id": time.strftime("%Y%m%d-%H%M%S"), "game": cfg["game_name"], "scene": cfg["scene"],
                      "cfg": {k: v for k, v in cfg.items() if k != "game_pid"}, "order": seq, "runs": runs,
                      "summary": summarize(runs), "finished": time.time()}
            os.makedirs(BENCH_DIR, exist_ok=True)
            with open(os.path.join(BENCH_DIR, result["id"] + ".json"), "w", encoding="utf-8") as f:
                json.dump(result, f, indent=1)
            self.status = {"state": "done", "result": result}
        except InterruptedError:
            self.pm.end_capture()
            self.status = {"state": "aborted", "runs_done": runs}
        except Exception as e:
            self.pm.end_capture()
            self.status = {"state": "error", "error": str(e), "runs_done": runs}
        finally:
            if was_locked:   # put the user's own lock back exactly (app lock included)
                if self.is_locked():
                    self.unlock_fn("benchmark finished")
                self.restore_fn(cfg["game_pid"], cfg["limit"], cfg["opts"])
            elif not was_locked and self.is_locked():
                self.unlock_fn("benchmark finished")


def list_results():
    out = []
    if not os.path.isdir(BENCH_DIR):
        return out
    for fn in sorted(os.listdir(BENCH_DIR), reverse=True):
        if fn.endswith(".json"):
            try:
                with open(os.path.join(BENCH_DIR, fn), encoding="utf-8") as f:
                    r = json.load(f)
                out.append(r)
            except (OSError, ValueError):
                pass
    return out[:30]
