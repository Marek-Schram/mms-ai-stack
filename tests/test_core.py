"""Unit tests on the small fixture brain. Each test checks one rule."""

import unittest
from pathlib import Path

from aistack import config, trim
from aistack.brain import BrainIndex, build_context, parse_note
from aistack.privacy import BLOCKED, CLOUD_OK, LOCAL_ONLY, Rules, Verdict
from aistack.router import choose, guess_job_type
from aistack.usage import Ledger

from .helpers import FIXTURE_BRAIN, TempDataTest


class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.rules = Rules()

    def test_private_folder_is_local_only(self):
        self.assertEqual(self.rules.check_path("inbox/inbox.md").level, LOCAL_ONLY)
        self.assertEqual(self.rules.check_path("people/sam.md").level, LOCAL_ONLY)

    def test_frontmatter_private_is_local_only(self):
        self.assertEqual(self.rules.check_path("projects/x.md", {"private": "true"}).level, LOCAL_ONLY)

    def test_normal_project_is_cloud_ok(self):
        self.assertEqual(self.rules.check_path("projects/blocker.md").level, CLOUD_OK)

    def test_secret_blocks(self):
        for secret in ("sk-ant-" + "a" * 30, "AIza" + "b" * 35, "ghp_" + "c" * 36, "4111 1111 1111 1111"):
            with self.subTest(secret=secret[:6]):
                v = self.rules.check_text(f"my key is {secret}")
                self.assertEqual(v.level, BLOCKED)
                self.assertNotIn(secret, " ".join(v.reasons))  # never echo the secret

    def test_phone_and_dates_do_not_block(self):
        self.assertEqual(self.rules.check_text("call 618-555-0100 on 2026-12-21").level, CLOUD_OK)

    def test_merge_keeps_strictest(self):
        v = Verdict(CLOUD_OK).merge(Verdict(LOCAL_ONLY, ["x"])).merge(Verdict(CLOUD_OK))
        self.assertEqual(v.level, LOCAL_ONLY)


class BrainTests(TempDataTest):
    def test_parse_frontmatter_and_title(self):
        n = parse_note("projects/a.md", "---\ntitle: Hello\nprivate: true\n---\n# Other\nbody")
        self.assertEqual(n.title, "Hello")
        self.assertEqual(n.frontmatter["private"], "true")
        self.assertEqual(n.body.strip(), "# Other\nbody")

    def test_title_falls_back_to_heading_then_name(self):
        self.assertEqual(parse_note("a/b.md", "# Head\ntext").title, "Head")
        self.assertEqual(parse_note("a/b.md", "no heading").title, "b")

    def test_index_counts_every_note(self):
        idx = BrainIndex(FIXTURE_BRAIN, self.tmp / "b.db")
        stats = idx.refresh()
        expected = len(list(FIXTURE_BRAIN.rglob("*.md")))
        self.assertEqual(stats["total"], expected)
        self.assertEqual(idx.refresh()["added"], 0)  # second run changes nothing

    def test_search_finds_best_note(self):
        idx = BrainIndex(FIXTURE_BRAIN, self.tmp / "b.db")
        idx.refresh()
        self.assertEqual(idx.search("AFTAP liabilities")[0].path, "notes/pensions.md")

    def test_search_marks_privacy(self):
        idx = BrainIndex(FIXTURE_BRAIN, self.tmp / "b.db")
        idx.refresh()
        levels = {h.path: h.privacy for h in idx.search("pause card", limit=10)}
        self.assertEqual(levels["projects/secret-plan.md"], LOCAL_ONLY)
        self.assertEqual(levels["inbox/inbox.md"], LOCAL_ONLY)
        self.assertEqual(levels["projects/blocker.md"], CLOUD_OK)

    def test_removed_file_leaves_index(self):
        import shutil
        brain = self.tmp / "brain"
        shutil.copytree(FIXTURE_BRAIN, brain)
        idx = BrainIndex(brain, self.tmp / "b.db")
        idx.refresh()
        (brain / "notes" / "pensions.md").unlink()
        self.assertEqual(idx.refresh()["removed"], 1)
        self.assertEqual(idx.search("AFTAP"), [])

    def test_context_puts_core_first_and_reports_privacy(self):
        idx = BrainIndex(FIXTURE_BRAIN, self.tmp / "b.db")
        idx.refresh()
        pack = build_context(idx, "pause card pricing", k=3)
        self.assertEqual(pack.files[:3], ["core/me.md", "core/preferences.md", "core/now.md"])
        self.assertIn("projects/secret-plan.md", pack.files)
        self.assertEqual(pack.privacy.level, LOCAL_ONLY)

    def test_cloud_context_leaves_out_private_notes(self):
        idx = BrainIndex(FIXTURE_BRAIN, self.tmp / "b.db")
        idx.refresh()
        pack = build_context(idx, "pause card pricing", k=3, cloud_only=True)
        self.assertNotIn("projects/secret-plan.md", pack.files)
        self.assertNotIn("inbox/inbox.md", pack.files)
        self.assertEqual(pack.privacy.level, CLOUD_OK)

    def test_context_respects_budget(self):
        idx = BrainIndex(FIXTURE_BRAIN, self.tmp / "b.db")
        idx.refresh()
        self.assertLessEqual(build_context(idx, "beta", budget_chars=200).chars, 200)

    def test_empty_query_returns_nothing(self):
        idx = BrainIndex(FIXTURE_BRAIN, self.tmp / "b.db")
        idx.refresh()
        self.assertEqual(idx.search("  ? "), [])


class UsageTests(TempDataTest):
    def test_window_counts_only_recent_jobs(self):
        clock = Clock()
        led = Ledger(self.tmp / "u.db", now=clock)
        led.log("codex")
        clock.t += 6 * 3600
        led.log("codex")
        self.assertEqual(led.used("codex", 5), 1.0)

    def test_measured_cap_beats_estimate(self):
        led = Ledger(self.tmp / "u.db", now=Clock())
        spec = {"window_hours": 5, "cap_low": 17, "cap_source": "official-estimate"}
        self.assertEqual(led.status("codex", spec).cap_source, "official-estimate")
        for _ in range(30):
            led.log("codex")
        self.assertEqual(led.calibrate("codex", 5), 30)
        st = led.status("codex", spec)
        self.assertEqual((st.cap, st.cap_source), (30, "measured"))

    def test_calibrate_with_no_jobs_fails(self):
        with self.assertRaises(ValueError):
            Ledger(self.tmp / "u.db").calibrate("codex", 5)

    def test_plan_meter_report_counts_until_reset(self):
        clock = Clock()
        led = Ledger(self.tmp / "u.db", now=clock)
        led.report("gemini-agy", 96, hours_left=2)
        self.assertAlmostEqual(led.status("gemini-agy", {"window_hours": 5}).share, 0.96)
        clock.t += 3 * 3600
        self.assertIsNone(led.status("gemini-agy", {"window_hours": 5}).share)

    def test_higher_of_meter_and_ledger_wins(self):
        led = Ledger(self.tmp / "u.db", now=Clock())
        spec = {"window_hours": 5, "cap_low": 10}
        for _ in range(5):
            led.log("codex")
        led.report("codex", 20, hours_left=4)
        self.assertAlmostEqual(led.status("codex", spec).share, 0.5)

    def test_report_rejects_bad_percent(self):
        with self.assertRaises(ValueError):
            Ledger(self.tmp / "u.db").report("codex", 150, 1)

    def test_unknown_cap_has_no_share(self):
        led = Ledger(self.tmp / "u.db")
        self.assertIsNone(led.status("gemini-agy", {"window_hours": 5}).share)


class RouterTests(TempDataTest):
    def setUp(self):
        super().setUp()
        self.cfg = config.load_lanes()
        self.clock = Clock()
        self.led = Ledger(self.tmp / "u.db", now=self.clock)

    def tearDown(self):
        self.led.close()
        super().tearDown()

    def route(self, text, level=CLOUD_OK, **kw):
        return choose(text, self.cfg, self.led, Verdict(level), **kw)

    def test_code_job_goes_to_claude_code(self):
        self.assertEqual(self.route("fix this bug in the test").lane, "claude-code")

    def test_research_job_goes_to_gemini(self):
        self.assertEqual(self.route("research and compare sources").lane, "gemini-agy")

    def test_private_job_goes_local(self):
        d = self.route("summarize my notes", level=LOCAL_ONLY)
        self.assertEqual((d.lane, d.job_type), ("local-qwen", "private"))

    def test_private_job_waits_when_local_down(self):
        d = self.route("summarize", level=LOCAL_ONLY, up={"local-qwen": False})
        self.assertIsNone(d.lane)
        self.assertTrue(d.waiting)

    def test_blocked_goes_nowhere(self):
        self.assertIsNone(self.route("x", level=BLOCKED).lane)

    def test_full_lane_is_skipped(self):
        for _ in range(self.cfg["lanes"]["claude-code"]["cap_low"]):
            self.led.log("claude-code")
        d = self.route("fix this bug")
        self.assertNotEqual(d.lane, "claude-code")
        self.assertIn("claude-code", d.skipped)

    def test_lane_over_soft_limit_loses_to_fresh_lane(self):
        for _ in range(int(self.cfg["lanes"]["claude-code"]["cap_low"] * 0.89)):  # over soft, under hard
            self.led.log("claude-code")
        self.assertEqual(self.route("fix this bug").lane, "codex")

    def test_meter_report_over_hard_limit_skips_lane(self):
        self.led.report("gemini-agy", 97, hours_left=3)
        d = self.route("research and compare sources")
        self.assertNotEqual(d.lane, "gemini-agy")
        self.assertIn("gemini-agy", d.skipped)

    def test_disabled_and_banned_lanes_are_skipped(self):
        self.cfg["lanes"]["codex"]["terms"] = "banned"
        d = self.route("quick rename")
        self.assertEqual(d.skipped["codex"], "route not allowed by provider terms")
        self.assertIn("gemini-api", d.skipped)  # off by default

    def test_forced_lane_still_obeys_privacy(self):
        self.assertEqual(self.route("x", only="codex").lane, "codex")
        d = self.route("x", level=LOCAL_ONLY, only="codex")
        self.assertIsNone(d.lane)
        self.assertTrue(d.waiting)

    def test_guess_job_type(self):
        kw = self.cfg["router"]["keywords"]
        self.assertEqual(guess_job_type("Summarize this", kw), "summary")
        self.assertEqual(guess_job_type("something else", kw), "code")


class TrimTests(unittest.TestCase):
    def test_drops_tags_dupes_and_spaces(self):
        src = "# T\nA line here [src: x | stated]\nA line here\n\n\n\nB    c\n"
        self.assertEqual(trim.trim(src), "# T\nA line here\n\nB c\n")

    def test_keeps_repeated_headings_and_short_lines(self):
        src = "## A\nok\n## A\nok\n"
        self.assertEqual(trim.trim(src), src)

    def test_stats(self):
        self.assertEqual(trim.stats("x" * 400, "x" * 100)["saved_pct"], 75.0)


if __name__ == "__main__":
    unittest.main()
