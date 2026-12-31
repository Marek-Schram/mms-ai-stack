---
name: tidy
description: Free disk space and memory on Marek's computers and stop agents from leaving mess behind. Use when a computer is low on space or memory, when he says "clean up", and at the end of any job that built, downloaded or recorded things.
---

# Tidy

## At the end of every job
Remove what you made and nobody needs: build output, copies of the repo, downloads, recordings, test apps. Stop servers, Gradle daemons,
simulators and emulators you started. Commit or hand over the work first.

## When a computer is low
1. `python3 ~/mms-ai-stack/scripts/tidy.py report` shows free space, big items and memory. It changes nothing.
2. `python3 ~/mms-ai-stack/scripts/tidy.py clean` removes only old rebuildable caches. It runs every night on the Mac mini. No yes needed.
3. For the big items, look inside first: what made it, when it was last used, is it in git and pushed. Then ask Marek once, with one list:
   item, size, what is lost. Delete only what he said yes to.
4. Move instead of delete when unsure: `/Volumes/ProjectStorage` on the Mac mini, the Surface for the others. Compare the copy, then remove the original after his yes.

## Never without a yes
Worktrees with changes or unpushed commits, simulators with data, recordings, models, downloads, chats, anything you did not make.
Never stop a process that another agent uses. Idle programs that eat memory: name them, and let Marek close them.

## Where T3 Code already cleans
Settings, Worktrees, Cleanup removes merged and unchanged worktrees. Settings, Maintenance clears old logs. Do not script those again.
