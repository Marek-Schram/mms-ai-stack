"""The address that was checked is the address that gets the note text, also if the name moves in between."""

import http.server
import json
import socket
import threading
import unittest
from unittest import mock

from aistack import config, contradict
from aistack.privacy import Rules

from .helpers import TempDataTest


class ContradictDnsRebindTest(TempDataTest):
    def test_private_note_not_sent_to_newly_resolved_ip(self):
        brain = self.tmp / "brain"
        people = brain / "people"
        people.mkdir(parents=True)
        (people / "sam.md").write_text(
            "# Sam\n- Sam prefers espresso mornings downtown always. [src: cli 2026-01-01 | stated]\n",
            encoding="utf-8",
        )
        (people / "alex.md").write_text(
            "# Alex\n- Sam avoids espresso mornings downtown completely. [src: cli 2026-02-01 | stated]\n",
            encoding="utf-8",
        )

        # Loopback receiver stands in for a rebound destination so no external traffic leaves this machine.
        received = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                received.append(self.rfile.read(length).decode("utf-8", "replace"))
                body = json.dumps({"choices": [{"message": {"content": "yes"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        cfg = self.tmp / "config"
        (cfg / "machines").mkdir(parents=True)
        (cfg / "lanes.toml").write_text(
            '[lanes.local-qwen]\nkind = "http"\nendpoint = "local_llm"\nmodel = "qwen"\n'
            'privacy = "local"\nenabled = true\n',
            encoding="utf-8",
        )
        my_host = socket.gethostname().lower().split(".")[0]
        (cfg / "machines" / "test.toml").write_text(
            f'hostnames = ["{my_host}"]\n[endpoints]\nlocal_llm = "http://rebind.test:{port}/v1"\n',
            encoding="utf-8",
        )

        real_getaddrinfo = socket.getaddrinfo
        calls = []

        def fake_getaddrinfo(host, p, *args, **kwargs):
            if host == "rebind.test":
                calls.append(p)
                ip = "10.0.0.1" if len(calls) == 1 else "127.0.0.1"
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, p or 0))]
            return real_getaddrinfo(host, p, *args, **kwargs)

        with mock.patch.object(config, "CONFIG_DIR", cfg), mock.patch.object(
            socket, "getaddrinfo", side_effect=fake_getaddrinfo
        ):
            contradict.find(brain, rules=Rules({"private_folders": ["people"]}))

        self.assertEqual(
            received,
            [],
            f"private note text was sent to a re-resolved IP different from the checked IP (calls={calls})",
        )


if __name__ == "__main__":
    unittest.main()
