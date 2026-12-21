"""Load repo config (TOML) and pick the current machine.

Config lives in the repo so every machine shares it:
  config/lanes.toml        AI lanes (plans and local models)
  config/privacy.toml      what counts as private
  config/machines/*.toml   one file per machine (Mac mini, Zenbook, server)

The machine is picked by, in order:
  1. AISTACK_MACHINE env var (file name without .toml)
  2. a machine file whose `hostnames` list holds this computer's hostname
  3. nothing: commands still work with defaults, and `doctor` warns
"""

from __future__ import annotations

import os
import socket
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(os.environ.get("AISTACK_CONFIG", REPO_ROOT / "config"))


def _read_toml(path: Path) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


@dataclass
class Machine:
    name: str
    hostnames: list[str] = field(default_factory=list)
    brain_path: str = "~/second-brain"
    roles: list[str] = field(default_factory=list)
    endpoints: dict[str, str] = field(default_factory=dict)

    @property
    def brain(self) -> Path:
        return Path(os.path.expanduser(self.brain_path))


def load_lanes(config_dir: Path | None = None) -> dict:
    return _read_toml((config_dir or CONFIG_DIR) / "lanes.toml")


def load_privacy(config_dir: Path | None = None) -> dict:
    return _read_toml((config_dir or CONFIG_DIR) / "privacy.toml")


def list_machines(config_dir: Path | None = None) -> list[Machine]:
    mdir = (config_dir or CONFIG_DIR) / "machines"
    out = []
    for path in sorted(mdir.glob("*.toml")):
        data = _read_toml(path)
        out.append(
            Machine(
                name=path.stem,
                hostnames=[h.lower() for h in data.get("hostnames", [])],
                brain_path=data.get("brain_path", "~/second-brain"),
                roles=list(data.get("roles", [])),
                endpoints=dict(data.get("endpoints", {})),
            )
        )
    return out


def current_machine(config_dir: Path | None = None) -> Machine | None:
    machines = list_machines(config_dir)
    wanted = os.environ.get("AISTACK_MACHINE")
    if wanted:
        for m in machines:
            if m.name == wanted:
                return m
        raise SystemExit(f"AISTACK_MACHINE={wanted} has no file in config/machines/")
    host = socket.gethostname().lower().split(".")[0]
    for m in machines:
        if host in m.hostnames:
            return m
    return None


def brain_path(config_dir: Path | None = None) -> Path:
    """Second-brain folder: AISTACK_BRAIN wins, then the machine file."""
    env = os.environ.get("AISTACK_BRAIN")
    if env:
        return Path(os.path.expanduser(env))
    m = current_machine(config_dir)
    if m:
        return m.brain
    return Path(os.path.expanduser("~/second-brain"))


def data_dir() -> Path:
    """Per-machine state (search index, usage ledger). Never committed."""
    base = os.environ.get("AISTACK_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "aistack"
    )
    path = Path(base)
    path.mkdir(parents=True, exist_ok=True)
    return path


def endpoint(name: str, config_dir: Path | None = None) -> str | None:
    """An endpoint URL for this machine, e.g. 'local_llm' or 'cliproxy'."""
    m = current_machine(config_dir)
    if m and name in m.endpoints:
        return m.endpoints[name]
    return None
