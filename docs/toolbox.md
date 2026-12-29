# Tools: what each kind is, and how they stay tidy

One list holds every tool: `config/catalog.toml`. Each project turns on only what it uses: `config/agents.toml`.
An agent checks each computer against that list. It changes nothing without your yes.

## The 4 kinds, lightest first
| Kind | What it is | Use it when | Cost |
|---|---|---|---|
| Skill | Written steps the agent reads only when it needs them | You want a task done your way every time | Almost none |
| CLI | A command the agent runs in the terminal (`gh`, `rg`) | A command already does the job | None until used |
| MCP server | A program that gives the agent new tools | The agent must reach something a terminal cannot: your brain, a browser, an app with a login | Starts a program. Can reach outside. Tool names cost a few tokens |
| Plugin | A bundle of skills, MCP servers, hooks and commands | A maker ships a tested set you want all of | Several things at once. Check what is inside |

Rule: pick the lightest kind that works. Prefer a CLI to an MCP server that does the same thing.

## One paste per computer (Mac mini, then Zenbook)
Paste this into a new T3 Code thread. On the Zenbook, pick your WSL system in Settings, Sharing & access first.

```text
Set up and review my AI tools on this computer. Repo: https://github.com/Marek-Schram/mms-ai-stack.
1. Clone it into ~/mms-ai-stack if it is missing, then `git pull`, `scripts/install.sh` and `aistack setup skills`. If install.sh stops with a fix line (old Python or no venv module), show me that line and stop. Never use --break-system-packages.
2. If `aistack doctor --tools` shows aistack as missing, do docs/setup.md step 2 (merge part 1 into ~/.t3/userdata/settings.json, keep every other key).
3. Run `aistack doctor --tools`. Follow skills/manage-tools/SKILL.md: explain each row in one line, then give me one proposal for this computer.
4. Change nothing more until I say yes. After my yes, apply it as the skill says, restart the agent session, and show the new table.
Never print a key, token or password. Never install anything without my yes.
```

Your part: read the proposal and say yes, or say what to change. About 5 minutes per computer.

## Upkeep
- **New tool you see online:** tell any T3 Code agent "add <tool> with the manage-tools skill". It checks the kind, adds it to the catalog with purpose and risk, picks the projects, and asks you first.
- **Once a month:** paste "Run the manage-tools review". It finds what drifted, such as servers you added by hand.
- **New project:** add a block to `config/agents.toml` (docs/setup.md step 5).

## What is set up now
`INDEX.md` lists every server, CLI and skill and the projects that use each one.
Repel gets: aistack and Context7, plus the lock-lesson, app-map and manage-tools skills. Chrome DevTools is listed for Repel. Add it only when you debug the add-on.
Your private skills (taste-log) stay in your second brain repo. Install them from there.

Not tested on your computers: the inventory reads the config files that Claude Code, Codex and T3 Code use today. If one moves, the table shows it as missing, and nothing breaks.
