#!/usr/bin/env python3
"""Does the home server still work? It answers DNS for every device, so its silence breaks them all.

  server_watch.py check   print {"alerts": [...]}: servers that just went down, once per outage
  server_watch.py ack     he was told: do not repeat these

Reads ~/hq/servers.json: {"home server": "100.64.0.1"}. Asks each address a real DNS question. Uses
addresses only, so it works when names do not. Down means 2 failed checks in a row. When this
computer itself has no internet, the check counts nothing.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hq_watch

CHECKS = 2
OUTSIDE = (("1.1.1.1", 443), ("8.8.8.8", 443))


def dns_answers(ip: str, name: str = "example.com", port: int = 53, wait: float = 3) -> bool:
    """True when the server at ip answers a question for name, tried twice."""
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
    for _ in range(2):
        tag = os.urandom(2)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(wait)
            try:
                s.connect((ip, port))
                s.send(tag + struct.pack(">HHHHH", 0x100, 1, 0, 0, 0) + labels + b"\0\0\1\0\1")
                reply = s.recv(512)
            except OSError:
                continue
        if len(reply) >= 12 and reply[:2] == tag and reply[3] & 15 == 0:
            return True
    return False


def reachable(ip: str, port: int, wait: float = 3) -> bool:
    try:
        socket.create_connection((ip, port), wait).close()
        return True
    except ConnectionRefusedError:
        return True  # it refused, so it is on
    except OSError:
        return False


def online() -> bool:
    return any(reachable(*place) for place in OUTSIDE)


def check(now: float | None = None) -> dict:
    now = now or time.time()
    base = hq_watch.hq_dir()
    path = base / "state" / "servers.json"
    old = hq_watch.load(path, {})
    new = {}
    for name, ip in hq_watch.load(base / "servers.json", {}).items():
        if dns_answers(ip):
            continue
        if not online():
            return {"alerts": []}
        was = old.get(name, {"since": now, "seen": 0, "told": False})
        why = "is on, but its DNS (Pi-hole) does not answer" if reachable(ip, 22) else "is off or not reachable"
        since = time.strftime("%H:%M", time.localtime(was["since"]))
        new[name] = was | {"seen": was["seen"] + 1, "text": f"Your {name} {why} since about {since}"}
    hq_watch.save(path, new)
    return {"alerts": [v["text"] for v in new.values() if v["seen"] >= CHECKS and not v["told"]]}


def ack() -> None:
    path = hq_watch.hq_dir() / "state" / "servers.json"
    data = hq_watch.load(path, {})
    for v in data.values():
        v["told"] = v["told"] or v["seen"] >= CHECKS
    hq_watch.save(path, data)


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) == 2 else ""
    if action == "check":
        print(json.dumps(check()))
    elif action == "ack":
        ack()
    else:
        raise SystemExit(__doc__)
