# AGENTS.md: rules for any AI that changes this repo

This repo is Marek's personal AI stack. T3 Code is the main screen, and Hermes is optional. This repo adds HQ and its workflows, second-brain search, privacy rules, a plan router, and setup for each machine. AI maintains it. Marek guides.

## Start here
1. Read `INDEX.md`. It lists every command, module, skill and test count. A script writes it.
2. Read `docs/design.md` (1 page) for how the parts fit.
3. Read `docs/terms.md` before you touch lanes, the proxy or logins. Read `docs/mcp.md` before you add an MCP server or tool.
4. To add a project: add a block to `config/agents.toml` (and any new server to `config/catalog.toml`), then run `aistack setup agents`. Use Hermes's own agents and distributions. Do not write code for what Hermes already does.

## Hard rules
1. Standard library only. Python 3.11+. No new dependencies without Marek's yes.
2. Stay small. The core is 14 commands and 5 MCP tools. Before you add a command, show Marek why an existing one cannot do it. Delete code that nothing uses.
3. Every change has a test. A bug fix starts with a test that fails before the fix.
4. Run `scripts/test.sh` before every commit. It must pass.
5. Run `python -m aistack index` after you add or remove a command, module, skill or test. Never edit `INDEX.md` by hand. CI fails if it is stale.
6. No fake proof. Do not write tests that only check data the same test made up, then call it "verified". Use the fixture brain for unit tests and `tests/test_real_brain.py` for real data. Say plainly what ran on real data and what did not.
7. This repo is public. Never commit a project name, note or status from `~/hq` or the second brain. Never commit secrets: API keys, tokens, passwords, Tailscale auth keys, CLIProxyAPI auth files. Keys come from env vars or `~/.hermes/.env`. `aistack privacy` must keep blocking them.
8. Never add a lane or proxy route that sends a consumer plan login (Claude, Gemini CLI, Antigravity) through CLIProxyAPI or any other tool. Those are banned by the providers. Check `docs/terms.md` and update it with a dated source if terms change.
9. Private notes (inbox, journal, people, voice, or `private: true`) go only to `privacy = "local"` lanes. If no local lane is up, the job waits. Never add a cloud fallback for private jobs.
10. Caps in `config/lanes.toml` must say their source: `official-estimate` (with `cap_url`), `measured`, or `none-published`. Never invent a number.

## Layout
| Path | What |
|---|---|
| `aistack/` | the code, one module per job (see `INDEX.md`) |
| `config/lanes.toml` | AI lanes: plan, command, strengths, caps, terms |
| `config/privacy.toml` | private folders and secret patterns |
| `config/machines/*.toml` | one file per machine: brain path, endpoints over Tailscale |
| `config/catalog.toml` | every MCP server and CLI: purpose, cost, risk, Hermes config |
| `config/agents.toml` | one Hermes agent per project: its MCP servers (max 3), CLIs, skills, instructions |
| `agents/<name>/` | written by `aistack setup agents`; never edit by hand. CI fails if it is stale |
| `skills/` | skills, copied into each harness by `aistack setup skills`, as `aistack-<name>` or under their own name (`PLAIN` in `aistack/setup.py`) |
| `workflows/` | T3 Code workflows, copied to `~/.t3/workflows` by `aistack setup workflows` (Mac mini only). Raise `version` when you change one that has open runs |
| `proxy/` | CLIProxyAPI notes; the config itself is written by `aistack proxy config` |
| `board/` | the HQ board page (plain HTML, CSS, JS), served by `scripts/hq_board.py` |
| `android/` | the phone app that shows the board: 3 Java files, built by `android/build.sh` without Gradle (`docs/phone-app.md`) |
| `tests/` | unit tests (fixture brain) and real-data tests |
| `scripts/` | `test.sh` (all tests), `smoke.sh` (one-command check on a real machine), `install.sh`, `backup.sh` (nightly, never deletes data), and the plain scripts behind HQ: `hq_watch.py` (with `hq_review.py`), `spare_queue.py`, `tidy.py`, `phone_lock.py`, `health.py`, `server_watch.py`, `dns_mirror.py`, `hq_board.py` (with `board_data.py`, `talk.py`, `board_share.py` and `waiting.py`). `proof.py` runs the swarm's tests and records what happened. `keeper.py` runs on every computer. `web_research.py` asks the web with nothing private in reach. `skill_eval.py` tests if a skill triggers: run it before and after you change a skill's description. `skill_behavior.py` tests if a skill changes what the model does: run it before and after you change a skill's text. `experiment.py` is a capped keep-or-revert loop (`docs/toolbox.md`) |
| `server/`, `mac/` | what runs on the home server (self-repair, its report) and the second DNS server on the Mac. Installed by hand: `docs/machines/` |
| `docs/` | design, setup steps, terms, coach (later) |
| `docs/toolbox.md` | the 4 tool kinds, the review prompt, upkeep. `aistack doctor --tools` is the read-only inventory |
| `docs/machines/` | one paste prompt per machine for T3 Code; tests check each names real commands and steps |

## Style
- Write docs in short, plain sentences. Answer first. Tables for options. No em dashes.
- Keep modules under about 250 lines. Each module starts with a docstring that says what it does in one line (INDEX.md shows it).

## Commit
- Message: `<area>: <what changed>`, for example `router: skip lanes over hard limit`.
- Work on a branch. Marek merges.
