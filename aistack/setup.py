"""Per-machine setup: Hermes config block, MCP config for each harness, skill sync.

Skills live once in `skills/` and are copied (never symlinked) into each harness:
  hermes  ~/.hermes/skills/aistack-<name>
  claude  ~/.claude/skills/aistack-<name>        (Claude Code)
  agents  ~/.agents/skills/aistack-<name>        (Codex; Antigravity reads .agents/skills too)
Copies, not symlinks, because some harnesses refuse symlinked SKILL.md files.
The copy's `name:` is rewritten to the folder name, as the Agent Skills spec asks.
Nothing here edits a harness's own config file; it prints the block to paste.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import config

SKILLS_SRC = config.REPO_ROOT / "skills"
PREFIX = "aistack-"
TARGETS = {
    "hermes": Path("~/.hermes/skills"),
    "claude": Path("~/.claude/skills"),
    "agents": Path("~/.agents/skills"),
}
HARNESSES = ("hermes", "claude-code", "codex", "agy", "t3code")


def hermes_config_block(machine: config.Machine | None) -> str:
    proxy = (machine.endpoints.get("cliproxy") if machine else None) or "http://127.0.0.1:8317/v1"
    name = machine.name if machine else "unknown-machine"
    return f"""# ~/.hermes/config.yaml block for {name} (from `aistack setup hermes`).
# Main model: run `hermes model` and pick "ChatGPT or Codex Subscription" (your Plus plan,
# allowed: Hermes is an official Sign in with ChatGPT partner).
# Local model through CLIProxyAPI: switch with `hermes model` -> custom endpoint, or paste:
model:
  default: local-qwen
  provider: custom
  base_url: {proxy}
  key_env: AISTACK_PROXY_KEY   # set in ~/.hermes/.env, never in this repo
"""


def mcp_config(harness: str) -> str:
    """How to register the aistack MCP server in one harness."""
    if harness == "hermes":
        return """# Add to ~/.hermes/config.yaml, then restart Hermes.
mcp_servers:
  aistack:
    command: aistack
    args: ["mcp", "--src", "hermes"]
    timeout: 120
"""
    if harness == "claude-code":
        return "claude mcp add --scope user aistack -- aistack mcp --src claude-code\n"
    if harness == "codex":
        return """# Add to ~/.codex/config.toml
[mcp_servers.aistack]
command = "aistack"
args = ["mcp", "--src", "codex"]
"""
    if harness == "agy":
        return """# Add to Antigravity's mcp_config.json (path: see `agy --help` or the Antigravity MCP docs).
{"mcpServers": {"aistack": {"command": "aistack", "args": ["mcp", "--src", "agy"]}}}
"""
    if harness == "t3code":
        from .agents import t3code_block
        return t3code_block()
    raise ValueError(f"unknown harness {harness}; pick one of {', '.join(HARNESSES)}")


def skill_names() -> list[str]:
    return sorted(p.name for p in SKILLS_SRC.iterdir() if (p / "SKILL.md").is_file())


def _rename_skill(text: str, new_name: str) -> str:
    return re.sub(r"(?m)^name:\s*.*$", f"name: {new_name}", text, count=1)


def sync_skills(target: str, dest: Path | None = None) -> list[Path]:
    """Copy every skill into one harness's skills dir. Replaces only aistack-* folders."""
    if target not in TARGETS:
        raise ValueError(f"unknown target {target}; pick one of {', '.join(TARGETS)}")
    base = Path(dest or TARGETS[target].expanduser())
    base.mkdir(parents=True, exist_ok=True)
    written = []
    for name in skill_names():
        folder = base / f"{PREFIX}{name}"
        if folder.is_symlink() or folder.is_file():
            folder.unlink()
        elif folder.exists():
            shutil.rmtree(folder)
        shutil.copytree(SKILLS_SRC / name, folder, symlinks=False)
        skill = folder / "SKILL.md"
        skill.write_text(_rename_skill(skill.read_text(), folder.name))
        written.append(folder)
    return written
