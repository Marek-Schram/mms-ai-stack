"""Talk and draw: what is kept, what HQ is told, and that only its own page can write."""

import http.client
import importlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from aistack import config

sys.path.insert(0, str(config.REPO_ROOT / "scripts"))
board_data = importlib.import_module("board_data")
hq_board = importlib.import_module("hq_board")
talk = importlib.import_module("talk")

FAKE_T3 = """#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
if (here / "broken").exists():
    sys.exit("no server")
with open(here / "calls", "a") as out:
    out.write(json.dumps([sys.argv[1:], sys.stdin.read()]) + "\\n")
"""
# Stands in for the Handy app: same flags, same JSON line on stdout, same exit code for a bad file.
FAKE_HANDY = """#!{python}
import json, pathlib, sys
data = pathlib.Path(sys.argv[sys.argv.index("--transcribe-file") + 1]).read_bytes()
if not data.startswith(b"RIFF"):
    sys.exit(2)
print()
print(json.dumps({{"text": " Make it bigger. "}}))
"""
JPG = b"\xff\xd8\xff picture"


@unittest.skipIf(os.name == "nt", "the board runs on the Mac mini")
class TalkCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name, code in (("t3", FAKE_T3), ("handy", FAKE_HANDY)):
            (self.tmp / name).write_text(code.format(python=sys.executable))
            (self.tmp / name).chmod(stat.S_IRWXU)
        (self.tmp / "projects.json").write_text(json.dumps({"hqThreadId": "hq:1", "projects": [{"name": "web shop"}]}))
        env = mock.patch.dict(os.environ, {"HQ_DIR": tmp.name, "HQ_HANDY": str(self.tmp / "handy"),
                                           "PATH": f"{tmp.name}{os.pathsep}{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        board_data._cache.clear()

    def calls(self):
        path = self.tmp / "calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class KeepTests(TalkCase):
    def setUp(self):
        super().setUp()
        self.id = talk.start()
        self.folder = self.tmp / "recordings" / self.id

    def test_a_recording_is_private_and_lives_under_hq(self):
        self.assertEqual(stat.S_IMODE(self.folder.stat().st_mode), 0o700)
        talk.keep(self.id, "picture-1.jpg", 0, JPG)
        self.assertEqual(stat.S_IMODE((self.folder / "picture-1.jpg").stat().st_mode), 0o600)
        self.assertNotEqual(talk.start(), self.id)

    def test_a_part_that_is_sent_twice_is_kept_once(self):
        talk.keep(self.id, "video.webm", 0, b"one")
        talk.keep(self.id, "video.webm", 3, b"two")
        talk.keep(self.id, "video.webm", 3, b"two")
        self.assertEqual((self.folder / "video.webm").read_bytes(), b"onetwo")
        with self.assertRaises(board_data.Refused):
            talk.keep(self.id, "video.webm", 99, b"a gap")

    def test_only_known_names_in_a_known_recording(self):
        outside = self.tmp / "recordings" / "2027-01-01-000000-dead"
        outside.symlink_to(self.tmp)
        for where, name in ((self.id, "../x"), (self.id, "picture-1.html"), (self.id, "note.md"), (self.id, "picture-1.jpg/.."),
                            (self.id, "picture-1.jpg\n"), ("..", "video.webm"), ("2027-01-01-000000-beef", "video.webm"),
                            (outside.name, "video.webm")):
            with self.subTest(where=where, name=name), self.assertRaises(board_data.Refused):
                talk.keep(where, name, 0, b"x")

    def test_it_stops_before_the_disk_is_full(self):
        with mock.patch.object(talk, "MIN_FREE", 1 << 60), self.assertRaisesRegex(board_data.Refused, "disk"):
            talk.keep(self.id, "video.webm", 0, b"x")

    def test_words_come_from_this_computer(self):
        talk.keep(self.id, "voice-1.wav", 0, b"RIFF....")
        self.assertEqual(talk.words(self.id, 1), "Make it bigger.")

    def test_words_that_fail_keep_the_voice_and_say_why(self):
        talk.keep(self.id, "voice-1.wav", 0, b"broken")
        with self.assertRaisesRegex(board_data.Refused, "voice is saved"):
            talk.words(self.id, 1)
        with mock.patch.dict(os.environ, {"HQ_HANDY": str(self.tmp / "none")}), self.assertRaisesRegex(board_data.Refused, "Handy"):
            talk.words(self.id, 1)
        self.assertTrue((self.folder / "voice-1.wav").exists())


class SendTests(TalkCase):
    def setUp(self):
        super().setUp()
        self.id = talk.start()
        self.folder = self.tmp / "recordings" / self.id
        for n in (1, 2):
            talk.keep(self.id, f"picture-{n}.jpg", 0, JPG)

    def test_hq_gets_the_pictures_with_the_words(self):
        talk.keep(self.id, "voice-3.wav", 0, b"RIFF")
        talk.send(self.id, "web shop", [{"n": 2, "at": 65, "note": "blue", "words": "This title."}], {"n": 3, "words": "That is all."})
        args, said = self.calls()[0]
        self.assertEqual(args, ["thread", "send", "hq:1", "-"])
        self.assertTrue(said.startswith("Marek wrote on the HQ board"))  # the HQ skill knows these words
        for part in ("about web shop", str(self.folder / "picture-2.jpg"), "1:05", "Note: blue", "Said: This title.", "That is all."):
            self.assertIn(part, said)
        self.assertNotIn("picture-1.jpg", said)  # he left it out
        self.assertEqual((self.folder / "sent.md").read_text(), said)
        self.assertTrue((self.folder / "picture-1.jpg").exists())  # but nothing is deleted

    def test_a_voice_without_words_is_named(self):
        talk.keep(self.id, "voice-1.wav", 0, b"broken")
        talk.send(self.id, "", [{"n": 1, "at": 1, "note": "", "words": ""}], {"n": 3, "words": ""})
        self.assertIn(str(self.folder / "voice-1.wav"), self.calls()[0][1])

    def test_a_recording_is_sent_once(self):
        picture = [{"n": 1, "at": 1, "note": "", "words": "Hi"}]
        (self.tmp / "broken").touch()
        with mock.patch("sys.stderr"), self.assertRaisesRegex(board_data.Refused, "Not sent"):
            talk.send(self.id, "", picture, {"n": 3, "words": ""})
        (self.tmp / "broken").unlink()
        talk.send(self.id, "", picture, {"n": 3, "words": ""})
        with self.assertRaisesRegex(board_data.Refused, "already"):
            talk.send(self.id, "", picture, {"n": 3, "words": ""})
        self.assertEqual(len(self.calls()), 1)

    def test_nothing_to_send_or_a_missing_picture_is_refused(self):
        for pictures in ([], [{"n": 9, "at": 1, "note": "", "words": "Hi"}]):
            with self.subTest(pictures=pictures), self.assertRaises(board_data.Refused):
                talk.send(self.id, "", pictures, {"n": 3, "words": " "})
        self.assertEqual(self.calls(), [])


class ServerTests(TalkCase):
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
        conn.request(method, path, body=json.dumps(body) if isinstance(body, dict) else body,
                     headers={k: v for k, v in headers.items() if v is not None})
        reply = conn.getresponse()
        return reply.status, reply.read().decode(), reply.headers

    def post(self, path, body=None, **change):
        code, text, _ = self.ask("POST", path, self.good | change, {} if body is None else body)
        return code, json.loads(text)

    def test_the_whole_way_from_start_to_hq(self):
        name = self.post("/api/talk/start")[1]["id"]
        raw = {"Content-Type": "application/octet-stream", "X-At": "0"}
        for file, body in (("video.webm", b"v" * 100_000), ("picture-1.jpg", JPG), ("voice-1.wav", b"RIFF")):
            self.assertEqual(self.post(f"/api/talk/{name}/{file}", body, **raw)[0], 200)
        self.assertEqual(self.post(f"/api/talk/{name}/words", {"n": 1}), (200, {"ok": True, "words": "Make it bigger."}))
        code, reply = self.post(f"/api/talk/{name}/send", {"project": "", "pictures": [
            {"n": 1, "at": 3, "note": "", "words": "Make it bigger."}], "ending": {"n": 2, "words": ""}})
        self.assertEqual((code, reply["folder"]), (200, str(self.tmp / "recordings" / name)))
        self.assertIn("Make it bigger.", self.calls()[0][1])

    def test_nobody_else_can_write(self):
        name = talk.start()
        for change in ({"Host": "evil.example"}, {"Origin": None}, {"Origin": "http://evil.example"}, {"X-HQ-Token": None},
                       {"X-HQ-Token": "wrong"}, {"Sec-Fetch-Site": "cross-site"}):
            for path in ("start", f"{name}/video.webm", f"{name}/words", f"{name}/send"):
                with self.subTest(change=change, path=path):
                    self.assertEqual(self.ask("POST", f"/api/talk/{path}", self.good | change, {"n": 1})[0], 403)
        self.assertEqual(list((self.tmp / "recordings" / name).iterdir()), [])

    def test_odd_requests_are_refused(self):
        name = talk.start()
        raw = {"Content-Type": "application/octet-stream"}
        for path, body, change in ((f"{name}/video.webm", b"x", raw), (f"{name}/video.webm", b"x", raw | {"X-At": "-1"}),
                                   (f"{name}/words", {}, {}), (f"{name}/words", {"n": "1"}, {}), (f"{name}/send", {"pictures": 3}, {}),
                                   (f"{name}/send", {"project": "", "pictures": [], "ending": {}}, {}),
                                   (f"{name}/video.webm", b"", raw | {"X-At": "0", "Content-Length": str(1 << 40)})):
            with self.subTest(path=path, body=body):
                self.assertEqual(self.post(f"/api/talk/{path}", body, **change)[0], 400)
        self.assertEqual(self.post("/api/talk/../x", {})[0], 404)

    def test_recordings_cannot_be_read_back(self):
        name = talk.start()
        talk.keep(name, "picture-1.jpg", 0, JPG)
        for path in (f"/api/talk/{name}/picture-1.jpg", f"/recordings/{name}/picture-1.jpg"):
            self.assertEqual(self.ask("GET", path, self.good)[0], 404)

    def test_the_page_runs_only_its_own_script(self):
        _, page, headers = self.ask("GET", "/talk", {"Host": self.good["Host"]})
        self.assertIn(self.server.token, page)
        self.assertNotIn("unsafe", headers["Content-Security-Policy"])
        self.assertNotRegex(page, r"<script(?! src)|\son\w+=|style=")
        for file in re.findall(r'(?:src|href)="(/[^"]+\.(?:js|css))"', page):
            self.assertEqual(self.ask("GET", file, {"Host": self.good["Host"]})[0], 200)
        script = re.sub(r"//.*", "", "".join((hq_board.PAGE / f).read_text() for f in ("talk.js", "talk_audio.js")))
        self.assertNotRegex(script, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b")


@unittest.skipUnless(shutil.which("node"), "needs node")
class AudioTests(unittest.TestCase):
    """The arithmetic of the page: where the voice is cut, and the WAV that Handy reads."""

    def run_js(self, code):
        lib = json.dumps(str(hq_board.PAGE / "talk_audio.js"))
        found = subprocess.run(["node", "-e", f"const a = require({lib}); console.log(JSON.stringify({code}))"],
                               capture_output=True, text=True, check=True)
        return json.loads(found.stdout)

    def test_the_cut_moves_to_a_pause_and_loses_nothing(self):
        loud = "const s = new Float32Array(16000 * 6).fill(0.5); s.fill(0, 16000 * 2.5, 16000 * 2.8);"
        cuts = self.run_js(f"(() => {{ {loud} return a.pieces(s, 16000, [2.2, 4.5]); }})()")
        self.assertEqual((cuts[0][0], cuts[-1][1], len(cuts)), (0, 96000, 3))
        self.assertEqual([c[1] for c in cuts[:-1]], [c[0] for c in cuts[1:]])
        self.assertTrue(2.5 * 16000 <= cuts[0][1] <= 2.8 * 16000)

    def test_cuts_never_go_backwards_or_past_the_end(self):
        cuts = self.run_js("a.pieces(new Float32Array(16000), 16000, [0.1, 0.1, 9])")
        flat = [x for c in cuts for x in c]
        self.assertEqual((flat, flat[0], flat[-1]), (sorted(flat), 0, 16000))

    def test_silence_is_not_speech(self):
        self.assertEqual(self.run_js("[a.hasVoice(new Float32Array(16000)), a.hasVoice(new Float32Array(16000).fill(0.2)), "
                                     "a.hasVoice(new Float32Array(100).fill(0.2))]"), [False, True, False])

    def test_python_can_read_the_wav(self):
        import io
        import wave
        data = bytes(self.run_js("Array.from(new Uint8Array(a.wav(new Float32Array([0, 1, -1, 2]), 16000)))"))
        with wave.open(io.BytesIO(data)) as w:
            self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()), (1, 2, 16000, 4))
            self.assertEqual(w.readframes(4), b"\x00\x00\xff\x7f\x00\x80\xff\x7f")


if __name__ == "__main__":
    unittest.main()
