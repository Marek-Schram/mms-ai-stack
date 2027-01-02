"""The HQ board: what it shows, and that nobody but its own page can write through it."""

import contextlib
import http.client
import importlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from aistack import config

sys.path.insert(0, str(config.REPO_ROOT / "scripts"))
board_data = importlib.import_module("board_data")
hq_board = importlib.import_module("hq_board")

# A stand-in for the t3 command: it answers from files and writes down what it was told.
FAKE_T3 = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
args = sys.argv[1:]
if args[:2] == ["workflow", "questions"]:
    print((here / "questions.json").read_text())
elif args[:2] == ["thread", "list"]:
    print(json.dumps([{{"threadId": "a", "status": "running"}}, {{"threadId": "b", "status": "completed"}}]))
else:
    if (here / "broken").exists():
        sys.exit("no server")
    with open(here / "calls", "a") as out:
        out.write(json.dumps([args, sys.stdin.read() if "-" in args else ""]) + "\\n")
"""
PROJECTS = {"hqThreadId": "hq:1", "localEnvironmentId": "here", "projects": [
    {"name": "The web shop", "state": "active", "status": "Going well. More text", "places": [{"environmentId": "here", "projectId": "p"}]},
    {"name": "Old idea", "state": "paused", "status": "Empty"}]}
REQUESTS = {"requests": [
    {"id": 1, "project": "web shop", "asked": "Ship it", "now": "Ready", "state": "needs_you", "your_move": "Release it?"},
    {"id": 2, "project": "web shop", "asked": "<b>Logo</b>", "now": "Drawing", "state": "working"},
    {"id": 3, "project": "web shop", "asked": "New colors", "now": "Design ready", "state": "needs_you", "your_move": "OK the design?",
     "question": "run1"}]}
QUESTIONS = [{"runId": "run1", "name": "answer", "request": {
    "title": "The web shop: Use the blue design?", "choices": ["Yes, blue", "No"], "data": {"details": "Recommended: Yes, blue. It reads better."}}}]


@unittest.skipIf(os.name == "nt", "the board runs on the Mac mini")
class BoardCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        (self.tmp / "t3").write_text(FAKE_T3.format(python=sys.executable))
        (self.tmp / "t3").chmod(stat.S_IRWXU)
        self.write("projects.json", PROJECTS)
        self.write("requests.json", REQUESTS)
        self.write("questions.json", QUESTIONS)
        env = mock.patch.dict(os.environ, {"HQ_DIR": tmp.name, "PATH": f"{tmp.name}{os.pathsep}{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        chats = mock.patch.object(board_data.waiting, "everywhere", return_value=([], []))  # see test_waiting.py
        chats.start()
        self.addCleanup(chats.stop)
        board_data._cache.clear()

    def write(self, name, data):
        (self.tmp / name).write_text(json.dumps(data))

    def calls(self):
        path = self.tmp / "calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class DataTests(BoardCase):
    def keys(self):
        board_data._cache.clear()
        return [t["key"] for t in board_data.board()["turns"]]

    def test_each_decision_shows_once_with_its_recommendation(self):
        turns = board_data.board()["turns"]
        self.assertEqual([t["text"] for t in turns], ["Use the blue design?", "Release it?"])  # request 3 is the same question
        self.assertEqual((turns[0]["project"], turns[0]["best"]), ("The web shop", 0))
        self.assertEqual((turns[1]["choices"], turns[1]["best"]), (["Yes", "Not now"], -1))

    def test_only_a_real_recommendation_is_marked(self):
        self.assertEqual(board_data.recommendation(["Yes", "No"], "Not this week"), (-1, "Not this week"))
        self.assertEqual(board_data.recommendation(["Delete (not recommended)", "Keep"], ""), (-1, ""))
        self.assertEqual(board_data.recommended_line("I don't recommend it. Be careful"), "")
        self.assertEqual(board_data.recommended_line("It works. I recommend version 2.1 first. Then wait."), "version 2.1 first")

    def test_short_project_names_join_their_project(self):
        cards = {p["name"]: p for p in board_data.board()["projects"]}
        self.assertEqual(sorted(cards), ["Old idea", "web shop"])
        self.assertEqual(len(cards["web shop"]["requests"]), 3)
        self.assertEqual((cards["web shop"]["running"], cards["Old idea"]["running"]), (1, 0))

    def test_an_answer_to_a_question_goes_to_its_workflow_once(self):
        board_data.answer("question/run1/answer", "Yes, blue", "light blue")
        args = self.calls()[0][0]
        self.assertEqual(args[:6], ["workflow", "signal", "--run", "run1", "--wait", "answer"])
        self.assertEqual(json.loads(args[-1]), {"choice": "Yes, blue", "reason": "light blue"})
        with self.assertRaises(board_data.Refused):
            board_data.answer("question/run1/answer", "No", "")
        self.assertEqual(len(self.calls()), 1)

    def test_an_answered_request_waits_for_hq_and_comes_back_when_ignored(self):
        key = "request/1/Release it?"
        board_data.answer(key, "Yes", "")
        args, said = self.calls()[0]
        self.assertEqual(args, ["thread", "send", "hq:1", "-"])
        self.assertIn("Release it?\nAnswer: Yes", said)
        self.assertNotIn(key, self.keys())
        shop = next(p for p in board_data.board()["projects"] if p["name"] == "web shop")
        self.assertEqual(shop["requests"][0]["now"], "You said: Yes")
        later = time.time() + board_data.SENT_HOURS * 3600 + 60
        self.assertIn(key, [t["key"] for t in board_data.board(later)["turns"]])

    def test_a_failed_send_is_told_and_keeps_the_row(self):
        (self.tmp / "broken").touch()
        with contextlib.redirect_stderr(None), self.assertRaisesRegex(board_data.Refused, "Not sent"):
            board_data.answer("request/1/Release it?", "Yes", "")
        self.assertIn("request/1/Release it?", self.keys())

    def test_wrong_answers_are_refused(self):
        for key, choice, note in (("request/1/Release it?", "Delete all", ""), ("request/1/Release it?", "", " "),
                                  ("request/2/", "Yes", ""), ("question/run1/answer", "", "only a note"),
                                  ("question/other/answer", "No", ""), ("request/1/Release it?", "Yes", "x" * 5000)):
            with self.subTest(key=key, choice=choice), self.assertRaises(board_data.Refused):
                board_data.answer(key, choice, note)
        self.assertEqual(self.calls(), [])

    def test_a_broken_file_keeps_the_last_good_view_and_says_so(self):
        board_data.board()
        for key, (_at, value) in board_data._cache.items():
            board_data._cache[key] = (-1e9, value)
        (self.tmp / "requests.json").write_text("{half")
        seen = board_data.board()
        self.assertEqual((len(seen["turns"]), seen["problems"]), (2, ["Cannot read requests.json"]))


class ServerTests(BoardCase):
    def setUp(self):
        super().setUp()
        self.server = hq_board.Server(0)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.good = {"Host": f"127.0.0.1:{self.port}", "Origin": f"http://127.0.0.1:{self.port}",
                     "X-HQ-Token": self.server.token, "Content-Type": "application/json"}

    def ask(self, method, path, headers, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(conn.close)
        conn.request(method, path, body=body if body is None or isinstance(body, str) else json.dumps(body),
                     headers={k: v for k, v in headers.items() if v is not None})
        reply = conn.getresponse()
        return reply.status, reply.read().decode(), reply.headers

    def test_it_listens_on_this_computer_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_the_page_can_write(self):
        code, _, _ = self.ask("POST", "/api/message", self.good, {"project": "web shop", "text": "$(rm) --help"})
        self.assertEqual(code, 200)
        args, said = self.calls()[0]
        self.assertEqual(args, ["thread", "send", "hq:1", "-"])
        self.assertTrue(said.endswith("about web shop:\n$(rm) --help"))
        self.assertEqual(self.ask("POST", "/api/answer", self.good, {"key": "question/run1/answer", "choice": "No"})[0], 200)

    def test_nobody_else_can_write(self):
        for change in ({"Host": "evil.example"}, {"Host": f"evil.example:{self.port}"}, {"Host": "127.0.0.1"},
                       {"Origin": None}, {"Origin": "null"}, {"Origin": "http://evil.example"},
                       {"Origin": f"https://127.0.0.1:{self.port}"}, {"Origin": "http://127.0.0.1:1"},
                       {"X-HQ-Token": None}, {"X-HQ-Token": ""}, {"X-HQ-Token": "wrong"}, {"X-HQ-Token": "é"},
                       {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}):
            for path, body in (("/api/message", {"text": "hi"}), ("/api/answer", {"key": "question/run1/answer", "choice": "No"})):
                with self.subTest(change=change, path=path):
                    self.assertEqual(self.ask("POST", path, self.good | change, body)[0], 403)
        self.assertEqual(self.calls(), [])

    def test_odd_bodies_are_refused(self):
        for headers, body in ((self.good | {"Content-Type": "text/plain"}, '{"text": "hi"}'), (self.good, "{"), (self.good, "[]"),
                              (self.good, "{}"), (self.good, json.dumps({"text": "x" * 30_000})),
                              (self.good | {"Content-Length": "-1"}, "{}")):
            with self.subTest(body=body[:20]):
                self.assertEqual(self.ask("POST", "/api/message", headers, body)[0], 400)
        self.assertEqual(self.ask("POST", "/api/message", self.good, {"text": " "})[0], 409)
        self.assertEqual(self.calls(), [])

    def test_private_data_needs_this_host_and_the_token(self):
        host = {"Host": self.good["Host"]}
        self.assertEqual(self.ask("GET", "/api/board", host | {"X-HQ-Token": self.server.token})[0], 200)
        self.assertEqual(self.ask("GET", "/api/board", host)[0], 403)
        for path in ("/", "/api/board", "/health"):
            self.assertEqual(self.ask("GET", path, {"Host": "evil.example", "X-HQ-Token": self.server.token})[0], 403)
        for path in ("/../scripts/hq_board.py", "/projects.json", "/board.css/../../AGENTS.md"):
            self.assertEqual(self.ask("GET", path, host)[0], 404)

    def test_the_page_runs_only_its_own_script(self):
        _, page, headers = self.ask("GET", "/", {"Host": self.good["Host"]})
        self.assertIn(self.server.token, page)
        self.assertNotIn("unsafe", headers["Content-Security-Policy"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertNotRegex(page, r"<script(?! src)|\son\w+=|style=")
        script = re.sub(r"//.*", "", (hq_board.PAGE / "board.js").read_text())
        self.assertNotRegex(script, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b")


class EnsureTests(BoardCase):
    def test_it_starts_once_and_replaces_an_old_version(self):
        with hq_board.Server(0) as free:
            port = free.server_address[1]
        tool = str(Path(hq_board.__file__))
        env = os.environ | {"HQ_BOARD_PORT": str(port)}
        old = subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import hq_board; "
                                "hq_board.version = lambda: 'old'; hq_board.main(['serve'])", str(Path(tool).parent)],
                               env=env, stdout=subprocess.DEVNULL)
        self.addCleanup(old.wait)
        self.addCleanup(old.kill)
        self.assertTrue(hq_board.wait_for(port, bool))

        def ensure():
            return json.loads(subprocess.run([sys.executable, tool, "ensure"], env=env, capture_output=True, text=True, check=True).stdout)
        self.assertEqual(ensure()["board"], "started")
        pid = hq_board.health(port)["pid"]
        self.addCleanup(os.kill, pid, 15)
        self.assertEqual(old.wait(5), -15)
        self.assertEqual(ensure()["board"], "running")
        self.assertEqual(hq_board.health(port)["pid"], pid)


if __name__ == "__main__":
    unittest.main()
