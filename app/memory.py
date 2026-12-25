"""RAM details and cleaning.

Modules: SMBIOS type 17 via GetSystemFirmwareTable('RSMB') (no admin).
Cleaning (admin):
  trim       EmptyWorkingSet on background apps - moves their pages to the
             standby list; they come back on demand (soft faults), so the gain
             is temporary. Never applied to the game, its children, system,
             audio, dwm or Game Lock itself.
  purge      empties the standby list (NtSetSystemInformation,
             MemoryPurgeStandbyList) - cached file data is dropped, so it turns
             "standby" into "free". Also temporary; Windows refills the cache.
The modified list is NOT flushed: that would force extra writes to the SSD.
"""
import ctypes
import ctypes.wintypes as wt
import struct
import time

import gamelock
import win

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
advapi = ctypes.WinDLL("advapi32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")
psapi.EmptyWorkingSet.argtypes = [wt.HANDLE]
k32.GetSystemFirmwareTable.restype = wt.UINT
k32.GetSystemFirmwareTable.argtypes = [wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD]
ntdll.NtSetSystemInformation.argtypes = [ctypes.c_int, wt.LPVOID, wt.ULONG]
ntdll.NtSetSystemInformation.restype = ctypes.c_long

PROCESS_SET_QUOTA = 0x0100
MEM_TYPES = {0x1A: "DDR4", 0x1E: "LPDDR4", 0x22: "DDR5", 0x23: "LPDDR5", 0x18: "DDR3", 0x1D: "LPDDR3"}


def modules():
    """Installed memory slots from SMBIOS type 17."""
    sig = struct.unpack(">I", b"RSMB")[0]
    n = k32.GetSystemFirmwareTable(sig, 0, None, 0)
    if not n:
        return []
    buf = ctypes.create_string_buffer(n)
    k32.GetSystemFirmwareTable(sig, 0, buf, n)
    raw = buf.raw
    length = struct.unpack_from("<I", raw, 4)[0]
    data, i, out = raw[8:8 + length], 0, []
    while i + 4 <= len(data):
        typ, ln = data[i], data[i + 1]
        if ln < 4:
            break
        j = i + ln
        while j + 1 < len(data) and not (data[j] == 0 and data[j + 1] == 0):
            j += 1
        strings = data[i + ln:j].split(b"\x00")
        s = lambda idx: strings[idx - 1].decode("ascii", "ignore").strip() if 0 < idx <= len(strings) else ""
        if typ == 17 and ln >= 0x1B:
            f = data[i:i + ln]
            size = struct.unpack_from("<H", f, 0x0C)[0]
            if size == 0x7FFF and ln >= 0x20:
                size = struct.unpack_from("<I", f, 0x1C)[0]
            elif size & 0x8000:
                size = (size & 0x7FFF) // 1024
            speed = struct.unpack_from("<H", f, 0x15)[0]
            conf = struct.unpack_from("<H", f, 0x20)[0] if ln >= 0x22 else None
            out.append({"slot": s(f[0x10]), "bank": s(f[0x11]), "size_mb": size if size not in (0, 0xFFFF) else 0,
                        "type": MEM_TYPES.get(f[0x12], "type %d" % f[0x12]), "speed": speed or None,
                        "configured_speed": conf or None, "maker": s(f[0x17]), "part": s(f[0x1A]).strip()})
        if typ == 127:
            break
        i = j + 2
    return out


def _enable_privilege(name):
    TOKEN_ADJUST_PRIVILEGES, TOKEN_QUERY = 0x20, 0x8

    class LUID(ctypes.Structure):
        _fields_ = [("Low", wt.DWORD), ("High", wt.LONG)]

    class TP(ctypes.Structure):
        _fields_ = [("Count", wt.DWORD), ("Luid", LUID), ("Attr", wt.DWORD)]
    tok = wt.HANDLE()
    advapi.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ctypes.POINTER(wt.HANDLE)]
    if not advapi.OpenProcessToken(k32.GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, ctypes.byref(tok)):
        return False
    luid = LUID()
    if not advapi.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
        return False
    tp = TP(1, luid, 2)  # SE_PRIVILEGE_ENABLED
    advapi.AdjustTokenPrivileges(tok, False, ctypes.byref(tp), 0, None, None)
    ok = ctypes.get_last_error() == 0
    k32.CloseHandle(tok)
    return ok


def _avail():
    return win.memory_status().ullAvailPhys


def _free_bytes():
    """'Free & zero' pages, i.e. memory not even used as cache."""
    import pdh
    q = pdh.Query({"f": r"\Memory\Free & Zero Page List Bytes"})
    return q.value("f", 0)


def trim(protect_pids=(), names_skip=(), only_pids=None):
    """EmptyWorkingSet on every limitable user process. Returns a measured report.
    only_pids: test hook - restrict to these processes."""
    before = win.memory_status()
    done, skipped = [], 0
    for p in win.list_processes():
        pid, name = p["pid"], p["name"]
        if only_pids is not None and pid not in only_pids:
            continue
        if pid in (0, 4) or pid == win.SELF_PID or pid in protect_pids or name.lower() in names_skip:
            continue
        prot, _cat, _n = gamelock.classify(name, win.session_id(pid))
        if prot:
            skipped += 1
            continue
        h = win.open_process(pid, PROCESS_SET_QUOTA | win.PROCESS_QUERY_LIMITED_INFORMATION)
        if not h:
            continue
        try:
            ws0 = win.private_bytes(h)
            if psapi.EmptyWorkingSet(h):
                done.append({"name": name, "pid": pid, "private_mb": round(ws0 / 1048576)})
        finally:
            win.close(h)
    time.sleep(0.8)
    after = win.memory_status()
    return {"ok": True, "action": "trim", "processes": len(done), "skipped_protected": skipped,
            "avail_before": before.ullAvailPhys, "avail_after": after.ullAvailPhys,
            "note": "Background apps' working sets moved to standby. Windows hands the pages back when they "
                    "are touched again, so the effect fades."}


def purge_standby():
    before_free = _free_bytes()
    before = win.memory_status().ullAvailPhys
    if not _enable_privilege("SeProfileSingleProcessPrivilege"):
        return {"ok": False, "error": "needs administrator rights"}
    cmd = ctypes.c_int(4)  # MemoryPurgeStandbyList
    st = ntdll.NtSetSystemInformation(80, ctypes.byref(cmd), ctypes.sizeof(cmd))  # SystemMemoryListInformation
    if st != 0:
        return {"ok": False, "error": "NtSetSystemInformation failed (0x%08X)" % (st & 0xFFFFFFFF)}
    time.sleep(0.5)
    return {"ok": True, "action": "purge", "free_before": before_free, "free_after": _free_bytes(),
            "avail_before": before, "avail_after": win.memory_status().ullAvailPhys,
            "note": "Standby cache emptied into free memory. 'Available' barely changes because standby already "
                    "counted as available; this mainly helps games that stutter when Windows is slow to reuse cache."}


def advice(mem, top, mods):
    """Plain suggestions from the current numbers."""
    tips = []
    if not mem:
        return tips
    load = mem.get("load") or 0
    tips.append({"ok": load < 80, "title": "Usage", "text": "%d%% in use. %s" % (load,
                 "Comfortable." if load < 80 else "High: games may stutter when Windows has to page. Close the biggest apps below before playing.")})
    if mem.get("commit") and mem.get("commit_limit"):
        c = 100 * mem["commit"] / mem["commit_limit"]
        tips.append({"ok": c < 85, "title": "Commit", "text": "%.0f%% of the commit limit used (RAM + page file). %s" % (c,
                     "Fine." if c < 85 else "Near the limit: apps may fail to allocate memory. Keep the page file on automatic.")})
    hf = mem.get("hard_faults_mbps") or 0
    tips.append({"ok": hf < 5, "title": "Paging from disk", "text": "%.1f MB/s read back from the page file / disk. %s" % (hf,
                 "Low." if hf < 5 else "Windows is short of RAM and reading memory back from the SSD: this causes stutter.")})
    if top:
        big = ", ".join("%s %.1f GB" % (t["name"], t["mem"] / 1073741824) for t in top[:3])
        tips.append({"ok": True, "title": "Biggest users", "text": big + ". Closing these frees the most memory - more than any cleaner can."})
    filled = [m for m in mods if m["size_mb"]]
    if mods:
        total_gb = sum(m["size_mb"] for m in filled) / 1024
        speed = filled[0].get("configured_speed") or filled[0].get("speed") if filled else None
        tips.append({"ok": True, "title": "Modules", "text": "%d of %d slots used, %.0f GB %s%s." % (
            len(filled), len(mods), total_gb, filled[0]["type"] if filled else "", (" at %d MT/s" % speed) if speed else "")
            + (" A free slot means you can add a matching stick." if len(filled) < len(mods) else
               " All slots full: upgrading means replacing sticks with a bigger matched pair.") + " "
            "Two matching sticks (dual channel) are faster than one."})
    return tips
