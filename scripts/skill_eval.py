#!/usr/bin/env python3
"""Test whether skills trigger on the right prompts, before and after you edit one.

  skill_eval.py [--skill NAME] [--runs N] [--skills-dir DIR] [--model M] [--json]

Cases and the pass rule are in tests/evals/<skill>.json, written before any run. Each case is a real
`claude -p` run with your normal login. It sees the skills in DIR (default: this repo's skills/,
under the names `aistack setup skills` gives them) plus the ones built into Claude Code. Your other
installed skills, plugins and CLAUDE.md are left out, so two machines give the same test.
The model has only the Skill tool, a hook refuses even that call, and the run stops at the first
one. So it can do no work. A control run hides the skill file: the name must then never come up.
Exit code: 0 every skill passed, 1 one missed its rule, 2 a run failed, so there is no verdict.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from aistack.setup import PLAIN, PREFIX, SKILLS_SRC  # noqa: E402
from web_research import RunError, check_init, clean_env, stream, tool_calls  # noqa: E402

CASES = ROOT / "tests" / "evals"
MODEL = "claude-sonnet-5-6"
AT_ONCE, TIMEOUT = 4, 60
DENY = {"hooks": {"PreToolUse": [{"matcher": "*", "hooks": [{"type": "command", "command": "exit 2"}]}]}}


def load_cases(name: str) -> dict:
    data = json.loads((CASES / f"{name}.json").read_text())
    rule = data["rule"]
    if data["skill"] != name or not data["should"] or not data["should_not"] or rule["runs"] < 1 \
            or not 0 <= rule["should_not_max"] < rule["should_min"] <= 1:
        raise ValueError(f"tests/evals/{name}.json: needs skill, rule, should and should_not")
    return data


def installed_name(folder: str) -> str:
    """The name a skill has once installed: route-task becomes aistack-route-task."""
    ours = (SKILLS_SRC / folder / "SKILL.md").is_file()
    return f"{PREFIX}{folder}" if ours and folder not in PLAIN else folder


def make_project(skills_dir: Path, project: Path, hide: str | None = None) -> set[str]:
    """A throwaway project that holds only the SKILL.md files. Returns their names."""
    names = set()
    for src in sorted(skills_dir.glob("*/SKILL.md")):
        name = installed_name(src.parent.name)
        if name != hide:
            dest = project / ".claude" / "skills" / name
            dest.mkdir(parents=True)
            dest.joinpath("SKILL.md").write_text(re.sub(r"(?m)^name:.*$", f"name: {name}", src.read_text(), count=1))
            names.add(name)
    project.mkdir(exist_ok=True)
    return names


def command(model: str, tools: str = "Skill") -> list[str]:
    return ["claude", "-p", "--model", model, "--output-format", "stream-json", "--verbose", "--tools", tools,
            "--permission-mode", "dontAsk", "--strict-mcp-config", "--setting-sources", "project", "--no-chrome",
            "--no-session-persistence", "--settings", json.dumps(DENY)]


def first_skill(prompt: str, project: Path, expect: set[str], model: str) -> str | None:
    """The skill the model calls first, or None if it answers without one."""
    env = clean_env(CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
    ready = False
    for event in stream(command(model), prompt, str(project), env, TIMEOUT):
        if event.get("type") == "system" and event.get("subtype") == "init":
            check_init(event, ("Skill",))
            if missing := expect - set(event.get("skills", [])):
                raise RunError(f"skills not loaded: {', '.join(sorted(missing))}")
            ready = True
        for call in tool_calls(event):
            if not ready:
                raise RunError("a tool call came before the session details")
            return str(call.get("input", {}).get("skill", "?"))
        if event.get("type") == "result":
            if event.get("is_error") or not ready:
                raise RunError(f"claude stopped: {event.get('result') or event.get('subtype')}")
            return None
    raise RunError("claude gave no answer (is it signed in?)")


def score(cases: dict, results: list[dict]) -> dict:
    """Numbers and a verdict for one skill. Any failed run means no verdict."""
    name, rule = cases["skill"], cases["rule"]

    def rate(group: str) -> tuple[int, int]:
        rows = [r for r in results if r["group"] == group and not r["error"]]
        return sum(r["called"] == name for r in rows), len(rows)

    (yes, yes_n), (no, no_n), (ctl, ctl_n) = map(rate, ("should", "should_not", "control"))
    errors = [r["error"] for r in results if r["error"]]
    passed = None if errors else (yes / yes_n >= rule["should_min"] and no / no_n <= rule["should_not_max"] and not ctl)
    wrong = [{k: r[k] for k in ("group", "prompt", "called")} for r in results if not r["error"]
             and (r["called"] == name) != (r["group"] == "should")]
    return {"skill": name, "passed": passed, "should": [yes, yes_n], "should_not": [no, no_n],
            "control": [ctl, ctl_n], "rule": rule, "wrong": wrong, "errors": errors}


def evaluate(names: list[str], skills_dir: Path, runs: int | None, model: str) -> list[dict]:
    all_cases = [load_cases(n) for n in names]
    with tempfile.TemporaryDirectory(prefix="skill-eval-") as tmp, ThreadPoolExecutor(AT_ONCE) as pool:
        full = Path(tmp, "full")
        loaded = make_project(skills_dir, full)
        jobs = []
        for cases in all_cases:
            name = cases["skill"]
            if name not in loaded:
                raise ValueError(f"{name} is not in {skills_dir}")
            hidden = Path(tmp, f"without-{name}")
            rest = make_project(skills_dir, hidden, hide=name)
            plan = [(g, full, loaded, p) for g in ("should", "should_not") for p in cases[g]
                    for _ in range(runs or cases["rule"]["runs"])]
            plan += [("control", hidden, rest, p) for p in cases["should"]]
            jobs.append([(g, p, pool.submit(first_skill, p, project, expect, model)) for g, project, expect, p in plan])
        out = []
        for cases, rows in zip(all_cases, jobs):
            results = []
            for group, prompt, job in rows:
                error = job.exception()
                if error and not isinstance(error, (RunError, OSError)):
                    raise error
                results.append({"group": group, "prompt": prompt, "called": None if error else job.result(),
                                "error": str(error) if error else None})
            out.append(score(cases, results))
        return out


def show(row: dict) -> str:
    verdict = {True: "PASS", False: "FAIL", None: "NO VERDICT"}[row["passed"]]
    lines = [f"{verdict} {row['skill']}: should trigger {row['should'][0]}/{row['should'][1]} "
             f"(rule: at least {row['rule']['should_min']:.0%}), should not {row['should_not'][0]}/{row['should_not'][1]} "
             f"(rule: at most {row['rule']['should_not_max']:.0%}), control {row['control'][0]}/{row['control'][1]}"]
    lines += [f"  {w['group']}: {w['prompt']!r} -> {w['called'] or 'no skill'}" for w in row["wrong"]]
    lines += [f"  failed run: {e}" for e in sorted(set(row["errors"]))]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    known = sorted(p.stem for p in CASES.glob("*.json"))
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--skill", choices=known, action="append", help="test only this one (can repeat)")
    p.add_argument("--runs", type=int, help="runs per prompt (default: the number in the case file)")
    p.add_argument("--skills-dir", type=Path, default=SKILLS_SRC, help="a folder of skills, such as an edited copy")
    p.add_argument("--model", default=MODEL)
    p.add_argument("--json", action="store_true")
    a = p.parse_args(argv)
    if a.runs is not None and a.runs < 1:
        p.error("--runs must be 1 or more")
    try:
        rows = evaluate(a.skill or known, a.skills_dir, a.runs, a.model)
    except (ValueError, KeyError, OSError) as e:
        print(f"skill_eval: {e}", file=sys.stderr)
        return 2
    print(json.dumps({"model": a.model, "skills": rows}, indent=2) if a.json else "\n".join(map(show, rows)))
    return 2 if any(r["passed"] is None for r in rows) else int(not all(r["passed"] for r in rows))


if __name__ == "__main__":
    sys.exit(main())
