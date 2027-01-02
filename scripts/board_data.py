#!/usr/bin/env python3
"""What the HQ board shows, and how an answer reaches HQ. No AI.

Reads ~/hq/projects.json and ~/hq/requests.json (private, never in this repo) and asks the `t3`
command line for open questions and running chats. An answer goes to the open workflow question,
or to the HQ chat as a short message. ~/hq/state/board.json remembers what Marek already answered,
so a row does not come back before HQ has dealt with it.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hq_watch
import waiting

CACHE_SECONDS = 8
SENT_HOURS = 2  # HQ did nothing with an answer for this long: show the row again
STATES = ("needs_you", "working", "done", "later")
MAX_TEXT = 4000
_lock = threading.Lock()  # the cache
_sending = threading.Lock()  # one answer at a time, so a double click sends one
_cache: dict[str, tuple[float, object]] = {}


class Refused(Exception):
    """The answer was not sent. The text is for Marek."""


def text(value) -> str:
    return " ".join(str(value).split()) if isinstance(value, (str, int, float)) else ""


def rows(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def cached(key: str, read, seconds: float = CACHE_SECONDS):
    """The last good value, read again when it is old. None means it could never be read."""
    with _lock:
        at, value = _cache.get(key, (0.0, None))
        if time.monotonic() - at < seconds and at:
            return value, True
    new = read()
    with _lock:
        if new is not None:
            _cache[key] = (time.monotonic(), new)
        return (value if new is None else new), new is not None


def sent_path() -> Path:
    return hq_watch.hq_dir() / "state" / "board.json"


def sent(now: float) -> dict:
    found = hq_watch.load(sent_path(), {})
    return {k: v for k, v in found.items() if now - v.get("at", 0) < SENT_HOURS * 3600}


def request_key(r: dict) -> str:
    return f"request/{text(r.get('id'))}/{text(r.get('your_move'))}"


def recommendation(choices: list[str], said: str) -> tuple[int, str]:
    """(the recommended choice or -1, a short hint when it is not one of the choices)."""
    for i, c in enumerate(choices):
        marked = re.search(r"recommend", c, re.I) and not re.search(r"\bnot recommend", c, re.I)
        if marked or re.match(re.escape(c) + r"(?!\w)", said, re.I):
            return i, ""
    return -1, said


def recommended_line(details: str) -> str:
    found = re.search(r"(?:^|[.!?\n]\s*)(?:I |We )?recommend(?:ed|ation)?:?\s+(.+?)(?:[.!?](?=\s|$)|\n|$)", details, re.I)
    return text(found.group(1)) if found else ""


def question_turn(q: dict) -> dict:
    ask = q.get("request") or {}
    title, details = text(ask.get("title")), str((ask.get("data") or {}).get("details") or "")
    project, _, rest = title.partition(": ")
    choices = [c for c in ask.get("choices") or [] if isinstance(c, str)]
    best, hint = recommendation(choices, recommended_line(details))
    return {"key": f"question/{q.get('runId')}/{q.get('name')}", "project": project if rest else "", "text": rest or title,
            "about": "", "choices": choices, "best": best, "hint": hint, "details": details.strip()}


def request_turn(r: dict) -> dict:
    move = text(r.get("your_move")) or "HQ needs an answer"
    choices = [text(c) for c in r.get("choices") or [] if text(c)] if isinstance(r.get("choices"), list) else []
    choices = choices or (["Yes", "Not now"] if re.search(r"\?$|^(ok|approve)\b", move, re.I) else ["Done", "Not now"])
    best, hint = recommendation(choices, text(r.get("recommend")))
    return {"key": request_key(r), "project": text(r.get("project")), "text": move, "about": text(r.get("asked")),
            "choices": choices, "best": best, "hint": hint, "details": text(r.get("details"))}


def find_project(name: str, projects: list[dict]) -> dict | None:
    """The project with this name, or the only one whose full name contains it."""
    low = name.lower()
    same = [p for p in projects if text(p.get("name")).lower() == low]
    part = [p for p in projects if low and low in text(p.get("name")).lower()]
    return same[0] if same else part[0] if len(part) == 1 else None


def running_chats(project: dict, local: str, known: dict) -> int:
    """Chats at work now: asked here, and from the watcher's last look (30 minutes) elsewhere."""
    def count(pid: str) -> int:
        found, _ = cached(f"chats/{pid}", lambda: hq_watch.run_json(["t3", "thread", "list", "--project", pid, "--json"]))
        return sum(not t.get("settled") and not t.get("parentThreadId") and hq_watch.thread_state(t) == "working"
                   for t in rows(found))
    here = {p["projectId"] for p in rows(project.get("places")) if p.get("environmentId") == local and p.get("projectId")}
    away = (known.get("projects", {}).get(project.get("name")) or {}).get("threads") or {}
    return sum(map(count, here)) + sum(t.get("env") != local and t.get("state") == "working" for t in away.values())


def sources() -> tuple[dict, list[dict], list[dict], list[str]]:
    base, problems = hq_watch.hq_dir(), []
    data, ok = cached("projects", lambda: hq_watch.load(base / "projects.json", None))
    problems += [] if ok else ["Cannot read projects.json"]
    asked, ok = cached("requests", lambda: hq_watch.load(base / "requests.json", None))
    problems += [] if ok else ["Cannot read requests.json"]
    questions, ok = cached("questions", lambda: hq_watch.run_json(["t3", "workflow", "questions", "--json"]))
    problems += [] if ok else ["T3 Code does not answer, so questions may be missing or old"]
    data = data if isinstance(data, dict) else {}
    return data, rows((asked or {}).get("requests") if isinstance(asked, dict) else asked), rows(questions), problems


def turns(data: dict, requests: list[dict], questions: list[dict], answered: dict) -> list[dict]:
    """Every decision that waits for Marek, once. Answered ones are left out."""
    open_runs = {text(q.get("runId")) for q in questions}
    out = [question_turn(q) for q in questions]
    out += [request_turn(r) for r in requests
            if r.get("state") == "needs_you" and not (r.get("question") and text(r["question"]) in open_runs)]
    return [t for t in out if t["key"] not in answered]


def chat(data: dict) -> str:
    local, thread = text(data.get("localEnvironmentId")), text(data.get("hqThreadId"))
    return f"https://app.t3.codes/threads/{quote(local, safe='')}/{quote(thread, safe='')}" if local and thread else ""


def board(now: float | None = None) -> dict:
    now = now or time.time()
    data, requests, questions, problems = sources()
    projects, answered = rows(data.get("projects")), sent(now)
    local = text(data.get("localEnvironmentId"))
    known = hq_watch.load(hq_watch.hq_dir() / "state" / "known.json", {})
    cards: dict[str, dict] = {}
    for p in projects:
        cards[text(p.get("name"))] = {"name": text(p.get("name")), "paused": p.get("state") == "paused", "requests": [],
                                      "note": text(p.get("status")).split(". ")[0].rstrip("."), "running": 0}
    for r in requests:
        name = text(r.get("project")) or "Other"
        found = find_project(name, projects)
        card = cards.setdefault(text(found["name"]) if found else name,
                                {"name": name, "paused": False, "requests": [], "note": "", "running": 0})
        card["name"] = name
        state, now_text = r.get("state") if r.get("state") in STATES else "later", text(r.get("now"))
        said = answered.get(request_key(r))
        if state == "needs_you" and said:
            state, now_text = "working", f"You said: {said['said']}"
        card["requests"].append({"id": text(r.get("id")), "asked": text(r.get("asked")), "now": now_text, "state": state})
    active = [p for p in projects if p.get("state") != "paused"]
    with ThreadPoolExecutor(4) as pool:
        for p, n in zip(active, pool.map(lambda p: running_chats(p, local, known), active)):
            cards[text(p.get("name"))]["running"] = n
    chats, unsure = blocked()
    return {"turns": turns(data, requests, questions, answered), "blocked": chats, "projects": list(cards.values()),
            "problems": problems + unsure,
            "chat": chat(data)}


def blocked() -> tuple[list[dict], list[str]]:
    """Chats on any computer that wait for him. He answers in T3 Code, so each row only has the link there."""
    found, _ = cached("chats that wait", waiting.everywhere, 60)
    rows_, problems = found
    return [{k: text(r.get(k)) for k in ("key", "computer", "needs", "title")}
            | {"link": r["link"] if text(r.get("link")).startswith(waiting.APP) else ""} for r in rows(rows_)], problems


def alerts() -> dict:
    """What the phone may alert him about. Not sure: something could not be read, so a missing row may still be open."""
    data, requests, questions, problems = sources()
    chats, unsure = blocked()
    out = [{"key": t["key"], "title": "HQ needs your decision", "text": ": ".join(filter(None, [t["project"], t["text"]])), "link": ""}
           for t in turns(data, requests, questions, sent(time.time()))]
    out += [{"key": f"chat/{c['key']}", "title": f"{c['computer']} needs {c['needs']}", "text": c["title"], "link": c["link"]} for c in chats]
    return {"sure": not problems and not unsure, "turns": out}


def t3(*args: str, text_in: str | None = None) -> None:
    try:
        r = subprocess.run(["t3", *args], input=text_in, capture_output=True, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        raise Refused("T3 Code took too long. Look in the HQ chat before you send it again.") from None
    except OSError:
        raise Refused("Not sent: the t3 command is missing on this computer.") from None
    if r.returncode != 0:
        print(f"t3 {args[0]} {args[1]} failed: {r.stderr.strip()[-300:]}", file=sys.stderr, flush=True)
        raise Refused("Not sent: T3 Code said no. Check that it is open, then try again.")


def tell_hq(message: str) -> None:
    thread = text(hq_watch.load(hq_watch.hq_dir() / "projects.json", {}).get("hqThreadId"))
    if not thread:
        raise Refused("Not sent: there is no hqThreadId in projects.json.")
    t3("thread", "send", thread, "-", text_in=message)


def clean(value) -> str:
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise Refused(f"Not sent: use plain text, {MAX_TEXT} characters at most.")
    return value.strip()


def answer(key, choice, note) -> None:
    """Send one decision. Only for something that is open now, and only once."""
    choice, note = clean(choice), clean(note)
    with _sending:
        with _lock:
            for name in ("projects", "requests", "questions"):
                _cache.pop(name, None)
        data, requests, questions, _ = sources()
        answered = sent(time.time())
        turn = next((t for t in turns(data, requests, questions, answered) if t["key"] == key), None)
        if turn is None:
            raise Refused("Not sent: this was already answered or has changed.")
        if choice and choice not in turn["choices"]:
            raise Refused("Not sent: that is not one of the choices.")
        kind, _, rest = turn["key"].partition("/")
        if kind == "question":
            if not choice:
                raise Refused("Pick one of the choices.")
            run, _, wait = rest.partition("/")
            value = {"choice": choice} | ({"reason": note} if note else {})
            t3("workflow", "signal", "--run", run, "--wait", wait, "--id", f"hq-board-{run}-{wait}", json.dumps(value))
        else:
            if not (choice or note):
                raise Refused("Pick one of the choices or write a note.")
            tell_hq(f"Marek answered on the HQ board. {turn['project']}: {turn['about']}\nYou asked: {turn['text']}\n"
                    f"Answer: {choice or note}" + (f"\nNote: {note}" if choice and note else ""))
        hq_watch.save(sent_path(), answered | {turn["key"]: {"said": choice or note, "at": time.time()}})


def message(project, words) -> None:
    project, words = text(clean(project)), clean(words)
    if not words:
        raise Refused("Write something first.")
    tell_hq(f"Marek wrote on the HQ board{f', about {project}' if project else ''}:\n{words}")
