"""Where things live, both from source and from the PyInstaller build.

RES  = bundled read-only files (web/, tools/)
BASE = writable folder for data/ (next to GameLock.exe when frozen)
"""
import os
import sys

VERSION = "1.0.0"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
FROZEN = bool(getattr(sys, "frozen", False))
ROOT = os.path.dirname(APP_DIR)
RES = getattr(sys, "_MEIPASS", ROOT) if FROZEN else ROOT
BASE = os.path.dirname(sys.executable) if FROZEN else ROOT
DATA = os.environ.get("GAMELOCK_DATA") or os.path.join(BASE, "data")  # tests use their own folder
WEB = os.path.join(RES, "web")
TOOLS = os.path.join(RES, "tools")


def pythonw():
    p = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return p if os.path.exists(p) else sys.executable


def self_cmd(sub):
    """argv that runs one of our sub-programs (server / overlay / watchdog / launch)."""
    if FROZEN:
        return [sys.executable, sub]
    return [pythonw(), os.path.join(APP_DIR, "main.py"), sub]
