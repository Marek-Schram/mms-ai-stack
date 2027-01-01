"""Read-only inventory of MCP servers, skills, plugins and CLIs on this machine, with a plan.

`aistack doctor --tools` runs it. It reads only names (keys), never values, so no key or
token can reach the output. It changes nothing. The plan compares what it finds with
config/catalog.toml and config/agents.toml:
  keep     in the catalog: keep it
  project  in the catalog for some projects only: turn it on in those projects, off elsewhere
  review   not in the catalog: add it to the catalog (with purpose and risk) or remove it
  missing  in the catalog but not on this machine
  move     a server on for every T3 Code project that only some projects use (costs tokens)
  double   the same server set up in an agent and in T3 Code (T3 Code's copy reaches every agent)
`--json` also has "proposal": only the rows that need a decision (not keep or project).

Connectors live in the claude.ai account. The only local trace is a list of those that ever
connected, so that is what the table says. `claude mcp list` shows which are on now, but it
contacts every server and starts local ones, so this inventory does not run it.
"""

from __future__ import annotations

import json
import re
import shutil
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import agents, config


@dataclass
class Item:
    kind: str     # mcp, connector, skill, plugin, cli
    name: str
    where: str    # which config holds it
    servers: list[str] = field(default_factory=list)  # MCP servers a plugin brings


EVER = "claude.ai account (ever connected)"
# First match wins. Words in a connector's name -> what it can do with your data.
REACH = [
    (r"mail|outlook", "can read your mail and send as you"),
    (r"calendar", "can read your calendar and invite people"),
    (r"drive|docs|sheets|slides|dropbox|sharepoint|box", "can read, change and share your private files"),
    (r"notion|slack|teams|linear|atlassian|jira|asana|figma|github", "can read and change private workspace data"),
    (r"unstructured", "gets the files you give it"),
    (r"firecrawl|apify|treg|similarweb|apollo|clay", "paid data service: can spend credits, and your questions go to it"),
]


def reach(name: str) -> str:
    return next((why for words, why in REACH if re.search(rf"\b\w*({words})\b", name.lower())),
                "not known here: check what it can read and send")


def _json_keys(path: Path, *keys: str) -> list[str] | None:
    """Keys of a nested dict in a JSON file. None if the file is missing; [] if unreadable."""
    if not path.is_file():
        return None
    try:
        node = json.loads(path.read_text(encoding="utf-8"))
        for k in keys:
            node = node.get(k, {}) if isinstance(node, dict) else {}
        return sorted(node) if isinstance(node, dict) else []
    except (OSError, ValueError):
        return []


def _skill_dirs(base: Path) -> list[str]:
    return sorted(p.parent.name for p in base.glob("*/SKILL.md")) if base.is_dir() else []


def _read(path: Path) -> dict:
    """A JSON object from a file, or {} if it is missing or broken."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _plugin_servers(folder: Path) -> list[str]:
    """Names of the MCP servers a plugin brings, from .mcp.json and its manifest."""
    names: set[str] = set()
    raw = _read(folder / ".mcp.json")
    for servers in (raw.get("mcpServers", raw), _read(folder / ".claude-plugin" / "plugin.json").get("mcpServers")):
        if isinstance(servers, dict):
            names |= {n for n, entry in servers.items() if isinstance(entry, dict)}
    return sorted(names)


def _enabled_plugin(base: Path, full: str) -> Item:
    """A plugin turned on in settings.json. Its files are where Claude Code says, or in the marketplace copy."""
    name, _, market = full.partition("@")
    installs = _read(base / "installed_plugins.json").get("plugins", {})
    entries = installs.get(full, []) if isinstance(installs, dict) else []
    folders = [Path(str(e["installPath"])) for e in entries if isinstance(e, dict) and e.get("installPath")] \
        if isinstance(entries, list) else []
    if market and name:
        folders += sorted(p for p in (base / "marketplaces" / market).glob("*/*") if p.name == name)
    found = next((s for s in map(_plugin_servers, folders) if s), [])
    return Item("plugin", full, "claude", found)


def _synced_plugins(base: Path) -> list[Item]:
    """Plugins from the claude.ai account. settings.json does not list them. `name~g3` is generation 3."""
    best: dict[str, tuple[int, Path]] = {}
    for manifest in base.glob("synced/*/*/.claude-plugin/plugin.json"):
        folder = manifest.parent.parent
        name, gen = _read(manifest).get("name"), folder.name.partition("~g")[2]
        rank = int(gen) if gen.isdigit() else 0
        if isinstance(name, str) and name and (name not in best or rank > best[name][0]):
            best[name] = (rank, folder)
    return [Item("plugin", n, "claude.ai account (synced)", _plugin_servers(f)) for n, (_, f) in sorted(best.items())]


def scan(home: Path | None = None) -> tuple[list[Item], list[str]]:
    """Everything found under one home folder. Returns (items, notes)."""
    h = Path(home or Path.home())
    items: list[Item] = []
    notes: list[str] = []

    claude_json = h / ".claude.json"
    for name in _json_keys(claude_json, "mcpServers") or []:
        items.append(Item("mcp", name, "claude (user)"))
    if claude_json.is_file():
        try:
            data = json.loads(claude_json.read_text(encoding="utf-8"))
            ever = data.get("claudeAiMcpEverConnected")
            items += [Item("connector", n, EVER) for n in sorted({n for n in ever if isinstance(n, str)})] \
                if isinstance(ever, list) else []
            projects = data.get("projects", {})
            for path, proj in sorted(projects.items()):
                for name in sorted((proj or {}).get("mcpServers", {}) or {}):
                    items.append(Item("mcp", name, f"claude (project {Path(path).name})"))
        except (OSError, ValueError, AttributeError):
            notes.append("could not read ~/.claude.json")
    settings = h / ".claude" / "settings.json"
    if settings.is_file():
        try:
            enabled = json.loads(settings.read_text(encoding="utf-8")).get("enabledPlugins", {}) or {}
            items += [_enabled_plugin(h / ".claude" / "plugins", n) for n, on in sorted(enabled.items()) if on]
        except (OSError, ValueError, AttributeError):
            notes.append("could not read ~/.claude/settings.json")
    items += _synced_plugins(h / ".claude" / "plugins")
    items += [Item("skill", n, "claude") for n in _skill_dirs(h / ".claude" / "skills")]

    codex = h / ".codex" / "config.toml"
    if codex.is_file():
        try:
            servers = tomllib.loads(codex.read_text(encoding="utf-8")).get("mcp_servers", {})
            items += [Item("mcp", n, "codex") for n in sorted(servers)]
        except (OSError, tomllib.TOMLDecodeError):
            notes.append("could not read ~/.codex/config.toml")
    items += [Item("skill", n, "agents (codex, antigravity)") for n in _skill_dirs(h / ".agents" / "skills")]

    t3 = h / ".t3" / "userdata" / "settings.json"
    if t3.is_file():
        try:
            data = json.loads(t3.read_text(encoding="utf-8"))
            items += [Item("mcp", n, "t3 (every project)") for n in sorted(data.get("mcpServers", {}) or {})]
            for pid, over in sorted((data.get("projectSettingsOverrides", {}) or {}).items()):
                for n, entry in sorted((over or {}).get("mcpServers", {}).items()):
                    if not (isinstance(entry, dict) and entry.get("enabled") is False and len(entry) == 1):
                        items.append(Item("mcp", n, f"t3 (project {pid[:8]})"))
        except (OSError, ValueError, AttributeError):
            notes.append("could not read ~/.t3/userdata/settings.json (T3 Code runs on defaults until it is fixed)")
    else:
        notes.append("no T3 Code settings here (on the Zenbook, run this inside WSL)")

    for name in load_catalog_safe().get("cli", {}):
        if shutil.which(name):
            items.append(Item("cli", name, "PATH"))
    return items, notes


def load_catalog_safe() -> dict:
    try:
        return agents.load_catalog()
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def plan(items: list[Item]) -> list[dict]:
    """One row per decision. Nothing is changed here."""
    catalog = load_catalog_safe()
    known_skills = set(agents.skill_info()) | set(catalog.get("skill", {}))
    known = {"mcp": set(catalog.get("mcp", {})), "plugin": set(catalog.get("plugin", {})),
             "cli": set(catalog.get("cli", {})), "connector": set(catalog.get("connector", {}))}
    agent_list = agents.load_agents()
    shared = set.intersection(*(set(a.mcp) for a in agent_list)) if agent_list else set()
    rows, seen = [], set()

    def add(action, kind, name, why):
        if (action, kind, name) not in seen:
            seen.add((action, kind, name))
            rows.append({"action": action, "kind": kind, "name": name, "why": why})

    for it in items:
        base = it.name.removeprefix(agents.SKILL_PREFIX)
        ok = base in known_skills if it.kind == "skill" else it.name in known.get(it.kind, set())
        brings = f"; brings MCP servers: {', '.join(it.servers)}" if it.servers else ""
        if it.kind == "connector":
            add("keep" if ok else "review", it.kind, it.name, f"ever connected; {reach(it.name)}")
        elif not ok:
            add("review", it.kind, it.name, f"found in {it.where}, not in config/catalog.toml{brings}")
        elif it.kind == "mcp" and it.name not in shared:
            users = ", ".join(a.t3_project or a.name for a in agent_list if it.name in a.mcp)
            add("project", "mcp", it.name, f"only for: {users}")
            if it.where == "t3 (every project)":
                add("move", "mcp", it.name, "on for every T3 Code project; turn it on per project instead")
        else:
            add("keep", it.kind, it.name, f"in the catalog{brings}")
    mcp_where: dict[str, set[str]] = {}
    for it in items:
        if it.kind == "mcp":
            mcp_where.setdefault(it.name, set()).add(it.where.split(" ")[0])
    for name, wheres in sorted(mcp_where.items()):
        if "t3" in wheres and len(wheres) > 1:
            add("double", "mcp", name, f"set up in {', '.join(sorted(wheres))}; keep T3 Code's copy only")
    found = {(i.kind, i.name) for i in items}
    for name in catalog.get("cli", {}):
        if ("cli", name) not in found:
            add("missing", "cli", name, "in the catalog, not on PATH here")
    if ("mcp", "aistack") not in found:
        add("missing", "mcp", "aistack", "run `aistack setup mcp --harness t3code` and merge part 1")
    order = ["move", "double", "review", "missing", "project", "keep"]
    return sorted(rows, key=lambda r: (order.index(r["action"]), r["kind"], r["name"]))


def report(home: Path | None = None, as_json: bool = False) -> str:
    items, notes = scan(home)
    rows = plan(items)
    if as_json:
        proposal = [r for r in rows if r["action"] not in ("keep", "project")]
        return json.dumps({"found": [asdict(i) for i in items], "plan": rows, "proposal": proposal,
                           "notes": notes}, indent=2)
    lines = [f"Found {len(items)} items. Nothing was changed.", "",
             "| Action | Kind | Name | Why |", "|---|---|---|---|"]
    lines += [f"| {r['action']} | {r['kind']} | {r['name']} | {r['why']} |" for r in rows]
    lines += [f"Note: {n}" for n in notes]
    return "\n".join(lines)
