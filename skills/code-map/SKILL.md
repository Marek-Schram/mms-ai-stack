---
name: code-map
description: Draw one simple diagram for each part of an app, so Marek can see how it works. Use when he asks how an app or repo works, wants a map or diagram of the code, or before a big change to a part nobody has mapped.
---

# Code map

One picture per part. A person who does not code can follow it.

1. **Find the parts.** Read the README, CLAUDE.md or AGENTS.md and the top folders. Pick 3 to 7 parts by what they do for
   the user ("blocks an app", "syncs rules"), not by folder.
2. **Follow the real code** for each part: what starts it, the steps, where data is kept, what comes out. Open every file you name.
3. **Write `docs/code-map/<part>.md`**, under 40 lines: one sentence on what it does, one Mermaid `flowchart TD` with at most
   9 boxes in plain words, then a table of box to file. Add `docs/code-map/README.md` with one overview diagram and links.
4. **Check it.** Every file in a table exists. Every arrow is a call, a message or a read that you saw. Mark a guess with "?".
5. In chat, show the overview diagram first. Give the others when he asks.

Update only the maps whose files changed. Write the commit hash at the bottom of each map, so the next agent can diff from it.
Private repo: keep the map in that repo. Never copy it to a public one.
