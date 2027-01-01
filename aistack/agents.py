"""One Hermes agent per project: check config/agents.toml and write agents/<name>/.

Each agents/<name>/ folder is a Hermes agent distribution (Hermes 1.0.6+):
distribution.yaml, config.yaml and SOUL.md. Install it with
`hermes profile install ./agents/<name> --alias`.

The YAML files are written as JSON, which is valid YAML. That keeps this
module standard-library only, and tests can read the files back with json.
Nothing here starts Hermes or changes ~/.hermes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import config

AGENTS_DIR = config.REPO_ROOT / "agents"
SKILL_PREFIX = "aistack-"
MAX_MCP = 3
NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,20}$")
HERMES_REQUIRES = ">=1.0.6"
MCP_KEYS = ("command", "args", "env", "url", "headers", "timeout", "lazy",
            "idle_timeout_seconds", "tools")
T3_KEYS = ("command", "args", "env", "url", "headers")  # T3 Code's mcpServers fields

COMMON_SOUL = """
Rules for every agent:
- Write to Marek in short, plain sentences. Answer first. No em dashes.
- Search the second brain with brain_search before you ask him for context.
- Save a lasting fact he states with brain_note. Use stated only for his own words.
- Private notes go only to local models. Never paste them into a cloud lane.
- Never send, post, pay, buy, delete or change an account without his yes.
"""


class AgentError(ValueError):
    pass


@dataclass
class Agent:
    name: str
    title: str
    description: str
    mcp: list[str]
    clis: list[str]
    skills: list[str]
    soul: str
    default: bool = False
    model: dict = field(default_factory=dict)
    t3_project: str = ""


def load_catalog(config_dir: Path | None = None) -> dict:
    return config._read_toml((config_dir or config.CONFIG_DIR) / "catalog.toml")


def skill_info(skills_dir: Path | None = None) -> dict[str, str]:
    """Skill folder name -> description from its SKILL.md frontmatter."""
    out = {}
    for p in sorted((skills_dir or config.REPO_ROOT / "skills").glob("*/SKILL.md")):
        m = re.search(r"(?m)^description:\s*(.+)$", p.read_text(encoding="utf-8"))
        out[p.parent.name] = m.group(1).strip().strip('"') if m else ""
    return out


def load_agents(config_dir: Path | None = None, skills_dir: Path | None = None) -> list[Agent]:
    """Read agents.toml and check it against the catalog. Raises AgentError on any problem."""
    data = config._read_toml((config_dir or config.CONFIG_DIR) / "agents.toml").get("agents", {})
    catalog = load_catalog(config_dir)
    skills = skill_info(skills_dir)
    agents, errors = [], []
    for name, raw in data.items():
        a = Agent(name=name, title=raw.get("title", name), description=raw.get("description", ""),
                  mcp=list(raw.get("mcp", [])), clis=list(raw.get("clis", [])),
                  skills=list(raw.get("skills", [])), soul=raw.get("soul", "").strip(),
                  default=bool(raw.get("default", False)), model=dict(raw.get("model", {})),
                  t3_project=raw.get("t3_project", ""))
        if not NAME_RE.match(name):
            errors.append(f"{name}: name must be lowercase letters, digits or -, 2-21 chars")
        if not a.description:
            errors.append(f"{name}: needs a description")
        if len(a.mcp) > MAX_MCP:
            errors.append(f"{name}: {len(a.mcp)} MCP servers, keep it to {MAX_MCP} or fewer")
        for kind, names, known in (("mcp", a.mcp, catalog.get("mcp", {})),
                                   ("cli", a.clis, catalog.get("cli", {})),
                                   ("skill", a.skills, skills)):
            if len(set(names)) != len(names):
                errors.append(f"{name}: {kind} list has a duplicate")
            errors += [f"{name}: unknown {kind} '{n}' (add it to catalog.toml or skills/ first)"
                       for n in names if n not in known]
        agents.append(a)
    if sum(a.default for a in agents) > 1:
        errors.append("only one agent can be default = true")
    if errors:
        raise AgentError("\n".join(errors))
    return agents


def mcp_servers(agent: Agent, catalog: dict) -> dict:
    """The Hermes mcp_servers block for one agent."""
    out = {}
    for name in agent.mcp:
        entry = {k: v for k, v in catalog["mcp"][name].items() if k in MCP_KEYS}
        if name == "aistack":
            entry["args"] = list(entry.get("args", [])) + ["--src", f"hermes-{agent.name}"]
        out[name] = entry
    return out


def hermes_config(agent: Agent, catalog: dict, all_skills: list[str]) -> dict:
    cfg: dict = {}
    if agent.model:
        cfg["model"] = agent.model
    cfg["mcp_servers"] = mcp_servers(agent, catalog)
    cfg["skills"] = {
        # `aistack setup skills` copies every aistack skill to ~/.agents/skills.
        "external_dirs": ["~/.agents/skills"],
        # Hide the aistack skills this agent does not need (fewer tokens per turn).
        "disabled": sorted(SKILL_PREFIX + s for s in all_skills if s not in agent.skills),
    }
    cfg["tools"] = {"tool_search": {"enabled": "auto"}}  # Hermes default, written so it stays on
    return cfg


def soul(agent: Agent) -> str:
    return f"# {agent.title}\n\n{agent.soul}\n{COMMON_SOUL}"


def distribution(agent: Agent) -> dict:
    return {"name": agent.name, "version": "1.0.0", "description": agent.description,
            "hermes_requires": HERMES_REQUIRES, "author": "Marek Schram",
            "env_requires": []}


def render(agent: Agent, catalog: dict, all_skills: list[str]) -> dict[str, str]:
    """File name -> text for one agent folder."""
    dump = lambda obj: json.dumps(obj, indent=2) + "\n"  # noqa: E731
    return {
        "distribution.yaml": dump(distribution(agent)),
        "config.yaml": dump(hermes_config(agent, catalog, all_skills)),
        "SOUL.md": soul(agent),
    }


def to_yaml(obj: dict, indent: int = 0) -> str:
    """Block YAML for nested dicts. Scalars and lists are written as JSON, which YAML reads as is."""
    lines = []
    for key, value in obj.items():
        pad = "  " * indent
        if isinstance(value, dict) and value:
            lines.append(f"{pad}{key}:")
            lines.append(to_yaml(value, indent + 1).rstrip("\n"))
        else:
            lines.append(f"{pad}{key}: {json.dumps(value)}")
    return "\n".join(lines) + "\n"


def default_block(agent: Agent, catalog: dict, all_skills: list[str]) -> str:
    """What to paste into ~/.hermes/config.yaml for the default agent."""
    cfg = hermes_config(agent, catalog, all_skills)
    return ("# Paste into ~/.hermes/config.yaml. If a top-level key is already there, merge by hand.\n"
            + to_yaml(cfg))


def build(out_dir: Path | None = None, check: bool = False, config_dir: Path | None = None,
          skills_dir: Path | None = None) -> list[str]:
    """Write agents/<name>/ for every non-default agent. With check, write nothing and
    return the paths that are missing, stale or no longer in agents.toml."""
    out = Path(out_dir or AGENTS_DIR)
    agents = load_agents(config_dir, skills_dir)
    catalog = load_catalog(config_dir)
    all_skills = list(skill_info(skills_dir))
    changed, wanted = [], set()
    for a in agents:
        if a.default:
            continue
        wanted.add(a.name)
        for fname, text in render(a, catalog, all_skills).items():
            path = out / a.name / fname
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                changed.append(path.relative_to(out.parent).as_posix())
                if not check:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(text, encoding="utf-8")
    if out.exists():
        for extra in sorted(p for p in out.iterdir() if p.is_dir() and p.name not in wanted):
            changed.append(f"{extra.relative_to(out.parent).as_posix()} (not in agents.toml: delete it)")
    return changed


def t3code_block(config_dir: Path | None = None, skills_dir: Path | None = None) -> str:
    """Steps and JSON for T3 Code: shared MCP servers, per-project servers, Hermes agents as ACP."""
    agents = load_agents(config_dir, skills_dir)
    catalog = load_catalog(config_dir)
    shared = sorted(set.intersection(*(set(a.mcp) for a in agents))) if agents else []

    def entry(name: str, src: str) -> dict:
        e = {k: v for k, v in catalog["mcp"][name].items() if k in T3_KEYS}
        if name == "aistack":
            e["args"] = list(e.get("args", [])) + ["--src", src]
        return e
    env = {"mcpServers": {n: entry(n, "t3code") for n in shared}}
    out = ["# 1. Every project: merge into ~/.t3/userdata/settings.json (or Settings -> Tools -> Add).",
           json.dumps(env, indent=2), "",
           "# 2. One project only: select the project in Settings -> Tools, then add:"]
    for a in agents:
        extra = [n for n in a.mcp if n not in shared]
        if a.t3_project and extra:
            out.append(f"#   {a.t3_project}: " + json.dumps({n: entry(n, "t3code") for n in extra}))
    out += ["", "# 3. Hermes agents (optional): Settings -> Providers -> Add provider -> Set up manually",
            "#    -> Run a local command. Command: hermes. Arguments, one per row:"]
    for a in agents:
        args = "`acp`" if a.default else f"`-p`, `{a.name}`, `acp`"
        where = f" (turn on for project {a.t3_project})" if a.t3_project else ""
        out.append(f"#   Hermes {a.title}: {args}{where}")
    return "\n".join(out) + "\n"


def usage_table(config_dir: Path | None = None, skills_dir: Path | None = None) -> list[str]:
    """Markdown rows: each MCP server, CLI and skill, its purpose and the agents that use it."""
    agents = load_agents(config_dir, skills_dir)
    catalog = load_catalog(config_dir)
    rows = ["| Kind | Name | What it is for | Used by |", "|---|---|---|---|"]

    def users(kind: str, name: str) -> str:
        return ", ".join(a.name for a in agents if name in getattr(a, kind)) or "none yet"
    for name, entry in catalog.get("mcp", {}).items():
        rows.append(f"| MCP | `{name}` | {entry.get('purpose', '')} | {users('mcp', name)} |")
    for name, entry in catalog.get("cli", {}).items():
        rows.append(f"| CLI | `{name}` | {entry.get('purpose', '')} | {users('clis', name)} |")
    for name, desc in skill_info(skills_dir).items():
        rows.append(f"| Skill | `{name}` | {desc} | {users('skills', name)} |")
    return rows
