#!/usr/bin/env bash
# Nightly backups. It copies and adds. It never deletes your data.
#
#   scripts/backup.sh logs    (each T3 Code machine) copy Claude Code and Codex logs
#                             to $AISTACK_BACKUP_DEST/<machine>/ (default server:backups)
#   scripts/backup.sh brain   (server) pull ~/second-brain and save a git bundle in
#                             $AISTACK_BACKUP_DIR/second-brain (default ~/backups); keeps the newest 14
#
# rsync runs without --delete, so a file removed on a laptop stays on the server.
# The only files this script ever removes are its own old second-brain-*.bundle files.
set -euo pipefail

KEEP="${AISTACK_BACKUP_KEEP:-14}"
machine="${AISTACK_MACHINE:-$(hostname -s | tr '[:upper:]' '[:lower:]')}"

logs() {
  local dest="${AISTACK_BACKUP_DEST:-server:backups}"
  local found=0
  for src in "$HOME/.claude/projects" "$HOME/.codex/sessions"; do
    [ -d "$src" ] || continue
    found=1
    local name
    name="$(basename "$(dirname "$src")")-$(basename "$src")"   # .claude-projects, .codex-sessions
    name="${name#.}"
    if [[ "$dest" == *:* ]]; then
      ssh "${dest%%:*}" "mkdir -p '${dest#*:}/$machine'"
    else
      mkdir -p "$dest/$machine"
    fi
    rsync -a "$src/" "$dest/$machine/$name/"
    echo "copied $src -> $dest/$machine/$name/"
  done
  [ "$found" = 1 ] || echo "no Claude Code or Codex logs on this machine"
}

brain() {
  local repo="${AISTACK_BRAIN:-$HOME/second-brain}"
  local dir="${AISTACK_BACKUP_DIR:-$HOME/backups}/second-brain"
  [ -d "$repo/.git" ] || { echo "no git repo at $repo: clone your second brain there first"; exit 1; }
  mkdir -p "$dir"
  git -C "$repo" pull --ff-only --quiet || echo "warning: pull failed, bundling what is here"
  local out="$dir/second-brain-$(date +%Y%m%d-%H%M%S).bundle"
  git -C "$repo" bundle create "$out" --all 2>/dev/null
  git bundle verify "$out" >/dev/null 2>&1 || { echo "bundle check failed: $out"; exit 1; }
  echo "saved $out"
  # Keep the newest $KEEP bundles. Only touches this script's own bundle files.
  ls -1t "$dir"/second-brain-*.bundle 2>/dev/null | tail -n +"$((KEEP + 1))" | while read -r old; do
    rm -f -- "$old" && echo "removed old $old"
  done
}

case "${1:-}" in
  logs) logs ;;
  brain) brain ;;
  *) echo "usage: scripts/backup.sh logs|brain"; exit 2 ;;
esac
