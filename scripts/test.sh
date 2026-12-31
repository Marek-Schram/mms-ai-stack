#!/usr/bin/env bash
# Run every test. Real-brain tests run too when AISTACK_REAL_BRAIN is set.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=python3
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || PY="${AISTACK_VENV:-$HOME/.venvs/aistack}/bin/python"
"$PY" -m unittest discover -s tests -t . "$@"
"$PY" -m aistack index --check
"$PY" -m aistack setup agents --check
