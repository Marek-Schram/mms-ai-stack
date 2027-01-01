"""Health check and live list of the second brain. Read-only: it proposes, it changes nothing.

`aistack brain check` and `aistack brain list` use this. The output may be read by
a cloud model, so it names files and lines and never prints note text. A secret or
a line from a private note shows only its place.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote

from .brain import SKIP_DIRS, Note, iter_notes, parse_note
from .notes import DATE_PREFIX, NOTE_TAG, REPLACED, fact_of
from .privacy import BLOCKED, CLOUD_OK, LOCAL_ONLY, Rules

INBOX_DAYS, NOW_DAYS, TEXT_CAP = 14, 60, 10
KINDS = {
    "secrets": "Lines that look like secrets (text not shown)",
    "broken-links": "Links and paths that point to no file",
    "private-links": "Private notes linked from cloud-ok notes",
    "old-inbox": f"Inbox lines older than {INBOX_DAYS} days",
    "stale-now": f'Lines that say "now" or similar with a date over {NOW_DAYS} days old',
    "duplicates": "The same fact in more than one file",
    "orphans": "Notes that no other note mentions",
}

_LINK = re.compile(r"\[[^\]]*\]\(\s*(?:<([^>]*)>|([^)\s]+))[^)]*\)")
_WIKI = re.compile(r"\[\[([^\]|#]+)")
_PATH = re.compile(r"(?<![\w./~<>*:{}$-])[\w.][\w./<>*{}-]*\.md\b")
_NOW = re.compile(r"\b(right now|now|today|tonight|tomorrow|currently|this (?:week|month|weekend))\b", re.I)
_ISO = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
_UPDATED = re.compile(r"^Updated:\s*(20\d{2}-\d{2}-\d{2})", re.M)
_TEXT_FILES = {".md", ".txt", ".json", ".csv", ".sh", ".py", ".toml", ".yaml", ".yml", ".env"}
# Entry points for people and tools, and pages other notes need not mention.
_ENTRY_DIRS = {"inbox", "journal", "pointers", "prompts"}


@dataclass
class Finding:
    file: str
    line: int
    note: str = ""


def _load(root: Path, rules: Rules) -> dict[str, tuple[Note, list[str], str]]:
    """path -> (note, all lines of the file, privacy level)."""
    out = {}
    for rel, full in iter_notes(root):
        text = full.read_text(encoding="utf-8", errors="replace")
        note = parse_note(rel, text)
        out[rel] = (note, text.splitlines(), rules.check_path(rel, note.frontmatter).level)
    return out


def _is_import(rel: str) -> bool:
    """Raw exports kept under inbox/<folder>/. They quote other repos and repeat facts by design."""
    return rel.startswith("inbox/") and rel.count("/") > 1


def _dates(line: str) -> list[date]:
    out = []
    for m in _ISO.finditer(line):
        try:
            out.append(date(*map(int, m.groups())))
        except ValueError:
            pass
    return out


def _resolve(root: Path, rel: str, target: str, by_name: dict[str, list[str]]) -> str | None:
    """The brain path a mention means: next to the note, from the root, or a unique file name."""
    base = root.resolve()
    for start in (base / Path(rel).parent, base):
        try:
            full = (start / target).resolve()
            if full.exists() and base in full.parents:
                return full.relative_to(base).as_posix()
        except (OSError, ValueError):  # not a usable file name
            return None
    same = by_name.get(target, []) if "/" not in target else []
    return same[0] if len(same) == 1 else None


def _mentions(root: Path, rel: str, lines: list[str], by_name: dict[str, list[str]]):
    """Yield (line number, target as written, resolved path or None) for each link that should work."""
    fenced = False
    for n, line in enumerate(lines, 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
        for m in _LINK.finditer(line):
            target = unquote((m.group(1) or m.group(2) or "").split("#")[0])
            if target and not fenced and not re.match(r"[a-z][a-z0-9+.-]*:|[/~]", target, re.I):
                yield n, target, _resolve(root, rel, target, by_name)
        for m in _WIKI.finditer(line):
            target = m.group(1).strip()
            if not fenced and "<" not in target:
                yield n, target, _resolve(root, rel, target.removesuffix(".md") + ".md", by_name)
        for m in _PATH.finditer(_LINK.sub(" ", line)):
            target = m.group()
            if re.search(r"[<>*{}]|YYYY", target):  # a pattern, not a path
                continue
            hit = _resolve(root, rel, target, by_name)
            # Notes name files of other repos too. A miss counts only when the first folder is
            # in this brain, or in an _index.md, where a bare name means the file next to it.
            first = target.split("/")[0]
            ours = (first in (".", "..") or (root / first).is_dir()) if "/" in target else rel.endswith("_index.md")
            if hit or (ours and not fenced):
                yield n, target, hit


def check(root: Path, rules: Rules | None = None, today: date | None = None) -> dict[str, list[Finding]]:
    root, rules, today = Path(root), rules or Rules(), today or date.today()
    if not root.is_dir():
        raise FileNotFoundError(f"second brain not found at {root}")
    notes = _load(root, rules)
    out: dict[str, list[Finding]] = {k: [] for k in KINDS}
    by_name: dict[str, list[str]] = defaultdict(list)
    for rel in notes:
        by_name[Path(rel).name].append(rel)
    for dirpath, dirs, names in os.walk(root):  # secrets hide in scripts and exports too
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for full in (Path(dirpath) / name for name in sorted(names)):
            if full.suffix not in _TEXT_FILES and full.name != ".env":
                continue
            for n, line in enumerate(full.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                verdict = rules.check_text(line)
                if verdict.level == BLOCKED:
                    out["secrets"].append(Finding(full.relative_to(root).as_posix(), n, ", ".join(verdict.reasons)))
    mentioned: set[str] = set()
    facts: dict[str, list[tuple[str, int]]] = defaultdict(list)

    for rel, (_note, lines, level) in notes.items():
        seen_private = set()
        for n, target, hit in _mentions(root, rel, lines, by_name):
            if hit is None:
                if not _is_import(rel):
                    hide = level != CLOUD_OK or rules.check_text(target).level == BLOCKED
                    out["broken-links"].append(Finding(rel, n, "" if hide else f"no file {target}"))
            elif hit != rel:
                mentioned.add(hit)
                private = hit in notes and notes[hit][2] == LOCAL_ONLY
                # Boot files and prompts must name private notes: they tell an AI where things are.
                entry = "/" not in rel or rel.split("/")[0] in _ENTRY_DIRS
                if private and level == CLOUD_OK and not entry and hit not in seen_private:
                    seen_private.add(hit)
                    out["private-links"].append(Finding(rel, n, f"links {hit}"))
        if _is_import(rel):
            continue
        updated = _UPDATED.search("\n".join(lines)) if rel == "core/now.md" else None
        for n, line in enumerate(lines, 1):
            own = _dates(line)
            if rel.startswith("inbox/") and line.startswith(("- ", "* ")):
                lead = DATE_PREFIX.match(line[2:].strip())
                tag = NOTE_TAG.search(line)
                day = (_dates(lead.group()) if lead else []) or (_dates(tag.group()) if tag else [])
                if day and today - day[0] > timedelta(days=INBOX_DAYS):
                    out["old-inbox"].append(Finding(rel, n, f"{(today - day[0]).days} days old"))
            if rel == "core/now.md" or rel.startswith("projects/"):
                when = max(own or (_dates(updated.group()) if updated else []), default=None)
                word = _NOW.search(line)
                if word and when and not REPLACED.search(line) and today - when > timedelta(days=NOW_DAYS):
                    out["stale-now"].append(Finding(
                        rel, n, f'"{word.group().lower()}", dated {when}' if level == CLOUD_OK else ""))
            fact = fact_of(line)
            if rel.split("/")[0] in ("prompts", "pointers") or line.startswith("Updated:"):
                continue  # templates and page headers repeat by design
            if (line.startswith(("- ", "* ")) or NOTE_TAG.search(line)) and len(fact) >= 25:
                facts[fact].append((rel, n))

    for places in facts.values():
        if len({rel for rel, _ in places}) > 1:
            (rel, n), *rest = places
            out["duplicates"].append(Finding(rel, n, "also in " + ", ".join(f"{r}:{i}" for r, i in rest)))
    for rel in notes:
        entry = "/" not in rel or rel.split("/")[0] in _ENTRY_DIRS or Path(rel).name.startswith("_")
        if rel not in mentioned and not entry:
            out["orphans"].append(Finding(rel, 1))
    return out


def check_text(found: dict[str, list[Finding]]) -> str:
    total = sum(map(len, found.values()))
    lines = [f"{total} things to look at. Nothing was changed."]
    for kind, items in found.items():
        if not items:
            continue
        lines += ["", f"{KINDS[kind]}: {len(items)}"]
        lines += [f"  {f.file}:{f.line}{'  ' + f.note if f.note else ''}" for f in items[:TEXT_CAP]]
        if len(items) > TEXT_CAP:
            lines.append(f"  ... and {len(items) - TEXT_CAP} more (--json shows all)")
    return "\n".join(lines)


def _git_dates(root: Path) -> dict[str, str]:
    """path -> date of the last commit that touched it. Empty when the brain is not in git."""
    try:
        out = subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(root), "log", "-z", "--relative", "--name-only",
             "--no-show-signature", "--format=%x01%cs", "--", "."],
            capture_output=True, encoding="utf-8", errors="replace", check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return {}
    dates: dict[str, str] = {}
    day = ""
    for part in re.split(r"[\0\n]+", out):
        if part.startswith("\x01"):
            day = part[1:]
        elif part:
            dates.setdefault(part, day)
    return dates


def list_notes(root: Path, rules: Rules | None = None) -> list[dict]:
    """One row per note. A private note shows its path only, as brain search does."""
    root, rules = Path(root), rules or Rules()
    if not root.is_dir():
        raise FileNotFoundError(f"second brain not found at {root}")
    dates = _git_dates(root)
    return [{"path": rel, "title": note.title if level == CLOUD_OK else None, "privacy": level,
             "changed": dates.get(rel)} for rel, (note, _lines, level) in _load(root, rules).items()]
