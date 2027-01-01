#!/usr/bin/env python3
"""Home server: the only two things another computer may read over its restricted SSH key.

  health   the last network check (JSON)
  rules    everything Pi-hole blocks, as one gzipped filter file for a second resolver

sshd runs this as the key's forced command, so the key can do nothing else. It reads, never writes.
"""
from __future__ import annotations

import gzip
import os
import sqlite3
import sys
from pathlib import Path

STATUS = Path("/var/lib/net-health/status.json")
GRAVITY = "/etc/pihole/gravity.db"
# Pi-hole blocks these by itself, so browsers and Apple devices do not go around it.
BUILT_IN = ("||use-application-dns.net^", "||mask.icloud.com^", "||mask-h2.icloud.com^", "||_dns.resolver.arpa^")
OWN = {0: "@@|{}^", 1: "|{}^", 2: "@@/{}/", 3: "/{}/"}  # exact allow, exact deny, regex allow, regex deny


def rules(db: sqlite3.Connection):
    """Pi-hole's lists and own entries in AdGuard's words. A plain name blocks only that name in both."""
    yield from BUILT_IN
    for kind, name in db.execute("SELECT type, domain FROM domainlist WHERE enabled = 1 ORDER BY type, domain"):
        yield OWN[kind].format(name)
    for (name,) in db.execute("SELECT DISTINCT domain FROM antigravity"):
        yield f"@@{name}" if name.startswith("|") else f"@@|{name}^"
    for (name,) in db.execute("SELECT DISTINCT domain FROM gravity"):
        yield name


def main(word: str) -> None:
    if word == "health":
        sys.stdout.write(STATUS.read_text())
    elif word == "rules":
        db = sqlite3.connect(f"file:{GRAVITY}?mode=ro", uri=True)
        with gzip.open(sys.stdout.buffer, "wt", compresslevel=5) as out:
            out.writelines(line + "\n" for line in rules(db))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(os.environ.get("SSH_ORIGINAL_COMMAND", ""))
