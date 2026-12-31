# Provider terms for each route (checked 2026-12-21)

Rule: build only the routes marked **allowed**. Re-check a source before you change a route, and update the date.

| Plan | Route | Status | Source |
|---|---|---|---|
| Claude Max | Your login in the unmodified `claude` CLI, run by you or by Hermes (`claude -p`) | **allowed** | [Claude Code legal](https://code.claude.com/docs/en/legal-and-compliance): "Nor does it prevent an end user from signing in to the unmodified Claude Code binary with their own Claude subscription" |
| Claude Max | Pro/Max OAuth token in CLIProxyAPI, Hermes's Anthropic OAuth, or any other tool | **banned** | Same page: OAuth is for Claude Code and native apps only, and routing plan credentials through other tools is not permitted. Hermes's own docs say Pro cannot use its Anthropic OAuth path. |
| ChatGPT Plus | Hermes "ChatGPT or Codex Subscription" sign-in | **allowed** | [The New Stack, Sept 29, 2026](https://thenewstack.io/sign-in-with-chatgpt/): Hermes Agent is one of 16 launch partners for Sign in with ChatGPT |
| ChatGPT Plus | Your login in the `codex` CLI (`codex exec`) | **allowed** | OpenAI's own tool |
| ChatGPT Plus | Codex login inside CLIProxyAPI | **unclear** | CLIProxyAPI is not a listed partner. Not built. Use Hermes's own sign-in instead. |
| Google AI Pro | Unmodified `agy` CLI headless (`agy -p`) or as a subagent of Hermes | **allowed** | [Antigravity terms, section 6](https://antigravity.google/terms): "calling it as a tool or subagent from another harness" and "using the Antigravity CLI in headless mode" |
| Google AI Pro | Antigravity OAuth token in CLIProxyAPI, or agy as a raw model proxy | **banned** | Same section: tokens "outside the official Antigravity runtime" and "raw model proxy for an external agent loop" |
| Google AI Pro | Gemini CLI OAuth through third-party tools or proxies | **banned** | [Gemini CLI maintainer, Feb 27, 2026](https://github.com/google-gemini/gemini-cli/discussions/20632) |
| Google AI Pro | Hermes "Sign in with Google" | **not available** | Hermes docs: AI Ultra only |
| Gemini API key | Key in CLIProxyAPI or Hermes | **allowed** | [Gemini API terms](https://ai.google.dev/gemini-api/terms). Free tier data may be used by Google. |
| Local Qwen | llama.cpp on your Mac mini, through CLIProxyAPI or direct | **allowed** | Your hardware |

## What this means for CLIProxyAPI
CLIProxyAPI's main draw is plan logins. For your 3 plans, those routes are banned or unclear. So here it does a smaller job: one endpoint, over Tailscale, for the local model and API keys. Hermes manages the plans through its own allowed routes: ChatGPT sign-in, and the `claude-code`, `codex` and `antigravity-cli` delegation skills.

`aistack proxy check` flags any banned login saved in `~/.cli-proxy-api/`. `aistack doctor` fails if it finds one.

## Risk if you use a banned route anyway
- Anthropic: "may take measures to enforce these restrictions ... without prior notice."
- Google: suspension of Antigravity access; a second Gemini CLI violation is a permanent ban (maintainer post).
