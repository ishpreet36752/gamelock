"""Minimal PDH (Performance Data Helper) wrapper with wildcard support.

Uses PdhAddEnglishCounterW so counter paths work on any Windows display
language. Wildcard counters (e.g. \\GPU Engine(*)\\Utilization Percentage)
are re-expanded by PDH on every collect, so new processes appear
automatically.
"""
import ctypes
import ctypes.wintypes as wt

pdh = ctypes.WinDLL("pdh")

PDH_FMT_DOUBLE = 0x00000200
PDH_FMT_NOCAP100 = 0x00008000
PDH_MORE_DATA = 0x800007D2


class _VALUE(ctypes.Structure):
    class _U(ctypes.Union):
        _fields_ = [("longValue", ctypes.c_long), ("doubleValue", ctypes.c_double),
                    ("largeValue", ctypes.c_longlong)]
    _fields_ = [("CStatus", wt.DWORD), ("u", _U)]


class _ITEM(ctypes.Structure):
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _VALUE)]


pdh.PdhOpenQueryW.restype = wt.DWORD
pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)]
pdh.PdhAddEnglishCounterW.restype = wt.DWORD
pdh.PdhAddEnglishCounterW.argtypes = [wt.HANDLE, ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(wt.HANDLE)]
pdh.PdhCollectQueryData.restype = wt.DWORD
pdh.PdhCollectQueryData.argtypes = [wt.HANDLE]
pdh.PdhGetFormattedCounterArrayW.restype = wt.DWORD
pdh.PdhGetFormattedCounterArrayW.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                             ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
pdh.PdhCloseQuery.restype = wt.DWORD
pdh.PdhCloseQuery.argtypes = [wt.HANDLE]


class Query:
    def __init__(self, paths):
        """paths: {key: english_counter_path}. Missing counters are skipped."""
        self.q = wt.HANDLE()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.q)) != 0:
            raise OSError("PdhOpenQuery failed")
        self.counters = {}
        self.missing = []
        for key, path in paths.items():
            h = wt.HANDLE()
            if pdh.PdhAddEnglishCounterW(self.q, path, 0, ctypes.byref(h)) == 0:
                self.counters[key] = h
            else:
                self.missing.append(key)
        self.collect()

    def collect(self):
        return pdh.PdhCollectQueryData(self.q) == 0

    def values(self, key):
        """{instance_name: value} for a counter (instance '' for single-instance)."""
        h = self.counters.get(key)
        if h is None:
            return {}
        size, count = wt.DWORD(0), wt.DWORD(0)
        fmt = PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
        r = pdh.PdhGetFormattedCounterArrayW(h, fmt, ctypes.byref(size), ctypes.byref(count), None)
        if r != PDH_MORE_DATA or size.value == 0:
            return {}
        buf = (ctypes.c_ubyte * size.value)()
        r = pdh.PdhGetFormattedCounterArrayW(h, fmt, ctypes.byref(size), ctypes.byref(count), buf)
        if r != 0:
            return {}
        items = ctypes.cast(buf, ctypes.POINTER(_ITEM))
        out = {}
        for i in range(count.value):
            it = items[i]
            if it.FmtValue.CStatus in (0, 1):
                out[it.szName or ""] = it.FmtValue.u.doubleValue
        return out

    def value(self, key, default=None):
        v = self.values(key)
        if not v:
            return default
        return next(iter(v.values()))

    def close(self):
        if self.q:
            pdh.PdhCloseQuery(self.q)
            self.q = None
