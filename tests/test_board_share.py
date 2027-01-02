"""Talk and draw on Marek's other computers: only his own Tailscale user gets in, and only to that page."""

import http.client
import importlib
import json
import os
import stat
import sys
import threading
from unittest import mock

from tests import test_hq_board, test_talk

board_data, hq_board, talk = test_talk.board_data, test_talk.hq_board, test_talk.talk
board_share = importlib.import_module("board_share")

HOST = "mini.tail1.ts.net"
ME = "me@example.com"
# Stands in for the tailscale command: answers from files and writes down what it was told.
FAKE = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
if sys.argv[1:] == ["status", "--json"]:
    print((here / "status.json").read_text())
elif sys.argv[1:] == ["serve", "status", "--json"]:
    print((here / "serve.json").read_text())
else:
    with open(here / "tailscale-calls", "a") as out:
        out.write(json.dumps(sys.argv[1:]) + "\\n")
"""


class DoorTests(test_talk.ServerTests):
    """Every check of the page holds here too; these add the way in through Tailscale."""

    def setUp(self):
        super().setUp()
        (self.tmp / "board.json").write_text(json.dumps({"host": HOST, "user": ME, "port": 4747}))
        # What `tailscale serve` passes on: it sets these itself and drops the ones a visitor made up.
        self.far = self.good | {"Host": HOST, "Origin": f"https://{HOST}", "Tailscale-User-Login": ME,
                                "X-Forwarded-For": "100.64.0.2", "X-Forwarded-Host": HOST, "X-Forwarded-Proto": "https"}

    def test_his_other_computer_can_record_and_send(self):
        code, page, _ = self.ask("GET", "/talk", self.far | {"Origin": None, "X-HQ-Token": None})
        self.assertEqual(code, 200)
        self.assertIn(self.server.token, page)
        code, text, _ = self.ask("POST", "/api/talk/start", self.far, {})
        self.assertEqual(code, 200)
        name = json.loads(text)["id"]
        raw = {"Content-Type": "application/octet-stream", "X-At": "0"}
        self.assertEqual(self.ask("POST", f"/api/talk/{name}/picture-1.jpg", self.far | raw, test_talk.JPG)[0], 200)
        body = {"project": "", "pictures": [{"n": 1, "at": 1, "note": "", "words": "Hi"}], "ending": {"n": 2, "words": ""}}
        self.assertEqual(self.ask("POST", f"/api/talk/{name}/send", self.far | raw | {"Content-Type": "application/json"}, body)[0], 200)
        self.assertEqual(len(self.calls()), 1)

    def test_everyone_else_is_refused(self):
        changes = {"another user": {"Tailscale-User-Login": "other@example.com"},
                   "a shared or tagged computer": {"Tailscale-User-Login": None},
                   "his name in part": {"Tailscale-User-Login": f"x{ME}"},
                   "the internet": {"Tailscale-Funnel-Request": "?1"},
                   "another user who says he is local": {"Tailscale-User-Login": "other@example.com", "Host": self.good["Host"], "Origin": self.good["Origin"]},
                   "no user, says he is local": {"Tailscale-User-Login": None, "Host": self.good["Host"], "Origin": self.good["Origin"]},
                   "he himself with a local name": {"Host": self.good["Host"], "Origin": self.good["Origin"]},
                   "another name": {"Host": "evil.example"}, "another port": {"Host": f"{HOST}:8443"}}
        for who, change in changes.items():
            for method, path in (("GET", "/talk"), ("GET", "/talk.js"), ("GET", "/api/talk/projects"), ("POST", "/api/talk/start")):
                with self.subTest(who=who, path=path):
                    self.assertEqual(self.ask(method, path, self.far | change, {} if method == "POST" else None)[0], 403)
        self.assertFalse((self.tmp / "recordings").exists())

    def test_token_and_origin_count_from_far_too(self):
        for change in ({"Origin": None}, {"Origin": f"http://{HOST}"}, {"Origin": self.good["Origin"]}, {"Origin": "https://evil.example"},
                       {"X-HQ-Token": None}, {"X-HQ-Token": "wrong"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(change=change):
                self.assertEqual(self.ask("POST", "/api/talk/start", self.far | change, {})[0], 403)

    def test_from_far_only_talk_and_draw_exists(self):
        for path in ("/api/board", "/board.js", "/health"):
            self.assertEqual(self.ask("GET", path, self.far)[0], 404)
        for path, body in (("/api/message", {"text": "hi"}), ("/api/answer", {"key": "x", "choice": "Yes"})):
            self.assertEqual(self.ask("POST", path, self.far, body)[0], 404)
        self.assertIn("Talk and draw</h1>", self.ask("GET", "/", self.far)[1])
        self.assertEqual(self.calls(), [])

    def test_closed_until_it_is_shared(self):
        for content in (None, "{", "[]", "{}", json.dumps({"host": "", "user": ""})):
            path = self.tmp / "board.json"
            path.unlink(missing_ok=True) if content is None else path.write_text(content)
            for change in ({}, {"Host": "", "Tailscale-User-Login": ""}):
                with self.subTest(content=content, change=change):
                    self.assertEqual(self.ask("GET", "/talk", self.far | change)[0], 403)

    def test_project_names_need_the_token(self):
        code, text, _ = self.ask("GET", "/api/talk/projects", self.far)
        self.assertEqual((code, json.loads(text)["projects"]), (200, ["web shop"]))
        self.assertEqual(self.ask("GET", "/api/talk/projects", self.far | {"X-HQ-Token": "wrong"})[0], 403)


class BoardDoorTests(test_hq_board.BoardCase):
    """The whole board from his phone: only after `share all`, and only for him."""

    def setUp(self):
        super().setUp()
        self.server = hq_board.Server(0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.far = {"Host": HOST, "Origin": f"https://{HOST}", "Tailscale-User-Login": ME, "X-Forwarded-For": "100.64.0.2",
                    "X-HQ-Token": self.server.token, "Content-Type": "application/json"}
        self.open({"board": True})

    def open(self, more):
        self.write("board.json", {"host": HOST, "user": ME, "port": 4747} | more)

    def ask(self, method, path, change=None, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(conn.close)
        conn.request(method, path, None if body is None else json.dumps(body),
                     {k: v for k, v in (self.far | (change or {})).items() if v is not None})
        reply = conn.getresponse()
        return reply.status, reply.read().decode()

    def test_he_can_read_answer_and_write(self):
        self.assertIn("<h1>HQ</h1>", self.ask("GET", "/", {"Origin": None, "X-HQ-Token": None})[1])
        self.assertEqual(self.ask("GET", "/board.js")[0], 200)
        code, text = self.ask("GET", "/api/board")
        self.assertEqual((code, len(json.loads(text)["turns"])), (200, 2))
        self.assertEqual(self.ask("POST", "/api/message", body={"text": "hi"})[0], 200)
        self.assertEqual(self.ask("POST", "/api/answer", body={"key": "question/run1/answer", "choice": "No"})[0], 200)
        self.assertEqual(len(self.calls()), 2)

    def test_everyone_else_is_refused(self):
        for change in ({"Tailscale-User-Login": "other@example.com"}, {"Tailscale-User-Login": None}, {"Host": "evil.example"},
                       {"Tailscale-Funnel-Request": "?1"}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"},
                       {"X-HQ-Token": "wrong"}, {"X-HQ-Token": None}):
            with self.subTest(change=change):
                self.assertEqual(self.ask("GET", "/api/board", change)[0], 403)
                self.assertEqual(self.ask("GET", "/api/waiting", change)[0], 403)
                self.assertEqual(self.ask("POST", "/api/message", change, {"text": "hi"})[0], 403)
        self.assertEqual(self.calls(), [])

    def test_only_a_real_yes_opens_it(self):
        for more in ({}, {"board": False}, {"board": "true"}, {"board": 1}):
            self.open(more)
            with self.subTest(more=more):
                self.assertEqual(self.ask("GET", "/api/board")[0], 404)
                self.assertEqual(self.ask("GET", "/api/waiting")[0], 404)
                self.assertEqual(self.ask("POST", "/api/message", body={"text": "hi"})[0], 404)
                self.assertIn("Talk and draw</h1>", self.ask("GET", "/")[1])
        self.assertEqual(self.calls(), [])

    def test_the_phone_gets_only_what_an_alert_needs(self):
        code, text = self.ask("GET", "/api/waiting")
        self.assertEqual((code, json.loads(text)), (200, {"sure": True, "turns": [
            {"key": "question/run1/answer", "project": "The web shop", "text": "Use the blue design?"},
            {"key": "request/1/Release it?", "project": "web shop", "text": "Release it?"}]}))

    def test_the_phone_hears_when_t3_code_does_not_answer(self):
        (self.tmp / "questions.json").unlink()
        self.assertIs(json.loads(self.ask("GET", "/api/waiting")[1])["sure"], False)


class ShareTests(test_talk.TalkCase):
    def setUp(self):
        super().setUp()
        (self.tmp / "tailscale").write_text(FAKE.format(python=sys.executable))
        (self.tmp / "tailscale").chmod(stat.S_IRWXU)
        self.write("status.json", {"BackendState": "Running", "CertDomains": [HOST], "User": {"7": {"LoginName": ME}},
                                   "Self": {"UserID": 7, "DNSName": f"{HOST}."}})
        self.write("serve.json", {})
        env = mock.patch.dict(os.environ, {"HQ_TAILSCALE": str(self.tmp / "tailscale")})
        env.start()
        self.addCleanup(env.stop)

    def write(self, name, data):
        (self.tmp / name).write_text(json.dumps(data))

    def told(self):
        path = self.tmp / "tailscale-calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_it_opens_to_tailscale_only_for_his_user(self):
        self.assertEqual(board_share.share(4747), f"https://{HOST}/talk")
        self.assertEqual(self.told(), [["serve", "--bg", "--https=443", "http://127.0.0.1:4747"]])
        self.assertEqual(json.loads((self.tmp / "board.json").read_text()), {"host": HOST, "user": ME, "port": 4747})
        board_share.unshare()
        self.assertEqual(self.told()[1:], [["serve", "--https=443", "off"]])
        self.assertEqual(board_share.access(), ("", ""))

    def test_the_board_opens_only_when_asked_and_closes_again(self):
        self.assertEqual(board_share.share(4747, board=True), f"https://{HOST}/")
        self.assertTrue(board_share.board_open())
        self.assertEqual(self.told(), [["serve", "--bg", "--https=443", "http://127.0.0.1:4747"]])  # never funnel
        board_share.share(4747)
        self.assertFalse(board_share.board_open())

    def test_it_may_move_its_own_port(self):
        board_share.share(4748)
        self.write("serve.json", {"Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:4748"}}}}})
        board_share.share(4747)
        self.assertEqual(self.told()[-1][-1], "http://127.0.0.1:4747")

    def test_it_never_opens_what_it_should_not(self):
        status = json.loads((self.tmp / "status.json").read_text())
        for serve, state in (({"AllowFunnel": {f"{HOST}:443": True}}, status),
                             ({"Web": {f"{HOST}:443": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:3000"}}}}}, status),
                             ({}, status | {"CertDomains": None}), ({}, status | {"BackendState": "Stopped"})):
            self.write("serve.json", serve)
            self.write("status.json", state)
            with self.subTest(serve=serve), self.assertRaises(SystemExit):
                board_share.share(4747)
        self.assertEqual(self.told(), [])
        self.assertFalse((self.tmp / "board.json").exists())
