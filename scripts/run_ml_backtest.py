"""Economic test of the ML models: trade the top-decile predictions with the SAME rules/costs as the baselines.
    .venv/bin/python scripts/run_ml_backtest.py       (OOS 2018-2024 only; 2025+ stays locked)
"""
import pandas as pd, numpy as np
from dataclasses import replace
from market_agent.db import connect
from market_agent import features as ft, backtest as bt

PER = {"OOS 2018-22": ("2018-01-01", "2022-12-31"), "OOS 2023-24": ("2023-01-01", "2024-12-31")}
pd.set_option("display.width", 200); pd.set_option("display.float_format", "{:.2f}".format)
con = connect(); P = ft.load_prices(con); sector = ft.load_sector_map(con)
stocks = sorted(c for c in P["C"].columns if c in sector); F = ft.compute(P, stocks, sector)
base = bt.Params(start="2018-01-01", end="2024-12-31")

def sig_from(table, model=None, q=0.9):
    d = con.execute(f"SELECT * FROM {table}").df()
    if model: d = d[d.model == model]
    d["trade_date"] = pd.to_datetime(d.trade_date)
    pw = d.pivot(index="trade_date", columns="ticker", values="p")
    return pw.rank(axis=1, pct=True) >= q, pw

runs = {}
for nm, (tab, mdl) in {"ml_lgbm_full": ("ml_predictions", "lightgbm"), "ml_crosssec": ("ml_predictions_cs", None)}.items():
    custom = sig_from(tab, mdl)
    runs[nm + " (no regime filter)"] = bt.run_swing(P, F, stocks, nm, replace(base, regime_filter=False), custom)[:2]
    if nm == "ml_crosssec":
        runs[nm + " (+SPY>200dma filter)"] = bt.run_swing(P, F, stocks, nm, base, custom)[:2]
for nm in ["trend_momentum", "breakout55", "pullback"]:
    runs[f"{nm} (rules, for reference)"] = bt.run_swing(P, F, stocks, nm, base)[:2]
eq, _, _ = bt.run_long_term(P, F, stocks, base); runs["long_term_momentum (rules)"] = (eq, None)
spy = P["C"]["SPY"].loc[eq.index[0]:eq.index[-1]]; spy = spy / spy.iloc[0] * base.capital
runs["BUY & HOLD SPY"] = (spy, None)

rows = []
for n, (e, t) in runs.items():
    m = bt.by_period(e, t, PER)
    for per, r in m.iterrows():
        rows.append(dict(strategy=n, period=per, CAGR=r["CAGR_%"], sharpe=r["sharpe"], maxDD=r["maxDD_%"],
                         trades=r.get("trades", np.nan), avg_R=r.get("avg_R", np.nan), hit=r.get("hit_%", np.nan)))
out = pd.DataFrame(rows)
for per in PER:
    print(f"\n=== {per} ==="); print(out[out.period == per].drop(columns="period").set_index("strategy").to_string())
