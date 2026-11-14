# Moving the scheduler to a server (24/7, PC can be off)

When: any time you want clean uptime for the forward test (an always-free cloud VM costs nothing), or once the results justify it.

1. Create a small Ubuntu server (1 vCPU / 2 GB RAM is enough). Oracle Cloud "Always Free" works; so does any ~$4/month VPS.
2. On the server: `git clone <your repo>` (or copy this folder), then `bash deploy/setup_vps.sh`.
3. From your PC copy the two things git does not hold (secrets and data):
   `scp .env user@server:market_agent/.env` and `scp data/market.duckdb user@server:market_agent/data/`
   (stop the PC scheduler first so the database file is not copied mid-write; the PC and server must never run together).
4. `sudo systemctl start market-agent` then `journalctl -u market-agent -f`. It restarts itself after crashes and reboots.
5. Delete the Windows start-up script (`MarketAgentScheduler.vbs` in the Startup folder) so the PC no longer starts one.
Paper trading stays paper: broker.py refuses any non-paper endpoint wherever it runs.
