#!/usr/bin/env python3
"""Improve one file in small measured tries: keep a try that scores better, undo every other one. No AI.

  experiment.py start SPEC.json     check the rules, lock the scorer, measure the start
  experiment.py try --note "..."    score your edit: keep = a commit, discard or crash = the file goes back
  experiment.py log                 every try so far
  experiment.py finish              score start and best on the held-out command, once, and close

The spec (see tests/evals/brain-search/spec.json) is JSON:
  name, file            the one file a try may change
  score                 a command. The first word of its last line is the score
  better                "higher" or "lower"
  min_gain              the smallest gain that counts, above 0
  max_tries, time_limit tries in total, and seconds for one try with its guard
  guard                 a command that must still pass, such as the tests
  locked                files and folders that hold the scorer and its data
  repeats, final        optional: runs per score (default 3), and the held-out score command
Commands run without a shell, from the top of the repo. State stays in .experiment/, which git ignores.
It works only on a branch that is not main, and starts only in a clean tree. It cannot stop the commands in the
spec from writing elsewhere, so read a spec before you start it.
Exit code: 0 kept or fine, 1 discarded or crashed, 2 refused (nothing was scored or undone).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path
from statistics import median

NEED = {"name": str, "file": str, "score": str, "better": str, "min_gain": (int, float), "max_tries": int,
        "time_limit": (int, float), "guard": str, "locked": list}
MAX_TRIES = 50


class Refused(Exception):
    """A rule is broken. Nothing is changed."""


class Crash(Exception):
    """A command failed, hung or gave no number."""


def git(root: Path, *args: str, check: bool = True) -> str:
    got = subprocess.run(["git", *args], cwd=root, capture_output=True, text=True)
    if check and got.returncode:
        raise Refused(f"git {args[0]}: {got.stderr.strip() or got.stdout.strip()}")
    return got.stdout


def changed(root: Path) -> set[str]:
    out = git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    return {entry[3:] for entry in out.split("\0") if entry}


def on_branch(root: Path) -> str:
    branch = git(root, "branch", "--show-current").strip()
    default = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False).strip()
    if not branch or branch in {"main", "master", default.removeprefix("origin/")}:
        raise Refused(f"this is {branch or 'no branch'}. Work on a branch of its own")
    return branch


def inside(root: Path, name: str) -> Path:
    path = root / name
    if path.is_symlink() or not path.exists() or path.resolve() != path or root not in path.parents:
        raise Refused(f"{name} is missing, a link, or outside this worktree")
    return path


def hashes(root: Path, names: list[str]) -> dict[str, str]:
    """A hash for every file under the locked names, so a changed, added or removed file shows."""
    files = {}
    for name in names:
        top = inside(root, name)
        for path in sorted(top.rglob("*")) if top.is_dir() else [top]:
            if path.is_file() and "__pycache__" not in path.parts:
                files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return files


def run(root: Path, command: str, limit: float) -> str:
    """Output of a command. Its whole process group is stopped at the limit, and at the end."""
    env = os.environ | {"PYTHONDONTWRITEBYTECODE": "1"}
    try:
        proc = subprocess.Popen(shlex.split(command), cwd=root, env=env, text=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as e:
        raise Crash(f"cannot start {command}: {e}") from e
    try:
        out, _ = proc.communicate(timeout=max(limit, 0.01))
    except subprocess.TimeoutExpired:
        raise Crash(f"over the time limit: {command}") from None
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        proc.wait()
    if proc.returncode:
        raise Crash(f"{command} failed: {' '.join(out.split())[-200:]}")
    return out


def drop_cache(path: Path) -> None:
    """After a quick edit of the same size, Python would still run its cached copy of the old file."""
    for old in (path.parent / "__pycache__").glob(f"{path.stem}.*.pyc"):
        old.unlink()


def measure(root: Path, command: str, repeats: int, end: float) -> list[float]:
    scores = []
    for _ in range(repeats):
        words = (run(root, command, end - time.monotonic()).strip().splitlines() or [""])[-1].split()
        try:
            scores.append(float(words[0]))
        except (IndexError, ValueError):
            raise Crash("the last line of the score command is not a number") from None
        if not math.isfinite(scores[-1]):
            raise Crash("the score is not a normal number")
    return scores


def load_spec(path: Path) -> dict:
    spec = {"repeats": 3, "final": None} | json.loads(path.read_text())
    bad = [k for k, kind in NEED.items() if not isinstance(spec.get(k), kind) or isinstance(spec.get(k), bool)]
    if bad or spec["better"] not in ("higher", "lower") or not spec["min_gain"] > 0 or spec["time_limit"] <= 0 \
            or not 1 <= spec["max_tries"] <= MAX_TRIES or spec["repeats"] < 2 or not spec["locked"]:
        raise Refused(f"the spec is not complete: {', '.join(bad) or 'a value is out of range'}")
    return spec


class Experiment:
    def __init__(self, root: Path):
        self.root, self.home = root, root / ".experiment"
        self.path = self.home / "state.json"

    def load(self) -> dict:
        if not self.path.is_file():
            raise Refused("no experiment here. Run start first")
        return json.loads(self.path.read_text())

    @contextlib.contextmanager
    def alone(self):
        """One command at a time in this worktree."""
        import fcntl  # not on Windows, where main stops first
        if not self.home.is_dir():
            yield  # start has not run, so there is nothing to protect yet
            return
        with open(self.home / "lock", "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Refused("another command of this script runs right now") from None
            yield

    def save(self, state: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2) + "\n")
        tmp.replace(self.path)

    def start(self, spec_path: Path) -> str:
        branch = on_branch(self.root)
        if self.path.exists():
            raise Refused("an experiment already ran in this worktree. Use a new worktree for the next one")
        if dirty := changed(self.root):
            raise Refused(f"the tree is not clean: {', '.join(sorted(dirty)[:5])}")
        spec = load_spec(spec_path)
        file = inside(self.root, spec["file"]).relative_to(self.root).as_posix()
        if not git(self.root, "ls-files", "--", file).strip() or file != spec["file"]:
            raise Refused(f"{spec['file']} is not one file that git tracks")
        locked = hashes(self.root, spec["locked"])
        if file in locked:
            raise Refused(f"{file} is locked, so a try could not change it")
        end = time.monotonic() + spec["time_limit"]
        run(self.root, spec["guard"], end - time.monotonic())
        scores = measure(self.root, spec["score"], spec["repeats"], end)
        if dirty := changed(self.root):
            raise Refused(f"the score or guard command leaves files behind: {', '.join(sorted(dirty)[:5])}")
        head = git(self.root, "rev-parse", "HEAD").strip()
        self.home.mkdir(exist_ok=True)
        (self.home / ".gitignore").write_text("*\n")
        self.save({"spec": spec, "branch": branch, "start": head, "head": head, "locked": locked, "first": median(scores),
                   "best": median(scores), "spread": max(scores) - min(scores), "tries": [], "final": None})
        return f"start: score {median(scores):g}, spread {max(scores) - min(scores):g}. {spec['max_tries']} tries"

    def check(self, state: dict, allowed: set[str]) -> None:
        """Refuse when anything but the one file is not as it was."""
        if state["final"]:
            raise Refused("this experiment is closed")
        if on_branch(self.root) != state["branch"]:
            raise Refused(f"this experiment belongs to the branch {state['branch']}")
        if git(self.root, "rev-parse", "HEAD").strip() != state["head"]:
            raise Refused("there is a commit that this script did not make")
        now = hashes(self.root, state["spec"]["locked"])
        other = {f for f in now.keys() | state["locked"].keys() if now.get(f) != state["locked"].get(f)}
        if other := other | (changed(self.root) - allowed):
            raise Refused(f"only {state['spec']['file']} may change. Also changed: {', '.join(sorted(other)[:5])}")

    def restore(self, state: dict) -> None:
        git(self.root, "restore", "--source", state["head"], "--staged", "--worktree", "--", state["spec"]["file"])

    def attempt(self, note: str) -> dict:
        state = self.load()
        spec, file = state["spec"], state["spec"]["file"]
        if len(state["tries"]) >= spec["max_tries"]:
            raise Refused(f"all {spec['max_tries']} tries are used. Run finish")
        self.check(state, {file})
        text = inside(self.root, file).read_bytes()
        drop_cache(self.root / file)
        if file not in changed(self.root):
            raise Refused(f"{file} did not change")
        row = {"try": len(state["tries"]) + 1, "result": "crash", "score": None, "note": note, "why": "stopped half way"}
        state["tries"].append(row)
        self.save(state)  # first, so a try that is killed still counts
        end, sign = time.monotonic() + spec["time_limit"], 1 if spec["better"] == "higher" else -1
        try:
            scores = measure(self.root, spec["score"], spec["repeats"], end)
            spread = max(state["spread"], max(scores) - min(scores))
            row["score"], gain = median(scores), sign * (median(scores) - state["best"])
            row["result"], row["why"] = "discard", f"gain {gain:g}, needs {spec['min_gain']:g} and more than the spread {spread:g}"
            if gain >= spec["min_gain"] - 1e-9 and gain > spread:
                try:
                    run(self.root, spec["guard"], end - time.monotonic())
                    row["result"], row["why"] = "keep", f"gain {gain:g}"
                except Crash as e:
                    row["why"] = f"better, but the guard did not pass. {e}"
            self.check(state, {file})
            if inside(self.root, file).read_bytes() != text:
                raise Refused(f"{file} changed while it was scored")
        except (Crash, Refused) as e:
            row["result"], row["why"] = "crash", str(e)
        if row["result"] == "keep":
            try:
                self.commit(state, row)
                state.update(head=git(self.root, "rev-parse", "HEAD").strip(), best=row["score"], spread=spread)
            except Refused as e:
                row["result"], row["why"] = "crash", str(e)
        if row["result"] != "keep":
            self.restore(state)
        self.save(state)
        return row

    def commit(self, state: dict, row: dict) -> None:
        name = [] if git(self.root, "var", "GIT_COMMITTER_IDENT", check=False) else \
            ["-c", "user.name=experiment", "-c", "user.email=experiment@localhost"]
        git(self.root, *name, "commit", "--quiet", "--only", "-m",
            f"experiment {state['spec']['name']}: try {row['try']}, score {state['best']:g} to {row['score']:g}",
            "-m", row["note"], "--", state["spec"]["file"])

    def finish(self) -> str:
        state = self.load()
        self.check(state, set())
        spec, file = state["spec"], state["spec"]["file"]
        kept = sum(t["result"] == "keep" for t in state["tries"])
        lines = [f"{spec['name']}: {len(state['tries'])} tries, {kept} kept, score {state['first']:g} to {state['best']:g}"]
        final = {"first": None, "best": None}
        if spec["final"]:
            path, best = self.root / file, (self.root / file).read_bytes()
            try:
                for key, ref in (("best", state["head"]), ("first", state["start"])):
                    path.write_bytes(subprocess.run(["git", "show", f"{ref}:{file}"], cwd=self.root,
                                                    capture_output=True, check=True).stdout)
                    drop_cache(path)
                    final[key] = median(measure(self.root, spec["final"], spec["repeats"],
                                                time.monotonic() + spec["time_limit"]))
            finally:
                path.write_bytes(best)
            gain = (final["best"] - final["first"]) * (1 if spec["better"] == "higher" else -1)
            lines.append(f"held-out: {final['first']:g} to {final['best']:g}")
            if kept:
                lines.append("the gain holds on held-out data" if gain >= spec["min_gain"] - 1e-9 else
                             "WARNING: the gain does not show on held-out data. Do not merge it as an improvement")
        state["final"] = final
        self.save(state)
        return "\n".join(lines)


def show(row: dict) -> str:
    score = "no score" if row["score"] is None else f"{row['score']:g}"
    return f"{row['try']}. {row['result']}: {score}. {row['note']} ({row['why']})"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="do", required=True)
    sub.add_parser("start").add_argument("spec", type=Path)
    sub.add_parser("try").add_argument("--note", required=True, help="what you changed and why, in one line")
    sub.add_parser("log")
    sub.add_parser("finish")
    a = p.parse_args(argv)
    try:
        if os.name == "nt":
            raise Refused("this does not run on Windows. Use WSL, the Mac or the server")
        exp = Experiment(Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip()).resolve())
        with exp.alone():
            if a.do == "try":
                row = exp.attempt(a.note)
                print(show(row))
                return int(row["result"] != "keep")
            if a.do == "log":
                state = exp.load()
                print("\n".join([f"start: {state['first']:g}, best: {state['best']:g}", *map(show, state["tries"])]))
            else:
                print(exp.start(a.spec) if a.do == "start" else exp.finish())
    except (Refused, Crash, OSError, ValueError) as e:
        print(f"experiment: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
