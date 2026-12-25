"""Enumerate GPUs through DXGI (COM vtable calls via ctypes).

Gives each adapter's name, LUID (to match PDH 'GPU Engine' instances) and
dedicated/shared memory budgets.
"""
import ctypes
import ctypes.wintypes as wt
import uuid

HRESULT = ctypes.c_long


def gpu_kind(name, vendor, dedicated):
    """'integrated' | 'discrete'. Memory size alone is not enough: AMD laptop chips often
    reserve 2 GB or more for their built-in graphics, which are named "Radeon ... Graphics"."""
    n = (name or "").lower().replace("(tm)", "").strip()
    if vendor == 0x1002 and "radeon" in n and n.endswith("graphics"):
        return "integrated"
    return "discrete" if dedicated > 512 * 1024 * 1024 else "integrated"


class _LUID(ctypes.Structure):
    _fields_ = [("Low", wt.DWORD), ("High", ctypes.c_long)]


class _DESC1(ctypes.Structure):
    _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint),
                ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t), ("AdapterLuid", _LUID), ("Flags", ctypes.c_uint)]


def _vfunc(obj, index, restype, *argtypes):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])


def adapters():
    out = []
    try:
        dxgi = ctypes.WinDLL("dxgi")
    except OSError:
        return out
    iid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("770aae78-f26f-4dba-a829-253c83d1b387").bytes_le)
    factory = ctypes.c_void_p()
    if dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory)) != 0:
        return out
    try:
        enum1 = _vfunc(factory, 12, HRESULT, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
        i = 0
        while True:
            ad = ctypes.c_void_p()
            if enum1(factory, i, ctypes.byref(ad)) != 0:
                break
            d = _DESC1()
            _vfunc(ad, 10, HRESULT, ctypes.POINTER(_DESC1))(ad, ctypes.byref(d))
            _vfunc(ad, 2, ctypes.c_ulong)(ad)  # Release
            software = bool(d.Flags & 2)
            if not software:
                luid = "luid_0x%08X_0x%08X" % (d.AdapterLuid.High & 0xFFFFFFFF, d.AdapterLuid.Low)
                out.append({
                    "name": d.Description, "vendor": d.VendorId, "luid": luid.lower(),
                    "dedicated_total": d.DedicatedVideoMemory, "shared_total": d.SharedSystemMemory,
                    "kind": gpu_kind(d.Description, d.VendorId, d.DedicatedVideoMemory),
                })
            i += 1
    finally:
        _vfunc(factory, 2, ctypes.c_ulong)(factory)
    return out
