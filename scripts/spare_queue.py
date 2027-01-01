#!/usr/bin/env python3
"""Decide when spare Claude usage may run a queued task, and keep ~/hq/queue.json. No AI.

  spare_queue.py claim [--limits FILE]   print {"run": bool, "why": str, "task": {...}}
  spare_queue.py finish ID STATUS NOTE   STATUS: waiting (result to review), done, ready or failed

A task runs only when Marek marked it "auto_ok": true and its status is "ready".
Usage rule, from `t3 usage limits` (percent used, so it fits any plan):
  last 36 hours of the week   run while 5% or more is left
  after half of the week      run while use is 15 points or more behind an even pace
Both need 25% of the 5-hour session left. A reading older than 6 hours is not trusted.
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

LAST_HOURS, KEEP_WEEK, BEHIND, KEEP_SESSION, MAX_AGE_HOURS, MAX_WAITING = 36, 5, 15, 25, 6, 3
STATUSES = {"waiting", "done", "ready", "failed"}


def parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def decide(limits: dict, now: datetime) -> tuple[bool, str]:
    account = next((a for a in limits.get("accounts", []) if a.get("driver") == "claudeAgent"), None)
    if not account or not account.get("limits"):
        return False, "no Claude usage reading"
    reading = account["limits"]
    age = (now - parse(reading["checkedAt"])).total_seconds() / 3600
    if age > MAX_AGE_HOURS:
        return False, f"the Claude usage reading is {age:.0f} hours old"
    windows = {w["id"]: w for w in reading.get("windows", [])}
    week, session = windows.get("seven_day"), windows.get("five_hour")
    if not week or not week.get("resetsAt"):
        return False, "no weekly Claude reading"
    left_hours = (parse(week["resetsAt"]) - now).total_seconds() / 3600
    if left_hours <= 0:
        return False, "the week just reset, waiting for a new reading"
    if session and session.get("resetsAt") and parse(session["resetsAt"]) > now:
        if 100 - session["usedPercent"] < KEEP_SESSION:
            return False, "the 5-hour session is nearly used"
    used, total = week["usedPercent"], week["windowDurationMins"] / 60
    elapsed = 100 * (1 - left_hours / total)
    if left_hours <= LAST_HOURS:
        if 100 - used >= KEEP_WEEK:
            return True, f"{100 - used:.0f}% left and {left_hours:.0f} hours to the reset"
        return False, "the week is used up"
    if elapsed >= 50 and elapsed - used >= BEHIND:
        return True, f"{used:.0f}% used with {elapsed:.0f}% of the week gone"
    return False, f"on pace: {used:.0f}% used with {elapsed:.0f}% of the week gone"


def queue_path() -> Path:
    return Path(os.environ.get("HQ_DIR") or Path.home() / "hq") / "queue.json"


class Queue:
    """queue.json under a lock, so two runs never take the same task."""

    def __enter__(self):
        self.path = queue_path()
        self.lock = open(self.path.with_suffix(".lock"), "w")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        self.data = json.loads(self.path.read_text())
        return self

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2) + "\n")
        tmp.replace(self.path)

    def __exit__(self, *_):
        self.lock.close()


def claim(limits: dict, now: datetime) -> dict:
    with Queue() as q:
        tasks = q.data.get("tasks", [])
        waiting = sum(t.get("status") == "waiting" for t in tasks)
        running = sum(t.get("status") == "running" for t in tasks)
        if waiting + running >= MAX_WAITING:
            return {"run": False, "why": f"{waiting} results wait for you and {running} run now"}
        task = next((t for t in tasks if t.get("auto_ok") is True and t.get("status", "ready") == "ready"), None)
        if not task:
            return {"run": False, "why": "no task is marked auto-ok"}
        ok, why = decide(limits, now)
        if not ok:
            return {"run": False, "why": why}
        task["status"], task["started"] = "running", now.isoformat(timespec="seconds")
        q.save()
        return {"run": True, "why": why, "task": task}


def finish(task_id: str, status: str, note: str) -> None:
    if status not in STATUSES:
        raise SystemExit(f"status must be one of {', '.join(sorted(STATUSES))}")
    with Queue() as q:
        task = next((t for t in q.data["tasks"] if t["id"] == task_id), None)
        if not task:
            raise SystemExit(f"no task {task_id}")
        task["status"], task["note"] = status, note
        q.save()


def main(argv: list[str]) -> None:
    if argv[:1] == ["claim"]:
        if argv[1:2] == ["--limits"]:
            raw = Path(argv[2]).read_text()
        else:
            raw = subprocess.run(["t3", "usage", "limits"], capture_output=True, text=True,
                                 timeout=60, check=True).stdout
        print(json.dumps(claim(json.loads(raw), datetime.now(timezone.utc))))
    elif argv[:1] == ["finish"] and len(argv) == 4:
        finish(*argv[1:])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
