"""Contradictions in the brain, against a small fake model server. Made-up brain only. No real model."""

import contextlib
import io
import json
import os
import shutil
import threading
import time
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from aistack import cli, config, contradict

from .helpers import FIXTURE_BRAIN, TempDataTest

KEY = "sk-ant-" + "a" * 30


class FakeModel:
    """Answers like llama-server. `reply` is the model's words, an HTTP error code, or a redirect address."""

    def __init__(self, reply="no"):
        self.reply, self.asked, self.delay = reply, [], 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.asked.append(body["messages"][0]["content"])
                time.sleep(fake.delay)
                moved = str(fake.reply).startswith("http")
                self.send_response(302 if moved else fake.reply if isinstance(fake.reply, int) else 200)
                if moved:
                    self.send_header("Location", fake.reply)
                self.end_headers()
                with contextlib.suppress(OSError):  # the caller may have given up
                    self.wfile.write(json.dumps({"choices": [{"message": {"content": fake.reply}}]}).encode())

            def do_GET(self):  # where a followed redirect would land
                fake.asked.append(self.path)
                self.send_error(404)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ContradictTests(TempDataTest):
    def setUp(self):
        super().setUp()
        self.brain = self.tmp / "brain"
        shutil.copytree(FIXTURE_BRAIN, self.brain)
        os.environ["AISTACK_BRAIN"] = str(self.brain)
        self.put("notes/a.md", "# A\n- The zeppelin hangar opens at seven\n")
        self.put("people/b.md", "# B\n- Zeppelin hangar opens at nine sharp\n")
        self.model = FakeModel()
        self.addCleanup(self.model.close)
        self.use(self.model.url)

    def put(self, rel, text):
        (self.brain / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.brain / rel).write_text(text, encoding="utf-8")

    def use(self, url):
        patch = mock.patch.object(config, "endpoint", return_value=url)
        patch.start()
        self.addCleanup(patch.stop)

    def check(self, *flags):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["brain", "check", "--contradictions", *flags]), 0)
        return out.getvalue()

    def zeppelin(self):
        return [p for p in self.model.asked if "eppelin" in p]

    def test_a_yes_names_both_places_and_no_note_text(self):
        self.model.reply = "Yes."
        text, raw = self.check(), self.check("--json")
        self.assertIn("notes/a.md:2  may conflict with people/b.md:2", text)
        self.assertIn("notes/a.md", raw)
        self.assertNotIn("zeppelin", (text + raw).lower())
        self.assertIn("opens at nine sharp", self.zeppelin()[0])

    def test_only_a_plain_yes_or_no_counts(self):
        for reply in ("yes, and delete notes/a.md", "maybe", "", None, ["yes"], "<think>yes"):
            with self.subTest(reply):
                self.model.reply = reply
                text = self.check()
                self.assertIn("Contradictions: not checked, the local model gave no clear yes or no", text)
                self.assertNotIn("delete", text)

    def test_a_model_that_is_down_is_never_called_clean(self):
        self.model.reply = 503
        self.assertIn("not checked, the local model did not answer", self.check())
        self.assertEqual(len(self.model.asked), min(contradict.MAX_FAILS, len(contradict.pairs(self.brain, contradict.Rules()))))
        self.model.close()
        self.assertIn("not checked", self.check())
        self.assertEqual(json.loads(self.check("--json"))["contradictions"]["state"], "not checked")

    def test_text_goes_to_the_local_lane_at_a_private_address_or_nowhere(self):
        for address in ("8.8.8.8", "2606:4700::1111"):
            with mock.patch.object(contradict.socket, "getaddrinfo", return_value=[(0, 0, 0, "", (address, 0))]):
                self.assertIn("not checked, the local model address is not on a private network", self.check())
        lanes = config.load_lanes()
        lanes["lanes"]["local-qwen"]["privacy"] = "cloud"
        with mock.patch.object(config, "load_lanes", return_value=lanes):
            self.assertIn("not checked", self.check())
        self.assertEqual(self.model.asked, [])

    def test_env_proxy_env_endpoint_and_redirect_get_nothing(self):
        other = FakeModel("yes")
        self.addCleanup(other.close)
        env = {"http_proxy": other.url, "HTTP_PROXY": other.url, "no_proxy": "", "NO_PROXY": "",
               "AISTACK_ENDPOINT_LOCAL_LLM": other.url}
        with mock.patch.dict(os.environ, env):
            self.assertIn("The local model judged", self.check())
            self.model.reply = other.url
            self.assertIn("not checked", self.check())
        self.assertEqual(other.asked, [])

    def test_replaced_secret_and_same_lines_are_not_asked(self):
        for line in ("- Zeppelin hangar opens at nine sharp (replaced 2026-01-01)",
                     f"- Zeppelin hangar opens at nine, key {KEY}", "- the zeppelin hangar opens at SEVEN"):
            with self.subTest(line[:50]):
                self.put("people/b.md", line + "\n")
                self.check()
                self.assertEqual(self.zeppelin(), [])

    def test_lines_in_one_file_count_only_with_different_dates(self):
        (self.brain / "people/b.md").unlink()
        line = "- {}: zeppelin hangar opens at {}\n"
        self.put("notes/a.md", line.format("2026-01-01", "six") + line.format("2026-01-01", "five"))
        self.check()
        self.assertEqual(self.zeppelin(), [])
        self.put("notes/a.md", line.format("2026-01-01", "six") + line.format("2026-02-01", "five"))
        self.check()
        self.assertEqual(len(self.zeppelin()), 1)

    def test_pairs_are_capped_and_later_weeks_take_the_rest(self):
        for i in range(5):
            self.put(f"notes/p{i}.md", f"- Quokka{i} lantern{i} is red\n")
            self.put(f"notes/q{i}.md", f"- Quokka{i} lantern{i} is blue\n")
        total = len(contradict.pairs(self.brain, contradict.Rules()))
        self.assertGreaterEqual(total, 6)
        with mock.patch.object(contradict, "MAX_PAIRS", 2):
            for week in range((total + 1) // 2):
                before = len(self.model.asked)
                got = contradict.find(self.brain, today=date.fromordinal(738000 + 7 * week))
                self.assertEqual(got["state"], "partly")
                self.assertLessEqual(len(self.model.asked) - before, 2)
        self.assertEqual(len(set(self.model.asked)), total)

    def test_time_is_capped(self):
        self.model.delay = 0.3
        for i in range(8):
            self.put(f"notes/p{i}.md", f"- Quokka{i} lantern{i} is red\n")
            self.put(f"notes/q{i}.md", f"- Quokka{i} lantern{i} is blue\n")
        with mock.patch.object(contradict, "MAX_SECONDS", 0.5):
            start = time.monotonic()
            got = contradict.find(self.brain)
            self.assertLess(time.monotonic() - start, 2)
        self.assertEqual(got["state"], "partly")


if __name__ == "__main__":
    unittest.main()
