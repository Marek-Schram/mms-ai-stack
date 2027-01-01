#!/usr/bin/env python3
"""HQ's health check: does the watcher, sync, update and brain search work on every computer?

  health.py check   print {"alerts": [...]}: new problems to tell Marek, once each
  health.py ack     he was told: do not repeat these

Reads the statuses that scripts/keeper.py leaves (see there). A problem counts after it shows up in
2 checks in a row, and it is told once. It can be told again only after it was gone for 2 checks.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hq_watch
import keeper

CHECKS = 2
WATCHER_HOURS = 2
# A laptop that is closed is normal, so the Zenbook gets 3 days. Change it in ~/hq/projects.json:
# "computers": {"zenbook": 72}. Every computer listed there must report.
STALE_HOURS = {"mac-mini": 3, "surface": 6, "zenbook": 72}


def problems(statuses: dict, watcher_at: float | None, limits: dict, now: float) -> dict[str, str]:
    """{stable key: one line for Marek}."""
    out = {}
    if watcher_at is None or now - watcher_at > WATCHER_HOURS * 3600:
        out["hq watcher"] = "HQ's watcher has not run for over 2 hours"
    for name, hours in limits.items():
        s = statuses.get(name)
        if s is None:
            out[f"{name} silent"] = f"{name} has never reported"
        elif now - s.get("at", 0) > hours * 3600:
            out[f"{name} silent"] = f"{name} has not reported for {(now - s['at']) / 3600:.0f} hours"
        else:
            for step, why in s.get("problems", {}).items():
                out[f"{name} {step}"] = f"{name}, {step}: {why}"
    return out


def check(now: float | None = None) -> dict:
    now = now or time.time()
    base = hq_watch.hq_dir()
    projects = hq_watch.load(base / "projects.json", {})
    known = base / "state" / "known.json"
    try:
        statuses = keeper.fetch_statuses(keeper.machine()[2], fresh=True)
    except keeper.Problem:
        return {"alerts": []}  # no connection here says nothing about the other computers
    found = problems(statuses, known.stat().st_mtime if known.exists() else None,
                     projects.get("computers", STALE_HOURS), now)
    old = hq_watch.load(base / "state" / "health.json", {})
    new = {}
    for key in set(old) | set(found):
        was = old.get(key, {"seen": 0, "gone": 0, "told": False})
        if key in found:
            new[key] = {"seen": was["seen"] + 1, "gone": 0, "told": was["told"], "text": found[key]}
        elif was["told"] and was["gone"] + 1 < CHECKS:
            new[key] = was | {"gone": was["gone"] + 1}
    hq_watch.save(base / "state" / "health.json", new)
    return {"alerts": [v["text"] for k, v in sorted(new.items()) if k in found and v["seen"] >= CHECKS and not v["told"]]}


def ack() -> None:
    path = hq_watch.hq_dir() / "state" / "health.json"
    data = hq_watch.load(path, {})
    for v in data.values():
        if v["seen"] >= CHECKS and not v["gone"]:
            v["told"] = True
    hq_watch.save(path, data)


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "check":
        print(json.dumps(check()))
    elif action == "ack":
        ack()
    else:
        raise SystemExit(__doc__)
