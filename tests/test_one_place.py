"""HQ watcher, spare queue, tidy, phone lock and workflow files."""

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from aistack import config, setup
from aistack.privacy import BLOCKED, CLOUD_OK, Rules

ROOT = config.REPO_ROOT
NOW = datetime(2026, 1, 10, 12, 0, tzinfo=timezone.utc)


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hq_watch, tidy = map(script, ("hq_watch", "tidy"))
POSIX = os.name != "nt"  # the queue locks with fcntl and runs on the Mac mini, with HQ
spare_queue = script("spare_queue") if POSIX else None
phone_lock = script("phone_lock")  # every computer: a phone can be plugged in anywhere


class TempHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        env = mock.patch.dict(os.environ, {"HQ_DIR": str(self.tmp), "AISTACK_PHONES": str(self.tmp / "phones")})
        env.start()
        self.addCleanup(env.stop)


class WatcherTests(TempHome):
    def setUp(self):
        super().setUp()
        self.threads = [{"threadId": "t1", "title": "Build", "status": "running"}]
        self.prs = [{"number": 1, "title": "A", "isDraft": True, "headRefOid": "a" * 40}]
        self.head = {"sha": "1" * 40}
        self.write(state="active", next="ship it")
        patch = mock.patch.object(hq_watch, "run_json", side_effect=self.fake)
        patch.start()
        self.addCleanup(patch.stop)
        disk = mock.patch.object(hq_watch.shutil, "disk_usage", side_effect=lambda _: mock.Mock(free=self.free))
        self.free = 50e9
        self.statuses = {}
        far = mock.patch.object(hq_watch.keeper, "fetch_statuses", side_effect=lambda _repo: self.statuses)
        far.start()
        self.addCleanup(far.stop)
        disk.start()
        self.addCleanup(disk.stop)

    def write(self, **extra):
        project = {"name": "App", "repo": "me/app", "places": [
            {"environmentId": "here", "projectId": "p1"}, {"environmentId": "far", "projectId": "p2"}]} | extra
        (self.tmp / "projects.json").write_text(json.dumps({"localEnvironmentId": "here", "projects": [project]}))

    def fake(self, cmd):
        if cmd[0] == "t3":
            self.assertIn("p1", cmd)  # never asks this computer about another one's project
            return self.threads
        return self.prs if cmd[1] == "pr" else self.head

    def look(self, at=1000.0, ack=True):
        out = hq_watch.check(at)["changed"]
        if ack:
            hq_watch.ack()
        return out

    def far(self, state, at=1000.0, **extra):
        self.statuses = {"laptop": {"environmentId": "far", "at": at, "chats": {
            "p2": [{"threadId": "t9", "title": "Far", "status": state}]}} | extra}

    def test_chats_on_another_computer_are_reported(self):
        self.look()
        self.far("completed")
        self.assertEqual(self.look(), [])  # the first look at a computer is not news
        self.far("running")
        self.look()
        self.far("failed")
        out = self.look()
        self.assertEqual(len(out), 1)
        self.assertIn("now failed [t9] on laptop", out[0])

    def test_an_old_status_from_another_computer_is_not_a_change(self):
        self.far("running")
        self.look()
        self.far("failed", at=1000.0)
        self.assertEqual(self.look(1000 + 4 * 3600), [])
        self.statuses = {}
        self.assertEqual(self.look(1000 + 4 * 3600), [])
        self.far("failed", at=20000.0)
        self.assertEqual(len([x for x in self.look(20000.0) if "t9" in x]), 1)

    def test_tools_review_reaches_hq_once_a_week_and_only_when_it_changed(self):
        self.look()
        self.far("running", tools={"at": 1, "rows": ["review mcp x"]})
        tools = lambda out: [x for x in out if x.startswith("Tools review")]  # noqa: E731
        self.assertEqual(len(tools(self.look(7e5))), 1)
        self.assertEqual(tools(self.look(7e5 + 8 * 86400)), [])
        self.far("running", tools={"at": 1, "rows": ["review mcp x", "review mcp y"]})
        self.assertEqual(tools(self.look(7e5 + 86400)), [])
        self.assertEqual(len(tools(self.look(7e5 + 9 * 86400))), 1)

    def test_first_look_and_no_change_are_silent(self):
        self.assertEqual(self.look(), [])
        self.assertEqual(self.look(2000), [])

    def test_finished_chat_and_new_pr_are_reported_once(self):
        self.look()
        self.threads[0]["status"] = "completed"
        self.prs.append({"number": 2, "title": "B", "isDraft": False, "headRefOid": "b" * 40})
        out = self.look()
        self.assertEqual(len(out), 2)
        self.assertIn("now completed [t1]", out[0])
        self.assertEqual(self.look(), [])

    def test_a_change_is_repeated_until_hq_was_told(self):
        self.look()
        self.threads[0]["status"] = "failed"
        self.assertEqual(len(self.look(ack=False)), 1)
        self.assertEqual(len(self.look()), 1)

    def test_an_outage_is_not_a_change(self):
        self.look()
        keep = self.threads, self.prs, self.head
        self.threads = self.prs = self.head = None
        self.assertEqual(self.look(), [])
        self.threads, self.prs, self.head = keep
        self.assertEqual(self.look(), [])

    def test_quiet_active_project_is_nudged_once(self):
        self.threads[0]["status"] = "completed"
        self.look(0.5)
        self.assertEqual(self.look(3600), [])
        self.assertIn("next step: ship it", self.look(4 * 3600)[0])
        self.assertEqual(self.look(9 * 3600), [])

    def test_done_project_is_never_nudged(self):
        self.write(state="done")
        self.threads[0]["status"] = "completed"
        self.look(1)
        self.assertEqual(self.look(90 * 3600), [])

    def test_low_disk_is_reported_once_with_a_gap(self):
        self.look()
        self.free = 9e9
        self.assertIn("9 GB free", self.look()[0])
        self.free = 11e9
        self.assertEqual(self.look(), [])
        self.free = 9e9
        self.assertEqual(self.look(), [])


def limits(used, hours_left, session=0, age=1):
    iso = lambda d: d.isoformat().replace("+00:00", "Z")
    return {"accounts": [{"driver": "claudeAgent", "limits": {"checkedAt": iso(NOW - timedelta(hours=age)), "windows": [
        {"id": "five_hour", "usedPercent": session, "resetsAt": iso(NOW + timedelta(hours=2)), "windowDurationMins": 300},
        {"id": "seven_day", "usedPercent": used, "resetsAt": iso(NOW + timedelta(hours=hours_left)),
         "windowDurationMins": 10080}]}}]}


@unittest.skipUnless(POSIX, "the spare queue runs only on HQ's Mac")
class QueueTests(TempHome):
    def tasks(self, *tasks):
        (self.tmp / "queue.json").write_text(json.dumps({"tasks": list(tasks)}))

    def test_when_to_run(self):
        cases = [  # used, hours left, session used, reading age, run?
            (60, 30, 0, 1, True), (96, 30, 0, 1, False), (60, 30, 80, 1, False), (60, 30, 0, 7, False),
            (20, 80, 0, 1, True), (45, 80, 0, 1, False), (0, 100, 0, 1, False), (10, -1, 0, 1, False)]
        for used, left, session, age, want in cases:
            with self.subTest(used=used, left=left, session=session, age=age):
                self.assertIs(spare_queue.decide(limits(used, left, session, age), NOW)[0], want)
        self.assertFalse(spare_queue.decide({"accounts": []}, NOW)[0])

    def test_only_auto_ok_tasks_run_and_only_once(self):
        self.tasks({"id": "a"}, {"id": "b", "auto_ok": "yes"}, {"id": "c", "auto_ok": True})
        self.assertEqual(spare_queue.claim(limits(10, 20), NOW)["task"]["id"], "c")
        self.assertFalse(spare_queue.claim(limits(10, 20), NOW)["run"])

    def test_stops_when_three_results_wait(self):
        self.tasks(*[{"id": str(i), "auto_ok": True, "status": "waiting"} for i in range(3)], {"id": "d", "auto_ok": True})
        self.assertFalse(spare_queue.claim(limits(10, 20), NOW)["run"])
        spare_queue.finish("0", "done", "kept")
        self.assertTrue(spare_queue.claim(limits(10, 20), NOW)["run"])


class TidyTests(TempHome):
    def make(self, rel, days):
        f = self.tmp / rel / "file"
        f.parent.mkdir(parents=True)
        f.write_text("x")
        for p in (f, f.parent):
            os.utime(p, (time.time() - days * 86400,) * 2)
        return f

    def test_only_old_cache_entries_go(self):
        old, new = self.make(".cache/pip/old", 30), self.make(".cache/pip/new", 1)
        project = self.make("my-project/build", 300)
        with mock.patch.object(tidy, "running", return_value=False):
            tidy.clean(self.tmp)
        self.assertEqual([old.exists(), new.exists(), project.exists()], [False, True, True])

    def test_new_file_deep_inside_keeps_the_entry(self):
        old = self.make(".cache/pip/old", 30)
        fresh = old.parent / "deep" / "f"
        fresh.parent.mkdir()
        fresh.write_text("x")
        os.utime(old.parent, (1, 1))
        with mock.patch.object(tidy, "running", return_value=False):
            tidy.clean(self.tmp)
        self.assertTrue(fresh.exists())

    def test_a_cache_stays_when_nobody_can_say_if_it_is_in_use(self):
        old = self.make(".cache/pip/old", 30)
        with mock.patch.object(tidy.shutil, "which", return_value=None):
            tidy.clean(self.tmp)
        self.assertTrue(old.exists())

    def test_links_and_caches_in_use_stay(self):
        target = self.make("precious", 30)
        (self.tmp / ".cache/pip").mkdir(parents=True)
        link = self.tmp / ".cache/pip/link"
        if POSIX:
            link.symlink_to(target.parent)
        else:  # a junction is the Windows link that needs no admin rights
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target.parent)], check=True, capture_output=True)
        with mock.patch.object(tidy, "running", return_value=False):
            tidy.clean(self.tmp)
        self.assertTrue(target.exists())
        old = self.make(".council/runs/old", 30)
        with mock.patch.object(tidy, "running", return_value=True):
            tidy.clean(self.tmp)
        self.assertTrue(old.exists())


class PhoneTests(TempHome):
    def test_one_agent_at_a_time(self):
        self.assertTrue(phone_lock.take("a32", "one")[0])
        self.assertFalse(phone_lock.take("a32", "two")[0])
        self.assertTrue(phone_lock.take("xr", "two")[0])
        self.assertFalse(phone_lock.free("a32", "two")[0])
        self.assertTrue(phone_lock.free("a32", "one")[0])
        self.assertTrue(phone_lock.take("a32", "two")[0])

    def test_a_dead_agents_lock_ends(self):
        phone_lock.take("a32", "one", minutes=-1)
        self.assertTrue(phone_lock.take("a32", "two")[0])

    def test_only_one_of_many_at_the_same_moment_gets_the_phone(self):
        tool = str(Path(phone_lock.__file__))
        runs = [subprocess.Popen([sys.executable, tool, "take", "a32", f"agent{i}"], stdout=subprocess.DEVNULL) for i in range(8)]
        self.assertEqual(sorted(r.wait() for r in runs), [0] + [1] * 7)


class SyncTests(TempHome):
    def test_plain_skill_never_replaces_someone_elses(self):
        (self.tmp / "s" / "hq").mkdir(parents=True)
        (self.tmp / "s" / "hq" / "SKILL.md").write_text("theirs")
        written = {p.name for p in setup.sync_skills("claude", self.tmp / "s")}
        self.assertEqual((self.tmp / "s/hq/SKILL.md").read_text(), "theirs")
        self.assertIn("review-gate", written)
        self.assertIn("review-gate", {p.name for p in setup.sync_skills("claude", self.tmp / "s")})

    def test_workflow_copy_keeps_a_backup(self):
        out = self.tmp / "w"
        self.assertEqual(len(setup.sync_workflows(out)), len(list(setup.WORKFLOWS_SRC.glob("*.ts"))))
        self.assertEqual(setup.sync_workflows(out), [])
        (out / "hq.ts").write_text("edited")
        setup.sync_workflows(out)
        self.assertEqual((out / "hq.ts.bak").read_text(), "edited")


class WorkflowFileTests(unittest.TestCase):
    def test_files_follow_the_t3_rules(self):
        names = []
        for f in setup.WORKFLOWS_SRC.glob("*.ts"):
            text = f.read_text()
            self.assertNotRegex(text, r'from "(?!node:)', f.name)
            names += re.findall(r'\bworkflow\(\s*"([^"]+)"', text)
        self.assertEqual(sorted(set(names)), ["board", "dns-mirror", "health", "hq-watch", "keeper", "keeper-alert", "needs-you", "server-watch", "spare-queue", "swarm", "tidy", "waiting"])

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_files_parse(self):
        code = ("import {stripTypeScriptTypes as s} from 'node:module'; import {readFileSync as r} from 'node:fs';"
                "import vm from 'node:vm'; for (const f of process.argv.slice(1)) {"
                "const js = s(r(f,'utf8')).replace(/^import .*$/gm,''); new vm.Script('(async()=>{'+js+'})')}")
        files = [str(f) for f in setup.WORKFLOWS_SRC.glob("*.ts")]
        r = subprocess.run(["node", "--input-type=module", "-e", code, *files], capture_output=True, text=True)
        if "ERR_NO_TYPESCRIPT" in r.stderr or ("stripTypeScriptTypes" in r.stderr and "not provide" in r.stderr):
            self.skipTest("this node cannot strip types")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])


class CardNumberTests(unittest.TestCase):
    def test_real_card_blocks_and_case_number_does_not(self):
        self.assertEqual(Rules().check_text("card 4111 1111 1111 1111").level, BLOCKED)
        self.assertEqual(Rules().check_text("case 4111111111111112").level, CLOUD_OK)
        self.assertEqual(Rules().check_text("case 4111111111111112, card 4111111111111111").level, BLOCKED)


if __name__ == "__main__":
    unittest.main()
