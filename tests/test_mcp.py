"""MCP server tests. These start the real server as a subprocess and speak JSON-RPC
over stdio, the same way Hermes, Claude Code, Codex and Antigravity do."""

import json
import os
import shutil
import subprocess
import sys
import unittest

from aistack.brain import add_note
from aistack.mcp import LEGACY, MODERN, Server

from .helpers import FIXTURE_BRAIN, TempDataTest

META = {"io.modelcontextprotocol/protocolVersion": MODERN,
        "io.modelcontextprotocol/clientInfo": {"name": "test", "version": "0"},
        "io.modelcontextprotocol/clientCapabilities": {}}


class ServerProcess:
    """The real `python -m aistack mcp` process."""

    def __init__(self, env):
        self.p = subprocess.Popen([sys.executable, "-m", "aistack", "mcp", "--src", "test"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, env=env, cwd=os.path.dirname(os.path.dirname(__file__)))
        self.n = 0

    def call(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        return None if notify else json.loads(self.p.stdout.readline())

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=5)
        self.p.stdout.close()
        self.p.stderr.close()


class McpProcessTests(TempDataTest):
    def setUp(self):
        super().setUp()
        self.brain = self.tmp / "brain"
        shutil.copytree(FIXTURE_BRAIN, self.brain)
        env = dict(os.environ, AISTACK_BRAIN=str(self.brain))
        self.srv = ServerProcess(env)

    def tearDown(self):
        self.srv.close()
        super().tearDown()

    def tool(self, name, args, modern=True):
        params = {"name": name, "arguments": args}
        if modern:
            params["_meta"] = META
        r = self.srv.call("tools/call", params)
        self.assertIn("result", r, r)
        return r["result"]

    def test_modern_discover(self):
        r = self.srv.call("server/discover", {"_meta": META})["result"]
        self.assertEqual(r["resultType"], "complete")
        self.assertIn(MODERN, r["supportedVersions"])
        self.assertIn("tools", r["capabilities"])
        self.assertEqual(r["_meta"]["io.modelcontextprotocol/serverInfo"]["name"], "aistack")

    def test_legacy_handshake_then_list(self):
        r = self.srv.call("initialize", {"protocolVersion": LEGACY[0], "capabilities": {},
                                         "clientInfo": {"name": "old", "version": "0"}})["result"]
        self.assertEqual(r["protocolVersion"], LEGACY[0])
        self.srv.call("notifications/initialized", notify=True)
        tools = self.srv.call("tools/list")["result"]["tools"]
        self.assertNotIn("resultType", self.srv.call("tools/list")["result"])  # legacy shape
        self.assertEqual([t["name"] for t in tools], sorted(t["name"] for t in tools))

    def test_unknown_version_is_refused(self):
        meta = dict(META, **{"io.modelcontextprotocol/protocolVersion": "1999-01-01"})
        r = self.srv.call("tools/list", {"_meta": meta})
        self.assertEqual(r["error"]["code"], -32022)

    def test_list_has_five_tools_with_schemas(self):
        r = self.srv.call("tools/list", {"_meta": META})["result"]
        self.assertEqual({t["name"] for t in r["tools"]},
                         {"brain_search", "brain_context", "brain_note", "route_job", "plan_usage"})
        self.assertTrue(all(t["inputSchema"]["type"] == "object" for t in r["tools"]))
        self.assertIn("ttlMs", r)

    def test_search_hides_private_text(self):
        hits = self.tool("brain_search", {"query": "pause card", "limit": 10})["structuredContent"]["hits"]
        by_path = {h["path"]: h for h in hits}
        self.assertIsNone(by_path["projects/secret-plan.md"]["snippet"])
        self.assertIsNone(by_path["inbox/inbox.md"]["snippet"])
        self.assertIsNotNone(by_path["projects/blocker.md"]["snippet"])
        self.assertNotIn("Pricing", json.dumps(hits))

    def test_context_is_cloud_safe(self):
        r = self.tool("brain_context", {"task": "pause card pricing"})
        files = r["structuredContent"]["files"]
        self.assertNotIn("projects/secret-plan.md", files)
        self.assertNotIn("Pricing ideas", r["structuredContent"]["text"])

    def test_route_private_source_waits_for_local(self):
        r = self.tool("route_job", {"job": "summarize", "sources": ["journal/x.md"]})["structuredContent"]
        self.assertEqual(r["lane"], "local-qwen")

    def test_note_writes_tagged_line(self):
        r = self.tool("brain_note", {"text": "Prefers aisle seats", "stated": True})
        self.assertFalse(r["isError"])
        self.assertRegex((self.brain / "inbox/inbox.md").read_text(),
                         r"- Prefers aisle seats \[src: test \d{4}-\d{2}-\d{2} \| stated\]\n")
        again = self.tool("brain_note", {"text": "prefers aisle seats", "stated": False})
        self.assertTrue(again["isError"])

    def test_raw_utf8_from_a_client_is_saved_unbroken(self):
        text = "Likes the caf\u00e9 \u201cU\u0161\u00e1k\u201d \u2192 Brno"
        msg = {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {
            "name": "brain_note", "arguments": {"text": text, "stated": True}, "_meta": META}}
        self.srv.p.stdin.flush()
        self.srv.p.stdin.buffer.write(json.dumps(msg, ensure_ascii=False).encode("utf-8") + b"\n")
        self.srv.p.stdin.buffer.flush()
        self.assertFalse(json.loads(self.srv.p.stdout.readline())["result"]["isError"])
        self.assertIn(text, (self.brain / "inbox/inbox.md").read_text(encoding="utf-8"))

    def test_bad_arguments_and_unknown_tool(self):
        self.assertEqual(self.srv.call("tools/call", {"name": "brain_search", "arguments": {},
                                                      "_meta": META})["error"]["code"], -32602)
        self.assertEqual(self.srv.call("tools/call", {"name": "rm_rf", "arguments": {},
                                                      "_meta": META})["error"]["code"], -32602)

    def test_garbage_line_gets_parse_error_and_server_lives(self):
        self.srv.p.stdin.write("not json\n")
        self.srv.p.stdin.flush()
        self.assertEqual(json.loads(self.srv.p.stdout.readline())["error"]["code"], -32700)
        self.assertIn("result", self.srv.call("server/discover", {"_meta": META}))


class NoteTests(TempDataTest):
    def setUp(self):
        super().setUp()
        self.brain = self.tmp / "brain"
        shutil.copytree(FIXTURE_BRAIN, self.brain)

    def test_refuses_secret_path_escape_and_multiline(self):
        self.assertFalse(add_note(self.brain, "key sk-ant-" + "a" * 30, "cli", True)[0])
        self.assertFalse(add_note(self.brain, "x", "cli", True, rel_path="../outside.md")[0])
        self.assertFalse(add_note(self.brain, "x", "cli", True, rel_path="core/me.txt")[0])
        self.assertFalse(add_note(self.brain, "x", "Bad Src!", True)[0])
        ok, _ = add_note(self.brain, "two\nlines", "cli", True)
        self.assertTrue(ok)  # joined to one line
        self.assertRegex((self.brain / "inbox/inbox.md").read_text(),
                         r"- two lines \[src: cli \d{4}-\d{2}-\d{2} \| stated\]\n")

    def test_matches_existing_tagged_line_as_duplicate(self):
        self.assertFalse(add_note(self.brain, "Short answers first.", "cli", True, rel_path="core/preferences.md")[0])


class ServerUnitTests(TempDataTest):
    def test_notification_gets_no_reply(self):
        self.assertIsNone(Server().handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))


if __name__ == "__main__":
    unittest.main()
