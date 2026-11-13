"""Daily live pipeline: refresh -> signals -> paper ledger -> reports.

Signal rule (pre-set, from the backtest): at the close of an earnings-reaction day E0, if the stock's
vol-scaled market-adjusted reaction z0 >= 80th percentile of z0 over the PRIOR 365 days -> buy next open;
stop 2 ATR / target 4 ATR / 10-day max hold; risk 1% of equity, max 10% per position, max 10 positions.
The ledger replays the backtester's exit rules on real daily bars (stop wins ties, gaps fill at open).
"""
from __future__ import annotations
import numpy as np, pandas as pd
from datetime import datetime, timezone
from . import features as ft, events as evs
from .backtest import Params

STRATEGY = "earn_reaction_top20"

def ensure_tables(con):
    con.execute("""CREATE TABLE IF NOT EXISTS paper_signals (
        signal_id VARCHAR PRIMARY KEY, signal_date DATE, ticker VARCHAR, strategy VARCHAR,
        z0 DOUBLE, thr DOUBLE, ref_close DOUBLE, atr DOUBLE, shares DOUBLE, risk_usd DOUBLE,
        created_at TIMESTAMP, status VARCHAR, skip_reason VARCHAR,
        entry_date DATE, entry_px DOUBLE, stop_px DOUBLE, target_px DOUBLE,
        exit_date DATE, exit_px DOUBLE, exit_reason VARCHAR, pnl DOUBLE, r_mult DOUBLE,
        alpaca_order_id VARCHAR, updated_at TIMESTAMP)""")

def load_raw(con, tickers) -> dict:
    """Unadjusted-for-dividends OHLC (what you actually trade)."""
    df = con.execute("SELECT ticker, trade_date, open, high, low, close FROM prices_latest "
                     "WHERE ticker IN (SELECT unnest(?))", [list(tickers)]).df()
    df["trade_date"] = pd.to_datetime(df.trade_date)
    return {k: df.pivot(index="trade_date", columns="ticker", values=k).sort_index()
            for k in ["open", "high", "low", "close"]}

# ------------------------------------------------------------------ signals
def generate(con, P, asof, equity: float, slots: int, blocked: set, p: Params | None = None):
    """Evaluate every earnings reaction that happened on the last trading day <= asof."""
    p = p or Params()
    idx = P["C"].index; last = idx[idx <= pd.Timestamp(asof)][-1]
    Pt = {k: v.loc[:last] for k, v in P.items()}
    sector = ft.load_sector_map(con); stocks = [c for c in Pt["C"].columns if c in sector]
    F = ft.compute(Pt, stocks, sector)
    E = evs.pit_flag(evs.reactions(con, Pt, allow_last=True))
    day = E[E.e0 == last].sort_values("z0", ascending=False).copy()
    price, dv = F["price_raw"].loc[last], F["dollar_vol20"].loc[last]
    atr_pct = F["atr14_pct"].loc[last]
    rows = []
    for r in day.itertuples():
        t = r.ticker; px = price.get(t, np.nan); a = atr_pct.get(t, np.nan) * px
        why, status = None, "pending"
        if not np.isfinite(r.thr): why = "no threshold yet (insufficient prior events)"
        elif not r.signal: why = "reaction below top-20% threshold"
        elif not (px >= p.min_price and dv.get(t, 0) >= p.min_dollar_vol): why = "illiquid or price < $10"
        elif not (np.isfinite(a) and a > 0): why = "no ATR"
        elif t in blocked: why = "already held / pending"
        elif slots <= 0: why = "no free position slot (max 10)"
        if why: status = "skipped"
        shares = risk = None
        if status == "pending":
            shares = float(np.floor(min(p.risk_pct * equity / (p.atr_stop * a), p.max_pos_pct * equity / px)))
            if shares < 1: status, why, shares = "skipped", "position size < 1 share", None
            else: risk = shares * p.atr_stop * a; slots -= 1; blocked = blocked | {t}
        rows.append(dict(signal_id=f"{last.date()}:{t}:{STRATEGY}", signal_date=last.date(), ticker=t,
                         strategy=STRATEGY, z0=r.z0, thr=r.thr, ref_close=px, atr=a, shares=shares,
                         risk_usd=risk, status=status, skip_reason=why))
    cols = ['signal_id', 'signal_date', 'ticker', 'strategy', 'z0', 'thr', 'ref_close', 'atr', 'shares', 'risk_usd', 'status', 'skip_reason']
    return last, pd.DataFrame(rows, columns=cols)

# ------------------------------------------------------------------ ledger tracker
def track(sig: pd.DataFrame, raw: dict, p: Params | None = None) -> pd.DataFrame:
    """Replay the backtester's trade rules on real bars for every pending/open signal."""
    p = p or Params(); cost = p.cost_bps / 1e4
    idx = raw["close"].index; out = []
    for r in sig.itertuples():
        if r.status not in ("pending", "open") or r.ticker not in raw["close"].columns: continue
        i_sig = idx.get_loc(pd.Timestamp(r.signal_date)); i0 = i_sig + 1
        if i0 >= len(idx):                       # entry bar not available yet
            continue
        o, h, l, c = (raw[k][r.ticker].values for k in ("open", "high", "low", "close"))
        if not np.isfinite(o[i0]): continue
        entry = o[i0] * (1 + cost); stop, tgt = entry - p.atr_stop * r.atr, entry + p.atr_target * r.atr
        upd = dict(signal_id=r.signal_id, status="open", entry_date=idx[i0].date(), entry_px=entry,
                   stop_px=stop, target_px=tgt, exit_date=None, exit_px=None, exit_reason=None, pnl=None, r_mult=None)
        for i in range(i0, len(idx)):
            if not np.isfinite(h[i]): continue
            px = reason = None
            if l[i] <= stop: px, reason = min(o[i], stop), "stop"
            elif h[i] >= tgt: px, reason = max(o[i], tgt), "target"
            elif i - i0 >= p.max_hold: px, reason = c[i], "time"
            if px is not None:
                px *= (1 - cost); pnl = r.shares * (px - entry)
                upd.update(status="closed", exit_date=idx[i].date(), exit_px=px, exit_reason=reason,
                           pnl=pnl, r_mult=pnl / (r.shares * p.atr_stop * r.atr)); break
        out.append(upd)
    return pd.DataFrame(out)

def save_updates(con, upd: pd.DataFrame):
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for u in upd.to_dict("records"):
        con.execute("""UPDATE paper_signals SET status=?, entry_date=?, entry_px=?, stop_px=?, target_px=?,
                       exit_date=?, exit_px=?, exit_reason=?, pnl=?, r_mult=?, updated_at=? WHERE signal_id=?""",
                    [u["status"], u["entry_date"], u["entry_px"], u["stop_px"], u["target_px"], u["exit_date"],
                     u["exit_px"], u["exit_reason"], u["pnl"], u["r_mult"], now, u["signal_id"]])

def insert_signals(con, sigs: pd.DataFrame) -> int:
    if sigs.empty: return 0
    sigs = sigs.assign(created_at=datetime.now(timezone.utc).replace(tzinfo=None))
    con.register("newsig", sigs)
    n = con.execute("""INSERT OR IGNORE INTO paper_signals (signal_id, signal_date, ticker, strategy, z0, thr, ref_close,
        atr, shares, risk_usd, created_at, status, skip_reason) SELECT signal_id, signal_date, ticker, strategy, z0, thr,
        ref_close, atr, shares, risk_usd, created_at, status, skip_reason FROM newsig RETURNING 1""").fetchall()
    return len(n)

# ------------------------------------------------------------------ reports
def _fmt_money(x): return "–" if x is None or pd.isna(x) else f"${x:,.0f}"

def _headlines(con, hours=24, limit=8):
    return con.execute("""SELECT source, title, event_type, published_at, url FROM documents
        WHERE source_type='news' AND source IN ('cnbc_top','cnbc_invest','mw_top','mw_pulse') AND dup_group=doc_id
          AND published_at >= now()::TIMESTAMP - to_hours(?) ORDER BY published_at DESC LIMIT ?""", [hours, limit]).df()

def _ticker_news(con, ticker, days=3, limit=3):
    return con.execute("""SELECT source, title, event_type, url FROM documents
        WHERE list_contains(tickers, ?) AND published_at >= now()::TIMESTAMP - to_days(?)
        ORDER BY reliability DESC, published_at DESC LIMIT ?""", [ticker, days, limit]).df()

def _macro(con):
    q = """SELECT series_id, value, obs_date FROM macro_series WHERE series_id IN ('DGS10','T10Y2Y','DFF')
           QUALIFY row_number() OVER (PARTITION BY series_id ORDER BY obs_date DESC, ingested_at DESC)=1"""
    return {r[0]: (r[1], r[2]) for r in con.execute(q).fetchall()}

def market_snapshot(con, P, last, macro=True) -> list[str]:
    spy, vix = P["C"]["SPY"].loc[:last], P["C"]["^VIX"].loc[:last]
    sma200 = spy.rolling(200).mean().iloc[-1]
    m = _macro(con) if macro else {}
    lines = [f"- **SPY** {spy.iloc[-1]:.2f} ({100*(spy.iloc[-1]/spy.iloc[-2]-1):+.2f}% on the day), "
             f"{100*(spy.iloc[-1]/sma200-1):+.1f}% vs 200-day average → regime "
             f"**{'risk-on (above)' if spy.iloc[-1] > sma200 else 'risk-off (below)'}**",
             f"- **VIX** {vix.iloc[-1]:.1f} ({vix.iloc[-1]-vix.iloc[-2]:+.1f})"]
    if "DGS10" in m: lines.append(f"- **10y yield** {m['DGS10'][0]:.2f}% (as of {m['DGS10'][1]})"
                                  + (f" | 2s10s {m['T10Y2Y'][0]:+.2f}" if "T10Y2Y" in m else "")
                                  + (f" | Fed funds {m['DFF'][0]:.2f}%" if "DFF" in m else ""))
    return lines

def ledger_stats(con) -> str:
    c = con.execute("""SELECT count(*), count(*) FILTER (WHERE pnl>0), avg(r_mult), sum(pnl) FROM paper_signals
                       WHERE status='closed'""").fetchone()
    if not c[0]: return "No closed paper trades yet."
    return f"{c[0]} closed | hit rate {100*c[1]/c[0]:.0f}% | avg R {c[2]:+.2f} | total P&L {_fmt_money(c[3])}"

def positions_table(con, raw, last) -> tuple[pd.DataFrame, pd.DataFrame]:
    s = con.execute("SELECT * FROM paper_signals WHERE status IN ('pending','open') ORDER BY signal_date, ticker").df()
    if s.empty: return s, s
    idx = raw["close"].index; rows = []
    for r in s.itertuples():
        d = dict(ticker=r.ticker, status=r.status, signal=str(r.signal_date), shares=r.shares)
        if r.status == "open":
            px = raw["close"][r.ticker].loc[:last].iloc[-1]; i0 = idx.get_loc(pd.Timestamp(r.entry_date))
            held = idx.get_loc(last) - i0
            d.update(entry=r.entry_px, last=px, unreal_R=(px - r.entry_px) / (2 * r.atr), stop=r.stop_px,
                     target=r.target_px, days_held=held, exit_next_close=(held == 9))
        rows.append(d)
    t = pd.DataFrame(rows); return t[t.status == "open"], t[t.status == "pending"]

def render_post_close(con, P, raw, last, reactions: pd.DataFrame, fresh_warn: list[str], ctx=True) -> str:
    L = [f"# Post-close report — {last.date()} (US)", "",
         "*Decision support on a paper account. Not investment advice.*", ""]
    if fresh_warn: L += ["> ⚠️ **Data warnings:** " + "; ".join(fresh_warn), ""]
    L += ["## Market snapshot"] + market_snapshot(con, P, last, macro=ctx) + [""]
    sig = reactions[reactions.status == "pending"]
    L += [f"## New trade ideas for tomorrow's open — {len(sig)}", ""]
    if sig.empty: L += ["No setups qualified today. **No trade is a valid decision.**", ""]
    for r in sig.itertuples():
        L += [f"### BUY {r.ticker} — next open",
              f"- Reaction today: z = **{r.z0:.1f}** (threshold {r.thr:.1f}, top 20% of the past year's earnings reactions)",
              f"- Plan: ~{r.shares:.0f} shares at about ${r.ref_close:.2f} | stop ≈ ${r.ref_close - 2*r.atr:.2f} (2 ATR) | "
              f"target ≈ ${r.ref_close + 4*r.atr:.2f} (4 ATR) | max hold 10 trading days | risk ≈ {_fmt_money(r.risk_usd)}",
              "- Stop/target are re-based on the actual opening fill in the ledger.",
              "- **Invalidated if** the stop is hit, or news contradicts the earnings picture (see below)."]
        n = _ticker_news(con, r.ticker) if ctx else pd.DataFrame(columns=['event_type', 'title', 'source'])
        for x in n.itertuples(): L.append(f"- 📰 [{x.event_type}] {x.title} — *{x.source}*")
        L.append("")
    L += ["## Today's earnings reactions (all evaluated)", "",
          "| Ticker | z-score | Threshold | Decision |", "|---|---|---|---|"]
    for r in reactions.itertuples():
        d = "**SIGNAL**" if r.status == "pending" else (r.skip_reason or "")
        L.append(f"| {r.ticker} | {r.z0:+.1f} | {'' if pd.isna(r.thr) else f'{r.thr:.1f}'} | {d} |")
    if reactions.empty: L.append("| – | no earnings reactions on this date | | |")
    L.append("")
    op, pend = positions_table(con, raw, last)
    L += ["## Open paper positions", ""]
    if op.empty: L += ["None.", ""]
    else:
        L += ["| Ticker | Entry | Last | Unreal. R | Stop | Target | Days held | Exit at next close? |", "|---|---|---|---|---|---|---|---|"]
        for r in op.itertuples():
            L.append(f"| {r.ticker} | {r.entry:.2f} | {r.last:.2f} | {r.unreal_R:+.2f} | {r.stop:.2f} | {r.target:.2f} | "
                     f"{r.days_held} | {'**yes (time exit)**' if r.exit_next_close else ''} |")
        L.append("")
    L += ["## Paper track record", ledger_stats(con), ""]
    if ctx:
        h = _headlines(con)
        L += ["## Market headlines (last 24h)"] + [f"- {x.title} — *{x.source}*" for x in h.itertuples()] + [""]
    else:
        L += ["*Replay of a past date: news/macro context omitted.*", ""]
    return "\n".join(L)

def render_pre_open(con, P, raw, last, today_et: pd.Timestamp, fresh_warn: list[str]) -> str:
    L = [f"# Pre-open report — {today_et.date()} (US, as of data through {last.date()})", "",
         "*Decision support on a paper account. Not investment advice.*", ""]
    if fresh_warn: L += ["> ⚠️ **Data warnings:** " + "; ".join(fresh_warn), ""]
    L += ["## Market snapshot (last close)"] + market_snapshot(con, P, last) + [""]
    op, pend = positions_table(con, raw, last)
    L += [f"## Orders to place before the open — {len(pend)}", ""]
    if pend.empty: L += ["None.", ""]
    for r in pend.itertuples():
        s = con.execute("SELECT ref_close, atr FROM paper_signals WHERE ticker=? AND status='pending' "
                        "ORDER BY signal_date DESC LIMIT 1", [r.ticker]).fetchone()
        L += [f"- **BUY {r.ticker}** ~{r.shares:.0f} sh at the open (signal {r.signal}); reference close ${s[0]:.2f}, "
              f"stop ≈ ${s[0]-2*s[1]:.2f}, target ≈ ${s[0]+4*s[1]:.2f}"]
        for x in _ticker_news(con, r.ticker, days=1, limit=2).itertuples():
            L.append(f"  - 📰 overnight: [{x.event_type}] {x.title} — *{x.source}*")
    if len(pend): L.append("")
    L += ["## Open positions", ""]
    if op.empty: L += ["None.", ""]
    else:
        for r in op.itertuples():
            L.append(f"- **{r.ticker}** entry {r.entry:.2f}, last {r.last:.2f} ({r.unreal_R:+.2f} R), stop {r.stop:.2f}, "
                     f"target {r.target:.2f}, day {r.days_held}/10" + (" → **time exit at today's close**" if r.exit_next_close else ""))
            for x in _ticker_news(con, r.ticker, days=1, limit=2).itertuples():
                L.append(f"  - 📰 overnight: [{x.event_type}] {x.title} — *{x.source}*")
        L.append("")
    e = con.execute("""SELECT ticker, accepted_at FROM sec_earnings_events
        WHERE accepted_at >= ? ORDER BY accepted_at""", [(last + pd.Timedelta(hours=21)).tz_localize(None)]).df()
    L += [f"## Earnings filed since the last close (reaction pending; evaluated at today's close) — {len(e)}", ""]
    L += [", ".join(e.ticker.tolist()) if len(e) else "None so far.", ""]
    h = _headlines(con, hours=14)
    L += ["## Overnight headlines"] + [f"- {x.title} — *{x.source}*" for x in h.itertuples()] + [""]
    fed = con.execute("""SELECT title FROM documents WHERE source='fed_press' AND published_at >= now()::TIMESTAMP - to_days(3)
                         ORDER BY published_at DESC LIMIT 4""").fetchall()
    if fed: L += ["## Federal Reserve (last 3 days)"] + [f"- {x[0]}" for x in fed] + [""]
    L += ["## Paper track record", ledger_stats(con), ""]
    return "\n".join(L)
