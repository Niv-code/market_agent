#!/bin/bash
# Started by Windows Task Scheduler at logon. Runs in the foreground so WSL stays alive; skips if one is already running.
cd /home/niv/market_agent || exit 1
pgrep -f "scripts/scheduler.py" > /dev/null && exit 0
exec .venv/bin/python scripts/scheduler.py >> logs/scheduler.out 2>&1
