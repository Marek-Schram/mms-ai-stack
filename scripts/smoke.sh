#!/usr/bin/env bash
# One-command check on a REAL machine. Writes smoke-report.txt (git-ignored).
# Safe: it only reads your brain, and each lane gets one short question.
set -uo pipefail
cd "$(dirname "$0")/.."
BRAIN="${AISTACK_BRAIN:-$HOME/second-brain}"
OUT=smoke-report.txt
A="python3 -m aistack"
{
  echo "# smoke report $(date -u +%FT%TZ) on $(hostname -s)"
  echo "## doctor"; $A doctor -v
  echo "## tests (real brain: $BRAIN)"; AISTACK_REAL_BRAIN="$BRAIN" python3 -m unittest discover -s tests -t . 2>&1 | tail -4
  echo "## search"; $A search "Repel beta" -n 3
  echo "## privacy (inbox must be local-only)"; $A privacy --brain-path inbox/inbox.md --text "test"
  echo "## proxy logins"; $A proxy check
  echo "## route"; $A route "fix this bug in my repo" --check-up; $A route "summarize my journal" --source journal/x.md --check-up
  echo "## live lanes (one tiny job each, logged to usage)"
  for lane in claude-code codex gemini-agy local-qwen; do
    echo "### $lane"
    timeout 180 $A run "Reply with exactly: ok" --type quick --yes --lane "$lane" 2>&1 | tail -3 || echo "(failed or timed out)"
  done
  echo "## usage"; $A usage
} > "$OUT" 2>&1
echo "wrote $OUT"
