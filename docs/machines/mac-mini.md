# Mac mini (macOS, T3 Code host, local model)

Paste the prompt below into a new T3 Code thread on this machine.

```text
Set up my AI stack on this machine (mac-mini). Repo: https://github.com/Marek-Schram/mms-ai-stack.
Follow docs/setup.md in that repo. Do these steps in order, and run each check:
1. Clone mms-ai-stack and my second brain (Marek-Schram/second-brain) into ~ if they are not there. Run scripts/install.sh, then `aistack setup skills`. Check: `AISTACK_MACHINE=mac-mini aistack doctor`.
2. Run `aistack setup mcp --harness t3code`. Merge part 1 into ~/.t3/userdata/settings.json (valid JSON, keep every existing key). Check: the file parses, and a new thread can call brain_search.
3. Add the nightly cron line from docs/setup.md step 7 (`crontab -l` first, add only that line). Check: `crontab -l`.
4. Local model (only if I say yes in this thread): follow docs/setup.md step 6. Check: `curl -s http://$(tailscale ip -4):8080/health`.
Last: run scripts/smoke.sh and show me smoke-report.txt.
Rules:
- Stop and tell me when a step needs sudo, a sign-in, a password or a key. I do those.
- Never delete or overwrite a file you did not create. Merge settings files and keep what is there.
- Do not touch Docker, Jellyfin or anything else that already runs here.
- Report each step as PASS, FAIL or SKIPPED, with the check output.
```

Your steps on this machine:
1. Sign in to Claude, Codex and Antigravity in Settings, Providers.
2. Give T3 Code's `t3` path Full Disk Access if agents cannot read Documents (T3 Code's background-service docs).
3. Run `ssh-copy-id <your user>@server` once, so backups can reach the server.
4. Optional: install Hermes and run `hermes model` (docs/setup.md step 5).
