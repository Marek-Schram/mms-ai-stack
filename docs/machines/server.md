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
A second nameserver is not a pure backup: Tailscale may use both at the same time. Use one that blocks the same, or ads get through: `docs/machines/mac-mini.md` sets up a copy.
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

## 4. Recover by itself
| Failure | What brings it back | Where |
|---|---|---|
| A service crashes | systemd restarts it in seconds | `systemctl show pihole-FTL tailscaled -p Restart` |
| A service hangs | `net-health` restarts only that one, after 3 failed rounds (about 3 minutes) | `server/net_health.py` |
| The cable or router port dies | Backup Wi-Fi takes over in seconds | `server/wifi-backup.network` |
| The internet is down | Nothing restarts. It waits | `net-health status` shows `internet FAILED` |
| The whole server is off | The second DNS server (`docs/machines/mac-mini.md`), and an alert from the Mac mini | `server-watch`, `dns-mirror` in `workflows/hq.ts` |

`net-health` makes at most 3 repairs per part a day, with longer waits, and never reboots. Joining the idle Wi-Fi again may happen more often.

Install, from a copy of `server/` on the server:
```bash
sudo install -Dm755 net_health.py /usr/local/lib/net-health/net_health.py
sudo install -Dm755 report.py /usr/local/lib/net-health/report.py
sudo ln -s /usr/local/lib/net-health/net_health.py /usr/local/bin/net-health
sudo install -m644 net-health.service net-health.timer /etc/systemd/system/
sudo install -m644 net-health.logrotate /etc/logrotate.d/net-health
sudo install -m644 50-two-links.conf /etc/sysctl.d/ && sudo sysctl --system
sudoedit /etc/net-health.json        # {"iface": "...", "gateway": "...", "pihole_upstream": ["..."], "wifi": "...", "wifi_unit": "wpa_supplicant@..."}
sudo systemctl daemon-reload && sudo systemctl enable --now net-health.timer
net-health status                    # check: ALL GOOD
```
- **Own DNS:** `/etc/systemd/resolved.conf.d/50-independent-dns.conf` has `[Resolve]` and `DNS=1.1.1.1 9.9.9.9`, so Tailscale finds its control server without Pi-hole.
- **Stay awake:** `sudo systemctl mask sleep.target suspend.target hibernate.target hybrid-sleep.target`.
- **Backup Wi-Fi:** `/etc/wpa_supplicant/wpa_supplicant-<card>.conf` (root only, mode 600) holds the Wi-Fi name and password. `disable_ht=1` is there because the old Broadcom card goes silent under load without it.
- **NetworkManager must touch nothing:** `/etc/NetworkManager/conf.d/50-wifi-is-networkd.conf` says `unmanaged-devices=*`. A narrower line replaces Ubuntu's own list. Then NetworkManager takes Tailscale's and Docker's interfaces and wipes their addresses.
- **Wake over the cable:** `/etc/netplan/60-wake.yaml` sets `wakeonlan: true` for the cable. Check: `sudo ethtool <card> | grep Wake-on` ends with `g`. To keep the server off on purpose, unplug its cable or remove `"mac"` first.
- **Report key:** the Mac mini's key in `~/.ssh/authorized_keys` starts with `restrict,command="/usr/bin/python3 -I /usr/local/lib/net-health/report.py"`. It can read the check and the block lists, nothing else. The user is in the `pihole` group for that.

## 5. Runbook: something is down
1. **From any device on Tailscale:** `ssh <your user>@server`, then `net-health status`. Each part says `ok` or `FAILED`. `cat /var/log/net-health.log` shows what it repaired.
2. **No SSH:** look at the server. Is it on? Is the light at the network port on? Try another cable, then another router port.
3. **Act on the failed part:**

| Failed part | Do this |
|---|---|
| `cable` | Cable, then router port. Wi-Fi carries the server meanwhile |
| `gateway`, `internet`, `public_dns` | Router or provider. Restart the router. Change nothing on the server |
| `own_dns` | `sudo systemctl restart systemd-resolved` |
| `pihole`, `pihole_forward` | `sudo systemctl restart pihole-FTL` |
| `tailscale` with `NeedsLogin` | `sudo tailscale up`, then open the link |
| `tailscale`, `tailnet_dns` | `sudo systemctl restart tailscaled`, then `ip addr show tailscale0` must show an address |
| `backup_wifi` | `sudo systemctl restart wpa_supplicant@<card>` |

4. **Web pages do not load on your devices and you need them now:** turn Tailscale off on that device.
5. **After a power cut:** if the BIOS has "restore on AC power loss", turn it on. This laptop's BIOS has no such setting, so the Mac mini sends a wake signal every 5 minutes while the server is away ("mac" in `~/hq/servers.json`). Still off after 10 minutes? Press the power button.
6. **Undo the self-repair:** `sudo systemctl disable --now net-health.timer`.

Test without an outage: give `NET_HEALTH_CONFIG` a copy of the config with its own `state_dir`, `log` and stand-in services. Before you take the real cable down, set a timed undo: `sudo systemd-run --on-active=120 ip link set <card> up`.

## Left off
- **CLIProxyAPI:** only if you start sharing API keys across machines. Never for plan logins.
- **A usage tracker:** T3 Code's Usage, Limits page already reads your plan meters.
