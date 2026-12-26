#!/bin/bash
# Moves the running system from this PC to the server. Run ON THE PC, from the project folder:
#   bash deploy/move_to_server.sh <server-ip>            # first time: also prepares the server (setup_vps.sh)
#   bash deploy/move_to_server.sh <server-ip> --no-setup # later: copy code and data again
# Uses the SSH key ~/.ssh/oracle_market_agent (its .pub part is what you paste into Hetzner when creating the server).
#
# Order matters: the PC scheduler is stopped FIRST, so the database is not copied in the middle of a write and the PC and
# the server never trade at the same time. Secrets (.env) go straight over SSH, never through chat or git.
set -euo pipefail
IP=${1:?usage: move_to_server.sh <server-ip> [--no-setup]}
KEY=~/.ssh/oracle_market_agent
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new"
cd "$(dirname "$(readlink -f "$0")")/.."

if [ "${2:-}" != "--no-setup" ]; then
  echo "== preparing the server"
  scp -i $KEY -o StrictHostKeyChecking=accept-new deploy/setup_vps.sh deploy/market-agent.service deploy/market-agent-app.service root@$IP:/root/
  $SSH root@$IP 'bash /root/setup_vps.sh'
fi

echo "== stopping the scheduler on this PC"
pkill -f "scripts/scheduler.py" && sleep 5 || true
pgrep -f "scripts/scheduler.py" && { echo "scheduler still running, stop it first"; exit 1; }
for i in $(seq 120); do                     # a job the scheduler started may still be writing the database: let it finish
  pgrep -af "python scripts/" | grep -qv app_run || break
  [ $i = 1 ] && echo "   waiting for a running job to finish..."; sleep 5
done

echo "== copying code (what git tracks), secrets and data"
git ls-files -z | rsync -az --from0 --files-from=- -e "$SSH" ./ market@$IP:market_agent/
rsync -az -e "$SSH" .env market@$IP:market_agent/.env
rsync -az -e "$SSH" --exclude 'backups/' --exclude '*.wal' data/ market@$IP:market_agent/data/
[ -f config/holdings.yaml ] && rsync -az -e "$SSH" config/holdings.yaml market@$IP:market_agent/config/ || true
$SSH market@$IP 'chmod 600 market_agent/.env; mkdir -p market_agent/logs market_agent/reports; cd market_agent && ~/.local/bin/uv sync -q'

echo "== starting the system on the server"
$SSH root@$IP 'systemctl restart market-agent market-agent-app; sleep 8; systemctl --no-pager --lines=3 status market-agent market-agent-app | grep -E "Active|●"'

echo
echo "Done. The PC no longer runs the system. Remove the Windows start-up file so it does not start again at logon:"
echo "  Start Menu\\Programs\\Startup\\MarketAgentScheduler.vbs"
echo "Server log:  $SSH market@$IP 'tail -f market_agent/logs/scheduler.out'   (systemd: journalctl -u market-agent -f)"
