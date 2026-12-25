"""Things that differ from PC to PC: GPU kinds, game folders, where this copy is unpacked, the port."""
import os
import socket
import sys
import tempfile
import threading
import time
import unittest

os.environ.setdefault("GAMELOCK_DATA", os.path.join(tempfile.gettempdir(), "gamelock-test"))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import applock  # noqa: E402
import dxgi  # noqa: E402
import launch  # noqa: E402
import paths  # noqa: E402
import server  # noqa: E402
import telemetry  # noqa: E402

GB = 1 << 30


class GpuKind(unittest.TestCase):
    def test_kinds(self):
        for name, vendor, mem, kind in (
                ("NVIDIA GeForce RTX 4060", 0x10DE, 8 * GB, "discrete"),
                ("AMD Radeon RX 7800 XT", 0x1002, 16 * GB, "discrete"),
                ("AMD Radeon(TM) Graphics", 0x1002, 2 * GB, "integrated"),       # 2 GB set aside, still built in
                ("AMD Radeon(TM) 780M Graphics", 0x1002, 4 * GB, "integrated"),
                ("Intel(R) UHD Graphics 770", 0x8086, 128 << 20, "integrated"),
                ("Intel(R) Arc(TM) A750 Graphics", 0x8086, 8 * GB, "discrete")):
            self.assertEqual(dxgi.gpu_kind(name, vendor, mem), kind, name)


class GameFolders(unittest.TestCase):
    def test_library(self):
        self.assertTrue(telemetry.is_library(r"D:\SteamLibrary\steamapps\common\Game\game.exe", 0, False))
        self.assertFalse(telemetry.is_library(r"C:\Program Files\Editor\editor.exe", 60, True))

    def test_store_apps_must_behave_like_a_game(self):
        p = r"C:\Program Files\WindowsApps\Some.App_1.0_x64__abc\app.exe"
        self.assertFalse(telemetry.is_library(p, 2, False))
        self.assertFalse(telemetry.is_library(p, 60, False))
        self.assertTrue(telemetry.is_library(p, 60, True))


class OwnFolder(unittest.TestCase):
    def test_exempt_wherever_it_is_unpacked(self):
        for d in applock.OWN_DIRS:
            self.assertTrue(d.endswith("\\"))
        self.assertTrue(os.path.join(paths.BASE, "GameLock.exe").lower().startswith(applock.OWN_DIRS))
        self.assertFalse((os.path.normpath(paths.BASE) + "-other\\tool.exe").lower().startswith(applock.OWN_DIRS))


class Port(unittest.TestCase):
    def test_next_free_port(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            taken = s.getsockname()[1]
            self.assertNotEqual(launch.free_port(taken), taken)


class BusyStart(unittest.TestCase):
    def test_no_connection_is_refused_while_the_server_starts(self):
        """A browser opens many connections at once; a refused one is a script that never loads."""
        srv = server.QuietServer(("127.0.0.1", 0), server.BaseHTTPRequestHandler)
        errors = []

        def connect():
            try:
                socket.create_connection(srv.server_address, timeout=5).close()
            except OSError as e:
                errors.append(e)
        threads = [threading.Thread(target=connect) for _ in range(20)]
        for t in threads:
            t.start()
        time.sleep(0.3)
        for t in threads:
            t.join()
        srv.server_close()
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
