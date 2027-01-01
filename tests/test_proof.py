"""scripts/proof.py with real git repos and real commands. No network."""

import base64
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "scripts" / "proof.py"
spec = importlib.util.spec_from_file_location("proof", TOOL)
proof = importlib.util.module_from_spec(spec)
spec.loader.exec_module(proof)
POSIX = os.name != "nt"
PY = f'"{sys.executable}"'


def alive(pid):
    """Running, and not just a dead entry that nobody collected yet."""
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(state) and not state.startswith("Z")


class ProofTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = {"AISTACK_DATA": str(self.tmp / "data"), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = self.tmp / "repo"
        self.git("init", "-q", "--bare", "-b", "main", str(self.tmp / "origin"), cwd=self.tmp)
        self.git("init", "-q", "-b", "main", str(self.repo), cwd=self.tmp)
        self.git("remote", "add", "origin", str(self.tmp / "origin"))
        self.first = self.commit("one")

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, check=True, capture_output=True, text=True).stdout.strip()

    def commit(self, name):
        (self.repo / name).write_text(name)
        self.git("add", "-A")
        self.git("commit", "-qm", name)
        return self.git("rev-parse", "HEAD")

    def prove(self, *commands, **extra):
        job = {"repo": str(self.repo), "commit": self.git("rev-parse", "HEAD"), "commands": list(commands)}
        return proof.prove(job | extra)

    def test_exit_code_decides_and_the_output_is_kept(self):
        good = self.prove(f"{PY} -c \"print('fine')\"")
        self.assertEqual((good["passed"], good["clean"], good["commit"], good["branch"]), (True, True, self.first, "main"))
        self.assertEqual(good["runs"][0]["exitCode"], 0)
        self.assertIn("fine", good["runs"][0]["tail"])
        bad = self.prove(f"{PY} -c \"import sys; print('all tests passed'); sys.exit(3)\"", "echo never")
        self.assertEqual((bad["passed"], bad["runs"][0]["exitCode"], len(bad["runs"])), (False, 3, 1))

    def test_only_the_reported_commit_in_a_clean_tree_counts(self):
        second = self.commit("two")
        self.assertTrue(self.prove("echo ok", commit=second[:10])["passed"])
        for wrong in (self.first, "HEAD", "", "main"):
            r = self.prove("echo ok", commit=wrong)
            self.assertEqual((r["passed"], r["runs"]), (False, []), wrong)
        (self.repo / "new").write_text("x")
        r = self.prove("echo ok")
        self.assertEqual((r["passed"], r["clean"]), (False, False))
        self.assertIn("new", r["reason"])

    def test_a_command_that_moves_the_commit_proves_nothing(self):
        self.assertIn("changed while", self.prove("git commit -q --allow-empty -m sneaky")["reason"])

    def test_a_file_that_git_ignores_cannot_help(self):
        (self.repo / ".gitignore").write_text("stale\n")
        self.commit("ignore")
        (self.repo / "stale").write_text("x")
        r = self.prove(f"{PY} -c \"open('stale')\"")
        self.assertEqual((r["passed"], r["clean"]), (False, True))
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)  # the fresh copy is gone

    @unittest.skipUnless(POSIX, "a shell script as hook")
    def test_a_git_hook_cannot_change_the_fresh_copy(self):
        hook = self.tmp / "hooks" / "post-checkout"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\necho x > planted\n")
        hook.chmod(0o755)
        self.git("config", "core.hooksPath", str(hook.parent))
        self.assertFalse(self.prove("test -f planted")["passed"])

    def test_no_time_left_starts_nothing_and_proves_nothing(self):
        r = self.prove("echo one", timeout=0.0001)
        self.assertEqual((r["passed"], r["runs"]), (False, []))

    def test_no_command_is_not_a_pass(self):
        self.assertFalse(self.prove()["passed"])

    def test_missing_merge_and_missing_push_are_found(self):
        self.git("switch", "-qc", "other")
        other = self.commit("other")
        self.git("switch", "-q", "main")
        self.assertIn("not merged", self.prove("echo ok", contains=[self.first, other])["reason"])
        self.git("merge", "-q", "--no-edit", "other")
        self.assertTrue(self.prove("echo ok", contains=[self.first, other])["passed"])
        self.assertIn("origin does not have", self.prove("echo ok", pushed="swarm/1")["reason"])
        self.git("push", "-q", "origin", "HEAD:refs/heads/swarm/1")
        self.assertTrue(self.prove("echo ok", pushed="swarm/1")["passed"])
        self.commit("later")
        self.assertIn("origin does not have", self.prove("echo ok", pushed="swarm/1")["reason"])

    def test_command_line_prints_and_keeps_the_record_outside_the_repo(self):
        job = {"repo": str(self.repo), "commit": self.first, "commands": ["echo \"it's ok\""], "name": "run1/../build 1"}
        raw = json.dumps(job)
        for arg in (raw, base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")):
            out = subprocess.run([sys.executable, str(TOOL), arg], capture_output=True, text=True, check=True).stdout
            self.assertTrue(json.loads(out)["passed"])
        kept = list((self.tmp / "data" / "proof").rglob("*.json"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(json.loads(kept[0].read_text())["commit"], self.first)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_timeout_is_a_failure(self):
        start = time.monotonic()
        r = self.prove(f"{PY} -c \"import time; time.sleep(60)\"", timeout=1)
        self.assertLess(time.monotonic() - start, 30)
        self.assertEqual((r["passed"], r["runs"][0]["timedOut"], r["runs"][0]["exitCode"]), (False, True, None))

    def spawn(self, wait):
        """A command with a helper in its own session, which a plain group kill would miss."""
        code = ("import subprocess,sys,time\n"
                f"p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],start_new_session={wait})\n"
                f"open(r'{self.tmp / 'pid'}','w').write(str(p.pid))\n" + ("time.sleep(60)" if wait else ""))
        (self.tmp / "spawn.py").write_text(code)
        return f'{PY} "{self.tmp / "spawn.py"}"'

    @unittest.skipUnless(POSIX, "uses ps")
    def test_timeout_ends_the_whole_tree(self):
        self.assertFalse(self.prove(self.spawn(True), timeout=3)["passed"])
        self.assertFalse(alive((self.tmp / "pid").read_text()))

    @unittest.skipUnless(POSIX, "uses ps")
    def test_a_helper_left_behind_neither_hangs_nor_stays(self):
        start = time.monotonic()
        self.assertTrue(self.prove(self.spawn(False))["passed"])
        self.assertLess(time.monotonic() - start, 30)
        self.assertFalse(alive((self.tmp / "pid").read_text()))

    @unittest.skipUnless(POSIX, "signals")
    def test_stopping_the_proof_stops_the_tests(self):
        job = {"repo": str(self.repo), "commit": self.first, "commands": [self.spawn(True)]}
        p = subprocess.Popen([sys.executable, str(TOOL), json.dumps(job)], stdout=subprocess.DEVNULL)
        pid = self.tmp / "pid"
        end = time.monotonic() + 20
        while not (pid.exists() and pid.read_text()) and time.monotonic() < end:
            time.sleep(0.1)
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=20)
        self.assertFalse(alive(pid.read_text()))
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)


    @unittest.skipUnless(POSIX, "signals")
    def test_the_tests_stop_when_the_caller_is_gone(self):
        job = {"repo": str(self.repo), "commit": self.first, "commands": [self.spawn(True)]}
        code = f"import subprocess,sys,time; subprocess.Popen({[sys.executable, str(TOOL), json.dumps(job)]!r}); time.sleep(60)"
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL)
        pid = self.tmp / "pid"
        end = time.monotonic() + 20
        while not (pid.exists() and pid.read_text()) and time.monotonic() < end:
            time.sleep(0.1)
        p.kill()
        p.wait()
        end = time.monotonic() + 20
        while alive(pid.read_text()) and time.monotonic() < end:
            time.sleep(0.2)
        self.assertFalse(alive(pid.read_text()))


if __name__ == "__main__":
    unittest.main()
