"""Usage ledger: one row per job sent to a lane, plus measured caps.

Plans do not publish exact caps, so the router works from:
  1. a measured cap (`calibrate` records how many jobs fit in a window when a
     plan said "limit reached"), else
  2. the official low estimate from config/lanes.toml, else
  3. no cap known: the lane counts as open, and `status` says "cap unknown".

Plans also show their own meter (Gemini: gemini.google.com/usage, Claude Code:
/usage, Codex: /status). `report` stores that percent. A report counts until its
window ends, and the router uses whichever is higher: the report or the ledger.

The ledger is per machine (data dir). Each machine tracks its own jobs. A plan
shared across machines is undercounted until the server hosts one ledger;
see docs/design.md.
"""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from . import config


@dataclass
class LaneUsage:
    lane: str
    used: float
    cap: float | None
    cap_source: str
    window_hours: float

    reported: float | None = None

    @property
    def share(self) -> float | None:
        counted = self.used / self.cap if self.cap else None
        values = [v for v in (counted, self.reported) if v is not None]
        return max(values) if values else None


class Ledger:
    def __init__(self, db_path: Path | None = None, now=time.time):
        self.db = sqlite3.connect(db_path or (config.data_dir() / "usage.db"))
        self.now = now
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs(ts REAL, lane TEXT, units REAL, ok INTEGER, note TEXT);
            CREATE TABLE IF NOT EXISTS caps(lane TEXT PRIMARY KEY, cap REAL, ts REAL, note TEXT);
            CREATE TABLE IF NOT EXISTS reports(lane TEXT, ts REAL, share REAL, expires REAL);
            """
        )

    def close(self):
        self.db.close()

    def log(self, lane: str, units: float = 1.0, ok: bool = True, note: str = "") -> None:
        self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?)", (self.now(), lane, units, int(ok), note))
        self.db.commit()

    def used(self, lane: str, window_hours: float) -> float:
        if not window_hours:
            return 0.0
        since = self.now() - window_hours * 3600
        row = self.db.execute(
            "SELECT COALESCE(SUM(units),0) FROM jobs WHERE lane=? AND ts>=?", (lane, since)
        ).fetchone()
        return float(row[0])

    def calibrate(self, lane: str, window_hours: float, note: str = "limit reached") -> float:
        """Call when a plan says its limit is reached. Stores jobs-in-window as the cap."""
        cap = self.used(lane, window_hours)
        if cap <= 0:
            raise ValueError(f"no jobs logged for {lane} in the last {window_hours} h; nothing to measure")
        self.db.execute("INSERT OR REPLACE INTO caps VALUES(?,?,?,?)", (lane, cap, self.now(), note))
        self.db.commit()
        return cap

    def report(self, lane: str, percent: float, hours_left: float) -> None:
        """Store the plan's own meter, e.g. 50 (%) with 40 hours until it resets."""
        if not 0 <= percent <= 100:
            raise ValueError("percent must be 0-100")
        now = self.now()
        self.db.execute("INSERT INTO reports VALUES(?,?,?,?)", (lane, now, percent / 100, now + hours_left * 3600))
        self.db.commit()

    def reported_share(self, lane: str) -> float | None:
        row = self.db.execute(
            "SELECT share FROM reports WHERE lane=? AND expires>? ORDER BY ts DESC LIMIT 1", (lane, self.now())
        ).fetchone()
        return float(row[0]) if row else None

    def measured_cap(self, lane: str) -> float | None:
        row = self.db.execute("SELECT cap FROM caps WHERE lane=?", (lane,)).fetchone()
        return float(row[0]) if row else None

    def status(self, lane: str, spec: dict) -> LaneUsage:
        window = float(spec.get("window_hours", 0) or 0)
        measured = self.measured_cap(lane)
        if measured:
            cap, source = measured, "measured"
        elif spec.get("cap_low"):
            cap, source = float(spec["cap_low"]), spec.get("cap_source", "official-estimate")
        else:
            cap, source = None, spec.get("cap_source", "none-published")
        return LaneUsage(lane, self.used(lane, window), cap, source, window, self.reported_share(lane))
