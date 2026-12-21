"""Hermes Agent setup: print the config block for this machine and install skills.

Hermes keeps its config in ~/.hermes/config.yaml and skills in ~/.hermes/skills/.
This module never rewrites config.yaml (Hermes edits it too). It prints the block
to paste, and copies only the aistack skills, each in its own folder.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from . import config

SKILLS_SRC = config.REPO_ROOT / "hermes" / "skills"
PREFIX = "aistack-"


def config_block(machine: config.Machine | None) -> str:
    proxy = (machine.endpoints.get("cliproxy") if machine else None) or "http://127.0.0.1:8317/v1"
    name = machine.name if machine else "unknown-machine"
    return f"""# ~/.hermes/config.yaml block for {name} (from `aistack hermes config`).
# Main model: run `hermes model` and pick "ChatGPT or Codex Subscription" (your Plus plan,
# allowed: Hermes is an official Sign in with ChatGPT partner).
# Local model through CLIProxyAPI: switch with `hermes model` -> custom endpoint, or paste:
model:
  default: local-qwen
  provider: custom
  base_url: {proxy}
  key_env: AISTACK_PROXY_KEY   # set in ~/.hermes/.env, never in this repo
"""


def skill_names() -> list[str]:
    return sorted(p.name for p in SKILLS_SRC.iterdir() if (p / "SKILL.md").is_file())


def install_skills(dest: Path | None = None) -> list[Path]:
    dest = Path(dest or Path.home() / ".hermes" / "skills")
    dest.mkdir(parents=True, exist_ok=True)
    written = []
    for name in skill_names():
        target = dest / f"{PREFIX}{name}"
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(SKILLS_SRC / name, target)
        written.append(target)
    return written
