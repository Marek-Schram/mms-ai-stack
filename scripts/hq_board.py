#!/usr/bin/env python3
"""The HQ board: one local page with every project, and buttons that answer HQ. No AI.

  hq_board.py serve    run the page at http://127.0.0.1:4747 until it is stopped
  hq_board.py ensure   start it in the background unless this version already runs
  hq_board.py share    open Talk and draw to Marek's own computers over Tailscale (unshare closes it)
  hq_board.py share all   open the whole board too, for his phone (android/). `share` alone closes the board again

The buttons reach an agent with full access, so: it listens on 127.0.0.1 only, the Host and Origin must be
this page, and every read of data and every write needs the token of this run. The page is in
board/, its data comes from board_data.py. /talk is Talk and draw (talk.py). HQ_BOARD_PORT changes the port.
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import secrets
import signal
import socketserver
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board_data
import board_share
import hq_watch
import talk

PAGE = Path(__file__).resolve().parent.parent / "board"
PAGES = {"/": "index.html", "/talk": "talk.html"}
FILES = {"/board.css": "text/css", "/board.js": "text/javascript", "/talk.css": "text/css", "/talk.js": "text/javascript",
         "/talk_audio.js": "text/javascript"}
FAR = {*PAGES, *FILES, "/api/talk/projects"} - {"/board.js"}  # what his other computers may read
BOARD_READS = ("/api/board", "/api/waiting")
MAX_BODY = 20_000
MAX_WORDS = 1_000_000  # a long talk, as text
MAX_PART = 64_000_000  # one part of a recording
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data: blob:; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def port() -> int:
    return int(os.environ.get("HQ_BOARD_PORT") or 4747)


def version() -> str:
    """Changes with the code, so `ensure` can replace an old server after an update."""
    here = Path(__file__).resolve().parent
    files = [here / n for n in ("hq_board.py", "board_data.py", "hq_watch.py", "talk.py", "board_share.py", "waiting.py", "keeper.py")] + sorted(PAGE.iterdir())
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()[:12]


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, at: int):
        super().__init__(("127.0.0.1", at), Handler)
        self.token = secrets.token_urlsafe(32)
        self.version = version()
        self.hosts = {f"{name}:{self.server_address[1]}" for name in ("127.0.0.1", "localhost")}


    def server_bind(self) -> None:
        """Without the name lookup of HTTPServer, which can hang for a minute when DNS is slow."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version, sys_version, timeout = "hq-board", "", 15

    def log_message(self, *_args) -> None:
        pass  # the log must not fill up with one line per refresh

    def reply(self, code: int, body: bytes | dict, kind: str = "application/json") -> None:
        body = json.dumps(body).encode() if isinstance(body, dict) else body
        self.send_response(code)
        for name, value in (("Content-Type", f"{kind}; charset=utf-8"), ("Content-Length", str(len(body))),
                            ("Cache-Control", "no-store"), ("Content-Security-Policy", CSP), ("X-Frame-Options", "DENY"),
                            ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                            ("Cross-Origin-Resource-Policy", "same-origin"), ("Connection", "close")):
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def refusal(self, write: bool) -> str:
        """Why this request may not go on, or nothing."""
        self.far = board_share.from_far(self.headers)
        if self.far:
            if not board_share.may_enter(self.headers):
                return "not allowed"
            origins = {f"https://{self.headers['Host']}"}
        elif self.headers.get_all("Host") is None or self.headers.get_all("Host")[1:] or self.headers["Host"] not in self.server.hosts:
            return "wrong host"
        else:
            origins = {f"http://{h}" for h in self.server.hosts}
        origin = self.headers.get("Origin")
        if (write or origin is not None) and origin not in origins:
            return "wrong origin"
        if self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
            return "came from another site" if write or self.path not in PAGES else ""
        return ""

    def has_token(self) -> bool:
        return hmac.compare_digest(self.headers.get("X-HQ-Token", "").encode(), self.server.token.encode())

    def do_GET(self) -> None:
        if why := self.refusal(write=False):
            return self.reply(403, {"error": why})
        board = not self.far or board_share.board_open()
        if not board and self.path not in FAR or self.far and self.path == "/health":
            return self.reply(404, {"error": "not found"})  # the board itself stays on the Mac mini until `share all`
        if self.path in PAGES:
            page = (PAGE / (PAGES[self.path] if board else "talk.html")).read_text(encoding="utf-8").replace("{{TOKEN}}", self.server.token)
            return self.reply(200, page.encode(), "text/html")
        if self.path in FILES:
            return self.reply(200, (PAGE / self.path[1:]).read_bytes(), FILES[self.path])
        if self.path == "/health":
            return self.reply(200, {"app": "hq-board", "version": self.server.version, "pid": os.getpid()})
        if self.path not in (*BOARD_READS, "/api/talk/projects"):
            return self.reply(404, {"error": "not found"})
        if not self.has_token():
            return self.reply(403, {"error": "old page"})
        read = {"/api/board": board_data.board, "/api/waiting": board_data.alerts, "/api/talk/projects": talk.projects}
        return self.reply(200, read[self.path]())

    def do_POST(self) -> None:
        why = self.refusal(write=True) or ("" if self.has_token() else "old page")
        if why:
            return self.reply(403, {"error": why})
        size = self.headers.get("Content-Length", "")
        if self.path.startswith("/api/talk/"):
            return self.talk(self.path.split("/")[3:], int(size) if size.isdecimal() else MAX_PART + 1)
        if self.far and not board_share.board_open():
            return self.reply(404, {"error": "not found"})
        if self.headers.get_content_type() != "application/json" or not size.isdecimal() or int(size) > MAX_BODY:
            return self.reply(400, {"error": "Not sent: too long or not JSON."})
        try:
            body = json.loads(self.rfile.read(int(size)))
            if self.path == "/api/answer":
                board_data.answer(body["key"], body["choice"], body.get("note", ""))
            elif self.path == "/api/message":
                board_data.message(body.get("project", ""), body["text"])
            else:
                return self.reply(404, {"error": "not found"})
        except board_data.Refused as exc:
            return self.reply(409, {"error": str(exc)})
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, {"error": "Not sent: the page sent something odd. Reload it."})
        return self.reply(200, {"ok": True})


    def talk(self, path: list[str], size: int) -> None:
        """Talk and draw: start, one raw part of a file, then words and send as JSON."""
        kind = self.headers.get_content_type()
        try:
            if kind == "application/octet-stream" and len(path) == 2 and size <= MAX_PART:
                at, data = self.headers.get("X-At", ""), self.rfile.read(size)
                if not at.isdecimal() or len(data) != size:
                    raise ValueError
                talk.keep(path[0], path[1], int(at), data)
                return self.reply(200, {"ok": True})
            if kind != "application/json" or size > MAX_WORDS:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            if path == ["start"]:
                return self.reply(200, {"ok": True, "id": talk.start()})
            if path[1:] == ["words"]:
                return self.reply(200, {"ok": True, "words": talk.words(path[0], body["n"] + 0)})
            if path[1:] == ["send"]:
                sent = talk.send(path[0], body["project"], body["pictures"], body["ending"])
                return self.reply(200, {"ok": True, "folder": str(sent)})
            return self.reply(404, {"error": "not found"})
        except board_data.Refused as exc:
            return self.reply(409, {"error": str(exc)})
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, {"error": "Not saved: the page sent something odd."})


def health(at: int) -> dict | None:
    """What answers on the port: our board, {} for something else, None for nothing."""
    conn = http.client.HTTPConnection("127.0.0.1", at, timeout=5)
    try:
        conn.request("GET", "/health")
        found = json.loads(conn.getresponse().read(1000))
        return found if isinstance(found, dict) and found.get("app") == "hq-board" else {}
    except ConnectionRefusedError:
        return None
    except (OSError, ValueError, http.client.HTTPException):
        return {}
    finally:
        conn.close()


def wait_for(at: int, good, seconds: float = 10) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if good(health(at)):
            return True
        time.sleep(0.1)
    return False


def ensure() -> str:
    at, mine = port(), version()
    found = health(at)
    if found == {}:
        raise SystemExit(f"hq_board: another program uses port {at}, or the board hangs")
    if found and found["version"] == mine:
        return "running"
    if found:
        os.kill(int(found["pid"]), signal.SIGTERM)
        if not wait_for(at, lambda h: h is None):
            raise SystemExit("hq_board: the old board did not stop")
    log = hq_watch.hq_dir() / "state" / "board.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "w") as out:
        subprocess.Popen([sys.executable, __file__, "serve"], stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                         cwd=Path.home(), start_new_session=True)
    if not wait_for(at, lambda h: bool(h) and h["version"] == mine):
        raise SystemExit(f"hq_board: it did not start. See {log}")
    return "started"


def main(argv: list[str]) -> None:
    if argv == ["serve"]:
        print(f"HQ board: http://127.0.0.1:{port()}", flush=True)
        Server(port()).serve_forever()
    elif argv == ["ensure"]:
        print(json.dumps({"board": ensure(), "url": f"http://127.0.0.1:{port()}"}))
    elif argv == ["share"]:
        print(board_share.share(port()))
    elif argv == ["share", "all"]:
        print(board_share.share(port(), board=True))
    elif argv == ["unshare"]:
        board_share.unshare()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
