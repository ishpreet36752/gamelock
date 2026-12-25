"""Build the data-flow graph (CPU, RAM, GPU, VRAM, NVMe, Network).

Each link states exactly what it is:
  measured    PCIe RX/TX (NVML), disk reads/writes (PDH PhysicalDisk),
              network bytes (PDH Network Interface), paging (PDH Memory)
  estimated   VRAM traffic = NVML memory-controller busy % x theoretical peak
  unavailable CPU<->RAM bandwidth: needs uncore/IMC performance counters
              that Windows does not expose without a kernel driver.
"""


def _top(rows, key, n=3, min_v=0.0, fmt=None):
    rs = sorted((r for r in rows if r.get(key, 0) > min_v), key=lambda r: -r[key])[:n]
    return [{"name": r["name"], "pid": r["pid"], "v": round(r[key] / (fmt or 1), 2)} for r in rs]


def build(snap, rows, frames=None):
    links = []
    gpus = snap.get("gpus", [])
    dgpu = next((g for g in gpus if g.get("nv")), None) or next((g for g in gpus if g["kind"] == "discrete"), None)
    dgpu = dgpu or (gpus[0] if gpus else None)
    nv = (dgpu or {}).get("nv") or {}
    from_nv = snap.get("_nv_raw", {})

    # --- disk <-> RAM -----------------------------------------------------
    rd = sum(d["read_mbps"] for d in snap.get("disks", []))
    wr = sum(d["write_mbps"] for d in snap.get("disks", []))
    io_note = "process I/O counters include cached/network I/O, so attribution is an upper bound"
    links.append({"id": "disk_read", "from": "nvme", "to": "ram", "mbps": rd, "st": "measured",
                  "label": "Disk reads (DMA into RAM)", "src": "PDH PhysicalDisk Disk Read Bytes/sec",
                  "op": "file / page reads", "procs": _top(rows, "io_r", fmt=1048576, min_v=10240),
                  "proc_st": "estimated", "proc_note": io_note})
    links.append({"id": "disk_write", "from": "ram", "to": "nvme", "mbps": wr, "st": "measured",
                  "label": "Disk writes", "src": "PDH PhysicalDisk Disk Write Bytes/sec",
                  "op": "file / page writes", "procs": _top(rows, "io_w", fmt=1048576, min_v=10240),
                  "proc_st": "estimated", "proc_note": io_note})

    # --- network <-> RAM --------------------------------------------------
    net = snap.get("net", {})
    links.append({"id": "net_rx", "from": "net", "to": "ram", "mbps": net.get("rx_mbps", 0), "st": "measured",
                  "label": "Network receive", "src": "PDH Network Interface Bytes Received/sec",
                  "op": "packets in", "procs": [], "proc_st": "unavailable",
                  "proc_note": "per-process network bytes need an ETW kernel trace"})
    links.append({"id": "net_tx", "from": "ram", "to": "net", "mbps": net.get("tx_mbps", 0), "st": "measured",
                  "label": "Network send", "src": "PDH Network Interface Bytes Sent/sec",
                  "op": "packets out", "procs": [], "proc_st": "unavailable",
                  "proc_note": "per-process network bytes need an ETW kernel trace"})

    # --- RAM <-> GPU over PCIe -------------------------------------------
    copy_procs = _top(rows, "gpu_copy", min_v=0.2)
    render_procs = _top(rows, "gpu3d", min_v=0.5)
    if copy_procs:
        up_op = "GPU copy (Copy engine) by " + ", ".join(p["name"] for p in copy_procs[:2])
    elif render_procs:
        up_op = "render submission by " + render_procs[0]["name"] + " (no copy-engine activity)"
    else:
        up_op = "idle"
    rx = from_nv.get("pcie_rx_mbps")
    tx = from_nv.get("pcie_tx_mbps")
    pcie_src = "NVML nvmlDeviceGetPcieThroughput (driver-sampled 20 ms window)"
    links.append({"id": "pcie_up", "from": "ram", "to": "gpu", "mbps": rx or 0,
                  "st": "measured" if rx is not None else "unavailable",
                  "label": "PCIe host -> GPU (uploads: textures, buffers, commands)", "src": pcie_src,
                  "op": up_op, "procs": copy_procs or render_procs,
                  "proc_st": "measured" if (copy_procs or render_procs) else "unavailable",
                  "proc_note": "process = GPU engine utilisation (PDH GPU Engine); bytes per process and "
                               "'texture upload' vs 'buffer copy' need a DxgKrnl ETW trace, so they are not split"})
    links.append({"id": "pcie_down", "from": "gpu", "to": "ram", "mbps": tx or 0,
                  "st": "measured" if tx is not None else "unavailable",
                  "label": "PCIe GPU -> host (readbacks, frames to iGPU on hybrid display)", "src": pcie_src,
                  "op": "readback / cross-adapter copy", "procs": copy_procs, "proc_st": "measured" if copy_procs else "unavailable",
                  "proc_note": "same attribution limits as upload"})

    # --- GPU <-> VRAM -----------------------------------------------------
    est = from_nv.get("vram_est_gbps")
    links.append({"id": "vram", "from": "gpu", "to": "vram", "mbps": (est or 0) * 1024, "st": "estimated" if est is not None else "unavailable",
                  "bidir": True, "label": "GPU <-> VRAM traffic",
                  "src": "estimated: NVML memory-controller busy %s%% x peak at current memory clock %s GB/s (max %s GB/s)"
                         % (nv.get("mem_busy", "?"), round(from_nv.get("vram_now_peak_gbps") or 0),
                            round(from_nv.get("peak_vram_gbps") or 0)),
                  "op": "render reads/writes", "procs": _top(rows, "vram", fmt=1048576, min_v=50 * 1048576),
                  "proc_st": "measured", "proc_note": "processes ranked by dedicated VRAM held (PDH GPU Process Memory), not by bandwidth"})

    # --- CPU <-> RAM ------------------------------------------------------
    mem = snap.get("mem", {})
    links.append({"id": "cpu_ram", "from": "cpu", "to": "ram", "mbps": 0, "st": "unavailable", "bidir": True,
                  "label": "CPU <-> RAM bandwidth",
                  "src": "unavailable: needs the memory controller's own counters, which take a kernel driver to read",
                  "op": "", "procs": _top(rows, "cpu", min_v=1.0), "proc_st": "measured",
                  "proc_note": "processes ranked by CPU time, which is not memory bandwidth"})
    links.append({"id": "paging", "from": "nvme", "to": "ram", "mbps": mem.get("hard_faults_mbps", 0), "st": "measured",
                  "label": "Hard page faults (paging in from disk)", "src": "PDH Memory Pages Input/sec x 4 KiB",
                  "op": "page-in", "procs": [], "proc_st": "unavailable", "proc_note": "", "sub": True})

    nodes = {
        "cpu": {"util": snap.get("cpu", {}).get("total")},
        "ram": {"util": mem.get("load")},
        "gpu": {"util": (dgpu or {}).get("util")},
        "vram": {"util": round(100 * (dgpu or {}).get("ded_used", 0) / dgpu["ded_total"], 1) if dgpu and dgpu.get("ded_total") and dgpu.get("ded_used") is not None else None},
        "nvme": {"util": round(max((d["busy"] for d in snap.get("disks", [])), default=0), 1)},
        "net": {"util": None},
    }
    return {"links": links, "nodes": nodes, "gpu_name": (dgpu or {}).get("name")}
