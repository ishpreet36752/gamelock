"""App lock: while a game is locked, only allowed apps may start.

Allowed: the game (its folder and process tree), Discord and Steam by default,
plus anything the user adds (an exe name like "spotify.exe" or a folder path).

Never touched, whatever the allow list says:
  * Windows itself (anything under %SystemRoot%), Microsoft Store apps
    (\\WindowsApps\\), Edge WebView2, all session-0 services
  * the protected list from gamelock.classify (system, security, anti-cheat,
    audio, input, GPU/chipset drivers, launchers)
  * driver/hardware vendor folders (NVIDIA, Intel, Realtek, ASUS, Razer, ...)
  * Game Lock's own server, overlay, watchdog, PresentMon and UI window
  * any process whose path cannot be read (unknown = leave alone)

Default behaviour only blocks NEW launches (terminated within about a second).
Closing apps that are already running is opt-in and needs a confirmation that
names them. dry_run=True only logs what would happen.
"""
import ctypes
import ctypes.wintypes as wt
import os
import threading
import time
import winreg

import gamelock
import win
from paths import BASE, DATA, RES

ntdll = ctypes.WinDLL("ntdll")
ntdll.NtQueryInformationProcess.argtypes = [wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.ULONG, ctypes.POINTER(wt.ULONG)]
ntdll.NtQueryInformationProcess.restype = ctypes.c_long
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.TerminateProcess.argtypes = [wt.HANDLE, wt.UINT]
u32 = ctypes.WinDLL("user32")
u32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
PROCESS_TERMINATE = 0x0001
WM_CLOSE = 0x0010

SYSROOT = (os.environ.get("SystemRoot") or r"C:\Windows").lower() + "\\"
EXEMPT_DIRS = ("\\windowsapps\\", "\\microsoft\\edgewebview\\", "\\nvidia corporation\\", "\\nvidia\\", "\\intel\\",
               "\\realtek\\", "\\asus\\", "\\asustek", "\\razer", "\\logitech", "\\dolby", "\\windows defender",
               "\\microsoft security client", "\\common files\\microsoft shared\\",
               "\\microsoft gameinput\\", "\\windows kits\\", "\\windowspowershell\\")
OWN_DIRS = tuple(os.path.normpath(d).lower() + "\\" for d in {BASE, RES})   # wherever this copy was unpacked


def cmdline(pid):
    """Full command line (ProcessCommandLineInformation, Windows 8.1+)."""
    h = win.open_process(pid)
    if not h:
        return ""
    try:
        need = wt.ULONG()
        ntdll.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(need))
        if not need.value:
            return ""
        buf = ctypes.create_string_buffer(need.value)
        if ntdll.NtQueryInformationProcess(h, 60, buf, need, ctypes.byref(need)) != 0:
            return ""
        length = int.from_bytes(buf.raw[0:2], "little")
        ptr = int.from_bytes(buf.raw[8:16], "little")
        return ctypes.wstring_at(ptr, length // 2) if ptr else ""
    finally:
        win.close(h)


def steam_path():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return os.path.normpath(winreg.QueryValueEx(k, "SteamPath")[0])
    except OSError:
        return None


def default_allow():
    la = os.environ.get("LOCALAPPDATA", "")
    sp = steam_path()
    return [
        {"name": "Discord", "match": [os.path.join(la, "Discord") + "\\", "discord.exe", "discordptb.exe", "discordcanary.exe"]},
        {"name": "Steam", "match": ([sp + "\\"] if sp else []) + ["steam.exe", "steamwebhelper.exe", "steamservice.exe",
                                                                    "gameoverlayui.exe", "gameoverlayui64.exe", "steamerrorreporter.exe"]},
    ]


def game_root(path):
    """Folder that holds the whole game (steamapps\\common\\<Game> etc.), else the exe's folder."""
    if not path:
        return None
    p = path.lower()
    for marker in ("\\steamapps\\common\\", "\\epic games\\", "\\riot games\\", "\\xboxgames\\", "\\games\\"):
        i = p.find(marker)
        if i >= 0:
            rest = path[i + len(marker):].split("\\")
            return (path[:i + len(marker)] + rest[0] + "\\").lower()
    return os.path.dirname(path).lower() + "\\"


class AppLock:
    def __init__(self):
        self.active = False
        self.cfg = {}
        self.log = []
        self.blocked = 0
        self.mu = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.game = {}
        self.seen = set()

    # ------------------------------------------------------------ rules
    def _allowed_match(self, name, path):
        n, p = name.lower(), (path or "").lower()
        for entry in self.cfg.get("allow", []):
            for m in entry.get("match", []):
                m = os.path.expandvars(m).lower()
                if m.endswith("\\") or m.endswith("/"):
                    if p.startswith(m):
                        return entry.get("name") or m
                elif n == m or p == m:
                    return entry.get("name") or m
        return None

    def evaluate(self, p, tree=frozenset()):
        """-> (action, reason). action: 'allow' | 'exempt' | 'block'."""
        pid, name = p["pid"], p["name"]
        if pid in (0, 4) or pid == win.SELF_PID or pid in tree:
            return "exempt", "game / Game Lock"
        only = self.cfg.get("only_names")       # test hook: restrict candidates
        if only and name.lower() not in only:
            return "exempt", "outside test scope"
        if win.session_id(pid) in (0, -1):
            return "exempt", "Windows service"
        prot, cat, _note = gamelock.classify(name)
        if prot:
            return "exempt", cat
        h = win.open_process(pid)
        path = win.image_path(h) if h else ""
        win.close(h)
        if not path:
            return "exempt", "unknown path"
        lp = path.lower()
        if lp.startswith(SYSROOT):
            return "exempt", "part of Windows"
        if lp.startswith(OWN_DIRS):
            return "exempt", "Game Lock"
        if any(d in lp for d in EXEMPT_DIRS):
            return "exempt", "Windows / driver component"
        root = self.game.get("root")
        if root and lp.startswith(root):
            return "allow", "game folder"
        hit = self._allowed_match(name, path)
        if hit:
            return "allow", hit
        cmd = cmdline(pid).lower()
        if any(d in cmd for d in OWN_DIRS) or os.path.normpath(DATA).lower() in cmd:   # pythonw + our scripts, the app window
            return "exempt", "Game Lock"
        return "block", path

    def _tree(self, procs):
        g = self.game.get("pid")
        if not g:
            return frozenset()
        tree, changed = {g}, True
        while changed:
            changed = False
            for p in procs:
                if p["ppid"] in tree and p["pid"] not in tree:
                    tree.add(p["pid"])
                    changed = True
        return frozenset(tree)

    # ------------------------------------------------------------ control
    def plan_close(self, game_pid, game_path, cfg):
        """Apps that 'close running' would close, grouped for the confirmation dialog."""
        self.cfg, self.game = cfg, {"pid": game_pid, "root": game_root(game_path)}
        procs = win.list_processes()
        tree = self._tree(procs)
        wins = win.windows_by_pid()
        groups = {}
        for p in procs:
            act, why = self.evaluate(p, tree)
            if act == "block":
                g = groups.setdefault(p["name"].lower(), {"name": p["name"], "pids": [], "windows": [], "path": why})
                g["pids"].append(p["pid"])
                g["windows"] += [w[1] for w in wins.get(p["pid"], []) if w[1]]
        return sorted(groups.values(), key=lambda g: (not g["windows"], g["name"].lower()))

    def start(self, game_pid, game_path, cfg, close_running=False):
        self.stop()
        self.cfg = dict(cfg)
        self.game = {"pid": game_pid, "root": game_root(game_path)}
        self.blocked = 0
        procs = win.list_processes()
        self.seen = {p["pid"] for p in procs}
        self.active = True
        self._log("App lock ON%s - allowed: %s" % (" (DRY RUN: nothing is closed)" if self.cfg.get("dry_run") else "",
                  ", ".join(e.get("name", "?") for e in self.cfg.get("allow", []))))
        if close_running:
            self._close_running(procs)
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="applock")
        self._thread.start()

    def stop(self):
        if self.active:
            self._log("App lock OFF - apps can start again (%d blocked)" % self.blocked)
        self.active = False
        self._stop.set()

    def _log(self, msg):
        with self.mu:
            self.log.append({"t": time.time(), "msg": msg})
            self.log = self.log[-200:]

    def _kill(self, pid, name, why):
        if self.cfg.get("dry_run"):
            self._log("would block %s (%d) - %s" % (name, pid, why))
            return True
        h = win.open_process(pid, PROCESS_TERMINATE | win.PROCESS_QUERY_LIMITED_INFORMATION)
        if not h:
            self._log("could not block %s (%d): access denied" % (name, pid))
            return False
        try:
            ok = bool(k32.TerminateProcess(h, 1))
        finally:
            win.close(h)
        self._log(("blocked %s (%d)" if ok else "FAILED to block %s (%d)") % (name, pid))
        return ok

    def _close_running(self, procs):
        tree = self._tree(procs)
        targets = [p for p in procs if self.evaluate(p, tree)[0] == "block"]
        if not targets:
            return
        if self.cfg.get("dry_run"):
            for p in targets:
                self._log("would close %s (%d)" % (p["name"], p["pid"]))
            return
        wins = win.windows_by_pid()
        for p in targets:   # polite first: ask windows to close (apps may save state)
            for w in wins.get(p["pid"], []):
                u32.PostMessageW(w[0], WM_CLOSE, 0, 0)
        deadline = time.time() + 4
        while time.time() < deadline and any(win.is_alive(p["pid"]) for p in targets):
            time.sleep(0.25)
        for p in targets:
            if win.is_alive(p["pid"]):
                self._kill(p["pid"], p["name"], "close running")
            else:
                self._log("closed %s (%d)" % (p["name"], p["pid"]))
        end = time.time() + 2   # TerminateProcess is asynchronous: wait until they are really gone
        while time.time() < end and any(win.is_alive(p["pid"]) for p in targets):
            time.sleep(0.05)

    def _loop(self):
        while not self._stop.wait(0.75):
            try:
                procs = win.list_processes()
                new = [p for p in procs if p["pid"] not in self.seen]
                self.seen = {p["pid"] for p in procs}
                if not new:
                    continue
                tree = self._tree(procs)
                for p in new:
                    act, why = self.evaluate(p, tree)
                    if act == "block" and self._kill(p["pid"], p["name"], why):
                        self.blocked += 1
            except Exception as e:
                self._log("app lock error: %r" % e)

    def public(self):
        with self.mu:
            log = list(self.log[-60:])
        return {"active": self.active, "dry_run": bool(self.cfg.get("dry_run")), "blocked": self.blocked, "log": log}
