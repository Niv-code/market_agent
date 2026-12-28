"""Strategies for the pipeline sleeves (plan 4.3). The same function makes the backtest and the live trade (plan 4.1).

A strategy gives, for every day, the weights it wants INSIDE its sleeve (0..1 each, sum <= 1; the rest is cash), decided only
from closes up to and including that day. The trade happens at the next close in the backtest, and at the first trading cycle
of the next session in the account. `schedule` says how often it may change its mind: "monthly" (month-end closes) or "daily".
Rules are written in config/candidates.yaml before the test. Universes never overlap the engine's (ownership is by symbol).
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable
import numpy as np
import pandas as pd

@dataclass(frozen=True)
class Strategy:
    id: str
    name: str
    universe: tuple[str, ...]         # tickers it may hold (same symbol on Yahoo and Alpaca)
    needs: tuple[str, ...]            # tickers it reads (signals)
    schedule: str                     # "monthly" | "daily"
    history: Callable[[pd.DataFrame], pd.DataFrame]   # closes -> weights per day (columns = universe)

def _month_ends(idx: pd.DatetimeIndex) -> pd.DatetimeIndex:
    return pd.DatetimeIndex(idx.to_series().groupby(idx.to_period("M")).last())

def _d1(c: pd.DataFrame) -> pd.DataFrame:
    below = c["SPY"] < c["SPY"].rolling(200).mean()
    w = pd.DataFrame(0.0, index=c.index, columns=["SH"]); w["SH"] = below.astype(float)
    w.loc[c["SPY"].rolling(200).mean().isna().to_numpy()] = 0.0
    return w

def _m1(c: pd.DataFrame) -> pd.DataFrame:
    spy = c["SPY"]; up = spy > spy.rolling(200).mean(); drop = spy / spy.shift(5) - 1 < -0.03
    trigger = (up & drop).to_numpy(); hold = np.zeros(len(spy)); left = 0
    for i, t in enumerate(trigger):                 # a trigger starts (or restarts) a 5-day hold
        if t: left = 5
        hold[i] = 1.0 if left > 0 else 0.0; left = max(0, left - 1)
    return pd.DataFrame({"IVV": hold}, index=c.index)

def _t1(c: pd.DataFrame) -> pd.DataFrame:
    """Earn the returns of the first 3 sessions of each month. A decision at close t is traded at close t+1 and earns from
    session t+2 on, so w[t] = 1 when session t+2 is one of the first 3 of its month. Future sessions come from the NYSE
    calendar (known in advance), so the last rows need no future prices."""
    import exchange_calendars as xc
    cal = xc.get_calendar("XNYS"); idx = c.index
    s = cal.sessions_in_range(max(idx[0], cal.first_session), min(idx[-1] + pd.Timedelta(days=20), cal.last_session)).tz_localize(None)
    first3 = pd.Series(1, index=s).groupby(s.to_period("M")).cumsum() <= 3
    ahead = first3.shift(-2).reindex(idx).fillna(False).to_numpy()
    return pd.DataFrame({"VOO": ahead.astype(float)}, index=idx)

def _d2(c: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"DBMF": c["DBMF"].notna().astype(float)}, index=c.index)

REGISTRY: dict[str, Strategy] = {s.id: s for s in (
    Strategy("D1", "הגנה בשוק יורד", ("SH",), ("SPY",), "monthly", _d1),
    Strategy("M1", "קנייה אחרי ירידה חדה", ("IVV",), ("SPY",), "daily", _m1),
    Strategy("T1", "אפקט תחילת החודש", ("VOO",), ("SPY",), "daily", _t1),
    Strategy("D2", "קרן מגמה בחוזים", ("DBMF",), (), "monthly", _d2),
)}

def decisions(s: Strategy, close: pd.DataFrame) -> pd.DataFrame:
    """Weights on the days the strategy may change its mind (all days, or month ends), carried forward between them."""
    w = s.history(close).reindex(columns=list(s.universe)).fillna(0.0)
    if s.schedule == "monthly":
        me = _month_ends(close.index); w.loc[~w.index.isin(me)] = np.nan; w = w.ffill().fillna(0.0)
    return w.clip(0, 1)

def today(s: Strategy, close: pd.DataFrame) -> pd.Series:
    """The live decision: the weights from the last completed close."""
    return decisions(s, close).iloc[-1]
