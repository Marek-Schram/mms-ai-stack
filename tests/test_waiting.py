"""Chats that wait for him on any computer: what counts, how it reaches HQ's computer, and what the phone hears."""

import json
import os
import stat
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from tests import test_hq_board, test_keeper

import board_data
import keeper
import waiting

ENV = "env-1"


def thread(id, request=None, parent=None, **more):
    return {"id": id, "title": f"Chat {id}", "pendingRuntimeRequest": request, "pendingBackgroundTasks": [],
            "lineage": {"parentThreadId": parent, "relationshipToParent": "subagent" if parent else None}} | more


def wait(id, kind="user_input", **more):
    return {"id": id, "kind": kind, "createdAt": "2027-01-02T10:00:00Z"} | more


SHELL = {"threads": [
    thread("busy"), thread("ask", wait("r1")), thread("pass", wait("r2", userOnly=True)), thread("ok", wait("r3", "command")),
    thread("login", pendingBackgroundTasks=[{"taskId": "t", "needsUserAction": True}]),
    thread("renew", wait("r4", "auth_refresh")), thread("gone", wait("r5"), archivedAt="2027-01-02T10:00:00Z"),
    thread("sub ask", wait("r6"), parent="busy"), thread("sub pass", wait("r7", userOnly=True), parent="busy"),
    thread("sub ok", wait("r8", "command"), parent="busy")]}


class FakeT3(BaseHTTPRequestHandler):
    asked = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        if self.path == "/.well-known/t3/environment":
            body = {"environmentId": ENV, "label": "Linux server", "orchestrationProtocolVersion": 7}
        else:
            self.asked.append((self.path.split("?")[0], self.headers["Authorization"], self.headers["x-t3-orchestration-protocol"]))
            body = SHELL
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@unittest.skipIf(os.name == "nt", "uses a stand-in script for t3")
class LookTests(test_keeper.Repos):
    def setUp(self):
        super().setUp()
        FakeT3.asked.clear()
        server = HTTPServer(("127.0.0.1", 0), FakeT3)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.home = self.tmp / "home"
        (self.home / ".t3/userdata").mkdir(parents=True)
        (self.home / ".t3/userdata/server-runtime.json").write_text(json.dumps({"origin": f"http://127.0.0.1:{server.server_port}"}))
        (self.home / "t3").write_text(f"""#!{sys.executable}
import json, pathlib, sys
with open(pathlib.Path(__file__).parent / "calls", "a") as out:
    out.write(" ".join(sys.argv[1:]) + "\\n")
if "issue" in sys.argv:
    print(json.dumps({{"sessionId": "s1", "token": "short-lived"}}))
""")
        (self.home / "t3").chmod(stat.S_IRWXU)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": f"{self.home}{os.pathsep}{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)

    def test_what_waits_for_him_and_what_does_not(self):
        got = {r["title"]: r["needs"] for r in waiting.look()["rows"]}
        self.assertEqual(got, {"Chat ask": "your answer", "Chat pass": "a password or sign-in", "Chat ok": "your approval",
                               "Chat login": "something only you can do", "Chat sub pass": "a password or sign-in", "Chat sub ok": "your approval"})

    def test_each_row_names_the_computer_and_opens_the_chat(self):
        row = next(r for r in waiting.look()["rows"] if r["title"] == "Chat sub ok")
        self.assertEqual((row["computer"], row["link"]), ("Linux server", "https://app.t3.codes/threads/env-1/sub%20ok"))
        self.assertEqual(len({r["key"] for r in waiting.look()["rows"]}), 6)

    def test_it_only_reads_and_gives_its_key_back(self):
        waiting.look()
        self.assertEqual(FakeT3.asked, [("/api/orchestration/shell", "Bearer short-lived", "7")])
        calls = (self.home / "calls").read_text().splitlines()
        self.assertIn("--scope orchestration:read --ttl 2m", calls[0])
        self.assertEqual(calls[0].count("--scope"), 1)
        self.assertEqual(calls[1], "auth session revoke s1")

    def test_a_computer_reports_only_when_something_changed(self):
        with mock.patch.object(keeper, "machine", return_value=("pc", [], self.a)), \
             mock.patch.object(keeper, "publish", wraps=keeper.publish) as push:
            self.assertEqual(waiting.report(1000), "told HQ")
            self.assertEqual(waiting.report(1300), "no change")
            self.assertEqual(push.call_count, 1)
            with mock.patch.dict(SHELL, threads=[]):
                self.assertEqual(waiting.report(1600), "told HQ")
        self.assertEqual(keeper.fetch_statuses(self.b, kind="waiting")["pc"]["rows"], [])
        self.assertEqual(keeper.fetch_statuses(self.b), {})  # it does not touch the keeper's status

    def test_a_failed_push_is_tried_again(self):
        with mock.patch.object(keeper, "machine", return_value=("pc", [], self.a)):
            (self.tmp / "origin").rename(self.tmp / "away")
            with self.assertRaises(keeper.Problem):
                waiting.report(1000)
            (self.tmp / "away").rename(self.tmp / "origin")
            self.assertEqual(waiting.report(1300), "told HQ")

    def test_hq_sees_all_computers_and_drops_a_silent_one(self):
        row = {"key": "k", "computer": "Surface", "needs": "a password or sign-in", "title": "T", "link": "https://app.t3.codes/threads/a/b"}
        keeper.publish(self.a, "surface", {"rows": [row]}, kind="waiting")
        keeper.publish(self.a, "surface", {"at": 5000})
        with mock.patch.object(keeper, "machine", return_value=("mac", ["hq"], self.b)):
            rows, problems = waiting.everywhere(5000)
            self.assertEqual(([r["computer"] for r in rows][-1], len(rows), problems), ("Surface", 7, []))
            self.assertEqual(len(waiting.everywhere(5000 + 4 * 3600)[0]), 6)
            (self.tmp / "origin").rename(self.tmp / "away")
            rows, problems = waiting.everywhere(5000)
            self.assertEqual((len(rows), len(problems)), (7, 1))  # the last known rows, and it says so

    def test_the_keeper_says_when_the_look_stopped(self):
        self.assertIn("never", waiting.stale(1000))
        with mock.patch.object(keeper, "machine", return_value=("pc", [], self.a)):
            waiting.report(1000)
        self.assertEqual(waiting.stale(1000 + 1800), "")
        self.assertIn("2 hours", waiting.stale(1000 + 7200))


class PhoneTests(test_hq_board.BoardCase):
    ROW = {"key": "k", "computer": "Surface", "needs": "a password or sign-in", "title": "Fix Wi-Fi", "link": "https://app.t3.codes/threads/a/b"}

    def chats(self, rows, problems=()):
        board_data._cache.clear()
        return mock.patch.object(board_data.waiting, "everywhere", return_value=(rows, list(problems)))

    def test_the_phone_hears_which_computer_and_where_to_answer(self):
        with self.chats([self.ROW]):
            got = board_data.alerts()
            self.assertEqual(board_data.board()["blocked"], [self.ROW])
        self.assertTrue(got["sure"])
        self.assertEqual(got["turns"][-1], {"key": "chat/k", "title": "Surface needs a password or sign-in", "text": "Fix Wi-Fi", "link": self.ROW["link"]})
        self.assertEqual(got["turns"][0], {"key": "question/run1/answer", "title": "HQ needs your decision",
                                           "text": "The web shop: Use the blue design?", "link": ""})

    def test_only_a_t3_link_goes_to_the_phone(self):
        with self.chats([self.ROW | {"link": "https://evil.example/threads/a"}, self.ROW | {"link": None}, "odd"]):
            self.assertEqual([t["link"] for t in board_data.alerts()["turns"] if t["key"].startswith("chat/")], ["", ""])

    def test_an_outage_is_not_all_clear(self):
        with self.chats([], ["no connection"]):
            self.assertFalse(board_data.alerts()["sure"])
            self.assertIn("no connection", board_data.board()["problems"])


if __name__ == "__main__":
    unittest.main()
