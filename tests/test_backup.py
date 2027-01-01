"""scripts/backup.sh runs for real here: rsync and git on temp folders."""

import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from aistack import config

SCRIPT = config.REPO_ROOT / "scripts" / "backup.sh"


@unittest.skipIf(os.name == "nt", "backup.sh is for Mac and Linux")
@unittest.skipUnless(shutil.which("rsync") and shutil.which("git"), "needs rsync and git")
class BackupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.t = Path(self._tmp.name)
        self.home = self.t / "home"
        self.home.mkdir()
        self.env = dict(os.environ, HOME=str(self.home), AISTACK_MACHINE="zenbook",
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t")

    def tearDown(self):
        self._tmp.cleanup()

    def run_script(self, *args, **env):
        return subprocess.run(["bash", str(SCRIPT), *args], env=dict(self.env, **env),
                              capture_output=True, text=True)

    def test_logs_copy_and_never_delete(self):
        (self.home / ".claude/projects/repel").mkdir(parents=True)
        (self.home / ".claude/projects/repel/a.jsonl").write_text("one")
        (self.home / ".codex/sessions").mkdir(parents=True)
        (self.home / ".codex/sessions/b.jsonl").write_text("two")
        dest = self.t / "backups"
        r = self.run_script("logs", AISTACK_BACKUP_DEST=str(dest))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((dest / "zenbook/claude-projects/repel/a.jsonl").read_text(), "one")
        self.assertEqual((dest / "zenbook/codex-sessions/b.jsonl").read_text(), "two")
        (self.home / ".claude/projects/repel/a.jsonl").unlink()  # deleted on the laptop
        self.assertEqual(self.run_script("logs", AISTACK_BACKUP_DEST=str(dest)).returncode, 0)
        self.assertTrue((dest / "zenbook/claude-projects/repel/a.jsonl").exists())  # still backed up

    def test_logs_with_nothing_to_copy(self):
        r = self.run_script("logs", AISTACK_BACKUP_DEST=str(self.t / "b"))
        self.assertEqual(r.returncode, 0)
        self.assertIn("no Claude Code or Codex logs", r.stdout)

    def _brain(self):
        origin = self.t / "origin"
        subprocess.run(["git", "init", "-q", "-b", "main", str(origin)], check=True, env=self.env)
        (origin / "core.md").write_text("hello")
        subprocess.run(["git", "-C", str(origin), "add", "."], check=True, env=self.env)
        subprocess.run(["git", "-C", str(origin), "commit", "-qm", "x"], check=True, env=self.env)
        subprocess.run(["git", "clone", "-q", str(origin), str(self.home / "second-brain")],
                       check=True, env=self.env)

    def test_brain_bundles_and_keeps_newest(self):
        self._brain()
        out = self.t / "bk"
        (out / "second-brain").mkdir(parents=True)
        (out / "second-brain/notes.txt").write_text("not mine")  # a file the script must not touch
        for _ in range(3):
            r = self.run_script("brain", AISTACK_BACKUP_DIR=str(out), AISTACK_BACKUP_KEEP="2")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            time.sleep(1.1)  # bundle names have one-second precision
        bundles = sorted((out / "second-brain").glob("second-brain-*.bundle"))
        self.assertEqual(len(bundles), 2)
        self.assertTrue((out / "second-brain/notes.txt").exists())
        restored = self.t / "restored"
        subprocess.run(["git", "clone", "-q", str(bundles[-1]), str(restored)], check=True, env=self.env)
        self.assertEqual((restored / "core.md").read_text(), "hello")

    def test_brain_without_repo_fails_clearly(self):
        r = self.run_script("brain", AISTACK_BACKUP_DIR=str(self.t / "bk"))
        self.assertEqual(r.returncode, 1)
        self.assertIn("no git repo", r.stdout)

    def test_unknown_action(self):
        self.assertEqual(self.run_script("wipe").returncode, 2)


if __name__ == "__main__":
    unittest.main()
