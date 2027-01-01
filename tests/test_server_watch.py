"""The home server check: one alert per outage, and none when this computer is the one offline."""

import importlib.util
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from aistack import config

spec = importlib.util.spec_from_file_location("server_watch", config.REPO_ROOT / "scripts" / "server_watch.py")
watch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(watch)


class ServerWatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        (Path(tmp.name) / "servers.json").write_text(json.dumps({"home server": "192.0.2.1"}))
        self.dns, self.ssh, self.net = False, False, True
        for p in (mock.patch.dict(os.environ, {"HQ_DIR": tmp.name}),
                  mock.patch.object(watch, "dns_answers", side_effect=lambda _ip: self.dns),
                  mock.patch.object(watch, "reachable", side_effect=lambda _ip, _port: self.ssh),
                  mock.patch.object(watch, "online", side_effect=lambda: self.net)):
            p.start()
            self.addCleanup(p.stop)

    def check(self):
        out = watch.check()["alerts"]
        if out:
            watch.ack()
        return out

    def test_one_alert_per_outage(self):
        self.assertEqual(self.check(), [])  # one missed answer is not an outage
        self.assertIn("is off or not reachable", self.check()[0])
        self.assertEqual(self.check(), [])
        self.dns = True
        self.assertEqual(self.check(), [])
        self.dns = False
        self.assertEqual([len(self.check()), len(self.check())], [0, 1])

    def test_an_alert_that_was_not_delivered_comes_again(self):
        self.check()
        self.assertEqual([len(watch.check()["alerts"]), len(watch.check()["alerts"])], [1, 1])

    def test_it_says_when_only_dns_is_broken(self):
        self.ssh = True
        self.check()
        self.assertIn("is on, but its DNS", self.check()[0])

    def test_no_internet_here_is_not_the_servers_fault(self):
        self.net = False
        self.assertEqual([self.check(), self.check(), self.check()], [[], [], []])


class DnsTests(unittest.TestCase):
    def serve(self, code):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", 0))
        s.settimeout(5)
        self.addCleanup(s.close)

        def answer():
            for _ in range(2):
                try:
                    q, who = s.recvfrom(512)
                    s.sendto(q[:2] + bytes([0x81, 0x80 | code]) + q[4:], who)
                except OSError:
                    return
        threading.Thread(target=answer, daemon=True).start()
        return s.getsockname()[1]

    def test_a_real_answer_counts_and_an_error_or_silence_does_not(self):
        self.assertTrue(watch.dns_answers("127.0.0.1", port=self.serve(0), wait=1))
        self.assertFalse(watch.dns_answers("127.0.0.1", port=self.serve(2), wait=1))  # SERVFAIL
        quiet = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        quiet.bind(("127.0.0.1", 0))
        self.addCleanup(quiet.close)
        self.assertFalse(watch.dns_answers("127.0.0.1", port=quiet.getsockname()[1], wait=0.1))


if __name__ == "__main__":
    unittest.main()
