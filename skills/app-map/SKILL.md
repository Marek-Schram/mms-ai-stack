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
