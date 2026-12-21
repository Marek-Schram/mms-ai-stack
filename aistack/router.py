"""Pick a lane for a job.

Order of rules (each one is tested in tests/test_router.py):
  1. Blocked text (a secret) goes nowhere.
  2. Private jobs go only to local lanes. If none is up, the job waits.
  3. Lanes that are off, banned by terms, or over the hard limit are skipped.
  4. Lanes that list the job type come first. Among those, lanes under the soft
     limit win, then the better strength match, then lower `rank`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .privacy import BLOCKED, LOCAL_ONLY, Verdict
from .usage import Ledger


@dataclass
class Decision:
    lane: str | None
    job_type: str
    reason: str
    skipped: dict[str, str] = field(default_factory=dict)
    waiting: bool = False


def guess_job_type(text: str, keywords: dict[str, list[str]]) -> str:
    low = text.lower()
    for job_type, words in keywords.items():
        if any(w in low for w in words):
            return job_type
    return "code"


def choose(job_text: str, lanes_cfg: dict, ledger: Ledger, verdict: Verdict,
           job_type: str | None = None, up: dict[str, bool] | None = None,
           only: str | None = None) -> Decision:
    """`up` maps lane -> reachable. Missing lanes count as up (doctor checks for real).
    `only` forces one lane; every safety rule still applies to it."""
    router_cfg = lanes_cfg.get("router", {})
    soft = float(router_cfg.get("soft_limit", 0.85))
    hard = float(router_cfg.get("hard_limit", 0.95))
    jt = job_type or guess_job_type(job_text, router_cfg.get("keywords", {}))
    if verdict.level == LOCAL_ONLY:
        jt = "private"

    if verdict.level == BLOCKED:
        return Decision(None, jt, "blocked: " + "; ".join(verdict.reasons))

    up = up or {}
    skipped: dict[str, str] = {}
    candidates = []
    for name, spec in lanes_cfg.get("lanes", {}).items():
        if only and name != only:
            continue
        if not spec.get("enabled", True):
            skipped[name] = "off in lanes.toml"
            continue
        if spec.get("terms") != "allowed":
            skipped[name] = "route not allowed by provider terms"
            continue
        if verdict.level == LOCAL_ONLY and spec.get("privacy") != "local":
            skipped[name] = "private job, cloud lane"
            continue
        if not up.get(name, True):
            skipped[name] = "not reachable"
            continue
        st = ledger.status(name, spec)
        share = st.share
        if share is not None and share >= hard:
            skipped[name] = f"at {share:.0%} of cap ({st.cap_source})"
            continue
        strengths = spec.get("strengths", [])
        fit = strengths.index(jt) if jt in strengths else 99
        over_soft = 1 if (share is not None and share >= soft) else 0
        listed = 0 if fit < 99 else 1
        candidates.append((listed, over_soft, fit, spec.get("rank", 50), name, share, st.cap_source))

    if not candidates:
        if verdict.level == LOCAL_ONLY:
            return Decision(None, jt, "private job and no local lane is up: waiting", skipped, waiting=True)
        return Decision(None, jt, "no lane available", skipped)

    candidates.sort()
    _listed, _over_soft, fit, _rank, name, share, source = candidates[0]
    use = "cap unknown" if share is None else f"{share:.0%} of cap ({source})"
    why = f"best fit for '{jt}'" if fit < 99 else f"no lane lists '{jt}', took lowest rank"
    return Decision(name, jt, f"{why}; {use}", skipped)
