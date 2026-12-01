"""Download daily prices ONLY if the database is behind (e.g. the post-close run was missed because the PC slept).
    .venv/bin/python scripts/refresh_prices.py
Sends nothing. Exit code 1 if the data is still behind afterwards.
"""
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd, yaml, exchange_calendars as xc
from market_agent import catchup as cu
from market_agent.db import connect
from market_agent.ingest import prices

ROOT = Path(__file__).resolve().parents[1]

def newest() -> pd.Timestamp:
    c = connect(); d = c.execute("SELECT max(trade_date) FROM prices_daily WHERE market='US' AND ticker='SPY'").fetchone()[0]; c.close()
    return pd.Timestamp(d)

want = cu.expected_last_session(xc.get_calendar("XNYS"), datetime.now(ZoneInfo("America/New_York")))
have = newest()
if have >= want:
    print(f"prices are up to date ({have.date()})"); sys.exit(0)
c = connect(); tickers = sorted(r[0] for r in c.execute("SELECT DISTINCT ticker FROM universe WHERE market='US'").fetchall()); c.close()
bm = yaml.safe_load((ROOT / "config/benchmarks.yaml").read_text())
start = str((have - pd.Timedelta(days=10)).date())
bars = prices.ingest("IDX", bm["IDX"], start) + prices.ingest("US", sorted(set(bm["US"]) | set(tickers)), start)
now_have = newest()
print(f"prices were behind ({have.date()}, expected {want.date()}): {bars} bars loaded, newest now {now_have.date()}")
sys.exit(0 if now_have >= want else 1)
