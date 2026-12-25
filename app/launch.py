"""Start (or reuse) the elevated Game Lock backend and open the app window.

The backend runs elevated (one UAC prompt); the window itself runs as you,
in a chromeless app window with its own small profile.
"""
import argparse
import ctypes
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from paths import BASE, DATA, FROZEN, self_cmd  # noqa: E402

SESSION = os.path.join(DATA, "session.json")
PORT = 8870          # if something else uses it, the next free one is taken


def say(msg):
    """Console when run from start.bat; a message box from the windowed exe."""
    if FROZEN:
        ctypes.windll.user32.MessageBoxW(None, msg, "Game Lock", 0x40)
    else:
        print(msg)


def ping(port):
    """pid of the Game Lock backend on this port, or None."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=0.6) as r:
            d = json.loads(r.read())
            return d.get("pid") if d.get("app") == "gamelock" else None
    except Exception:
        return None


def read_session():
    try:
        with open(SESSION, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def running():
    """The session of a backend started from this folder that still answers, or None."""
    s = read_session()
    return s if s and s.get("pid") and ping(s.get("port") or 0) == s["pid"] else None


def free_port(first):
    for port in range(first, first + 20):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return first


def start_server(port, elevate=True):
    cmd = self_cmd("server") + ["--port", str(port)]
    if elevate:
        params = subprocess.list2cmdline(cmd[1:])
        r = ctypes.windll.shell32.ShellExecuteW(None, "runas", cmd[0], params, BASE, 0)
        if r > 32:
            return "elevated"
        say("Administrator permission was declined - starting with limited features "
            "(no frame timing, no drive health, no RAM cleaning, fewer apps can be limited).")
    subprocess.Popen(cmd, cwd=BASE, creationflags=0x08000000)
    return "limited"


def browser():
    la = os.environ.get("LOCALAPPDATA", "")
    pf, pf86 = os.environ.get("ProgramFiles", ""), os.environ.get("ProgramFiles(x86)", "")
    for p in (os.path.join(la, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
              os.path.join(pf, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
              os.path.join(pf86, r"Microsoft\Edge\Application\msedge.exe"),
              os.path.join(pf, r"Microsoft\Edge\Application\msedge.exe"),
              os.path.join(pf, r"Google\Chrome\Application\chrome.exe"),
              os.path.join(la, r"Google\Chrome\Application\chrome.exe")):
        if os.path.exists(p):
            return p
    return None


def open_window(url):
    b = browser()
    if b:
        # Lean window: one renderer, no extensions/sync/background services, tiny disk cache.
        subprocess.Popen([b, "--app=" + url, "--user-data-dir=" + os.path.join(DATA, "ui-profile"),
                          "--window-size=1500,960", "--no-first-run", "--no-default-browser-check",
                          "--renderer-process-limit=1", "--process-per-site", "--disable-extensions",
                          "--disable-component-extensions-with-background-pages", "--disable-background-networking",
                          "--disable-component-update", "--disable-sync", "--no-pings", "--disable-default-apps",
                          "--disable-domain-reliability", "--disable-breakpad", "--disk-cache-size=1048576",
                          "--js-flags=--max-old-space-size=128",
                          "--disable-features=Translate,MediaRouter,OptimizationHints,AutofillServerCommunication,"
                          "BraveRewards,BraveAds,BraveNews,BraveVPN,BraveWallet,Speedreader,BraveSync,BraveAIChat,"
                          "BackForwardCache,SpareRendererForSitePerProcess,IntensiveWakeUpThrottling"], close_fds=True)
    else:
        webbrowser.open(url)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--no-elevate", action="store_true")
    ap.add_argument("--no-window", action="store_true")
    a = ap.parse_args()
    s = running()
    if not s:
        if ping(a.port):
            say("Another copy of Game Lock is already running from a different folder. "
                "Quit it first (Settings, Unlock & quit), then start this one again.")
            return 1
        port = free_port(a.port)
        if not FROZEN:
            print("Starting Game Lock (Windows will ask for administrator permission)...")
        start_server(port, elevate=not a.no_elevate)
        for _ in range(120):
            s = running()
            if s:
                break
            time.sleep(0.25)
        else:
            say("Game Lock did not start. Check that your antivirus did not block it, and that this folder is writable:\n\n"
                + BASE + ("" if FROZEN else "\n\nTo see the error, run:  python app\\main.py server"))
            return 1
    url = "http://127.0.0.1:%d/?t=%s" % (s["port"], s["token"])
    if not a.no_window:
        open_window(url)
    if not FROZEN:
        print("Game Lock is running:", url.split("?")[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
