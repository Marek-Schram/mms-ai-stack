"""Dated notes, the decision log, the health check and the live note list. Made-up brain only."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from aistack import cli, notes, upkeep
from aistack.mcp import Server

from .helpers import FIXTURE_BRAIN, TempDataTest

DAY = date(2026, 6, 30)
LOG = ("# Decision log\nNewest first. Never delete.\n\n"
       "- 2026-05-02: Use tabs. Reason: taste. [src: cli | stated]\n"
       "- 2026-05: Ship on Friday. [src: cli 2026-05-01 | stated]\n"
       "- 2026-04-01: Ship the red one. [src: cli | inferred] (replaced 2026-05-01)\n")
FAKE_KEY = "sk-ant-" + "a" * 30


class BrainCopy(TempDataTest):
    def setUp(self):
        super().setUp()
        self.brain = self.tmp / "brain"
        shutil.copytree(FIXTURE_BRAIN, self.brain)
        os.environ["AISTACK_BRAIN"] = str(self.brain)
        self.log = self.put("decisions/log.md", LOG)

    def put(self, rel, text):
        path = self.brain / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main(list(args))
        return code, out.getvalue()


class DatedNoteTests(BrainCopy):
    def test_new_line_has_date_and_old_lines_stay(self):
        box = self.put("inbox/inbox.md", "# Inbox\n- Old fact [src: cli | stated]\n")
        ok, _ = notes.add_note(self.brain, "New fact", "cli", False, today=DAY)
        self.assertTrue(ok)
        self.assertEqual(box.read_text(), "# Inbox\n- Old fact [src: cli | stated]\n"
                                          "- New fact [src: cli 2026-06-30 | inferred]\n")

    def test_duplicate_matches_tags_with_and_without_a_date(self):
        box = self.put("inbox/inbox.md", "- Old fact [src: cli | stated]\n- Dated fact [src: cli 2026-01-01 | stated]\n")
        before = box.read_text()
        for text in ("old FACT", "Dated fact"):
            self.assertEqual(notes.add_note(self.brain, text, "hermes", True, today=DAY), (False, "already in the file"))
        self.assertEqual(box.read_text(), before)


class DecisionTests(BrainCopy):
    def decide(self, text="Use spaces. Reason: team.", **kw):
        return notes.add_decision(self.brain, text, "cli", True, today=DAY, **kw)

    def test_goes_above_first_dated_line_under_the_header(self):
        self.assertTrue(self.decide()[0])
        new = "- 2026-06-30: Use spaces. Reason: team. [src: cli 2026-06-30 | stated]\n"
        self.assertEqual(self.log.read_text(), LOG.replace("- 2026-05-02", new + "- 2026-05-02", 1))

    def test_replaces_marks_one_line_and_keeps_its_words(self):
        ok, why = self.decide(replaces="use TABS")
        self.assertTrue(ok, why)
        old = "- 2026-05-02: Use tabs. Reason: taste. [src: cli | stated]"
        self.assertIn(old + " (replaced 2026-06-30)\n", self.log.read_text())
        self.assertEqual(self.log.read_text().count("\n"), LOG.count("\n") + 1)

    def test_replaces_ignores_lines_already_replaced(self):
        self.assertTrue(self.decide(replaces="Ship")[0])  # two lines say Ship, one is replaced
        self.assertIn("2026-05-01 | stated] (replaced 2026-06-30)", self.log.read_text())
        self.assertEqual(self.log.read_text().count("(replaced 2026-05-01)"), 1)

    def test_zero_or_many_matches_write_nothing(self):
        for words, count in (("no such words", 0), ("2026-05", 2), ("red one", 0), ("Newest first", 0)):
            ok, why = self.decide(replaces=words)
            self.assertFalse(ok)
            self.assertIn(f"matches {count} ", why)
            self.assertEqual(self.log.read_text(), LOG)

    def test_duplicate_secret_and_typed_date(self):
        self.assertFalse(self.decide("use tabs. reason: taste.")[0])
        self.assertFalse(self.decide("key " + FAKE_KEY)[0])
        self.assertEqual(self.log.read_text(), LOG)
        self.assertTrue(self.decide("2026-06-30: Ship the red one.")[0])  # replaced before, so allowed again
        self.assertIn("- 2026-06-30: Ship the red one. [", self.log.read_text())

    def test_front_matter_crlf_odd_bytes_and_mode_survive(self):
        raw = b"---\r\ntags:\r\n- 2026-01\r\n---\r\n# Log\r\n\r\n- 2026-05-02: caf\xe9. [src: cli | stated]"
        self.log.write_bytes(raw)
        os.chmod(self.log, 0o640)
        self.assertTrue(self.decide()[0])
        head, tail = raw.split(b"- 2026-05-02")
        self.assertEqual(self.log.read_bytes(), head + b"- 2026-06-30: Use spaces. Reason: team. "
                         b"[src: cli 2026-06-30 | stated]\r\n- 2026-05-02" + tail)
        if os.name == "posix":
            self.assertEqual(self.log.stat().st_mode & 0o777, 0o640)

    def test_missing_or_empty_log_gets_a_header(self):
        self.log.unlink()
        self.assertFalse(self.decide(replaces="x")[0])
        self.assertFalse(self.log.exists())
        self.assertTrue(self.decide()[0])
        self.assertRegex(self.log.read_text(), r"\A# Decision log\n(.+\n)+\n- 2026-06-30: Use spaces")

    def test_failed_swap_keeps_the_file_and_leaves_no_temp(self):
        with mock.patch.object(notes.os, "replace", side_effect=OSError("disk")):
            self.assertFalse(self.decide()[0])
        self.assertEqual(self.log.read_text(), LOG)
        self.assertEqual(os.listdir(self.log.parent), ["log.md"])

    def test_change_by_a_program_without_the_lock_is_kept(self):
        real, other = os.fsync, "- 2026-06-29: Pulled from git.\n"

        def pull_once(fd):
            real(fd)
            if other not in self.log.read_text():
                self.log.write_text(LOG + other)
        with mock.patch.object(notes.os, "fsync", pull_once):
            self.assertTrue(self.decide()[0])
        self.assertIn(other, self.log.read_text())
        self.assertIn("Use spaces", self.log.read_text())

    def test_cli_and_mcp_pass_kind_and_replaces(self):
        code, out = self.run_cli("note", "Use spaces.", "--kind", "decision", "--replaces", "Use tabs", "--stated")
        self.assertEqual((code, out), (0, "added to decisions/log.md, 1 old decision marked replaced\n"))
        srv = Server(src="test")
        self.assertIn("decisions", srv.t_note({"text": "Go blue.", "stated": True, "kind": "decision",
                                               "replaces": "Use spaces"})["where"])
        self.assertEqual(self.log.read_text().count(f"(replaced {date.today()})"), 2)
        self.assertIn("inbox", srv.t_note({"text": "A plain fact.", "stated": True})["where"])

    def test_wrong_mix_of_options_is_refused(self):
        for args in (["--replaces", "Use tabs"], ["--kind", "decision", "--file", "core/me.md"]):
            self.assertEqual(self.run_cli("note", "Some text", *args)[0], 1)
        self.assertFalse(notes.save(self.brain, "x", "cli", True, kind="wish")[0])
        self.assertEqual(self.log.read_text(), LOG)


WRITER = """
import sys
from pathlib import Path
from aistack import notes
if sys.argv[3] == "nofcntl":
    notes.fcntl = None
notes.LOCK_SECONDS = 60
sys.stdin.readline()  # all writers start together
for i in range(15):
    for add in (notes.add_note, notes.add_decision):
        ok, why = add(Path(sys.argv[1]), f"writer {sys.argv[2]} line {i}", "cli", True)
        assert ok, why
"""


class TwoWriterTests(BrainCopy):
    def race(self, mode):
        root = Path(__file__).resolve().parent.parent
        procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(self.brain), str(w), mode], cwd=root, text=True,
                                  stdin=subprocess.PIPE, stderr=subprocess.PIPE) for w in range(4)]
        for p in procs:
            p.stdin.write("go\n")
            p.stdin.flush()
        for p in procs:
            self.assertEqual(p.communicate(timeout=120)[1], "")
            self.assertEqual(p.returncode, 0)
        for rel in (notes.INBOX, notes.DECISIONS):
            text = (self.brain / rel).read_text()
            for w in range(4):
                for i in range(15):
                    self.assertEqual(text.count(f"writer {w} line {i} ["), 1, (rel, w, i))
        self.assertTrue(self.log.read_text().endswith(LOG.split("\n\n")[1]))
        self.assertEqual(os.listdir(self.log.parent), ["log.md"])

    def test_parallel_processes_lose_no_line(self):
        self.race("lock")

    def test_a_note_open_in_another_program_is_tried_again(self):
        real, calls = os.replace, []

        def busy(src, dst):
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError(5, "Access is denied")
            return real(src, dst)
        with mock.patch.object(notes.os, "replace", side_effect=busy):
            ok, why = notes.add_note(self.brain, "Likes tea", "cli", True)
        self.assertEqual((ok, len(calls)), (True, 3), why)
        self.assertEqual((self.brain / "inbox/inbox.md").read_text(encoding="utf-8").count("Likes tea"), 1)

    def test_a_lock_left_by_a_crash_does_not_block_for_ever(self):
        with mock.patch.object(notes, "fcntl", None), mock.patch.object(notes, "LOCK_SECONDS", 0.05):
            lock = notes.config.data_dir() / "brain-write.lock"
            lock.touch()
            os.utime(lock, (1, 1))
            ok, why = notes.add_note(self.brain, "after the crash", "cli", True)
            self.assertTrue(ok, why)
            self.assertFalse(lock.exists())

    def test_parallel_processes_lose_no_line_without_fcntl(self):
        self.race("nofcntl")

    def test_held_lock_gives_a_clear_no(self):
        with mock.patch.object(notes, "fcntl", None), mock.patch.object(notes, "LOCK_SECONDS", 0.05):
            with notes._lock(self.brain):
                ok, why = notes.add_note(self.brain, "late", "cli", True)
            self.assertFalse(ok)
            self.assertIn("brain-write.lock", why)
            self.assertTrue(notes.add_note(self.brain, "late", "cli", True)[0])


class CheckTests(BrainCopy):
    def found(self, kind):
        return [(f.file, f.line, f.note) for f in upkeep.check(self.brain, today=DAY)[kind]]

    def test_broken_links(self):
        self.put("projects/links.md", "[ok](blocker.md#top) [web](https://x.test/a.md) [gone](old%20plan.md)\n"
                                      "See core/me.md, core/gone.md and `notes/<name>.md`.\n"
                                      "Other repo: docs/design.md, README.md, ~/core/home.md\n"
                                      "```\n[x](in-a-code-block.md)\n```\n[[me]] [[nobody]]\n")
        self.put("projects/_index.md", "| a | blocker.md |\n| b | missing.md |\n")
        self.put("inbox/raw/export.md", "core/gone.md\n")
        self.put("people/sam.md", "See notes/private-topic.md\n")
        self.assertEqual(self.found("broken-links"), [
            ("people/sam.md", 1, ""), ("projects/_index.md", 2, "no file missing.md"),
            ("projects/links.md", 1, "no file old plan.md"), ("projects/links.md", 2, "no file core/gone.md"),
            ("projects/links.md", 7, "no file nobody")])

    def test_orphans_and_private_links(self):
        self.put("notes/alone.md", "# Alone\nI name myself: notes/alone.md\n")
        self.put("people/sam.md", "# Sam\n")
        self.put("notes/team.md", "Ask people/sam.md\n")
        self.put("README.md", "notes/team.md people/sam.md\n")
        orphans = [f for f, _, _ in self.found("orphans")]
        self.assertIn("notes/alone.md", orphans)
        self.assertNotIn("notes/team.md", orphans)
        self.assertNotIn("README.md", orphans)
        self.assertEqual(self.found("private-links"), [("notes/team.md", 1, "links people/sam.md")])

    def test_duplicates_ignore_the_tag(self):
        self.put("notes/a.md", "- Likes the window seat on trains. [src: cli | stated]\n- Short one\n")
        self.put("notes/b.md", "x\n- likes the window seat on trains. [src: mcp 2026-06-01 | inferred]\n- Short one\n")
        self.assertEqual(self.found("duplicates"), [("notes/a.md", 1, "also in notes/b.md:2")])

    def test_old_inbox_uses_the_lines_own_date(self):
        self.put("inbox/inbox.md", "- 2026-06-01: old\n- 2026-06-16: 14 days\n- no date\n"
                                   "- tag date [src: cli 2026-06-15 | stated]\n- about 2026-01-01 [src: cli | stated]\n")
        self.assertEqual(self.found("old-inbox"), [("inbox/inbox.md", 1, "29 days old"), ("inbox/inbox.md", 4, "15 days old")])

    def test_stale_now(self):
        self.put("core/now.md", "# Now (this week)\nUpdated: 2026-04-01\n")
        self.put("projects/a.md", "- 2026-04-01: on it now\n- 2026-04-01, checked 2026-06-20: on it now\n"
                                  "- 2026-04-01: known\n- on it now\n- 2026-05-01: today\n")
        self.put("notes/a.md", "- 2026-04-01: on it now\n")
        self.assertEqual(self.found("stale-now"), [("core/now.md", 1, '"now", dated 2026-04-01'),
                                                   ("projects/a.md", 1, '"now", dated 2026-04-01')])

    def test_secret_shows_place_only(self):
        self.put("notes/a.md", f"fine\nkey {FAKE_KEY}\n")
        self.put("pointers/tool.json", f'{{"key": "{FAKE_KEY}"}}\n')
        self.assertEqual([x[:2] for x in self.found("secrets")], [("notes/a.md", 2), ("pointers/tool.json", 1)])
        for args in (["brain", "check"], ["brain", "check", "--json"]):
            code, out = self.run_cli(*args)
            self.assertEqual(code, 0)
            self.assertIn("notes/a.md", out)
            self.assertNotIn("aaaa", out)

    def test_text_is_capped_json_is_not_and_nothing_changes(self):
        for i in range(13):
            self.put(f"notes/n{i:02}.md", "# N\n")
        snap = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.brain.rglob("*") if p.is_file()}
        _, text = self.run_cli("brain", "check")
        _, raw = self.run_cli("brain", "check", "--json")
        self.run_cli("brain", "list")
        orphans = json.loads(raw)["orphans"]
        self.assertGreaterEqual(len(orphans), 13)
        block = text.split(upkeep.KINDS["orphans"])[1]
        self.assertEqual(block.count(".md:"), 10)
        self.assertIn(f"{len(orphans) - 10} more", block)
        self.assertEqual(snap, {p: (p.read_bytes(), p.stat().st_mtime_ns)
                                for p in self.brain.rglob("*") if p.is_file()})


class ListTests(BrainCopy):
    def test_lists_live_with_git_dates_and_hides_private_titles(self):
        env = dict(os.environ, GIT_COMMITTER_DATE="2026-02-03T12:00:00Z", GIT_AUTHOR_DATE="2026-02-03T12:00:00Z")
        name = "notes/caf\u00e9 x.md"
        self.put(name, "# Coffee\n")
        self.put("people/sam.md", "# Sam likes tea\n")
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@t.test", "-c", "commit.gpgsign=false", "-C", str(self.brain)]
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "x"]):
            subprocess.run(git + args, check=True, env=env)
        self.put("notes/new.md", "# New\n")
        code, raw = self.run_cli("brain", "list", "--json")
        rows = {r["path"]: r for r in json.loads(raw)}
        self.assertEqual(code, 0)
        self.assertEqual(rows[name], {"path": name, "title": "Coffee", "privacy": "cloud-ok", "changed": "2026-02-03"})
        self.assertIsNone(rows["notes/new.md"]["changed"])
        _, text = self.run_cli("brain", "list")
        self.assertEqual(len(text.splitlines()), len(rows))
        self.assertIn("people/sam.md  (private)  [local-only]  2026-02-03", text)
        self.assertNotIn("likes tea", text + raw)

    def test_works_without_git(self):
        with mock.patch.object(upkeep.subprocess, "run", side_effect=FileNotFoundError):
            self.assertTrue(all(r["changed"] is None for r in upkeep.list_notes(self.brain)))

    def test_missing_brain_says_so(self):
        os.environ["AISTACK_BRAIN"] = str(self.tmp / "nope")
        for action in ("check", "list"):
            code, out = self.run_cli("brain", action)
            self.assertEqual(code, 1)
            self.assertIn("not found", out)


if __name__ == "__main__":
    unittest.main()
