---
name: plan-usage
description: Show how much of each AI plan Marek has used in its current window, and check the machine is healthy. Use when Marek asks about limits, usage, or why a lane was skipped, and at the start of a work session.
---

# Plan usage and health

## Steps
1. Run `aistack usage` (or the `plan_usage` MCP tool). Each line shows jobs used / cap per window and where the cap comes from:
   - `measured`: from a real "limit reached" on this machine. Trust it.
   - `official-estimate`: low end of the plan's published range. A guess.
   - `none-published`: no number exists yet. Calibrate it.
2. Run `aistack doctor`. Report the 5 summary lines to Marek as they are.
3. If a lane is down, say which and the fix from `aistack doctor -v`.

## Note
Each machine keeps its own ledger. Until the server hosts one shared ledger, totals cover only this machine.
