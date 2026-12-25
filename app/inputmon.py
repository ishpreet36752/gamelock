"""Raw Input monitor + global hotkeys on one hidden message-only window.

Mouse: the interval between raw reports while the mouse moves is the USB
polling interval, so polling rate is MEASURED. Polling delay is ESTIMATED as
half the interval (a movement waits on average half a poll). Sensor/MCU and
wireless link delay inside the mouse cannot be seen from the PC.

Keyboard: keyboards only send reports when a key changes, so the polling
rate is not observable from software -> reported as unavailable. Key events
still feed PresentMon's all-input-to-photon latency.

Registering with RIDEV_INPUTSINK only *reads* input; it never intercepts or
changes what the game receives.
"""
import collections
import ctypes
import ctypes.wintypes as wt
import re
import threading
import time

u32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
hid = ctypes.WinDLL("hid")

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("style", wt.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
                ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH), ("lpszMenuName", wt.LPCWSTR),
                ("lpszClassName", wt.LPCWSTR), ("hIconSm", wt.HICON)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", wt.USHORT), ("usUsage", wt.USHORT), ("dwFlags", wt.DWORD), ("hwndTarget", wt.HWND)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", wt.DWORD), ("dwSize", wt.DWORD), ("hDevice", wt.HANDLE), ("wParam", wt.WPARAM)]


class RAWMOUSE(ctypes.Structure):
    # usFlags is followed by a ULONG-aligned union, hence the explicit pad.
    _fields_ = [("usFlags", wt.USHORT), ("_pad", wt.USHORT), ("usButtonFlags", wt.USHORT), ("usButtonData", wt.USHORT),
                ("ulRawButtons", wt.ULONG), ("lLastX", ctypes.c_long), ("lLastY", ctypes.c_long),
                ("ulExtraInformation", wt.ULONG)]


class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode", wt.USHORT), ("Flags", wt.USHORT), ("Reserved", wt.USHORT), ("VKey", wt.USHORT),
                ("Message", wt.UINT), ("ExtraInformation", wt.ULONG)]


class MSG(ctypes.Structure):
    _fields_ = [("hwnd", wt.HWND), ("message", wt.UINT), ("wParam", wt.WPARAM), ("lParam", wt.LPARAM),
                ("time", wt.DWORD), ("pt", wt.POINT), ("lPrivate", wt.DWORD)]


u32.DefWindowProcW.restype = LRESULT
u32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
u32.RegisterClassExW.restype = wt.ATOM
u32.CreateWindowExW.restype = wt.HWND
u32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
u32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), wt.UINT, wt.UINT]
u32.GetRawInputData.restype = wt.UINT
u32.GetRawInputData.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, ctypes.POINTER(wt.UINT), wt.UINT]
u32.GetRawInputDeviceInfoW.restype = wt.UINT
u32.GetRawInputDeviceInfoW.argtypes = [wt.HANDLE, wt.UINT, wt.LPVOID, ctypes.POINTER(wt.UINT)]
u32.GetMessageW.argtypes = [ctypes.POINTER(MSG), wt.HWND, wt.UINT, wt.UINT]
u32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
u32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
u32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
u32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
u32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
u32.DestroyWindow.argtypes = [wt.HWND]
k32.GetModuleHandleW.restype = wt.HMODULE
k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
k32.GetCurrentThreadId.restype = wt.DWORD
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.CloseHandle.argtypes = [wt.HANDLE]
hid.HidD_GetProductString.argtypes = [wt.HANDLE, wt.LPVOID, wt.ULONG]
hid.HidD_GetManufacturerString.argtypes = [wt.HANDLE, wt.LPVOID, wt.ULONG]

WM_INPUT, WM_HOTKEY, WM_QUIT = 0x00FF, 0x0312, 0x0012
RID_INPUT, RIDI_DEVICENAME = 0x10000003, 0x20000007
RIM_TYPEMOUSE, RIM_TYPEKEYBOARD = 0, 1
RIDEV_INPUTSINK = 0x00000100
HWND_MESSAGE = wt.HWND(-3)
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
BUTTON_DOWN_FLAGS = 0x0001 | 0x0004 | 0x0010 | 0x0040 | 0x0100

VENDORS = {"1532": "Razer", "046D": "Logitech", "1038": "SteelSeries", "1B1C": "Corsair", "3434": "Keychron",
           "0B05": "ASUS", "258A": "SINO WEALTH", "320F": "Glorious/EVision", "373B": "Compx/Pulsar",
           "093A": "PixArt", "045E": "Microsoft", "04F2": "Chicony", "048D": "ITE", "1EA7": "SHARKOON",
           "2EA8": "Endgame Gear", "3554": "VXE/Compx", "0951": "HyperX", "03F0": "HP/HyperX", "25A7": "Areson"}

HOTKEYS = {  # id: (mods, vk, label)
    1: (MOD_CONTROL | MOD_ALT, ord("U"), "Ctrl+Alt+U  Unlock"),
    2: (MOD_CONTROL | MOD_ALT, ord("L"), "Ctrl+Alt+L  Lock selected game"),
    3: (MOD_CONTROL | MOD_ALT, ord("O"), "Ctrl+Alt+O  Toggle overlay"),
    4: (MOD_CONTROL | MOD_ALT, ord("B"), "Ctrl+Alt+B  Start / stop benchmark"),
}


class _Device:
    def __init__(self, kind, info):
        self.kind = kind
        self.info = info
        self.moves = collections.deque(maxlen=4000)   # perf_counter_ns of motion reports
        self.events = 0
        self.last = 0


def _device_info(hdev):
    if not hdev:
        return {"name": "Injected / virtual input", "vid": None, "pid": None, "path": ""}
    size = wt.UINT(0)
    u32.GetRawInputDeviceInfoW(hdev, RIDI_DEVICENAME, None, ctypes.byref(size))
    buf = ctypes.create_unicode_buffer(size.value + 1)
    u32.GetRawInputDeviceInfoW(hdev, RIDI_DEVICENAME, buf, ctypes.byref(size))
    path = buf.value
    m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", path, re.I)
    vid, pid = (m.group(1).upper(), m.group(2).upper()) if m else (None, None)
    name = None
    h = k32.CreateFileW(path, 0, 3, None, 3, 0, None)
    if h and h != wt.HANDLE(-1).value:
        pb = ctypes.create_unicode_buffer(128)
        if hid.HidD_GetProductString(h, pb, 256):
            name = pb.value.strip()
        k32.CloseHandle(h)
    if not name:
        name = ("%s device" % VENDORS.get(vid, "VID " + vid)) if vid else ("Built-in / ACPI device" if "ACPI" in path.upper() else "Unknown device")
    return {"name": name, "vid": vid, "pid": pid, "vendor": VENDORS.get(vid or "", ""), "path": path}


class InputMonitor:
    def __init__(self):
        self.lock = threading.Lock()
        self.devices = {}
        self.clicks = collections.deque(maxlen=200)
        self.keys = collections.deque(maxlen=200)
        self.hotkey_cb = {}
        self.hotkey_status = {}
        self.thread_id = None
        self.ok = False
        self.error = ""
        self._proc = WNDPROC(self._wndproc)
        self._buf = (ctypes.c_ubyte * 1024)()
        self._t = threading.Thread(target=self._run, name="inputmon", daemon=True)

    def start(self):
        self._t.start()

    def on_hotkey(self, hk_id, fn):
        self.hotkey_cb[hk_id] = fn

    def stop(self):
        if self.thread_id:
            u32.PostThreadMessageW(self.thread_id, WM_QUIT, 0, 0)

    # ------------------------------------------------------------ thread
    def _run(self):
        self.thread_id = k32.GetCurrentThreadId()
        hinst = k32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(wc)
        wc.lpfnWndProc = self._proc
        wc.hInstance = hinst
        wc.lpszClassName = "GameLockInputSink"
        u32.RegisterClassExW(ctypes.byref(wc))
        hwnd = u32.CreateWindowExW(0, "GameLockInputSink", "GameLockInput", 0, 0, 0, 0, 0,
                                   HWND_MESSAGE, None, hinst, None)
        if not hwnd:
            self.error = "CreateWindowEx failed (%d)" % ctypes.get_last_error()
            return
        devs = (RAWINPUTDEVICE * 2)(RAWINPUTDEVICE(1, 2, RIDEV_INPUTSINK, hwnd),
                                    RAWINPUTDEVICE(1, 6, RIDEV_INPUTSINK, hwnd))
        self.ok = bool(u32.RegisterRawInputDevices(devs, 2, ctypes.sizeof(RAWINPUTDEVICE)))
        if not self.ok:
            self.error = "RegisterRawInputDevices failed (%d)" % ctypes.get_last_error()
        for hk_id, (mods, vk, label) in HOTKEYS.items():
            ok = bool(u32.RegisterHotKey(hwnd, hk_id, mods | MOD_NOREPEAT, vk))
            self.hotkey_status[hk_id] = {"label": label, "registered": ok}
        msg = MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))
        for hk_id in HOTKEYS:
            u32.UnregisterHotKey(hwnd, hk_id)
        u32.DestroyWindow(hwnd)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_INPUT:
            try:
                self._on_input(lparam)
            except Exception:
                pass
            return u32.DefWindowProcW(hwnd, msg, wparam, lparam)
        if msg == WM_HOTKEY:
            fn = self.hotkey_cb.get(int(wparam))
            if fn:
                threading.Thread(target=fn, daemon=True).start()
            return 0
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _on_input(self, lparam):
        t = time.perf_counter_ns()
        size = wt.UINT(ctypes.sizeof(self._buf))
        n = u32.GetRawInputData(lparam, RID_INPUT, self._buf, ctypes.byref(size), ctypes.sizeof(RAWINPUTHEADER))
        if n == 0xFFFFFFFF or n < ctypes.sizeof(RAWINPUTHEADER):
            return
        hdr = RAWINPUTHEADER.from_buffer(self._buf)
        key = (hdr.dwType, hdr.hDevice or 0)
        with self.lock:
            dev = self.devices.get(key)
            if dev is None:
                kind = "mouse" if hdr.dwType == RIM_TYPEMOUSE else "keyboard" if hdr.dwType == RIM_TYPEKEYBOARD else "hid"
                dev = self.devices[key] = _Device(kind, _device_info(hdr.hDevice))
            dev.events += 1
            dev.last = t
            if hdr.dwType == RIM_TYPEMOUSE:
                m = RAWMOUSE.from_buffer(self._buf, ctypes.sizeof(RAWINPUTHEADER))
                if m.lLastX or m.lLastY:
                    dev.moves.append(t)
                if m.usButtonFlags & BUTTON_DOWN_FLAGS:
                    self.clicks.append(t)
            elif hdr.dwType == RIM_TYPEKEYBOARD:
                k = RAWKEYBOARD.from_buffer(self._buf, ctypes.sizeof(RAWINPUTHEADER))
                if not k.Flags & 1:  # key down
                    self.keys.append(t)

    # ------------------------------------------------------------ stats
    @staticmethod
    def _poll_stats(moves, now, bin_ns=100_000_000, win_bins=3):
        """Polling rate = most motion reports seen in any 300 ms window of the last 3 s.

        Counting is immune to our own message-handling bursts (Python processes
        queued WM_INPUT in clumps when other threads hold the GIL): a burst moves
        reports around inside a window but does not change how many arrived.
        A mouse only reports when it moves, so slow movement reads low; the
        busiest window is the closest to the true polling rate.
        """
        recent = [x for x in moves if now - x < 3_000_000_000]
        if len(recent) < 60:
            return None
        start = recent[0]
        nb = int((now - start) // bin_ns) + 1
        bins = [0] * nb
        for x in recent:
            bins[min(nb - 1, int((x - start) // bin_ns))] += 1
        if nb < win_bins:
            return None
        best = max(sum(bins[i:i + win_bins]) for i in range(nb - win_bins + 1))
        hz = best / (win_bins * bin_ns / 1e9)
        if hz < 60:
            return None
        interval = 1000 / hz
        return {"hz": int(round(hz)), "interval_ms": round(interval, 3), "poll_delay_ms": round(interval / 2, 3),
                "samples": len(recent), "nearest_std": min((125, 250, 500, 1000, 2000, 4000, 8000), key=lambda s: abs(s - hz))}

    def snapshot(self):
        now = time.perf_counter_ns()
        mice, kbs = [], []
        with self.lock:
            items = list(self.devices.values())
            moves = {id(d): list(d.moves) for d in items}
            clicks = list(self.clicks)
            keys = list(self.keys)
        for d in items:
            base = {"name": d.info["name"], "vid": d.info.get("vid"), "pid": d.info.get("pid"),
                    "vendor": d.info.get("vendor", ""), "events": d.events,
                    "idle_s": round((now - d.last) / 1e9, 1) if d.last else None}
            if d.kind == "mouse":
                st = self._poll_stats(moves[id(d)], now)
                base["moving"] = bool(st and "hz" in st)
                if st:
                    base.update(st)
                mice.append(base)
            elif d.kind == "keyboard":
                kbs.append(base)
        mice.sort(key=lambda x: (x["idle_s"] is None, x["idle_s"] or 0))
        kbs.sort(key=lambda x: (x["idle_s"] is None, x["idle_s"] or 0))
        return {"ok": self.ok, "error": self.error, "mice": mice, "keyboards": kbs,
                "clicks_10s": sum(1 for c in clicks if now - c < 10e9),
                "keys_10s": sum(1 for k in keys if now - k < 10e9),
                "hotkeys": list(self.hotkey_status.values())}
