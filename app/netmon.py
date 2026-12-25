"""Network side of Game Lock: ping, jitter and loss, plus wired-adapter latency settings.

Ping uses IcmpSendEcho (no subprocess, no admin) to a public address and to this
PC's own default gateway, once a second and only while something shows the numbers
or a session is being recorded.

The adapter part reads five driver settings that trade latency for power. Turning
them off is opt-in; the original values are saved first and can be put back.
"""
import collections
import ctypes
import json
import os
import re
import socket
import struct
import subprocess
import threading
import time

from paths import DATA

INTERNET = "1.1.1.1"
NO_WINDOW = 0x08000000
SPIKE_MS = 50
NIC_KEYS = ("*EEE", "EnableGreenEthernet", "PowerSavingMode", "GigaLite", "*InterruptModeration")
NIC_ORIGINAL = os.path.join(DATA, "nic-original.json")
POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def ping_stats(samples):
    """samples: list of ms or None (lost)."""
    if not samples:
        return {"n": 0, "now": None, "avg": None, "jitter": None, "max": None, "loss": None, "spikes": 0}
    ok = [s for s in samples if s is not None]
    diffs = [abs(b - a) for a, b in zip(ok, ok[1:])]
    return {"n": len(samples), "now": samples[-1],
            "avg": round(sum(ok) / len(ok), 1) if ok else None,
            "jitter": round(sum(diffs) / len(diffs), 1) if diffs else (0.0 if ok else None),
            "max": max(ok) if ok else None,
            "loss": round(100 * (len(samples) - len(ok)) / len(samples), 1),
            "spikes": sum(s > SPIKE_MS for s in ok)}


def blame(gateway_ms, gateway_answers, down_mbit, up_mbit):
    """Most likely reason for a lag spike -> 'router' | 'upload' | 'download' | 'outside' | 'unknown'.

    gateway_answers: this router replies to pings at all (some never do, and their
    silence must not be read as a broken link).
    """
    if gateway_answers and (gateway_ms is None or gateway_ms > 20):
        return "router"
    if up_mbit is not None and up_mbit > 5:
        return "upload"
    if down_mbit is not None and down_mbit > 30:
        return "download"
    return "outside" if gateway_answers else "unknown"


# ------------------------------------------------------------------ default gateway
class _FORWARDROW(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in ("dest", "mask", "policy", "next_hop", "if_index", "type", "proto",
                                               "age", "next_as", "m1", "m2", "m3", "m4", "m5")]


def default_gateway(towards=INTERNET):
    """Address of the router Windows would use to reach the internet, or None."""
    try:
        row = _FORWARDROW()
        dst = struct.unpack("<I", socket.inet_aton(towards))[0]
        if ctypes.WinDLL("iphlpapi").GetBestRoute(dst, 0, ctypes.byref(row)) != 0 or not row.next_hop:
            return None
        return socket.inet_ntoa(struct.pack("<I", row.next_hop))
    except (OSError, AttributeError):
        return None


class Pinger:
    def __init__(self):
        self.ok = False
        try:
            ip = ctypes.WinDLL("iphlpapi")
            ip.IcmpCreateFile.restype = ctypes.c_void_p
            ip.IcmpSendEcho.restype = ctypes.c_uint32
            ip.IcmpSendEcho.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint16,
                                        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
            self.ip = ip
            self.h = {}
            self.ok = True
        except (OSError, AttributeError):
            pass

    def ping(self, addr, timeout_ms=900):
        """Round trip in ms, or None if lost."""
        if not self.ok or not addr:
            return None
        h = self.h.get(addr) or self.h.setdefault(addr, self.ip.IcmpCreateFile())
        data = ctypes.create_string_buffer(b"gamelock-ping-32-bytes-payload..", 32)
        reply = ctypes.create_string_buffer(256)
        dst = struct.unpack("<I", socket.inet_aton(addr))[0]
        if not self.ip.IcmpSendEcho(h, dst, data, 32, None, reply, 256, timeout_ms):
            return None
        _, status, rtt = struct.unpack_from("<III", reply.raw)
        return rtt if status == 0 else None


# ------------------------------------------------------------------ wired adapter settings
def _powershell(cmd, timeout=40):
    r = subprocess.run([POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", cmd],
                       capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW)
    return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()


# The wired adapter that is in use; PowerShell keeps its name in $n, so it is never pasted into a command.
PICK = ("$n = (Get-NetAdapter -Physical -ErrorAction SilentlyContinue | Where-Object { $_.MediaType -eq '802.3' -and "
        "$_.Status -eq 'Up' } | Select-Object -First 1).Name; if (-not $n) { Write-Output 'NONE'; exit 0 }; ")


def parse_nic(text):
    """'NIC|name' and 'keyword|label|value' lines -> (adapter, props)."""
    name, props = None, []
    for ln in text.splitlines():
        p = ln.rstrip("\r").split("|")
        if len(p) == 2 and p[0] == "NIC":
            name = p[1]
        elif len(p) == 3 and p[0] in NIC_KEYS:
            props.append({"key": p[0], "name": p[1], "value": p[2].strip(), "low_latency": p[2].strip() == "0"})
    return name, props


def nic_read():
    keys = ",".join("'%s'" % k for k in NIC_KEYS)
    try:
        _, out, err = _powershell(PICK + "Write-Output ('NIC|' + $n); Get-NetAdapterAdvancedProperty -Name $n | "
                                  "Where-Object RegistryKeyword -in %s | ForEach-Object { '{0}|{1}|{2}' -f "
                                  "$_.RegistryKeyword,$_.DisplayName,($_.RegistryValue -join '') }" % keys)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "error": type(e).__name__, "props": [], "has_original": False}
    name, props = parse_nic(out)
    saved = _nic_saved()
    return {"ok": bool(props), "adapter": name, "props": props,
            "has_original": bool(saved and saved.get("adapter") == name),
            "error": None if props else "no wired adapter is connected" if out.strip() == "NONE" else
            (err[:200] or "this driver has none of these settings")}


def _nic_saved():
    try:
        with open(NIC_ORIGINAL, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _nic_write(adapter, values):
    """values: {keyword: digits}. Restarts the adapter (the link drops for a few seconds)."""
    sets = "; ".join("Set-NetAdapterAdvancedProperty -Name $n -RegistryKeyword '%s' -RegistryValue %d -NoRestart" % (k, int(v))
                     for k, v in values.items() if k in NIC_KEYS and re.fullmatch(r"\d+", str(v)))
    if not sets:
        return {"ok": False, "error": "nothing to change"}
    try:
        code, out, err = _powershell("$ErrorActionPreference='Stop'; " + PICK + sets + "; Restart-NetAdapter -Name $n")
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"ok": False, "error": type(e).__name__}
    if out.strip() == "NONE":
        return {"ok": False, "error": "no wired adapter is connected"}
    return {"ok": code == 0, "adapter": adapter, "error": None if code == 0 else err[:300]}


def nic_apply():
    """Power saving and interrupt batching off. The original values are saved first, once."""
    cur = nic_read()
    if not cur["ok"]:
        return {"ok": False, "error": cur["error"]}
    saved = _nic_saved()
    if not saved or saved.get("adapter") != cur["adapter"]:
        os.makedirs(DATA, exist_ok=True)
        with open(NIC_ORIGINAL, "w", encoding="utf-8") as f:
            json.dump({"adapter": cur["adapter"], "values": {p["key"]: p["value"] for p in cur["props"]}}, f)
    return _nic_write(cur["adapter"], {p["key"]: 0 for p in cur["props"]})


def nic_restore():
    saved, cur = _nic_saved(), nic_read()
    if not saved or saved.get("adapter") != cur.get("adapter"):
        return {"ok": False, "error": "nothing saved to restore for this adapter"}
    r = _nic_write(saved["adapter"], saved["values"])
    if r["ok"]:
        try:
            os.remove(NIC_ORIGINAL)
        except OSError:
            pass
    return r


# ------------------------------------------------------------------ monitor
class NetMon:
    def __init__(self, traffic=None, pinger=None, gateway=default_gateway):
        self.traffic = traffic or (lambda: (None, None))   # -> this PC's (down, up) in Mbit/s
        self.pinger = pinger or Pinger()
        self.find_gateway = gateway
        self.gateway, self.gateway_t = None, 0.0
        self.viewed = 0.0
        self.error = None
        self.net_hist = collections.deque(maxlen=120)
        self.gw_hist = collections.deque(maxlen=120)
        self.gw_answers = False       # has this router ever replied to a ping?
        self.spikes = collections.deque(maxlen=12)
        self.stop_evt = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="net-ping").start()

    def stop(self):
        self.stop_evt.set()

    def keep_alive(self):
        """Something needs the numbers: keep pinging for the next 15 seconds."""
        self.viewed = time.time()

    def _loop(self):
        while not self.stop_evt.wait(1.0):
            if time.time() - self.viewed >= 15:
                continue
            try:
                if time.time() - self.gateway_t > 30:      # Wi-Fi <-> cable or a VPN can change it
                    gw, self.gateway_t = self.find_gateway(), time.time()
                    if gw != self.gateway:
                        self.gateway, self.gw_answers = gw, False
                        self.gw_hist.clear()
                gw_ms = self.pinger.ping(self.gateway)
                self.add_ping(self.pinger.ping(INTERNET), gw_ms)
                self.error = None
            except Exception as e:
                self.error = repr(e)

    def add_ping(self, internet, gateway):
        self.net_hist.append(internet)
        self.gw_hist.append(gateway)
        self.gw_answers = self.gw_answers or gateway is not None
        if internet is None or internet > SPIKE_MS:
            down, up = self.traffic()
            self.spikes.appendleft({"t": time.time(), "ms": internet, "router_ms": gateway, "down": down, "up": up,
                                    "why": blame(gateway, self.gw_answers, down, up)})

    def _router(self):
        return ping_stats(list(self.gw_hist)) if self.gw_answers else ping_stats([])

    def mini(self):
        self.keep_alive()
        return {"ping": ping_stats(list(self.net_hist)), "router_ping": self._router(), "error": self.error}

    def snapshot(self):
        return dict(self.mini(), hist=list(self.net_hist), gw_hist=list(self.gw_hist), gateway=self.gateway,
                    router_answers=self.gw_answers, spikes=list(self.spikes))
