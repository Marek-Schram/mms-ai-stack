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

    def test_it_wakes_a_server_that_is_off_even_before_the_internet_is_back(self):
        (Path(os.environ["HQ_DIR"]) / "servers.json").write_text(json.dumps({"home server": {"ip": "192.0.2.1", "mac": "aa:bb:cc:dd:ee:ff"}}))
        with mock.patch.object(watch, "wake") as wake:
            self.ssh = True
            self.check()
            wake.assert_not_called()
            self.ssh = self.net = False
            self.check()
            wake.assert_called_once_with("aa:bb:cc:dd:ee:ff")

    def test_the_wake_signal(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind(("127.0.0.1", 0))
            s.settimeout(3)
            watch.wake("aa:bb:cc:dd:ee:ff", s.getsockname())
            self.assertEqual(s.recv(200), b"\xff" * 6 + bytes.fromhex("aabbccddeeff") * 16)

    def report(self, **over):
        data = {"at": 1e9, "failed": [], "parts": {}} | over
        return mock.patch.object(watch.subprocess, "run", return_value=mock.Mock(stdout=json.dumps(data)))

    def test_it_passes_on_what_the_server_says_about_itself(self):
        (Path(os.environ["HQ_DIR"]) / "servers.json").write_text(json.dumps({"home server": {"ip": "192.0.2.1", "report": ["x"]}}))
        self.dns = True
        with self.report():
            self.assertEqual(watch.check(1e9), {"alerts": []})
        for over, text in (({"failed": ["cable"], "parts": {"cable": {"fails": 3}}}, "this part fails: cable"),
                           ({"at": 1e9 - 3600}, "stopped checking itself"), ({"at": None}, "does not send its report")):
            with self.report(**over):
                watch.check(1e9)
                self.assertIn(text, watch.check(1e9)["alerts"][0])
            with self.report():
                watch.check(1e9)
        with self.report(failed=["cable"], parts={"cable": {"fails": 1}}):  # a blip is not news
            self.assertEqual([watch.check(1e9), watch.check(1e9)], [{"alerts": []}] * 2)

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
