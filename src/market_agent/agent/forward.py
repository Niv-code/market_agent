"""Forward test of the agent's BUY ideas, exactly as pre-registered in docs/PRE_REGISTRATION_agent_catalyst.md.

Idea return = close of the first session after the idea was sent -> close 10 sessions later, minus SPY over the
same window, minus 0.1% round-trip cost. Control = random S&P 500 stock, same window and cost, 1,000 draws.
"""
from __future__ import annotations
import numpy as np, pandas as pd

HORIZON, COST, N_DRAWS = 10, 0.001, 1000
MIN_IDEAS, MIN_WEEKS = 60, 8
# Ideas that were rule ERRORS, not market views (see Amendments in the pre-registration). Kept in the table, left out of the result.
ERROR_IDEAS = {("TECH", "2026-12-02")}      # proposed after its own takeover was completed (halted, being delisted)

def drop_errors(ideas: pd.DataFrame) -> pd.DataFrame:
    if ideas.empty: return ideas
    key = list(zip(ideas.ticker, pd.to_datetime(ideas.sent_at).dt.strftime("%Y-%m-%d")))
    return ideas[[k not in ERROR_IDEAS for k in key]]

def ensure_tables(con):
    con.execute("""CREATE TABLE IF NOT EXISTS agent_ideas (signal_id VARCHAR PRIMARY KEY, sent_at TIMESTAMP, kind VARCHAR,
        ticker VARCHAR, score DOUBLE, event VARCHAR, reason VARCHAR, title VARCHAR, price DOUBLE, atr DOUBLE,
        shares INTEGER, stop_px DOUBLE, target_px DOUBLE, prompt_version VARCHAR, models VARCHAR)""")
    con.execute("ALTER TABLE agent_ideas ADD COLUMN IF NOT EXISTS params_hash VARCHAR")

def entry_session(sent_at_utc: pd.Timestamp, sessions: pd.DatetimeIndex) -> pd.Timestamp | None:
    """First session whose CLOSE is after the send time (16:00 ET close; later sends use the next session)."""
    t = pd.Timestamp(sent_at_utc).tz_localize("UTC").tz_convert("America/New_York")
    day = t.tz_localize(None).normalize()
    after_close = t.hour >= 16
    cand = sessions[sessions > day] if after_close else sessions[sessions >= day]
    return cand[0] if len(cand) else None

def mature_returns(ideas: pd.DataFrame, C: pd.DataFrame) -> pd.DataFrame:
    """Net market-adjusted 10-session return for each idea whose window is complete."""
    idx = C.index; rows = []
    for r in ideas.itertuples():
        e = entry_session(r.sent_at, idx)
        if e is None or r.ticker not in C.columns: continue
        i = idx.get_loc(e)
        if i + HORIZON >= len(idx): continue
        x = C[r.ticker].iloc[[i, i + HORIZON]].values; s = C["SPY"].iloc[[i, i + HORIZON]].values
        if not np.isfinite(x).all(): continue
        rows.append(dict(signal_id=r.signal_id, ticker=r.ticker, entry=idx[i], exit=idx[i + HORIZON],
                         raw=x[1] / x[0] - 1, spy=s[1] / s[0] - 1, net=(x[1] / x[0] - 1) - (s[1] / s[0] - 1) - COST))
    return pd.DataFrame(rows, columns=["signal_id", "ticker", "entry", "exit", "raw", "spy", "net"])

def control_means(windows: pd.DataFrame, C: pd.DataFrame, stocks: list[str], n=N_DRAWS, seed=0) -> np.ndarray:
    """Mean net return of n random-stock portfolios using the same entry/exit dates as the ideas."""
    rng = np.random.default_rng(seed); idx = C.index
    pos = [(idx.get_loc(a), idx.get_loc(b)) for a, b in zip(windows.entry, windows.exit)]
    R = []
    for i, j in pos:
        rets = (C[stocks].iloc[j] / C[stocks].iloc[i] - 1).dropna().values
        spy = C["SPY"].iloc[j] / C["SPY"].iloc[i] - 1
        R.append(rets - spy - COST)
    return np.array([np.mean([rng.choice(r) for r in R]) for _ in range(n)])

def filtered_control_means(windows: pd.DataFrame, F: dict, C: pd.DataFrame, stocks: list[str], n=N_DRAWS, seed=0) -> np.ndarray:
    """ABLATION control: random stocks that pass the SAME technical/liquidity/regime-free filters on the signal date, with no
    news at all. If the agent cannot beat these, the news adds nothing over technicals."""
    from . import advisor as adv
    from ..backtest import Params
    p = Params(); rng = np.random.default_rng(seed); idx = C.index; R = []
    for a, b in zip(windows.entry, windows.exit):
        i, j = idx.get_loc(a), idx.get_loc(b); d = idx[i - 1]
        g = lambda k: F[k].loc[d].reindex(stocks)
        ok = ((g("price_raw") >= p.min_price) & (g("dollar_vol20") >= p.min_dollar_vol)
              & ~((g("close_vs_sma50") < 0) & (g("close_vs_sma200") < 0))
              & (g("ret_1d") > adv.RET1_MIN) & (g("ret_1d") < adv.RET1_MAX) & (g("rsi14") <= adv.RSI_MAX) & (g("ret_5d") <= adv.RET5_MAX))
        pool = [t for t in stocks if bool(ok.get(t, False))] or stocks
        rets = (C[pool].iloc[j] / C[pool].iloc[i] - 1).dropna().values
        R.append(rets - (C["SPY"].iloc[j] / C["SPY"].iloc[i] - 1) - COST)
    return np.array([np.mean([rng.choice(r) for r in R]) for _ in range(n)])

def evaluate(ideas: pd.DataFrame, C: pd.DataFrame, stocks: list[str], now: pd.Timestamp | None = None, seed=0, F: dict | None = None) -> dict:
    """All four pre-registered criteria. Meaningful only when the sample is complete; otherwise 'not enough data'."""
    now = now or pd.Timestamp.utcnow().tz_localize(None)
    n_err = len(ideas) - len(drop_errors(ideas)); ideas = drop_errors(ideas)
    m = mature_returns(ideas, C)
    out = dict(n_ideas=len(ideas), n_mature=len(m), excluded_errors=n_err)
    out["weeks_running"] = float((now - pd.to_datetime(ideas.sent_at).min()).days / 7) if len(ideas) else 0.0
    out["enough_data"] = bool(len(m) >= MIN_IDEAS and out["weeks_running"] >= MIN_WEEKS)
    if m.empty: return {**out, "verdict": "no mature ideas yet"}
    x = m.net.values; rng = np.random.default_rng(seed)
    boots = np.array([rng.choice(x, len(x)).mean() for _ in range(2000)])
    ctrl = control_means(m, C, stocks, seed=seed)
    by = m.groupby("ticker").net.sum(); tot = by.sum()
    out.update(mean_net=float(x.mean()), ci_low=float(np.percentile(boots, 2.5)), ci_high=float(np.percentile(boots, 97.5)),
               control_p95=float(np.percentile(ctrl, 95)), control_median=float(np.median(ctrl)),
               hit_rate=float((x > 0).mean()), max_stock_share=float(by.max() / tot) if tot > 0 else float("nan"))
    if F is not None:                      # informational (not a pass criterion): does news beat technicals alone?
        ab = filtered_control_means(m, F, C, stocks, seed=seed)
        out.update(ablation_p95=float(np.percentile(ab, 95)), ablation_median=float(np.median(ab)),
                   news_beats_technicals_alone=bool(out["mean_net"] > np.percentile(ab, 95)))
    out["c2_ci_above_zero"] = out["mean_net"] > 0 and out["ci_low"] > 0
    out["c3_beats_control"] = out["mean_net"] > out["control_p95"]
    out["c4_hit_and_concentration"] = out["hit_rate"] > 0.5 and tot > 0 and out["max_stock_share"] <= 0.10
    out["verdict"] = ("NOT ENOUGH DATA YET (criteria shown are provisional, do not act on them)" if not out["enough_data"] else
                      ("PASS" if out["c2_ci_above_zero"] and out["c3_beats_control"] and out["c4_hit_and_concentration"] else "FAIL"))
    return out
