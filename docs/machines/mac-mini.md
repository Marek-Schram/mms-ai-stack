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

## Second DNS server
AdGuard Home (free) answers DNS when the server is away. It blocks what Pi-hole blocks: `scripts/dns_mirror.py` copies the rules every day. Change lists only in Pi-hole.
1. Download `AdGuardHome_darwin_arm64.zip` and `checksums.txt` from https://github.com/AdguardTeam/AdGuardHome/releases. `shasum -a 256` must match.
2. Fill in `mac/adguardhome.yaml`: the Mac's Tailscale address, your home folder, and a hash from `htpasswd -nbB x <long random password>`. Nobody needs that password: the web page is only for this Mac.
3. Put the program and `config.yaml` in `/usr/local/adguardhome` (owner root, folder mode 700), and `mac/local.adguardhome.plist` in `/Library/LaunchDaemons`. Then `sudo launchctl bootstrap system /Library/LaunchDaemons/local.adguardhome.plist`.
4. Check: `dig +short doubleclick.net @<Mac's Tailscale address>` prints `0.0.0.0`, and `dig example.com @<its home network address>` is refused.
5. Tailscale admin page, DNS, Add nameserver, Custom: the Mac's Tailscale address, next to the server's.

It listens only on the Tailscale address. It starts at boot, but that address exists only after you log in to the Mac, because Tailscale is an app there.
After a power cut the Mac turns on by itself (`pmset -g` shows `autorestart 1`), but Tailscale, T3 Code and this DNS wait for a login. Automatic login fixes that. The price: anyone who can switch the Mac on gets in, so lock the screen right after.
Undo: remove the nameserver in Tailscale first, then `sudo launchctl bootout system/local.adguardhome`.
