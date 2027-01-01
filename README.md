# mms-ai-stack

My personal system for working with AI. T3 Code is the one screen. One chat in it, HQ, manages every project. Hermes agents are optional. This repo adds:

- **Second-brain search** shared by every AI (`aistack search`, `aistack context`)
- **Privacy rules**: private notes stay on the local model, secrets go nowhere (`aistack privacy`)
- **A plan router** across Claude Max, ChatGPT Plus, Google AI Pro and local Qwen (`aistack route`, `aistack run`)
- **A usage ledger** with caps marked official, measured or unknown (`aistack usage`)
- **Setup for 3 machines** on Tailscale: Mac mini, Zenbook, server (`config/machines/`)
- **CLIProxyAPI config** with only routes the provider terms allow (`aistack proxy`)
- **An MCP server** so Claude Code, Codex, Antigravity and Hermes share the same brain and router (`aistack mcp`, see [docs/mcp.md](docs/mcp.md))
- **HQ**: one chat that knows every project, sends work to the right computer and keeps it going (`skills/hq`, `workflows/hq.ts`, [docs/one-place.md](docs/one-place.md))
- **Swarm, spare-limit queue, review gate, phone lab and tidy**: see [docs/one-place.md](docs/one-place.md)
- **Shared skills** copied into every harness (`aistack setup skills`)
- **T3 Code as the one screen** on 3 machines, with a paste prompt per machine (`docs/machines/`) and nightly backups to the server (`scripts/backup.sh`)
- **A tools review** that lists every MCP server, skill, plugin and CLI on a computer and proposes what to keep (`aistack doctor --tools`, [docs/toolbox.md](docs/toolbox.md))
- **One Hermes agent per project** (Repel, AI stack, applications, chapter), each with only the tools it needs (`config/agents.toml`, `aistack setup agents`)
- **Brain notes**: any AI saves a tagged fact to your second brain (`aistack note`)

Standard library Python only. All commands, modules and test counts: [INDEX.md](INDEX.md).

## Quick start
```bash
scripts/install.sh
aistack doctor
aistack search "Repel beta"
aistack route "fix this bug in my repo"
```
Full steps per machine: [docs/setup.md](docs/setup.md). How it fits: [docs/design.md](docs/design.md). Terms per route: [docs/terms.md](docs/terms.md).

## Tests
```bash
scripts/test.sh                                         # unit tests + INDEX check
AISTACK_REAL_BRAIN=~/second-brain scripts/test.sh        # also tests on your real notes
scripts/smoke.sh                                        # real machine check, writes smoke-report.txt
```

## For AI maintainers
Read [AGENTS.md](AGENTS.md) first.
