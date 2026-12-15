"""Step 4: read news for all S&P 500 stocks, score, filter, and send the short agent message.
    .venv/bin/python scripts/agent_run.py --kind pre_open|hourly|post_close [--no-send] [--no-extract] [--hours 48] [--limit 150]
Messages are only SENT (and ideas only LOGGED to the forward test) when data/AGENT_ENABLED exists and --no-send is absent.
Hourly messages go out only when the set of ideas changed.
"""
import argparse, json, sys
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
from market_agent.db import connect
from market_agent import features as ft, live, llm, notify as n
from market_agent.agent import advisor as adv, catalyst as cat, forward as fw, orders
from market_agent.backtest import Params
from market_agent.ingest import universe

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(); ap.add_argument("--kind", required=True, choices=["pre_open", "hourly", "post_close"])
ap.add_argument("--no-send", action="store_true"); ap.add_argument("--no-extract", action="store_true")
ap.add_argument("--hours", type=int, default=adv.LOOKBACK_H); ap.add_argument("--limit", type=int, default=150)
a = ap.parse_args()

con = connect(); live.ensure_tables(con); fw.ensure_tables(con); cat.ensure_tables(con)
con.execute("CREATE TABLE IF NOT EXISTS notify_state (key VARCHAR PRIMARY KEY, value VARCHAR, updated_at TIMESTAMP)")
alert = lambda m: print("ALERT:", m)
now_utc = pd.Timestamp.now(tz="UTC").tz_localize(None); now_et = pd.Timestamp.now(tz="America/New_York")

stats = {} if a.no_extract else adv.extract_new(con, a.hours, a.limit, notify=n.tg_send)
print("extraction:", stats, f"| LLM spend today ${llm.spent_today(con):.3f} of ${llm.CFG['daily_cap_usd']:.2f}")

scores = adv.score_catalysts(adv.load_catalysts(con, a.hours), now_utc)
held = adv.holdings(con)
P = ft.load_prices(con); sector = ft.load_sector_map(con)
want = sorted(set(scores.ticker[(scores.score.abs() >= adv.MIN_SCORE) | (scores.unconfirmed >= adv.MIN_SCORE)]) | held)
ctx = adv.ticker_context(ft.compute(P, [t for t in want if t in sector], sector), want) if want else {}

equity = 100_000.0
try:
    from market_agent.broker import AlpacaPaper
    equity = float(AlpacaPaper().account()["equity"])
except Exception as e:
    print(f"Alpaca equity unavailable ({type(e).__name__}); sizing from ${equity:,.0f}")
spy_close = P["C"]["SPY"]; regime_on = bool(spy_close.iloc[-1] > spy_close.rolling(200).mean().iloc[-1])
recent = {r[0] for r in con.execute("SELECT ticker FROM agent_ideas WHERE sent_at >= now()::TIMESTAMP - to_days(?)", [adv.REPEAT_DAYS]).fetchall()}
ideas = adv.build_ideas(scores, ctx, held, recent, equity, regime_on, last_earn=adv.last_earnings(con), now=now_utc,
                        next_earn=adv.expected_next_earnings(con), gone=adv.taken_over(con), members=universe.members(con))
for b in ideas["buy"]: b["risk"] = adv.critic(con, b, notify=n.tg_send)              # informational: never changes what is sent
try: adv.add_live_price(ideas["buy"], n.get_quotes([b["ticker"] for b in ideas["buy"]]))   # display only (pre-market gap)
except Exception as e: print(f"(live price unavailable: {type(e).__name__})")
macro = adv.macro_note(con, notify=n.tg_send) if a.kind == "pre_open" else None

q = n.get_quotes(["SPY"]).get("SPY", {}); vix = None
try:
    import yfinance as yf; vix = float(yf.Ticker("^VIX").fast_info["last_price"])
except Exception: pass
market = dict(spy=q.get("chg_pct"), vix=vix, regime="risk-on" if regime_on else "risk-off")
when = {"pre_open": f"{now_et:%a %m/%d}", "post_close": f"{now_et:%a %m/%d}", "hourly": f"{now_et:%H:%M} ET"}[a.kind]
msg = adv.format_message(a.kind, when, market, ideas, stats, macro)

enabled = (ROOT / "data/AGENT_ENABLED").exists() and not a.no_send
sig = adv.signature(ideas); key = f"agent_sig:{now_et.date()}"
prev = con.execute("SELECT value FROM notify_state WHERE key=?", [key]).fetchone()
send = enabled and (a.kind != "hourly" or (sig != "" and (not prev or prev[0] != sig)))
print("blocked (why not BUY):", [(b["ticker"], b["why"]) for b in ideas["blocked"]][:12])
delivered = False
if not send:
    why = "agent messages not enabled / --no-send" if not enabled else "nothing new this hour"
    print(msg); status = f"[NOT SENT: {why}]"
else:
    delivered = ok = n.tg_send(msg); print(msg)
    status = "telegram: sent" if ok else "telegram: SEND FAILED (the next run tries again)"
    if ok:
        con.execute("INSERT OR REPLACE INTO notify_state VALUES (?,?,?)", [key, sig, datetime.now(timezone.utc).replace(tzinfo=None)])
        if ideas["buy"]:
            sent_at = datetime.now(timezone.utc).replace(tzinfo=None); day = now_et.date()
            models = json.dumps(llm.CFG["models"]); rows = []
            for b in ideas["buy"]:
                sid = f"{day}:{b['ticker']}:agent_catalyst"
                con.execute("""INSERT OR IGNORE INTO agent_ideas (signal_id, sent_at, kind, ticker, score, event, reason, title, price, atr,
                            shares, stop_px, target_px, prompt_version, models, params_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            [sid, sent_at, a.kind, b["ticker"], b["score"], b["event"], b["reason"], b["title"], b["price"], b["atr"],
                             b["shares"], b["stop"], b["target"], cat.PROMPT_VERSION, models, adv.params_hash()])
                rows.append(dict(signal_id=sid, signal_date=day, ticker=b["ticker"], strategy="agent_catalyst", z0=b["score"],
                                 thr=adv.MIN_SCORE, ref_close=b["price"], atr=b["atr"], shares=float(b["shares"]),
                                 risk_usd=b["shares"] * Params().atr_stop * b["atr"], status="idea", skip_reason=None))
            live.insert_signals(con, pd.DataFrame(rows)); print(f"logged {len(rows)} BUY ideas to the forward test")

# ---- optional paper orders (data/AUTO_PAPER_ORDERS) and the 10-session exit
if (ROOT / "data/AUTO_PAPER_ORDERS").exists() and not a.no_send:
    try:
        from market_agent.broker import AlpacaPaper
        br = AlpacaPaper(); hist = con.execute("SELECT * FROM agent_ideas").df()
        due = orders.exits_due(hist, P["C"].index, pd.Timestamp(now_et.date())) if len(hist) else []
        if due and (a.kind != "hourly" or now_et.hour >= 15): print("paper exits:", orders.close_due(due, br, dry_run=False))
        if delivered and ideas["buy"]: print("paper orders:", orders.place(ideas["buy"], br, dry_run=False))
    except Exception as e:
        print(f"paper order step failed: {type(e).__name__}: {e}"); n.tg_send(f"⚠ Agent paper-order step failed: {type(e).__name__}: {str(e)[:150]}")

print(status)                      # last line, so the scheduler log always shows whether Telegram got it
if send and not delivered: sys.exit(1)
