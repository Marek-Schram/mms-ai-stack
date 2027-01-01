"""Home server network check: the right repair, only after repeated failures, and never too often."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

from aistack import config

spec = importlib.util.spec_from_file_location("net_health", config.REPO_ROOT / "server" / "net_health.py")
nh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nh)

GOOD = {"cable": True, "gateway": True, "internet": True, "public_dns": True, "own_dns": True, "pihole": True,
        "pihole_forward": True, "pihole_upstream": True, "tailscale": True, "tailnet_dns": True,
        "tailscale_state": "Running"}
OFFLINE = {"internet": False, "public_dns": False, "own_dns": False, "pihole_forward": False, "pihole_upstream": False,
           "tailscale": False}


class NetHealthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = nh.DEFAULTS | {"state_dir": tmp.name, "log": str(Path(tmp.name) / "log")}
        self.fixes, self.now = [], 1e9

    def rounds(self, n, **bad):
        for _ in range(n):
            self.now += 60
            out = nh.run(self.c, self.now, lambda kind, _c: self.fixes.append(kind) or True, lambda _c: GOOD | bad)
        return out

    def test_healthy_does_nothing(self):
        self.assertTrue(self.rounds(5)["ok"])
        self.assertEqual(self.fixes, [])

    def test_provider_outage_restarts_nothing(self):
        out = self.rounds(200, **OFFLINE)
        self.assertEqual(self.fixes, [])
        self.assertIn("internet", out["failed"])

    def test_each_part_gets_its_own_repair_on_the_third_failure(self):
        for bad, kind in (({"pihole": False, "pihole_forward": False}, "pihole"), ({"pihole_forward": False}, "pihole"),
                          ({"tailscale": False}, "tailscale"), ({"tailnet_dns": False}, "tailscale"),
                          ({"own_dns": False}, "resolver"),
                          (OFFLINE | {"gateway": False}, "renew"), (OFFLINE | {"cable": False, "gateway": False}, "bounce")):
            self.setUp()
            self.rounds(2, **bad)
            self.assertEqual(self.fixes, [], bad)
            self.rounds(1, **bad)
            self.assertEqual(self.fixes, [kind], bad)

    def test_a_short_blip_is_not_a_failure(self):
        for _ in range(5):
            self.rounds(2, tailscale=False)
            self.rounds(1)
        self.assertEqual(self.fixes, [])

    def test_repairs_stop_at_three_a_day_with_longer_waits(self):
        when = []
        for _ in range(23 * 60):
            before = len(self.fixes)
            self.rounds(1, pihole=False)
            if len(self.fixes) > before:
                when.append(self.now)
        self.assertEqual([b - a for a, b in zip(when, when[1:])], [300, 600])
        self.rounds(2 * 60, pihole=False)
        self.assertGreater(len(self.fixes), 3)  # a new day gives new tries

    def test_flapping_does_not_reset_the_limit(self):
        for _ in range(50):
            self.rounds(3, pihole=False)
            self.rounds(1)
        self.assertEqual(len(self.fixes), 3)

    def test_tailscale_that_waits_for_a_person_is_left_alone(self):
        for state in ("NeedsLogin", "Stopped"):
            self.rounds(5, tailscale=False, tailscale_state=state)
        self.rounds(5, tailscale=False, own_dns=False, public_dns=False)
        self.assertEqual(self.fixes, [])

    def test_pihole_is_not_blamed_for_its_upstream(self):
        self.rounds(5, pihole_forward=False, pihole_upstream=False)
        self.assertEqual(self.fixes, [])

    def test_wifi_backup_keeps_tailscale_alone_while_the_cable_is_tried(self):
        self.rounds(4, cable=False)
        self.assertEqual(self.fixes, ["bounce"])

    def test_dead_backup_wifi_is_joined_again_before_the_cable_is_tried(self):
        self.rounds(3, cable=False, backup_wifi=False, **OFFLINE)
        self.assertEqual(self.fixes, ["rejoin"])
        self.rounds(1, cable=False, backup_wifi=False, **OFFLINE)
        self.assertEqual(self.fixes, ["rejoin", "bounce"])
        self.rounds(60, backup_wifi=False)
        self.assertGreater(self.fixes.count("rejoin"), 10)

    def test_log_and_status_tell_the_story(self):
        self.rounds(3, tailscale=False)
        self.rounds(1)
        text = Path(self.c["log"]).read_text()
        self.assertIn("tailscale: repair 1 in 24 hours", text)
        self.assertIn("tailscale: works again after 3 minutes", text)
        self.assertIn("THE CHECK ITSELF STOPPED", nh.status(self.c))


if __name__ == "__main__":
    unittest.main()
