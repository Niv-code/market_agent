#!/bin/bash
# Moves the running system from this PC to the server. Run ON THE PC, from the project folder:
#   bash deploy/move_to_server.sh <server-ip>            # first time: also prepares the server (setup_vps.sh)
#   bash deploy/move_to_server.sh <server-ip> --no-setup # later: copy code and data again
# Uses the SSH key ~/.ssh/market_agent (its .pub part is what you paste into Hetzner when creating the server).
#
# Order matters: the PC scheduler is stopped FIRST, so the database is not copied in the middle of a write and the PC and
# the server never trade at the same time. Secrets (.env) go straight over SSH, never through chat or git.
set -euo pipefail
IP=${1:?usage: move_to_server.sh <server-ip> [--no-setup]}
KEY=~/.ssh/market_agent
SSH="ssh -i $KEY -o StrictHostKeyChecking=accept-new"
cd "$(dirname "$(readlink -f "$0")")/.."
if [ -f data/MOVED_TO_SERVER ]; then         # the data on this PC is old now; copying it would overwrite the live data
  echo "Already moved: the live data is on the server. For new code use: bash deploy/update_server.sh $IP"; exit 1
fi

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
# the phone app's own files on the server (login key, push key, the phone's notification sign-up) are never overwritten;
# the PC's messages are merged into the server's inbox instead
rsync -az -e "$SSH" --exclude 'backups/' --exclude '*.wal' --exclude 'inbox.sqlite*' --exclude 'app_secret' --exclude 'vapid_private.pem' \
  data/ market@$IP:market_agent/data/
if [ -f data/inbox.sqlite ]; then
  rsync -az -e "$SSH" data/inbox.sqlite market@$IP:/tmp/inbox_pc.sqlite
  $SSH market@$IP 'cd market_agent && .venv/bin/python -c "
import sqlite3; from market_agent import inbox; c = inbox._con(); c.execute(\"ATTACH \x27/tmp/inbox_pc.sqlite\x27 AS pc\")
c.execute(\"INSERT INTO messages (ts, text, urgent) SELECT ts, text, urgent FROM pc.messages WHERE ts NOT IN (SELECT ts FROM messages)\")
c.commit(); print(\"inbox merged\")" && rm -f /tmp/inbox_pc.sqlite'
fi
[ -f config/holdings.yaml ] && rsync -az -e "$SSH" config/holdings.yaml market@$IP:market_agent/config/ || true
[ -f logs/scheduler.out ] && rsync -az -e "$SSH" logs/scheduler.out market@$IP:market_agent/logs/ || true     # uptime history
$SSH market@$IP 'chmod 600 market_agent/.env; mkdir -p market_agent/logs market_agent/reports; cd market_agent && ~/.local/bin/uv sync -q --extra dev'

echo "== this PC stops for good: no trading, no agent messages, no restart by the Windows keep-alive task"
touch data/MOVED_TO_SERVER; rm -f data/AUTO_TRADING data/AGENT_ENABLED
/mnt/c/Windows/System32/schtasks.exe /Change /TN MarketAgentSchedulerKeepAlive /DISABLE >/dev/null 2>&1 && echo "   Windows keep-alive task disabled" || echo "   could not disable the Windows keep-alive task (the guard file still blocks it)"

echo "== tests on the server, with the real data, before anything starts"
$SSH market@$IP 'cd market_agent && timeout 600 .venv/bin/python -m pytest -q tests 2>&1 | tail -1'

echo "== starting the system on the server"
$SSH root@$IP 'systemctl restart market-agent market-agent-app; sleep 8; systemctl --no-pager --lines=3 status market-agent market-agent-app | grep -E "Active|●"'

echo
echo "Done. The PC no longer runs the system (data/MOVED_TO_SERVER blocks it; delete that file only to move back)."
echo "Server log:  $SSH market@$IP 'tail -f market_agent/logs/scheduler.out'   (systemd: journalctl -u market-agent -f)"
