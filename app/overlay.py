"""Compact in-game overlay: always-on-top, click-through, never takes focus.

Works over borderless/windowed games and most "fullscreen" DX11/DX12 games
on Windows 11 (they run through fullscreen optimisations / flip model).
True exclusive-fullscreen games draw over every desktop window, including
this one - switch those to borderless to see the overlay.
"""
import argparse
import ctypes
import json
import os
import sys
import tkinter as tk
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from paths import DATA  # noqa: E402

SESSION = os.path.join(DATA, "session.json")
u32 = ctypes.windll.user32
u32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
u32.GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]
u32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
u32.SetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
u32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             ctypes.c_int, ctypes.c_uint]
u32.GetParent.restype = ctypes.c_void_p
u32.GetParent.argtypes = [ctypes.c_void_p]
GWL_EXSTYLE = -20
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x80000, 0x20, 0x80, 0x08000000, 0x8
HWND_TOPMOST = ctypes.c_void_p(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10

# Game Lock MK III palette: graphite, white readouts, colour only for meaning.
BG, FG, DIM, ACC, WARN, OK = "#0a0a0b", "#ecebe6", "#7c7a74", "#5ee38b", "#ffb224", "#5ee38b"
RED, MAG, HAIR, CYA = "#ff4d4f", "#df6cff", "#2c2c31", "#56cdf0"
FONT_D, FONT_DB = "Bahnschrift SemiCondensed", "Bahnschrift SemiBold Condensed"


class Overlay:
    def __init__(self, port):
        self.port = port
        self.token = None
        self.fail = 0
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.86)
        self.root.configure(bg=BG)
        self.scale = 1.0
        self.c = tk.Canvas(self.root, width=260, height=124, bg=BG, highlightthickness=0, bd=0)
        self.c.pack()
        self.root.update_idletasks()
        self.hwnd = u32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        ex = u32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        u32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE,
                              ex | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
        self.corner = None
        self.tick()

    def _token(self):
        try:
            with open(SESSION, encoding="utf-8") as f:
                return json.load(f)["token"]
        except (OSError, ValueError, KeyError):
            return None

    def fetch(self):
        if not self.token:
            self.token = self._token()
        req = urllib.request.Request("http://127.0.0.1:%d/api/overlay" % self.port, headers={"X-Token": self.token or ""})
        with urllib.request.urlopen(req, timeout=0.8) as r:
            return json.loads(r.read())

    def place(self, corner, scale, mon):
        key = (corner, scale, tuple(mon) if mon else None)
        if key == self.corner:
            return
        self.corner, self.scale = key, scale
        w, h = int(260 * scale), int(124 * scale)
        self.c.config(width=w, height=h)
        if mon:  # the monitor the game is on
            mx, my, sw, sh = mon
        else:
            mx, my, sw, sh = 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        m = 12
        x = mx + (m if "left" in corner else sw - w - m)
        y = my + (m if "top" in corner else sh - h - m)
        self.root.geometry("%dx%d%+d%+d" % (w, h, x, y))

    def draw(self, d):
        s = self.scale
        c = self.c
        c.delete("all")
        f = lambda size, bold=False: (FONT_DB if bold else FONT_D, max(6, int(size * s)))
        fmt = lambda v, n=0: "--" if v is None else ("%.*f" % (n, v))
        W, H = 260 * s, 124 * s
        k = 7 * s   # corner brackets, like the app's panels
        for x0, y0, dx, dy in ((1, 1, 1, 1), (W - 2, H - 2, -1, -1)):
            c.create_line(x0, y0 + dy * k, x0, y0, x0 + dx * k, y0, fill=DIM)
        locked = d.get("locked")
        c.create_text(10 * s, 8 * s, anchor="nw", text="GAME LOCK", fill=DIM, font=f(8, True))
        c.create_text(78 * s, 8 * s, anchor="nw", text="■ LOCKED" if locked else "□ STANDBY",
                      fill=OK if locked else DIM, font=f(8, True))
        if d.get("rec"):
            c.create_text(140 * s, 8 * s, anchor="nw", text="● REC", fill=RED, font=f(8, True))
        c.create_text(250 * s, 8 * s, anchor="ne", text=(d.get("game") or "no game")[:18], fill=DIM, font=f(8))
        fps = d.get("fps")
        c.create_text(9 * s, 21 * s, anchor="nw", text=fmt(fps), font=(FONT_D, max(8, int(26 * s))),
                      fill=RED if fps is not None and fps < 30 else WARN if fps is not None and fps < 60 else FG)
        c.create_text(92 * s, 27 * s, anchor="nw", text="FPS", fill=DIM, font=f(8, True))
        c.create_text(92 * s, 41 * s, anchor="nw", text="1%% %s" % fmt(d.get("low1")), fill=FG, font=f(10, True))
        ft = [x for x in (d.get("ft") or []) if x]
        hz = d.get("hz")
        gx, gy, gw, gh = 148 * s, 24 * s, 102 * s, 38 * s
        c.create_rectangle(gx, gy, gx + gw, gy + gh, outline=HAIR, fill="#070807")
        if len(ft) > 1:
            top = max(max(ft) * 1.1, (1000 / hz * 1.3) if hz else 0, 4)
            if hz and 1000 / hz < top:   # refresh interval = the target line (magenta)
                yr = gy + gh - (1000 / hz) / top * gh
                c.create_line(gx, yr, gx + gw, yr, fill=MAG, dash=(3, 3))
            pts = []
            for i, v in enumerate(ft):
                pts += [gx + i * gw / (len(ft) - 1), gy + gh - min(v, top) / top * gh]
            c.create_line(*pts, fill=ACC, width=max(1, s))
            c.create_text(gx + gw, gy + gh + 2 * s, anchor="ne", text="FRAME  MAX %.1f MS" % max(ft), fill=DIM, font=f(7))
        lim, code = d.get("lim"), d.get("lim_code")
        y2 = 70 * s
        c.create_text(10 * s, y2, anchor="nw", text="LIMIT", fill=DIM, font=f(7, True))
        c.create_text(42 * s, y2 - 1 * s, anchor="nw", text=(lim or "--").upper(), font=f(9, True),
                      fill=FG if code in ("gpu", "cpu") else CYA if code in ("cap", "vsync") else DIM)
        warn = [("THERMAL", RED if "thermal" in (d.get("flags") or []) else None), ("PWR LIMIT", WARN if "pwr" in (d.get("flags") or []) else None),
                ("BATTERY", WARN if "batt" in (d.get("flags") or []) else None)]
        x = 250 * s
        for name, col in reversed(warn):
            if col:
                c.create_text(x, y2, anchor="ne", text=name, fill=col, font=f(7, True))
                x -= (len(name) * 5.2 + 8) * s
        y3 = 88 * s
        c.create_text(10 * s, y3, anchor="nw", fill=FG, font=f(8),
                      text="CPU %s MS   GPU %s MS   LAT %s MS" % (fmt(d.get("cpu_ms"), 1), fmt(d.get("gpu_ms"), 1), fmt(d.get("lat"), 1)))
        temp = d.get("gpu_temp")
        c.create_text(10 * s, y3 + 16 * s, anchor="nw", fill=DIM, font=f(8),
                      text="CPU %s%%   GPU %s%%%s   IN→PHOTON %s MS" % (fmt(d.get("cpu")), fmt(d.get("gpu")),
                                                                     (" %d°C" % temp) if temp else "", fmt(d.get("input"), 1)))
        if d.get("pm") not in ("running",):
            c.create_text(250 * s, y3 + 16 * s, anchor="ne", text="FRAMES: " + str(d.get("pm")).upper(), fill=WARN, font=f(7, True))

    def tick(self):
        try:
            d = self.fetch()
            self.fail = 0
            self.place(d.get("corner", "top-left"), float(d.get("scale", 1.0)), d.get("mon"))
            self.draw(d)
            u32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        except Exception:
            self.fail += 1
            self.token = None
            if self.fail > 40:
                self.root.destroy()
                return
        self.root.after(250, self.tick)


def main():
    try:  # real pixels, so positions match the game's monitor on scaled displays
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8870)
    Overlay(ap.parse_args().port).root.mainloop()


if __name__ == "__main__":
    main()
