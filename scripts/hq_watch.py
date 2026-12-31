#!/usr/bin/env python3
"""HQ's plain watcher: say what changed in the projects since HQ last looked. No AI.

  hq_watch.py check   print {"changed": [...]} and keep the new snapshot as pending
  hq_watch.py ack     HQ was told: make the pending snapshot the known one

Reads ~/hq/projects.json (private, never in this repo). Looks at T3 Code threads on this
computer, GitHub pull requests and branches, and free disk space. It also reports a project
that is "active" but has been quiet for QUIET_HOURS, once per quiet stretch, so work goes on.
A source that fails keeps its last known state, so an outage never looks like a change.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

QUIET_HOURS = 3
LOW_DISK_GB = 10
WORKING = {"running", "starting", "preparing", "queued", "waiting"}


def hq_dir() -> Path:
    return Path(os.environ.get("HQ_DIR") or Path.home() / "hq")


def run_json(cmd: list[str]):
    """Parsed JSON output, or None when the command fails."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def load(path: Path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    tmp.replace(path)


def thread_state(t: dict) -> str:
    if t.get("waitingForInput"):
        return "asks a question"
    status = t.get("status", "")
    return "working" if status in WORKING else status


def look(project: dict, local_env: str) -> dict:
    """The current state of one project: {"threads": .., "prs": .., "branch": ..}; None = unreadable."""
    out: dict = {"threads": {}, "prs": None, "branch": None}
    for place in project.get("places", []):
        if place.get("environmentId") != local_env:
            continue
        rows = run_json(["t3", "thread", "list", "--project", place["projectId"], "--json"])
        if rows is None:
            out["threads"] = None
            break
        for t in rows:
            if not t.get("parentThreadId") and not t.get("settled"):
                out["threads"][t["threadId"]] = {"title": t.get("title", ""), "state": thread_state(t)}
    repo = project.get("repo")
    if repo:
        prs = run_json(["gh", "pr", "list", "-R", repo, "--limit", "50", "--json",
                        "number,title,isDraft,headRefOid"])
        if prs is not None:
            out["prs"] = {str(p["number"]): {"title": p["title"], "draft": p["isDraft"],
                                             "head": p["headRefOid"][:10]} for p in prs}
        head = run_json(["gh", "api", f"repos/{repo}/commits/HEAD"])
        if head:
            out["branch"] = head.get("sha", "")[:10]
    return out


def compare(name: str, old: dict, new: dict) -> list[str]:
    lines = []
    was, now = old.get("threads") or {}, new.get("threads") or {}
    for tid, t in now.items():
        before = was.get(tid, {}).get("state")
        if before != t["state"] and not (before is None and t["state"] == "working"):
            lines.append(f"{name}: chat \"{t['title']}\" is now {t['state']} [{tid}]")
    was, now = old.get("prs") or {}, new.get("prs") or {}
    for num, p in now.items():
        if num not in was:
            lines.append(f"{name}: new pull request #{num} \"{p['title']}\"")
        elif was[num] != p:
            lines.append(f"{name}: pull request #{num} changed")
    lines += [f"{name}: pull request #{n} was merged or closed" for n in was if n not in now]
    if old.get("branch") and new.get("branch") and old["branch"] != new["branch"]:
        lines.append(f"{name}: the main branch has new commits")
    return lines


def check(now: float | None = None) -> dict:
    now = now or time.time()
    base = hq_dir()
    data = load(base / "projects.json", None)
    if data is None:
        raise SystemExit("hq_watch: ~/hq/projects.json is missing or not valid JSON")
    known = load(base / "state" / "known.json", {})
    first = not known
    projects = [p for p in data.get("projects", []) if p.get("state") != "paused"]
    env = data.get("localEnvironmentId", "")
    with ThreadPoolExecutor(4) as pool:
        states = list(pool.map(lambda p: look(p, env), projects))
    snap: dict = {"projects": {}, "low_disk": False}
    changed: list[str] = []
    for p, new in zip(projects, states):
        name, old = p["name"], known.get("projects", {}).get(p["name"], {})
        for key in ("threads", "prs", "branch"):
            if new[key] is None:
                new[key] = old.get(key)
        lines = [] if first else compare(name, old, new)
        busy = any(t["state"] == "working" for t in (new["threads"] or {}).values())
        new["quiet_since"] = None if busy or lines else (old.get("quiet_since") or now)
        new["nudged"] = bool(old.get("nudged")) if new["quiet_since"] else False
        if (p.get("state") == "active" and new["quiet_since"] and not new["nudged"]
                and now - new["quiet_since"] >= QUIET_HOURS * 3600):
            lines.append(f"{name}: quiet for {QUIET_HOURS} hours, next step: {p.get('next') or 'none written'}")
            new["nudged"] = True
        changed += lines
        snap["projects"][name] = new
    free = shutil.disk_usage(Path.home()).free / 1e9
    limit = LOW_DISK_GB + (3 if known.get("low_disk") else 0)  # 3 GB gap, so it does not flip back and forth
    snap["low_disk"] = free < limit
    if snap["low_disk"] and not known.get("low_disk"):
        changed.append(f"This computer: only {free:.0f} GB free. Use the tidy skill.")
    save(base / "state" / "pending.json", snap)
    return {"changed": changed, "first": first, "projects": len(projects)}


def ack() -> None:
    state = hq_dir() / "state"
    if (state / "pending.json").exists():
        (state / "pending.json").replace(state / "known.json")


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "check":
        print(json.dumps(check()))
    elif action == "ack":
        ack()
    else:
        raise SystemExit(__doc__)
