---
name: brain-search
description: Search Marek's second brain before answering anything about him, his projects, people or past decisions. Use when a task names a project, person, tool or decision, or before asking Marek a fact.
---

# Brain search

Marek's notes live in `~/second-brain`. Search them before you ask him anything.

## Steps
If the `aistack` MCP tools are loaded, use `brain_search`, `brain_context` and `brain_note`. They hide private note text for you. Otherwise use the commands below.

1. Run `aistack search "<2-5 key words>" -n 5` with the terminal tool.
2. Read the top files with read_file. Start with `core/me.md`, `core/preferences.md` and `core/now.md` if you have not read them this session.
3. For a bigger task, run `aistack context "<task>" --trim --json`. It returns core notes plus the best hits, cut to a size budget, with a `privacy` field.

## Privacy rule (you may be a cloud model)
- Never `read_file` a note that search marks `local-only`. Its text would enter your own context, which may be ChatGPT.
- To use private notes, run `aistack run "<question>" --context --lane local-qwen --yes`. The local model reads them and returns only its answer. Tell Marek the answer came from private notes.
- `privacy: local-only` means the text came from a private folder (inbox, journal, people, voice) or a note marked `private: true`. Send it only to the local model (lane `local-qwen`). Never paste it into a cloud model.
- `privacy: blocked` means it holds something like a key or card number. Do not send it anywhere. Tell Marek which file, not the secret.

## Example
Input: "What did I decide about the Repel beta?"
Run: `aistack search "Repel beta decision" -n 5`, then read `projects/repel.md` and search `decisions/log.md`.

## Save what you learn
When Marek states a durable fact, preference or decision, save it in one line:
`aistack note "<fact>" --src hermes --stated` (or the `brain_note` tool). Use `--stated` only for his own words.
