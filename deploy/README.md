# Moving the system to a server (24/7, the PC can be off)

The server runs two services: the scheduler (data, news agent, automatic paper trading, messages) and the phone app.
The phone reaches the app through **Tailscale**: a private network between your server and your phone with real HTTPS.
Nothing is open to the internet except SSH (key only, no passwords).

## Steps

| # | Who | What |
|---|---|---|
| 1 | you | Hetzner Cloud → new server: **CX23** (x86, 2 vCPU, 4 GB, 40 GB), **Ubuntu 24.04**, Falkenstein/Nuremberg/Helsinki, with IPv4 (~€6/month). If CX23 is sold out: **CX33**. Under *SSH keys* paste the text of `~/.ssh/market_agent.pub` (show it with `cat ~/.ssh/market_agent.pub`; it is the public half, safe to paste). Send me only the IP. |
| 2 | me / you | `bash deploy/move_to_server.sh <IP>`: prepares the server, stops the PC scheduler, copies code + `.env` + data over SSH, starts both services. |
| 3 | you | Free Tailscale account (tailscale.com, sign in with Google/GitHub). In its admin page → *DNS*: turn on **MagicDNS** and **HTTPS Certificates**. |
| 4 | you | On the server: `ssh -i ~/.ssh/market_agent root@<IP>` then `tailscale up` (open the link it prints) and `tailscale serve --bg 8080`. It prints the app address, `https://<name>.<tailnet>.ts.net`. |
| 5 | you | Phone: install the Tailscale app and sign in with the same account. Open the app address. iPhone: Share → *Add to Home Screen*, open it from the icon, then "הפעל התראות". Android: Chrome menu → *Install app*. |
| 6 | you | Put a password for the app in `.env` on the server: `APP_PASSWORD=` (at least 10 characters), then `systemctl restart market-agent-app`. |
| 7 | you | Delete `MarketAgentScheduler.vbs` from the Windows Startup folder so the PC does not start a second copy. |

Paper trading stays paper: `broker.py` refuses any non-paper endpoint wherever it runs.

## Day to day
- Logs: `ssh -i ~/.ssh/market_agent market@<IP> 'tail -f market_agent/logs/scheduler.out'`
- Update the code after a commit: `bash deploy/update_server.sh <IP>` (code only, never data; waits for a running job, then restarts).
- `move_to_server.sh` was for the one-time move (2026-12-28) and now refuses to run, so the old PC data can never overwrite the server's.
- Restart: `systemctl restart market-agent market-agent-app` (as root). Both restart themselves after a crash or a reboot.
- Backups: `data/backups/` on the server, 5 days. Restore: stop `market-agent`, copy one over `data/market.duckdb`, start it.
- Off-server copy (instead of Hetzner Backups): the laptop's Windows task `MarketAgentPullBackup` runs `deploy/pull_backup.sh --log`
  daily at 08:00 Israel time (or at the next logon if the laptop was off). It keeps the newest 3 databases plus the inbox,
  agents' board and trading state in `~/market_agent_server_backups/`. Log: `logs/pull_backup.log`.
