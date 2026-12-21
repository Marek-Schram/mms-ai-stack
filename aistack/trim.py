"""Cut wasted tokens from a prompt without changing its meaning.

Steps, all deterministic:
  1. Drop provenance tags like "[src: chatgpt | stated]" (useful in the brain,
     noise in a prompt).
  2. Collapse runs of spaces and blank lines.
  3. Drop exact duplicate lines (keep the first; headings and blanks are kept).
Token counts are estimated at 4 characters per token. `aistack trim --stats`
prints the measured saving on real input.
"""

from __future__ import annotations

import re

_SRC_TAG = re.compile(r"\s*\[src:[^\]]*\]")
_SPACES = re.compile(r"[ \t]+")
_BLANKS = re.compile(r"\n{3,}")


def estimate_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def trim(text: str) -> str:
    text = _SRC_TAG.sub("", text)
    seen: set[str] = set()
    out = []
    for line in text.splitlines():
        line = _SPACES.sub(" ", line).rstrip()
        key = line.strip()
        if key and not key.startswith("#") and len(key) > 3:
            if key in seen:
                continue
            seen.add(key)
        out.append(line)
    return _BLANKS.sub("\n\n", "\n".join(out)).strip() + "\n"


def stats(before: str, after: str) -> dict:
    b, a = estimate_tokens(before), estimate_tokens(after)
    return {"tokens_before": b, "tokens_after": a, "saved_pct": round(100 * (b - a) / b, 1) if b else 0.0}
