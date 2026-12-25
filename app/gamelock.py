"""Game Lock: give one game priority using only supported Windows controls.

What Lock changes (each one saved first, restored on Unlock):
  game        priority class -> High (never Realtime);
              power throttling -> explicitly off (HighQoS) and timer-resolution
              requests honoured even when the window is in the background,
              so Alt+Tab does not drop the game to background QoS
  background  (only the apps you tick) priority -> Below normal / Idle,
              EcoQoS on, memory priority Low, optional pin to E-cores
  power plan  -> Ultimate / High performance
  GPU pref    -> optional "High performance GPU" for the game exe (next launch)

What it never does: suspend or kill processes, touch services you didn't
tick, inject into or read memory of any process, or touch anything in the
protected list (system, security, anti-cheat, audio, input, drivers,
launchers/overlays the game depends on).

Crash safety: a journal is written BEFORE any change. On the next start,
or from the watchdog process if the server dies, the journal is replayed.
"""
import json
import os
import threading
import time
import winreg

import win
from paths import DATA

STATE_FILE = os.path.join(DATA, "lock-state.json")
GPU_PREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"

DEFAULT_OPTS = {
    "game_priority": "high",      # high | above_normal | none
    "game_qos": True,             # HighQoS + honour timer resolution when occluded
    "bg_priority": "below_normal",  # below_normal | idle | none
    "bg_ecoqos": True,
    "bg_memlow": True,
    "bg_ecores": True,
    "power_plan": True,
    "gpu_pref": False,
    "auto_unlock": True,
    "reapply": True,
}

CATEGORIES = {
    "system": {"system", "registry", "secure system", "memory compression", "idle", "smss.exe", "csrss.exe",
               "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "lsaiso.exe", "svchost.exe",
               "fontdrvhost.exe", "dwm.exe", "sihost.exe", "explorer.exe", "conhost.exe", "runtimebroker.exe",
               "taskhostw.exe", "dllhost.exe", "spoolsv.exe", "wudfhost.exe", "userinit.exe", "lsm.exe",
               "startmenuexperiencehost.exe", "shellexperiencehost.exe", "searchhost.exe", "taskmgr.exe",
               "applicationframehost.exe", "systemsettings.exe", "smartscreen.exe", "openconsole.exe",
               "windowsterminal.exe", "wmiprvse.exe", "consent.exe", "lockapp.exe", "logonui.exe"},
    "security": {"msmpeng.exe", "nissrv.exe", "mpdefendercoreservice.exe", "securityhealthservice.exe",
                 "securityhealthsystray.exe", "mssense.exe", "sgrmbroker.exe", "mpcmdrun.exe"},
    "audio": {"audiodg.exe", "rtkauduservice64.exe", "rtkaudioservice64.exe", "dolbydax3api.exe",
              "nahimicsvc64.exe", "nahimicsvc32.exe", "wavessvc64.exe", "maxxaudiometro64.exe"},
    "input": {"ctfmon.exe", "textinputhost.exe", "tabtip.exe", "gameinputredistservice.exe", "gameinputsvc.exe", "razer synapse service.exe",
              "razer synapse service process.exe", "razercentralservice.exe", "rzsdkservice.exe",
              "lghub.exe", "lghub_agent.exe", "lghub_updater.exe", "steelseriesgg.exe", "icue.exe"},
    "driver / hardware": {"nvdisplay.container.exe", "nvcontainer.exe", "nvsphelper64.exe", "igfxem.exe",
                          "igfxcuiservice.exe", "intelcphdcpsvc.exe", "intelcphecisvc.exe", "ghelper.exe",
                          "atkexcomsvc.exe", "asusoptimization.exe", "esrv.exe", "esrv_svc.exe",
                          "dtsapo4service.exe", "jhi_service.exe", "lms.exe"},
    "game launcher / overlay": {"steam.exe", "steamwebhelper.exe", "steamservice.exe", "gameoverlayui.exe",
                                "gameoverlayui64.exe", "epicgameslauncher.exe", "epicwebhelper.exe",
                                "eosoverlayrenderer-win64-shipping.exe", "battle.net.exe", "agent.exe",
                                "riotclientservices.exe", "riotclientux.exe", "riotclientuxrender.exe",
                                "eadesktop.exe", "eabackgroundservice.exe", "ubisoftconnect.exe", "upc.exe",
                                "uplaywebcore.exe", "gamingservices.exe", "gamingservicesnet.exe",
                                "gamebar.exe", "gamebarftserver.exe", "xboxpcapp.exe", "galaxyclient.exe",
                                "rockstarservice.exe", "socialclubhelper.exe", "launcher.exe"},
    "self": {"presentmon-2.6.0-x64.exe", "gamelock.exe"},
}
ANTICHEAT_HINTS = ("easyanticheat", "eac_", "beservice", "battleye", "vgc", "vgk", "vgtray", "faceit",
                   "eaanticheat", "anticheat", "anti-cheat", "ace-", "sguard", "gameguard", "xigncode",
                   "nprotect", "pnkbstr", "mhyprot", "ricochet", "eaac", "vanguard", "nexon", "hackshield")
CAUTION = {"discord.exe": "voice chat", "teamspeak.exe": "voice chat", "ts3client_win64.exe": "voice chat",
           "obs64.exe": "recording/streaming", "obs32.exe": "recording/streaming",
           "nvidia overlay.exe": "NVIDIA recording / overlay", "nvidia app.exe": "NVIDIA app",
           "spotify.exe": "music", "medal.exe": "clip recording", "outplayed.exe": "clip recording",
           "python.exe": "scripts", "pythonw.exe": "scripts"}

def classify(name, session=1, game_tree=False, self_pid=False):
    """-> (protected, category, note)"""
    n = (name or "").lower()
    if self_pid:
        return True, "self", "Game Lock itself"
    if game_tree:
        return True, "game dependency", "part of the game's process tree"
    if any(h in n for h in ANTICHEAT_HINTS):
        return True, "anti-cheat", "never touched"
    for cat, names in CATEGORIES.items():
        if n in names:
            return True, cat, "kept running untouched"
    if n.startswith(("razer", "logi", "nvidia share", "nvcplui", "rtk", "realtek", "igfx", "intel(r)", "dolby")):
        return True, "driver / hardware", "kept running untouched"
    if n in CAUTION:
        return False, "caution", CAUTION[n]
    if session == 0:
        return False, "service", "Windows service: limit only if you know it"
    return False, "app", ""


def is_own_window(pid):
    """Game Lock's own window: a separate browser instance on data\\ui-profile.
    It shares its exe name with the user's browser, so ticking that browser must
    not slow the window down too."""
    marker = "--user-data-dir=" + os.path.join(DATA, "ui-profile")
    return marker.lower() in win.command_line(pid).replace('"', "").lower()


def _write_state(state):
    os.makedirs(DATA, exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, STATE_FILE)


def read_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _e_core_mask():
    classes = win.core_classes()
    if len(set(classes.values())) < 2:
        return 0
    return sum(1 << i for i, c in classes.items() if c == "E")


def _snapshot_proc(pid):
    """Read everything we may change, before changing it."""
    with win.Proc(pid, win.PROCESS_QUERY_LIMITED_INFORMATION) as h:
        if not h:
            return None, "cannot open (error %d)" % win.last_error()
        t = win.process_times(h)
        aff = None
        with win.Proc(pid, win.PROCESS_QUERY_INFORMATION) as hq:
            if hq:
                aff = win.get_affinity(hq)
        return {"pid": pid, "ctime": t[0] if t else None, "priority": win.get_priority(h),
                "throttle": win.get_throttling(h), "mempri": win.get_memory_priority(h),
                "affinity": aff[0] if aff else None}, None


def _apply(entry, role, opts, emask):
    """Apply role settings to entry['pid']. Returns list of action strings."""
    acts = []
    access = win.PROCESS_SET_INFORMATION | win.PROCESS_QUERY_LIMITED_INFORMATION | win.PROCESS_QUERY_INFORMATION
    with win.Proc(entry["pid"], access) as h:
        if not h:
            with win.Proc(entry["pid"], win.PROCESS_SET_INFORMATION | win.PROCESS_QUERY_LIMITED_INFORMATION) as h2:
                if not h2:
                    return ["skipped: access denied (protected process - left untouched)"]
                return _apply_h(h2, entry, role, opts, emask, acts, can_affinity=False)
        return _apply_h(h, entry, role, opts, emask, acts, can_affinity=True)


def _apply_h(h, entry, role, opts, emask, acts, can_affinity):
    applied = entry.setdefault("applied", {})
    if role == "game":
        pri = opts.get("game_priority", "high")
        if pri in ("high", "above_normal"):
            want, cur = win.PRIORITY[pri], win.get_priority(h)
            if cur and win.PRIORITY_RANK.get(cur, 2) >= win.PRIORITY_RANK[want]:
                # Never LOWER a game: CS2 and others raise themselves to High; pulling them
                # down to Above normal starts a tug-of-war.
                acts.append("priority already %s - left as is" % win.PRIORITY_NAME.get(cur, cur).replace("_", " "))
            else:
                ok = win.set_priority(h, want)
                acts.append("priority -> %s%s" % (pri.replace("_", " "), "" if ok else " (FAILED %d)" % win.last_error()))
                if ok:
                    applied["priority"] = want
        if opts.get("game_qos", True):
            mask = win.PROCESS_POWER_THROTTLING_EXECUTION_SPEED | win.PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
            ok = win.set_throttling(h, mask, 0)
            acts.append("power throttling off + timer resolution kept when alt-tabbed" + ("" if ok else " (FAILED)"))
            if ok:
                applied["throttle"] = [mask, 0]
    else:
        pri = opts.get("bg_priority", "below_normal")
        if pri in ("below_normal", "idle") and entry.get("priority") not in (win.PRIORITY["idle"],):
            ok = win.set_priority(h, win.PRIORITY[pri])
            acts.append("priority -> %s%s" % (pri.replace("_", " "), "" if ok else " (FAILED)"))
            if ok:
                applied["priority"] = win.PRIORITY[pri]
        if opts.get("bg_ecoqos", True):
            m = win.PROCESS_POWER_THROTTLING_EXECUTION_SPEED
            ok = win.set_throttling(h, m, m)
            acts.append("EcoQoS on" + ("" if ok else " (FAILED)"))
            if ok:
                applied["throttle"] = [m, m]
        if opts.get("bg_memlow", True):
            ok = win.set_memory_priority(h, 2)
            acts.append("memory priority -> low" + ("" if ok else " (FAILED)"))
            if ok:
                applied["mempri"] = 2
        if opts.get("bg_ecores", True) and emask and can_affinity and entry.get("affinity"):
            new = entry["affinity"] & emask
            if new and new != entry["affinity"]:
                ok = win.set_affinity(h, new)
                acts.append("pinned to E-cores" + ("" if ok else " (FAILED)"))
                if ok:
                    applied["affinity"] = new
    return acts


def _restore_proc(entry):
    """Undo only what we applied, and only if it is still the same process."""
    applied = entry.get("applied") or {}
    if not applied:
        return "nothing to restore"
    pid = entry["pid"]
    if entry.get("ctime") and win.create_time(pid) != entry["ctime"]:
        return "process already exited"
    access = win.PROCESS_SET_INFORMATION | win.PROCESS_QUERY_LIMITED_INFORMATION | win.PROCESS_QUERY_INFORMATION
    h = win.open_process(pid, access) or win.open_process(pid, win.PROCESS_SET_INFORMATION | win.PROCESS_QUERY_LIMITED_INFORMATION)
    if not h:
        return "cannot open to restore (error %d)" % win.last_error()
    done = []
    try:
        if "priority" in applied and entry.get("priority"):
            cur = win.get_priority(h)
            if cur and cur != applied["priority"]:
                done.append("priority left at %s (changed by the app itself)" % win.PRIORITY_NAME.get(cur, cur))
            else:
                done.append("priority %s" % ("ok" if win.set_priority(h, entry["priority"]) else "FAILED"))
        if "throttle" in applied:
            c, s = entry.get("throttle") or (0, 0)
            done.append("throttling %s" % ("ok" if win.set_throttling(h, c, s) else "FAILED"))
        if "mempri" in applied and entry.get("mempri"):
            done.append("memory priority %s" % ("ok" if win.set_memory_priority(h, entry["mempri"]) else "FAILED"))
        if "affinity" in applied and entry.get("affinity"):
            done.append("affinity %s" % ("ok" if win.set_affinity(h, entry["affinity"]) else "FAILED"))
    finally:
        win.close(h)
    return "restored: " + ", ".join(done)


def _get_gpu_pref(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, GPU_PREF_KEY) as k:
            return winreg.QueryValueEx(k, path)[0]
    except OSError:
        return None


def _set_gpu_pref(path, value):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, GPU_PREF_KEY) as k:
        if value is None:
            try:
                winreg.DeleteValue(k, path)
            except OSError:
                pass
        else:
            winreg.SetValueEx(k, path, 0, winreg.REG_SZ, value)


def restore_state(state):
    """Replay a journal. Safe to call more than once. Returns a report list."""
    report = []
    for key, entry in (state.get("procs") or {}).items():
        report.append("%s (%s): %s" % (entry.get("name", "?"), key, _restore_proc(entry)))
    pw = state.get("power") or {}
    if pw.get("original") and pw.get("applied"):
        cur = win.active_scheme()
        if cur == pw["applied"] or cur != pw["original"]:
            ok = win.set_active_scheme(pw["original"])
            report.append("power plan restored to %s: %s" % (pw.get("original_name") or pw["original"], "ok" if ok else "FAILED"))
    gp = state.get("gpu_pref") or {}
    if gp.get("path") and gp.get("applied"):
        try:
            _set_gpu_pref(gp["path"], gp.get("original"))
            report.append("GPU preference restored for %s" % os.path.basename(gp["path"]))
        except OSError as e:
            report.append("GPU preference restore FAILED: %s" % e)
    return report


def recover_if_needed():
    """Called at startup and by the watchdog. Returns report or None."""
    st = read_state()
    if not st or not st.get("locked"):
        return None
    report = restore_state(st)
    st["locked"] = False
    st["recovered_at"] = time.time()
    st["recovery_report"] = report
    try:
        os.makedirs(DATA, exist_ok=True)
        with open(os.path.join(DATA, "last-recovery.json"), "w", encoding="utf-8") as f:
            json.dump(st, f, indent=1)
        os.remove(STATE_FILE)
    except OSError:
        pass
    return report


class GameLock:
    def __init__(self, telemetry, on_change=None):
        self.tm = telemetry
        self.state = None
        self.log = []
        self.mu = threading.RLock()
        self.on_change = on_change
        self._stop = threading.Event()
        threading.Thread(target=self._watch, daemon=True, name="gamelock-watch").start()

    def _log(self, msg):
        self.log.append({"t": time.time(), "msg": msg})
        self.log = self.log[-300:]

    @property
    def locked(self):
        return bool(self.state and self.state.get("locked"))

    # ------------------------------------------------------------ analysis
    def game_tree(self, game_pid, rows):
        by_pid = {r["pid"]: r for r in rows}
        tree = {game_pid}
        changed = True
        while changed:  # children (recursively)
            changed = False
            for r in rows:
                if r["ppid"] in tree and r["pid"] not in tree:
                    tree.add(r["pid"])
                    changed = True
        p = by_pid.get(game_pid)
        seen = 0
        while p and seen < 6:  # parents up to the launcher, but not the shell
            parent = by_pid.get(p["ppid"])
            if not parent or parent["name"].lower() in ("explorer.exe", "services.exe", "svchost.exe", "wininit.exe"):
                break
            tree.add(parent["pid"])
            p, seen = parent, seen + 1
        return tree

    def competitors(self, game_pid=None):
        rows = self.tm.process_table()
        tree = self.game_tree(game_pid, rows) if game_pid else set()
        limited = set(self.state.get("limit_names", [])) if self.locked else set()
        groups = {}
        for r in rows:
            n = r["name"].lower()
            prot, cat, note = classify(r["name"], r.get("session", 1), r["pid"] in tree, r["pid"] == win.SELF_PID)
            g = groups.setdefault(n, {"name": r["name"], "key": n, "pids": [], "cpu": 0.0, "mem": 0, "io": 0.0,
                                      "gpu": 0.0, "vram": 0, "protected": prot, "category": cat, "note": note,
                                      "path": r.get("path", ""), "access": False})
            g["pids"].append(r["pid"])
            g["cpu"] += r["cpu"]
            g["mem"] += r["mem"]
            g["io"] += r["io_r"] + r["io_w"]
            g["gpu"] += r["gpu"]
            g["vram"] += r["vram"]
            g["access"] = g["access"] or r["access"]
            if prot:  # one protected member (e.g. game child) protects the group
                g["protected"], g["category"], g["note"] = True, cat, note
        out = []
        for g in groups.values():
            g["count"] = len(g["pids"])
            g["cpu"], g["gpu"] = round(g["cpu"], 1), round(g["gpu"], 1)
            g["io_mbps"] = round(g["io"] / 1048576, 2)
            g["score"] = g["cpu"] * 2 + g["gpu"] * 2 + g["mem"] / 1e8 + g["io_mbps"] * 3
            g["suggested"] = (not g["protected"] and g["category"] == "app" and
                              (g["cpu"] >= 0.5 or g["gpu"] >= 0.5 or g["mem"] >= 300e6 or g["io_mbps"] >= 1))
            g["limited"] = g["key"] in limited
            out.append(g)
        out.sort(key=lambda g: (g["protected"], -g["score"]))
        return out

    # ------------------------------------------------------------ lock / unlock
    def lock(self, game_pid, limit_names, opts=None):
        with self.mu:
            if self.locked:
                self.unlock("re-lock")
            opts = dict(DEFAULT_OPTS, **(opts or {}))
            rows = self.tm.process_table()
            game = next((r for r in rows if r["pid"] == game_pid), None)
            if game and not win.is_alive(game_pid, game.get("ctime")):
                game = None
            if not game:  # just started (sampler hasn't seen it yet) or the table is stale
                game = win.proc_info(game_pid)
                if game:
                    rows = rows + [game]
            if not game:
                return {"ok": False, "error": "the game (PID %s) is no longer running - start it and press Lock again" % game_pid}
            tree = self.game_tree(game_pid, rows)
            emask = _e_core_mask() if opts.get("bg_ecores") else 0
            limit_names = sorted({n.lower() for n in limit_names})
            state = {"version": 1, "locked": True, "started": time.time(), "server_pid": os.getpid(),
                     "game": {"pid": game_pid, "name": game["name"], "path": game.get("path", ""),
                              "ctime": game.get("ctime")},
                     "opts": opts, "limit_names": limit_names, "procs": {}, "power": {}, "gpu_pref": {},
                     "emask": emask}
            # 1) snapshot originals of everything we will touch
            targets = [(game_pid, "game", game["name"])]
            for r in rows:
                if r["name"].lower() in limit_names and r["pid"] not in tree and r["pid"] != win.SELF_PID:
                    prot, _c, _n = classify(r["name"], r.get("session", 1))
                    if not prot and not is_own_window(r["pid"]):
                        targets.append((r["pid"], "bg", r["name"]))
            notes = []
            for pid, role, name in targets:
                snap, err = _snapshot_proc(pid)
                if snap:
                    snap.update({"name": name, "role": role, "applied": {}})
                    state["procs"][str(pid)] = snap
                else:
                    notes.append("%s (%d): %s" % (name, pid, err))
            if opts.get("power_plan"):
                orig = win.active_scheme()
                best, best_name = win.best_performance_scheme()
                names = {s["guid"]: s["name"] for s in win.list_schemes()}
                state["power"] = {"original": orig, "original_name": names.get(orig, orig), "target": best,
                                  "target_name": best_name, "applied": None}
            if opts.get("gpu_pref") and game.get("path"):
                state["gpu_pref"] = {"path": game["path"], "original": _get_gpu_pref(game["path"]), "applied": False}
            _write_state(state)  # journal BEFORE changing anything
            self.state = state
            # 2) apply
            self._log("LOCK %s (pid %d)" % (game["name"], game_pid))
            for key, entry in state["procs"].items():
                acts = _apply(entry, entry["role"], opts, emask)
                self._log("  %s %s (%s): %s" % ("GAME" if entry["role"] == "game" else "limit", entry["name"], key, "; ".join(acts)))
            pw = state["power"]
            if pw.get("target") and pw["target"] != pw.get("original"):
                if win.set_active_scheme(pw["target"]):
                    pw["applied"] = pw["target"]
                    self._log("  power plan -> %s" % pw["target_name"])
                else:
                    self._log("  power plan change FAILED")
            elif pw.get("target"):
                self._log("  power plan already %s" % pw["target_name"])
            gp = state["gpu_pref"]
            if gp.get("path"):
                try:
                    _set_gpu_pref(gp["path"], "GpuPreference=2;")
                    gp["applied"] = True
                    self._log("  GPU preference -> high performance (takes effect next game launch)")
                except OSError as e:
                    self._log("  GPU preference FAILED: %s" % e)
            for n in notes:
                self._log("  skipped " + n)
            _write_state(state)
            self._changed()
            return {"ok": True, "state": self.public_state()}

    def unlock(self, reason="user"):
        with self.mu:
            if not self.state:
                return {"ok": True, "report": ["not locked"]}
            report = restore_state(self.state)
            self._log("UNLOCK (%s)" % reason)
            for line in report:
                self._log("  " + line)
            self.state = None
            try:
                os.remove(STATE_FILE)
            except OSError:
                pass
            self._changed()
            return {"ok": True, "report": report}

    def _changed(self):
        if self.on_change:
            try:
                self.on_change(self.locked)
            except Exception:
                pass

    # ------------------------------------------------------------ watcher
    def _watch(self):
        while not self._stop.wait(2.0):
            try:
                self._tick()
            except Exception as e:
                self._log("watcher error: %r" % e)

    def _tick(self):
        with self.mu:
            if not self.locked:
                return
            st = self.state
            g = st["game"]
            if not win.is_alive(g["pid"], g.get("ctime")):
                if st["opts"].get("auto_unlock"):
                    self.unlock("game exited")
                elif not st.get("_exit_noted"):
                    st["_exit_noted"] = True
                    self._log("  the game has exited - press Unlock to restore everything")
                return
            if not st["opts"].get("reapply"):
                return
            changed = False
            game_entry = st["procs"].get(str(g["pid"]))
            if game_entry and "priority" in game_entry.get("applied", {}):
                want = game_entry["applied"]["priority"]
                with win.Proc(g["pid"]) as h:
                    cur = win.get_priority(h) if h else 0
                    # only act if something LOWERED it; a game raising itself (e.g. to High) is fine
                    if cur and win.PRIORITY_RANK.get(cur, 2) < win.PRIORITY_RANK.get(want, 2):
                        _apply(game_entry, "game", st["opts"], 0)
                        now = win.get_priority(h)
                        if win.PRIORITY_RANK.get(now, 2) >= win.PRIORITY_RANK.get(want, 2):
                            self._log("  game priority was reset to %s - re-applied" % win.PRIORITY_NAME.get(cur, cur))
                        elif not st.get("_reapply_failed"):  # say it once, don't flood the log
                            st["_reapply_failed"] = True
                            self._log("  could not keep game priority (Windows or the game keeps it at %s)"
                                      % win.PRIORITY_NAME.get(now, now))
            names = set(st["limit_names"])
            if names:
                tree = None
                for p in win.list_processes():
                    if p["name"].lower() in names and str(p["pid"]) not in st["procs"] and p["pid"] != win.SELF_PID:
                        if tree is None:
                            tree = self.game_tree(g["pid"], self.tm.process_table())
                        if p["pid"] in tree or is_own_window(p["pid"]):
                            continue
                        snap, err = _snapshot_proc(p["pid"])
                        if not snap:
                            continue
                        snap.update({"name": p["name"], "role": "bg", "applied": {}})
                        st["procs"][str(p["pid"])] = snap
                        _write_state(st)
                        acts = _apply(snap, "bg", st["opts"], st.get("emask", 0))
                        self._log("  new %s (%d) limited: %s" % (p["name"], p["pid"], "; ".join(acts)))
                        changed = True
            # drop entries for processes that have exited
            for key in list(st["procs"]):
                e = st["procs"][key]
                if e["role"] == "bg" and e.get("ctime") and win.create_time(e["pid"]) != e["ctime"]:
                    del st["procs"][key]
                    changed = True
            if st["power"].get("applied") and win.active_scheme() != st["power"]["applied"]:
                if win.set_active_scheme(st["power"]["applied"]):
                    self._log("  power plan was changed by something else - re-applied")
            if changed:
                _write_state(st)

    def public_state(self):
        st = self.state
        if not st:
            return {"locked": False, "log": self.log[-80:]}
        return {"locked": True, "game": st["game"], "started": st["started"], "opts": st["opts"],
                "limit_names": st["limit_names"], "limited_count": sum(1 for e in st["procs"].values() if e["role"] == "bg"),
                "power": st["power"], "log": self.log[-80:]}
