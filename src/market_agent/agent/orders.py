"""Optional: turn the agent's BUY ideas into Alpaca PAPER bracket orders (stop + target attached), and close them after
10 sessions. OFF unless the file data/AUTO_PAPER_ORDERS exists. Paper endpoint only (broker.py refuses anything else).
Real fills and real slippage make the forward test more honest than close-to-close arithmetic."""
from __future__ import annotations
import pandas as pd
from . import forward as fw

HOLD_SESSIONS = fw.HORIZON

def place(buys: list[dict], broker, dry_run: bool) -> list[dict]:
    """One bracket order per BUY idea, skipping anything already held or already ordered. Returns what was done."""
    held = {p["symbol"] for p in broker.positions()}
    pending = {o["symbol"] for o in broker.orders("open")}
    out = []
    for b in buys:
        if b["ticker"] in held | pending: out.append(dict(ticker=b["ticker"], result="skipped: already held/ordered")); continue
        try:
            r = broker.bracket_buy(b["ticker"], b["shares"], round(b["stop"], 2), round(b["target"], 2), dry_run=dry_run)
            out.append(dict(ticker=b["ticker"], result="dry-run" if dry_run else "sent", order_id=(r or {}).get("id")))
        except Exception as e:
            out.append(dict(ticker=b["ticker"], result=f"failed: {str(e)[:120]}"))
    return out

def exits_due(ideas: pd.DataFrame, sessions: pd.DatetimeIndex, today: pd.Timestamp) -> list[str]:
    """Tickers whose 10th session after entry is today or already past (so a missed exit is still closed)."""
    due = []
    for r in ideas.itertuples():
        e = fw.entry_session(r.sent_at, sessions)
        if e is None: continue
        i = sessions.get_loc(e)
        if i + HOLD_SESSIONS < len(sessions) and sessions[i + HOLD_SESSIONS] <= today: due.append(r.ticker)
        elif i + HOLD_SESSIONS >= len(sessions) and (today - e).days >= 16: due.append(r.ticker)   # sessions not in data yet
    return sorted(set(due))

def close_due(due: list[str], broker, dry_run: bool) -> list[dict]:
    held = {p["symbol"] for p in broker.positions()}
    out = []
    for t in due:
        if t not in held: continue
        try: broker.close_position(t, dry_run=dry_run); out.append(dict(ticker=t, result="dry-run" if dry_run else "closed"))
        except Exception as e: out.append(dict(ticker=t, result=f"failed: {str(e)[:120]}"))
    return out
