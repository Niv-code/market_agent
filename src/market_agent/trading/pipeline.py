"""Pipeline test (plan 4.3): one candidate strategy on history, judged by the fixed criteria in docs/PIPELINE.md."""
from __future__ import annotations
import numpy as np
import pandas as pd
from . import book, engine, strategies

SHARE, ENGINE, START = 0.05, book.CAPS["engine"], "2016-01-01"

def sleeve_backtest(s: strategies.Strategy, close: pd.DataFrame, cash_ret: pd.Series, cost=0.0005, crypto_cost=0.0025) -> pd.Series:
    """Daily returns of the sleeve alone, held in units: a decision at close t is traded at close t+1 (only when it changes,
    and at every month end for monthly strategies), weights drift in between, costs on every trade."""
    close = engine.sessions(close); idx = close.index
    D = strategies.decisions(s, close); U = list(s.universe)
    ret = close[U].pct_change(fill_method=None).fillna(0).to_numpy()
    fee = np.array([crypto_cost if u in book.CRYPTO else cost for u in U])
    me = set(strategies._month_ends(idx)); cash_r = cash_ret.reindex(idx).fillna(0).to_numpy()
    v, cash, last, eq = np.zeros(len(U)), 1.0, None, []
    Dn = D.to_numpy()
    for t in range(len(idx)):
        v = v * (1 + ret[t]); cash *= 1 + cash_r[t]; e = v.sum() + cash
        if t >= 1:
            want = Dn[t - 1]
            if last is None or not np.allclose(want, last) or (s.schedule == "monthly" and idx[t - 1] in me):
                target = want * e; c = (np.abs(target - v) * fee).sum(); v = target; cash = e - v.sum() - c; last = want
        eq.append(v.sum() + cash)
    return pd.Series(eq, index=idx).pct_change().fillna(0)

def cagr(r: pd.Series) -> float:
    e = (1 + r).cumprod(); return float(e.iloc[-1] ** (252 / len(r)) - 1) if len(r) else float("nan")

def maxdd(r: pd.Series) -> float:
    e = (1 + r).cumprod(); return float((e / e.cummax() - 1).min())

def judge(own: pd.Series, eng: pd.Series, cash: pd.Series, start: str = START) -> dict:
    """The four fixed criteria. All series are daily returns on the same trading days."""
    own, eng, cash = (x[x.index >= start] for x in (own, eng, cash))
    base = ENGINE * eng + (1 - ENGINE) * cash
    acct = ENGINE * eng + SHARE * own + (1 - ENGINE - SHARE) * cash
    yearly = own.groupby(own.index.year).apply(lambda x: (1 + x).prod() - 1)
    best = yearly.idxmax(); no_best = own[own.index.year != best]; cash_nb = cash[cash.index.year != best]
    since22 = own.index >= "2022-01-01"
    m = dict(start=str(own.index[0].date()), own=cagr(own), cash=cagr(cash), own_dd=maxdd(own),
             acct=cagr(acct), base=cagr(base), acct_dd=maxdd(acct), base_dd=maxdd(base),
             own22=cagr(own[since22]), cash22=cagr(cash[since22]), best_year=int(best), own_nb=cagr(no_best), cash_nb=cagr(cash_nb),
             yearly={int(y): round(float(x), 4) for y, x in yearly.items()})
    m["checks"] = {"1 beats cash by 2 pts": m["own"] >= m["cash"] + 0.02,
                   "2 helps the account": m["acct"] >= m["base"] + 0.001 and m["acct_dd"] >= m["base_dd"] - 0.005,
                   "3 works since 2022": m["own22"] > m["cash22"],
                   "4 not one lucky year": m["own_nb"] > m["cash_nb"]}
    m["passed"] = all(m["checks"].values())
    return m
