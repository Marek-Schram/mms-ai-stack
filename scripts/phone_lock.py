#!/usr/bin/env python3
"""One agent per test phone. Take a phone before use and give it back after. No AI.

  phone_lock.py take PHONE WHO [MINUTES]   exit 0 = yours (default 45 minutes), 1 = busy
  phone_lock.py free PHONE WHO             give it back
  phone_lock.py list

A lock ends by itself when its time is up, so a dead agent never keeps a phone.
WHO is the T3 Code thread id. Locks live in ~/.aistack/phones on the computer the phone is on.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
    import msvcrt


def path() -> Path:
    p = Path(os.environ.get("AISTACK_PHONES") or Path.home() / ".aistack" / "phones") / "locks.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def hold(lock) -> None:
    """Wait for this file. The lock ends when the file closes."""
    if fcntl:
        fcntl.flock(lock, fcntl.LOCK_EX)
    else:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)  # tries for 10 seconds, then OSError


def change(fn):
    with open(path().with_suffix(".lock"), "a") as lock:
        hold(lock)
        try:
            locks = json.loads(path().read_text())
        except (OSError, ValueError):
            locks = {}
        locks = {k: v for k, v in locks.items() if v["until"] > time.time()}
        result = fn(locks)
        path().write_text(json.dumps(locks, indent=1))
        return result


def take(phone: str, who: str, minutes: float = 45) -> tuple[bool, str]:
    def fn(locks):
        held = locks.get(phone)
        if held and held["who"] != who:
            return False, f"{phone} is in use by {held['who']} for {(held['until'] - time.time()) / 60:.0f} more minutes"
        locks[phone] = {"who": who, "until": time.time() + minutes * 60}
        return True, f"{phone} is yours for {minutes:.0f} minutes"
    return change(fn)


def free(phone: str, who: str) -> tuple[bool, str]:
    def fn(locks):
        if phone in locks and locks[phone]["who"] != who:
            return False, f"{phone} belongs to {locks[phone]['who']}"
        locks.pop(phone, None)
        return True, f"{phone} is free"
    return change(fn)


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["take"] and len(a) in (3, 4):
        ok, msg = take(a[1], a[2], float(a[3]) if len(a) == 4 else 45)
    elif a[:1] == ["free"] and len(a) == 3:
        ok, msg = free(a[1], a[2])
    elif a == ["list"]:
        ok, msg = True, change(lambda locks: "\n".join(f"{k}: {v['who']}" for k, v in locks.items()) or "all free")
    else:
        raise SystemExit(__doc__)
    print(msg)
    sys.exit(0 if ok else 1)
