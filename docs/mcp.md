# MCP servers and connectors (checked 2026-12-22)

## 1. aistack's own server (built in)
`aistack mcp` is a stdio MCP server with 5 tools: `brain_search`, `brain_context`, `brain_note`, `route_job`, `plan_usage`. It speaks MCP 2026-07-28 (`server/discover`) and the older `initialize` handshake, so it works in Hermes, Claude Code, Codex and Antigravity. Private note text never leaves through it.

Print the setup line for each harness:
```bash
aistack setup mcp                       # all 4
aistack setup mcp --harness hermes      # one
```
Proof: `tests/test_mcp.py` runs the real server process. The official MCP Python SDK client (v2.4.0) also connected and called every tool on Dec 22.

## 2. External servers worth adding (config only)
Ranked by daily use for you. Add only what you will use.

| # | Server | Gives you | Setup | Risk |
|---|---|---|---|---|
| 1 | [GitHub MCP](https://github.com/github/github-mcp-server), read-only | Repel and mms-ai-stack PRs, issues and CI from any harness | 5 min, GitHub sign-in | Use the `/readonly` URL so no agent can merge or delete |
| 2 | [Context7](https://github.com/upstash/context7) | Current library docs for code jobs, fewer wrong APIs | 2 min, free key | Your library names and questions go to Upstash |
| 3 | [Chrome DevTools MCP](https://github.com/ChromeDevTools/chrome-devtools-mcp) | Debug the Repel Chrome add-on: console, network, traces | 5 min, Node | Add `--no-usage-statistics`; opens a Chrome |

Hermes config (`~/.hermes/config.yaml`):
```yaml
mcp_servers:
  github:
    url: "https://api.githubcopilot.com/mcp/readonly"
    auth: oauth
  context7:
    url: "https://mcp.context7.com/mcp"
    headers:
      Authorization: "Bearer ${CONTEXT7_API_KEY}"   # key in ~/.hermes/.env
```

## 3. Looked at and left out
| Tool | Why not |
|---|---|
| Filesystem MCP, Git MCP | Hermes and every CLI already read files and run git. Adds a second path with no gain. |
| Playwright MCP | Hermes has browser tools. Chromium costs RAM on 16 GB machines. |
| Memory MCPs (Honcho, Mem0, Hindsight) | Your second brain plus `brain_note` already is the memory. A second store splits it. |
| screenpipe | Good fit for the screen coach. Wait for that work (`coach.md`). |
| Gitleaks as a local CLI | Not installed here, so not tested. CI runs it on every push instead (`.github/workflows/gitleaks.yml`). |
