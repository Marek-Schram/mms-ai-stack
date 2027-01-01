#!/usr/bin/env python3
"""Keep disk and memory free. Clean rebuildable caches, list the rest for a yes. No AI.

  tidy.py report   free space, big items that need a yes, and memory use. Changes nothing.
  tidy.py clean    delete only old entries in the caches below, then print what went

Cleaned without asking: build and download caches that tools rebuild by themselves, untouched
for DAYS. Xcode build data stays while a build runs. Never cleaned: projects, worktrees,
simulators, downloads, models, chats. T3 Code removes its own merged and unchanged worktrees.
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

DAYS = 7
# folder under home -> process names that mean "in use, skip it"
CACHES = {
    "Library/Developer/Xcode/DerivedData": ["xcodebuild", "Xcode"],
    "Library/Caches/Homebrew/downloads": ["brew"],
    "Library/Caches/pip": ["pip"],
    ".cache/pip": ["pip"],
    ".council/runs": [],
    ".council/out": [],
}
BIG_KB = 1_000_000


def newest(path: Path) -> float:
    """Latest change time in a tree, without following links. Stops early on a recent file."""
    latest, fresh = path.lstat().st_mtime, time.time() - DAYS * 86400
    if path.is_dir() and not path.is_symlink():
        for root, _, files in os.walk(path):
            for f in files:
                try:
                    latest = max(latest, os.lstat(os.path.join(root, f)).st_mtime)
                except OSError:
                    continue
            if latest > fresh:
                break
    return latest


def running(names: list[str]) -> bool:
    if names and not shutil.which("pgrep"):
        return True  # Windows: cannot tell, so leave that cache alone
    return any(subprocess.run(["pgrep", "-x", n], capture_output=True).returncode == 0 for n in names)


def size_kb(path: Path) -> int | None:
    try:
        r = subprocess.run(["du", "-skx", str(path)], capture_output=True, text=True, timeout=40)
        return int(r.stdout.split()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def clean(home: Path, now: float | None = None) -> list[str]:
    now, done = now or time.time(), []
    for rel, users in CACHES.items():
        base = home / rel
        if not base.is_dir() or base.is_symlink() or running(users):
            continue
        for item in sorted(base.iterdir()):
            if item.is_symlink() or now - newest(item) < DAYS * 86400:
                continue
            kb = size_kb(item) or 0
            try:
                shutil.rmtree(item) if item.is_dir() else item.unlink()
                done.append(f"{kb / 1e6:.1f} GB  {rel}/{item.name}")
            except OSError as e:
                done.append(f"skipped {rel}/{item.name}: {e.strerror}")
    return done


def simulators() -> list[dict]:
    if not shutil.which("xcrun"):
        return []
    try:
        r = subprocess.run(["xcrun", "simctl", "list", "devices", "-j"], capture_output=True, text=True, timeout=40)
        groups = json.loads(r.stdout)["devices"].values()
    except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
        return []
    return [{"what": f"simulator {d['name']} ({d['state']})", "gb": round(d.get("dataPathSize", 0) / 1e9, 1),
             "how": f"xcrun simctl erase {d['udid']}"}
            for g in groups for d in g if d.get("dataPathSize", 0) > 3e9]


def memory() -> list[str]:
    try:
        out = subprocess.run(["ps", "axo", "rss=,comm="], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    use: dict[str, list[int]] = {}
    for line in out.splitlines():
        rss, _, cmd = line.strip().partition(" ")
        use.setdefault(os.path.basename(cmd.strip()), []).append(int(rss))
    top = sorted(use.items(), key=lambda kv: -sum(kv[1]))[:6]
    return [f"{sum(v) / 1e6:.1f} GB  {k} x{len(v)}" for k, v in top]


def report(home: Path) -> dict:
    skip = {"Library", ".Trash", "Pictures", "Movies", "Music"}
    dirs = [p for p in home.iterdir() if p.is_dir() and not p.is_symlink() and p.name not in skip]
    with ThreadPoolExecutor(6) as pool:
        sizes = list(pool.map(size_kb, dirs))
    big = [{"what": f"~/{p.name}", "gb": round(kb / 1e6, 1), "how": "look inside first"}
           for p, kb in zip(dirs, sizes) if kb and kb > BIG_KB]
    unread = [f"~/{p.name}" for p, kb in zip(dirs, sizes) if kb is None]
    disk = shutil.disk_usage(home)
    return {"free_gb": round(disk.free / 1e9, 1), "total_gb": round(disk.total / 1e9),
            "needs_a_yes": sorted(simulators() + big, key=lambda b: -b["gb"]),
            "too_slow_to_size": unread, "memory": memory()}


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "report":
        print(json.dumps(report(Path.home()), indent=1))
    elif action == "clean":
        print("\n".join(clean(Path.home())) or "nothing old enough to clean")
    else:
        raise SystemExit(__doc__)
