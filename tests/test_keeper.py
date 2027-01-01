"""The keeper, with real git repos in a temp folder. No network."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aistack import setup

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


import keeper  # noqa: E402

health = script("health")
LATER = time.time() + 3600  # edits made by a test count as settled


def sh(repo, *args):
    return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=repo, check=True,
                          capture_output=True, text=True).stdout.strip()


class Repos(unittest.TestCase):
    """A bare `origin` and two clones, `a` and `b`, like two computers."""
    LOG = "# Log\n\n- 2026-01-02: use X [src: t | stated]\n- 2026-01-01: first [src: t | stated]\n"
    FILES = {"inbox/inbox.md": "# Inbox\n- old\n", "decisions/log.md": LOG, "core/now.md": "one\ntwo\nthree\n"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        env = {"AISTACK_DATA": str(self.tmp / "data"), "HQ_DIR": str(self.tmp / "hq"), "GIT_CONFIG_GLOBAL": os.devnull,
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        sh(self.tmp, "init", "-q", "--bare", "-b", "main", "origin")
        self.a, self.b = self.tmp / "a", self.tmp / "b"
        sh(self.tmp, "clone", "-q", "origin", "a")
        sh(self.a, "switch", "-qc", "main")
        for name, text in self.FILES.items():
            self.write(self.a, name, text)
        self.commit(self.a, push=True)
        sh(self.tmp, "clone", "-q", "origin", "b")

    def write(self, repo, name, text):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)

    def commit(self, repo, push=False, message="x"):
        sh(repo, "add", "-A")
        sh(repo, "commit", "-qm", message)
        if push:
            sh(repo, "push", "-q", "origin", "HEAD:main")
        return sh(repo, "rev-parse", "HEAD")

    def origin(self, path="inbox/inbox.md"):
        return sh(self.tmp / "origin", "show", f"main:{path}")


class BrainSyncTests(Repos):
    def sync(self, repo, now=LATER):
        return keeper.brain_sync(repo, repo.name, now)

    def test_a_note_reaches_the_other_computer(self):
        self.write(self.a, "inbox/inbox.md", "# Inbox\n- old\n- new fact\n")
        self.write(self.a, "notes/new.md", "hello\n")
        self.assertIn("sent 1", self.sync(self.a))
        self.assertIn("got 1", self.sync(self.b))
        self.assertIn("new fact", (self.b / "inbox/inbox.md").read_text())
        self.assertTrue((self.b / "notes/new.md").is_file())
        self.assertEqual(self.sync(self.b), "up to date")

    def test_two_computers_add_a_line_at_the_same_place(self):
        self.write(self.a, "inbox/inbox.md", "# Inbox\n- old\n- from a\n")
        self.write(self.b, "inbox/inbox.md", "# Inbox\n- old\n- from b\n")
        self.sync(self.a)
        self.assertIn("joined", self.sync(self.b))
        self.assertEqual(sorted(self.origin().splitlines()), sorted(["# Inbox", "- old", "- from a", "- from b"]))

    def test_a_replaced_decision_stays_replaced_when_the_other_computer_adds_one(self):
        from datetime import date
        from aistack.notes import add_decision
        for first, second in ((self.a, self.b), (self.b, self.a)):
            with self.subTest(first.name):
                old = f"use {first.name}"
                add_decision(self.a, old, "t3code", True, today=date(2026, 1, 3))
                self.sync(self.a), self.sync(self.b)
                add_decision(first, f"use Y not {first.name}", "t3code", True, replaces=old, today=date(2026, 1, 4))
                add_decision(second, f"other thing {first.name}", "t3code", True, today=date(2026, 1, 4))
                self.sync(first), self.sync(second), self.sync(first)
                text = self.origin("decisions/log.md")
                twins = [x for x in text.splitlines() if f": {old} " in x]
                self.assertEqual(len(twins), 1, text)
                self.assertIn("(replaced 2026-01-04)", twins[0])
                self.assertIn(f"other thing {first.name}", text)
                self.assertIn(f"use Y not {first.name}", text)
                self.assertEqual((self.a / "decisions/log.md").read_text(), (self.b / "decisions/log.md").read_text())

    def test_a_real_conflict_is_reported_and_both_sides_stay(self):
        self.write(self.a, "core/now.md", "one\nA\nthree\n")
        self.write(self.b, "core/now.md", "one\nB\nthree\n")
        self.sync(self.a)
        for _ in range(2):  # and it stays that way on the next run
            with self.assertRaisesRegex(keeper.Problem, "two computers.*core/now.md"):
                self.sync(self.b)
        self.assertEqual((self.b / "core/now.md").read_text(), "one\nB\nthree\n")
        self.assertEqual(self.origin("core/now.md"), "one\nA\nthree")
        self.assertEqual(sh(self.b, "status", "--porcelain"), "")

    def test_a_secret_is_not_sent_and_not_shown(self):
        secret = "ghp_" + "a1B2" * 10
        for name in ("inbox/inbox.md", "notes/brand-new.md"):
            with self.subTest(name):
                self.write(self.a, name, f"- token {secret}\n")
                with self.assertRaises(keeper.Problem) as caught:
                    self.sync(self.a)
                self.assertIn(name, str(caught.exception))
                self.assertNotIn(secret, str(caught.exception))
                self.assertEqual(sh(self.a, "rev-list", "--count", "HEAD"), "1")
                sh(self.a, "stash", "-qu")

    def test_an_edit_in_progress_waits(self):
        self.write(self.a, "core/now.md", "half an ed")
        self.assertIn("waiting", self.sync(self.a, now=time.time()))
        self.assertEqual(self.origin("core/now.md"), "one\ntwo\nthree")

    def test_many_deleted_notes_need_a_person(self):
        for i in range(12):
            self.write(self.a, f"notes/{i}.md", "x\n")
        self.commit(self.a, push=True)
        for i in range(12):
            (self.a / f"notes/{i}.md").unlink()
        with self.assertRaisesRegex(keeper.Problem, "12 notes were deleted"):
            self.sync(self.a)

    def test_an_unfinished_merge_or_another_branch_is_left_alone(self):
        (self.a / ".git/MERGE_HEAD").write_text(sh(self.a, "rev-parse", "HEAD"))
        with self.assertRaisesRegex(keeper.Problem, "not finished"):
            self.sync(self.a)
        sh(self.b, "switch", "-qc", "other")
        with self.assertRaisesRegex(keeper.Problem, "main branch"):
            self.sync(self.b)

    def test_a_planted_hook_does_not_run(self):
        for name in ("pre-commit", "pre-push", "post-merge"):
            hook = self.a / ".git/hooks" / name
            hook.parent.mkdir(exist_ok=True)
            hook.write_text(f"#!/bin/sh\ntouch '{self.tmp.as_posix()}/ran'\n")
            hook.chmod(0o755)
        subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "x"], cwd=self.a, check=True)
        self.assertTrue((self.tmp / "ran").exists())  # the planted hook works without the guard
        (self.tmp / "ran").unlink()
        self.write(self.b, "core/now.md", "b\n")
        self.sync(self.b)
        self.write(self.a, "inbox/inbox.md", "# Inbox\n- old\n- x\n")
        self.sync(self.a)
        self.assertFalse((self.tmp / "ran").exists())

    def test_a_computer_without_a_git_name_can_still_save(self):
        for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL"):
            os.environ.pop(key)  # setUp puts them back
        sh(self.a, "config", "user.useConfigOnly", "true")
        self.write(self.a, "core/now.md", "changed\n")
        self.assertIn("sent 1", self.sync(self.a))

    def test_names_with_spaces_and_accents(self):
        self.write(self.a, "notes/été plan.md", "x\n")
        self.sync(self.a)
        self.sync(self.b)
        self.assertTrue((self.b / "notes/été plan.md").is_file())


class UpdateTests(Repos):
    GOOD = "import unittest\nclass T(unittest.TestCase):\n    def test_x(self): pass\n"
    FILES = {"tests/__init__.py": "", "tests/test_x.py": GOOD, "v": "1"}

    def setUp(self):
        super().setUp()
        self.applied = []
        self.broken = set()

        def apply():
            version = (self.b / "v").read_text()
            if version in self.broken:
                raise keeper.Problem("setup broke")
            self.applied.append(version)
        patch = mock.patch.object(keeper, "apply_setup", side_effect=apply)
        patch.start()
        self.addCleanup(patch.stop)

    def release(self, version, test=GOOD):
        self.write(self.a, "v", version)
        self.write(self.a, "tests/test_x.py", test)
        return self.commit(self.a, push=True)

    def update(self):
        return keeper.stack_update(self.b)

    def version(self):
        return (self.b / "v").read_text()

    def test_a_new_version_is_used_and_set_up(self):
        self.assertIn("up to date", self.update())
        self.release("2")
        self.assertIn("updated", self.update())
        self.assertEqual((self.version(), self.applied), ("2", ["2"]))
        self.assertEqual(len(sh(self.b, "worktree", "list").splitlines()), 1)

    def test_edits_and_own_commits_are_left_alone(self):
        self.release("2")
        self.write(self.b, "v", "mine")
        with self.assertRaisesRegex(keeper.Problem, "not committed"):
            self.update()
        self.assertEqual(self.version(), "mine")
        mine = self.commit(self.b)
        with self.assertRaisesRegex(keeper.Problem, "own commits"):
            self.update()
        self.assertEqual(sh(self.b, "rev-parse", "HEAD"), mine)

    def test_a_version_that_fails_its_tests_is_never_used(self):
        self.release("2", self.GOOD.replace("pass", "self.fail()"))
        with self.assertRaisesRegex(keeper.Problem, "failed its tests"):
            self.update()
        with self.assertRaisesRegex(keeper.Problem, "skipped"):
            self.update()
        self.assertEqual((self.version(), self.applied), ("1", []))
        self.release("3")
        self.update()
        self.assertEqual(self.version(), "3")

    def test_a_version_that_fails_only_once_is_used(self):
        flag = self.tmp / "flag"
        self.release("2", self.GOOD.replace("pass", f"import pathlib; p = pathlib.Path({str(flag)!r}); "
                                            "had = p.exists(); p.touch(); self.assertTrue(had)"))
        self.assertIn("updated", self.update())

    def test_a_version_that_does_not_install_is_put_back(self):
        self.broken = {"2"}
        self.release("2")
        with self.assertRaisesRegex(keeper.Problem, "was put back"):
            self.update()
        self.assertEqual((self.version(), self.applied), ("1", ["1"]))

    def test_rollback_skips_the_bad_version_until_a_newer_one(self):
        with self.assertRaisesRegex(keeper.Problem, "no earlier version"):
            keeper.rollback(self.b)
        self.release("2")
        self.update()
        self.assertIn("went back", keeper.rollback(self.b))
        self.assertEqual(self.version(), "1")
        with self.assertRaisesRegex(keeper.Problem, "skipped"):
            self.update()
        self.release("3")
        self.update()
        self.assertEqual(self.version(), "3")

    def test_a_followed_test_branch_goes_back_to_main_after_the_merge(self):
        sh(self.a, "switch", "-qc", "try")
        self.write(self.a, "v", "t")
        self.commit(self.a)
        sh(self.a, "push", "-q", "origin", "try")
        sh(self.b, "fetch", "-q")
        keeper.save("update.json", {"follow": "try"})
        self.update()
        self.assertEqual((sh(self.b, "branch", "--show-current"), self.version()), ("try", "t"))
        sh(self.a, "push", "-q", "origin", "try:main")
        sh(self.a, "push", "-q", "origin", "--delete", "try")
        self.update()
        self.assertEqual((sh(self.b, "branch", "--show-current"), keeper.load("update.json", {})["follow"]), ("main", "main"))

    def test_a_merged_work_branch_moves_to_main(self):
        sh(self.b, "switch", "-qc", "work")
        self.write(self.b, "v", "w")
        self.commit(self.b)
        with self.assertRaisesRegex(keeper.Problem, "on work with work that is not on main"):
            self.update()
        sh(self.b, "push", "-q", "origin", "HEAD:main")
        self.assertIn("updated", self.update())
        self.assertEqual((sh(self.b, "branch", "--show-current"), self.version()), ("main", "w"))


class StatusTests(Repos):
    def test_newest_status_replaces_the_old_one_and_main_stays_clean(self):
        before = sh(self.tmp / "origin", "rev-parse", "main")
        keeper.publish(self.a, "a", {"at": 1})
        keeper.publish(self.a, "a", {"at": 2})
        self.assertEqual(keeper.fetch_statuses(self.b), {"a": {"at": 2}})
        self.assertEqual(sh(self.tmp / "origin", "rev-list", "--count", "status/a"), "1")
        self.assertEqual(sh(self.tmp / "origin", "rev-parse", "main"), before)
        self.assertEqual(sh(self.a, "status", "--porcelain"), "")

    def test_one_broken_step_does_not_stop_the_others(self):
        with mock.patch.object(keeper, "machine", return_value=("a", ["hq"], self.a)), \
             mock.patch.object(keeper, "stack_update", side_effect=ValueError("boom")), \
             mock.patch.object(keeper, "skills_check", return_value="ok"), \
             mock.patch.object(keeper, "search_check", side_effect=keeper.Problem("no answer")), \
             mock.patch.object(keeper, "tools_review", return_value={}):
            out = keeper.run(LATER)
        self.assertEqual(set(out["problems"]), {"skill update", "brain search"})
        self.assertEqual(set(keeper.fetch_statuses(self.b)["a"]["done"]), {"brain sync", "skill copies"})

    def test_the_tools_review_runs_weekly_and_again_when_it_covers_more(self):
        out = mock.Mock(stdout=json.dumps({"proposal": [{"action": "review", "kind": "mcp", "name": "x"}]}))
        with mock.patch.object(keeper, "aistack", return_value=out) as look:
            self.assertEqual(keeper.tools_review(1e9)["rows"], ["review mcp x"])
            keeper.tools_review(1e9 + 6 * 86400)
            self.assertEqual(look.call_count, 1)
            keeper.tools_review(1e9 + 8 * 86400)
            self.assertEqual(look.call_count, 2)
            with mock.patch.object(keeper, "TOOLS_FORMAT", 99):
                keeper.tools_review(1e9 + 8 * 86400)
            self.assertEqual(look.call_count, 3)

    def test_silent_hq_is_told_once_until_it_is_back(self):
        hq = {"mac": {"machine": "mac", "roles": ["hq"], "at": 1000}}
        self.assertEqual(keeper.hq_silent(hq, 1000 + 3600), "")
        self.assertIn("not reported for 7 hours", keeper.hq_silent(hq, 1000 + 7 * 3600))
        self.assertEqual(keeper.hq_silent(hq, 1000 + 9 * 3600), "")
        hq["mac"]["at"] = 90000
        self.assertEqual(keeper.hq_silent(hq, 90001), "")
        self.assertTrue(keeper.hq_silent(hq, 90000 + 7 * 3600))

    def test_no_connection_does_not_make_hq_look_silent(self):
        keeper.publish(self.a, "mac", {"machine": "mac", "roles": ["hq"], "at": LATER - 12 * 3600})
        self.assertIn("mac", keeper.fetch_statuses(self.b))
        idle = dict(brain_sync="x", stack_update="x", skills_check="x", search_check="x", tools_review={})
        with mock.patch.object(keeper, "machine", return_value=("b", ["hq-backup"], self.b)), \
             mock.patch.multiple(keeper, **{k: mock.Mock(return_value=v) for k, v in idle.items()}):
            (self.tmp / "origin").rename(self.tmp / "away")
            out = keeper.run(LATER)
            self.assertEqual(out["alert"], "")
            self.assertIn("cannot get the statuses", out["problems"]["status"])
            (self.tmp / "away").rename(self.tmp / "origin")
            self.assertIn("not reported for 12 hours", keeper.run(LATER)["alert"])


class HealthTests(Repos):
    def setUp(self):
        super().setUp()
        state = self.tmp / "hq/state"
        state.mkdir(parents=True)
        (self.tmp / "hq/projects.json").write_text(json.dumps({"projects": [], "computers": {"pc": 6}}))
        (state / "known.json").write_text("{}")
        self.now = time.time()
        self.status = {"at": self.now, "problems": {}}
        patch = mock.patch.object(health.keeper, "fetch_statuses", side_effect=lambda _r, fresh: {"pc": self.status})
        patch.start()
        self.addCleanup(patch.stop)

    def check(self, ack=True):
        out = health.check(self.now)["alerts"]
        if ack:
            health.ack()
        return out

    def test_no_connection_raises_no_alarm(self):
        self.status = {"at": 0, "problems": {}}
        with mock.patch.object(health.keeper, "fetch_statuses", side_effect=keeper.Problem("offline")):
            self.assertEqual([self.check(), self.check()], [[], []])
        self.assertEqual(self.check(), [])
        self.assertEqual(len(self.check()), 1)

    def test_a_problem_is_told_once_and_again_only_after_it_was_gone(self):
        bad, good = {"at": self.now, "problems": {"brain sync": "conflict"}}, self.status
        self.status = bad
        self.assertEqual(self.check(), [])  # one bad check is not enough
        self.assertEqual(self.check(ack=False), ["pc, brain sync: conflict"])
        self.assertEqual(len(self.check()), 1)  # he was not told yet
        self.assertEqual(self.check(), [])
        self.status = good
        self.check()
        self.status = bad
        self.assertEqual(self.check() + self.check(), [])  # a short gap is the same problem
        self.status = good
        self.check(), self.check()
        self.status = bad
        self.assertEqual(len(self.check() + self.check()), 1)

    def test_silence_and_a_dead_watcher_are_problems(self):
        self.status = {"at": self.now - 7 * 3600}
        os.utime(self.tmp / "hq/state/known.json", (self.now - 9000, self.now - 9000))
        self.check()
        out = self.check()
        self.assertEqual(len(out), 2)
        self.assertIn("watcher", out[0])
        self.assertIn("pc has not reported for 7 hours", out[1])


class SkillCopyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "s"
        setup.sync_skills("claude", self.base)

    def check(self):
        return setup.check_skills({"claude": self.base})

    def test_fresh_copies_are_ok(self):
        self.assertEqual(self.check(), {})

    def test_an_edited_copy_is_reported_and_never_replaced(self):
        file = self.base / "tidy/SKILL.md"
        file.write_text(file.read_text() + "my edit\n")
        setup.sync_skills("claude", self.base)
        self.assertIn("my edit", file.read_text())
        self.assertEqual(self.check(), {"edited": ["claude/tidy"]})

    def test_a_missing_or_old_copy_is_found_and_repaired(self):
        import shutil
        shutil.rmtree(self.base / "tidy")
        marker = self.base / "hq/.aistack"
        marker.write_text(marker.read_text().replace("source: ", "source: 0"))
        self.assertEqual(self.check(), {"missing": ["claude/tidy"], "old": ["claude/hq"]})
        setup.sync_skills("claude", self.base)
        self.assertEqual(self.check(), {})

    def test_curly_quotes_and_accents_survive_the_copy(self):
        src = self.base.parent / "src"
        (src / "tidy").mkdir(parents=True)
        text = "---\nname: tidy\n---\n\u201ccaf\u00e9\u201d \u2192\n"
        (src / "tidy/SKILL.md").write_text(text, encoding="utf-8")
        with mock.patch.object(setup, "SKILLS_SRC", src):
            setup.sync_skills("claude", self.base.parent / "out")
        self.assertEqual((self.base.parent / "out/tidy/SKILL.md").read_text(encoding="utf-8"), text)

    def test_only_hq_gets_the_hq_workflows(self):
        home = self.base / "home"
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home), "AISTACK_MACHINE": "surface"}):
            self.assertEqual([p.name for p in setup.sync_workflows()], ["keeper.ts"])
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home), "AISTACK_MACHINE": "mac-mini"}):
            self.assertIn("hq.ts", [p.name for p in setup.sync_workflows()])


if __name__ == "__main__":
    unittest.main()
