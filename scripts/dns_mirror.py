#!/usr/bin/env python3
"""Copy what Pi-hole blocks to the second DNS resolver on this computer, so both block the same.

  dns_mirror.py    fetch the rules and replace ~/hq/dns/pihole-rules.txt when they changed

Reads ~/hq/servers.json: {"home server": {"ip": "...", "report": ["ssh", ...]}} (see server/report.py).
AdGuard Home reads the file again within an hour. When the server is away, the last copy stays.
"""
from __future__ import annotations

import gzip
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hq_watch


def new_rules(packed: bytes, old: str) -> str:
    """The fetched rules. Refuses a broken or much smaller copy, which would open blocked sites."""
    text = gzip.decompress(packed).decode()
    lines = text.count("\n")
    if lines < 1000 or lines * 2 < old.count("\n"):
        raise ValueError(f"only {lines} rules came, so the old copy stays")
    return text


def main() -> None:
    base = hq_watch.hq_dir()
    for entry in hq_watch.load(base / "servers.json", {}).values():
        if not isinstance(entry, dict) or not entry.get("report"):
            continue
        r = subprocess.run([*entry["report"], "rules"], capture_output=True, timeout=120)
        if r.returncode:
            raise SystemExit(f"the server did not answer: {r.stderr.decode()[-200:]}")
        path = base / "dns" / "pihole-rules.txt"
        old = path.read_text() if path.exists() else ""
        text = new_rules(r.stdout, old)
        if text != old:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(text)
            tmp.replace(path)
        print(f"{text.count(chr(10))} rules, {'changed' if text != old else 'no change'}")


if __name__ == "__main__":
    main()
