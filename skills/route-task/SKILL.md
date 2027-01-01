---
name: route-task
description: Pick which of Marek's AI plans should do a job (Claude Code, Codex, Antigravity, local Qwen) based on job type, privacy and usage left. Use before handing a coding, research or summary job to another agent, and when he asks which AI should do a job, such as "Codex or Claude for this?".
---

# Route a task

## Steps
If the `aistack` MCP tools are loaded, call `route_job` instead of step 1.

1. Run `aistack route "<one-line job>"`. Add `--source <brain path>` for each note the job uses, so private notes stay local. Add `--check-up` to skip lanes that are not reachable.
2. Read the JSON: `lane`, `reason`, `skipped`.
3. Hand the job to that lane with Hermes's own skill for it:
   - `claude-code` -> bundled `claude-code` skill (runs `claude -p`).
   - `codex` -> bundled `codex` skill (runs `codex exec`).
   - `gemini-agy` -> `antigravity-cli` skill (`hermes skills install official/autonomous-ai-agents/antigravity-cli`), runs `agy -p`.
   - `local-qwen` -> answer with the local model (custom provider in Hermes), or `aistack run "<job>" --yes`.
4. After the job, run `aistack usage log <lane>` so the router knows what is used.
5. If a plan says its limit is reached, run `aistack usage calibrate <lane>`. This turns the guess into a measured cap.

## Rules
- `waiting: true` means a private job and the local model is down. Wait. Do not use a cloud lane.
- Never route a plan login through CLIProxyAPI. See `docs/terms.md` in the aistack repo.
