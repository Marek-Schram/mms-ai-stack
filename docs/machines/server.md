# Server (older computer, Ubuntu Server, always on)

Job: nightly backups. It is not a T3 Code host, because free T3 Connect links 3 hosts and your other 3 machines use them.
It may already run Docker and Jellyfin. These steps use only `~/mms-ai-stack`, `~/second-brain` and `~/backups`.

From the Mac mini: open a T3 Code terminal, run `ssh <your user>@server`, then run the blocks below.

Your steps (sudo and sign-ins):
```bash
sudo apt install -y git rsync python3 gh     # skips what is already there
gh auth login                                 # so the server can pull your private second brain
```

Then:
```bash
[ -d ~/mms-ai-stack ] || git clone https://github.com/Marek-Schram/mms-ai-stack.git ~/mms-ai-stack
[ -d ~/second-brain ] || gh repo clone Marek-Schram/second-brain ~/second-brain
mkdir -p ~/backups
~/mms-ai-stack/scripts/backup.sh brain        # check: prints "saved ~/backups/second-brain/second-brain-....bundle"
(crontab -l 2>/dev/null; echo '15 3 * * * ~/mms-ai-stack/scripts/backup.sh brain >> ~/backups/backup.log 2>&1') | crontab -
crontab -l                                    # check: the backup line is there, and any old lines are still there
df -h ~                                       # check: enough free space for backups
```

Later uses, ranked:
1. **Backups** (now): second brain at 3:15 AM, Claude Code and Codex logs from each machine at 2:30 AM.
2. **Jellyfin** (already there, if this is the HP Pavilion g6): keep it.
3. **CLIProxyAPI** (off): only if you start sharing API keys across machines. Never for plan logins.
4. **Uptime checks** (later): a nightly check that the Mac mini model and each machine answer over Tailscale.
