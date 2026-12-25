"""NVIDIA NVML via ctypes (nvml.dll ships with the NVIDIA driver).

Gives measured PCIe TX/RX throughput, memory-controller busy %, clocks,
temperature and power. If no NVIDIA GPU/driver is present, available=False.
"""
import ctypes
import os

NVML_PCIE_TX, NVML_PCIE_RX = 0, 1
CLOCK_GRAPHICS, CLOCK_MEM = 0, 2


class _Util(ctypes.Structure):
    _fields_ = [("gpu", ctypes.c_uint), ("memory", ctypes.c_uint)]


class _Mem(ctypes.Structure):
    _fields_ = [("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong), ("used", ctypes.c_ulonglong)]


class NVML:
    def __init__(self):
        self.available = False
        self.devices = []
        self.lib = None
        for path in (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll"),
                     r"C:\Program Files\NVIDIA Corporation\NVSMI\nvml.dll"):
            try:
                self.lib = ctypes.CDLL(path)
                break
            except OSError:
                continue
        if not self.lib:
            return
        try:
            if self.lib.nvmlInit_v2() != 0:
                return
            n = ctypes.c_uint()
            self.lib.nvmlDeviceGetCount_v2(ctypes.byref(n))
            for i in range(n.value):
                h = ctypes.c_void_p()
                if self.lib.nvmlDeviceGetHandleByIndex_v2(i, ctypes.byref(h)) == 0:
                    name = ctypes.create_string_buffer(96)
                    self.lib.nvmlDeviceGetName(h, name, 96)
                    info = {"handle": h, "name": name.value.decode(errors="ignore")}
                    info["bus_width"] = self._uint("nvmlDeviceGetMemoryBusWidth", h)
                    info["max_mem_clock"] = self._uint("nvmlDeviceGetMaxClockInfo", h, CLOCK_MEM)
                    info["max_gfx_clock"] = self._uint("nvmlDeviceGetMaxClockInfo", h, CLOCK_GRAPHICS)
                    gen, width = self._uint("nvmlDeviceGetMaxPcieLinkGeneration", h), self._uint("nvmlDeviceGetMaxPcieLinkWidth", h)
                    info["pcie_max"] = "PCIe %d.0 x%d" % (gen, width) if gen and width else None
                    # GDDR: NVML reports half the effective data rate -> x2 for DDR.
                    if info["bus_width"] and info["max_mem_clock"]:
                        info["peak_vram_gbps"] = info["max_mem_clock"] * 1e6 * 2 * info["bus_width"] / 8 / 1e9
                    else:
                        info["peak_vram_gbps"] = None
                    self.devices.append(info)
            self.available = bool(self.devices)
        except (OSError, AttributeError):
            self.available = False

    def _uint(self, fn, h, *args):
        v = ctypes.c_uint()
        try:
            if getattr(self.lib, fn)(h, *args, ctypes.byref(v)) == 0:
                return v.value
        except AttributeError:
            pass
        return None

    THROTTLE = [(0x1, "idle"), (0x4, "power limit"), (0x8, "hardware slowdown"), (0x20, "software thermal limit"),
                (0x40, "hardware thermal limit"), (0x80, "power brake"), (0x2, "app clock setting"), (0x100, "display clock")]

    def limits(self, idx=0):
        """Power limits, max clocks and current throttle reasons (read-only)."""
        d = self.devices[idx]
        h = d["handle"]
        u = lambda fn, *a: self._uint(fn, h, *a)
        out = {"power_limit_w": (u("nvmlDeviceGetPowerManagementLimit") or 0) / 1000 or None,
               "enforced_limit_w": (u("nvmlDeviceGetEnforcedPowerLimit") or 0) / 1000 or None,
               "default_limit_w": (u("nvmlDeviceGetPowerManagementDefaultLimit") or 0) / 1000 or None,
               "max_gfx_clock": d.get("max_gfx_clock"), "max_mem_clock": d.get("max_mem_clock")}
        mn, mx = ctypes.c_uint(), ctypes.c_uint()
        try:
            if self.lib.nvmlDeviceGetPowerManagementLimitConstraints(h, ctypes.byref(mn), ctypes.byref(mx)) == 0:
                out["limit_min_w"], out["limit_max_w"] = mn.value / 1000, mx.value / 1000
        except AttributeError:
            pass
        r = ctypes.c_ulonglong()
        fn = getattr(self.lib, "nvmlDeviceGetCurrentClocksEventReasons", None) or getattr(self.lib, "nvmlDeviceGetCurrentClocksThrottleReasons", None)
        if fn and fn(h, ctypes.byref(r)) == 0:
            out["throttle"] = [name for bit, name in self.THROTTLE if r.value & bit]
        sl = ctypes.c_uint()
        for key, th in (("slowdown_temp", 1), ("shutdown_temp", 0), ("target_temp", 4)):
            try:
                if self.lib.nvmlDeviceGetTemperatureThreshold(h, th, ctypes.byref(sl)) == 0:
                    out[key] = sl.value
            except AttributeError:
                pass
        return out

    def sample(self, idx=0, pcie=True):
        d = self.devices[idx]
        h = d["handle"]
        u, m = _Util(), _Mem()
        out = {"name": d["name"]}
        if self.lib.nvmlDeviceGetUtilizationRates(h, ctypes.byref(u)) == 0:
            out["util"] = u.gpu
            out["mem_busy"] = u.memory
        if self.lib.nvmlDeviceGetMemoryInfo(h, ctypes.byref(m)) == 0:
            out["vram_total"], out["vram_used"] = m.total, m.used
        out["gfx_clock"] = self._uint("nvmlDeviceGetClockInfo", h, CLOCK_GRAPHICS)
        out["mem_clock"] = self._uint("nvmlDeviceGetClockInfo", h, CLOCK_MEM)
        out["temp"] = self._uint("nvmlDeviceGetTemperature", h, 0)
        p = self._uint("nvmlDeviceGetPowerUsage", h)
        out["power_w"] = p / 1000 if p is not None else None
        out["pcie_gen"] = self._uint("nvmlDeviceGetCurrPcieLinkGeneration", h)
        out["pcie_width"] = self._uint("nvmlDeviceGetCurrPcieLinkWidth", h)
        if pcie:  # each call samples a ~20 ms window inside the driver
            tx = self._uint("nvmlDeviceGetPcieThroughput", h, NVML_PCIE_TX)
            rx = self._uint("nvmlDeviceGetPcieThroughput", h, NVML_PCIE_RX)
            out["pcie_tx_mbps"] = tx / 1024 if tx is not None else None   # GPU -> host
            out["pcie_rx_mbps"] = rx / 1024 if rx is not None else None   # host -> GPU
        if d.get("bus_width") and out.get("mem_clock") and "mem_busy" in out:
            # busy % is relative to the CURRENT memory clock, so scale by that, not the max.
            cur_peak = out["mem_clock"] * 1e6 * 2 * d["bus_width"] / 8 / 1e9
            out["vram_now_peak_gbps"] = cur_peak
            out["vram_est_gbps"] = cur_peak * out["mem_busy"] / 100
            out["peak_vram_gbps"] = d["peak_vram_gbps"]
        return out
