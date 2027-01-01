# Server (older computer, Ubuntu Server, always on)

Jobs: 1. nightly backups, 2. Pi-hole for every device on your tailnet, 3. an always-on T3 Code host, if the hardware is strong enough.
It may already run Docker and Jellyfin. Nothing here removes them. Check ports before Pi-hole (step 2).

From the Mac mini: open a T3 Code terminal, run `ssh <your user>@server`, then run the blocks below.

## 0. First look (2 minutes)
```bash
lscpu | grep -E 'Model name|^CPU\(s\)'; free -h; df -h ~; lsblk -d -o NAME,ROTA,SIZE   # ROTA 1 = hard disk, 0 = SSD
sudo ss -lntup | grep -E ':(53|80|443) '      # what already uses the DNS and web ports
docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null
```
Send me the output. It decides step 3.

## 1. Backups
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
```

## 2. Pi-hole (ad blocking for every device on Tailscale)
Before you install: look at the port output from step 0.
- **Port 53 used by `systemd-resolved` (127.0.0.53):** fine. The Pi-hole installer turns off its stub listener.
- **Port 53 used by a Docker container or dnsmasq:** stop. Tell me which one first.
- **Port 80 or 443 used (for example by a Docker web proxy):** fine. Pi-hole's web page moves to another port, often 8080. `sudo ss -lntp | grep pihole` shows which one. Jellyfin uses 8096, so it does not clash.

```bash
curl -fsSL https://install.pi-hole.net -o basic-install.sh
less basic-install.sh                         # read it first
sudo bash basic-install.sh                    # your step: pick your main network interface and an upstream DNS
sudo pihole setpassword                       # your step: a strong password, never blank
sudo tailscale set --accept-dns=false         # the server must not use itself through Tailscale's DNS
```
Then:
1. Pi-hole web page, Settings, DNS, switch to Expert, tick **Permit all origins**. Only do this because the server is behind your home router. Never forward port 53 on the router.
2. Tailscale admin console, DNS, Nameservers, Add nameserver, Custom: the server's address from `tailscale ip -4`. Turn on **Override DNS servers**.

Check: on your phone with Tailscale on, open a site with ads. Turn Tailscale off and the ads come back.
Risk: with Override on, every device on Tailscale uses this server for DNS. If the server is off, web pages stop loading on those devices until you turn Tailscale off or the server back on. Use this only if the server stays on.
A second nameserver is not a pure backup: Tailscale uses both at the same time. Pick one that also blocks ads, or ads get through.
https://github.com/tailscale/tailscale/issues/5397

## 3. T3 Code always-on host (only if step 0 shows enough)
This lets agents keep working when your laptops are closed. It is a 4th host, and free T3 Connect links only 3, so this host pairs over Tailscale without T3 Connect.

Minimum (my estimate, T3 Code publishes no number): 64-bit CPU, 8 GB memory, an SSD, 20 GB free disk. With 4 GB, run 1 agent thread at a time. With a hard disk, expect slow installs and builds.

```bash
curl -fsSL https://t3.codes/install.sh | sh
loginctl show-user "$USER" -p Linger          # must say Linger=yes, so the service runs after you log out
sudo loginctl enable-linger "$USER"           # your step, only if it said no
t3 up --lan                                   # tailnet pairing without T3 Connect
t3 service install && t3 service status      # check: running
t3 service protect                            # your step: asks for sudo; keeps the server and SSH alive under memory pressure
t3 pair                                       # one-time pairing link or QR code: open it in the T3 Code app on each device
```
Then install and sign in to Claude Code and Codex on the server (Settings, Providers, with the server picked). Then paste the prompt from `docs/machines/surface.md` into a thread on the server, with `surface` changed to `server`.
Check: close your laptop. A thread on the server keeps running, and the phone app shows it.

If the hardware is too weak: skip step 3. The server still runs backups, Pi-hole and Jellyfin. Your agents stay on the Mac mini, which also runs T3 Code as a background service when it is logged in and awake.

## Left off
- **CLIProxyAPI:** only if you start sharing API keys across machines. Never for plan logins.
- **A usage tracker:** T3 Code's Usage, Limits page already reads your plan meters.
