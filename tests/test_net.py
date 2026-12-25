"""Network page: ping numbers, the likely cause of a lag spike, reading the adapter. Nothing here sends a ping."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app"))

import netmon  # noqa: E402

GW = "10.0.0.1"


class FakePinger:
    ok = True

    def ping(self, addr, timeout_ms=900):
        return 2 if addr == GW else 18


class Numbers(unittest.TestCase):
    def test_ping_stats(self):
        s = netmon.ping_stats([10, 12, None, 14])
        self.assertEqual((s["n"], s["now"], s["avg"], s["loss"]), (4, 14, 12, 25))
        self.assertIsNone(netmon.ping_stats([])["avg"])

    def test_all_lost(self):
        s = netmon.ping_stats([None, None])
        self.assertIsNone(s["now"])
        self.assertEqual(s["loss"], 100)


class Blame(unittest.TestCase):
    def test_slow_link_to_the_router_comes_first(self):
        self.assertEqual(netmon.blame(60, True, 0, 50), "router")
        self.assertEqual(netmon.blame(None, True, 0, 0), "router")      # router usually answers, now it does not

    def test_own_traffic(self):
        self.assertEqual(netmon.blame(2, True, 0, 50), "upload")
        self.assertEqual(netmon.blame(2, True, 200, 0), "download")

    def test_nothing_here(self):
        self.assertEqual(netmon.blame(2, True, 0.1, 0.1), "outside")

    def test_silent_router_is_not_blamed(self):
        self.assertEqual(netmon.blame(None, False, 0, 0), "unknown")
        self.assertEqual(netmon.blame(None, False, 0, 50), "upload")


class Monitor(unittest.TestCase):
    def make(self, traffic=(0.0, 0.0)):
        return netmon.NetMon(lambda: traffic, FakePinger(), lambda: GW)

    def test_spike_is_logged_with_a_cause(self):
        n = self.make((1.0, 40.0))
        n.add_ping(18, 2)
        n.add_ping(140, 2)
        s = n.snapshot()
        self.assertEqual(len(s["spikes"]), 1)
        self.assertEqual((s["spikes"][0]["ms"], s["spikes"][0]["why"], s["spikes"][0]["up"]), (140, "upload", 40.0))
        self.assertEqual(s["hist"], [18, 140])

    def test_router_that_never_answers(self):
        n = self.make()
        for _ in range(5):
            n.add_ping(20, None)
        s = n.snapshot()
        self.assertFalse(s["router_answers"])
        self.assertIsNone(s["router_ping"]["avg"])


class Adapter(unittest.TestCase):
    OUT = "NIC|Ethernet\r\n*EEE|Energy-Efficient Ethernet|1\r\n*InterruptModeration|Interrupt Moderation|0\r\nnoise\r\n"

    def test_parse(self):
        name, props = netmon.parse_nic(self.OUT)
        self.assertEqual(name, "Ethernet")
        self.assertEqual([p["low_latency"] for p in props], [False, True])

    def test_no_adapter(self):
        self.assertEqual(netmon.parse_nic("NONE"), (None, []))

    def test_only_known_settings_with_plain_numbers_are_written(self):
        ran = []
        old, netmon._powershell = netmon._powershell, lambda cmd, timeout=40: (ran.append(cmd), (0, "", ""))[1]
        try:
            self.assertFalse(netmon._nic_write("Ethernet", {"*EEE": "1; Remove-Item x", "Nonsense": 1})["ok"])
            self.assertEqual(ran, [])
            self.assertTrue(netmon._nic_write("Ethernet", {"*EEE": "1"})["ok"])
            self.assertIn("-RegistryValue 1", ran[0])
        finally:
            netmon._powershell = old


if __name__ == "__main__":
    unittest.main()
