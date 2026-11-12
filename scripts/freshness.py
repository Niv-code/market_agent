"""    .venv/bin/python scripts/freshness.py   (exit code 1 if anything is stale)"""
import sys, pandas as pd
from market_agent.db import connect
from market_agent.text import health
pd.set_option("display.width", 200)
r = health.report(connect()); print(r.to_string(index=False))
bad = r[~r.status.isin(["OK"])]
sys.exit(1 if len(bad) else 0)
