"""Portfolio manager (plan task 4.2): once a month, before the monthly trades, it moves money toward the parts that make money.

The rule is the plan's stop rule (dashboard/plan.yaml, exit_rule), fixed 2026-12-26:
  - a part that has run 6 months or more in the paper account and has not made money (profit <= 0) is closed:
      a pipeline sleeve sells everything at its next trade; the agent's ideas stop buying (open ideas keep their own exits)
  - the money it had goes to the market engine if the engine has made money, otherwise it stays in BOXX
  - the engine itself is never closed automatically: it is the core of the account and 6 months is short for it, so when it has
    not made money after 6 months the user gets a message and decides
Every month's decision (also "no change") is written to the agents' board and appears in the monthly review.
"""
from __future__ import annotations
from datetime import datetime
import pandas as pd

AGE_MONTHS = 6
ENGINE_MAX = 0.95      # the engine never gets the whole account: ~5% stays in BOXX/cash so buys always have cash to settle

def months_between(start_iso: str, now: datetime) -> float:
    a = pd.Timestamp(start_iso).tz_localize(None) if pd.Timestamp(start_iso).tzinfo is None else pd.Timestamp(start_iso).tz_convert(None)
    b = pd.Timestamp(now).tz_localize(None) if pd.Timestamp(now).tzinfo is None else pd.Timestamp(now).tz_convert(None)
    return (b - a).days / 30.44

def decide(state: dict, pnl: dict, pipeline_on: dict, now: datetime) -> dict:
    """Pure decision. pipeline_on = {sleeve id: share} of sleeves that are on. Returns
    {"close": [ids], "shares": new state['shares'], "ask_user": [text], "notes": [text]} and changes nothing itself."""
    start = state.get("start"); starts = state.get("sleeve_start", {}); shares = dict(state.get("shares", {}))
    out = dict(close=[], shares=shares, ask_user=[], notes=[])
    if not start: return out
    engine_ok = pnl.get("engine", 0.0) > 0
    freed = 0.0
    parts = [("ideas", start, shares.get("ideas", 0.30))] + [(sid, starts.get(sid, start), sh) for sid, sh in pipeline_on.items()]
    for sid, since, share in parts:
        if sid == "ideas" and share <= 0: continue                   # already closed
        age = months_between(since, now)
        if age >= AGE_MONTHS and pnl.get(sid, 0.0) <= 0:
            out["close"].append(sid); freed += share
            out["notes"].append(f"{sid}: {age:.0f} חודשים בלי רווח (${pnl.get(sid, 0.0):,.0f}), נסגר")
            if sid == "ideas": shares["ideas"] = 0.0
    if freed:
        if engine_ok:
            new = min(ENGINE_MAX, round(shares.get("engine", 0.70) + freed, 4)); moved = new - shares.get("engine", 0.70)
            shares["engine"] = new
            out["notes"].append(f"{moved:.0%} מהחשבון עוברים למנוע השווקים, שמרוויח" + (" (יותר מזה נשאר ב-BOXX)" if moved < freed - 1e-9 else ""))
        else:
            out["notes"].append(f"{freed:.0%} מהחשבון נשארים ב-BOXX: גם המנוע לא מרוויח")
    if months_between(start, now) >= AGE_MONTHS and not engine_ok:
        out["ask_user"].append(f"מנוע השווקים לא הרוויח אחרי {months_between(start, now):.0f} חודשים (${pnl.get('engine', 0.0):,.0f}). "
                               "לפי כלל העצירה צריך להחליט אם לסגור אותו. הוא לא נסגר לבד.")
    if not out["close"] and not out["ask_user"]: out["notes"].append("אין שינוי בחלוקה")
    return out
