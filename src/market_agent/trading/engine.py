"""The market engine: each month hold the strongest markets that are in an uptrend, the rest in cash.

Rule (fixed 2026-12-26, before it trades; the same function drives the backtest and live trading):
  momentum = mean of the 3, 6 and 12-month returns (63, 126, 252 trading days)
  eligible = momentum > 0 AND close above its 200-day average
  hold the top 6 eligible, 1/6 of the engine each; empty slots stay in cash (BOXX)
  crypto (BTC, ETH) together never above 15% of the account; the excess stays in cash
Backtest 2016-2026 with the same rule (43 ETFs + BTC/ETH, monthly, 0.05%/side, crypto 0.25%/side): ~20%/yr, max drawdown -40%;
without crypto ~9.5%/yr, -24%. Past results, not a promise.
"""
from __future__ import annotations
import numpy as np
import pandas as pd
from . import book

TOP = 6
LOOKBACKS = (63, 126, 252)

def universe() -> list[str]:
    return sorted(book.ENGINE_ETFS) + sorted(book.CRYPTO)

def sessions(close: pd.DataFrame) -> pd.DataFrame:
    """Only US trading days. Crypto trades every day, so a table with BTC has 365 rows a year; on it '63 days' would be two
    months, not three, and the 200-day average would be too short. Bug found by task 4.1 on 2026-12-28, before the first trade."""
    if close.empty: return close
    days = _nyse_days(close.index.min(), close.index.max())
    return close[close.index.normalize().isin(days)]

def _nyse_days(start, end) -> pd.DatetimeIndex:
    """The New York Stock Exchange calendar (weekends and holidays removed), whatever was filled into the table."""
    import exchange_calendars as xc
    cal = xc.get_calendar("XNYS")
    lo, hi = max(pd.Timestamp(start).normalize(), cal.first_session), min(pd.Timestamp(end).normalize(), cal.last_session)
    return cal.sessions_in_range(lo, hi).tz_localize(None) if lo <= hi else pd.DatetimeIndex([])

def momentum(close: pd.DataFrame) -> pd.DataFrame:
    return sum(close.pct_change(n, fill_method=None) for n in LOOKBACKS) / len(LOOKBACKS)

def target_weights(close: pd.DataFrame, top: int = TOP) -> pd.Series:
    """Weights inside the engine (sum <= 1) from the LAST row of daily closes. Assets with too little history are skipped."""
    close = sessions(close)
    m = momentum(close).iloc[-1]
    above = close.iloc[-1] > close.rolling(200).mean().iloc[-1]
    ok = m[(m > 0) & above].dropna().sort_values(ascending=False)
    w = pd.Series(0.0, index=close.columns)
    w[ok.index[:top]] = 1.0 / top
    return w

def cap_crypto(w: pd.Series, engine_frac: float = book.CAPS["engine"], crypto_cap: float = book.CAPS["crypto"]) -> pd.Series:
    """Scale crypto down so it is at most crypto_cap of the whole account. The cut part stays in cash."""
    c = [t for t in w.index if t in book.CRYPTO]
    tot = w[c].sum() * engine_frac
    if tot > crypto_cap:
        w = w.copy(); w[c] *= crypto_cap / tot
    return w

def targets_usd(close: pd.DataFrame, equity: float) -> dict:
    """Dollar target per order symbol (BTC-USD -> BTC/USD)."""
    w = cap_crypto(target_weights(close))
    return {book.order_symbol(t): float(x * book.CAPS["engine"] * equity) for t, x in w.items() if x > 0}

def plan(targets: dict, held: dict, band: float) -> tuple[list, list]:
    """(sells, buys) as (symbol, usd, full_exit). A position is changed only when it is more than `band` dollars off target,
    so small price drift does not cause trades. Engine holdings not in the target are sold in full."""
    sells, buys = [], []
    cur = {s: h["value"] for s, h in held.items() if h["sleeve"] == "engine"}
    for s, v in cur.items():
        key = next((t for t in targets if book.norm(t) == book.norm(s)), None)
        if key is None: sells.append((s, v, True))
        elif v - targets[key] > band: sells.append((s, v - targets[key], False))
    for t, tgt in targets.items():
        v = next((x for s, x in cur.items() if book.norm(s) == book.norm(t)), 0.0)
        if tgt - v > band: buys.append((t, tgt - v, False))
    return sells, buys

def fetch_closes(period: str = "2y") -> pd.DataFrame:
    """Daily closes (dividend-adjusted) up to the LAST COMPLETED day, from Yahoo. Today's unfinished bar is dropped."""
    import yfinance as yf
    px = yf.download(universe(), period=period, auto_adjust=True, progress=False)["Close"]
    today = pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(None)
    px = px[px.index < today]
    return sessions(px).ffill(limit=3)

def backtest(close: pd.DataFrame, cash_ret: pd.Series, cost=0.0005, crypto_cost=0.0025) -> pd.Series:
    """Daily returns of the rule, rebalanced at each month end and traded on the NEXT close. Same functions as live."""
    close = sessions(close)
    ret = close.pct_change(fill_method=None)
    month_ends = close.index.to_series().groupby(close.index.to_period("M")).last()
    W = pd.DataFrame(0.0, index=close.index, columns=close.columns)
    for d in month_ends:
        hist = close.loc[:d]
        if len(hist) > 252: W.loc[d] = cap_crypto(target_weights(hist))
    W.loc[~W.index.isin(month_ends)] = np.nan
    W = W.ffill().fillna(0.0)
    H = W.shift(2).fillna(0.0)
    c = np.array([crypto_cost if t in book.CRYPTO else cost for t in close.columns])
    return (H * ret.fillna(0)).sum(axis=1) + (1 - H.sum(axis=1)) * cash_ret.reindex(close.index).fillna(0) \
        - (H.diff().abs() * c).sum(axis=1).fillna(0)
