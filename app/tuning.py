"""CPU tuning through Windows power settings + read-only G-Helper status.

What this does and does not change:
  * multiplier / voltage overclocking: never. That needs a low-level driver
    (MSR access), and anti-cheats flag those.
  * power limits (PL1/PL2) and GPU clock offsets: never written. If G-Helper
    (a tool for ASUS laptops) is installed, its values are SHOWN.
  * Windows processor power settings for the active plan: max/min processor
    state and energy-performance preference (P-cores and E-cores). Boost mode
    is shown read-only because G-Helper sets it per mode ("auto_boost").
Originals are saved to data/tuning-original.json and can be restored.
"""
import ctypes
import ctypes.wintypes as wt
import json
import os

import win
from paths import DATA

powrprof = ctypes.WinDLL("powrprof")
SUB_PROCESSOR = "54533251-82be-4824-96c1-47b60b740d00"
SETTINGS = {
    "boost": ("be337238-0d82-4146-a960-4f3749d470c7", "Processor boost mode"),
    "max_state": ("bc5038f7-23e0-4960-96da-33abaf5935ec", "Maximum processor state %"),
    "min_state": ("893dee8e-2bef-41e0-89c6-b55d0929964c", "Minimum processor state %"),
    "epp": ("36687f9e-e3a5-4dbf-b1dc-15eb381c6863", "Energy/performance preference, P-cores (0 = max performance)"),
    "epp_e": ("36687f9e-e3a5-4dbf-b1dc-15eb381c6864", "Energy/performance preference, E-cores (0 = max performance)"),
}
WRITABLE = ("max_state", "min_state", "epp", "epp_e")
BOOST_NAMES = ["Disabled", "Enabled", "Aggressive", "Efficient enabled", "Efficient aggressive",
               "Aggressive at guaranteed", "Efficient aggressive at guaranteed"]
PRESETS = {
    "performance": {"max_state": 100, "min_state": 5, "epp": 0, "epp_e": 10},
    "balanced": {"max_state": 100, "min_state": 5, "epp": 33, "epp_e": 50},
    # max_state stays 100: below 100% many CPUs switch their boost clock off.
    "cool": {"max_state": 100, "min_state": 5, "epp": 70, "epp_e": 85},
}
ORIG_FILE = os.path.join(DATA, "tuning-original.json")
powrprof.PowerReadACValueIndex.argtypes = [wt.HANDLE, ctypes.POINTER(win.GUID), ctypes.POINTER(win.GUID),
                                           ctypes.POINTER(win.GUID), ctypes.POINTER(wt.DWORD)]
powrprof.PowerWriteACValueIndex.argtypes = [wt.HANDLE, ctypes.POINTER(win.GUID), ctypes.POINTER(win.GUID),
                                            ctypes.POINTER(win.GUID), wt.DWORD]


def _g(s):
    return win.GUID.from_str(s)


def read_cpu():
    scheme = win.active_scheme()
    out = {"scheme": scheme, "values": {}}
    if not scheme:
        return out
    sg, sub = _g(scheme), _g(SUB_PROCESSOR)
    for key, (guid, label) in SETTINGS.items():
        v = wt.DWORD()
        if powrprof.PowerReadACValueIndex(None, ctypes.byref(sg), ctypes.byref(sub), ctypes.byref(_g(guid)), ctypes.byref(v)) == 0:
            out["values"][key] = {"v": v.value, "label": label, "writable": key in WRITABLE}
    b = out["values"].get("boost")
    if b:
        b["name"] = BOOST_NAMES[b["v"]] if b["v"] < len(BOOST_NAMES) else str(b["v"])
    out["has_original"] = os.path.exists(ORIG_FILE)
    return out


def write_cpu(values):
    """Write AC values for the active plan. Saves originals first (once)."""
    cur = read_cpu()
    scheme = cur["scheme"]
    if not scheme:
        return {"ok": False, "error": "no active power plan"}
    if not os.path.exists(ORIG_FILE):
        os.makedirs(DATA, exist_ok=True)
        with open(ORIG_FILE, "w", encoding="utf-8") as f:
            json.dump({"scheme": scheme, "values": {k: v["v"] for k, v in cur["values"].items() if k in WRITABLE}}, f)
    sg, sub = _g(scheme), _g(SUB_PROCESSOR)
    done, failed = [], []
    for key, val in values.items():
        if key not in WRITABLE:
            continue
        val = max(0, min(100, int(val)))
        r = powrprof.PowerWriteACValueIndex(None, ctypes.byref(sg), ctypes.byref(sub), ctypes.byref(_g(SETTINGS[key][0])), val)
        (done if r == 0 else failed).append("%s=%d%s" % (key, val, "" if r == 0 else " (error %d)" % r))
    win.set_active_scheme(scheme)   # re-activate so the new values apply now
    out = {"ok": not failed, "done": done, "failed": failed, "cpu": read_cpu()}
    if failed:
        out["error"] = "could not write: " + ", ".join(failed) + (" (needs administrator rights)" if not win.is_admin() else "")
    return out


def restore_cpu():
    try:
        with open(ORIG_FILE, encoding="utf-8") as f:
            orig = json.load(f)
    except (OSError, ValueError):
        return {"ok": False, "error": "nothing saved to restore"}
    if win.active_scheme() != orig["scheme"]:
        win.set_active_scheme(orig["scheme"])
    r = write_cpu(orig["values"])
    try:
        os.remove(ORIG_FILE)
    except OSError:
        pass
    r["restored"] = True
    r["cpu"] = read_cpu()
    return r


def ghelper():
    """Read-only view of G-Helper's active mode, power limits and GPU offsets."""
    path = os.path.expandvars(r"%APPDATA%\GHelper\config.json")
    try:
        with open(path, encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        return {"found": False}
    mode = c.get("performance_mode")
    names = {0: "Balanced", 1: "Turbo", 2: "Silent"}
    name = c.get("mode_name_%s" % mode) or names.get(mode, "mode %s" % mode)
    g = lambda k: c.get("%s_%s" % (k, mode))
    boost = g("auto_boost")
    gpu_modes = {0: "Eco (iGPU only)", 1: "Standard (hybrid)", 2: "Ultimate (dGPU only)", 3: "Optimized"}
    return {"found": True, "mode": mode, "mode_name": name,
            "cpu_limit_total_w": g("limit_total"), "cpu_limit_slow_w": g("limit_slow"), "cpu_limit_fast_w": g("limit_fast"),
            "cpu_limit_cpu_w": g("limit_cpu"), "auto_apply_power": bool(g("auto_apply_power")),
            "boost_mode": BOOST_NAMES[boost] if isinstance(boost, int) and boost < len(BOOST_NAMES) else None,
            "gpu_core_offset": g("gpu_core"), "gpu_mem_offset": g("gpu_memory"), "gpu_dynamic_boost_w": g("gpu_boost"),
            "gpu_clock_limit": g("gpu_clock_limit"), "gpu_temp_target": g("gpu_temp"),
            "gpu_mode": gpu_modes.get(c.get("gpu_mode"), c.get("gpu_mode")), "charge_limit": c.get("charge_limit"),
            "running": any(p["name"].lower() == "ghelper.exe" for p in win.list_processes())}
