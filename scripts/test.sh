#!/usr/bin/env bash
# Run every test. Real-brain tests run too when AISTACK_REAL_BRAIN is set.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m unittest discover -s tests -t . "$@"
python3 -m aistack index --check
python3 -m aistack setup agents --check
