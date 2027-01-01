"""Notice when a third-party skill or plugin changed: keep a hash of each one from the first time it was seen.

The keeper calls this on every run. It tells after the fact: nothing is blocked, checked for
safety or put back. The hashes stay in the keeper's private data folder. A folder is read again
only if a file's name, size or time changed. Python caches, .git and lock files do not count.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .setup import MARKER, PLAIN, PREFIX, TARGETS, skill_names
from .toolbox import _read

SKIP = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache", ".DS_Store",
        ".in_use", ".orphaned_at"}  # the last two are Claude Code's own marks
DEPTH = 4


def _skills(base: Path, depth: int = DEPTH) -> list[Path]:
    """Every folder with a SKILL.md, without hidden folders (trash, staging) and skills inside skills."""
    out = []
    for p in sorted(base.iterdir()) if base.is_dir() else []:
        if p.name.startswith(".") or not p.is_dir():
            continue
        if (p / "SKILL.md").is_file():
            out.append(p)
        elif depth > 1:
            out += _skills(p, depth - 1)
    return out


def _plugins(base: Path) -> dict[str, set[Path]]:
    """name -> folders: installed ones, and the newest copy of each one synced from the claude.ai account."""
    out: dict[str, set[Path]] = {}
    installs = _read(base / "installed_plugins.json").get("plugins", {})
    for name, entries in installs.items() if isinstance(installs, dict) else []:
        for e in entries if isinstance(entries, list) else []:
            if isinstance(e, dict) and e.get("installPath"):
                out.setdefault(name, set()).add(Path(str(e["installPath"])))
    best: dict[tuple[str, Path], tuple[int, Path]] = {}
    for manifest in base.glob("synced/*/*/.claude-plugin/plugin.json"):
        folder, name = manifest.parent.parent, _read(manifest).get("name")
        gen = folder.name.partition("~g")[2]  # `name~g3` is generation 3
        rank = int(gen) if gen.isdigit() else 0
        key = (str(name or folder.name), folder.parent)
        if key not in best or rank > best[key][0]:
            best[key] = (rank, folder)
    for (name, _bucket), (_, folder) in best.items():
        out.setdefault(f"{name}@synced", set()).add(folder)
    return out


def find(home: Path) -> dict[str, list[Path]]:
    """Name -> folders of everything that is not ours. Names never hold an account id."""
    ours = {n if n in PLAIN else PREFIX + n for n in skill_names()}
    out: dict[str, set[Path]] = {}
    for target, where in TARGETS.items():
        base = home / where.relative_to("~")
        for folder in _skills(base):
            if folder.parent == base and folder.name in ours and (folder / MARKER).is_file():
                continue  # the skill copies check looks at these
            rel = folder.relative_to(base).parts
            if rel[0] == "synced":  # synced/<account id>/<skill>
                rel = (rel[0], rel[-1])
            out.setdefault(f"skill:{target}/{'/'.join(rel)}", set()).add(folder)
    for name, folders in _plugins(home / ".claude" / "plugins").items():
        out[f"plugin:{name}"] = {f for f in folders if f.is_dir()}
    return {name: sorted(folders) for name, folders in sorted(out.items()) if folders}


def _files(folder: Path):
    """(path inside the folder, full path) of every file, in a fixed order. Links to folders count as files."""
    def fail(exc: OSError):
        raise exc

    for top, dirs, names in os.walk(folder, onerror=fail):
        links = [d for d in dirs if os.path.islink(os.path.join(top, d))]
        dirs[:] = sorted(d for d in dirs if d not in SKIP and d not in links)
        for name in sorted(names + links):
            if name not in SKIP and not name.endswith(".pyc"):
                full = Path(top) / name
                yield full.relative_to(folder).as_posix(), full


def _look(folders: list[Path]) -> tuple[str, list[tuple[str, Path]]]:
    """A cheap mark from names, sizes and times, and the files it covers."""
    h, files = hashlib.sha256(), []
    for i, folder in enumerate(folders):
        for rel, full in _files(folder):
            s = full.lstat() if full.is_symlink() and not full.is_file() else full.stat()
            h.update(f"{i}/{rel}\0{s.st_size}\0{s.st_mtime_ns}\0{s.st_ctime_ns}\0".encode("utf-8", "surrogateescape"))
            files.append((f"{i}/{rel}", full))
    return h.hexdigest(), files


def _hash(files: list[tuple[str, Path]]) -> str:
    h = hashlib.sha256()
    for rel, full in files:
        body = full.read_bytes() if full.is_file() else os.fsencode(os.readlink(full))
        h.update(rel.encode("utf-8", "surrogateescape") + b"\0" + hashlib.sha256(body).digest())
    return h.hexdigest()[:16]


def load(path: Path) -> dict:
    """The saved pins. A broken file raises: starting over would accept every change unseen."""
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def save(path: Path, pins: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(pins, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


def review(path: Path, home: Path, now: float) -> dict:
    """Pin what is new. Returns {"watched", "unread", "changed": [{"name", "old", "new", "since"}]}."""
    pins, changed, unread = load(path), [], []
    there = find(home)
    for name, folders in there.items():
        pin = pins.get(name, {})
        try:
            mark, files = _look(folders)
            seen = pin["seen"] if pin.get("mark") == mark else _hash(files)
        except OSError:  # being replaced right now, or not readable: look again next time
            unread.append(name)
            continue
        pin = {"accepted": seen, "since": now} | pin
        if seen != pin.get("seen", seen):
            pin["since"] = now
        pins[name] = pin = pin | {"seen": seen, "mark": mark}
        if seen != pin["accepted"]:
            changed.append({"name": name, "old": pin["accepted"][:8], "new": seen[:8], "since": pin["since"]})
    save(path, pins)
    return {"watched": len(there), "unread": unread, "changed": changed}


def accept(path: Path, name: str) -> list[str]:
    """Take the reported version of one item, or of "all", as the known one. Returns the names."""
    pins = load(path)
    done = [n for n, p in pins.items() if name in (n, "all") and p["seen"] != p["accepted"]]
    for n in done:
        pins[n]["accepted"] = pins[n]["seen"]
    if done:
        save(path, pins)
    return done
