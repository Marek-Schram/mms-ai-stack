"""Lesson reviews and app map checks: what the watcher adds to a report, and when."""

import json
import unittest

from aistack import config
from tests.test_one_place import TempHome, hq_watch, mock

DAY = 86400
T0 = 10 * DAY
LUCKY = "chat-9"  # its hash is in the 1 in 5
PLAIN = "chat-1"  # its hash is not


class ReviewBase(TempHome):
    def setUp(self):
        super().setUp()
        self.threads, self.statuses, self.calls = [], {}, []
        self.head, self.repo, self.files = "1" * 40, {"map": None, "last": None}, []
        for target, name, fake in (
                (hq_watch, "run_json", self.fake),
                (hq_watch.shutil, "disk_usage", lambda _: mock.Mock(free=50e9)),
                (hq_watch.keeper, "fetch_statuses", lambda _repo: self.statuses)):
            patch = mock.patch.object(target, name, side_effect=fake)
            patch.start()
            self.addCleanup(patch.stop)
        (self.tmp / "projects.json").write_text(json.dumps({"localEnvironmentId": "here", "projects": [
            {"name": "App", "repo": "me/app", "state": "done", "places": [
                {"environmentId": "here", "projectId": "p1"}, {"environmentId": "far", "projectId": "p2"}]}]}))

    def fake(self, cmd):
        if cmd[0] == "t3":
            return self.threads
        if cmd[1] == "pr":
            return []
        if cmd[2] == "graphql":
            self.calls.append("graphql")
            return self.repo and {"data": {"repository": self.repo}}
        if "/compare/" in cmd[2]:
            self.calls.append(cmd[2])
            return self.files
        return {"sha": self.head}

    def chats(self, state, *ids, **extra):
        old = [t for t in self.threads if t["threadId"] not in ids]
        self.threads = old + [{"threadId": i, "title": i, "status": state} | extra for i in ids]

    def far(self, state, at):
        self.statuses = {"laptop": {"environmentId": "far", "at": at, "chats": {
            "p2": [{"threadId": "t9", "title": "Far", "status": state}]}}}

    def look(self, at, ack=True):
        out = hq_watch.check(at)["changed"]
        if ack:
            hq_watch.ack()
        return out

    def only(self, word, at, ack=True):
        return [x for x in self.look(at, ack) if word in x]

    def lessons(self, at, ack=True):
        return self.only("Lesson review:", at, ack)


class LessonTests(ReviewBase):
    def test_failed_is_picked_and_others_by_a_repeatable_one_in_five(self):
        self.chats("running", "bad", LUCKY, PLAIN)
        self.assertEqual(self.lessons(T0), [])
        self.chats("completed", PLAIN)
        self.assertEqual(self.lessons(T0 + 1), [])
        self.chats("completed", LUCKY)
        self.assertIn(f"[{LUCKY}]", self.lessons(T0 + 2)[0])
        self.chats("failed", "bad")
        self.assertIn("[bad]", self.lessons(T0 + 2 + DAY)[0])
        picked = sum(hq_watch.hq_review.sampled(f"id{i}") for i in range(1000))
        self.assertTrue(150 < picked < 250, picked)

    def test_one_a_day_failed_first_and_the_rest_waits(self):
        self.chats("running", LUCKY, "bad1", "bad2")
        self.look(T0)
        self.chats("completed", LUCKY)
        self.chats("failed", "bad1", "bad2")
        first = self.lessons(T0 + 1)
        self.assertEqual(len(first), 1)
        self.assertIn("[bad1]", first[0])
        self.assertIn("2 more wait", first[0])
        self.chats("running", "new")
        self.chats("waiting", "new", waitingForInput=True)
        self.assertEqual(self.lessons(T0 + 2), [])  # a change, but the day is not over
        self.assertEqual(self.look(T0 + 2 * DAY), [])  # the day is over, but nothing else to say: HQ sleeps
        self.chats("completed", "new")
        self.assertIn("[bad2]", self.lessons(T0 + 2 * DAY + 1)[0])
        self.chats("running", "new")
        self.assertIn(f"[{LUCKY}]", self.lessons(T0 + 4 * DAY)[0])

    def test_a_chat_is_never_picked_twice(self):
        self.chats("running", "bad")
        self.look(T0)
        self.chats("failed", "bad")
        self.assertEqual(len(self.lessons(T0 + 1)), 1)
        self.chats("running", "bad")
        self.look(T0 + 2 * DAY)
        self.chats("failed", "bad")
        self.assertEqual(self.lessons(T0 + 3 * DAY), [])

    def test_a_pick_is_repeated_until_hq_was_told(self):
        self.chats("running", "bad")
        self.look(T0)
        self.chats("failed", "bad")
        self.assertEqual(len(self.lessons(T0 + 1, ack=False)), 1)
        self.assertEqual(len(self.lessons(T0 + 2)), 1)

    def test_a_chat_settled_between_two_looks_still_counts(self):
        self.chats("running", "bad", "other")
        self.chats("failed", "old", settled=True)
        self.look(T0)
        self.chats("failed", "bad", settled=True)
        self.assertEqual(self.look(T0 + 1), [])  # settled is not news, so it waits for a ride
        self.chats("completed", "other")
        out = self.lessons(T0 + 2)
        self.assertIn("[bad]", out[0])
        self.assertNotIn("more wait", out[0])  # "old" was settled before the watcher knew it

    def test_chats_on_another_computer_count_but_not_at_the_first_look(self):
        self.look(T0)
        self.far("failed", T0 + 1)
        self.assertEqual(self.lessons(T0 + 1), [])
        self.far("running", T0 + 2)
        self.look(T0 + 2)
        self.far("failed", T0 + 3)
        self.assertIn("[t9] on laptop", self.lessons(T0 + 3)[0])


class MapTests(ReviewBase):
    def maps(self, at, ack=True):
        return self.only("app map", at, ack)

    def push(self, n, commit="abc1234", files=()):
        self.head, self.files = str(n) * 40, list(files)
        last = {"text": json.dumps({"commit": commit, "date": "2026-01-01"})} if commit else None
        self.repo = {"map": {"__typename": "Tree"}, "last": last}

    def test_changed_screens_are_reported_once_a_week(self):
        self.look(T0)
        self.push(2, files=["src/HomeScreen.kt", "README.md"])
        out = self.maps(T0 + 1)
        self.assertIn("src/HomeScreen.kt", out[0])
        self.assertIn("compare/abc1234...", self.calls[-1])
        self.push(3, files=["src/HomeScreen.kt"])
        self.assertEqual(self.maps(T0 + 2 * DAY), [])
        self.chats("failed", "x")  # main did not move again, but the last move is still unread
        self.assertEqual(len(self.maps(T0 + 8 * DAY)), 1)

    def test_no_map_or_no_screen_change_is_silent_and_asks_github_once(self):
        self.look(T0)
        self.head = "2" * 40
        self.assertEqual(self.maps(T0 + 1), [])
        self.push(3, files=["src/router.py", "docs/page.html", "tests/HomeScreenTest.kt"])
        self.assertEqual(self.maps(T0 + 2), [])
        self.calls.clear()
        self.chats("failed", "x")
        self.assertEqual(self.maps(T0 + 3), [])
        self.assertEqual(self.calls, [])

    def test_nothing_else_to_say_means_no_github_call(self):
        self.look(T0)
        self.look(T0 + 1)
        self.assertEqual(self.calls, [])

    def test_a_map_without_a_usable_record_is_due(self):
        for n, commit in ((2, None), (3, "../../evil")):
            with self.subTest(commit=commit):
                self.look(T0 + n * 8 * DAY)
                self.push(n, commit)
                self.assertIn("no record", self.maps(T0 + n * 8 * DAY + 1)[0])
                self.assertEqual([c for c in self.calls if "compare" in c], [])

    def test_an_outage_is_tried_again_and_hq_hears_it_once(self):
        self.look(T0)
        self.push(2, files=["a/Home.vue"])
        good, self.repo = self.repo, None
        self.assertEqual(self.maps(T0 + 1), [])
        self.repo = good
        self.chats("failed", "x")
        self.assertEqual(len(self.maps(T0 + 2, ack=False)), 1)
        self.assertEqual(len(self.maps(T0 + 3)), 1)
        self.chats("failed", "y")
        self.assertEqual(self.maps(T0 + 4), [])

    def test_screen_rule(self):
        rule = hq_watch.hq_review.is_screen
        for path in ("a/Home.tsx", "popup/popup.js", "app/ui/Theme.kt", "iOS/HomeView.swift", "res/layout/main.xml"):
            self.assertTrue(rule(path), path)
        for path in ("a/preview.js", "src/ReviewStore.kt", "api/build.ts", "docs/app.css", "tests/ui/home.js"):
            self.assertFalse(rule(path), path)


class NewsTests(ReviewBase):
    """Changed skills and plugins, and the weekly brain check, as other computers report them."""

    def news(self, **status):
        self.statuses = {"laptop": {"environmentId": "far", "at": T0, "chats": {}} | status}
        self.head = str(int(self.head[0]) + 1) * 40  # other news, so these lines may ride along

    def test_a_changed_skill_is_told_once_per_version(self):
        row = {"name": "council", "old": "aaaa", "new": "bbbb", "since": T0}
        self.look(T0)
        self.news(pins={"changed": [row]})
        line, = self.only("council", T0 + 1)
        self.assertIn("laptop", line)
        self.assertIn(f'"{hq_watch.hq_review.CHANGED_SECTION}"', line)
        self.news(pins={"changed": [row]})
        self.assertEqual(self.only("council", T0 + 2), [])
        self.news(pins={"changed": [row | {"new": "cccc"}]})
        self.assertEqual(len(self.only("council", T0 + 3)), 1)

    def test_it_never_wakes_hq_alone_and_is_not_lost_without_ack(self):
        self.look(T0)
        self.news(pins={"changed": [{"name": "council", "old": "a", "new": "b", "since": T0}]})
        self.assertEqual(len(self.only("council", T0 + 1, ack=False)), 1)
        self.assertEqual(len(self.only("council", T0 + 2)), 1)
        self.statuses["laptop"]["pins"]["changed"][0]["new"] = "c"
        self.assertEqual(self.look(T0 + 3), [])

    def test_brain_check_is_told_when_its_numbers_change(self):
        self.look(T0)
        found = {"at": T0, "counts": {"orphans": 4, "secrets": 0}, "contradictions": {"state": "not checked"}}
        self.news(brain_check=found)
        line, = self.only("Brain check", T0 + 1)
        self.assertIn("4 orphans", line)
        self.assertNotIn("secrets", line)
        self.assertIn("contradictions not checked", line)
        self.news(brain_check=found | {"at": T0 + 7 * DAY})
        self.assertEqual(self.only("Brain check", T0 + 7 * DAY), [])
        self.news(brain_check=found | {"contradictions": {"state": "partly", "found": 2}})
        self.assertIn("2 possible contradictions", self.only("Brain check", T0 + 8 * DAY)[0])

    def test_a_failed_look_at_the_pins_does_not_repeat_old_news(self):
        row = {"name": "council", "old": "a", "new": "b", "since": T0}
        self.look(T0)
        for n, pins, lines in ((1, {"changed": [row]}, 1), (2, {"error": "x"}, 0), (3, {"changed": [], "unread": ["council"]}, 0),
                               (3.5, {"changed": [row]}, 0),
                               (4, {"changed": []}, 0), (5, {"changed": [row]}, 1)):
            self.news(pins=pins)
            self.assertEqual(len(self.only("council", T0 + n)), lines, n)

    def test_low_disk_is_told_when_every_project_is_paused(self):
        (self.tmp / "projects.json").write_text('{"projects": [{"name": "App", "state": "paused"}]}')
        with mock.patch.object(hq_watch.shutil, "disk_usage", lambda _: mock.Mock(free=5e9)):
            self.assertIn("5 GB free", self.look(T0)[0])

    def test_a_clean_brain_and_a_broken_status_say_nothing(self):
        self.look(T0)
        self.news(brain_check={"counts": {"orphans": 0}, "contradictions": {"state": "checked", "found": 0}},
                  pins={"error": "x"})
        self.assertEqual([x for x in self.look(T0 + 1) if "Brain" in x or "changed:" in x], [])


class OutageTests(unittest.TestCase):
    def test_half_an_answer_from_github_is_an_outage(self):
        for found in ({"map": None, "last": None}, {"map": {"x": 1}, "last": None}):
            reply = {"data": {"repository": found}, "errors": [{"message": "x"}]}
            self.assertEqual(hq_watch.hq_review.map_line("App", "me/app", "b" * 40, {}, T0, lambda _: reply), ("", {}))

    def test_a_compare_outage_is_tried_again_and_a_lost_commit_is_told(self):
        def run(cmd):
            text = json.dumps({"commit": "a" * 40})
            return {"data": {"repository": {"map": {}, "last": {"text": text}} | {"map": {"x": 1}}}} if "graphql" in cmd else None
        state = {}
        for expected in (False, False, True):
            line, state = hq_watch.hq_review.map_line("App", "me/app", "b" * 40, state, T0, run)
            self.assertEqual(bool(line), expected)
        self.assertEqual(state, {"head": "b" * 40, "at": T0})


class SkillTests(unittest.TestCase):
    def test_hq_has_the_sections_and_files_the_watcher_names(self):
        text = (config.REPO_ROOT / "skills/hq/SKILL.md").read_text()
        for title in (hq_watch.hq_review.LESSON_SECTION, hq_watch.hq_review.MAP_SECTION,
                      hq_watch.hq_review.CHANGED_SECTION, hq_watch.hq_review.BRAIN_SECTION):
            self.assertIn(f"\n## {title}\n", text)
        path = "skills/lock-lesson/SKILL.md"
        self.assertIn(f"~/mms-ai-stack/{path}", text)
        self.assertIn("disable-model-invocation: true", (config.REPO_ROOT / path).read_text())


if __name__ == "__main__":
    unittest.main()
