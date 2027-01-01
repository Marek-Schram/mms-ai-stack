#!/usr/bin/env python3
"""HQ's plain watcher: say what changed in the projects since HQ last looked. No AI.

  hq_watch.py check   print {"changed": [...]} and keep the new snapshot as pending
  hq_watch.py ack     HQ was told: make the pending snapshot the known one

Reads ~/hq/projects.json (private, never in this repo). Looks at T3 Code threads on this
computer, chats on the other computers (from the status each keeper leaves, see keeper.py),
GitHub pull requests and branches, free disk space and the weekly tools review. It also reports a project
that is "active" but has been quiet for QUIET_HOURS, once per quiet stretch, so work goes on.
When there is news, it may add a lesson review and an app map check (hq_review.py).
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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hq_review
import keeper

STATUS_HOURS = 3  # an older status from another computer says nothing about now
QUIET_HOURS = 3
LOW_DISK_GB = 10
TOOLS_DAYS = 7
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


def remote_chats(statuses: dict, now: float) -> dict[str, dict]:
    """{environment id: {"name": computer, "chats": {project id: [chat]}}} from fresh statuses."""
    out = {}
    for name, s in statuses.items():
        if s.get("chats") is not None and now - s.get("at", 0) < STATUS_HOURS * 3600:
            out[s.get("environmentId", "")] = {"name": name, "chats": s["chats"]}
    return out


def look(project: dict, local_env: str, remote: dict | None = None) -> dict:
    """The current state of one project: {"threads": .., "prs": .., "branch": .., "unread": [env], "settled": ..}."""
    out: dict = {"threads": {}, "settled": {}, "prs": None, "branch": None, "unread": []}
    for place in project.get("places", []):
        env, pid = place.get("environmentId"), place.get("projectId")
        where = (remote or {}).get(env)
        if env == local_env:
            rows = run_json(["t3", "thread", "list", "--project", pid, "--json"])
        else:
            rows = where["chats"].get(pid) if where else None
        if rows is None:
            out["unread"].append(env)
            continue
        for t in rows:
            if not t.get("parentThreadId"):
                chat = {"title": t.get("title", ""), "state": thread_state(t), "env": env}
                out["settled" if t.get("settled") else "threads"][t["threadId"]] = chat
                if where:
                    chat["on"] = where["name"]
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
        if t.get("env") and "envs" in old and t["env"] not in old["envs"] and t["state"] != "asks a question":
            continue  # the first look at a computer is not news
        before = was.get(tid, {}).get("state")
        if before != t["state"] and not (before is None and t["state"] == "working"):
            lines.append(f"{name}: chat \"{t['title']}\" is now {t['state']} [{tid}]"
                         + (f" on {t['on']}" if t.get("on") else ""))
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


def tools_line(statuses: dict, old: dict, snap: dict, now: float) -> str:
    """At most once a week: the tools on all computers that need a yes or no, if the list changed."""
    rows = sorted({f"{name}: {row}" for name, s in statuses.items()
                   for row in s.get("tools", {}).get("rows", [])})
    if not rows or rows == old.get("rows") or now - old.get("at", 0) < TOOLS_DAYS * 86400:
        return ""
    snap["tools"] = {"at": now, "rows": rows}
    return f"Tools review: {len(rows)} items need a decision. Use the hq skill, \"Tools review\""


def extras(projects: list[dict], statuses: dict, snap: dict, now: float) -> list[str]:
    """The extra lines that are due. Notes in the snapshot what HQ is told."""
    news, snap["news"] = hq_review.news_lines(statuses, snap["news"])
    lesson, snap["lessons"] = hq_review.lesson_line(snap["lessons"], now)
    with ThreadPoolExecutor(4) as pool:
        maps = list(pool.map(lambda p: hq_review.map_line(
            p["name"], p.get("repo"), snap["projects"][p["name"]]["branch"],
            snap["maps"].get(p["name"], {}), now, run_json), projects))
    snap["maps"] = snap["maps"] | {p["name"]: state for p, (_, state) in zip(projects, maps) if state}
    return [line for line in [lesson, *(line for line, _ in maps), *news] if line]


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
    statuses = keeper.fetch_statuses(keeper.machine()[2])
    remote = remote_chats(statuses, now)
    with ThreadPoolExecutor(4) as pool:
        states = list(pool.map(lambda p: look(p, env, remote), projects))
    snap: dict = {"projects": {}, "low_disk": False, "tools": known.get("tools", {}),
                  "lessons": known.get("lessons") or hq_review.no_lessons(), "maps": known.get("maps", {}),
                  "news": known.get("news", {})}
    changed: list[str] = []
    for p, new in zip(projects, states):
        name, old = p["name"], known.get("projects", {}).get(p["name"], {})
        unread, settled = new.pop("unread"), new.pop("settled")
        for tid, t in (old.get("threads") or {}).items():
            if t.get("env", env) in unread:
                new["threads"].setdefault(tid, t)
        places = {p2.get("environmentId") for p2 in p.get("places", [])}
        new["envs"] = sorted((set(old.get("envs", [env])) | (places - set(unread))) & (places | {env}))
        for key in ("prs", "branch"):
            if new[key] is None:
                new[key] = old.get(key)
        old = old and {"envs": [env]} | old
        lines = [] if first else compare(name, old, new)
        snap["lessons"] = hq_review.add_picks(snap["lessons"], name, hq_review.finished(old, new, settled))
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
    line = tools_line(statuses, known.get("tools", {}), snap, now)
    changed += [line] if line else []
    if changed:  # these ride along with other news and never wake HQ alone
        changed += extras(projects, statuses, snap, now)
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
