#!/usr/bin/env bash
# Install the `aistack` command for this user (no root, no dependencies).
# 1. Find Python 3.11 or newer. 2. Try `pip install --user`.
# 3. If pip refuses (Ubuntu/WSL and Homebrew Python are "externally managed"),
#    use a venv at ~/.venvs/aistack and link the command into ~/.local/bin.
# It never uses --break-system-packages and never installs Python for you.
set -euo pipefail
cd "$(dirname "$0")/.."
VENV="${AISTACK_VENV:-$HOME/.venvs/aistack}"
BIN="${AISTACK_BIN:-$HOME/.local/bin}"
FIX_PY="Mac: brew install python@3.12. Ubuntu/WSL: sudo apt install python3 python3-venv. Then run this again."

new_enough() { "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; }

if [ -n "${AISTACK_PYTHON:-}" ]; then cands=("$AISTACK_PYTHON"); else cands=(python3.13 python3.12 python3.11 python3); fi
PY=""
for c in "${cands[@]}"; do
  if command -v "$c" >/dev/null 2>&1 && new_enough "$c"; then PY="$(command -v "$c")"; break; fi
done
if [ -z "$PY" ]; then
  found="$("${cands[${#cands[@]}-1]}" --version 2>&1 || echo "no python3")"
  echo "aistack needs Python 3.11 or newer. Found: $found." >&2
  echo "$FIX_PY" >&2
  exit 1
fi

err="$(mktemp)"
trap 'rm -f -- "$err"' EXIT
if "$PY" -m pip install --user -e . >/dev/null 2>"$err"; then
  RUN=("$PY" -m aistack)
  command -v aistack >/dev/null || echo "add ~/.local/bin to PATH (Mac: ~/Library/Python/3.*/bin)"
else
  if grep -q externally-managed "$err"; then why="this Python is managed by the system"; else why="pip --user failed"; fi
  echo "pip --user did not work ($why). Installing into a venv at $VENV instead."
  if ! "$PY" -m venv "$VENV" 2>"$err"; then
    echo "Could not make a venv. Ubuntu/WSL: sudo apt install python3-venv. Then run this again." >&2
    exit 1
  fi
  "$VENV/bin/python" -m pip install -e . >/dev/null
  mkdir -p "$BIN"
  ln -sf "$VENV/bin/aistack" "$BIN/aistack"
  RUN=("$VENV/bin/python" -m aistack)
  case ":$PATH:" in *":$BIN:"*) ;; *) echo "add $BIN to PATH, then open a new terminal" ;; esac
fi
"${RUN[@]}" doctor --offline || true
