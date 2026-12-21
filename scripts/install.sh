#!/usr/bin/env bash
# Install the `aistack` command for this user (no root, no dependencies).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 -m pip install --user -e . >/dev/null
command -v aistack >/dev/null || echo "add ~/.local/bin to PATH (Mac: ~/Library/Python/3.*/bin)"
python3 -m aistack doctor --offline || true
