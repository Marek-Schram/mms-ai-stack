#!/usr/bin/env python3
"""Proof from commands: run test commands in a worktree and record what really happened. No AI.

  proof.py JOB     JOB is JSON, or the same JSON in base64url (safe to pass through any shell)

Job: {"repo": folder, "commit": sha, "commands": [...], "name": "run/step", "timeout": seconds,
      "contains": [sha, ...], "pushed": "branch on origin"}. Only repo, commit and commands are needed.
It runs the commands in a new, temporary worktree of that commit, so files git ignores or a builder left
behind cannot help. It passes only if HEAD is that commit, the tree is clean, every "contains" commit
is in it, origin has it under "pushed", and every command ends with exit code 0.
The record is printed and kept in ~/.local/share/aistack/proof, outside every repo. The caller must
use what this process printed, not a file or a claim: an agent can write both.
Exit code 0 means "a record was made", not "the tests passed". Read "passed".
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

WINDOWS = os.name == "nt"
TIMEOUT = 3600
TAIL = 4000
PARENT = os.getppid()


def data_dir() -> Path:
    base = os.environ.get("AISTACK_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "aistack")
    return Path(base) / "proof"


def git(repo: str, *args: str) -> tuple[int, str]:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    # A hook or a replaced object in this repo could change the fresh copy, so git uses neither.
    safe = ["--no-replace-objects", "-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=false"]
    r = subprocess.run(["git", *safe, "-C", repo, *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace", stdin=subprocess.DEVNULL, timeout=120, env=env)
    return r.returncode, (r.stdout if r.returncode == 0 else r.stderr).strip()


def shell(command: str) -> list[str] | str:
    """A login shell, so the command finds the same tools as in a terminal."""
    if WINDOWS:
        return command
    import pwd
    try:
        mine = pwd.getpwuid(os.getuid()).pw_shell
    except KeyError:
        mine = ""
    return [mine if Path(mine).name in ("bash", "zsh") and os.access(mine, os.X_OK) else "/bin/sh", "-lc", command]


def below(pid: int) -> list[int]:
    """Every process under pid, also one that moved to its own group."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True, text=True).stdout
    children: dict[int, list[int]] = {}
    for line in out.splitlines():
        child, parent = map(int, line.split())
        children.setdefault(parent, []).append(child)
    found, todo = [], [pid]
    while todo:
        more = children.get(todo.pop(), [])
        found += more
        todo += more
    return found


def stop(proc: subprocess.Popen) -> None:
    """End the command and what it started. On Windows a helper whose parent already ended can stay."""
    if WINDOWS:
        if proc.poll() is None:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    else:
        others = below(proc.pid) if proc.poll() is None else []
        for kill, pid in [(os.killpg, proc.pid), *[(os.kill, p) for p in others]]:
            try:
                kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    if proc.poll() is None:
        proc.kill()
    proc.wait()


def run(repo: str, command: str, timeout: float) -> dict:
    started = time.monotonic()
    timed_out = False
    # A file, not a pipe: a helper left running would hold a pipe open and hang us.
    with tempfile.TemporaryFile() as out:
        proc = subprocess.Popen(shell(command), cwd=repo, stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, shell=WINDOWS, start_new_session=not WINDOWS)
        try:
            while proc.poll() is None and not timed_out:
                try:
                    proc.wait(timeout=max(0.1, min(2, started + timeout - time.monotonic())))
                except subprocess.TimeoutExpired:
                    timed_out = time.monotonic() >= started + timeout
                if os.getppid() != PARENT:  # the caller died (never true on Windows): nobody reads this
                    sys.exit(143)
        finally:
            stop(proc)
        size = out.seek(0, os.SEEK_END)
        out.seek(max(0, size - TAIL))
        tail = out.read().decode("utf-8", "replace")
    return {"command": command, "exitCode": None if timed_out else proc.returncode, "timedOut": timed_out,
            "seconds": round(time.monotonic() - started, 1), "tail": tail}


def before(job: dict, record: dict) -> str:
    """Why this tree cannot prove that commit, or ''."""
    repo, want = job["repo"], str(job["commit"]).strip().lower()
    code, head = git(repo, "rev-parse", "--verify", "HEAD^{commit}")
    if code:
        return f"cannot read the commit in {repo}: {head}"
    record["commit"] = head
    record["branch"] = git(repo, "branch", "--show-current")[1]
    dirty = git(repo, "status", "--porcelain", "--untracked-files=normal")
    record["clean"] = dirty == (0, "")
    if not re.fullmatch(r"[0-9a-f]{7,64}", want) or not head.startswith(want):
        return f"the reported commit {want or '(none)'} is not the one checked out, {head}"
    if not record["clean"]:
        return f"the tree has changes that are not in the commit:\n{dirty[1][:1000]}"
    for sha in job.get("contains") or []:
        if git(repo, "merge-base", "--is-ancestor", sha, head)[0]:
            return f"commit {sha} is not merged into {head}"
    branch = job.get("pushed")
    if branch:
        code, out = git(repo, "ls-remote", "origin", f"refs/heads/{branch}")
        if code or out.split("\t")[0] != head:
            return f"origin does not have {head} as the branch {branch}: {out or 'no such branch'}"
    return ""


@contextmanager
def fresh(repo: str, commit: str):
    """A new worktree with only what is in the commit. Gone again at the end."""
    top = tempfile.mkdtemp(prefix="proof-")
    tree = os.path.join(top, "tree")
    try:
        code, out = git(repo, "worktree", "add", "--quiet", "--detach", tree, commit)
        if code:
            raise RuntimeError(f"no fresh worktree of {commit}: {out}")
        yield tree
    finally:
        git(repo, "worktree", "remove", "--force", "--force", tree)
        shutil.rmtree(top, ignore_errors=True)  # Windows can hold a file for a moment
        git(repo, "worktree", "prune")


def prove(job: dict) -> dict:
    commands, limit = job["commands"], float(job.get("timeout") or TIMEOUT)
    record: dict = {"passed": False, "reason": "", "commit": "", "branch": "", "clean": False, "runs": [],
                    "startedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"), "seconds": 0.0}
    started = time.monotonic()
    record["reason"] = before(job, record) if commands else "there is no test command"
    if not record["reason"]:
        with fresh(job["repo"], record["commit"]) as tree:
            for command in commands:
                left = limit - (time.monotonic() - started)
                if left <= 0:
                    record["reason"] = f"stopped after {limit:g} seconds, before: {command}"
                    break
                result = run(tree, command, left)
                record["runs"].append(result)
                if result["timedOut"]:
                    record["reason"] = f"stopped after {limit:g} seconds: {command}"
                elif result["exitCode"] != 0:
                    record["reason"] = f"exit code {result['exitCode']}: {command}"
                if record["reason"]:
                    break
            if not record["reason"] and git(tree, "rev-parse", "HEAD") != (0, record["commit"]):
                record["reason"] = "the commit changed while the tests ran"
    record["passed"] = not record["reason"]
    record["seconds"] = round(time.monotonic() - started, 1)
    return record


def save(name: str, job: dict, record: dict) -> None:
    parts = [re.sub(r"[^\w.-]", "_", p).strip(".") or "_" for p in name.split("/")]
    path = data_dir().joinpath(*parts[:-1], parts[-1] + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"job": job, **record}, indent=1), encoding="utf-8")


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    text = argv[0]
    if not text.lstrip().startswith("{"):
        text = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)).decode("utf-8")
    job = json.loads(text)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that `finally` stops the tests too
    record = prove(job)
    save(str(job.get("name") or f"manual/{int(time.time())}"), job, record)
    print(json.dumps(record))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
