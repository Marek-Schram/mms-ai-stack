#!/usr/bin/env python3
"""Which T3 Code chats wait for Marek: a password, an approval or a question, on every computer. No AI.

  waiting.py report   on the other computers, every 5 minutes: tell HQ's computer when the list changed
  waiting.py show     print what waits, on all computers when this is HQ's

It asks T3 Code on this computer with a key that can only read, lasts 2 minutes and is given back at once.
A row holds the computer, the kind of wait, the chat's title and its link. Never the question, an answer or
a password: he types those in T3 Code. The other computers report on the branch waiting/<computer> of the
private brain repo, next to the keeper's status.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import keeper

SILENT_HOURS = 3  # a computer that is off cannot take an answer, so its old rows do not count
STALE_HOURS = 1
APP = "https://app.t3.codes/threads/"  # opens the T3 Code app on a phone that has it


def get(url: str, headers: dict) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as reply:
        return json.load(reply)


def need(thread: dict) -> tuple[str, str]:
    """(stable id of this wait, what he must give), or two empty texts."""
    ask = thread.get("pendingRuntimeRequest") or {}
    child = (thread.get("lineage") or {}).get("relationshipToParent") == "subagent"
    kind = ask.get("kind")
    if thread.get("archivedAt") or thread.get("deletedAt"):
        return "", ""
    if ask.get("userOnly"):
        return ask["id"], "a password or sign-in"
    if kind == "user_input" and not child:  # the main chat answers what its helpers ask
        return ask["id"], "your answer"
    if kind and kind not in ("user_input", "auth_refresh"):
        return ask["id"], "your approval"
    for task in thread.get("pendingBackgroundTasks") or []:
        if task.get("needsUserAction"):
            return f"{thread['id']}/{task.get('taskId')}/{task.get('needsUserActionAt', '')}", "something only you can do"
    return "", ""


def look() -> dict:
    """What waits on this computer now."""
    try:
        runtime = json.loads((Path.home() / ".t3" / "userdata" / "server-runtime.json").read_text(encoding="utf-8"))
        origin = runtime["origin"]
        about = get(f"{origin}/.well-known/t3/environment", {})
        issued = keeper.call(["t3", "auth", "session", "issue", "--scope", "orchestration:read", "--ttl", "2m",
                              "--label", "HQ: waiting chats", "--json"], timeout=60)
        key = json.loads(issued.stdout)
        try:
            shell = get(f"{origin}/api/orchestration/shell?omitOlderSettled=1&omitIdleSubagents=1", {
                "Authorization": f"Bearer {key['token']}",
                "x-t3-orchestration-protocol": str(about["orchestrationProtocolVersion"])})
        finally:
            keeper.call(["t3", "auth", "session", "revoke", key["sessionId"]], timeout=60)
        rows = []
        for t in shell["threads"]:
            wait, needs = need(t)
            if needs:
                rows.append({"key": hashlib.sha256(f"{about['environmentId']}/{wait}".encode()).hexdigest()[:16],
                             "computer": about["label"], "needs": needs, "title": t.get("title") or "A chat",
                             "link": f"{APP}{quote(about['environmentId'], safe='')}/{quote(t['id'], safe='')}"})
        return {"rows": rows}
    except (OSError, ValueError, KeyError, TypeError) as exc:  # the text never holds the key
        raise keeper.Problem(f"T3 Code did not say which chats wait ({type(exc).__name__})") from None


def report(now: float | None = None) -> str:
    name, roles, brain = keeper.machine()
    if "hq" in roles:
        return "not needed"  # the board looks by itself
    found = look()
    last = keeper.load("waiting.json", {})
    changed = last.get("rows") != found["rows"]
    if changed:
        keeper.publish(brain, name, found, kind="waiting")
    keeper.save("waiting.json", found | {"at": now or time.time()})
    return "told HQ" if changed else "no change"


def stale(now: float) -> str:
    """For the keeper: a line when this computer stopped looking."""
    at = keeper.load("waiting.json", {}).get("at")
    if at is None:
        return "has never looked for chats that wait for him"
    hours = (now - at) / 3600
    return f"has not looked for chats that wait for him for {hours:.0f} hours" if hours > STALE_HOURS else ""


def everywhere(now: float | None = None) -> tuple[list[dict], list[str]]:
    """On HQ's computer: (rows of all computers, problems that make the list unsure)."""
    now, brain = now or time.time(), keeper.machine()[2]
    rows, problems = [], []
    try:
        rows += look()["rows"]
    except keeper.Problem as exc:
        problems.append(str(exc))
    try:
        alive = keeper.fetch_statuses(brain, fresh=True)
        far = keeper.fetch_statuses(brain, fresh=True, kind="waiting")
    except keeper.Problem:
        problems.append("No connection to the other computers, so chats that wait there may be missing")
        alive, far = keeper.fetch_statuses(brain), keeper.fetch_statuses(brain, kind="waiting")
    for name, found in sorted(far.items()):
        if now - alive.get(name, {}).get("at", 0) < SILENT_HOURS * 3600:
            rows += found.get("rows") or []
    return rows, problems


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action not in ("report", "show"):
        raise SystemExit(__doc__)
    try:
        if action == "report":
            print(json.dumps({"result": report()}))
        else:
            print(json.dumps(everywhere() if "hq" in keeper.machine()[1] else look(), indent=1))
    except keeper.Problem as exc:
        raise SystemExit(f"waiting: {exc}") from None
