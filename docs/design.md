# Design (1 page)

## What it is
T3 Code is the one screen on every machine. HQ, one chat in it, manages the projects (`one-place.md`). `aistack` is a small command tool that every agent there can call. It does 4 jobs:

1. **Search the second brain.** SQLite full-text index over `~/second-brain`. One brain, synced through GitHub, the same on every machine.
2. **Keep private notes local.** Notes in private folders, or marked `private: true`, go only to the local model. Text that looks like a key or card number goes nowhere.
3. **Route each job to a plan.** Claude Code (Claude Max), Codex (ChatGPT Plus), Antigravity `agy` (Google AI Pro), or local Qwen. The router picks by job type, privacy and usage left.
4. **Track usage.** A ledger counts jobs per plan window. Caps start as official estimates and become measured caps the first time a plan says "limit reached".

## Hermes agents (optional)
T3 Code works without them. If you use Hermes, each project gets its own agent (Hermes calls them agents; the CLI says `profile`). Each has its own memory, chats and settings, and only the MCP servers and skills it needs. `config/agents.toml` is the one list. `aistack setup agents` writes `agents/<name>/`, a Hermes agent distribution, and `hermes profile install ./agents/<name> --alias` installs it. All agents share your ChatGPT sign-in from the main agent. Hermes Tool Search loads MCP tool schemas only when needed.

## How a job flows
1. You tell HQ what you want, in T3 Code.
2. HQ picks the project and the computer, and starts an agent thread, or the swarm workflow for a big job.
3. The agent builds and tests in its own worktree. The review gate checks it with other model families.
4. T3 Code wakes HQ. HQ sends the next step, or asks you through "Needs you".

## Machines (Tailscale)
| Machine | Runs | Uses |
|---|---|---|
| Mac mini (macOS) | T3 Code, llama.cpp (Qwen3.5 9B) | itself |
| Zenbook (Windows, agents in WSL2) | T3 Code, screen coach later | Mac mini model over Tailscale |
| Surface Pro 4 (Ubuntu) | T3 Code | Mac mini model over Tailscale |
| Server (Ubuntu Server) | nightly backups (`scripts/backup.sh`), Pi-hole, T3 Code if strong enough | receives logs from the other 3 |

T3 Code is the one screen. Its agents (Claude Code, Codex, Antigravity, optional Hermes agents) all get the `aistack` MCP server. Each machine has a file in `config/machines/` and a paste prompt in `docs/machines/`.

## CLIProxyAPI's role (off for now)
One OpenAI-compatible endpoint (port 8317) in front of the local model and any API keys. Hermes on every machine points its custom provider at it. Plan logins do not go through it: see `terms.md`.

## Known limits
- Plan caps are per account, but the job ledger is per machine. Until the server hosts one ledger, report each plan's own meter (`aistack usage report <lane> --percent N --hours-left H`). The router uses the higher of the meter and the ledger.
- Hermes's main model (ChatGPT sign-in) and the `codex` lane share one ChatGPT allowance.
- Private notes: `aistack search` hides their text by default, because Hermes's main model may be in the cloud. Private questions go to the local model with `aistack run --context --lane local-qwen`. Its answer still returns to Hermes. For fully private sessions, switch Hermes's main model to `local-qwen`.
- Secret patterns are regex checks. They miss encoded or split secrets.
- Plan caps are estimates until calibrated.
- Lanes run only where their CLI is installed and signed in.
- The screen coach is later work (`coach.md`).
