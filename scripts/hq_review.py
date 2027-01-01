"""Extra lines for the watcher's report: a chat to learn from, an app map to check, changed skills, the brain check. No AI.

They only ride along: the watcher asks for them when it already has news, so they never wake HQ alone.
A finished chat is news by itself, so a pick seldom waits long. Callers save the returned state only
after HQ was told. hq_watch.py calls this; it is not a command.
"""
from __future__ import annotations

import hashlib
import json
import re

LESSON_SECTION, MAP_SECTION = "Lesson review", "App map check"
CHANGED_SECTION, BRAIN_SECTION = "Changed skills and plugins", "Brain check"
DAY = 86400
FAILED = {"failed", "interrupted", "rolled_back"}
FINISHED = FAILED | {"completed", "cancelled"}
SAMPLE = 5  # besides every failed chat, 1 in 5 of the others

# A plain rule on file names. It misses a screen with an unusual name, or one changed only through
# shared code or data, and it also counts changes that nobody can see.
SCREEN_FILE = re.compile(r"\.(tsx|jsx|vue|svelte|astro|html|css|scss|xib|storyboard)$")
SCREEN_NAME = re.compile(r"((^|[/_.-])(ui|screen|view|page|component|popup|layout|widget|dialog)s?[/_.-].*"
                         r"|(Screen|View|Page|Activity|Fragment|Widget|Dialog)[A-Za-z]*\.)"
                         r"(?<=\.)(kt|swift|dart|js|ts|xml|py)$")
NOT_APP = re.compile(r"(^|/)(docs?|tests?|__tests__|androidTest)/")


def sampled(thread_id: str) -> bool:
    return int(hashlib.sha256(thread_id.encode()).hexdigest(), 16) % SAMPLE == 0


def finished(old: dict, new: dict, settled: dict) -> dict[str, dict]:
    """Chats of one project that ended since the last look. The first look at a computer does not count."""
    was = old.get("threads") or {}
    now = {tid: t for tid, t in settled.items() if tid in was} | (new.get("threads") or {})
    return {tid: t for tid, t in now.items()
            if t["state"] in FINISHED and was.get(tid, {}).get("state") != t["state"]
            and (tid in was or t.get("env") in old.get("envs", []))}


def no_lessons() -> dict:
    return {"at": 0, "seen": [], "queue": []}


def add_picks(state: dict, project: str, ended: dict[str, dict]) -> dict:
    """The lesson state with the new picks in its queue. A chat enters it once, ever."""
    seen, queue = list(state.get("seen", [])), list(state.get("queue", []))
    for tid, t in ended.items():
        bad = t["state"] in FAILED
        if tid not in seen and (bad or sampled(tid)):
            seen.append(tid)
            queue.append({"bad": bad, "text": f"{project}: chat \"{t['title']}\" {t['state']} [{tid}]"
                          + (f" on {t['on']}" if t.get("on") else "")})
    return {"at": state.get("at", 0), "seen": seen, "queue": queue}


def lesson_line(state: dict, now: float) -> tuple[str, dict]:
    """At most one chat a day, failed ones first. Returns the line and the state after it is told."""
    queue = sorted(state["queue"], key=lambda q: not q["bad"])  # keeps the order inside each group
    if not queue or now - state["at"] < DAY:
        return "", state
    more = f" ({len(queue) - 1} more wait)" if len(queue) > 1 else ""
    return (f"Lesson review: {queue[0]['text']}{more}. Use the hq skill, \"{LESSON_SECTION}\"",
            state | {"at": now, "queue": queue[1:]})


def is_screen(path: str) -> bool:
    return not NOT_APP.search(path) and bool(SCREEN_FILE.search(path) or SCREEN_NAME.search(path))


def map_line(name: str, repo: str | None, head: str | None, state: dict, now: float, run) -> tuple[str, dict]:
    """At most once a week per project: its screens changed since the app map was last checked.
    Asks GitHub, not a local copy, and only after the main branch moved. `run` returns JSON or None."""
    if not repo or not head or head == state.get("head") or now - state.get("at", 0) < 7 * DAY:
        return "", state
    owner, _, short = repo.partition("/")
    got = run(["gh", "api", "graphql", "-f", f"owner={owner}", "-f", f"name={short}", "-f",
               "query=query($owner:String!,$name:String!){repository(owner:$owner,name:$name){"
               "map:object(expression:\"HEAD:docs/app-map\"){__typename}"
               "last:object(expression:\"HEAD:docs/app-map/checked.json\"){...on Blob{text}}}}"])
    found = ((got or {}).get("data") or {}).get("repository")
    if not found or got.get("errors"):
        return "", state  # an outage: try again next time
    if not found.get("map"):
        return "", {"head": head, "at": state.get("at", 0)}
    try:
        commit = str(json.loads(found["last"]["text"])["commit"])
    except (TypeError, KeyError, ValueError):
        commit = ""
    files = None
    if re.fullmatch(r"[0-9a-f]{7,40}", commit):
        files = run(["gh", "api", f"repos/{repo}/compare/{commit}...{head}", "--jq", "[.files[].filename]"])
        misses = state.get("misses", 0) + 1
        if files is None and misses < 3:  # an outage looks the same as a commit that is gone: try again first
            return "", state | {"misses": misses}
    if files is None:
        why = "the app map has no record of a check that GitHub can compare"
    else:
        screens = [f for f in files if is_screen(f)]
        if not screens and len(files) < 300:  # GitHub lists 300 files at most
            return "", {"head": head, "at": state.get("at", 0)}
        why = f"screens changed since the app map was checked, for example {(screens or files)[0]}"
    return f"{name}: {why}. Use the hq skill, \"{MAP_SECTION}\"", {"head": head, "at": now}


def news_lines(statuses: dict, told: dict) -> tuple[list[str], dict]:
    """What the keepers found: third-party skills that changed, and the weekly brain check. Each once."""
    lines, was = [], told.get("pins", {})
    pins = {}
    for key, new in was.items():
        computer, _, name = key.partition("/")
        seen = (statuses.get(computer) or {}).get("pins") or {}
        if "changed" not in seen or name in seen.get("unread", []):  # not looked at this time: still told
            pins[key] = new
    for computer, status in sorted(statuses.items()):
        for row in (status.get("pins") or {}).get("changed", []):
            pins[f"{computer}/{row['name']}"] = row["new"]
    fresh = [key for key, new in pins.items() if was.get(key) != new]
    if fresh:
        lines.append(f"Skills or plugins changed: {', '.join(fresh)}. Use the hq skill, \"{CHANGED_SECTION}\"")
    brain = told.get("brain", "")
    for status in statuses.values():
        found = status.get("brain_check") or {}
        if "counts" not in found:
            continue
        doubt = found.get("contradictions") or {}
        parts = [f"{n} {kind}" for kind, n in found["counts"].items() if n]
        parts += [f"{doubt['found']} possible contradictions"] if doubt.get("found") else []
        if parts and doubt.get("state") == "not checked":
            parts.append("contradictions not checked")
        now = ", ".join(parts)
        if now and now != brain:
            lines.append(f"Brain check: {now}. Use the hq skill, \"{BRAIN_SECTION}\"")
        brain = now
    return lines, {"pins": pins, "brain": brain}
