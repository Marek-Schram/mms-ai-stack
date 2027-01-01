---
name: app-map
description: Write how to start this app, reach each feature and prove that it works. Use when an agent cannot run or test the app, or after a screen moves.
---

# App map

An agent can test only what it can start and reach. This skill writes that down once, in `docs/app-map/`.

1. **Start.** Find the repo's own run command. Write the command, the sign that the app is ready, and how to stop it.
   Fix or report a broken start before you go on.
2. **Pick at most three features.** Take the ones that break most or that the current change touches.
3. **Write one file per feature**, under 40 lines: what it does, what it needs first, the route from the first screen, what
   to tap or call, the proof that it works, and the traps. Prefer labels and IDs to coordinates.
4. **Prove each file.** Start clean and follow only the file. Fix each step that fails.
5. **Script the fixed parts.** Put steps that never change in a script, and show its command in the file.

Done when each file was followed once from a clean start. The app does something else than the source says: record it as a
defect. Do not change the map to hide it.

## Upkeep

Run this before a release, or when HQ says screens changed. Change only `docs/app-map/` and its scripts, never product code.

1. Read the commit in `docs/app-map/checked.json`. Compare each map with what changed in the source since then. No file: compare everything.
2. Start the app clean and follow every map once, also the ones that look right. Stop what you started.
3. A wrong map: fix it and follow it again. A broken app: report the defect and leave the map as it is.
4. End with one result: **clean** (all maps work), **changed** (maps fixed) or **blocked** (say which map and why).
5. Clean or changed: write `{"commit": "<main commit you checked>", "date": "YYYY-MM-DD", "result": "clean"}` to `checked.json`.
   Open one pull request with that and any fixes, or update the one still open. Blocked: no pull request, and leave `checked.json` alone.
