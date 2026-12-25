"""Live analysis for the UI.

limiter()   what is holding the frame rate back right now (GPU, CPU, a cap,
            VSync), from PresentMon busy times, plus flags for thermal,
            power-limit, battery and background load.
preflight() a checklist before playing, built from readings the app already
            has plus a few read-only registry values.

Both are inferences from measured data, so the UI labels them "estimated" and
shows the rule that produced each verdict. Nothing here changes the system.
"""
import time

try:
    import winreg
except ImportError:      # non-Windows test runs
    winreg = None

CPU_TJMAX = 100          # typical junction limit; most laptop chips throttle at 95 to 105 degrees C
THROTTLE_POWER = {"power limit", "power brake"}
THROTTLE_THERMAL = {"software thermal limit", "hardware thermal limit", "hardware slowdown"}
BUSY_HI = 0.85           # a side is "the limit" when busy for >= 85% of each frame
BUSY_LO = 0.80


def _f(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def flags(throttle=None, gpu_util=None, cpu_temp=None, on_battery=False, top_bg=None):
    """Conditions that cost frames regardless of which side is the bottleneck."""
    out = []
    thr = set(throttle or [])
    if thr & THROTTLE_POWER and (gpu_util or 0) >= 50:
        out.append({"k": "pwr", "lvl": "amb", "text": "GPU is at its power limit (NVML clock reason)"})
    if thr & THROTTLE_THERMAL:
        hard = bool(thr & {"hardware thermal limit", "hardware slowdown"})
        out.append({"k": "thermal", "lvl": "red" if hard else "amb",
                    "text": "GPU thermal slowdown (NVML: %s)" % ", ".join(sorted(thr & THROTTLE_THERMAL))})
    if cpu_temp is not None and cpu_temp >= CPU_TJMAX - 5:
        out.append({"k": "thermal", "lvl": "red" if cpu_temp >= CPU_TJMAX - 2 else "amb",
                    "text": "CPU at %d °C, close to the typical %d °C limit: clocks are likely held back" % (cpu_temp, CPU_TJMAX)})
    if on_battery:
        out.append({"k": "batt", "lvl": "amb", "text": "On battery: CPU and GPU run at much lower power limits"})
    if top_bg and (top_bg.get("cpu") or 0) >= 8:
        out.append({"k": "bg", "lvl": "amb",
                    "text": "%s uses %.0f%% of the CPU in the background" % (top_bg.get("name", "?"), top_bg["cpu"])})
    return out


def limiter(stats, has=None, hz=None, sync=None, throttle=None, cpu_temp=None, gpu_util=None,
            on_battery=False, top_bg=None):
    """Classify the last stats window.

    Uses busy time, never CPU frame time: PresentMon's CPU frame time is busy + wait,
    which always adds up to roughly the whole frame and would read as CPU-bound.
    """
    st = stats or {}
    has = has or {}
    out = {"code": "idle", "label": "No frames", "conf": "low", "rule": "", "reasons": [],
           "cpu_ratio": None, "gpu_ratio": None, "ft_ms": None, "fps": None,
           "flags": flags(throttle, gpu_util, cpu_temp, on_battery, top_bg), "st": "estimated"}
    n = st.get("frames") or 0
    fps = _f(st.get("avg_fps"))
    if n < 30 or not fps:
        out["rule"] = "needs at least 30 frames from PresentMon"
        return out
    ft = 1000.0 / fps
    cb = _f(st.get("cpu_busy_ms"))
    gb = _f(st.get("gpu_busy_ms"))
    gsrc = "GPU busy"
    if gb is None:
        gb, gsrc = _f(st.get("gpu_ms")), "GPU time"
    cr = cb / ft if cb is not None else None
    gr = gb / ft if gb is not None else None
    out.update({"ft_ms": round(ft, 2), "fps": round(fps, 1),
                "cpu_ratio": round(min(cr, 1.5), 3) if cr is not None else None,
                "gpu_ratio": round(min(gr, 1.5), 3) if gr is not None else None})
    reasons = []
    if gb is not None:
        reasons.append("%s %.2f of %.2f ms per frame (%.0f%%)" % (gsrc, gb, ft, 100 * gr))
    if cb is not None:
        reasons.append("CPU busy %.2f of %.2f ms per frame (%.0f%%)" % (cb, ft, 100 * cr))
    refresh = 1000.0 / hz if hz else None
    if refresh:
        reasons.append("frame time %.2f ms = %.0f FPS; display refresh %.2f ms (%d Hz)" % (ft, fps, refresh, round(hz)))
    try:
        sync_i = int(float(sync)) if sync not in (None, "", "NA") else None
    except ValueError:
        sync_i = None
    p50 = _f(st.get("p50_ms")) or ft
    std = _f(st.get("ft_std_ms"))
    steady = std is not None and std <= max(0.15, 0.06 * p50)

    if sync_i and sync_i >= 1 and refresh and abs(ft - refresh * sync_i) <= 0.04 * refresh * sync_i:
        code, label = "vsync", "VSync-capped"
        rule = "sync interval %d and frame time equals %d refresh interval%s" % (sync_i, sync_i, "s" if sync_i > 1 else "")
        conf = "high"
    elif gr is not None and gr >= BUSY_HI:
        code, label = "gpu", "GPU-bound"
        rule = "%s >= %d%% of frame time" % (gsrc, BUSY_HI * 100)
        conf = "high" if gr >= 0.93 or (gpu_util or 0) >= 90 else "medium"
    elif cr is not None and cr >= BUSY_HI and (gr is None or gr < BUSY_LO):
        code, label = "cpu", "CPU-bound"
        rule = "CPU busy >= %d%% of frame time while %s < %d%%" % (BUSY_HI * 100, gsrc, BUSY_LO * 100)
        conf = "high" if cr >= 0.93 else "medium"
    elif steady and (cr is None or cr < BUSY_LO) and (gr is None or gr < BUSY_LO):
        code, label = "cap", "Frame-capped"
        rule = "steady frame time (sigma %.2f ms) with CPU and GPU both under %d%% busy: fps_max, Reflex or a limiter" % (
            std, BUSY_LO * 100)
        conf = "medium"
    elif cr is None and gr is not None and gr < 0.7:
        code, label = "cpu", "Likely CPU-side"
        rule = "%s under 70%% of frame time and no CPU busy column to confirm" % gsrc
        conf = "low"
    else:
        code, label = "mixed", "Not saturated"
        rule = "neither CPU nor GPU is busy for %d%% of each frame: the game's pacing, the driver queue or sync" % (
            BUSY_HI * 100)
        conf = "low"
    out.update({"code": code, "label": label, "rule": rule, "conf": conf, "reasons": reasons})
    return out


# ---------------------------------------------------------------- registry (read-only)
def _reg(root, path, name):
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


_FLAGS = {"t": 0, "v": {}}


def system_flags(max_age=30):
    """Windows gaming settings, read from the registry (cached)."""
    if time.time() - _FLAGS["t"] < max_age:
        return _FLAGS["v"]
    if winreg is None:
        return {}
    HKCU, HKLM = winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE
    v = {
        "game_mode": _reg(HKCU, r"Software\Microsoft\GameBar", "AutoGameModeEnabled"),
        "hags": _reg(HKLM, r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode"),
        "dvr": _reg(HKCU, r"System\GameConfigStore", "GameDVR_Enabled"),
        "capture": _reg(HKCU, r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled"),
        "hvci": _reg(HKLM, r"SYSTEM\CurrentControlSet\Control\DeviceGuard\Scenarios\HypervisorEnforcedCodeIntegrity",
                     "Enabled"),
    }
    _FLAGS.update(t=time.time(), v=v)
    return v


# ---------------------------------------------------------------- pre-flight
OPEN_URIS = {   # the only things /api/open may launch
    "display": "ms-settings:display-advanced",
    "gamemode": "ms-settings:gaming-gamemode",
    "graphics": "ms-settings:display-advancedgraphics",
    "capture": "ms-settings:gaming-gamedvr",
    "coreiso": "windowsdefender://coreisolation",
    "power": "ms-settings:powersleep",
}


def _item(id_, group, title, state, value, detail, fix=None, st="measured"):
    return {"id": id_, "group": group, "title": title, "state": state, "value": value, "detail": detail,
            "fix": fix, "st": st}


def preflight(c):
    """c: dict of readings (see server.preflight_ctx). Every key may be missing.

    state: go | caution | nogo | info | unknown
    """
    items = []
    b = c.get("battery") or {}
    if b.get("present"):
        if b.get("ac"):
            items.append(_item("power", "Power", "Charger", "go", "connected",
                               "Full power limits for CPU and GPU."))
        else:
            items.append(_item("power", "Power", "Charger", "caution", "on battery %s%%" % b.get("percent", "--"),
                               "On battery a laptop cuts CPU and GPU power hard and its graphics chip may sleep. "
                               "Plug in before playing."))
    elif not b:      # {"present": False} = a desktop PC: nothing to check
        items.append(_item("power", "Power", "Charger", "unknown", "no battery data", "Battery driver not read yet."))

    d = c.get("display") or {}
    if d.get("hz"):
        mx = d.get("max_hz") or d["hz"]
        if d["hz"] >= mx:
            items.append(_item("refresh", "Display", "Refresh rate", "go", "%d Hz" % d["hz"],
                               "%s runs at its highest refresh rate." % (d.get("name") or "The display")))
        else:
            items.append(_item("refresh", "Display", "Refresh rate", "caution", "%d of %d Hz" % (d["hz"], mx),
                               "%s supports %d Hz but runs at %d Hz (some laptops drop to 60 Hz on battery). "
                               "Higher refresh = smoother and lower latency." % (d.get("name") or "The display", mx, d["hz"]),
                               {"kind": "open", "key": "display", "label": "Display settings"}))
    else:
        items.append(_item("refresh", "Display", "Refresh rate", "unknown", "--", "No display information."))

    scheme = (c.get("scheme") or "").strip()
    if scheme:
        hi = any(w in scheme.lower() for w in ("ultimate", "high perf", "bitsum", "performance"))
        items.append(_item("plan", "Power", "Power plan", "go" if hi else "info", scheme,
                           "A performance plan is active." if hi else
                           ("Game Lock switches to High/Ultimate performance while locked." if c.get("lock_sets_plan")
                            else "Turn on the power plan option on the Lock page to switch while playing.")))

    f = c.get("flags") or {}
    gm = f.get("game_mode")
    if gm == 0:
        items.append(_item("gamemode", "Windows", "Game Mode", "caution", "off",
                           "Game Mode stops Windows Update installs and driver installs during play and favours the game.",
                           {"kind": "open", "key": "gamemode", "label": "Game Mode settings"}, "measured"))
    else:
        items.append(_item("gamemode", "Windows", "Game Mode", "go", "on" if gm == 1 else "on (default)",
                           "Windows favours the foreground game.", None, "measured"))
    if f.get("dvr") == 1 or f.get("capture") == 1:
        items.append(_item("capture", "Windows", "Background recording", "caution", "on",
                           "Xbox Game Bar captures in the background, which costs a few percent of FPS.",
                           {"kind": "open", "key": "capture", "label": "Capture settings"}))
    else:
        items.append(_item("capture", "Windows", "Background recording", "go", "off", "No background game capture."))
    hags = f.get("hags")
    if hags in (1, 2):
        items.append(_item("hags", "Windows", "GPU scheduling (HAGS)", "info", "on" if hags == 2 else "off",
                           "Hardware-accelerated GPU scheduling. Needed for DLSS Frame Generation; otherwise the "
                           "difference is usually within noise.",
                           {"kind": "open", "key": "graphics", "label": "Graphics settings"}))
    hv = f.get("hvci")
    if hv in (0, 1):
        items.append(_item("hvci", "Windows", "Memory integrity", "info", "on" if hv == 1 else "off",
                           "Core isolation protects against kernel attacks; in some games it costs a few percent of "
                           "FPS. Microsoft recommends keeping it on." if hv == 1 else
                           "Core isolation is off: a little more FPS in some games, less protection.",
                           {"kind": "open", "key": "coreiso", "label": "Core isolation"}))

    m = c.get("mem") or {}
    if m.get("total"):
        gb = (m.get("avail") or 0) / 1073741824
        st = "go" if gb >= 4 else "caution" if gb >= 2 else "nogo"
        items.append(_item("ram", "Load", "Free RAM", st, "%.1f GB available" % gb,
                           "Plenty of room for the game." if st == "go" else
                           "Close big apps (see the Memory page) so the game is not paged out."))

    bg = c.get("bg") or []
    tot = sum(x.get("cpu", 0) for x in bg)
    if c.get("bg") is not None:
        st = "go" if tot < 10 else "caution" if tot < 25 else "nogo"
        names = ", ".join("%s %.0f%%" % (x["name"], x["cpu"]) for x in bg[:3] if x.get("cpu", 0) >= 1)
        items.append(_item("bgcpu", "Load", "Background CPU", st, "%.0f%%" % tot,
                           ("Busiest: " + names) if names else "Background apps are quiet."))

    busy = c.get("disk_busy")
    if busy is not None:
        items.append(_item("disk", "Load", "Disk activity", "go" if busy < 25 else "caution", "%.0f%% active" % busy,
                           "Drives are quiet." if busy < 25 else
                           "Something is reading or writing heavily (updates, downloads, indexing): it can cause hitches."))

    t = c.get("cpu_temp")
    if t is not None and not c.get("in_game"):
        st = "go" if t < 70 else "caution" if t < 85 else "nogo"
        items.append(_item("cputemp", "Thermal", "CPU temperature", st, "%d °C" % t,
                           "Cool before the game starts." if st == "go" else
                           "Already hot before playing: check vents, the cooler and background load."))

    ms = c.get("min_state")
    if ms is not None:
        items.append(_item("minstate", "Power", "Minimum processor state", "caution" if ms >= 100 else "go", "%d%%" % ms,
                           "At 100% the CPU never clocks down: more heat and fan noise, which leaves less boost "
                           "headroom when the game needs it. 5% is normal." if ms >= 100 else "The CPU can idle between frames.",
                           {"kind": "tab", "tab": "cpu", "label": "CPU tuning"} if ms >= 100 else None))

    gh = c.get("ghelper") or {}
    if gh.get("found"):
        mode = gh.get("mode_name") or "?"
        silent = "silent" in mode.lower()
        items.append(_item("ghelper", "Power", "G-Helper mode", "caution" if silent else "info", mode,
                           "Silent mode caps power for quiet running." if silent else
                           "Power limits: %s / %s W (sustained / boost)." % (gh.get("cpu_limit_slow_w", "--"),
                                                                             gh.get("cpu_limit_fast_w", "--")),
                           None, "measured"))

    g = c.get("gpu") or {}
    if c.get("nvml"):
        items.append(_item("dgpu", "GPU", "Graphics card", "go", g.get("name") or "ready", "NVIDIA driver answers."))
    elif c.get("nvidia"):
        items.append(_item("dgpu", "GPU", "Graphics card", "info", "asleep or unavailable",
                           "Many laptops power the NVIDIA GPU down when nothing uses it; it wakes when a game starts."))
    elif g.get("name"):
        items.append(_item("dgpu", "GPU", "Graphics card", "go", g["name"],
                           "Load and memory are read from Windows. Clocks, power and temperature need an NVIDIA GPU."))

    hz = c.get("mouse_hz")
    if hz:
        st = "go" if hz >= 900 else "caution"
        items.append(_item("mouse", "Input", "Mouse polling", st, "%d Hz" % hz,
                           "Measured from Raw Input report spacing." if st == "go" else
                           "Below 1000 Hz: check the receiver/dongle mode (or move the mouse faster: slow movement reads low)."))
    else:
        items.append(_item("mouse", "Input", "Mouse polling", "unknown", "move the mouse",
                           "Move the mouse quickly in circles to measure its polling rate."))

    p = c.get("ping") or {}
    if p.get("n"):
        avg, loss, jit = p.get("avg"), p.get("loss") or 0, p.get("jitter")
        st = "nogo" if (avg or 999) > 80 or loss > 2 else "caution" if (avg or 0) > 40 or loss > 0 or (jit or 0) > 10 else "go"
        items.append(_item("ping", "Network", "Internet ping", st,
                           "%s ms" % (avg if avg is not None else "--"),
                           "To 1.1.1.1: jitter %s ms, loss %s%%. The game server's own ping can differ." % (
                               jit if jit is not None else "--", loss)))
    else:
        items.append(_item("ping", "Network", "Internet ping", "unknown", "measuring", "Pinging 1.1.1.1 once a second."))

    order = {"nogo": 0, "caution": 1, "unknown": 2, "info": 3, "go": 4}
    counts = {k: sum(1 for i in items if i["state"] == k) for k in order}
    return {"items": items, "counts": counts,
            "verdict": "nogo" if counts["nogo"] else "caution" if counts["caution"] else "go", "t": time.time()}
