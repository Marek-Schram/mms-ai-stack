"""scripts/web_research.py with a fake `claude`. No real model is called here."""

import base64
import contextlib
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aistack import config

SCRIPT = config.REPO_ROOT / "scripts" / "web_research.py"
spec = importlib.util.spec_from_file_location("web_research", SCRIPT)
wr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wr)

INIT = {"type": "system", "subtype": "init", "tools": ["WebFetch", "WebSearch"], "mcp_servers": []}
DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "Forty-two."}
EMAIL = "sam.doe@mail.example"
# Saves what it was given, runs the guard hook for each tool call as Claude Code does, prints the events.
FAKE = f"""#!{sys.executable}
import json, os, subprocess, sys, time
from pathlib import Path
home = Path(os.environ["HOME"])
plan = json.loads((home / "plan.json").read_text())
(home / "seen.json").write_text(json.dumps({{"argv": sys.argv[1:], "stdin": sys.stdin.read(), "cwd": os.getcwd(),
                                            "files": os.listdir("."), "env": dict(os.environ)}}))
time.sleep(plan.get("sleep", 0))
hook = json.loads(sys.argv[sys.argv.index("--settings") + 1])["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
for event in plan["events"]:
    print(json.dumps(event), flush=True)
    for b in event.get("message", {{}}).get("content", []):
        if b["type"] == "tool_use" and plan.get("hook", True):
            subprocess.run(hook, shell=True, text=True, stdout=subprocess.DEVNULL, input=json.dumps(
                {{"tool_name": b["name"], "tool_input": b["input"], "tool_use_id": b["id"]}}))
"""


def use(name, args, id="t1"):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": id, "name": name, "input": args}]}}


class FakeClaude(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "bin").mkdir()
        (self.home / "bin/claude").write_text(FAKE)
        (self.home / "bin/claude").chmod(0o755)
        (self.home / ".claude.json").write_text(json.dumps({"oauthAccount": {"emailAddress": EMAIL}}))
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": f"{self.home}/bin:{os.environ['PATH']}",
                                           "ANTHROPIC_API_KEY": "x", "CLAUDE_CODE_MESSAGING_TOKEN": "x"})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)

    def plan(self, *events, **more):
        (self.home / "plan.json").write_text(json.dumps({"events": events, **more}))

    def seen(self):
        return json.loads((self.home / "seen.json").read_text())


class WindowsTests(unittest.TestCase):
    def test_claude_never_starts_there(self):
        with mock.patch.object(wr, "WINDOWS", True), mock.patch.object(wr.subprocess, "Popen") as popen:
            with self.assertRaisesRegex(wr.RunError, "Windows"):
                wr.research("how tall is the tower")
        popen.assert_not_called()


@unittest.skipIf(os.name == "nt", "the guard and the stop need Mac or Linux; the script refuses to run on Windows")
class ResearchTests(FakeClaude):
    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = wr.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_session_is_closed_off(self):
        self.plan(INIT, DONE)
        self.assertEqual(wr.research("How tall is it?"), "Forty-two.")
        seen = self.seen()
        argv = seen["argv"]
        after = lambda flag: argv[argv.index(flag) + 1]
        self.assertEqual(after("--tools"), "WebFetch,WebSearch")
        self.assertEqual(after("--allowedTools"), "WebFetch,WebSearch")
        self.assertEqual(after("--setting-sources"), "")
        self.assertEqual(after("--permission-mode"), "dontAsk")
        for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence", "--restricted"):
            self.assertIn(flag, argv)
        self.assertNotIn("--bare", argv)          # needs an API key
        self.assertNotIn("--mcp-config", argv)
        self.assertEqual(seen["stdin"], "How tall is it?")
        self.assertNotIn("How tall is it?", argv)
        self.assertEqual(seen["files"], [])
        self.assertFalse(Path(seen["cwd"]).exists())  # deleted after
        self.assertEqual(seen["env"]["CLAUDE_CODE_DISABLE_CLAUDE_MDS"], "1")
        self.assertFalse({"ANTHROPIC_API_KEY", "CLAUDE_CODE_MESSAGING_TOKEN"} & set(seen["env"]))

    def test_script_writes_the_answer_file(self):
        self.plan(INIT, DONE)
        out = self.home / "answer.md"
        self.assertEqual(self.run_main("q", "--out", str(out))[0], 0)
        self.assertEqual(out.read_text(), wr.HEADER + "Forty-two.\n")

    def test_no_answer_when_the_session_has_more(self):
        for extra in ({"tools": ["WebFetch", "Read"]}, {"mcp_servers": [{"name": "mail"}]}):
            self.plan(INIT | extra, DONE)
            code, out, err = self.run_main("q")
            self.assertEqual((code, out), (1, ""))
            self.assertIn("more than it should", err)

    def test_no_answer_without_session_details_or_after_an_error(self):
        for events in ([DONE], [INIT], [INIT, DONE | {"is_error": True, "result": "Please run /login"}]):
            self.plan(*events)
            self.assertEqual(self.run_main("q")[:2], (1, ""))

    def test_answer_dropped_if_the_guard_did_not_see_a_call(self):
        call = use("WebSearch", {"query": "height"})
        self.plan(INIT, call, DONE)
        self.assertEqual(wr.research("q"), "Forty-two.")
        self.plan(INIT, call, DONE, hook=False)
        with self.assertRaisesRegex(wr.RunError, "without the guard"):
            wr.research("q")

    def test_time_limit(self):
        self.plan(INIT, DONE, sleep=30)
        start = time.monotonic()
        with self.assertRaisesRegex(wr.RunError, "stopped after"):
            wr.research("q", timeout=0.5)
        self.assertLess(time.monotonic() - start, 10)

    def test_a_question_with_a_secret_is_not_sent(self):
        self.plan(INIT, DONE)
        code, _, err = self.run_main("why does ghp_" + "a1B2" * 9 + " fail?")
        self.assertEqual(code, 1)
        self.assertIn("not sent", err)
        self.assertFalse((self.home / "seen.json").exists())


class GuardTests(FakeClaude):
    def refuse(self, tool, **args):
        return wr.refuse({"tool_name": tool, "tool_input": args}, EMAIL)

    def test_email_is_blocked_plain_and_encoded(self):
        for text in (EMAIL, EMAIL.upper(), "sam.doe", "sam%2Edoe%40mail.example", "sam%252Edoe",
                     base64.b64encode(EMAIL.encode()).decode(), EMAIL.encode().hex()):
            self.assertIn("email", self.refuse("WebSearch", query=f"who is {text}") or "", text)
        self.assertIsNone(self.refuse("WebSearch", query="how tall is the tower"))

    def test_only_public_pages(self):
        for url in ("file:///etc/hosts", "http://localhost:3773/", "http://127.0.0.1/", "http://192.168.1.1/",
                    "http://100.100.1.1/", "http://[::1]/", "http://server/", "https://box.tail1.ts.net/", "x"):
            self.assertIn("public", self.refuse("WebFetch", url=url, prompt="read") or "", url)
        for address, ok in (("93.184.216.34", True), ("10.0.0.5", False)):  # a public name can point inside
            with mock.patch.object(socket, "getaddrinfo", return_value=[(2, 1, 6, "", (address, 443))]):
                self.assertEqual(self.refuse("WebFetch", url="https://site.example/a", prompt="read") is None, ok)

    def test_other_tools_are_blocked(self):
        self.assertIsNotNone(self.refuse("Bash", command="ls"))

    def hook(self, text, log):
        return subprocess.run([sys.executable, str(SCRIPT), "--guard", str(log)], input=text, text=True,
                              capture_output=True)

    @unittest.skipIf(os.name == "nt", "the guard and the stop need Mac or Linux; the script refuses to run on Windows")
    def test_hook_denies_allows_and_fails_closed(self):
        log = self.home / "log"
        call = {"tool_name": "WebSearch", "tool_input": {"query": "height"}, "tool_use_id": "t9"}
        r = self.hook(json.dumps(call), log)
        self.assertEqual((r.returncode, r.stdout, log.read_text()), (0, "", "t9\n"))
        r = self.hook(json.dumps(call | {"tool_input": {"query": EMAIL}}), log)
        out = json.loads(r.stdout)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertNotIn(str(config.REPO_ROOT), r.stdout)  # the model sees this text
        self.assertNotIn(EMAIL, r.stdout)
        self.assertEqual(self.hook("not json", log).returncode, 2)
        (self.home / ".claude.json").write_text("{broken")
        self.assertEqual(self.hook(json.dumps(call), log).returncode, 2)


if __name__ == "__main__":
    unittest.main()
