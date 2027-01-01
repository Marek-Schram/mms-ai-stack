"""Pins of third-party skills and plugins, and the keeper's weekly brain check. Temp folders only."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aistack import pins, setup

from .test_keeper import LATER, Repos, keeper

DAY = 86400


class PinTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.file = Path(tmp.name) / "pins.json"
        self.put(".claude/skills/council/SKILL.md", "one")
        self.put(".claude/skills/council/scripts/go.py", "print(1)")

    def put(self, rel, text):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def review(self, now=1.0):
        return pins.review(self.file, self.home, now)

    def test_a_change_is_reported_until_it_is_accepted(self):
        self.assertEqual(self.review(), {"watched": 1, "unread": [], "changed": []})
        self.put(".claude/skills/council/scripts/go.py", "print(2)")
        (row,) = self.review(5.0)["changed"]
        self.assertEqual((row["name"], row["since"], len(row["old"]), len(row["new"])), ("skill:claude/council", 5.0, 8, 8))
        self.assertNotEqual(row["old"], row["new"])
        self.assertEqual(self.review(9.0)["changed"], [row])
        self.assertEqual(pins.accept(self.file, "skill:claude/other"), [])
        self.assertEqual(pins.accept(self.file, "skill:claude/council"), ["skill:claude/council"])
        self.assertEqual(self.review()["changed"], [])

    def test_accept_takes_the_reported_version_not_a_later_one(self):
        self.review()
        self.put(".claude/skills/council/SKILL.md", "reported")
        self.review()
        self.put(".claude/skills/council/SKILL.md", "came later")
        pins.accept(self.file, "all")
        self.assertEqual(len(self.review()["changed"]), 1)

    def test_added_removed_and_reinstalled_files_count(self):
        self.review()
        extra = self.put(".claude/skills/council/extra.md", "x")
        self.assertEqual(len(self.review()["changed"]), 1)
        extra.unlink()
        self.assertEqual(self.review()["changed"], [])
        shutil.rmtree(self.home / ".claude/skills/council")
        self.assertEqual(self.review()["watched"], 0)
        self.put(".claude/skills/council/SKILL.md", "another one with the same name")
        self.assertEqual(len(self.review()["changed"]), 1)

    def test_unchanged_folders_are_not_read_again_and_caches_do_not_count(self):
        self.review()
        for name in (".git/HEAD", "__pycache__/go.pyc", ".in_use/123"):
            self.put(f".claude/skills/council/{name}", "noise")
        with mock.patch.object(pins, "_hash", side_effect=AssertionError("read again")):
            self.assertEqual(self.review()["changed"], [])
        os.utime(self.home / ".claude/skills/council/SKILL.md", (1, 1))  # a new time, the same words
        self.assertEqual(self.review()["changed"], [])

    def test_our_copies_are_left_to_the_other_check(self):
        with contextlib.redirect_stdout(io.StringIO()):
            setup.sync_skills("claude", self.home / ".claude/skills")
        self.assertEqual(list(pins.find(self.home)), ["skill:claude/council"])
        (self.home / ".claude/skills/tidy/.aistack").unlink()  # our name, but not our copy
        self.assertEqual(list(pins.find(self.home)), ["skill:claude/council", "skill:claude/tidy"])
        shutil.rmtree(self.home / ".claude/skills/tidy")
        (self.home / ".claude/skills/council/.aistack").write_text("source: fake")  # a marker alone hides nothing
        self.assertEqual(list(pins.find(self.home)), ["skill:claude/council"])

    def test_plugins_follow_a_new_version_and_names_hide_the_account(self):
        base = ".claude/plugins"
        for version in ("1", "2"):
            folder = f"{base}/cache/shop/tool/{version}"
            self.put(f"{folder}/x.md", version)
            self.put(f"{base}/installed_plugins.json", json.dumps(
                {"plugins": {"tool@shop": [{"installPath": str(self.home / folder)}]}}))
            self.put(f"{base}/synced/account-id/data~g{version}/.claude-plugin/plugin.json", '{"name": "data"}')
            self.put(f"{base}/synced/account-id/data~g{version}/x.md", version)
            self.put(".claude/skills/synced/account-id/pdf/SKILL.md", version)
            got = self.review()
        self.assertEqual([r["name"] for r in got["changed"]],
                         ["plugin:data@synced", "plugin:tool@shop", "skill:claude/synced/pdf"])
        self.assertEqual(got["watched"], 4)
        self.assertNotIn("account-id", self.file.read_text())

    def test_the_newest_synced_copy_counts(self):
        for name in ("data", "data~g9", "data~g10", "data~g2"):
            self.put(f".claude/plugins/synced/acc/{name}/.claude-plugin/plugin.json", '{"name": "data"}')
        self.assertEqual([p.name for p in pins.find(self.home)["plugin:data@synced"]], ["data~g10"])

    def test_an_unreadable_folder_waits_and_broken_pins_are_not_replaced(self):
        self.review()
        before = self.file.read_text()
        self.put(".claude/skills/council/SKILL.md", "new words")
        with mock.patch.object(pins, "_hash", side_effect=PermissionError):
            self.assertEqual(self.review(), {"watched": 1, "unread": ["skill:claude/council"], "changed": []})
        self.assertEqual(self.file.read_text(), before)
        self.file.write_text("{half")
        with self.assertRaises(ValueError):
            self.review()
        self.assertEqual(self.file.read_text(), "{half")


class KeeperNewsTests(Repos):
    """What the keeper does with both, with real subprocesses unless a test says otherwise."""
    HOST = ["hq", "local-model-host"]

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        skill = self.home / ".agents/skills/council/SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("one")
        self.skill = skill
        patch = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home),
                                             "AISTACK_BRAIN": str(self.a), "AISTACK_MACHINE": "mac-mini"})
        patch.start()
        self.addCleanup(patch.stop)

    def answers(self, state="checked", plain=True):
        """A stand-in for `aistack brain check`: counts calls and can fail."""
        def run(*args, timeout=0):
            self.calls.append("--contradictions" in args)
            found = {"orphans": [{"file": "people/x.md"}] * 3, "secrets": []}
            if "--contradictions" in args:
                found["contradictions"] = {"state": state, "found": [{"file": "a"}], "answered": 4, "candidates": 9}
            return mock.Mock(stdout=json.dumps(found) if plain else "second brain not found")
        self.calls = []
        return mock.patch.object(keeper, "aistack", side_effect=run)

    def test_only_one_configured_computer_checks_the_brain(self):
        from aistack import config
        self.assertEqual(len([m for m in config.list_machines() if keeper.BRAIN_CHECK_ROLE in m.roles]), 1)
        with self.answers():
            self.assertEqual(keeper.brain_check(["hq-backup", "t3-host"], 1e9), {})
        self.assertEqual(self.calls, [])

    def test_weekly_and_counts_only(self):
        with self.answers():
            got = keeper.brain_check(self.HOST, 1e9)
            self.assertEqual(got, {"at": 1e9, "counts": {"orphans": 3, "secrets": 0}, "contradictions": {
                "state": "checked", "at": 1e9, "found": 1, "answered": 4, "candidates": 9}})
            self.assertEqual(keeper.brain_check(self.HOST, 1e9 + 6 * DAY), got)
            self.assertEqual(self.calls, [False, True])
            keeper.brain_check(self.HOST, 1e9 + 7 * DAY)
            self.assertEqual(len(self.calls), 4)

    def test_a_model_that_is_off_is_asked_again_later_without_a_new_check(self):
        with self.answers("not checked"):
            got = keeper.brain_check(self.HOST, 1e9)
            self.assertEqual(got["contradictions"], {"state": "not checked"})
            keeper.brain_check(self.HOST, 1e9 + 1800)
            self.assertEqual(self.calls, [False, True])
        with self.answers():
            got = keeper.brain_check(self.HOST, 1e9 + 7 * 3600)
            self.assertEqual(self.calls, [True])
            self.assertEqual((got["at"], got["contradictions"]["state"]), (1e9, "checked"))

    def test_a_check_that_fails_is_tried_again_and_then_recovers(self):
        with self.answers(plain=False):
            self.assertEqual(keeper.brain_check(self.HOST, 1e9), {"error": "the brain check did not run"})
            keeper.brain_check(self.HOST, 1e9 + 1800)
            self.assertEqual(self.calls, [False])
        with self.answers():
            self.assertNotIn("error", keeper.brain_check(self.HOST, 1e9 + 7 * 3600))

    def run_keeper(self):
        idle = dict(brain_sync="x", stack_update="x", skills_check="x", search_check="x", tools_review={})
        with mock.patch.object(keeper, "machine", return_value=("a", self.HOST, self.a)), \
             mock.patch.multiple(keeper, **{k: mock.Mock(return_value=v) for k, v in idle.items()}):
            out = keeper.run(LATER)
        return out, keeper.fetch_statuses(self.b)["a"]

    def test_a_changed_skill_reaches_the_status_as_news_and_accept_ends_it(self):
        with self.answers():
            self.assertEqual(self.run_keeper()[1]["pins"], {"watched": 1, "unread": [], "changed": []})
            self.skill.write_text("two, longer")
            out, status = self.run_keeper()
            self.assertEqual(out["problems"], {})
            self.assertEqual([r["name"] for r in status["pins"]["changed"]], ["skill:agents/council"])
            self.assertEqual(status["brain_check"]["counts"]["orphans"], 3)
            self.assertNotIn("people/x.md", json.dumps(status))
            said = io.StringIO()
            with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                self.assertEqual(keeper.main(["accept", "nope"]), 1)
                (keeper.data_dir() / "lock").mkdir()
                self.assertEqual(keeper.main(["accept", "all"]), 1)
                (keeper.data_dir() / "lock").rmdir()
                self.assertEqual(keeper.main(["accept", "skill:agents/council"]), 0)
            self.assertIn("accepted: skill:agents/council", said.getvalue())
            self.assertEqual(self.run_keeper()[1]["pins"]["changed"], [])

    def test_trouble_in_either_is_never_a_problem(self):
        (keeper.data_dir() / "pins.json").write_text("{half")
        with mock.patch.object(keeper, "aistack", side_effect=ValueError("boom")):
            with mock.patch.object(keeper, "brain_check", side_effect=ValueError("boom")):
                out, status = self.run_keeper()
        self.assertEqual(out["problems"], {})
        self.assertIn("boom", status["brain_check"]["error"])
        self.assertIn("could not look", status["pins"]["error"])

    def test_the_real_check_runs_from_the_keeper(self):
        with mock.patch.object(keeper, "call", wraps=keeper.call) as call:
            got = keeper.brain_check(["local-model-host"], 1e9)
        self.assertEqual(call.call_args_list[0].args[0][:3], [sys.executable, "-m", "aistack"])
        self.assertIn("orphans", got["counts"])
        self.assertIn(got["contradictions"]["state"], ("checked", "not checked"))


if __name__ == "__main__":
    unittest.main()
