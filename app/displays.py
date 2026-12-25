"""Detect connected displays: EDID name, resolution, current/max refresh.

EDID is read from the registry (no admin). Refresh comes from
EnumDisplaySettings. Panel response time is NOT in EDID and cannot be
measured from software — the UI labels it as needing a sensor.
"""
import ctypes
import ctypes.wintypes as wt
import winreg

u32 = ctypes.WinDLL("user32")


class DISPLAY_DEVICEW(ctypes.Structure):
    _fields_ = [("cb", wt.DWORD), ("DeviceName", ctypes.c_wchar * 32), ("DeviceString", ctypes.c_wchar * 128),
                ("StateFlags", wt.DWORD), ("DeviceID", ctypes.c_wchar * 128), ("DeviceKey", ctypes.c_wchar * 128)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", wt.WORD), ("dmDriverVersion", wt.WORD),
                ("dmSize", wt.WORD), ("dmDriverExtra", wt.WORD), ("dmFields", wt.DWORD),
                ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long),
                ("dmDisplayOrientation", wt.DWORD), ("dmDisplayFixedOutput", wt.DWORD),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short),
                ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short), ("dmFormName", ctypes.c_wchar * 32),
                ("dmLogPixels", wt.WORD), ("dmBitsPerPel", wt.DWORD), ("dmPelsWidth", wt.DWORD),
                ("dmPelsHeight", wt.DWORD), ("dmDisplayFlags", wt.DWORD), ("dmDisplayFrequency", wt.DWORD),
                ("dmICMMethod", wt.DWORD), ("dmICMIntent", wt.DWORD), ("dmMediaType", wt.DWORD),
                ("dmDitherType", wt.DWORD), ("dmReserved1", wt.DWORD), ("dmReserved2", wt.DWORD),
                ("dmPanningWidth", wt.DWORD), ("dmPanningHeight", wt.DWORD)]


u32.EnumDisplayDevicesW.argtypes = [ctypes.c_wchar_p, wt.DWORD, ctypes.POINTER(DISPLAY_DEVICEW), wt.DWORD]
u32.EnumDisplaySettingsW.argtypes = [ctypes.c_wchar_p, wt.DWORD, ctypes.POINTER(DEVMODEW)]

ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
PNP_VENDORS = {"SAM": "Samsung", "ACR": "Acer", "BOE": "BOE", "AUO": "AU Optronics", "LGD": "LG Display",
               "GSM": "LG", "DEL": "Dell", "AUS": "ASUS", "BNQ": "BenQ", "MSI": "MSI", "AOC": "AOC",
               "HWP": "HP", "LEN": "Lenovo", "SHP": "Sharp", "CMN": "Innolux", "VSC": "ViewSonic",
               "GBT": "Gigabyte", "SDC": "Samsung Display", "NCP": "Najing CEC Panda", "CSO": "CSOT"}


def parse_edid(edid):
    """Return {name, serial, mfg, product_code, max_v_hz} from raw EDID bytes."""
    out = {}
    if len(edid) < 128 or edid[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return out
    m = int.from_bytes(edid[8:10], "big")
    out["mfg"] = "".join(chr(((m >> s) & 0x1F) + 64) for s in (10, 5, 0))
    out["product_code"] = "%04X" % int.from_bytes(edid[10:12], "little")
    out["year"] = edid[17] + 1990
    for off in (54, 72, 90, 108):
        d = edid[off:off + 18]
        if d[0:2] != b"\x00\x00":
            continue
        tag, text = d[3], d[5:18].split(b"\x0a")[0].decode("ascii", "ignore").strip()
        if tag == 0xFC:
            out["name"] = text
        elif tag == 0xFF:
            out["serial"] = text
        elif tag == 0xFD:
            out["max_v_hz"] = d[6] + (255 if d[4] & 0x02 else 0)
    return out


def _edid_for(device_id):
    # \\?\DISPLAY#SAM7393#5&abc&0&UID4353#{guid}  ->  DISPLAY\SAM7393\5&abc&0&UID4353
    try:
        parts = device_id.split("#")
        key = r"SYSTEM\CurrentControlSet\Enum\DISPLAY\%s\%s\Device Parameters" % (parts[1], parts[2])
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            return bytes(winreg.QueryValueEx(k, "EDID")[0])
    except (OSError, IndexError):
        return b""


def list_displays():
    out = []
    i = 0
    while True:
        ad = DISPLAY_DEVICEW()
        ad.cb = ctypes.sizeof(ad)
        if not u32.EnumDisplayDevicesW(None, i, ctypes.byref(ad), 0):
            break
        i += 1
        if not ad.StateFlags & 0x1:  # attached to desktop
            continue
        mon = DISPLAY_DEVICEW()
        mon.cb = ctypes.sizeof(mon)
        u32.EnumDisplayDevicesW(ad.DeviceName, 0, ctypes.byref(mon), 1)
        edid = parse_edid(_edid_for(mon.DeviceID))
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        u32.EnumDisplaySettingsW(ad.DeviceName, ENUM_CURRENT_SETTINGS, ctypes.byref(dm))
        cur = (dm.dmPelsWidth, dm.dmPelsHeight, dm.dmDisplayFrequency)
        max_hz, j = cur[2], 0
        while True:
            m = DEVMODEW()
            m.dmSize = ctypes.sizeof(m)
            if not u32.EnumDisplaySettingsW(ad.DeviceName, j, ctypes.byref(m)):
                break
            if (m.dmPelsWidth, m.dmPelsHeight) == cur[:2]:
                max_hz = max(max_hz, m.dmDisplayFrequency)
            j += 1
        mfg = edid.get("mfg", "")
        name = edid.get("name") or mon.DeviceString or "Display"
        out.append({
            "device": ad.DeviceName, "gpu": ad.DeviceString, "primary": bool(ad.StateFlags & 0x4),
            "name": name, "vendor": PNP_VENDORS.get(mfg, mfg), "pnp": mfg + edid.get("product_code", ""),
            "width": cur[0], "height": cur[1], "hz": cur[2], "max_hz": max_hz,
            "edid_max_hz": edid.get("max_v_hz"), "year": edid.get("year"),
            "x": dm.dmPositionX, "y": dm.dmPositionY,
            "frame_ms": round(1000 / cur[2], 3) if cur[2] else None,
        })
    return out
