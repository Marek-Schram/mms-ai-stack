#!/usr/bin/env python3
"""Opens Talk and draw, or the whole board, to Marek's own devices over Tailscale, and says who may come in. Never the internet.

`tailscale serve` takes the https request on the private network, adds the name of the Tailscale user and
passes it to the board, which still listens on 127.0.0.1 only. The allowed user and address are in
~/hq/board.json (private). HQ_TAILSCALE changes where the tailscale command is.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hq_watch

APP = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def path() -> Path:
    return hq_watch.hq_dir() / "board.json"


def saved() -> dict:
    found = hq_watch.load(path(), {})
    return found if isinstance(found, dict) else {}


def access() -> tuple[str, str]:
    """(address, allowed user), or two empty texts when it is not shared."""
    host, user = saved().get("host"), saved().get("user")
    return (host, user) if isinstance(host, str) and isinstance(user, str) and host and user else ("", "")


def board_open() -> bool:
    """May his other devices use the whole board, not only Talk and draw?"""
    return saved().get("board") is True


def from_far(headers) -> bool:
    """Did this come through a proxy? Then a local-looking Host proves nothing."""
    return any(name.lower().startswith(("tailscale-", "x-forwarded-", "forwarded")) for name in headers.keys())


def may_enter(headers) -> bool:
    """Only the one allowed user, on the one address, and never through Funnel (the internet)."""
    host, user = access()
    return bool(host) and headers.get_all("Host") == [host] and headers.get_all("Tailscale-User-Login") == [user] \
        and headers.get("Tailscale-Funnel-Request") is None


def tailscale(*args: str) -> str:
    command = os.environ.get("HQ_TAILSCALE") or shutil.which("tailscale") or APP
    try:
        r = subprocess.run([command, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"hq_board: tailscale did not answer ({type(exc).__name__})") from None
    if r.returncode:
        raise SystemExit(f"hq_board: tailscale said no: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


def share(port: int, board: bool = False) -> str:
    status = json.loads(tailscale("status", "--json"))
    host = status.get("Self", {}).get("DNSName", "").rstrip(".")
    user = status.get("User", {}).get(str(status.get("Self", {}).get("UserID")), {}).get("LoginName", "")
    if status.get("BackendState") != "Running" or not user or host not in (status.get("CertDomains") or []):
        raise SystemExit("hq_board: Tailscale is off, or HTTPS certificates are not turned on for it")
    now = json.loads(tailscale("serve", "status", "--json") or "{}") or {}
    if any((now.get("AllowFunnel") or {}).values()):
        raise SystemExit("hq_board: Funnel is on, so this could reach the internet. Turn it off first")
    used = (now.get("Web") or {}).get(f"{host}:443", {}).get("Handlers") or {}
    ours = {f"http://127.0.0.1:{p}" for p in (port, saved().get("port"))}
    if any(at != "/" or to.get("Proxy") not in ours for at, to in used.items()):
        raise SystemExit("hq_board: another page already uses the https address of this computer")
    hq_watch.save(path(), {"host": host, "user": user, "port": port} | ({"board": True} if board else {}))
    tailscale("serve", "--bg", "--https=443", f"http://127.0.0.1:{port}")
    return f"https://{host}/" if board else f"https://{host}/talk"


def unshare() -> None:
    path().unlink(missing_ok=True)  # first: from now on the board refuses
    tailscale("serve", "--https=443", "off")
