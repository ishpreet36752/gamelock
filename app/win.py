"""Thin ctypes layer over the documented Win32 APIs Game Lock uses.

Everything here is a supported, documented API: priority classes,
SetProcessInformation (power throttling / memory priority), affinity,
CPU-set topology, power schemes, window and monitor queries.
"""
import ctypes
import ctypes.wintypes as wt
import os
import time

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
u32 = ctypes.WinDLL("user32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
advapi = ctypes.WinDLL("advapi32", use_last_error=True)

HANDLE = wt.HANDLE
DWORD = wt.DWORD
BOOL = wt.BOOL

PROCESS_SET_INFORMATION = 0x0200
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000

PRIORITY = {
    "idle": 0x40,
    "below_normal": 0x4000,
    "normal": 0x20,
    "above_normal": 0x8000,
    "high": 0x80,
    "realtime": 0x100,
}
PRIORITY_NAME = {v: k for k, v in PRIORITY.items()}
PRIORITY_RANK = {0x40: 0, 0x4000: 1, 0x20: 2, 0x8000: 3, 0x80: 4, 0x100: 5}  # idle .. realtime

# SetProcessInformation classes
ProcessMemoryPriority = 0
ProcessPowerThrottling = 4
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4


class FILETIME64(ctypes.Structure):
    _fields_ = [("v", ctypes.c_ulonglong)]


class POWER_THROTTLING(ctypes.Structure):
    _fields_ = [("Version", wt.ULONG), ("ControlMask", wt.ULONG), ("StateMask", wt.ULONG)]


class MEMORY_PRIORITY_INFORMATION(ctypes.Structure):
    _fields_ = [("MemoryPriority", wt.ULONG)]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [("cb", DWORD), ("PageFaultCount", DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", DWORD), ("cntUsage", DWORD), ("th32ProcessID", DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", DWORD),
                ("cntThreads", DWORD), ("th32ParentProcessID", DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", DWORD),
                ("szExeFile", ctypes.c_wchar * 260)]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", DWORD), ("dwMemoryLoad", DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class GUID(ctypes.Structure):
    _fields_ = [("Data1", DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]

    @classmethod
    def from_str(cls, s):
        import uuid
        return cls.from_buffer_copy(uuid.UUID(s).bytes_le)

    def __str__(self):
        import uuid
        return str(uuid.UUID(bytes_le=bytes(self)))


class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", DWORD), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", DWORD),
                ("szDevice", ctypes.c_wchar * 32)]


def _sig(fn, res, *args):
    fn.restype = res
    fn.argtypes = list(args)
    return fn


_sig(k32.OpenProcess, HANDLE, DWORD, BOOL, DWORD)
_sig(k32.CloseHandle, BOOL, HANDLE)
_sig(k32.GetPriorityClass, DWORD, HANDLE)
_sig(k32.SetPriorityClass, BOOL, HANDLE, DWORD)
_sig(k32.SetProcessInformation, BOOL, HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD)
_sig(k32.GetProcessInformation, BOOL, HANDLE, ctypes.c_int, ctypes.c_void_p, DWORD)
_sig(k32.GetProcessAffinityMask, BOOL, HANDLE, ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(ctypes.c_size_t))
_sig(k32.SetProcessAffinityMask, BOOL, HANDLE, ctypes.c_size_t)
_sig(k32.GetProcessTimes, BOOL, HANDLE, ctypes.POINTER(FILETIME64), ctypes.POINTER(FILETIME64),
     ctypes.POINTER(FILETIME64), ctypes.POINTER(FILETIME64))
_sig(k32.GetProcessIoCounters, BOOL, HANDLE, ctypes.POINTER(IO_COUNTERS))
_sig(k32.QueryFullProcessImageNameW, BOOL, HANDLE, DWORD, ctypes.c_wchar_p, ctypes.POINTER(DWORD))
_sig(k32.CreateToolhelp32Snapshot, HANDLE, DWORD, DWORD)
_sig(k32.Process32FirstW, BOOL, HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_sig(k32.Process32NextW, BOOL, HANDLE, ctypes.POINTER(PROCESSENTRY32W))
_sig(k32.ProcessIdToSessionId, BOOL, DWORD, ctypes.POINTER(DWORD))
_sig(k32.GlobalMemoryStatusEx, BOOL, ctypes.POINTER(MEMORYSTATUSEX))
_sig(k32.GetSystemCpuSetInformation, BOOL, ctypes.c_void_p, wt.ULONG, ctypes.POINTER(wt.ULONG), HANDLE, wt.ULONG)
_sig(k32.WaitForSingleObject, DWORD, HANDLE, DWORD)
_sig(k32.GetExitCodeProcess, BOOL, HANDLE, ctypes.POINTER(DWORD))
_sig(k32.GetCurrentProcessId, DWORD)
_sig(psapi.GetProcessMemoryInfo, BOOL, HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), DWORD)
_sig(powrprof.PowerGetActiveScheme, DWORD, HANDLE, ctypes.POINTER(ctypes.POINTER(GUID)))
_sig(powrprof.PowerSetActiveScheme, DWORD, HANDLE, ctypes.POINTER(GUID))
_sig(powrprof.PowerEnumerate, DWORD, HANDLE, ctypes.c_void_p, ctypes.c_void_p, DWORD, wt.ULONG,
     ctypes.c_void_p, ctypes.POINTER(DWORD))
_sig(powrprof.PowerReadFriendlyName, DWORD, HANDLE, ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_void_p,
     ctypes.c_void_p, ctypes.POINTER(DWORD))
_sig(k32.LocalFree, ctypes.c_void_p, ctypes.c_void_p)

WNDENUMPROC = ctypes.WINFUNCTYPE(BOOL, wt.HWND, wt.LPARAM)
_sig(u32.EnumWindows, BOOL, WNDENUMPROC, wt.LPARAM)
_sig(u32.GetWindowThreadProcessId, DWORD, wt.HWND, ctypes.POINTER(DWORD))
_sig(u32.IsWindowVisible, BOOL, wt.HWND)
_sig(u32.IsIconic, BOOL, wt.HWND)
_sig(u32.GetWindowRect, BOOL, wt.HWND, ctypes.POINTER(RECT))
_sig(u32.GetWindowTextW, ctypes.c_int, wt.HWND, ctypes.c_wchar_p, ctypes.c_int)
_sig(u32.GetWindow, wt.HWND, wt.HWND, ctypes.c_uint)
_sig(u32.GetForegroundWindow, wt.HWND)
_sig(u32.MonitorFromWindow, wt.HANDLE, wt.HWND, DWORD)
_sig(u32.GetMonitorInfoW, BOOL, wt.HANDLE, ctypes.POINTER(MONITORINFOEXW))

GW_OWNER = 4
INVALID_HANDLE = HANDLE(-1).value


# ---------------------------------------------------------------- processes
def open_process(pid, access=PROCESS_QUERY_LIMITED_INFORMATION):
    h = k32.OpenProcess(access, False, pid)
    return h or None


def close(h):
    if h:
        k32.CloseHandle(h)


class Proc:
    """Context manager around an OpenProcess handle."""

    def __init__(self, pid, access=PROCESS_QUERY_LIMITED_INFORMATION):
        self.pid, self.access, self.h = pid, access, None

    def __enter__(self):
        self.h = open_process(self.pid, self.access)
        return self.h

    def __exit__(self, *a):
        close(self.h)


def list_processes():
    """[{pid, ppid, name, threads}] via Toolhelp (no admin needed)."""
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    out = []
    if snap == INVALID_HANDLE or not snap:
        return out
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            out.append({"pid": e.th32ProcessID, "ppid": e.th32ParentProcessID,
                        "name": e.szExeFile, "threads": e.cntThreads})
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        close(snap)
    return out


def session_id(pid):
    s = DWORD()
    return s.value if k32.ProcessIdToSessionId(pid, ctypes.byref(s)) else -1


def image_path(h):
    buf = ctypes.create_unicode_buffer(1024)
    n = DWORD(1024)
    return buf.value if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else ""


def command_line(pid):
    """Command line of a process, or "" if it can't be read."""
    with Proc(pid) as h:
        if not h:
            return ""
        buf = ctypes.create_string_buffer(65536 + 32)
        got = wt.ULONG()
        # ProcessCommandLineInformation (60): a UNICODE_STRING whose text lives in the same buffer
        if ctypes.WinDLL("ntdll").NtQueryInformationProcess(HANDLE(h), 60, buf, len(buf), ctypes.byref(got)) != 0:
            return ""
        length = ctypes.c_ushort.from_buffer(buf).value
        ptr = ctypes.c_void_p.from_buffer(buf, ctypes.sizeof(ctypes.c_void_p)).value
        return ctypes.wstring_at(ptr, length // 2) if ptr and length else ""


def process_times(h):
    """(create_filetime, kernel_100ns, user_100ns) or None."""
    c, e, k, u = FILETIME64(), FILETIME64(), FILETIME64(), FILETIME64()
    if not k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
        return None
    return c.v, k.v, u.v


STILL_ACTIVE = 259


def is_running(h):
    """True if the process behind handle h has not exited.

    OpenProcess still succeeds on a process that has EXITED as long as anyone
    (e.g. PresentMon) holds a handle to it, so being able to open a PID proves
    nothing - check the exit code.
    """
    code = DWORD()
    return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == STILL_ACTIVE


def create_time(pid):
    """Creation time of a LIVE process, or None if it doesn't exist / has exited."""
    with Proc(pid) as h:
        if not h or not is_running(h):
            return None
        t = process_times(h)
        return t[0] if t else None


def proc_info(pid):
    """Minimal row for one live process, read directly (no sampler delay)."""
    p = next((x for x in list_processes() if x["pid"] == pid), None)
    if not p:
        return None
    with Proc(pid) as h:
        if not h or not is_running(h):
            return None
        t = process_times(h)
        return {"pid": pid, "ppid": p["ppid"], "name": p["name"], "path": image_path(h),
                "ctime": t[0] if t else None, "session": session_id(pid), "window": "",
                "cpu": 0.0, "mem": 0, "io_r": 0.0, "io_w": 0.0, "gpu": 0.0, "vram": 0, "access": True}


def is_alive(pid, ctime=None):
    """pid is running and (if given) is the same process instance that started at ctime."""
    ct = create_time(pid)
    return ct is not None and (ctime is None or ct == ctime)


def io_counters(h):
    io = IO_COUNTERS()
    return io if k32.GetProcessIoCounters(h, ctypes.byref(io)) else None


def private_bytes(h):
    m = PROCESS_MEMORY_COUNTERS_EX()
    m.cb = ctypes.sizeof(m)
    if psapi.GetProcessMemoryInfo(h, ctypes.byref(m), m.cb):
        return m.PrivateUsage
    return 0


def get_priority(h):
    return k32.GetPriorityClass(h)


def set_priority(h, cls):
    return bool(k32.SetPriorityClass(h, cls))


def get_throttling(h):
    st = POWER_THROTTLING(PROCESS_POWER_THROTTLING_CURRENT_VERSION, 0, 0)
    if k32.GetProcessInformation(h, ProcessPowerThrottling, ctypes.byref(st), ctypes.sizeof(st)):
        return st.ControlMask, st.StateMask
    return None


def set_throttling(h, control, state):
    st = POWER_THROTTLING(PROCESS_POWER_THROTTLING_CURRENT_VERSION, control, state)
    return bool(k32.SetProcessInformation(h, ProcessPowerThrottling, ctypes.byref(st), ctypes.sizeof(st)))


def get_memory_priority(h):
    m = MEMORY_PRIORITY_INFORMATION()
    if k32.GetProcessInformation(h, ProcessMemoryPriority, ctypes.byref(m), ctypes.sizeof(m)):
        return m.MemoryPriority
    return None


def set_memory_priority(h, value):
    m = MEMORY_PRIORITY_INFORMATION(value)
    return bool(k32.SetProcessInformation(h, ProcessMemoryPriority, ctypes.byref(m), ctypes.sizeof(m)))


def get_affinity(h):
    p, s = ctypes.c_size_t(), ctypes.c_size_t()
    if k32.GetProcessAffinityMask(h, ctypes.byref(p), ctypes.byref(s)):
        return p.value, s.value
    return None


def set_affinity(h, mask):
    return bool(k32.SetProcessAffinityMask(h, mask))


def last_error():
    return ctypes.get_last_error()


# ---------------------------------------------------------------- topology
def cpu_sets():
    """Logical CPUs with EfficiencyClass (hybrid Intel: higher = P-core)."""
    need = wt.ULONG(0)
    k32.GetSystemCpuSetInformation(None, 0, ctypes.byref(need), None, 0)
    buf = (ctypes.c_ubyte * need.value)()
    if not k32.GetSystemCpuSetInformation(buf, need, ctypes.byref(need), None, 0):
        return []
    raw, out, off = bytes(buf), [], 0
    while off + 8 <= len(raw):
        size = int.from_bytes(raw[off:off + 4], "little")
        if size == 0:
            break
        typ = int.from_bytes(raw[off + 4:off + 8], "little")
        if typ == 0 and size >= 24:
            out.append({
                "id": int.from_bytes(raw[off + 8:off + 12], "little"),
                "group": int.from_bytes(raw[off + 12:off + 14], "little"),
                "lp": raw[off + 14], "core": raw[off + 15],
                "eff": raw[off + 18],
            })
        off += size
    return out


def core_classes():
    """{logical_index: 'P'|'E'} — 'P' for every core on non-hybrid CPUs."""
    sets = cpu_sets()
    if not sets:
        return {}
    top = max(s["eff"] for s in sets)
    hybrid = len({s["eff"] for s in sets}) > 1
    return {s["lp"]: ("P" if (not hybrid or s["eff"] == top) else "E") for s in sets}


def core_index():
    """{logical_index: physical core}: threads of one core share a number."""
    return {s["lp"]: s["core"] for s in cpu_sets()}


def memory_status():
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    k32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m


def cpu_name():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as k:
            return winreg.QueryValueEx(k, "ProcessorNameString")[0].strip()
    except OSError:
        return "CPU"


# ---------------------------------------------------------------- power schemes
HIGH_PERFORMANCE = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
ULTIMATE_PERFORMANCE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"


def active_scheme():
    p = ctypes.POINTER(GUID)()
    if powrprof.PowerGetActiveScheme(None, ctypes.byref(p)) != 0:
        return None
    s = str(p.contents)
    k32.LocalFree(p)
    return s


def set_active_scheme(guid):
    g = GUID.from_str(guid)
    return powrprof.PowerSetActiveScheme(None, ctypes.byref(g)) == 0


def list_schemes():
    out, i = [], 0
    while True:
        buf = (ctypes.c_ubyte * 16)()
        size = DWORD(16)
        if powrprof.PowerEnumerate(None, None, None, 16, i, buf, ctypes.byref(size)) != 0:
            break
        g = GUID.from_buffer_copy(bytes(buf))
        nsz = DWORD(0)
        powrprof.PowerReadFriendlyName(None, ctypes.byref(g), None, None, None, ctypes.byref(nsz))
        name = ""
        if nsz.value:
            nb = ctypes.create_string_buffer(nsz.value)
            if powrprof.PowerReadFriendlyName(None, ctypes.byref(g), None, None, nb, ctypes.byref(nsz)) == 0:
                name = nb.raw.decode("utf-16-le", "ignore").rstrip("\x00")
        out.append({"guid": str(g), "name": name})
        i += 1
    return out


def best_performance_scheme():
    schemes = {s["guid"]: s["name"] for s in list_schemes()}
    for guid in (ULTIMATE_PERFORMANCE, HIGH_PERFORMANCE):
        if guid in schemes:
            return guid, schemes[guid]
    for guid, name in schemes.items():
        if "ultimate" in name.lower() or "high performance" in name.lower():
            return guid, name
    return None, None


# ---------------------------------------------------------------- windows
def windows_by_pid():
    """{pid: [(hwnd, title, area, rect)]} for visible, unowned top-level windows."""
    out = {}

    def cb(hwnd, _):
        if not u32.IsWindowVisible(hwnd) or u32.GetWindow(hwnd, GW_OWNER):
            return True
        pid = DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        r = RECT()
        u32.GetWindowRect(hwnd, ctypes.byref(r))
        area = max(0, r.right - r.left) * max(0, r.bottom - r.top)
        if area < 40000:
            return True
        t = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(hwnd, t, 256)
        out.setdefault(pid.value, []).append((hwnd, t.value, area, (r.left, r.top, r.right, r.bottom)))
        return True

    u32.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def foreground_pid():
    hwnd = u32.GetForegroundWindow()
    if not hwnd:
        return 0, None
    pid = DWORD()
    u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value, hwnd


def monitor_of_window(hwnd):
    """(device_name, monitor_rect) for the monitor showing hwnd."""
    hm = u32.MonitorFromWindow(hwnd, 2)
    mi = MONITORINFOEXW()
    mi.cbSize = ctypes.sizeof(mi)
    if not hm or not u32.GetMonitorInfoW(hm, ctypes.byref(mi)):
        return None, None
    r = mi.rcMonitor
    return mi.szDevice, (r.left, r.top, r.right, r.bottom)


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def wait_process(pid):
    """Block until pid exits. Returns False if it can't be opened."""
    h = open_process(pid, SYNCHRONIZE)
    if not h:
        return False
    try:
        k32.WaitForSingleObject(h, 0xFFFFFFFF)
    finally:
        close(h)
    return True


def now_ms():
    return int(time.time() * 1000)


SELF_PID = os.getpid()
