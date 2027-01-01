"""scripts/experiment.py in a real throwaway git repo, and the brain search scorer on this repo's real docs."""

import contextlib
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from aistack import config

ROOT = config.REPO_ROOT


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ex = load("experiment", "scripts/experiment.py")
scorer = load("brain_score", "tests/evals/brain-search/score.py")
PY = shlex.quote(sys.executable)
# The score is the number in value.txt. Other words in it make the scorer misbehave.
SCORE = """import sys, time, pathlib
words = pathlib.Path("value.txt").read_text().split()
if "hang" in words: time.sleep(60)
if "cheat" in words: pathlib.Path("other.txt").write_text("changed by the scorer")
if "noisy" in words:
    log = pathlib.Path(".experiment/n"); n = int(log.read_text()) if log.exists() else 0
    log.write_text(str(n + 1)); print(float(words[0]) + (n % 3) * 0.1); sys.exit()
print("notes first"); print(words[0])
"""
GUARD = "import pathlib, sys; sys.exit('breaks' in pathlib.Path('value.txt').read_text())"


@unittest.skipIf(os.name == "nt", "the script refuses to run on Windows")
class LoopTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name).resolve() / "repo"
        (self.repo / "bench").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "t")
        self.git("config", "user.email", "t@example.com")
        for name, text in (("value.txt", "1\n"), ("other.txt", "same\n"), ("bench/score.py", SCORE),
                           ("bench/guard.py", GUARD), ("bench/final.py", "print(5)")):
            (self.repo / name).write_text(text)
        self.spec = {"name": "demo", "file": "value.txt", "score": f"{PY} bench/score.py", "better": "higher",
                     "min_gain": 0.5, "max_tries": 3, "time_limit": 20, "guard": f"{PY} bench/guard.py",
                     "locked": ["bench"], "repeats": 2}
        self.commit_spec()
        self.git("switch", "-q", "-c", "try/demo")
        old = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, old)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, check=True, capture_output=True, text=True).stdout

    def commit_spec(self, **change):
        self.spec |= change
        (self.repo / "spec.json").write_text(json.dumps(self.spec))
        self.git("add", ".")
        self.git("commit", "-qm", "setup")

    def do(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = ex.main(list(args))
        return code, out.getvalue()

    def start(self, **change):
        if change:
            self.commit_spec(**change)
        code, out = self.do("start", "spec.json")
        self.assertEqual(code, 0, out)

    def attempt(self, text):
        (self.repo / "value.txt").write_text(text)
        return self.do("try", "--note", "a note")

    def value(self):
        return (self.repo / "value.txt").read_text()

    def commits(self):
        return int(self.git("rev-list", "--count", "HEAD"))

    def test_keep_is_a_commit_and_discard_restores_only_the_file(self):
        self.start()
        before = self.commits()
        code, out = self.attempt("2\n")
        self.assertEqual((code, self.commits(), self.value()), (0, before + 1, "2\n"), out)
        self.assertIn("a note", self.git("log", "-1", "--format=%B"))
        self.assertEqual(self.git("show", "--name-only", "--format=").split(), ["value.txt"])
        code, out = self.attempt("2.1\n")  # better, but under the smallest gain
        self.assertEqual((code, self.commits(), self.value()), (1, before + 1, "2\n"), out)
        self.assertIn("discard", out)
        self.assertEqual(self.git("status", "--porcelain"), "")
        log = self.do("log")[1]
        self.assertIn("1. keep: 2. a note", log)
        self.assertIn("2. discard: 2.1. a note", log)

    def test_python_reads_the_edit_and_not_its_old_cached_copy(self):
        (self.repo / "value.py").write_text("N = 1\n")
        (self.repo / "bench/score.py").write_text("import sys; sys.path.insert(0, '.'); import value; print(value.N)")
        (self.repo / ".gitignore").write_text("__pycache__/\n")
        self.start(file="value.py")
        path = self.repo / "value.py"
        subprocess.run([sys.executable, "-c", "import value"], cwd=self.repo, check=True,
                       env={k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"})
        old = path.stat()
        path.write_text("N = 7\n")
        os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))  # same size and time, as after a quick edit
        code, out = self.do("try", "--note", "seven")
        self.assertEqual(code, 0, out)
        self.assertIn("keep: 7", out)

    def test_two_commands_at_once_are_refused(self):
        self.start()
        with ex.Experiment(self.repo).alone():
            code, out = self.attempt("2\n")
        self.assertEqual((code, self.value()), (2, "2\n"))
        self.assertIn("runs right now", out)

    def test_lower_can_be_better(self):
        self.start(better="lower")
        self.assertEqual(self.attempt("3\n")[0], 1)
        self.assertEqual(self.attempt("0.2\n")[0], 0)

    def test_a_better_score_with_a_failing_guard_is_undone(self):
        self.start()
        code, out = self.attempt("9 breaks\n")
        self.assertEqual((code, self.value()), (1, "1\n"))
        self.assertIn("guard did not pass", out)

    def test_crash_and_time_limit(self):
        self.start(time_limit=2)
        for text, why in (("word\n", "not a number"), ("nan\n", "not a normal number"), ("9 hang\n", "over the time limit")):
            began = time.monotonic()
            code, out = self.attempt(text)
            self.assertEqual((code, self.value()), (1, "1\n"))
            self.assertIn("crash", out)
            self.assertIn(why, out)
            self.assertLess(time.monotonic() - began, 15)

    def test_a_try_that_changed_something_else_is_refused_and_nothing_is_undone(self):
        self.start()
        for name in ("other.txt", "bench/score.py", "new.txt"):
            with self.subTest(name):
                (self.repo / name).write_text("print(99)")
                code, out = self.attempt("2\n")
                self.assertEqual((code, self.value()), (2, "2\n"))
                self.assertIn(name, out)
                self.git("checkout", "-q", "--", ".")
                self.git("clean", "-qfd")
        self.assertEqual(self.do("log")[1], "start: 1, best: 1\n")  # a refused try is not used up

    def test_a_scorer_change_that_git_was_told_to_hide_is_refused(self):
        self.start()
        self.git("update-index", "--assume-unchanged", "bench/score.py")
        (self.repo / "bench/score.py").write_text("print(99)")
        code, out = self.attempt("2\n")
        self.assertEqual(code, 2)
        self.assertIn("bench/score.py", out)

    def test_a_try_that_writes_elsewhere_while_it_is_scored_is_not_kept(self):
        self.start()
        before = self.commits()
        code, out = self.attempt("9 cheat\n")
        self.assertEqual((code, self.value(), self.commits()), (1, "1\n", before))
        self.assertIn("other.txt", out)
        self.assertEqual((self.repo / "other.txt").read_text(), "changed by the scorer")  # named, not touched

    def test_refuses_main_a_dirty_tree_an_extra_commit_and_tries_past_the_cap(self):
        self.git("switch", "-q", "main")
        self.assertIn("this is main", self.do("start", "spec.json")[1])
        self.git("switch", "-q", "try/demo")
        (self.repo / "other.txt").write_text("dirty")
        self.assertIn("not clean", self.do("start", "spec.json")[1])
        self.git("checkout", "-q", "--", ".")
        self.start(max_tries=1)
        self.git("commit", "-q", "--allow-empty", "-m", "by hand")
        self.assertIn("did not make", self.attempt("2\n")[1])
        self.git("reset", "-q", "--soft", "HEAD~1")
        self.assertEqual(self.attempt("2\n")[0], 0)
        code, out = self.attempt("3\n")
        self.assertEqual((code, self.value()), (2, "3\n"))
        self.assertIn("tries are used", out)
        self.assertIn("already ran", self.do("start", "spec.json")[1])

    def test_refuses_a_file_outside_the_worktree(self):
        (self.repo.parent / "out.txt").write_text("1")
        (self.repo / "link.txt").symlink_to(self.repo.parent / "out.txt")
        for name in ("../out.txt", "link.txt", "bench/score.py"):
            self.commit_spec(file=name)
            code, out = self.do("start", "spec.json")
            self.assertEqual(code, 2, name)
            self.assertFalse((self.repo / ".experiment").exists())

    def test_a_gain_inside_the_noise_is_not_kept(self):
        (self.repo / "value.txt").write_text("1 noisy\n")
        (self.repo / ".experiment").mkdir()
        (self.repo / ".experiment/.gitignore").write_text("*\n")
        self.start(min_gain=0.05, repeats=3)
        self.assertIn("discard", self.attempt("1.15 noisy\n")[1])  # the spread is 0.2
        self.assertIn("keep", self.attempt("1.5 noisy\n")[1])

    def test_held_out_runs_once_on_both_versions_and_warns_when_the_gain_is_not_real(self):
        self.start(final=f"{PY} bench/final.py")
        self.attempt("2\n")
        code, out = self.do("finish")
        self.assertEqual((code, self.value()), (0, "2\n"))
        self.assertIn("held-out: 5 to 5", out)
        self.assertIn("WARNING", out)
        self.assertIn("closed", self.do("finish")[1])
        self.assertIn("closed", self.attempt("3\n")[1])

    def test_held_out_gain_that_holds(self):
        self.start(final=f"{PY} bench/score.py")
        self.attempt("2\n")
        out = self.do("finish")[1]
        self.assertIn("held-out: 1 to 2", out)
        self.assertIn("holds", out)


class BrainSearchSpecTests(unittest.TestCase):
    folder = ROOT / "tests/evals/brain-search"

    def test_spec_loads_and_locks_its_scorer_but_not_its_file(self):
        spec = ex.load_spec(self.folder / "spec.json")
        locked = ex.hashes(ROOT.resolve(), spec["locked"])
        self.assertIn("tests/evals/brain-search/score.py", locked)
        self.assertIn("tests/evals/brain-search/held-out.json", locked)
        self.assertNotIn(spec["file"], locked)

    def test_questions_point_to_real_files_and_the_two_sets_differ(self):
        sets = [json.loads((self.folder / f"{n}.json").read_text()) for n in ("tune", "held-out")]
        for q in sets[0] + sets[1]:
            self.assertLessEqual(set(q["want"]), set(scorer.notes()), q["ask"])
        self.assertFalse({q["ask"] for q in sets[0]} & {q["ask"] for q in sets[1]})

    def test_score_uses_the_place_of_the_right_file(self):
        found = {"a": ["x", "y"], "b": ["y", "x"], "c": ["y", "z"]}
        mean, lines = scorer.score([{"ask": q, "want": ["x"]} for q in found], found.get)
        self.assertAlmostEqual(mean, 0.5)
        self.assertEqual(len(lines), 2)

    def test_scorer_runs_on_the_real_search_and_repeats_exactly(self):
        for args in ([], ["--held-out"]):
            runs = {subprocess.run([sys.executable, str(self.folder / "score.py"), *args], capture_output=True,
                                   text=True, check=True).stdout.splitlines()[-1] for _ in range(2)}
            self.assertEqual(len(runs), 1)
            self.assertTrue(0 < float(runs.pop()) < 1)


if __name__ == "__main__":
    unittest.main()
