# Setup (T3 Code is the one screen)

T3 Code runs on the Mac mini, Zenbook and Surface Pro 4. Tailscale joins them with the server.
Each machine has one paste prompt in `docs/machines/`. Paste it into a T3 Code thread on that machine.
Its agent does the steps below and reports each check. You do the sign-ins and anything with `sudo`.

## Turn on first, leave off for now
| Order | Part | Why |
|---|---|---|
| 1 | `aistack` MCP server in T3 Code | Every agent (Claude, Codex, Antigravity, Hermes) searches your second brain and saves notes. |
| 2 | Nightly backups to the server | Saves the second brain and your Claude Code and Codex logs. The server is free for it. |
| 2b | Pi-hole and an always-on T3 Code host on the server | Steps in `docs/machines/server.md`. Check the server's ports and hardware first. |
| 3 | Local model on the Mac mini | Private jobs stay on your machines. Skip until you have a private job. |
| 4 | Hermes agents in T3 Code | Optional. One lean agent per project with its own memory. T3 Code works without them. |
| Off | CLIProxyAPI | T3 Code signs in to each plan itself. A proxy adds a part that can break, and plan logins must never go through it (`terms.md`). Turn it on only to share API keys. |
| Off | `aistack usage report` | T3 Code's Usage, Limits page reads the real plan meters for Codex, Claude and Antigravity. |
| Off | Chrome DevTools MCP | Repel project only, when you debug the add-on. It opens a Chrome. |

## 1. Repo, brain and skills (each T3 Code machine)
```bash
git clone https://github.com/Marek-Schram/mms-ai-stack.git ~/mms-ai-stack
git clone https://github.com/Marek-Schram/second-brain.git ~/second-brain   # skip if you have it
cd ~/mms-ai-stack && scripts/install.sh && aistack setup skills
```
Check: `aistack doctor` prints `status: OK`. On the Zenbook, do this inside WSL.
`install.sh` needs Python 3.11 or newer. If pip refuses a user install (Ubuntu, WSL, Homebrew), it uses a venv at `~/.venvs/aistack` and links `aistack` into `~/.local/bin`. If Python is too old, it prints the fix and stops.

## 2. MCP servers in T3 Code (each machine)
`aistack setup mcp --harness t3code` prints three parts:
1. Servers for every project: merge into `~/.t3/userdata/settings.json`, or add them in Settings, Tools.
2. Servers for one project (Context7 and Chrome DevTools for repel-ui): select the project in Settings, Tools, then add them there.
3. Hermes agents as local ACP commands (step 5).

Check: in a new thread, ask "use brain_search to find my Repel beta status". It names `projects/repel.md`.
If T3 Code says `aistack` is not found, put the full path from `command -v aistack` in `config/catalog.toml`.

## 3. Plan sign-ins (your step, each machine)
Settings, Providers: sign in to Claude (Claude Max), Codex (ChatGPT Plus) and Antigravity (Google AI Pro).
Check: Usage, Limits shows all three plans.

## 4. Tailscale and the Zenbook's WSL
Tailscale names: `mac-mini`, `zenbook`, `surface`, `server`. On the Zenbook, Tailscale runs on Windows.
Add this to `%UserProfile%\.wslconfig`, then run `wsl --shutdown` in PowerShell:
```ini
[wsl2]
networkingMode=mirrored
```
Check (inside WSL): `curl -s http://mac-mini:8080/health` answers once the local model runs (step 6).

## 5. Hermes agents (optional)
```bash
curl -fsSL https://hermesagent.com/install.sh | bash
hermes model        # your step: pick "ChatGPT or Codex Subscription"
cd ~/mms-ai-stack && for a in repel stack apply chapter; do hermes profile install ./agents/$a --alias -y; done
```
Then in T3 Code: Settings, Providers, Add provider, Set up manually, Run a local command. Command `hermes`, arguments `-p`, `repel`, `acp` (one per row). Repeat per agent. Turn each one on only in its project.
Check: `hermes profile list` shows 4 agents, and a T3 Code thread on "Hermes Repel" answers.
To change an agent's tools: edit `config/agents.toml`, run `aistack setup agents`, then `hermes profile update <name> --force-config`.

## 6. Local model (Mac mini)
```bash
brew install llama.cpp
llama-server -hf <your Qwen3.5 9B GGUF repo> -c 65536 --host "$(tailscale ip -4)" --port 8080 --api-key "$AISTACK_LLAMA_KEY"
```
Put `AISTACK_LLAMA_KEY` in `~/.hermes/.env` too. Binding to the Tailscale IP keeps it off your home Wi-Fi.
Check: `curl -s http://mac-mini:8080/health` from the Surface answers `{"status":"ok"}`.

## 7. Backups (server, then each machine)
Server steps: `docs/machines/server.md`. Then each machine adds one nightly cron line:
```bash
30 2 * * * ~/mms-ai-stack/scripts/backup.sh logs >> ~/.aistack-backup.log 2>&1
```
It copies Claude Code and Codex logs to `server:backups/<machine>/`. It never deletes files.
Check: `scripts/backup.sh logs` prints `copied ...`, and the server shows the folder.

## 8. Tools review (each machine, once a month)
Paste the prompt in `docs/toolbox.md`. It lists every MCP server, skill, plugin and CLI here and proposes what to keep. It changes nothing without your yes.

## 9. HQ, workflows and the queue (Mac mini only)
Follow `docs/one-place.md`. Workflows must be on: Settings, Labs, Workflows. Then:
```bash
aistack setup workflows
```
Check: `t3 workflow start needs-you --key test-1 --input '{"project":"Test","question":"Does this reach you?","choices":["Yes"]}'` shows under Workflows, Needs you.

## 10. Smoke test (each machine)
`scripts/smoke.sh` writes `smoke-report.txt`. Send me that file.
