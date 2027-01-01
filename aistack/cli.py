"""Command line entry point: `aistack <command>`.

Every command is listed in COMMANDS (name, one-line help). INDEX.md is built
from that list, so add new commands there.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
from pathlib import Path

from . import agents, config, contradict, doctor, index_gen, lanes, notes, proxy, setup, toolbox, trim, upkeep
from .brain import BrainIndex, build_context
from .privacy import BLOCKED, Rules
from .router import choose
from .usage import Ledger

COMMANDS = [
    ("search", "search the second brain (SQLite full-text)"),
    ("context", "build a context pack for a task: core notes + best hits, privacy-checked"),
    ("note", "save one tagged, dated fact to the second-brain inbox, or a decision to its log (refuses secrets and duplicates)"),
    ("brain", "check the second brain for stale, broken or duplicate notes, or list every note (read-only)"),
    ("privacy", "check text or a file: cloud-ok, local-only or blocked"),
    ("route", "pick the best lane for a job (no run)"),
    ("run", "route and run a job; dry run unless --yes"),
    ("usage", "show jobs per lane against caps; log a job, report a plan's own meter, or calibrate a cap"),
    ("trim", "cut wasted tokens from a prompt and show the saving"),
    ("doctor", "health check for this machine; --tools lists MCP servers, skills, plugins and CLIs with a plan (read-only)"),
    ("proxy", "write a terms-safe CLIProxyAPI config, or check an existing one"),
    ("setup", "write one Hermes agent per project, print Hermes or MCP config, or copy the skills or T3 Code workflows"),
    ("mcp", "run the MCP server (stdio) so any harness can use brain, router and usage tools"),
    ("index", "rewrite INDEX.md from the code (--check for CI)"),
]


def _print(obj, as_json: bool):
    if as_json:
        print(json.dumps(obj, indent=2, default=str))
    else:
        print(obj)


def cmd_search(a):
    idx = BrainIndex()
    idx.refresh()
    hits = idx.search(a.query, limit=a.limit, folder=a.folder)
    if not a.show_private:
        # The caller is often a cloud model (Hermes on ChatGPT). Show only that a
        # private note matched, not what it says.
        for h in hits:
            if h.privacy != "cloud-ok":
                h.snippet = "(private: ask the local model, see skill brain-search)"
    if a.json:
        _print([h.__dict__ for h in hits], True)
    else:
        for h in hits:
            print(f"{h.score:6.2f}  {h.path}  [{h.privacy}]\n        {h.snippet}")
        if not hits:
            print("no matches")
    return 0


def cmd_context(a):
    idx = BrainIndex()
    idx.refresh()
    pack = build_context(idx, a.task, k=a.k, budget_chars=a.budget, cloud_only=a.cloud)
    text = trim.trim(pack.text) if a.trim else pack.text
    if a.json:
        _print({"files": pack.files, "privacy": pack.privacy.level, "reasons": pack.privacy.reasons,
                "chars": len(text), "text": text}, True)
    else:
        print(f"# privacy: {pack.privacy.level}; files: {', '.join(pack.files)}")
        print(text)
    return 2 if pack.privacy.level == BLOCKED else 0


def _read_input(a) -> str:
    if getattr(a, "file", None):
        return Path(a.file).read_text(encoding="utf-8", errors="replace")
    if getattr(a, "text", None):
        return a.text
    return sys.stdin.read()


def cmd_privacy(a):
    rules = Rules()
    text = _read_input(a)
    sources = [(a.brain_path, None)] if a.brain_path else []
    v = rules.check(text, sources)
    _print({"level": v.level, "reasons": v.reasons}, True)
    return 2 if v.level == BLOCKED else 0


def _decide(a, ledger):
    lanes_cfg = config.load_lanes()
    rules = Rules()
    sources = [(p, None) for p in (a.source or [])]
    verdict = rules.check(a.job, sources)
    if getattr(a, "context", False):
        idx = BrainIndex()
        idx.refresh()
        pack = build_context(idx, a.job)
        a.job = f"Notes:\n{trim.trim(pack.text)}\nTask: {a.job}"
        verdict = verdict.merge(pack.privacy)
    up = None
    if a.check_up:
        up = {n: lanes.is_up(n, s)[0] for n, s in lanes_cfg["lanes"].items() if s.get("enabled", True)}
    if a.lane and a.lane not in lanes_cfg["lanes"]:
        raise SystemExit(f"unknown lane {a.lane}; see config/lanes.toml")
    return lanes_cfg, choose(a.job, lanes_cfg, ledger, verdict, job_type=a.type, up=up, only=a.lane)


def cmd_route(a):
    ledger = Ledger()
    _cfg, d = _decide(a, ledger)
    _print({"lane": d.lane, "job_type": d.job_type, "reason": d.reason, "waiting": d.waiting,
            "skipped": d.skipped}, True)
    return 0 if d.lane else 3


def cmd_run(a):
    ledger = Ledger()
    cfg, d = _decide(a, ledger)
    if not d.lane:
        print(f"not run: {d.reason}")
        return 3
    spec = cfg["lanes"][d.lane]
    shown = lanes.build_command(spec, "<job>") if spec["kind"] == "cli" else [f"POST {lanes.endpoint_url(spec)}"]
    print(f"lane: {d.lane} ({d.reason})\ncommand: {' '.join(shown)}")
    if not a.yes:
        print("dry run: add --yes to run it")
        return 0
    try:
        ok, out = lanes.run(spec, a.job)
    except lanes.LaneMissing as exc:
        print(f"not run: {exc}. Nothing was logged.")
        return 3
    ledger.log(d.lane, 1.0, ok=ok, note=d.job_type)
    print(out)
    return 0 if ok else 1


def cmd_usage(a):
    ledger = Ledger()
    cfg = config.load_lanes()["lanes"]
    if a.action == "log":
        ledger.log(a.lane, a.units, note="manual")
        print(f"logged {a.units} on {a.lane}")
        return 0
    if a.action == "report":
        if a.percent is None or a.hours_left is None:
            print("usage report needs --percent and --hours-left (from the plan's own usage page)")
            return 2
        ledger.report(a.lane, a.percent, a.hours_left)
        print(f"{a.lane}: {a.percent:g}% used, counts for {a.hours_left:g} h")
        return 0
    if a.action == "calibrate":
        cap = ledger.calibrate(a.lane, float(cfg[a.lane].get("window_hours", 5)))
        print(f"{a.lane}: measured cap = {cap:g} jobs per {cfg[a.lane].get('window_hours')} h")
        return 0
    rows = []
    for name, spec in cfg.items():
        st = ledger.status(name, spec)
        rows.append({"lane": name, "plan": spec.get("plan"), "used": st.used,
                     "cap": st.cap, "share": None if st.share is None else round(st.share, 2),
                     "reported": st.reported,
                     "cap_source": st.cap_source, "window_hours": st.window_hours,
                     "enabled": spec.get("enabled", True)})
    if a.json:
        _print(rows, True)
    else:
        for r in rows:
            cap = "unknown" if r["cap"] is None else f"{r['cap']:g}"
            rep = "" if r["reported"] is None else f"  plan meter {r['reported']:.0%}"
            print(f"{r['lane']:12} {r['used']:>5g}/{cap:<7} per {r['window_hours']:g}h  ({r['cap_source']})"
                  f"{rep}{'' if r['enabled'] else '  [off]'}")
    return 0


def cmd_trim(a):
    text = _read_input(a)
    out = trim.trim(text)
    if a.stats:
        _print(trim.stats(text, out), True)
    else:
        sys.stdout.write(out)
    return 0


def cmd_doctor(a):
    if a.tools:
        print(toolbox.report(as_json=a.json))
        return 0
    checks = doctor.run_checks(include_network=not a.offline)
    print(doctor.summary(checks))
    if a.verbose:
        for c in checks:
            print(f"  [{'ok' if c.ok else ('FAIL' if c.core else 'warn')}] {c.name}: {c.detail}")
    return 0 if all(c.ok for c in checks if c.core) else 1


def cmd_proxy(a):
    if a.action == "config":
        m = config.current_machine()
        url = (m.endpoints.get("local_llm") if m else None) or "http://127.0.0.1:8080/v1"
        text = proxy.render_config(local_llm_url=url)
        if a.out:
            out = Path(os.path.expanduser(a.out))
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(text, encoding="utf-8")
            os.chmod(out, 0o600)
            print(f"wrote {out} (mode 600)")
        else:
            print(text)
        return 0
    findings = []
    if a.config:
        findings += proxy.check_config_text(Path(os.path.expanduser(a.config)).read_text(encoding="utf-8"), a.config)
    findings += proxy.check_auth_dir(Path(os.path.expanduser(a.auth_dir)))
    for f in findings:
        print(f"[{f.status}] {f.where}: {f.channel}: {f.why} {f.source}")
    if not findings:
        print("no plan logins found")
    return 1 if any(f.status == "banned" for f in findings) else 0


def cmd_note(a):
    ok, why = notes.save(config.brain_path(), a.text, a.src, a.stated, a.kind, a.replaces, a.file)
    print(why)
    return 0 if ok else 1


def cmd_brain(a):
    root = config.brain_path()
    try:
        if a.action == "check":
            found = upkeep.check(root)
            out = {k: [f.__dict__ for f in v] for k, v in found.items()} if a.json else upkeep.check_text(found)
            if a.contradictions:
                asked = contradict.find(root)
                if a.json:
                    out["contradictions"] = asked | {"found": [f.__dict__ for f in asked["found"]]}
                else:
                    out += "\n\n" + contradict.text(asked)
            _print(out, a.json)
            return 0
        rows = upkeep.list_notes(root)
    except FileNotFoundError as exc:
        print(exc)
        return 1
    _print(rows if a.json else "\n".join(
        f"{r['path']}  {r['title'] or '(private)'}  [{r['privacy']}]  {r['changed'] or '-'}" for r in rows), a.json)
    return 0


def cmd_setup(a):
    if a.action == "agents":
        try:
            changed = agents.build(check=a.check)
        except agents.AgentError as e:
            print(f"config/agents.toml has problems:\n{e}")
            return 1
        if a.check:
            print("\n".join(["agents/ is stale: run `aistack setup agents`"] + changed) if changed
                  else "agents/ up to date")
            return 1 if changed else 0
        print("\n".join(f"wrote {c}" for c in changed) or "agents/ already up to date")
        return 0
    if a.action == "hermes":
        main = next((x for x in agents.load_agents() if x.default), None)
        if main:
            print(agents.default_block(main, agents.load_catalog(), list(agents.skill_info())))
        print(setup.hermes_config_block(config.current_machine()))
        return 0
    if a.action == "mcp":
        for h in ([a.harness] if a.harness else setup.HARNESSES):
            print(f"## {h}\n{setup.mcp_config(h)}")
        return 0
    if a.action == "workflows":
        written = setup.sync_workflows(Path(os.path.expanduser(a.dest)) if a.dest else None)
        print("\n".join(f"wrote {p}" for p in written) or "workflows already up to date")
        return 0
    targets = [a.target] if a.target else list(setup.TARGETS)
    for t in targets:
        dest = Path(os.path.expanduser(a.dest)) if a.dest else None
        for p in setup.sync_skills(t, dest):
            print(f"{t}: {p}")
    return 0


def cmd_mcp(a):
    from .mcp import serve
    serve(src=a.src)
    return 0


def cmd_index(a):
    ok = index_gen.write(check=a.check)
    if a.check and not ok:
        print("INDEX.md is stale: run `aistack index`")
        return 1
    print("INDEX.md up to date" if a.check else "wrote INDEX.md")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="aistack", description="Personal AI stack on top of Hermes Agent.")
    sub = p.add_subparsers(dest="cmd", required=True)
    helps = dict(COMMANDS)

    s = sub.add_parser("search", help=helps["search"])
    s.add_argument("query")
    s.add_argument("-n", "--limit", type=int, default=5)
    s.add_argument("--folder")
    s.add_argument("--show-private", action="store_true", help="show snippets of private notes (local use only)")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_search)

    s = sub.add_parser("context", help=helps["context"])
    s.add_argument("task")
    s.add_argument("-k", type=int, default=4)
    s.add_argument("--budget", type=int, default=12000)
    s.add_argument("--trim", action="store_true")
    s.add_argument("--cloud", action="store_true", help="leave out private notes so a cloud lane may use the pack")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_context)

    s = sub.add_parser("privacy", help=helps["privacy"])
    s.add_argument("--text")
    s.add_argument("--file")
    s.add_argument("--brain-path", help="path inside the brain, e.g. inbox/inbox.md")
    s.set_defaults(fn=cmd_privacy)

    for name, fn in (("route", cmd_route), ("run", cmd_run)):
        s = sub.add_parser(name, help=helps[name])
        s.add_argument("job")
        s.add_argument("--type", help="job type, e.g. code, research, private, quick")
        s.add_argument("--source", action="append", help="brain path the job uses (repeatable)")
        s.add_argument("--check-up", action="store_true", help="skip lanes that are not reachable")
        s.add_argument("--lane", help="force this lane (safety rules still apply)")
        if name in ("run", "route"):
            s.add_argument("--context", action="store_true",
                           help="add second-brain notes to the job; private notes keep it on the local lane")
        if name == "run":
            s.add_argument("--yes", action="store_true", help="really run it")
        s.set_defaults(fn=fn)

    s = sub.add_parser("usage", help=helps["usage"])
    s.add_argument("action", nargs="?", default="show", choices=["show", "log", "report", "calibrate"])
    s.add_argument("--percent", type=float, help="report: percent used, as the plan shows it")
    s.add_argument("--hours-left", type=float, help="report: hours until that meter resets")
    s.add_argument("lane", nargs="?")
    s.add_argument("--units", type=float, default=1.0)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_usage)

    s = sub.add_parser("trim", help=helps["trim"])
    s.add_argument("--text")
    s.add_argument("--file")
    s.add_argument("--stats", action="store_true")
    s.set_defaults(fn=cmd_trim)

    s = sub.add_parser("doctor", help=helps["doctor"])
    s.add_argument("--verbose", "-v", action="store_true")
    s.add_argument("--offline", action="store_true", help="skip network checks")
    s.add_argument("--tools", action="store_true", help="read-only inventory of MCP servers, skills, plugins, CLIs")
    s.add_argument("--json", action="store_true", help="with --tools: JSON output")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("proxy", help=helps["proxy"])
    s.add_argument("action", choices=["config", "check"])
    s.add_argument("--out", help="config: write here (chmod 600), e.g. ~/.cli-proxy-api/config.yaml")
    s.add_argument("--config", help="check: a CLIProxyAPI config.yaml")
    s.add_argument("--auth-dir", default="~/.cli-proxy-api", help="check: CLIProxyAPI auth dir")
    s.set_defaults(fn=cmd_proxy)

    s = sub.add_parser("note", help=helps["note"])
    s.add_argument("text")
    s.add_argument("--src", default="cli", help="tool that learned it, e.g. hermes")
    s.add_argument("--stated", action="store_true", help="Marek said it (default: inferred)")
    s.add_argument("--file", help="brain file for a fact, default inbox/inbox.md")
    s.add_argument("--kind", choices=notes.KINDS, default="fact", help="decision: goes on top of decisions/log.md")
    s.add_argument("--replaces", help="decision: words in exactly one old decision, which is marked replaced and kept")
    s.set_defaults(fn=cmd_note)

    s = sub.add_parser("brain", help=helps["brain"])
    s.add_argument("action", choices=["check", "list"])
    s.add_argument("--contradictions", action="store_true",
                   help="check: also ask the local model, and only that, which lines may contradict each other")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_brain)

    s = sub.add_parser("setup", help=helps["setup"])
    s.add_argument("action", choices=["agents", "hermes", "mcp", "skills", "workflows"])
    s.add_argument("--check", action="store_true", help="agents: exit 1 if agents/ is stale (CI)")
    s.add_argument("--harness", choices=list(setup.HARNESSES), help="mcp: one harness (default all)")
    s.add_argument("--target", choices=list(setup.TARGETS), help="skills: one target (default all)")
    s.add_argument("--dest", help="skills: copy into this folder instead (for tests)")
    s.set_defaults(fn=cmd_setup)

    s = sub.add_parser("mcp", help=helps["mcp"])
    s.add_argument("--src", default="mcp", help="harness name used to tag brain notes")
    s.set_defaults(fn=cmd_mcp)

    s = sub.add_parser("index", help=helps["index"])
    s.add_argument("--check", action="store_true")
    s.set_defaults(fn=cmd_index)
    return p


def _use_utf8() -> None:
    """Windows pipes default to an old code page, which breaks accents in notes and MCP messages."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _use_utf8()
    args = build_parser().parse_args(argv)
    if args.cmd == "usage" and args.action in ("log", "report", "calibrate") and not args.lane:
        print("usage log/report/calibrate needs a lane name")
        return 2
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
