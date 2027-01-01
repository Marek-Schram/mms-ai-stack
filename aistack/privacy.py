"""Decide where text may go: local only, cloud OK, or nowhere.

Rules come from config/privacy.toml. Three results:
  "blocked"     text holds a secret pattern; send it nowhere
  "local-only"  text comes from a private folder or a note marked private
  "cloud-ok"    neither of the above
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import config

BLOCKED = "blocked"
LOCAL_ONLY = "local-only"
CLOUD_OK = "cloud-ok"
_ORDER = {CLOUD_OK: 0, LOCAL_ONLY: 1, BLOCKED: 2}


def luhn(text: str) -> bool:
    """The checksum every real card number passes. Order and case numbers mostly fail it."""
    digits = [int(c) for c in text if c.isdigit()][::-1]
    return sum(digits[::2] + [sum(divmod(2 * d, 10)) for d in digits[1::2]]) % 10 == 0


@dataclass
class Verdict:
    level: str
    reasons: list[str] = field(default_factory=list)

    def merge(self, other: "Verdict") -> "Verdict":
        level = self.level if _ORDER[self.level] >= _ORDER[other.level] else other.level
        return Verdict(level, self.reasons + other.reasons)


class Rules:
    def __init__(self, data: dict | None = None):
        data = data if data is not None else config.load_privacy()
        self.private_folders = [f.strip("/").lower() for f in data.get("private_folders", [])]
        self.frontmatter_key = data.get("frontmatter_key", "private")
        self.patterns = {name: re.compile(rx) for name, rx in data.get("block_patterns", {}).items()}

    def check_text(self, text: str) -> Verdict:
        hits = [name for name, rx in self.patterns.items()
                if any(name != "card_number" or luhn(m.group()) for m in rx.finditer(text))]
        if hits:
            return Verdict(BLOCKED, [f"secret pattern: {h}" for h in hits])
        return Verdict(CLOUD_OK)

    def check_path(self, rel_path: str | Path, frontmatter: dict | None = None) -> Verdict:
        parts = [p.lower() for p in PurePosixPath(str(rel_path).replace("\\", "/")).parts]
        if parts and parts[0] in self.private_folders:
            return Verdict(LOCAL_ONLY, [f"private folder: {parts[0]}/"])
        if frontmatter and str(frontmatter.get(self.frontmatter_key, "")).lower() in {"true", "yes", "1"}:
            return Verdict(LOCAL_ONLY, [f"front matter {self.frontmatter_key}: true"])
        return Verdict(CLOUD_OK)

    def check(self, text: str, sources: list[tuple[str, dict | None]] | None = None) -> Verdict:
        verdict = self.check_text(text)
        for rel_path, fm in sources or []:
            verdict = verdict.merge(self.check_path(rel_path, fm))
        return verdict
