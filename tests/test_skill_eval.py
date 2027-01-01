"""scripts/skill_eval.py with a fake `claude`. No real model is called here."""

import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aistack import config

ROOT = config.REPO_ROOT
spec = importlib.util.spec_from_file_location("skill_eval", ROOT / "scripts" / "skill_eval.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)

# Calls the skill named in its HOME/rules.json for a prompt, if that skill is loaded. Then it tries to go on.
FAKE = f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path
home, prompt = Path(os.environ["HOME"]), sys.stdin.read()
rules = json.loads((home / "rules.json").read_text())
skills = [p.parent.name for p in Path(".claude/skills").glob("*/SKILL.md")]
def say(**event): print(json.dumps(event), flush=True)
with open(home / "argv.jsonl", "a") as f: f.write(json.dumps(sys.argv[1:]) + "\\n")
say(type="system", subtype="init", tools=rules.get("tools", ["Skill"]), mcp_servers=[], skills=skills)
want = rules["calls"].get(prompt)
if prompt in rules.get("broken", []):
    say(type="result", is_error=True, result="Please run /login")
elif want in skills:
    say(type="assistant", message={{"content": [{{"type": "text", "text": "ok"}}]}})
    say(type="assistant", message={{"content": [{{"type": "tool_use", "id": "1", "name": "Skill", "input": {{"skill": want}}}}]}})
    time.sleep(0.5)
    (home / "worked").touch()
else:
    say(type="result", is_error=False, result="done")
"""


class CaseFileTests(unittest.TestCase):
    def test_every_case_file_has_a_rule_and_a_real_skill(self):
        names = {ev.installed_name(p.parent.name) for p in (ROOT / "skills").glob("*/SKILL.md")}
        files = sorted(p.stem for p in (ROOT / "tests/evals").glob("*.json"))
        self.assertLessEqual({"hq", "review-gate", "aistack-route-task"}, set(files))
        for name in files:
            cases = ev.load_cases(name)
            self.assertIn(name, names)
            self.assertGreaterEqual(len(cases["should"]), 5)
            self.assertGreaterEqual(len(cases["should_not"]), 2)


@unittest.skipIf(os.name == "nt", "stopping claude needs Mac or Linux; the script refuses to run on Windows")
class EvalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "bin").mkdir()
        (self.home / "bin/claude").write_text(FAKE)
        (self.home / "bin/claude").chmod(0o755)
        env = mock.patch.dict(os.environ, {"HOME": str(self.home), "PATH": f"{self.home}/bin:{os.environ['PATH']}"})
        env.start()
        self.addCleanup(env.stop)
        self.cases = ev.load_cases("hq")

    def run_eval(self, *args, **rules):
        (self.home / "rules.json").write_text(json.dumps(rules))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = ev.main(["--skill", "hq", "--json", *args])
        return code, json.loads(out.getvalue())["skills"][0] if out.getvalue().startswith("{") else out.getvalue()

    def good(self):
        return {p: "hq" for p in self.cases["should"]}

    def test_pass_and_numbers(self):
        code, row = self.run_eval(calls=self.good())
        self.assertEqual((code, row["passed"]), (0, True))
        self.assertEqual((row["should"], row["should_not"], row["control"]), ([10, 10], [0, 6], [0, 5]))
        self.assertFalse((self.home / "worked").exists())  # stopped at the first tool call

    def test_only_the_skill_tool_and_a_hook_that_refuses(self):
        self.run_eval("--runs", "1", calls=self.good())
        for line in (self.home / "argv.jsonl").read_text().splitlines():
            argv = json.loads(line)
            self.assertEqual(argv[argv.index("--tools") + 1], "Skill")
            self.assertEqual(argv[argv.index("--setting-sources") + 1], "project")
            hooks = json.loads(argv[argv.index("--settings") + 1])["hooks"]["PreToolUse"]
            self.assertEqual((hooks[0]["matcher"], hooks[0]["hooks"][0]["command"]), ("*", "exit 2"))

    def test_too_few_triggers_fails_and_names_the_prompts(self):
        calls = self.good()
        missed = self.cases["should"][:2]
        calls.update({missed[0]: "tidy", missed[1]: None})
        code, row = self.run_eval("--runs", "1", calls=calls)
        self.assertEqual((code, row["passed"], row["should"]), (1, False, [3, 5]))
        self.assertEqual([(w["prompt"], w["called"]) for w in row["wrong"]], [(missed[0], "tidy"), (missed[1], None)])

    def test_one_wrong_trigger_fails(self):
        code, row = self.run_eval("--runs", "1", calls=self.good() | {self.cases["should_not"][0]: "hq"})
        self.assertEqual((code, row["should_not"]), (1, [1, 3]))

    def test_a_failed_run_gives_no_verdict(self):
        code, row = self.run_eval("--runs", "1", calls=self.good(), broken=[self.cases["should_not"][0]])
        self.assertEqual((code, row["passed"]), (2, None))
        self.assertIn("login", row["errors"][0])

    def test_refuses_a_session_with_other_tools(self):
        code, row = self.run_eval("--runs", "1", calls=self.good(), tools=["Skill", "Bash"])
        self.assertEqual((code, row["passed"]), (2, None))
        self.assertIn("more than it should", row["errors"][0])

    def test_edited_copy_is_the_one_tested(self):
        copy = self.home / "copy"
        (copy / "route-task").mkdir(parents=True)
        (copy / "route-task/SKILL.md").write_text("---\nname: route-task\ndescription: EDITED\n---\n")
        (copy / "route-task/run.sh").write_text("echo no")
        self.assertEqual(ev.make_project(copy, self.home / "p"), {"aistack-route-task"})
        made = self.home / "p/.claude/skills/aistack-route-task"
        self.assertIn("name: aistack-route-task\ndescription: EDITED", (made / "SKILL.md").read_text())
        self.assertEqual([p.name for p in made.iterdir()], ["SKILL.md"])
        code, text = self.run_eval("--skills-dir", str(copy), calls={})
        self.assertEqual(code, 2)  # hq is not in this copy
        self.assertIn("hq is not in", text)


if __name__ == "__main__":
    unittest.main()
