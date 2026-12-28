"""Hebrew messages about the money: trades done, the daily summary (with the dividends paper does not credit) and the weekly
check of the engine against what its rule predicted."""
from __future__ import annotations
from collections import defaultdict
import pandas as pd
from . import book

SLEEVE_HE = {"engine": "מנוע השווקים", "ideas": "רעיונות הסוכן", "cash": "ריבית (BOXX)", "manual": "קניות ידניות"}
LTR = lambda t: f"\u2066{t}\u2069"          # keeps "+$27" / "-$5" in order inside Hebrew text (Telegram and the app)
usd = lambda x: LTR(f"-${abs(x):,.0f}") if x < 0 else f"${x:,.0f}"
sgn = lambda x: LTR(("+" if x > 0 else "-" if x < 0 else "") + f"${abs(x):,.0f}")

def trades_message(done: list, problems: list) -> str | None:
    """One message per cycle, only when something happened. Cash-fund moves are summed into one line."""
    if not done and not problems: return None
    lines, cash = [], 0.0
    for side, sleeve, sym, amt, why in done:
        if sleeve == "cash": cash += amt if side == "buy" else -amt; continue
        lines.append(f"{'🟢 קנייה' if side == 'buy' else '🔴 מכירה'}: {book.name(sym)} ({book.key(sym)}) {usd(amt)} · {SLEEVE_HE[sleeve]} · {why}")
    if abs(cash) >= 1: lines.append(f"💵 ריבית: {'הועברו' if cash > 0 else 'נמשכו'} {usd(abs(cash))} {'ל' if cash > 0 else 'מ'}-BOXX")
    head = "✅ בוצעו עסקאות בחשבון הדמו" if done else "⚠️ עסקאות שלא בוצעו"
    return "\n".join([head, *lines, *[f"⚠️ {p}" for p in problems]])

def held_qty_by_day(fills: list[dict], since: str) -> dict:
    """symbol -> [(time, quantity after this fill)] from fills after `since`, to know what was held on each ex-dividend day."""
    q, out = defaultdict(float), defaultdict(list)
    for f in sorted((f for f in fills if f.get("transaction_time", "") >= since), key=lambda f: f["transaction_time"]):
        q[f["symbol"]] += float(f["qty"]) * (1 if f["side"] == "buy" else -1)
        out[f["symbol"]].append((pd.Timestamp(f["transaction_time"]).tz_convert(None), q[f["symbol"]]))
    return out

def missing_dividends(fills: list[dict], since: str, dividends_of=None) -> float:
    """Dividends we would have been paid in a real account (Alpaca paper pays none). Uses Yahoo's dividend history."""
    if dividends_of is None:
        import yfinance as yf
        dividends_of = lambda s: yf.Ticker(s).dividends
    total = 0.0
    for sym, path in held_qty_by_day(fills, since).items():
        if book.is_crypto(sym) or sym == book.CASH: continue
        try: d = dividends_of(sym)
        except Exception: continue
        if d is None or len(d) == 0: continue
        d.index = pd.DatetimeIndex(d.index).tz_localize(None) if d.index.tz is not None else pd.DatetimeIndex(d.index)
        for ex, amt in d[d.index >= pd.Timestamp(since).tz_convert(None).normalize()].items():
            qty = next((qq for t, qq in reversed(path) if t < ex), 0.0)     # held at the close BEFORE the ex-date
            total += qty * float(amt)
    return total

def daily_message(when: str, account: dict, snap: dict, state: dict, dividends: float, engine_names: list[str]) -> str:
    # day change from our own previous report: Alpaca's last_equity and equity disagree on dead positions (AES)
    eq = snap["equity"]; prev = state.get("last_report_equity"); day = eq - prev if prev else None
    v, idle = snap["val"], snap["cash"] / eq if eq else 0
    pnl = state.get("pnl", {})
    lines = [f"📊 סיכום יום {when}", f"החשבון: {usd(eq)}" + (f" (מאז הסיכום הקודם {sgn(day)})" if day is not None else "")]
    from .strategies import REGISTRY
    pipe = [k for k in v if k in REGISTRY]                      # approved pipeline sleeves, each with its own line
    for sl in ("engine", "ideas", *pipe, "cash"):
        extra = f" · רווח מאז ההתחלה {sgn(pnl[sl])}" if sl in pnl and sl != "cash" else ""
        lines.append(f"{SLEEVE_HE.get(sl) or REGISTRY[sl].name}: {usd(v[sl])}{extra}")
    if v["manual"]: lines.append(f"{SLEEVE_HE['manual']}: {usd(v['manual'])}")
    lines.append(f"מזומן לא מושקע: {idle:.0%}")
    if dividends >= 1: lines.append(f"דיבידנדים שחשבון הדמו לא זיכה (הערכה): {usd(dividends)}")
    if engine_names: lines.append("המנוע מחזיק: " + ", ".join(engine_names))
    if state.get("stopped"): lines.append("🛑 עצורים אחרי הפסד: " + ", ".join((SLEEVE_HE.get(s) or REGISTRY[s].name) for s in state["stopped"]))
    if v["dead"]: lines.append(f"(לא נספר: {usd(v['dead'])} במניות של חברה שנקנתה על ידי חברה אחרת, {', '.join(snap.get('dead', []))}: "
                               "חשבון הדמו לא משלם עליהן)")
    return "\n".join(lines)

def weekly_drift(closes: pd.DataFrame, targets: dict, engine_value_start: float, engine_value_now: float, flows: float) -> dict:
    """What the engine's rule predicts for the week (its targets x the funds' price moves) vs what the account really did.
    A big gap means a bug, a missed trade or bad prices."""
    if not targets or engine_value_start <= 0: return {}
    w = closes.iloc[-6:]                         # last 5 trading days
    pred, tot = 0.0, sum(targets.values())
    for sym, tgt in targets.items():
        t = next((c for c in closes.columns if book.norm(c) == book.norm(sym)), None)
        if t is not None and w[t].notna().all(): pred += tgt / tot * (w[t].iloc[-1] / w[t].iloc[0] - 1)
    real = (engine_value_now - flows) / engine_value_start - 1
    return dict(predicted=pred, real=real, gap=real - pred)
