"""Search the second brain with SQLite FTS5 and build context packs.

The index is a cache in the data dir (see config.data_dir). It rebuilds only
files whose size or modified time changed, so `aistack brain search` stays fast.
Notes may have YAML front matter (`---` block at the top). Simple `key: value`
lines are read; anything else in the block is ignored. Notes without front
matter work too.
"""

from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import config
from .privacy import CLOUD_OK, Rules, Verdict

SKIP_DIRS = {".git", ".obsidian", "node_modules", "__pycache__"}
# Read before any task (from the brain's own AGENTS.md read order).
CORE_FILES = ["core/me.md", "core/preferences.md", "core/now.md"]

_FM_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
_TOKEN_RE = re.compile(r"[\w][\w.-]*", re.U)


@dataclass
class Note:
    path: str  # relative, forward slashes
    title: str
    body: str
    frontmatter: dict
    folder: str


@dataclass
class Hit:
    path: str
    title: str
    snippet: str
    score: float
    privacy: str


def parse_note(rel_path: str, text: str) -> Note:
    fm: dict = {}
    body = text
    m = _FM_RE.match(text)
    if m:
        body = text[m.end():]
        for line in m.group(1).splitlines():
            if ":" in line and not line.startswith((" ", "\t", "-")):
                k, v = line.split(":", 1)
                fm[k.strip()] = v.strip().strip("'\"")
    title = fm.get("title") or ""
    if not title:
        for line in body.splitlines():
            if line.startswith("#"):
                title = line.lstrip("#").strip()
                break
    if not title:
        title = Path(rel_path).stem
    folder = rel_path.split("/", 1)[0] if "/" in rel_path else ""
    return Note(rel_path, title, body, fm, folder)


def iter_notes(root: Path):
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name.endswith(".md"):
                full = Path(dirpath) / name
                yield full.relative_to(root).as_posix(), full


class BrainIndex:
    def __init__(self, root: Path | None = None, db_path: Path | None = None, rules: Rules | None = None):
        self.root = Path(root or config.brain_path())
        self.db_path = Path(db_path or (config.data_dir() / "brain.db"))
        self.rules = rules or Rules()
        self.db = sqlite3.connect(self.db_path)
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, mtime REAL, size INTEGER,
                title TEXT, folder TEXT, privacy TEXT, body TEXT, root TEXT);
            CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(path, title, body, tokenize='porter unicode61');
            """
        )

    def close(self):
        self.db.close()

    def refresh(self) -> dict:
        """Sync the index with the folder. Returns counts for added, updated, removed, total."""
        if not self.root.is_dir():
            raise FileNotFoundError(f"second brain not found at {self.root}")
        root_key = str(self.root.resolve())
        seen = set()
        added = updated = 0
        cur = self.db.cursor()
        # A different root means a different brain: start over.
        cur.execute("DELETE FROM files WHERE root != ?", (root_key,))
        if cur.rowcount:
            cur.execute("DELETE FROM fts")
            cur.execute("DELETE FROM files")
        for rel, full in iter_notes(self.root):
            seen.add(rel)
            st = full.stat()
            row = cur.execute("SELECT mtime, size FROM files WHERE path=?", (rel,)).fetchone()
            if row and row[0] == st.st_mtime and row[1] == st.st_size:
                continue
            text = full.read_text(encoding="utf-8", errors="replace")
            note = parse_note(rel, text)
            verdict = self.rules.check_path(rel, note.frontmatter)
            cur.execute("DELETE FROM fts WHERE path=?", (rel,))
            cur.execute(
                "INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?)",
                (rel, st.st_mtime, st.st_size, note.title, note.folder, verdict.level, note.body, root_key),
            )
            cur.execute("INSERT INTO fts(path, title, body) VALUES(?,?,?)", (rel, note.title, note.body))
            if row:
                updated += 1
            else:
                added += 1
        gone = [r[0] for r in cur.execute("SELECT path FROM files").fetchall() if r[0] not in seen]
        for rel in gone:
            cur.execute("DELETE FROM files WHERE path=?", (rel,))
            cur.execute("DELETE FROM fts WHERE path=?", (rel,))
        self.db.commit()
        total = cur.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        return {"added": added, "updated": updated, "removed": len(gone), "total": total}

    @staticmethod
    def _fts_query(query: str) -> str:
        tokens = [t for t in _TOKEN_RE.findall(query) if len(t) > 1]
        if not tokens:
            return ""
        # OR keeps recall high; bm25 ranks notes with more of the words first.
        return " OR ".join('"' + t.replace('"', "") + '"' for t in tokens)

    def search(self, query: str, limit: int = 5, folder: str | None = None) -> list[Hit]:
        q = self._fts_query(query)
        if not q:
            return []
        sql = (
            "SELECT f.path, f.title, snippet(fts, 2, '[', ']', ' ... ', 12), bm25(fts, 2.0, 4.0, 1.0), f.privacy "
            "FROM fts JOIN files f ON f.path = fts.path WHERE fts MATCH ?"
        )
        args: list = [q]
        if folder:
            sql += " AND f.folder = ?"
            args.append(folder)
        sql += " ORDER BY bm25(fts, 2.0, 4.0, 1.0) LIMIT ?"
        args.append(limit)
        return [Hit(p, t, s.replace("\n", " "), -score, pv) for p, t, s, score, pv in self.db.execute(sql, args)]

    def get(self, rel_path: str) -> tuple[str, str] | None:
        row = self.db.execute("SELECT body, privacy FROM files WHERE path=?", (rel_path,)).fetchone()
        return (row[0], row[1]) if row else None

    def stats(self) -> dict:
        rows = self.db.execute("SELECT folder, privacy, COUNT(*) FROM files GROUP BY folder, privacy").fetchall()
        return {"total": sum(r[2] for r in rows), "by_folder": {f"{r[0] or '.'}|{r[1]}": r[2] for r in rows}}


@dataclass
class ContextPack:
    text: str
    files: list[str]
    privacy: Verdict
    chars: int


def build_context(index: BrainIndex, task: str, k: int = 4, budget_chars: int = 12000,
                  per_file_chars: int = 3000, include_core: bool = True,
                  cloud_only: bool = False) -> ContextPack:
    """Core files first, then the top search hits, cut to the budget.
    cloud_only=True leaves out private notes, so the pack can go to a cloud lane."""
    chosen: list[str] = []
    if include_core:
        chosen += [p for p in CORE_FILES if index.get(p)]
    for hit in index.search(task, limit=3 * k + len(chosen)):
        if cloud_only and hit.privacy != CLOUD_OK:
            continue
        if hit.path not in chosen:
            chosen.append(hit.path)
        if len(chosen) >= k + (len(CORE_FILES) if include_core else 0):
            break
    parts, used, verdict = [], 0, Verdict(CLOUD_OK)
    sources = []
    for rel in chosen:
        body, level = index.get(rel)
        chunk = body.strip()[:per_file_chars]
        block = f"### {rel}\n{chunk}\n"
        sep = 1 if parts else 0  # parts are joined with one newline
        room = budget_chars - used - sep
        if room <= 0:
            break
        block = block[:room]
        parts.append(block)
        used += len(block) + sep
        sources.append(rel)
        verdict = verdict.merge(Verdict(level, [f"{rel}: {level}"] if level != CLOUD_OK else []))
    text = "\n".join(parts)
    verdict = verdict.merge(index.rules.check_text(text))
    return ContextPack(text, sources, verdict, len(text))


NOTE_TAG = re.compile(r"\s*\[src:[^\]]*\]\s*$")
INBOX = "inbox/inbox.md"


def add_note(root: Path, text: str, src: str, stated: bool, rel_path: str = INBOX,
             rules: Rules | None = None) -> tuple[bool, str]:
    """Append one tagged line to a brain file, following the brain's own AGENTS.md:
    `- <text> [src: <tool> | stated|inferred]`. Returns (written, reason).

    Refuses secrets, multi-line text, paths outside the brain, and lines the file
    already holds (same text, any tag). Never commits: sync.sh does that.
    """
    rules = rules or Rules()
    line = " ".join(text.split())
    if not line or len(line) > 400:
        return False, "note must be 1-400 characters on one line"
    if rules.check_text(line).level == "blocked":
        return False, "note looks like a secret; not written"
    root = Path(root).resolve()
    target = (root / rel_path).resolve()
    if root not in target.parents or target.suffix != ".md":
        return False, "path must be a .md file inside the brain"
    if not re.fullmatch(r"[a-z0-9-]{2,30}", src):
        return False, "src must be a short tool name like hermes or claude-code"
    existing = target.read_text(encoding="utf-8") if target.exists() else ""
    norm = lambda s: NOTE_TAG.sub("", s.lstrip("- ").strip()).lower()  # noqa: E731
    if any(norm(old) == line.lower() for old in existing.splitlines()):
        return False, "already in the file"
    tag = f"[src: {src} | {'stated' if stated else 'inferred'}]"
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "a", encoding="utf-8") as fh:
        if existing and not existing.endswith("\n"):
            fh.write("\n")
        fh.write(f"- {line} {tag}\n")
    return True, f"added to {target.relative_to(root).as_posix()}"

