#!/usr/bin/env python3
"""Home server: check each part of the network on its own, and repair only the part that failed.

  net_health.py run      one check round, with a repair if one is due (the systemd timer calls this)
  net_health.py status   print the last result and recent repairs

Rules:
- A repair needs 3 failed rounds in a row, and proof that the parts below it work. No internet means
  no restarts: a restart cannot fix the provider.
- At most 3 repairs per part in 24 hours, with a longer wait each time. It never reboots.
  Only joining the backup Wi-Fi again may happen more often.
- Changes and repairs go to the journal and to the log file. Settings: /etc/net-health.json.
"""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CONFIG = Path(os.environ.get("NET_HEALTH_CONFIG", "/etc/net-health.json"))
DEFAULTS = {
    "iface": "eth0", "gateway": "192.168.1.1", "state_dir": "/var/lib/net-health", "log": "/var/log/net-health.log",
    "outside": [["1.1.1.1", 443], ["8.8.8.8", 443], ["9.9.9.9", 443]], "public_dns": ["1.1.1.1", "9.9.9.9"],
    "pihole": ["127.0.0.1", 53], "pihole_upstream": ["1.1.1.1"], "own_name": "controlplane.tailscale.com",
    "pihole_unit": "pihole-FTL", "tailscale_unit": "tailscaled", "resolver_unit": "systemd-resolved",
    "wifi": "", "wifi_unit": "",  # a backup next to the cable. Empty: none
}
FAILS, MAX_REPAIRS, WAIT, DAY = 3, 3, 300, 86400
REJOINS = 100  # joining an idle Wi-Fi again disturbs nothing, so it may happen every 5 minutes


def call(*cmd: str, timeout: int = 20) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 124, type(exc).__name__


def connects(ip: str, port: int) -> bool:
    try:
        socket.create_connection((ip, port), 3).close()
        return True
    except OSError:
        return False


def dns(ip: str, name: str, port: int = 53, ok: tuple[int, ...] = (0,)) -> bool:
    """True when the server at ip answers with one of the ok codes (0 found, 3 no such name)."""
    labels = b"".join(bytes([len(p)]) + p.encode() for p in name.split("."))
    for _ in range(2):
        tag = os.urandom(2)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(3)
            try:
                s.connect((ip, port))
                s.send(tag + struct.pack(">HHHHH", 0x100, 1, 0, 0, 0) + labels + b"\0\0\1\0\1")
                reply = s.recv(4096)
            except OSError:
                continue
        if len(reply) >= 12 and reply[:2] == tag and reply[3] & 15 in ok:
            return True
    return False


def tailscale(port: int = 53) -> tuple[bool, str, bool]:
    """(online, state, Pi-hole answers on the Tailscale address, which is the one the devices use)."""
    code, out = call("tailscale", "status", "--json", "--peers=false")
    try:
        d = json.loads(out)
    except ValueError:
        return False, f"no answer (code {code})", False
    state = d.get("BackendState", "?")
    me = d.get("Self") or {}
    own = [ip for ip in me.get("TailscaleIPs") or [] if "." in ip]
    return state == "Running" and bool(me.get("Online")), state, bool(own) and dns(own[0], "pi.hole", port)


def look(c: dict) -> dict:
    """{part: True or False}. Each part is tested by itself."""
    try:
        cable = Path(f"/sys/class/net/{c['iface']}/carrier").read_text().strip() == "1"
    except OSError:
        cable = False  # the interface is off or gone
    fresh = f"{os.urandom(5).hex()}.example.com"  # never in a cache, so it must go to the upstream
    tests = {
        "gateway": lambda: call("ping", "-c", "2", "-i", "0.3", "-W", "2", c["gateway"])[0] == 0,
        "internet": lambda: any(connects(*o) for o in c["outside"]),
        "public_dns": lambda: any(dns(ip, "example.com") for ip in c["public_dns"]),
        # The way tailscaled looks it up. Not 127.0.0.53: Pi-hole answers on every local address.
        "own_dns": lambda: call("getent", "ahostsv4", c["own_name"], timeout=15)[0] == 0,
        "pihole": lambda: dns(c["pihole"][0], "pi.hole", c["pihole"][1]),
        "pihole_forward": lambda: dns(c["pihole"][0], fresh, c["pihole"][1], ok=(0, 3)),
        "pihole_upstream": lambda: any(dns(ip, "example.com") for ip in c["pihole_upstream"]),
        "tailscale": lambda: tailscale(c["pihole"][1]),
    }
    if c["wifi"]:
        tests["backup_wifi"] = lambda: call("ping", "-I", c["wifi"], "-c", "4", "-i", "0.3", "-W", "2", c["gateway"])[0] == 0
    with ThreadPoolExecutor(len(tests)) as pool:  # at the same time: in an outage each one waits for its timeout
        found = {name: job.result() for name, job in {n: pool.submit(t) for n, t in tests.items()}.items()}
    online, state, tailnet_dns = found.pop("tailscale")
    return {"cable": cable} | found | {"tailscale": online, "tailnet_dns": tailnet_dns, "tailscale_state": state}


def faults(r: dict) -> dict[str, str]:
    """{failed part: repair}. An empty repair means: report it, a restart here cannot help."""
    out = {}
    if not r.get("backup_wifi", True):
        out["backup_wifi"] = "rejoin"  # sorted first: without the cable it is the quickest way back
    if not r["cable"]:
        out["cable"] = "bounce"
    elif not r["gateway"]:
        out["gateway"] = "" if r["internet"] else "renew"  # some routers ignore ping
    if not r["internet"]:
        out["internet"] = ""
    elif not r["public_dns"]:
        out["public_dns"] = ""
    elif not r["own_dns"]:
        out["own_dns"] = "resolver"
    if not r["pihole"]:
        out["pihole"] = "pihole"
    elif not r["pihole_forward"]:
        out["pihole_forward"] = "pihole" if r["internet"] and r["pihole_upstream"] else ""
    if not r["tailscale"]:
        waits_for_person = r["tailscale_state"] in ("NeedsLogin", "NeedsMachineAuth", "Stopped")
        ready = r["internet"] and r["own_dns"] and not waits_for_person
        out["tailscale"] = "tailscale" if ready else ""
    elif r["pihole"] and not r["tailnet_dns"]:
        out["tailnet_dns"] = "tailscale"  # its network card lost the address: a restart puts it back
    return out


def due(part: dict, now: float, kind: str) -> bool:
    """3 failures in a row, under the daily limit, and past the wait: 5, then 10 minutes."""
    most, grow = (REJOINS, 1) if kind == "rejoin" else (MAX_REPAIRS, 2)
    done = [t for t in part["repairs"] if now - t < DAY]
    part["repairs"] = done
    return part["fails"] >= FAILS and len(done) < most and (not done or now - done[-1] >= WAIT * grow ** (len(done) - 1))


def repair(kind: str, c: dict) -> bool:
    if kind == "bounce":  # only without a carrier, so no working connection is cut
        call("ip", "link", "set", c["iface"], "down")
        time.sleep(2)
        return call("ip", "link", "set", c["iface"], "up")[0] == 0
    if kind == "renew":
        return call("networkctl", "reconfigure", c["iface"])[0] == 0
    unit = c[{"rejoin": "wifi_unit", "resolver": "resolver_unit", "pihole": "pihole_unit", "tailscale": "tailscale_unit"}[kind]]
    call("systemctl", "reset-failed", unit)
    return call("systemctl", "restart", unit, timeout=90)[0] == 0


def log(c: dict, line: str) -> None:
    print(line)
    with open(c["log"], "a") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {line}\n")


def run(c: dict, now: float | None = None, fix=repair, see=look) -> dict:
    now = now or time.time()
    path = Path(c["state_dir"]) / "status.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        parts = json.loads(path.read_text())["parts"]
    except (OSError, ValueError, KeyError):
        parts = {}
    seen = see(c)
    bad = faults(seen)
    for name in sorted(set(parts) | set(bad)):
        p = parts.setdefault(name, {"fails": 0, "since": now, "repairs": []})
        if name not in bad:
            if p["fails"] >= FAILS:
                log(c, f"{name}: works again after {(now - p['since']) / 60:.0f} minutes")
            p["fails"] = 0
            p["repairs"] = [t for t in p["repairs"] if now - t < DAY]
            continue
        p["fails"] += 1
        if p["fails"] == 1:
            p["since"] = now
        if p["fails"] == FAILS:
            log(c, f"{name}: failed {FAILS} times in a row" + ("" if bad[name] else ". No restart: it cannot help here"))
        if bad[name] and due(p, now, bad[name]):
            p["repairs"].append(now)
            log(c, f"{name}: repair {len(p['repairs'])} in 24 hours ({bad[name]})")
            if not fix(bad[name], c):
                log(c, f"{name}: the repair command failed")
            break  # one repair per round, then look again
    out = {"at": now, "ok": not bad, "checks": seen, "failed": sorted(bad), "parts": parts}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, indent=1))
    tmp.chmod(0o644)
    tmp.replace(path)
    return out


def status(c: dict) -> str:
    try:
        s = json.loads((Path(c["state_dir"]) / "status.json").read_text())
    except (OSError, ValueError):
        return "No check has run yet."
    age = time.time() - s["at"]
    lines = [f"{'ALL GOOD' if s['ok'] else 'PROBLEM: ' + ', '.join(s['failed'])} ({age:.0f} seconds ago)"]
    if age > 600:
        lines[0] = f"THE CHECK ITSELF STOPPED {age / 60:.0f} minutes ago"
    lines += [f"  {k:16} {'ok' if v is True else 'FAILED' if v is False else v}" for k, v in s["checks"].items()]
    lines += [f"  repairs in 24 hours: {n} x{len(p['repairs'])}" for n, p in s["parts"].items() if p["repairs"]]
    return "\n".join(lines)


if __name__ == "__main__":
    settings = DEFAULTS | (json.loads(CONFIG.read_text()) if CONFIG.exists() else {})
    if sys.argv[1:] == ["run"]:
        run(settings)
    elif sys.argv[1:] == ["status"]:
        print(status(settings))
    else:
        raise SystemExit(__doc__)
