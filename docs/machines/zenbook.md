# Asus Zenbook 14 (Windows 11, agents in WSL2)

Paste the prompt below into a new T3 Code thread on this machine.

```text
Set up my AI stack on this machine (zenbook). Repo: https://github.com/Marek-Schram/mms-ai-stack.
Follow docs/setup.md in that repo. Do these steps in order, and run each check:
1. Clone mms-ai-stack and my second brain (Marek-Schram/second-brain) into ~ if they are not there. Run scripts/install.sh, then `aistack setup skills`. Check: `AISTACK_MACHINE=zenbook aistack doctor`.
2. Run `aistack setup mcp --harness t3code`. Merge part 1 into ~/.t3/userdata/settings.json (valid JSON, keep every existing key). Check: the file parses, and a new thread can call brain_search.
3. Inside WSL: check `curl -s --max-time 5 http://mac-mini:8080/health` and `getent hosts server`. If both fail, tell me to add `networkingMode=mirrored` to %UserProfile%\.wslconfig (docs/setup.md step 4). Do not edit Windows files yourself.
4. Check that cron runs in WSL (`systemctl is-active cron`). If it does, add the nightly cron line from docs/setup.md step 7 (`crontab -l` first). If it does not, tell me.
Last: run scripts/smoke.sh and show me smoke-report.txt.
Rules:
- Stop and tell me when a step needs sudo, a sign-in, a password or a key. I do those.
- Never delete or overwrite a file you did not create. Merge settings files and keep what is there.
- Do not touch Docker, Jellyfin or anything else that already runs here.
- Report each step as PASS, FAIL or SKIPPED, with the check output.
```

Your steps on this machine:
1. In T3 Code, Settings, Sharing & access: pick your WSL distro so agents run inside WSL.
2. Sign in to Claude, Codex and Antigravity in Settings, Providers (inside WSL).
3. If the agent asks: add the 2 `.wslconfig` lines, then run `wsl --shutdown` in PowerShell.
4. Run `ssh-copy-id <your user>@server` once inside WSL.
