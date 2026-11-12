"""Long-only, event-driven backtests on daily bars.

Timing rules (no lookahead):
  * signal is read from features at the CLOSE of day i
  * entry fills at the OPEN of day i+1 (+slippage)
  * stops/targets are checked against day highs/lows; if stop and target both
    fall inside one bar the STOP is assumed to hit first (conservative);
    gaps through a stop fill at the open, not at the stop
Position size = risk_pct * equity / (entry - stop), capped at max_pos_pct of equity.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import numpy as np, pandas as pd

PERIODS = {"train 2016-22": ("2016-01-01", "2022-12-31"),
           "validate 23-24": ("2023-01-01", "2024-12-31"),
           "HOLDOUT 2025+": ("2025-01-01", "2100-01-01")}

@dataclass
class Params:
    capital: float = 100_000.0
    risk_pct: float = 0.01          # 1% of equity risked per trade
    max_pos_pct: float = 0.10       # no position > 10% of equity
    max_positions: int = 10
    atr_stop: float = 2.0
    atr_target: float = 4.0
    max_hold: int = 10              # trading days (~2 weeks)
    cost_bps: float = 5.0           # slippage per side
    min_price: float = 10.0
    min_dollar_vol: float = 20e6
    regime_filter: bool = True      # swing entries only when SPY > 200dma
    start: str = "2016-01-01"
    end: str = "2024-12-31"
    lt_positions: int = 25          # long-term momentum basket size

def _sig_swing(F, name, liquid):
    reg = (F["spy_above_200"] == 1)
    base = liquid & (F["close_vs_sma200"] > 0)
    if name == "trend_momentum":
        s = base & (F["close_vs_sma50"] > 0) & (F["rs_rank_63d"] >= 0.8) & (F["adx14"] > 20)
        score = F["rs_rank_63d"]
    elif name == "breakout55":
        s = base & (F["breakout55"] == 1) & (F["rel_volume20"] > 1.5)
        score = F["rel_volume20"]
    elif name == "pullback":
        s = base & (F["rsi14"] < 35) & (F["sma50_slope10"] > 0)
        score = -F["rsi14"]
    else:
        raise ValueError(name)
    return s, score, reg

def run_swing(P, F, stocks, name, p: Params, custom=None):
    """custom=(signal_df, score_df) replaces the built-in rule signals (used for ML models)."""
    idx = F["close_vs_sma200"].index
    O, H, L, C = (P[k][stocks].reindex(idx) for k in "OHLC")
    liquid = (F["price_raw"] >= p.min_price) & (F["dollar_vol20"] >= p.min_dollar_vol)
    if custom is None:
        sig, score, reg = _sig_swing(F, name, liquid)
        if p.regime_filter: sig = sig & reg
    else:
        sig = custom[0].reindex(index=idx, columns=stocks).fillna(False).astype(bool) & liquid
        score = custom[1].reindex(index=idx, columns=stocks)
        if p.regime_filter: sig = sig & (F["spy_above_200"] == 1)
    sig, score, atr = sig.values, score.values, F["atr14"].values
    o, h, l, c = O.values, H.values, L.values, C.ffill().values
    c_raw = C.values
    cost = p.cost_bps / 1e4
    cash, pos, trades, eq = p.capital, {}, [], []
    pending = []                     # (ticker_idx, atr) to enter at today's open
    dates = idx[(idx >= p.start) & (idx <= p.end)]
    first = idx.get_loc(dates[0])
    for i in range(first, idx.get_loc(dates[-1]) + 1):
        # 1) entries at today's open, sized from yesterday's close equity
        prev_eq = eq[-1] if eq else p.capital
        for j, a in pending:
            if j in pos or len(pos) >= p.max_positions or np.isnan(o[i, j]) or a <= 0: continue
            entry = o[i, j] * (1 + cost)
            stop, target = entry - p.atr_stop * a, entry + p.atr_target * a
            risk_per_share = entry - stop
            sh = min(p.risk_pct * prev_eq / risk_per_share, p.max_pos_pct * prev_eq / entry, cash / entry)
            if sh <= 0: continue
            cash -= sh * entry
            pos[j] = dict(sh=sh, entry=entry, stop=stop, target=target, i0=i, risk=sh * risk_per_share)
        pending = []
        # 2) exits against today's bar
        for j in list(pos):
            q = pos[j]
            if np.isnan(h[i, j]): continue
            px = reason = None
            if l[i, j] <= q["stop"]:
                px, reason = min(o[i, j], q["stop"]), "stop"
            elif h[i, j] >= q["target"]:
                px, reason = max(o[i, j], q["target"]), "target"
            elif i - q["i0"] >= p.max_hold:
                px, reason = c[i, j], "time"
            if px is not None:
                px *= (1 - cost); cash += q["sh"] * px
                pnl = q["sh"] * (px - q["entry"])
                trades.append(dict(strategy=name, ticker=stocks[j], entry_date=idx[q["i0"]], exit_date=idx[i],
                                   entry=q["entry"], exit=px, shares=q["sh"], pnl=pnl, r=pnl / q["risk"],
                                   days=i - q["i0"], reason=reason))
                del pos[j]
        # 3) mark to market
        eq.append(cash + sum(q["sh"] * c[i, j] for j, q in pos.items()))
        # 4) signals at today's close -> orders for tomorrow's open
        if i + 1 < len(idx):
            cand = np.where(sig[i] & ~np.isnan(score[i]) & ~np.isnan(atr[i]))[0]
            cand = [j for j in cand[np.argsort(-score[i][cand])] if j not in pos]
            pending = [(j, atr[i, j]) for j in cand[: max(p.max_positions - len(pos), 0)]]
    s = pd.Series(eq, index=idx[first:first + len(eq)], name=name)
    return s, pd.DataFrame(trades), None

def run_long_term(P, F, stocks, p: Params):
    """Monthly-rebalanced equal-weight basket of the strongest 12-1 momentum stocks above their 200dma."""
    idx = F["mom_12_1"].index
    O, C = P["O"][stocks].reindex(idx).values, P["C"][stocks].reindex(idx).ffill().values
    liquid = ((F["price_raw"] >= p.min_price) & (F["dollar_vol20"] >= p.min_dollar_vol)).values
    elig = liquid & (F["close_vs_sma200"].values > 0)
    mom = F["mom_12_1"].values
    cost = p.cost_bps / 1e4
    cash, sh, eq = p.capital, np.zeros(len(stocks)), []
    dates = idx[(idx >= p.start) & (idx <= p.end)]
    first = idx.get_loc(dates[0]); month = idx.month
    turnover = 0.0; eqpath = []
    for i in range(first, idx.get_loc(dates[-1]) + 1):
        if i > 0 and month[i] != month[i - 1]:          # first trading day of a month
            m = np.where(elig[i - 1], mom[i - 1], np.nan)
            order = np.argsort(-np.nan_to_num(m, nan=-9e9))[: p.lt_positions]
            order = [j for j in order if not np.isnan(m[j]) and not np.isnan(O[i, j])]
            val = cash + np.nansum(sh * np.where(np.isnan(O[i]), C[i], O[i]))
            tgt = np.zeros(len(stocks))
            for j in order: tgt[j] = val / len(order) / O[i, j]
            for j in np.where((sh != 0) | (tgt != 0))[0]:
                px = O[i, j] if not np.isnan(O[i, j]) else C[i, j]
                d = tgt[j] - sh[j]
                if abs(d) < 1e-9: continue
                fill = px * (1 + cost) if d > 0 else px * (1 - cost)
                cash -= d * fill; turnover += abs(d) * px; sh[j] = tgt[j]
        eq.append(cash + np.nansum(sh * C[i]))
    s = pd.Series(eq, index=idx[first:first + len(eq)], name="long_term_momentum")
    years = len(s) / 252
    return s, pd.DataFrame(), turnover / s.mean() / years   # one-way notional / avg equity / yr

# ------------------------------------------------------------------ metrics
def metrics(eq: pd.Series, trades: pd.DataFrame | None = None) -> dict:
    r = eq.pct_change().dropna()
    if len(r) < 20: return {}
    years = len(r) / 252
    dd = (eq / eq.cummax() - 1).min()
    down = r[r < 0].std()
    m = {"total_ret_%": 100 * (eq.iloc[-1] / eq.iloc[0] - 1),
         "CAGR_%": 100 * ((eq.iloc[-1] / eq.iloc[0]) ** (1 / years) - 1),
         "vol_%": 100 * r.std() * np.sqrt(252),
         "sharpe": r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else np.nan,
         "sortino": r.mean() / down * np.sqrt(252) if down and down > 0 else np.nan,
         "maxDD_%": 100 * dd}
    if trades is not None and len(trades):
        w, lo = trades[trades.pnl > 0], trades[trades.pnl <= 0]
        m.update({"trades": len(trades), "hit_%": 100 * len(w) / len(trades),
                  "avg_win/avg_loss": (w.pnl.mean() / -lo.pnl.mean()) if len(lo) and len(w) else np.nan,
                  "avg_R": trades.r.mean(), "avg_days": trades.days.mean()})
    return m

def by_period(eq: pd.Series, trades: pd.DataFrame | None, periods=PERIODS) -> pd.DataFrame:
    rows = {}
    for k, (a, b) in periods.items():
        e = eq.loc[a:b]
        t = trades[(trades.exit_date >= a) & (trades.exit_date <= b)] if trades is not None and len(trades) else None
        m = metrics(e, t)
        if m: rows[k] = m
    return pd.DataFrame(rows).T
