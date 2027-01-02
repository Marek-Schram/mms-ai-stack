#!/usr/bin/env python3
"""The keeper: runs on every computer, every 30 minutes, from workflows/keeper.ts. No AI.

  keeper.py run        sync the brain, update this repo and its skills, check both, tell HQ
  keeper.py rollback   go back to the version before the last update, and skip the bad one
  keeper.py status     print the last result
  keeper.py accept X   a changed skill or plugin is fine: stop reporting it. X is its name, or all

Brain: saves edits, joins them with GitHub and pushes. A real conflict is reported and both sides
stay as they are. It never force-pushes the brain, deletes a note or picks a winner.
Update: only a clean copy on the follow branch (main) moves, only forward, and only after the new
version passes its own tests in a separate folder. A version that fails is put back and skipped.
Brain check: once a week, on the computer with the local model. Only counts go in the status.
Pins: says when a skill or plugin that is not ours changed. It only notices, it stops nothing.
Status: one small JSON file on the branch status/<computer> of the private brain repo. HQ reads it.
Only that branch and waiting/<computer> (see waiting.py) are ever force-pushed: they hold nothing but the newest state.

This file does not import aistack at the top, so `rollback` works when an update broke it.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(os.environ.get("AISTACK_REPO") or Path(__file__).resolve().parent.parent)
SETTLE_SECONDS = 120      # a file changed in the last 2 minutes may still be in use
MAX_DELETES = 10          # more deleted notes than this needs a person
TOOLS_DAYS = 7
TOOLS_FORMAT = 2        # raise it when the review covers more, so every computer looks again
HQ_SILENT_HOURS = 6
BRAIN_CHECK_DAYS = 7
BRAIN_RETRY_HOURS = 6     # the check failed or the local model was off: try again after this
BRAIN_CHECK_ROLE = "local-model-host"  # one computer only, and note text stays on it
APPEND_ONLY = ("inbox/inbox.md", "decisions/log.md")  # both sides keep their new lines


class Problem(Exception):
    """Something a person or HQ must look at. Nothing was changed by the step that raised it."""


def data_dir() -> Path:
    base = os.environ.get("AISTACK_DATA") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "aistack")
    path = Path(base) / "keeper"
    path.mkdir(parents=True, exist_ok=True)
    return path


def load(name: str, default):
    try:
        return json.loads((data_dir() / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save(name: str, data) -> None:
    tmp = data_dir() / (name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(data_dir() / name)


def call(cmd: list[str], cwd: Path | None = None, text_in: str | None = None,
         timeout: int = 120, env: dict | None = None) -> subprocess.CompletedProcess:
    exe = shutil.which(cmd[0]) or cmd[0]  # Windows needs the full name of t3.cmd
    try:
        # Bytes, not text: on Windows text mode turns \n into \r\n, and git mktree then names a file "status.json\r"
        r = subprocess.run([exe, *cmd[1:]], cwd=cwd, input=(text_in or "").encode(), capture_output=True,
                           timeout=timeout, env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})})
        out, err = (b.decode("utf-8", "replace").replace("\r\n", "\n") for b in (r.stdout, r.stderr))
        return subprocess.CompletedProcess(cmd, r.returncode, out, err)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(cmd, 124, "", f"{type(exc).__name__}: {cmd[0]}")


def git(repo: Path, *args: str, text_in: str | None = None, ok: bool = True) -> str:
    """Runs git with hooks off: an AI tool can write in these folders, so a planted hook must not run."""
    who = []
    if args[0] in ("commit", "merge") and not call(["git", "config", "user.email"], cwd=repo).stdout.strip():
        who = ["-c", "user.name=keeper", "-c", "user.email=keeper@localhost"]  # a fresh computer has no git name yet
    r = call(["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", *who, *args], cwd=repo, text_in=text_in)
    if ok and r.returncode != 0:
        raise Problem(f"git {args[0]} failed: {(r.stderr.strip() or r.stdout.strip())[-200:]}")
    return r.stdout.strip("\n") if r.returncode == 0 else ""


def passes(repo: Path, *args: str) -> bool:
    return call(["git", *args], cwd=repo).returncode == 0


def git_path(repo: Path, name: str) -> Path:
    return (repo / git(repo, "rev-parse", "--git-path", name)).resolve()


def refuse_if_busy(repo: Path) -> None:
    for name in ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD"):
        if git_path(repo, name).exists():
            raise Problem("a merge or rebase was started here and not finished")


def changes(repo: Path) -> list[tuple[str, str]]:
    """(state, path) for every changed or new file."""
    parts = git(repo, "-c", "status.renames=false", "status", "--porcelain", "-z", "-uall").split("\0")
    return [(p[:2], p[3:]) for p in parts if len(p) > 3]


def counts(repo: Path, other: str) -> tuple[int, int]:
    ahead, behind = git(repo, "rev-list", "--left-right", "--count", f"HEAD...{other}").split()
    return int(ahead), int(behind)


# ----- the brain -----
def secret_lines(repo: Path, paths: list[str]) -> list[str]:
    """Files whose new lines look like a secret. Gives names only, never the text."""
    sys.path.insert(0, str(REPO))
    from aistack.privacy import BLOCKED, Rules
    rules, bad = Rules(), []
    for path in paths:
        if passes(repo, "ls-files", "--error-unmatch", "--", path):
            diff = git(repo, "diff", "HEAD", "--unified=0", "--", path)
            lines = [line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++")]
        else:
            lines = (repo / path).read_text(encoding="utf-8", errors="replace").splitlines()
        if any(rules.check_text(line).level == BLOCKED for line in lines):
            bad.append(path)
    return bad


def keep_both_sides(repo: Path) -> None:
    """Two computers often add a line at the same place in these files. Git then keeps both lines."""
    info = git_path(repo, "info/attributes")
    have = info.read_text() if info.is_file() else ""
    want = [f"{p} merge=union" for p in APPEND_ONLY if f"{p} merge=union" not in have]
    if want:
        info.parent.mkdir(parents=True, exist_ok=True)
        info.write_text(have + ("" if not have or have.endswith("\n") else "\n") + "\n".join(want) + "\n")


def drop_open_twins(repo: Path) -> None:
    """Keeping both sides can bring a replaced decision back as open. Drop the open copy when the
    same words also stand there marked as replaced. Called right after our own merge commit."""
    path = repo / "decisions/log.md"
    if not path.is_file():
        return
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
        lines = fh.read().splitlines(keepends=True)
    replaced = {re.sub(r" \(replaced \d{4}-\d{2}-\d{2}\)$", "", x.rstrip()) for x in lines
                if re.search(r" \(replaced \d{4}-\d{2}-\d{2}\)$", x.rstrip())}
    kept = [x for x in lines if x.rstrip() not in replaced]
    if len(kept) == len(lines):
        return
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write("".join(kept))
    git(repo, "commit", "--quiet", "--amend", "--no-edit", "--", "decisions/log.md")


def brain_sync(repo: Path, host: str, now: float) -> str:
    if not (repo / ".git").exists():
        raise Problem("the second brain is not on this computer")
    refuse_if_busy(repo)
    if git(repo, "branch", "--show-current") != "main":
        raise Problem("the brain is not on its main branch")
    keep_both_sides(repo)
    did = []
    dirty = changes(repo)
    for _, path in dirty:
        file = repo / path
        if file.exists() and now - file.stat().st_mtime < SETTLE_SECONDS:
            return "waiting: a note is being edited right now"
    if dirty:
        gone = [p for state, p in dirty if "D" in state]
        if len(gone) > MAX_DELETES:
            raise Problem(f"{len(gone)} notes were deleted here and not committed. Check that before it syncs")
        bad = secret_lines(repo, [p for state, p in dirty if "D" not in state])
        if bad:
            raise Problem("a new line looks like a password, key or card number, so nothing was sent: " + ", ".join(bad[:3]))
        paths = [p for _, p in dirty]
        git(repo, "add", "-A", "--", *paths)
        git(repo, "commit", "--quiet", "-m", f"brain: auto-sync {host} {time.strftime('%Y-%m-%d %H:%M', time.localtime(now))}")
        did.append(f"saved {len(paths)} files")
    for attempt in (1, 2):
        git(repo, "fetch", "--quiet", "origin", "main")
        ahead, behind = counts(repo, "origin/main")
        if behind and ahead:
            test = call(["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", "HEAD", "origin/main"], cwd=repo)
            if test.returncode == 1:
                files = [f for f in test.stdout.splitlines()[1:] if f]
                raise Problem("the same lines were changed on two computers. Both versions are safe. Files: "
                              + ", ".join(files[:5]))
            if test.returncode != 0:
                raise Problem("git could not test the merge: " + test.stderr.strip()[-150:])
            try:
                git(repo, "merge", "--quiet", "--no-edit", "-m", f"brain: join {host} with GitHub", "origin/main")
            except Problem:
                git(repo, "merge", "--abort", ok=False)
                raise
            drop_open_twins(repo)
            did.append(f"joined {behind} changes")
        elif behind:
            git(repo, "merge", "--quiet", "--ff-only", "origin/main")
            did.append(f"got {behind} changes")
        if not ahead:
            break
        if passes(repo, "-c", "core.hooksPath=/dev/null", "push", "--quiet", "origin", "HEAD:refs/heads/main"):
            did.append(f"sent {ahead} changes")
            break
        if attempt == 2:
            raise Problem("could not push to GitHub")
    return ", ".join(did) or "up to date"


# ----- this repo and its skills -----
def aistack(*args: str, timeout: int = 120) -> subprocess.CompletedProcess:
    return call([sys.executable, "-m", "aistack", *args], cwd=REPO, timeout=timeout)


def apply_setup() -> None:
    """Copy skills and workflows from the current version, then check that the tools start."""
    for args in (("setup", "skills"), ("setup", "workflows"), ("index", "--check")):
        r = aistack(*args)
        if r.returncode != 0:
            raise Problem(f"aistack {' '.join(args)} failed: {(r.stderr or r.stdout).strip()[-200:]}")


def candidate_ok(repo: Path, sha: str) -> tuple[bool, str]:
    """Run the new version's own tests in a separate folder, before this copy moves."""
    tmp = Path(tempfile.mkdtemp(prefix="keeper-"))
    try:
        git(repo, "worktree", "add", "--quiet", "--detach", str(tmp / "new"), sha)
        env = {k: "" for k in ("AISTACK_REAL_BRAIN", "AISTACK_REPO", "AISTACK_MACHINE")}
        for _ in range(2):  # a busy computer can fail a good version once
            r = call([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], cwd=tmp / "new",
                     timeout=400, env=env)
            if r.returncode == 0:
                break
        return r.returncode == 0, r.stderr.strip()[-300:]
    finally:
        git(repo, "worktree", "remove", "--force", str(tmp / "new"), ok=False)
        shutil.rmtree(tmp, ignore_errors=True)
        git(repo, "worktree", "prune", ok=False)


def stack_update(repo: Path) -> str:
    state = load("update.json", {})
    follow, bad = state.get("follow", "main"), state.get("bad", [])
    refuse_if_busy(repo)
    if changes(repo):
        raise Problem("~/mms-ai-stack has edits that are not committed, so it was not updated")
    if follow != "main":  # a test branch was followed: go back to main once main holds all of it
        git(repo, "fetch", "--quiet", "origin", "main")
        if passes(repo, "merge-base", "--is-ancestor", f"refs/remotes/origin/{follow}", "refs/remotes/origin/main"):
            follow = "main"
            state = {**state, "follow": "main"}
            save("update.json", state)
    git(repo, "fetch", "--quiet", "origin", follow)
    target = git(repo, "rev-parse", f"refs/remotes/origin/{follow}")
    head = git(repo, "rev-parse", "HEAD")
    branch = git(repo, "branch", "--show-current")
    contained = passes(repo, "merge-base", "--is-ancestor", "HEAD", target)
    if branch != follow and not contained:
        raise Problem(f"~/mms-ai-stack is on {branch or 'no branch'} with work that is not on {follow}, so it was not updated")
    if not contained:
        raise Problem(f"~/mms-ai-stack has its own commits on {follow}, so it was not updated")
    if target in bad:
        raise Problem(f"version {target[:7]} was bad here and is skipped. Still on {head[:7]}")
    if branch == follow and head == target:
        return f"up to date at {head[:7]}"
    if head != target:
        good, why = candidate_ok(repo, target)
        if not good:
            save("update.json", state | {"bad": (bad + [target])[-20:]})
            raise Problem(f"version {target[:7]} failed its tests and was not used: {why}")
    if branch != follow:
        if passes(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{follow}"):
            if not passes(repo, "merge-base", "--is-ancestor", follow, target):
                raise Problem(f"the local {follow} branch has its own commits, so it was not updated")
            git(repo, "switch", "--quiet", follow)
        else:
            git(repo, "switch", "--quiet", "--create", follow, "--track", f"origin/{follow}")
    git(repo, "merge", "--quiet", "--ff-only", target)
    try:
        apply_setup()
    except Problem as exc:
        git(repo, "reset", "--quiet", "--keep", head)
        save("update.json", state | {"bad": (bad + [target])[-20:]})
        apply_setup()
        raise Problem(f"version {target[:7]} did not install, so {head[:7]} was put back: {exc}") from exc
    save("update.json", state | {"history": (state.get("history", []) + [head])[-20:]})
    return f"updated {head[:7]} to {target[:7]}"


def rollback(repo: Path) -> str:
    state = load("update.json", {})
    history = state.get("history", [])
    if not history:
        raise Problem("there is no earlier version to go back to")
    refuse_if_busy(repo)
    if changes(repo):
        raise Problem("~/mms-ai-stack has edits that are not committed")
    head, back = git(repo, "rev-parse", "HEAD"), history[-1]
    if not passes(repo, "merge-base", "--is-ancestor", back, head):
        raise Problem("the earlier version is not part of this one")
    if git(repo, "rev-list", "--count", f"origin/{state.get('follow', 'main')}..HEAD") != "0":
        raise Problem("this copy has its own commits that are not on GitHub")
    git(repo, "reset", "--quiet", "--keep", back)
    save("update.json", state | {"history": history[:-1], "bad": (state.get("bad", []) + [head])[-20:]})
    apply_setup()
    return f"went back from {head[:7]} to {back[:7]}. {head[:7]} is skipped until a newer version comes"


def skills_check() -> str:
    """Repairs missing and old copies. Reports copies that were edited by hand."""
    code = "import json; from aistack import setup; print(json.dumps(setup.check_skills()))"

    def look() -> dict:
        r = call([sys.executable, "-c", code], cwd=REPO)
        if r.returncode != 0:
            raise Problem("could not check the skills: " + r.stderr.strip()[-200:])
        return json.loads(r.stdout)

    found = look()
    fixed = len(found.get("missing", [])) + len(found.get("old", []))
    if fixed:
        apply_setup()
        found = look()
    for state, why in (("edited", "were edited by hand and will not update"), ("other", "are blocked by another skill with the same name"),
                       ("missing", "could not be copied"), ("old", "could not be updated")):
        if found.get(state):
            raise Problem(f"{len(found[state])} skill copies {why}: {', '.join(found[state][:4])}")
    return f"repaired {fixed} copies" if fixed else "all copies match"


def search_check() -> str:
    r = aistack("search", "repo brain preferences", "--json", timeout=60)
    if r.returncode != 0 or '"path"' not in r.stdout:
        raise Problem("brain search gives no answer: " + (r.stderr or r.stdout).strip()[-200:])
    return "answers"


# ----- what HQ gets to see -----
def environment_id() -> str:
    try:
        return (Path.home() / ".t3" / "userdata" / "environment-id").read_text().strip()
    except OSError:
        return ""


def fetch_statuses(repo: Path, fresh: bool = False, kind: str = "status") -> dict[str, dict]:
    """The newest status (or kind="waiting", see waiting.py) of every computer, from the brain repo's branches. Without a
    connection these are the last ones seen. Pass fresh=True to get a Problem instead: old
    statuses must not make a working computer look silent."""
    got = call(["git", "fetch", "--quiet", "--prune", "origin", f"+refs/heads/{kind}/*:refs/{kind}/*"], cwd=repo)
    if fresh and got.returncode:
        raise Problem(f"cannot get the statuses: {got.stderr.strip()[:200]}")
    out = {}
    for ref in git(repo, "for-each-ref", "--format=%(refname)", f"refs/{kind}", ok=False).splitlines():
        try:
            out[ref.rsplit("/", 1)[1]] = json.loads(git(repo, "show", f"{ref}:status.json"))
        except (Problem, ValueError):
            continue
    return out


def my_chats(places: dict[str, list[str]], env: str) -> dict | None:
    """{project id: [chat, ..]} for the projects HQ follows here. None when T3 Code does not answer."""
    out = {}
    for pid in places.get(env, []):
        r = call(["t3", "thread", "list", "--project", pid, "--json"], timeout=60)
        try:
            rows = json.loads(r.stdout) if r.returncode == 0 else None
        except ValueError:
            rows = None
        if rows is None:
            return None
        out[pid] = [{k: t.get(k) for k in ("threadId", "title", "status", "waitingForInput", "parentThreadId", "settled")}
                    for t in rows if not t.get("settled") and not t.get("parentThreadId")]
    return out


def tools_review(now: float) -> dict:
    """Once a week: the tools on this computer that need a decision. Read only."""
    last = load("tools.json", {})
    if last.get("format") == TOOLS_FORMAT and now - last.get("at", 0) < TOOLS_DAYS * 86400:
        return last
    r = aistack("doctor", "--tools", "--json")
    try:
        data = json.loads(r.stdout)
    except ValueError:
        return last
    rows = data.get("proposal", [p for p in data.get("plan", []) if p["action"] not in ("keep", "project")])
    last = {"at": now, "format": TOOLS_FORMAT, "rows": sorted(f"{p['action']} {p['kind']} {p['name']}" for p in rows)}
    save("tools.json", last)
    return last


def brain_check(roles: list[str], now: float) -> dict:
    """Once a week on one computer: how many things `aistack brain check` found, per kind. When the
    local model is off, only the contradictions wait. Never a problem: nothing here is urgent."""
    if BRAIN_CHECK_ROLE not in roles:
        return {}
    last = load("brain-check.json", {})
    due = now - last.get("at", 0) >= BRAIN_CHECK_DAYS * 86400
    waiting = last.get("contradictions", {}).get("state") == "not checked"
    if (due or waiting) and now - last.get("tried", 0) >= BRAIN_RETRY_HOURS * 3600:
        last["tried"] = now
        save("brain-check.json", last)  # first, so a crash or a timeout also waits

        def look(*flags: str, timeout: int = 60) -> dict | None:
            try:
                found = json.loads(aistack("brain", "check", "--json", *flags, timeout=timeout).stdout)
                return found if isinstance(found, dict) else None
            except ValueError:
                return None

        if due:
            found = look()
            if found is None:
                last["error"] = "the brain check did not run"
            else:
                last = {"tried": now, "at": now, "counts": {kind: len(rows) for kind, rows in found.items()},
                        "contradictions": {"state": "not checked"}}
        if "error" not in last:
            asked = (look("--contradictions", timeout=150) or {}).get("contradictions", {})
            if asked.get("state") in ("checked", "partly"):
                last["contradictions"] = {"state": asked["state"], "at": now, "found": len(asked["found"]),
                                          "answered": asked["answered"], "candidates": asked["candidates"]}
        save("brain-check.json", last)
    return {k: v for k, v in last.items() if k != "tried"}


def pins_review(now: float) -> dict:
    """Third-party skills and plugins that changed since someone accepted them. News, never a problem."""
    code = ("import json, sys; from pathlib import Path; from aistack import pins; "
            "print(json.dumps(pins.review(Path(sys.argv[1]), Path.home(), float(sys.argv[2]))))")
    r = call([sys.executable, "-c", code, str(data_dir() / "pins.json"), str(now)], cwd=REPO)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"error": "could not look at the skills and plugins: " + r.stderr.strip()[-200:]}


def accept(name: str) -> str:
    sys.path.insert(0, str(REPO))
    from aistack import pins
    done = pins.accept(data_dir() / "pins.json", name)
    if not done:
        raise Problem(f"nothing that changed has the name {name}. `keeper.py status` lists them under pins")
    return "accepted: " + ", ".join(done)


def publish(repo: Path, name: str, status: dict, kind: str = "status") -> None:
    """Put the status on its own branch as one commit without history."""
    who = {k: v for role in ("AUTHOR", "COMMITTER") for k, v in
           ((f"GIT_{role}_NAME", "keeper"), (f"GIT_{role}_EMAIL", "keeper@localhost"))}
    blob = git(repo, "hash-object", "-w", "--stdin", text_in=json.dumps(status, indent=1, sort_keys=True))
    tree = git(repo, "mktree", text_in=f"100644 blob {blob}\tstatus.json\n")
    r = call(["git", "commit-tree", tree, "-m", f"{kind} of {name}"], cwd=repo, env=who)
    if r.returncode != 0:
        raise Problem("could not write the status")
    git(repo, "push", "--quiet", "--force", "origin", f"{r.stdout.strip()}:refs/heads/{kind}/{name}")


def machine() -> tuple[str, list[str], Path]:
    sys.path.insert(0, str(REPO))
    try:
        from aistack import config
        m = config.current_machine()
        if m:
            return m.name, m.roles, config.brain_path()
    except Exception:  # noqa: BLE001 - a broken update must not stop the status
        pass
    host = re.sub(r"[^a-z0-9-]+", "-", socket.gethostname().lower().split(".")[0]).strip("-") or "unknown"
    return host, [], Path(os.environ.get("AISTACK_BRAIN") or Path.home() / "second-brain")


def hq_places() -> dict[str, list[str]]:
    """On HQ's computer: which T3 Code projects to follow on each computer."""
    base = Path(os.environ.get("HQ_DIR") or Path.home() / "hq")
    try:
        projects = json.loads((base / "projects.json").read_text(encoding="utf-8")).get("projects", [])
    except (OSError, ValueError):
        return {}
    out: dict[str, list[str]] = {}
    for p in projects:
        if p.get("state") != "paused":
            for place in p.get("places", []):
                if place.get("environmentId") and place.get("projectId"):
                    out.setdefault(place["environmentId"], []).append(place["projectId"])
    return out


def hq_silent(statuses: dict, now: float) -> str:
    """On the backup computer: a line when HQ's computer stopped reporting. Once per silence."""
    hq = next((s for s in statuses.values() if "hq" in s.get("roles", [])), None)
    told = load("hq-silent.json", {})
    hours = (now - hq["at"]) / 3600 if hq else 0
    if hours < HQ_SILENT_HOURS:
        if told:
            save("hq-silent.json", {})
        return ""
    if told.get("since") == hq["at"]:
        return ""
    save("hq-silent.json", {"since": hq["at"]})
    return f"HQ's computer ({hq['machine']}) has not reported for {hours:.0f} hours. Check that it is on and that T3 Code runs."


def waiting_stale(now: float) -> str:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import waiting  # not at the top: it imports this file
    return waiting.stale(now)


def run(now: float | None = None) -> dict:
    now = now or time.time()
    name, roles, brain = machine()
    status: dict = {"machine": name, "roles": roles, "at": now, "environmentId": environment_id(),
                    "disk_free_gb": round(shutil.disk_usage(Path.home()).free / 1e9, 1), "problems": {}, "done": {}}
    steps = (("brain sync", lambda: brain_sync(brain, name, now)), ("skill update", lambda: stack_update(REPO)),
             ("skill copies", skills_check), ("brain search", search_check))
    for step, work in steps:
        try:
            status["done"][step] = work()
        except Problem as exc:
            status["problems"][step] = str(exc)
        except Exception as exc:  # noqa: BLE001 - one broken step must not stop the others
            status["problems"][step] = f"{type(exc).__name__}: {exc}"[:300]
    status["tools"] = tools_review(now)
    for key, work in (("brain_check", lambda: brain_check(roles, now)), ("pins", lambda: pins_review(now))):
        try:
            status[key] = work()
        except Exception as exc:  # noqa: BLE001 - news for HQ, never a reason to alert anyone
            status[key] = {"error": f"{type(exc).__name__}: {exc}"[:200]}
    if "hq" not in roles and (why := waiting_stale(now)):
        status["problems"]["waiting chats"] = why
    alert = ""
    try:
        statuses = fetch_statuses(brain, fresh=True)
        if "hq" in roles:
            status["places"] = places = hq_places()
        else:
            places = next((s["places"] for s in statuses.values() if s.get("places")), {})
            status["chats"] = my_chats(places, status["environmentId"])
        if "hq-backup" in roles:
            alert = hq_silent(statuses, now)
        publish(brain, name, status)
    except Problem as exc:
        status["problems"]["status"] = str(exc)
    save("last.json", status)
    return {"problems": status["problems"], "done": status["done"], "alert": alert}


def main(argv: list[str]) -> int:
    action = argv[0] if len(argv) == (2 if argv[:1] == ["accept"] else 1) else ""
    if action == "status":
        print(json.dumps(load("last.json", {"problems": {"keeper": "has not run yet"}}), indent=1))
        return 0
    if action not in ("run", "rollback", "accept"):
        print(__doc__)
        return 2
    lock = data_dir() / "lock"
    try:
        if time.time() - lock.stat().st_mtime > 3600:
            lock.rmdir()  # left behind by a crash
    except OSError:
        pass
    try:
        lock.mkdir()
    except FileExistsError:
        if action == "accept":
            print("keeper: a run is busy, so nothing was accepted. Try again in a minute", file=sys.stderr)
            return 1
        print(json.dumps({"problems": {}, "done": {"keeper": "another run is busy"}, "alert": ""}))
        return 0
    try:
        print(json.dumps(run()) if action == "run" else accept(argv[1]) if action == "accept" else rollback(REPO))
        return 0
    except Problem as exc:
        print(f"keeper: {exc}", file=sys.stderr)
        return 1
    finally:
        lock.rmdir()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
