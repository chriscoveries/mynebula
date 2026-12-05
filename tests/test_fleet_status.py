"""scripts/fleet_status.py: verdict logic and probe parsing, no ssh."""

import importlib.util
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "fleet_status.py"


def load():
    spec = importlib.util.spec_from_file_location("fleet_status", TOOL)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class FleetStatus(unittest.TestCase):
    def setUp(self):
        self.m = load()

    def test_parse_probe(self):
        d = self.m.parse_probe("KERNEL=6.8\nUPDATES=7\nUNIT_a_b=enabled:active\n")
        self.assertEqual(d["KERNEL"], "6.8")
        self.assertEqual(d["UPDATES"], "7")

    def test_skip_verdict(self):
        v, r = self.m.verdict({"skip": True, "skip_reason": "no route"}, {}, None)
        self.assertEqual(v, "SKIP")
        self.assertEqual(r, "no route")

    def test_unreachable_is_not(self):
        v, r = self.m.verdict({"route": "root@x"}, {}, "ssh timeout")
        self.assertEqual(v, "NOT")
        self.assertIn("unreachable", r)

    def test_ready_with_updates(self):
        v, r = self.m.verdict({"route": "root@x"},
                              {"UPDATES": "5", "SECURITY": "2",
                               "REBOOT_REQUIRED": "1"}, None)
        self.assertEqual(v, "READY")
        self.assertIn("5 updates", r)
        self.assertIn("reboot-required", r)

    def test_press_false_is_not(self):
        v, r = self.m.verdict({"route": "hyper@h", "press": False,
                               "press_reason": "x"},
                              {"UPDATES": "9", "SECURITY": "1"}, None)
        self.assertEqual(v, "NOT")
        self.assertIn("no sudo route", r)
        self.assertIn("9 updates", r)

    def test_hyper_route_flagged_no_sudo(self):
        v, r = self.m.verdict({"route": "hyper@h"}, {"UPDATES": "1"}, None)
        self.assertIn("no passwordless sudo", r)

    def test_uptime_fmt(self):
        self.assertEqual(self.m.fmt_uptime("90000"), "1d1h")
        self.assertEqual(self.m.fmt_uptime("3600"), "1h00m")
        self.assertEqual(self.m.fmt_uptime("bad"), "?")


if __name__ == "__main__":
    unittest.main()
