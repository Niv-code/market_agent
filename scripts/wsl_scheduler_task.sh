#!/bin/bash
# Started by Windows Task Scheduler at logon. Runs in the foreground so WSL stays alive; skips if one is already running.
cd "$(dirname "$(readlink -f "$0")")/.." || exit 1      # project root, wherever it lives
[ -f data/MOVED_TO_SERVER ] && exit 0                     # the system runs on the server now; never start a second copy here
pgrep -f "scripts/scheduler.py" > /dev/null && exit 0
exec .venv/bin/python scripts/scheduler.py >> logs/scheduler.out 2>&1
