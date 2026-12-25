"""Physical disk model names and the NVMe SMART/Health log.

Model/bus: IOCTL_STORAGE_QUERY_PROPERTY (works without admin).
NVMe health (lifetime data written, % used, temperature): the documented
StorageDeviceProtocolSpecificProperty query; needs an elevated process.
"""
import ctypes
import ctypes.wintypes as wt

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateFileW.restype = wt.HANDLE
k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD, wt.LPVOID, wt.DWORD,
                                ctypes.POINTER(wt.DWORD), wt.LPVOID]
k32.CloseHandle.argtypes = [wt.HANDLE]

IOCTL_STORAGE_QUERY_PROPERTY = 0x2D1400
INVALID = wt.HANDLE(-1).value
BUS = {7: "USB", 8: "RAID", 11: "SATA", 17: "NVMe", 10: "SAS", 3: "ATA"}


def _open(n, access):
    h = k32.CreateFileW(r"\\.\PhysicalDrive%d" % n, access, 3, None, 3, 0, None)
    return None if (not h or h == INVALID) else h


def _str_at(raw, off):
    if not off or off >= len(raw):
        return ""
    end = raw.find(b"\x00", off)
    return raw[off:end if end >= 0 else None].decode("ascii", "ignore").strip()


def describe(n):
    h = _open(n, 0)
    if not h:
        return None
    try:
        q = (ctypes.c_ubyte * 12)()  # PropertyId=0 (device), QueryType=0
        out = (ctypes.c_ubyte * 1024)()
        got = wt.DWORD()
        if not k32.DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY, q, 12, out, 1024, ctypes.byref(got), None):
            return None
        raw = bytes(out)[:got.value]
        u32 = lambda o: int.from_bytes(raw[o:o + 4], "little")
        vendor, product = _str_at(raw, u32(12)), _str_at(raw, u32(16))
        return {"number": n, "model": (vendor + " " + product).strip(), "bus": BUS.get(u32(28), "bus %d" % u32(28))}
    finally:
        k32.CloseHandle(h)


def _nvme_query(h, prop_id, data_type, req_value, length):
    """STORAGE_PROPERTY_QUERY + STORAGE_PROTOCOL_SPECIFIC_DATA for NVMe. Returns raw data or None."""
    size = 8 + 40 + length
    buf = (ctypes.c_ubyte * size)()
    w = (ctypes.c_uint32 * 12).from_buffer(buf)
    w[0], w[1] = prop_id, 0                               # property, PropertyStandardQuery
    w[2], w[3], w[4], w[5] = 3, data_type, req_value, 0   # ProtocolTypeNvme, data type, request, sub-request
    w[6], w[7] = 40, length                               # ProtocolDataOffset, ProtocolDataLength
    got = wt.DWORD()
    if not k32.DeviceIoControl(h, IOCTL_STORAGE_QUERY_PROPERTY, buf, size, buf, size, ctypes.byref(got), None):
        return None
    raw = bytes(buf)
    off = int.from_bytes(raw[8 + 16:8 + 20], "little")
    return raw[8 + off:8 + off + length]


def nvme_health(n):
    """SMART / Health Information log (NVMe log 02h) + Identify Controller. Needs admin."""
    h = _open(n, 0x80000000 | 0x40000000)  # GENERIC_READ | GENERIC_WRITE
    if not h:
        return {"error": "needs admin" if ctypes.get_last_error() == 5 else "cannot open drive"}
    try:
        log = _nvme_query(h, 50, 2, 2, 512)    # device property, log page, SMART/health
        if not log:
            return {"error": "health log query failed (%d)" % ctypes.get_last_error()}
        le = lambda a, b: int.from_bytes(log[a:b], "little")
        unit = 512 * 1000
        k2c = lambda k: k - 273 if k else None
        out = {
            "percent_used": log[5], "spare": log[3], "spare_threshold": log[4], "critical_warning": log[0],
            "temp_c": k2c(le(1, 3)),
            "tb_written": round(le(48, 64) * unit / 1e12, 2), "tb_read": round(le(32, 48) * unit / 1e12, 2),
            "host_writes": le(80, 96), "host_reads": le(64, 80), "busy_minutes": le(96, 112),
            "power_on_hours": le(128, 144), "power_cycles": le(112, 128),
            "unsafe_shutdowns": le(144, 160), "media_errors": le(160, 176), "error_log_entries": le(176, 192),
            "warn_temp_minutes": le(192, 196), "crit_temp_minutes": le(196, 200),
            "sensors_c": [k2c(le(200 + 2 * i, 202 + 2 * i)) for i in range(8) if le(200 + 2 * i, 202 + 2 * i)],
        }
        ident = _nvme_query(h, 49, 1, 1, 4096) or _nvme_query(h, 50, 1, 1, 4096)   # Identify Controller (CNS 1)
        if ident and any(ident[24:64]):
            s = lambda a, b: ident[a:b].decode("ascii", "ignore").replace("\x00", "").strip()
            out.update({"model": s(24, 64), "firmware": s(64, 72), "serial": s(4, 24),
                        "warn_temp_c": k2c(int.from_bytes(ident[266:268], "little")),
                        "crit_temp_c": k2c(int.from_bytes(ident[268:270], "little")),
                        "capacity_gb": round(int.from_bytes(ident[280:296], "little") / 1e9) or None})
        return out
    finally:
        k32.CloseHandle(h)


# ------------------------------------------------------------------ volumes, TRIM, analysis
def volumes():
    """[{letter, disk, total, free}] via GetDiskFreeSpaceEx + IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS."""
    out = []
    kk = ctypes.windll.kernel32
    mask = kk.GetLogicalDrives()
    for i in range(26):
        if not mask & (1 << i):
            continue
        letter = chr(65 + i)
        if kk.GetDriveTypeW("%s:\\" % letter) != 3:   # fixed disks only
            continue
        free, total = ctypes.c_ulonglong(), ctypes.c_ulonglong()
        if not kk.GetDiskFreeSpaceExW("%s:\\" % letter, None, ctypes.byref(total), ctypes.byref(free)):
            continue
        disk = None
        h = k32.CreateFileW("\\\\.\\%s:" % letter, 0, 3, None, 3, 0, None)
        if h and h != INVALID:
            ob = (ctypes.c_ubyte * 64)()
            got = wt.DWORD()
            if k32.DeviceIoControl(h, 0x00560000, None, 0, ob, 64, ctypes.byref(got), None):
                disk = int.from_bytes(bytes(ob)[8:12], "little")
            k32.CloseHandle(h)
        out.append({"letter": letter, "disk": disk, "total": total.value, "free": free.value})
    return out


def system_storage_settings():
    import winreg

    def reg(path, name):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
                return winreg.QueryValueEx(k, name)[0]
        except OSError:
            return None
    v = reg(r"SYSTEM\CurrentControlSet\Control\FileSystem", "DisableDeleteNotification")
    pf = reg(r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management", "PagingFiles") or []
    return {"trim_enabled": None if v is None else (v == 0),
            "hibernate": reg(r"SYSTEM\CurrentControlSet\Control\Power", "HibernateEnabled"),
            "pagefiles": [p for p in pf if p]}


def _space_and_trim_tips(d, vols, settings):
    tips = []
    for v in [v for v in vols if v.get("disk") == d.get("number")]:
        pct_free = 100 * v["free"] / v["total"] if v["total"] else 0
        tips.append({"ok": pct_free >= 15, "title": "Free space on %s:" % v["letter"],
                     "text": "%.0f%% free (%.0f of %.0f GB). %s" % (pct_free, v["free"] / 1e9, v["total"] / 1e9,
                             "Good: keep at least 15-20% free so the SSD can spread wear and stay fast." if pct_free >= 15
                             else "Low: free up space. A nearly full SSD writes more internally and wears faster.")})
    trim = settings.get("trim_enabled")
    tips.append({"ok": trim is not False, "title": "TRIM",
                 "text": "Enabled: Windows tells the SSD which blocks are free." if trim else
                         "Status unknown." if trim is None else
                         "DISABLED: run  fsutil behavior set DisableDeleteNotify 0  as administrator."})
    return tips


def analyse(d, health, vols, settings, write_mbps_avg=None, hours_per_day=8):
    """CrystalDiskInfo-style verdict + life projection + tips; every tip comes from a check that ran."""
    a = {"grade": "Unknown", "reasons": [], "tips": []}
    if not health or health.get("error"):
        if d.get("bus") and d["bus"] != "NVMe":
            a["reasons"].append("Wear and temperature are read from NVMe drives only; this one is connected through %s." % d["bus"])
        else:
            a["reasons"].append("health log unavailable: %s" % ((health or {}).get("error") or "not read yet"))
        a["tips"] = _space_and_trim_tips(d, vols, settings)   # these checks don't need the health log
        return a
    pu, spare, thr = health["percent_used"], health["spare"], health["spare_threshold"]
    life = max(0, 100 - pu)
    a["life_pct"] = life
    poh = health["power_on_hours"] or 0
    bad, caution = [], []
    cw = health["critical_warning"]
    if cw:
        flags = [n for b, n in ((1, "spare below threshold"), (2, "temperature out of range"), (4, "reliability degraded"),
                                (8, "read-only mode"), (16, "backup capacitor failed")) if cw & b]
        bad.append("drive reports critical warning: " + ", ".join(flags))
    if spare < thr:
        bad.append("available spare %d%% is below the drive's threshold %d%%" % (spare, thr))
    if health["media_errors"]:
        caution.append("%d media/data-integrity errors logged" % health["media_errors"])
    if life <= 10:
        caution.append("only %d%% rated life left" % life)
    if health.get("crit_temp_minutes"):
        caution.append("spent %d min above its critical temperature" % health["crit_temp_minutes"])
    a["grade"] = "Bad" if bad else "Caution" if caution else "Good"
    a["reasons"] = bad + caution or ["no warnings in the drive's own health log"]
    # Life projection from the drive's own wear counter (percentage used is whole numbers only).
    if pu > 0 and poh:
        hrs_left = (100 - pu) * poh / pu
        a["projection"] = {"kind": "estimate", "hours_left": round(hrs_left),
                           "years_at": round(hrs_left / (hours_per_day * 365), 1), "hours_per_day": hours_per_day,
                           "text": "%d%% used in %d powered-on hours: about %d more powered-on hours at the same pace"
                                   % (pu, poh, hrs_left)}
    elif poh:
        lb = 99 * poh
        a["projection"] = {"kind": "lower_bound", "hours_left": lb, "years_at": round(lb / (hours_per_day * 365), 1),
                           "hours_per_day": hours_per_day,
                           "text": "less than 1%% used after %d powered-on hours, so at this pace at least %d more"
                                   % (poh, lb)}
    if poh:
        a["gb_per_powered_hour"] = round(health["tb_written"] * 1000 / poh, 1)
    tips = a["tips"]
    t = health.get("temp_c")
    warn_t = health.get("warn_temp_c") or 70
    tips.append({"ok": t is None or t < warn_t - 10, "title": "Temperature",
                 "text": "%s now (the drive warns at %s C). %s" % (("%d C" % t) if t is not None else "--", warn_t,
                         "Fine." if t is None or t < warn_t - 10 else
                         "Running warm: keep vents clear, improve airflow, consider an SSD heatsink if it fits.")})
    if health.get("warn_temp_minutes"):
        tips.append({"ok": False, "title": "Time spent hot",
                     "text": "%d minutes above the warning temperature so far. Heat throttles speed and speeds up wear."
                             % health["warn_temp_minutes"]})
    tips += _space_and_trim_tips(d, vols, settings)
    if health["unsafe_shutdowns"]:
        tips.append({"ok": health["unsafe_shutdowns"] < 50, "title": "Unsafe shutdowns",
                     "text": "%d power losses or forced shutdowns (crashes, holding the power button, battery running flat). "
                             "Each one risks data still in the SSD's cache: shut down normally and fix crashes."
                             % health["unsafe_shutdowns"]})
    if health.get("error_log_entries"):
        tips.append({"ok": True, "title": "Error log entries",
                     "text": "%d entries. These are mostly commands the drive rejected (often harmless queries from "
                             "Windows or tools), not damage. Media errors (%d) are what would show real trouble."
                             % (health["error_log_entries"], health["media_errors"])})
    if pu >= 10:
        tips.append({"ok": pu < 80, "title": "Wear so far",
                     "text": "%d%% of rated life used in %d powered-on hours. Wear only grows with writes: putting "
                             "write-heavy things (downloads, game installs that update often, recording) on the "
                             "less-worn drive spreads it out." % (pu, poh)})
    if a.get("gb_per_powered_hour") is not None:
        g = a["gb_per_powered_hour"]
        tips.append({"ok": g < 20, "title": "Write rate",
                     "text": "%.1f GB written per powered-on hour on average (%.2f TB in total). %s" % (
                         g, health["tb_written"], "Normal for everyday use." if g < 20 else
                         "Heavy: check the biggest writers in the I/O list (downloads, caches, recording).")})
    if write_mbps_avg is not None:
        tips.append({"ok": write_mbps_avg < 10, "title": "Right now",
                     "text": "%.1f MB/s average write over the last minute." % write_mbps_avg})
    if settings.get("hibernate"):
        tips.append({"ok": True, "title": "Hibernation",
                     "text": "On: every hibernate writes up to your RAM size to the SSD. Turn it off with  powercfg /h off  if you never hibernate."})
    return a


def list_disks(max_n=8):
    out = []
    for n in range(max_n):
        d = describe(n)
        if d:
            out.append(d)
    return out
