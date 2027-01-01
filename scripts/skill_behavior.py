#!/usr/bin/env python3
"""Test whether a skill makes the model do the right thing, against no skill and the text before an edit.

  skill_behavior.py [--skill NAME] [--before REF] [--runs N] [--model M] [--json]

Cases, checks and the pass rule are in tests/evals/behavior/<skill>.json, written before any run.
Each case runs in up to 3 arms: "none" (no skill), "current" (the skill in this checkout) and
"before" (the skill at a git ref). The skill is started by name, so this tests what it says, not
when it triggers (skill_eval.py does that). Each run is a real `claude -p` in an empty project, with
your normal login, no tools at all and none of your other skills, plugins or CLAUDE.md.
The runs are shuffled, and the checks see only an answer and its case, never the arm.
Exit code: 0 passed, 1 a skill missed its rule or got worse, 2 a run failed, so there is no verdict.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
from skill_eval import AT_ONCE, MODEL, command, installed_name  # noqa: E402
from web_research import RunError, check_init, clean_env, stream  # noqa: E402

CASES = ROOT / "tests" / "evals" / "behavior"
TIMEOUT = 120
CHECKS = ("contains", "not_contains", "regex", "not_regex", "order")


def load_cases(name: str) -> dict:
    data = json.loads((CASES / f"{name}.json").read_text())
    rule, cases = data["rule"], data["cases"]
    checks = [c for case in cases for c in case["checks"]]
    if data["skill"] != name or rule["runs"] < 2 or not 0 < rule["min"] <= 1 or not 0 < rule["min_gain"] <= 1 \
            or not all(case["name"] and case["prompt"] and case["checks"] for case in cases) or not cases \
            or not all(len(c) == 1 and set(c) <= set(CHECKS) for c in checks):
        raise ValueError(f"tests/evals/behavior/{name}.json: needs skill, rule (2 or more runs) and cases with checks")
    return data


def failed_checks(answer: str, checks: list[dict]) -> list[str]:
    """The checks this answer misses. Capital letters do not matter."""
    text, missed = answer.lower(), []
    for check in checks:
        (kind, want), = check.items()
        if kind == "order":
            at, ok = 0, True
            for part in want:
                found = text.find(part.lower(), at)
                ok, at = ok and found >= 0, found + len(part)
        elif kind.endswith("contains"):
            ok = (want.lower() in text) != kind.startswith("not_")
        else:
            ok = bool(re.search(want, answer, re.I)) != kind.startswith("not_")
        if not ok:
            missed.append(f"{kind}: {want}")
    return missed


def skill_text(name: str, ref: str | None = None, root: Path = ROOT) -> str:
    """SKILL.md as installed, from this checkout or from a git ref."""
    folder = next((p.parent.name for p in sorted((root / "skills").glob("*/SKILL.md"))
                   if name in (p.parent.name, installed_name(p.parent.name))), None)
    if not folder:
        raise ValueError(f"no skill named {name} in {root / 'skills'}")
    path = f"skills/{folder}/SKILL.md"
    if ref is None:
        text = (root / path).read_text()
    else:
        got = subprocess.run(["git", "show", f"{ref}:{path}"], cwd=root, capture_output=True, text=True)
        if got.returncode:
            raise ValueError(f"{path} is not in git at {ref}")
        text = got.stdout
    return re.sub(r"(?m)^name:.*$", f"name: {name}", text, count=1)


def body(text: str) -> str:
    """The part the model reads once the skill runs: all but the header."""
    return re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.S).strip()


def ask(prompt: str, project: Path, skill: str | None, model: str) -> str:
    """One answer. With a skill, the prompt starts it by name, and the session must have loaded it."""
    env = clean_env(CLAUDE_CODE_DISABLE_CLAUDE_MDS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1")
    ready = False
    for event in stream(command(model, tools=""), f"/{skill} {prompt}" if skill else prompt, str(project), env, TIMEOUT):
        if event.get("type") == "system" and event.get("subtype") == "init":
            check_init(event, ())
            if skill and skill not in event.get("skills", []):
                raise RunError(f"skill not loaded: {skill}")
            ready = True
        if event.get("type") == "result":
            text = event.get("result")
            if event.get("is_error") or not ready or not text or text.startswith("Unknown command"):
                raise RunError(f"claude stopped: {text or event.get('subtype')}")
            return text
    raise RunError("claude gave no answer (is it signed in?)")


def compare(a: list[int], b: list[int], min_gain: float) -> str:
    """Plain words for arm a against arm b, each [passed, runs]."""
    gap = round(a[0] / a[1] - b[0] / b[1], 9)  # 0.4 - 0.7 is not exactly -0.3
    if gap == 0:
        return "no difference"
    if abs(gap) < min_gain:
        return "no clear difference"
    return "better" if gap > 0 else "worse"


def score(data: dict, arms: list[str], rows: list[dict]) -> dict:
    """Numbers and a verdict for one skill. Any failed run means no verdict."""
    def rate(arm: str, case: str | None = None) -> list[int]:
        mine = [r for r in rows if r["arm"] == arm and case in (None, r["case"]) and not r["error"]]
        return [sum(not r["missed"] for r in mine), len(mine)]

    rule, total = data["rule"], {arm: rate(arm) for arm in arms}
    errors = [r["error"] for r in rows if r["error"]]
    versus = {} if errors else {arm: compare(total["current"], total[arm], rule["min_gain"])
                                for arm in arms if arm != "current"}
    passed = None if errors else total["current"][0] / total["current"][1] >= rule["min"] \
        and "worse" not in versus.values()
    return {"skill": data["skill"], "passed": passed, "rule": rule, "total": total, "versus": versus,
            "cases": {c["name"]: {arm: rate(arm, c["name"]) for arm in arms} for c in data["cases"]},
            "answers": rows, "errors": errors}


def evaluate(name: str, before: str | None, runs: int | None, model: str) -> dict:
    data, texts = load_cases(name), {"none": None, "current": skill_text(name)}
    same = False
    if before:
        old = skill_text(name, before)
        same = body(old) == body(texts["current"])
        if not same:
            texts["before"] = old
    with tempfile.TemporaryDirectory(prefix="skill-behavior-") as tmp, ThreadPoolExecutor(AT_ONCE) as pool:
        for arm, text in texts.items():
            Path(tmp, arm).mkdir()
            if text:
                folder = Path(tmp, arm, ".claude", "skills", name)
                folder.mkdir(parents=True)
                folder.joinpath("SKILL.md").write_text(text)
        plan = [(arm, case) for arm in texts for case in data["cases"] for _ in range(runs or data["rule"]["runs"])]
        random.shuffle(plan)
        jobs = [pool.submit(ask, case["prompt"], Path(tmp, arm), name if texts[arm] else None, model)
                for arm, case in plan]
        answers = []  # (answer, case, error) with no arm, so the checks are blind
        for (_, case), job in zip(plan, jobs):
            error = job.exception()
            if error and not isinstance(error, (RunError, OSError)):
                raise error
            answers.append((None if error else job.result(), case, str(error) if error else None))
    missed = [[] if error else failed_checks(answer, case["checks"]) for answer, case, error in answers]
    rows = [{"arm": arm, "case": case["name"], "missed": miss, "error": error, "answer": answer}
            for (arm, _), (answer, case, error), miss in zip(plan, answers, missed)]
    return score(data, list(texts), rows) | {"before": before, "same_text": same}


def show(row: dict) -> str:
    verdict = {True: "PASS", False: "FAIL", None: "NO VERDICT"}[row["passed"]]
    lines = [f"{verdict} {row['skill']} (rule: current at least {row['rule']['min']:.0%} and not worse, "
             f"a difference counts from {row['rule']['min_gain']:.0%})"]
    lines += [f"  {arm}: {ok}/{n} runs did the right thing" for arm, (ok, n) in row["total"].items()]
    lines += [f"  current against {'no skill' if arm == 'none' else row['before']}: {word}"
              for arm, word in row["versus"].items()]
    if row["same_text"]:
        lines.append(f"  the steps are the same at {row['before']}, so that arm was not run")
    lines += [f"  - {name}: " + ", ".join(f"{arm} {ok}/{n}" for arm, (ok, n) in arms.items())
              for name, arms in row["cases"].items()]
    lines += [f"  failed run: {e}" for e in sorted(set(row["errors"]))]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    known = sorted(p.stem for p in CASES.glob("*.json"))
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--skill", choices=known, action="append", help="test only this one (can repeat)")
    p.add_argument("--before", metavar="REF", help="also test the skill as it was at this git ref, such as origin/main")
    p.add_argument("--runs", type=int, help="runs per case and arm, 2 or more (default: the number in the case file)")
    p.add_argument("--model", default=MODEL)
    p.add_argument("--json", action="store_true", help="also gives every answer, to read what went wrong")
    a = p.parse_args(argv)
    if a.runs is not None and a.runs < 2:
        p.error("--runs must be 2 or more: one run is a hint, not proof")
    try:
        rows = [evaluate(name, a.before, a.runs, a.model) for name in a.skill or known]
    except (ValueError, KeyError, OSError) as e:
        print(f"skill_behavior: {e}", file=sys.stderr)
        return 2
    print(json.dumps({"model": a.model, "skills": rows}, indent=2) if a.json else "\n".join(map(show, rows)))
    return 2 if any(r["passed"] is None for r in rows) else int(not all(r["passed"] for r in rows))


if __name__ == "__main__":
    sys.exit(main())
