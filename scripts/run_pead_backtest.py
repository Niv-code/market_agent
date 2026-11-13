"""Tradable post-earnings-drift backtest (pre-set rule, no tuning). 2025+ stays locked.
Rule: at the close of the earnings-reaction day E0, if z0 >= trailing-365d 80th percentile of z0
(prior events only) -> buy at next open; 2 ATR stop / 4 ATR target / 10-day max hold; 1% risk/trade.
Controls: (a) same event days, RANDOM pick among all earnings events; (b) SPY; (c) earlier rule baselines.
    .venv/bin/python scripts/run_pead_backtest.py
"""
import numpy as np, pandas as pd
from dataclasses import replace
from market_agent.db import connect
from market_agent import features as ft, backtest as bt, events as evs

PER = {"2016-22": ("2016-01-01", "2022-12-31"), "2023-24": ("2023-01-01", "2024-12-31"),
       "ALL 2016-24": ("2016-01-01", "2024-12-31")}
pd.set_option("display.width", 220); pd.set_option("display.float_format", "{:.2f}".format)
con = connect(); P = ft.load_prices(con); sector = ft.load_sector_map(con)
stocks = sorted(c for c in P["C"].columns if c in sector); F = ft.compute(P, stocks, sector)
idx = F["atr14"].index
base = bt.Params(start="2016-01-01", end="2024-12-31")

E = evs.pit_flag(evs.reactions(con, P))
E = E[(E.e0 <= "2024-12-31")]
print(f"events {len(E)} | with valid PIT threshold {E.thr.notna().sum()} | signals {int(E.signal.sum())} "
      f"({100*E.signal.sum()/E.thr.notna().sum():.1f}% of eligible) | first signal {E[E.signal].e0.min().date()}")

def frames(sel, score):
    s = pd.DataFrame(False, index=idx, columns=stocks); sc = pd.DataFrame(np.nan, index=idx, columns=stocks)
    for r, v in zip(sel.itertuples(), score):
        s.loc[r.e0, r.ticker] = True; sc.loc[r.e0, r.ticker] = v
    return s, sc

elig = E[E.thr.notna()]
rng = np.random.default_rng(0)
runs = {}
sel = elig[elig.signal]; custom = frames(sel, sel.z0.values)
runs["PEAD top-20% reaction (primary)"] = bt.run_swing(P, F, stocks, "pead", replace(base, regime_filter=False), custom)[:2]
runs["PEAD + SPY>200dma filter"] = bt.run_swing(P, F, stocks, "pead", base, custom)[:2]
ctl = frames(elig, rng.random(len(elig)))
runs["CONTROL: random earnings events"] = bt.run_swing(P, F, stocks, "ctl", replace(base, regime_filter=False), ctl)[:2]
for bps in (10, 20):
    runs[f"PEAD primary @ {bps}bps/side costs"] = bt.run_swing(P, F, stocks, "pead", replace(base, regime_filter=False, cost_bps=bps), custom)[:2]
for nm in ["trend_momentum", "breakout55"]:
    runs[f"{nm} (earlier rules)"] = bt.run_swing(P, F, stocks, nm, base)[:2]
spyc = P["C"]["SPY"]; first_eq = runs["PEAD top-20% reaction (primary)"][0]
spy = spyc.loc[first_eq.index[0]:first_eq.index[-1]]; spy = spy / spy.iloc[0] * base.capital
runs["BUY & HOLD SPY"] = (spy, None)

rows = []
sr = spy.pct_change()
for n, (e, t) in runs.items():
    m = bt.by_period(e, t, PER)
    for per, r in m.iterrows():
        rows.append(dict(strategy=n, period=per, CAGR=r["CAGR_%"], vol=r["vol_%"], sharpe=r["sharpe"], maxDD=r["maxDD_%"],
                         trades=r.get("trades", np.nan), hit=r.get("hit_%", np.nan), avg_R=r.get("avg_R", np.nan)))
out = pd.DataFrame(rows)
for per in PER:
    print(f"\n=== {per} ==="); print(out[out.period == per].drop(columns="period").set_index("strategy").to_string())

# alpha/beta vs SPY (daily), full period
print("\n=== alpha / beta vs SPY (daily returns, 2016-24) ===")
for n in ["PEAD top-20% reaction (primary)", "CONTROL: random earnings events", "trend_momentum (earlier rules)"]:
    e = runs[n][0].pct_change().dropna(); x = sr.reindex(e.index).dropna(); e = e.reindex(x.index)
    b, a = np.polyfit(x.values, e.values, 1)
    res = e.values - (a + b * x.values); t_a = a / (res.std() / np.sqrt(len(res)))
    print(f"{n:42s} beta {b:.2f} | alpha {100*a*252:5.2f}%/yr (t={t_a:.2f}) | corr {np.corrcoef(x, e)[0,1]:.2f}")
tr = runs["PEAD top-20% reaction (primary)"][1]
print("\nprimary exits:", tr.reason.value_counts().to_dict(), "| avg R by reason:", tr.groupby("reason").r.mean().round(2).to_dict(),
      "| avg hold days:", round(tr.days.mean(), 1))
pd.DataFrame(tr).to_csv("data/backtests/trades_pead.csv", index=False)
runs["PEAD top-20% reaction (primary)"][0].to_csv("data/backtests/equity_pead.csv")
