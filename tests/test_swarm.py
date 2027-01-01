"""workflows/swarm.ts, run in node with played agents, real git and the real proof.py. No AI, no network."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NODE = shutil.which("node")
STRIP = "--experimental-strip-types"  # needed before node 22.18, harmless after
TYPES = bool(NODE) and subprocess.run(
    [NODE, STRIP, "-e", "process.exit(process.features.typescript ? 0 : 1)"], capture_output=True).returncode == 0
WHY = "node is not installed" if not NODE else "this node cannot run TypeScript (needs 22.6 or newer, built with it)" if not TYPES else \
    "the swarm runs on the Mac mini, and the stand-in t3 is a shell script" if os.name == "nt" else ""
LOCAL = [{"project": "repo"}]


def part(name, test=None, after=()):
    return {"name": name, "brief": f"make {name}", "test": test or f"grep -q good {name}", "blockedBy": list(after)}


def make(name, text="good"):
    return f"echo {text} > {name} && git add -A && git commit -qm {name}"


@unittest.skipIf(WHY, WHY)
class SwarmTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        for folder in (".local/bin", "mms-ai-stack/scripts"):
            (self.home / folder).mkdir(parents=True)
        shutil.copy(ROOT / "scripts" / "proof.py", self.home / "mms-ai-stack/scripts")
        t3 = self.home / ".local/bin/t3"
        t3.write_text('#!/bin/sh\ncat "$HOME/threads/$3"\n')
        t3.chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        self.sh("git init -q --bare -b main origin && git clone -q origin repo 2>/dev/null && cd repo && "
                "git switch -qc main 2>/dev/null; echo base > base && git add -A && git commit -qm base && "
                "git push -q origin main && cd .. && git clone -q origin far")

    def sh(self, line):
        return subprocess.run(["sh", "-c", line], cwd=self.home, env=self.env, check=True, capture_output=True,
                              text=True).stdout.strip()

    def run_file(self, scenario):
        path = self.home / "scenario.json"
        path.write_text(json.dumps(scenario))
        r = subprocess.run([NODE, STRIP, str(ROOT / "tests/swarm_harness.mjs"), str(ROOT / "workflows/swarm.ts"), str(path)],
                           capture_output=True, text=True, env=self.env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        return json.loads(r.stdout)

    def swarm(self, parts, acts, places=LOCAL, **extra):
        places = [p | {"project": str(self.home / p["project"])} for p in places]
        acts = {f"{k}-r1-t1" if "-r" not in k else k: {"do": v} if isinstance(v, str) else v for k, v in acts.items()}
        return self.run_file({"parts": parts, "acts": acts, "job": {"goal": "g", "places": places}} | extra)

    def times(self, out):
        return {(e["at"], e["name"]): i for i, e in enumerate(out["log"])}

    def started(self, out, name):
        return next(e for e in out["log"] if e["at"] == "start" and e["name"] == name)

    JOIN = "git merge -q --no-edit $(git for-each-ref --format='%(refname)' refs/heads/t3 | sed \"\\|$(git branch --show-current)$|d\")"

    def test_one_part_is_proven_and_so_is_the_result(self):
        out = self.swarm([part("a")], {"build-1": make("a"), "join": self.JOIN})
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        for item in (out["value"], out["value"]["parts"][0]):
            self.assertTrue(item["proof"].startswith("proven"))
            self.assertIn("exit 0", item["tests"][0])
        self.assertEqual(len(list((self.home / ".local/share/aistack/proof/run1").glob("*.json"))), 2)

    def test_a_claim_without_proof_fails_three_times_and_then_asks(self):
        lie = {"do": make("a", "bad"), "summary": "all tests passed"}
        out = self.swarm([part("a")], {f"build-1-r1-t{n}": lie if n == 1 else {} for n in (1, 2, 3)})
        self.assertEqual((out["outcome"], len(out["asked"])), ("stopped", 1))
        self.assertIn("exit code 1", out["asked"][0]["data"]["lastResult"])
        self.assertEqual(sum(e["at"] == "start" for e in out["log"]), 3)

    def test_wrong_commit_and_dirty_tree_are_sent_back_then_pass(self):
        out = self.swarm([part("a")], {
            "build-1-r1-t1": {"do": make("a"), "claim": "0" * 40}, "build-1-r1-t2": "touch left-over",
            "build-1-r1-t3": "rm left-over", "join": self.JOIN})
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        self.assertIn("is not the one checked out", self.started(out, "build-1-r1-t2")["brief"])
        self.assertIn("left-over", self.started(out, "build-1-r1-t3")["brief"])

    def test_three_more_tries_after_a_yes(self):
        out = self.swarm([part("a")], {"build-1-r2-t1": make("a"), "join": self.JOIN}, answers=["Try 3 more times"])
        self.assertEqual(out["outcome"], "completed", out.get("reason"))

    def test_plans_that_cannot_run_stop_at_once(self):
        cases = {
            "not in the plan": [part("a", after=["ghost"])],
            "waits for itself": [part("a", after=["a"])],
            "wait for each other: a, b": [part("a", after=["b"]), part("b", after=["a"]), part("c")],
            "two parts are named": [part("a"), part("a")],
            "has no test command": [part("a", test=" ")],
            "has 5 parts": [part(n) for n in "abcde"],
            "has no parts": [],
        }
        for why, parts in cases.items():
            with self.subTest(why):
                out = self.swarm(parts, {})
                self.assertEqual((out["outcome"], out["log"]), ("stopped", []))
                self.assertIn(why, out["reason"])

    def test_a_part_waits_for_its_blocker_and_has_its_work_while_others_go_on(self):
        # b is listed first. It can only pass if a's file is there. c is slow and needs nobody.
        out = self.swarm([part("b", "grep -q good a b", ["a"]), part("a"), part("c")],
                         {"build-1": make("b"), "build-2": make("a"), "build-3": {"do": make("c"), "wait": 2500},
                          "join": self.JOIN})
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        at = self.times(out)
        self.assertLess(at["step", "proof-build-2-r1-t1"], at["start", "build-1-r1-t1"])
        self.assertLess(at["start", "build-3-r1-t1"], at["end", "build-2-r1-t1"])
        self.assertLess(at["start", "build-1-r1-t1"], at["end", "build-3-r1-t1"])  # not in waves
        self.assertEqual(self.started(out, "build-1-r1-t1")["base"], out["value"]["parts"][1]["commit"])

    def test_two_blockers_that_conflict_must_really_be_merged(self):
        both = [part("a", "grep -q good a && grep -q A same"), part("b", "grep -q good b && grep -q B same"),
                part("c", after=["a", "b"])]
        out = self.swarm(both, {
            "build-1": "echo A > same; " + make("a"), "build-2": "echo B > same; " + make("b"),
            "build-3-r1-t1": make("c"),  # forgot the merge
            "build-3-r1-t2": "git merge -q t3/t2; git checkout -q --ours same; git add -A; git commit -qm merge",  # lost B
            "build-3-r1-t3": "printf 'A\\nB\\n' > same; git commit -qam both",
            "join": "git merge -q --no-edit t3/t3"})
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        self.assertIn("git merge ", self.started(out, "build-3-r1-t1")["brief"])
        self.assertIn("is not merged", self.started(out, "build-3-r1-t2")["brief"])
        self.assertIn("grep -q B same", self.started(out, "build-3-r1-t3")["brief"])

    def test_two_builders_at_most(self):
        out = self.swarm([part(n) for n in "abcd"],
                         {f"build-{i + 1}": {"do": make(n), "wait": 200} for i, n in enumerate("abcd")} | {"join": self.JOIN})
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        self.assertEqual(out["pools"]["builders-here"]["most"], 2)

    def test_a_join_that_drops_a_part_is_sent_back(self):
        out = self.swarm([part("a"), part("b")], {"build-1": make("a"), "build-2": make("b"),
                                                  "join-r1-t1": "git merge -q t3/t1", "join-r1-t2": self.JOIN})
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        self.assertIn("is not merged", self.started(out, "join-r1-t2")["brief"])

    def test_work_crosses_computers_through_origin_and_is_not_called_proven_there(self):
        push = "; git push -q origin HEAD:refs/heads/swarm/run1/"
        out = self.swarm([part("a"), part("b", "grep -q good a b", ["a"])], {
            "build-1-r1-t1": make("a"),  # not pushed: the other computer could not get it
            "build-1-r1-t2": "true" + push + "1", "build-2": make("b") + push + "2",
            "join": "git fetch -q && git merge -q origin/swarm/run1/2"},
            places=[{"project": "repo"}, {"project": "far", "environment": "zen"}])
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        self.assertIn("origin does not have", self.started(out, "build-1-r1-t2")["brief"])
        self.assertEqual(self.started(out, "build-2-r1-t1")["base"], "origin/swarm/run1/1")
        near, far = out["value"]["parts"]
        self.assertTrue(near["proof"].startswith("proven"))
        self.assertTrue(far["proof"].startswith("relayed, not proven"))
        self.assertTrue(out["value"]["proof"].startswith("proven"))

    def test_a_record_that_does_not_match_is_refused(self):
        ok = {"command": "grep -q good a", "exitCode": 0, "timedOut": False, "seconds": 1, "tail": ""}
        record = {"passed": True, "reason": "", "commit": "f" * 40, "branch": "", "clean": True, "startedAt": "",
                  "seconds": 1, "runs": [ok]}
        acts = {"build-1": make("a")}
        for n, output in enumerate(("It all passed!", json.dumps(record), json.dumps(record | {"runs": []})), 1):
            acts[f"proof-build-1-r1-t{n}"] = {"output": output}
        out = self.swarm([part("a")], acts, places=[{"project": "far", "environment": "zen"}])
        self.assertEqual((out["outcome"], len(out["asked"])), ("stopped", 1))

    def test_a_step_that_t3_starts_again_does_not_run_the_tests_again(self):
        slow = "echo x >> $HOME/count; sleep 1; grep -q good a"
        out = self.swarm([part("a", slow)], {"build-1": make("a"), "join": self.JOIN}, interrupt=["proof-build-1-r1-t1"])
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        self.assertEqual((self.home / "count").read_text(), "x\n" * 2)  # the part, then the join

    def test_when_the_run_ends_its_tests_end_too(self):
        out = self.swarm([part("a", "sleep 4; touch $HOME/late"), part("b", "exit 1")], {"build-1": make("a")}, linger=5000)
        self.assertEqual(out["outcome"], "stopped")
        self.assertIn(("step", "proof-build-1-r1-t1"), self.times(out))
        self.assertFalse((self.home / "late").exists())

    def test_open_version_1_runs_keep_their_steps(self):
        done = {"passed": True, "branch": "b", "commit": "c", "testCommand": "t", "testResult": "", "summary": ""}
        out = self.swarm([{"name": "a", "brief": "x"}, {"name": "b", "brief": "y"}], {
            "build-1-r1-t1": done | {"passed": False}, "build-1-r1-t2": done, "build-2-r1-t1": done,
            "join-and-review": done}, version=1)
        self.assertEqual(out["versions"], [1, 2])
        self.assertEqual(out["outcome"], "completed", out.get("reason"))
        self.assertEqual(sorted(e["name"] for e in out["log"] if e["at"] == "start"),
                         ["build-1-r1-t1", "build-1-r1-t2", "build-2-r1-t1", "join-and-review"])


if __name__ == "__main__":
    unittest.main()
