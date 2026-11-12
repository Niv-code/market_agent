"""    .venv/bin/python scripts/build_features.py"""
import time
from market_agent.db import connect
from market_agent import features as ft
t = time.time(); con = connect()
P = ft.load_prices(con); sector = ft.load_sector_map(con)
stocks = sorted(c for c in P["C"].columns if c in sector)
F = ft.compute(P, stocks, sector)
n = ft.save(con, F)
print(f"{len(stocks)} stocks, {len(F)} features, {n:,} rows -> table `features` ({time.time()-t:.0f}s)")
