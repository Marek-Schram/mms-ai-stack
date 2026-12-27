# Design (1 page)

## What it is
Hermes Agent is the harness on every machine. `aistack` is a small command tool that Hermes calls through 3 skills. It does 4 jobs:

1. **Search the second brain.** SQLite full-text index over `~/second-brain`. One brain, synced through GitHub, the same on every machine.
2. **Keep private notes local.** Notes in private folders, or marked `private: true`, go only to the local model. Text that looks like a key or card number goes nowhere.
3. **Route each job to a plan.** Claude Code (Claude Pro), Codex (ChatGPT Plus), Antigravity `agy` (Google AI Pro), or local Qwen. The router picks by job type, privacy and usage left.
4. **Track usage.** A ledger counts jobs per plan window. Caps start as official estimates and become measured caps the first time a plan says "limit reached".

## One agent per project
Each project gets its own Hermes agent (Hermes calls them agents; the CLI says `profile`). Each has its own memory, chats and settings, and only the MCP servers and skills it needs. `config/agents.toml` is the one list. `aistack setup agents` writes `agents/<name>/`, a Hermes agent distribution, and `hermes profile install ./agents/<name> --alias` installs it. All agents share your ChatGPT sign-in from the main agent. Hermes Tool Search loads MCP tool schemas only when needed.

## How a job flows
1. You type a task in Hermes (main model: ChatGPT Plus through Hermes's own Sign in with ChatGPT).
2. Hermes runs `aistack context` to load your notes, then `aistack route`.
3. Hermes hands the job to that lane with its own delegation skill (`claude-code`, `codex`, `antigravity-cli`) or the local model.
4. Hermes runs `aistack usage log <lane>`.

## Machines (Tailscale)
| Machine | Runs | Uses |
|---|---|---|
| Mac mini | Hermes, llama.cpp (Qwen3.5 9B), CLIProxyAPI | itself |
| Zenbook (WSL2) | Hermes, screen coach later | Mac mini model and proxy over Tailscale |
| Server (later) | Hermes, CLIProxyAPI (moves here), shared usage ledger | Mac mini model |

Each machine has a file in `config/machines/`. Endpoints use Tailscale MagicDNS names (`mac-mini`, `server`).

## CLIProxyAPI's role
One OpenAI-compatible endpoint (port 8317) in front of the local model and any API keys. Hermes on every machine points its custom provider at it. Plan logins do not go through it: see `terms.md`.

## Known limits
- Plan caps are per account, but the job ledger is per machine. Until the server hosts one ledger, report each plan's own meter (`aistack usage report <lane> --percent N --hours-left H`). The router uses the higher of the meter and the ledger.
- Hermes's main model (ChatGPT sign-in) and the `codex` lane share one ChatGPT allowance.
- Private notes: `aistack search` hides their text by default, because Hermes's main model may be in the cloud. Private questions go to the local model with `aistack run --context --lane local-qwen`. Its answer still returns to Hermes. For fully private sessions, switch Hermes's main model to `local-qwen`.
- Secret patterns are regex checks. They miss encoded or split secrets.
- Plan caps are estimates until calibrated.
- Lanes run only where their CLI is installed and signed in.
- The screen coach is later work (`coach.md`).
