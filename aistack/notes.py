"""Write one line to the second brain: a fact in the inbox or a decision in the log.

Nothing is ever deleted or overwritten. Each write holds a lock, goes through a
temp file and os.replace, and starts again if another program changed the file.
Never commits: the brain's own sync.sh does that.
"""

from __future__ import annotations

import os
import re
import shutil
import time
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Callable

from . import config
from .privacy import Rules

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

INBOX = "inbox/inbox.md"
DECISIONS = "decisions/log.md"
KINDS = ("fact", "decision")
LOCK_SECONDS = 10.0
STALE_SECONDS = 120.0

FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
NOTE_TAG = re.compile(r"\s*\[src:[^\]]*\]\s*$")
REPLACED = re.compile(r"\s*\(replaced \d{4}-\d{2}-\d{2}\)")
DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}(?:-\d{2})?):\s*")
_DATED_LINE = re.compile(r"^[-*]\s+\d{4}-\d{2}(-\d{2})?\b")
_LOG_HEADER = ('# Decision log\nNewest first. One line each: date, decision, reason. Never delete. '
               'Mark replaced decisions with "(replaced YYYY-MM-DD)".\n\n')


def fact_of(line: str) -> str:
    """The words of a note line: no bullet, no tag (with or without a date), lower case."""
    return NOTE_TAG.sub("", REPLACED.sub("", line).lstrip("- ").strip()).lower()


def _older(path: Path, seconds: float) -> bool:
    try:
        return time.time() - path.stat().st_mtime > seconds
    except OSError:
        return False


def _unlink(path: Path) -> None:
    """Delete our own temp or lock file. Windows refuses while a virus scanner has it open, so try for a second."""
    for wait in (0.02, 0.05, 0.1, 0.3, 0.5):
        try:
            return path.unlink(missing_ok=True)
        except PermissionError:
            time.sleep(wait)
    path.unlink(missing_ok=True)


@contextmanager
def _lock(root: Path):
    """One writer at a time on this computer. flock on the brain folder itself, so no
    lock file lands in the brain. Without fcntl: a lock file in the data dir."""
    deadline = time.monotonic() + LOCK_SECONDS
    lock_file = None if fcntl else config.data_dir() / "brain-write.lock"
    fd = os.open(root, os.O_RDONLY) if fcntl else None
    try:
        while True:
            try:
                if fcntl:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                else:
                    fd = os.open(lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except (BlockingIOError, FileExistsError, PermissionError):
                if lock_file and _older(lock_file, STALE_SECONDS):
                    _unlink(lock_file)  # a writer crashed. A write takes well under a second
                    continue
                if time.monotonic() > deadline:
                    hint = f"; if no other agent is writing, delete {lock_file}" if lock_file else ""
                    raise TimeoutError(f"another writer holds the brain lock{hint}") from None
                time.sleep(0.01)
        yield
    finally:
        if fd is not None:
            os.close(fd)  # also frees the flock
            if lock_file:
                _unlink(lock_file)


def _edit(root: Path, target: Path, change: Callable[[str], tuple[str | None, str]]) -> tuple[bool, str]:
    """Run change(old text) -> (new text or None, reason) and swap the file in one step."""
    tmp = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with _lock(root):
            for attempt in range(8):
                before = target.read_bytes() if target.exists() else None
                # surrogateescape keeps odd bytes as they are
                new, why = change((before or b"").decode("utf-8", "surrogateescape"))
                if new is None:
                    return False, why
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    with open(tmp, "wb") as fh:
                        fh.write(new.encode("utf-8", "surrogateescape"))
                        fh.flush()
                        os.fsync(fh.fileno())
                    if before is not None:
                        shutil.copymode(target, tmp)
                    # An editor or git pull does not take our lock: look again before the swap.
                    if (target.read_bytes() if target.exists() else None) == before:
                        try:
                            os.replace(tmp, target)
                            return True, why
                        except PermissionError:  # Windows: another program has the note open for a moment
                            if attempt == 7:
                                raise
                            time.sleep(0.02 * 2 ** attempt)
                finally:
                    _unlink(tmp)
        return False, "the file keeps changing; not written, try again"
    except OSError as exc:
        return False, f"not written: {exc}"


def _refusal(line: str, src: str, rules: Rules) -> str | None:
    if not line or len(line) > 400:
        return "note must be 1-400 characters on one line"
    if rules.check_text(line).level == "blocked":
        return "note looks like a secret; not written"
    if not re.fullmatch(r"[a-z0-9-]{2,30}", src):
        return "src must be a short tool name like hermes or claude-code"
    return None


def _tag(src: str, stated: bool, today: date) -> str:
    return f"[src: {src} {today.isoformat()} | {'stated' if stated else 'inferred'}]"


def add_note(root: Path, text: str, src: str, stated: bool, rel_path: str = INBOX,
             rules: Rules | None = None, today: date | None = None) -> tuple[bool, str]:
    """Append `- <text> [src: <tool> YYYY-MM-DD | stated|inferred]` to a brain file.
    Returns (written, reason). Refuses secrets, paths outside the brain, and lines
    the file already holds (same text, any tag)."""
    line = " ".join(text.split())
    bad = _refusal(line, src, rules or Rules())
    if bad:
        return False, bad
    root = Path(root).resolve()
    target = (root / rel_path).resolve()
    if root not in target.parents or target.suffix != ".md":
        return False, "path must be a .md file inside the brain"

    def change(old: str):
        if any(fact_of(o) == line.lower() for o in old.splitlines()):
            return None, "already in the file"
        nl = "\r\n" if "\r\n" in old else "\n"
        gap = nl if old and not old.endswith("\n") else ""
        return (f"{old}{gap}- {line} {_tag(src, stated, today or date.today())}{nl}",
                f"added to {target.relative_to(root).as_posix()}")
    return _edit(root, target, change)


def add_decision(root: Path, text: str, src: str, stated: bool, replaces: str | None = None,
                 rules: Rules | None = None, today: date | None = None) -> tuple[bool, str]:
    """Put a dated decision on top of decisions/log.md (newest first). `replaces` is text
    that must be in exactly one line not yet replaced; that line gets "(replaced <date>)"."""
    day = (today or date.today()).isoformat()
    line = " ".join(text.split()).removeprefix(f"{day}:").strip()
    bad = _refusal(line, src, rules or Rules())
    if bad:
        return False, bad
    wanted = " ".join((replaces or "").split()).lower()
    root = Path(root).resolve()

    def change(old: str):
        old = old or _LOG_HEADER
        nl = "\r\n" if "\r\n" in old else "\n"
        lines = old.splitlines(keepends=True)
        front = FRONT_MATTER.match(old)
        start = len(old[:front.end()].splitlines()) if front else 0
        live = [i for i in range(start, len(lines))
                if re.match(r"[-*]\s", lines[i]) and not REPLACED.search(lines[i])]
        if any(DATE_PREFIX.sub("", fact_of(lines[i])) == line.lower() for i in live):
            return None, "already in the file"
        why = f"added to {DECISIONS}"
        if wanted:
            hits = [i for i in live if wanted in " ".join(lines[i].split()).lower()]
            if len(hits) != 1:
                return None, (f"`replaces` matches {len(hits)} decisions that are not yet replaced; "
                              "it must match exactly 1. Nothing was written")
            words = lines[hits[0]].rstrip("\r\n")
            lines[hits[0]] = f"{words.rstrip()} (replaced {day}){lines[hits[0]][len(words):]}"
            why += ", 1 old decision marked replaced"
        at = next((i for i in range(start, len(lines)) if _DATED_LINE.match(lines[i])), len(lines))
        if at == len(lines) and lines and not lines[-1].endswith("\n"):
            lines[-1] += nl
        lines.insert(at, f"- {day}: {line} {_tag(src, stated, today or date.today())}{nl}")
        return "".join(lines), why
    return _edit(root, root / DECISIONS, change)


def save(root: Path, text: str, src: str, stated: bool, kind: str = "fact",
         replaces: str | None = None, rel_path: str | None = None) -> tuple[bool, str]:
    """What `aistack note` and the brain_note tool call."""
    if kind not in KINDS:
        return False, f"kind must be one of: {', '.join(KINDS)}"
    if kind == "decision":
        if rel_path:
            return False, f"a decision always goes to {DECISIONS}; leave out the file"
        return add_decision(root, text, src, stated, replaces)
    if replaces:
        return False, "replaces only works with kind decision"
    return add_note(root, text, src, stated, rel_path or INBOX)
