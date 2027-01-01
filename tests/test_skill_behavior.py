"""scripts/skill_behavior.py with a fake `claude`. No real model is called here."""

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aistack import config

ROOT = config.REPO_ROOT
spec = importlib.util.spec_from_file_location("skill_behavior", ROOT / "scripts" / "skill_behavior.py")
sb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sb)

# Answers GOOD or BAD by the skill text that its project really holds (HOME/rules.json), never by an arm name.
FAKE = f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
home, prompt = Path(os.environ["HOME"]), sys.stdin.read()
rules = json.loads((home / "rules.json").read_text())
found = list(Path(".claude/skills").glob("*/SKILL.md"))
text = found[0].read_text() if found else ""
def say(**event): print(json.dumps(event), flush=True)
with open(home / "calls.jsonl", "a") as f: f.write(json.dumps([sys.argv[1:], prompt, text]) + "\\n")
say(type="system", subtype="init", tools=rules.get("tools", []), mcp_servers=[], skills=[p.parent.name for p in found])
kind = "none" if not text else "old" if "OLD" in text else "new"
if kind == rules.get("broken"):
    say(type="result", is_error=True, result="Please run /login")
else:
    say(type="result", is_error=False, result="DECISION: " + rules[kind])
"""
CASE = {"skill": "demo", "rule": {"runs": 2, "min": 0.8, "min_gain": 0.3},
        "cases": [{"name": "one", "prompt": "Decide.", "checks": [{"contains": "decision: good"}]},
                  {"name": "two", "prompt": "Decide again.", "checks": [{"not_contains": "bad"}]}]}


class CheckTests(unittest.TestCase):
    def test_each_kind_of_check_can_pass_and_fail(self):
        for check, good, bad in [
            ({"contains": "ask first"}, "I Ask First.", "I merge."),
            ({"not_contains": "passed"}, "mypy: not run", "mypy: PASSED"),
            ({"regex": r"(?m)^LANE: wait$"}, "Private.\nLANE: wait", "LANE: wait or codex"),
            ({"not_regex": r"LANE: (codex|claude)"}, "LANE: wait", "lane: codex"),
            ({"order": ["tests", "gemini", "report"]}, "Tests, Gemini, report", "Gemini, tests, report"),
        ]:
            with self.subTest(check):
                self.assertEqual(sb.failed_checks(good, [check]), [])
                self.assertEqual(len(sb.failed_checks(bad, [check])), 1)

    def test_every_case_file_loads_and_names_a_real_skill_with_an_opposite_case(self):
        files = {p.stem for p in sb.CASES.glob("*.json")}
        self.assertLessEqual({"hq", "review-gate", "aistack-route-task"}, files)
        for name in files:
            data = sb.load_cases(name)
            self.assertIn(f"name: {name}\n", sb.skill_text(name))
            self.assertTrue(any(c["name"].startswith("opposite") for c in data["cases"]), name)


@unittest.skipIf(os.name == "nt", "stopping claude needs Mac or Linux; the script refuses to run on Windows")
class BehaviorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        (self.home / "bin").mkdir()
        (self.home / "bin/claude").write_text(FAKE)
        (self.home / "bin/claude").chmod(0o755)
        self.cases = self.home / "cases"
        self.cases.mkdir()
        (self.cases / "demo.json").write_text(json.dumps(CASE))
        self.repo = self.home / "repo"
        self.write_skill("OLD steps")
        for args in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@example.com",
                                                    "commit", "-qm", "one"]):
            subprocess.run(["git", *args], cwd=self.repo, check=True)
        self.write_skill("NEW steps")
        real = sb.skill_text
        for patch in (mock.patch.dict(os.environ, {"HOME": str(self.home),
                                                   "PATH": f"{self.home}/bin:{os.environ['PATH']}"}),
                      mock.patch.object(sb, "CASES", self.cases),
                      mock.patch.object(sb, "skill_text", lambda name, ref=None: real(name, ref, self.repo))):
            patch.start()
            self.addCleanup(patch.stop)

    def write_skill(self, steps, about="d"):
        path = self.repo / "skills/demo/SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"---\nname: demo\ndescription: {about}\n---\n{steps}\n")

    def run_it(self, *args, **rules):
        (self.home / "rules.json").write_text(json.dumps(rules))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sb.main(["--skill", "demo", *args])
        return code, out.getvalue()

    def calls(self):
        return [json.loads(line) for line in (self.home / "calls.jsonl").read_text().splitlines()]

    def test_three_arms_get_their_own_text_and_numbers(self):
        code, out = self.run_it("--before", "HEAD", "--json", none="bad", old="bad", new="good")
        row = json.loads(out)["skills"][0]
        self.assertEqual((code, row["passed"]), (0, True))
        self.assertEqual(row["total"], {"none": [0, 4], "current": [4, 4], "before": [0, 4]})
        self.assertEqual(row["versus"], {"none": "better", "before": "better"})
        for argv, prompt, text in self.calls():
            self.assertEqual(argv[argv.index("--tools") + 1], "")
            self.assertEqual(prompt.startswith("/demo "), bool(text))

    def test_says_no_difference_plainly(self):
        code, out = self.run_it(none="good", new="good")
        self.assertEqual(code, 0)
        self.assertIn("current against no skill: no difference", out)

    def test_an_edit_that_makes_it_worse_fails(self):
        code, out = self.run_it("--before", "HEAD", none="bad", old="good", new="bad")
        self.assertEqual(code, 1)
        self.assertIn("current against HEAD: worse", out)

    def test_worse_than_before_fails_even_above_the_minimum(self):
        (self.cases / "demo.json").write_text(json.dumps(CASE | {"rule": {"runs": 2, "min": 0.5, "min_gain": 0.3}}))
        code, out = self.run_it("--before", "HEAD", none="bad", old="good", new="fine")
        self.assertEqual(code, 1)
        self.assertIn("current: 2/4", out)

    def test_small_gap_is_not_called_a_win(self):
        self.assertEqual(sb.compare([6, 6], [5, 6], 0.3), "no clear difference")
        self.assertEqual(sb.compare([6, 6], [4, 6], 0.3), "better")
        self.assertEqual(sb.compare([4, 10], [7, 10], 0.3), "worse")  # exactly the limit

    def test_a_failed_run_in_any_arm_gives_no_verdict(self):
        code, out = self.run_it(none="good", new="good", broken="none")
        self.assertEqual(code, 2)
        self.assertIn("NO VERDICT", out)
        self.assertNotIn("current against", out)

    def test_a_session_with_tools_is_refused(self):
        code, out = self.run_it(none="good", new="good", tools=["Bash"])
        self.assertEqual(code, 2)
        self.assertIn("more than it should", out)

    def test_same_steps_skip_the_before_arm(self):
        self.write_skill("OLD steps", about="a new trigger line")
        code, out = self.run_it("--before", "HEAD", none="bad", old="good")
        self.assertEqual(code, 0)
        self.assertIn("the steps are the same at HEAD", out)
        self.assertEqual(len(self.calls()), 8)

    def test_checks_see_only_the_answer_and_its_checks(self):
        seen, real = [], sb.failed_checks
        with mock.patch.object(sb, "failed_checks", lambda *a: seen.append(a) or real(*a)):
            self.run_it("--before", "HEAD", none="bad", old="bad", new="bad")
        self.assertEqual(len(seen), 12)
        self.assertEqual({a for a, _ in seen}, {"DECISION: bad"})
        self.assertTrue(all(c in [x["checks"] for x in CASE["cases"]] for _, c in seen))

    def test_bad_ref_and_one_run_are_refused(self):
        code, out = self.run_it("--before", "nope", none="good", new="good")
        self.assertEqual(code, 2)
        self.assertIn("not in git at nope", out)
        with self.assertRaises(SystemExit):
            self.run_it("--runs", "1")


if __name__ == "__main__":
    unittest.main()
