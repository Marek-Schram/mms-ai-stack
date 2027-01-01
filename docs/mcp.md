# MCP servers and connectors (checked 2026-12-22)

## 1. aistack's own server (built in)
`aistack mcp` is a stdio MCP server with 5 tools: `brain_search`, `brain_context`, `brain_note`, `route_job`, `plan_usage`. It speaks MCP 2026-07-28 (`server/discover`) and the older `initialize` handshake, so it works in Hermes, Claude Code, Codex and Antigravity. Private note text never leaves through it.

`brain_note` saves one line, tagged with the tool and the date:

| `kind` | Goes to | Extra |
|---|---|---|
| `fact` (default) | the end of `inbox/inbox.md` | none |
| `decision` | the top of `decisions/log.md`, newest first | `replaces`: words found in exactly one old decision. That line stays and gets "(replaced YYYY-MM-DD)". No match or more than one: nothing is written. |

Nothing is deleted. Writers on one computer wait for each other, so no line gets lost. `aistack note` does the same with `--kind` and `--replaces`. `aistack brain check` proposes clean-up work and `aistack brain list` shows every note. Both only read.

Print the setup line for each harness (`t3code` prints T3 Code's settings, per-project servers and Hermes ACP commands):
```bash
aistack setup mcp                       # all 4
aistack setup mcp --harness hermes      # one
```
Proof: `tests/test_mcp.py` runs the real server process. The official MCP Python SDK client (v2.4.0) also connected and called every tool on Dec 22.

## 2. External servers (checked 2026-12-27)
They live in `config/catalog.toml`. Each project agent turns on only the ones it needs (`config/agents.toml`, at most 3). `INDEX.md` shows who uses what.

| Server | Gives you | Used by | Risk |
|---|---|---|---|
| Context7 | Current library docs for code work | repel, stack | Your library names and questions go to Upstash |
| Chrome DevTools MCP | Debug the Repel add-on: console, network, traces | repel | Runs an npm package. Opens a separate temporary Chrome (`--isolated`) |

Hermes Tool Search is on by default. It loads an MCP tool's schema only when the agent needs it, so idle servers cost few tokens.

**Correction (Dec 27):** GitHub MCP is out. Hermes's docs say GitHub's hosted MCP needs your own OAuth app in Hermes. Use the `gh` CLI with Hermes's bundled github skills instead. Claude Code and Codex can still use GitHub MCP with their own setup.

## 3. Looked at and left out
| Tool | Why not |
|---|---|
| Filesystem MCP, Git MCP | Hermes and every CLI already read files and run git. Adds a second path with no gain. |
| Playwright MCP | Hermes has browser tools. Chromium costs RAM on 16 GB machines. |
| Memory MCPs (Honcho, Mem0, Hindsight) | Your second brain plus `brain_note` already is the memory. A second store splits it. |
| screenpipe | Good fit for the screen coach. Wait for that work (`coach.md`). |
| Gitleaks as a local CLI | Not installed here, so not tested. CI runs it on every push instead (`.github/workflows/gitleaks.yml`). |
