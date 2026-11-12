"""    .venv/bin/python scripts/run_backtest.py            # tune + validation only
       .venv/bin/python scripts/run_backtest.py --holdout   # ONE-TIME final test: unlocks 2025+
"""
import argparse, pandas as pd
from pathlib import Path
from market_agent.db import connect
from market_agent import features as ft, backtest as bt

ap = argparse.ArgumentParser(); ap.add_argument("--holdout", action="store_true")
a = ap.parse_args()
p = bt.Params(end="2100-01-01" if a.holdout else "2024-12-31")
periods = bt.PERIODS if a.holdout else {k: v for k, v in bt.PERIODS.items() if "HOLDOUT" not in k}

con = connect(); P = ft.load_prices(con); sector = ft.load_sector_map(con)
stocks = sorted(c for c in P["C"].columns if c in sector)
F = ft.compute(P, stocks, sector)
out = Path("data/backtests"); out.mkdir(parents=True, exist_ok=True)
pd.set_option("display.width", 200); pd.set_option("display.float_format", "{:.2f}".format)

results = {}
for name in ["trend_momentum", "breakout55", "pullback"]:
    eq, tr, _ = bt.run_swing(P, F, stocks, name, p); results[name] = (eq, tr)
eq, tr, turn = bt.run_long_term(P, F, stocks, p); results["long_term_momentum"] = (eq, tr)
spy = P["C"]["SPY"].loc[eq.index[0]:eq.index[-1]]
spy = spy / spy.iloc[0] * p.capital

for name, (eq, tr) in results.items():
    print(f"\n=== {name} ==="); print(bt.by_period(eq, tr, periods).to_string())
    eq.to_csv(out / f"equity_{name}.csv"); tr.to_csv(out / f"trades_{name}.csv", index=False)
print("\n=== BENCHMARK buy&hold SPY ==="); print(bt.by_period(spy, None, periods).to_string())
print(f"\nlong-term annual turnover ~{turn:.1f}x | variants tried: 4 (counted for overfitting)")
print("period used:", p.start, "->", "latest" if a.holdout else p.end)
