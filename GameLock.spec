# PyInstaller recipe: python -m PyInstaller --noconfirm --clean GameLock.spec
import os
import re
import shutil
import sys

from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
                                                 VarStruct, VSVersionInfo)

with open(os.path.join("app", "paths.py"), encoding="utf-8") as f:
    VERSION = re.search(r'VERSION = "([\d.]+)"', f.read()).group(1)
numbers = tuple(int(x) for x in VERSION.split(".")) + (0,)

a = Analysis(
    ["app/main.py"],
    pathex=["app"],
    datas=[("web", "web"), ("tools", "tools")],
    # Not used: the app talks to 127.0.0.1 only, without encryption.
    excludes=["ssl", "_ssl", "_hashlib", "unittest", "pydoc", "doctest", "sqlite3", "lib2to3", "test"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [], exclude_binaries=True, name="GameLock", console=False, upx=False, icon="docs/gamelock.ico",
    version=VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "Game Lock"), StringStruct("ProductName", "Game Lock"),
            StringStruct("FileVersion", VERSION), StringStruct("ProductVersion", VERSION),
            StringStruct("LegalCopyright", "MIT License"), StringStruct("OriginalFilename", "GameLock.exe")])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])])]),
)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="GameLock")

# Texts that belong in the download.
out = os.path.join(DISTPATH, "GameLock")
os.makedirs(os.path.join(out, "licenses"), exist_ok=True)
for name in ("README.md", "LICENSE", "THIRD-PARTY-NOTICES.txt"):
    shutil.copy(name, out)
os.makedirs(os.path.join(out, "docs"), exist_ok=True)
for name in ("overview.png", "frames.png", "session.png"):
    shutil.copy(os.path.join("docs", name), os.path.join(out, "docs"))
for src, name in ((os.path.join(sys.base_prefix, "LICENSE.txt"), "Python.txt"),
                  (os.path.join(sys.base_prefix, "tcl", "tk8.6", "license.terms"), "Tcl-Tk.txt")):
    if os.path.exists(src):
        shutil.copy(src, os.path.join(out, "licenses", name))
