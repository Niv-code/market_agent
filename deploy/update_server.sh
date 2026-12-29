#!/bin/bash
# Sends new CODE to the server and restarts it. Never copies data: since the move, the live data is on the server.
#   bash deploy/update_server.sh            (address from deploy/server_host, git-ignored)  or  ... <server-ip>
# Waits until no job is running there, so a restart never cuts a database write.
set -euo pipefail
IP=${1:-$(cut -d@ -f2 "$(dirname "$(readlink -f "$0")")/server_host" 2>/dev/null || true)}; IP=${IP:?usage: update_server.sh <server-ip>}
SSH="ssh -i $HOME/.ssh/market_agent"
cd "$(dirname "$(readlink -f "$0")")/.."
{ git ls-files -z; git ls-files -z --others --exclude-standard; } | rsync -az --from0 --files-from=- -e "$SSH" ./ market@$IP:market_agent/
rsync -az -e "$SSH" .python-version market@$IP:market_agent/
$SSH market@$IP 'cd market_agent && ~/.local/bin/uv sync -q --extra dev'
echo "== waiting for a running job to finish"
# the scheduler's own process id from systemd (pgrep -f would also match this ssh command line); a job = a child process
$SSH root@$IP 'P=$(systemctl show -p MainPID --value market-agent); for i in $(seq 180); do [ "$P" = 0 ] && break; pgrep -P "$P" >/dev/null || break; [ $i = 1 ] && echo "   job running, waiting"; sleep 5; done'
$SSH root@$IP 'systemctl restart market-agent market-agent-app; sleep 6; systemctl is-active market-agent market-agent-app'
