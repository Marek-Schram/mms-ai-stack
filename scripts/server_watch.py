#!/usr/bin/env python3
"""Do the DNS servers still work, and is the home server healthy? Without DNS every device breaks.

  server_watch.py check   print {"alerts": [...]}: servers that just went down, once per outage
  server_watch.py ack     he was told: do not repeat these

Reads ~/hq/servers.json: {"home server": "100.64.0.1"}, or {"ip": "100.64.0.1", "report": ["ssh", ...]}
to also read the server's own check (server/net_health.py). With "mac": "aa:bb:cc:dd:ee:ff" it also sends
the server a wake signal at each check while it is away, so it turns on again after a power cut. Asks each address a real DNS question. Uses
addresses only, so it works when names do not. Down means 2 failed checks in a row. When this
computer itself has no internet, the check counts nothing.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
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


def wake(mac: str, to: tuple[str, int] = ("255.255.255.255", 9)) -> None:
    """Wake-on-LAN, for a server on the same network. A server that is on ignores it."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3):
            s.sendto(b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16, to)


def online() -> bool:
    return any(reachable(*place) for place in OUTSIDE)


def trouble(report: list[str], now: float) -> str:
    """What the server's own check says is broken, or "". DNS can work while the cable is dead."""
    try:
        r = subprocess.run([*report, "health"], capture_output=True, text=True, timeout=30)
        data = json.loads(r.stdout)
        if now - data["at"] > 900:
            return "stopped checking itself"
        parts = [name for name in data["failed"] if data["parts"][name]["fails"] >= 3]
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return "does not send its report"
    return f"works, but this part fails: {', '.join(parts)}" if parts else ""


def check(now: float | None = None) -> dict:
    now = now or time.time()
    base = hq_watch.hq_dir()
    path = base / "state" / "servers.json"
    old = hq_watch.load(path, {})
    new = {}
    for name, entry in hq_watch.load(base / "servers.json", {}).items():
        entry = entry if isinstance(entry, dict) else {"ip": entry}
        ip, report = entry["ip"], entry.get("report")
        if dns_answers(ip):
            why = trouble(report, now) if report else ""
            if not why:
                continue
            name += " (report)"  # its own alert, apart from a full outage
        else:
            on = reachable(ip, 22)
            if not on and entry.get("mac"):
                try:
                    wake(entry["mac"])  # before the internet check: after a power cut the router is slow
                except OSError:
                    pass
            if not online():
                return {"alerts": []}
            why = "is on, but its DNS does not answer" if on else "is off or not reachable"
        was = old.get(name, {"since": now, "seen": 0, "told": False})
        since = time.strftime("%H:%M", time.localtime(was["since"]))
        new[name] = was | {"seen": was["seen"] + 1, "text": f"Your {name.removesuffix(' (report)')} {why} (since about {since})"}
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
