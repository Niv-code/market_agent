#!/usr/bin/env bash
# Pull the server's data to this laptop: the off-server copy that replaces Hetzner Backups.
# Read-only on the server (it only makes consistent copies of the small SQLite files inside data/backups/pull/).
# Keeps the newest 3 daily database backups here. The Windows task MarketAgentPullBackup runs it once a day (and on the next
# logon when the laptop was off) with --log. Manual run:  deploy/pull_backup.sh
set -euo pipefail
# The server address lives in deploy/server_host (git-ignored, one line: market@<ip>), so it is never uploaded.
HOST=${HOST:-$(cat "$(dirname "$0")/server_host" 2>/dev/null || true)}; KEY=${KEY:-$HOME/.ssh/market_agent}
[ -n "$HOST" ] || { echo "no server: put market@<ip> in deploy/server_host or set HOST"; exit 1; }
DEST=${DEST:-$HOME/market_agent_server_backups}; KEEP=3
SSH="ssh -i $KEY -o BatchMode=yes -o ConnectTimeout=20"
if [ "${1:-}" = "--log" ]; then mkdir -p "$(dirname "$0")/../logs"; exec >> "$(dirname "$0")/../logs/pull_backup.log" 2>&1; QUIET=1; fi
mkdir -p "$DEST/db" "$DEST/small"
echo "$(date '+%F %T') pull from $HOST"

# 1. consistent copies of the live SQLite files and the state files (safe while the services run)
$SSH "$HOST" 'cd market_agent && mkdir -p data/backups/pull && .venv/bin/python -c "
import sqlite3, shutil, pathlib
out = pathlib.Path(\"data/backups/pull\")
for n in (\"inbox\", \"agents\"):
    p = pathlib.Path(f\"data/{n}.sqlite\")
    if p.exists():
        s = sqlite3.connect(p); d = sqlite3.connect(out / f\"{n}.sqlite\"); s.backup(d); d.close(); s.close()
for f in (\"trading_state.json\", \"job_state.json\", \"AUTO_TRADING\", \"AGENT_ENABLED\"):
    if (pathlib.Path(\"data\") / f).exists(): shutil.copy(pathlib.Path(\"data\") / f, out / f)
"'
rsync -a $( [ -n "${QUIET:-}" ] || echo --info=stats0 ) -e "$SSH" "$HOST:market_agent/data/backups/pull/" "$DEST/small/"

# 2. the newest daily database backup (written by the server after the close); rsync sends only what changed
LATEST=$($SSH "$HOST" 'ls -1 market_agent/data/backups/market-*.duckdb 2>/dev/null | tail -1' || true)
if [ -n "$LATEST" ]; then
  rsync -a --partial -e "$SSH" "$HOST:$LATEST" "$DEST/db/"
  ls -1 "$DEST"/db/market-*.duckdb | head -n -$KEEP | xargs -r rm -f
  echo "database: $(basename "$LATEST")"
else
  echo "no database backup on the server yet (the first one is written after the close)"
fi
echo "ok -> $DEST"
