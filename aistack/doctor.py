"""Health check for this machine. Prints a short summary first, details after.

Exit code: 0 all core checks pass, 1 a core check failed. Lanes that are not
installed on this machine are warnings, not failures (the Zenbook has no local
model, for example).
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from . import config, lanes, proxy


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    core: bool = True


def run_checks(include_network: bool = True) -> list[Check]:
    checks: list[Check] = []
    checks.append(Check("python >= 3.11", sys.version_info >= (3, 11), sys.version.split()[0]))
    machine = config.current_machine()
    checks.append(Check("machine file", machine is not None,
                        machine.name if machine else "no config/machines/*.toml matches this hostname; set AISTACK_MACHINE",
                        core=False))
    brain = config.brain_path()
    checks.append(Check("second brain", (brain / "AGENTS.md").is_file(), str(brain)))
    hermes = shutil.which("hermes")
    checks.append(Check("hermes on PATH", bool(hermes), hermes or "install: see docs/setup.md", core=False))
    hconf = Path.home() / ".hermes" / "config.yaml"
    checks.append(Check("hermes config", hconf.is_file(), str(hconf), core=False))
    try:
        lanes_cfg = config.load_lanes()
        checks.append(Check("lanes.toml", True, f"{len(lanes_cfg.get('lanes', {}))} lanes"))
    except Exception as exc:  # noqa: BLE001 - report any config error
        checks.append(Check("lanes.toml", False, str(exc)))
        lanes_cfg = {"lanes": {}}
    for name, spec in lanes_cfg.get("lanes", {}).items():
        if not spec.get("enabled", True):
            continue
        if spec["kind"] == "http" and not include_network:
            continue
        ok, detail = lanes.is_up(name, spec)
        checks.append(Check(f"lane {name}", ok, detail, core=False))
    auth_dir = Path(os.path.expanduser(os.environ.get("AISTACK_PROXY_AUTH_DIR", "~/.cli-proxy-api")))
    banned = [f for f in proxy.check_auth_dir(auth_dir) if f.status == "banned"]
    checks.append(Check("proxy logins within terms", not banned,
                        "none banned" if not banned else ", ".join(f"{f.where} ({f.channel})" for f in banned)))
    return checks


def summary(checks: list[Check]) -> str:
    core_fail = [c for c in checks if c.core and not c.ok]
    warn = [c for c in checks if not c.core and not c.ok]
    up = [c.name.removeprefix("lane ") for c in checks if c.name.startswith("lane ") and c.ok]
    lines = [
        f"status: {'OK' if not core_fail else 'FAIL'} ({len(checks) - len(core_fail) - len(warn)}/{len(checks)} checks pass)",
        f"lanes up: {', '.join(up) or 'none'}",
        f"failures: {', '.join(c.name for c in core_fail) or 'none'}",
        f"warnings: {', '.join(c.name for c in warn) or 'none'}",
        "details: aistack doctor --verbose",
    ]
    return "\n".join(lines)
