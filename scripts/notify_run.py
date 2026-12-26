"""Build and send the short Telegram message.
    .venv/bin/python scripts/notify_run.py --kind pre_open|hourly|post_close [--no-send]
Hourly messages are sent only when something changed (new sell trigger, buy, alert, or a >=3% move on a holding).
"""
import argparse, sys
import pandas as pd, exchange_calendars as xc
from datetime import datetime, timezone
from market_agent.db import connect
from market_agent import features as ft, live, notify as n
from market_agent.backtest import Params

ap = argparse.ArgumentParser(); ap.add_argument("--kind", required=True, choices=["pre_open", "hourly", "post_close"])
ap.add_argument("--no-send", action="store_true")
ap.add_argument("--note", help="always send, with this line on top (used for the catch-up message)"); a = ap.parse_args()
p = Params()
con = connect(); live.ensure_tables(con)
con.execute("CREATE TABLE IF NOT EXISTS notify_state (key VARCHAR PRIMARY KEY, value VARCHAR, updated_at TIMESTAMP)")
now = pd.Timestamp.now(tz="America/New_York"); today = now.tz_localize(None).normalize()
P = ft.load_prices(con); idx = P["C"].index; last = idx[-1]
led = con.execute("SELECT * FROM paper_signals").df()
led["signal_date"] = pd.to_datetime(led["signal_date"])
openp = led[led.status == "open"].copy(); pend = led[led.status == "pending"].copy()

# tickers involved
buys = pd.DataFrame(columns=["ticker", "shares", "ref_close", "atr"])
if a.kind in ("pre_open", "post_close"):
    buys = pend[pend.signal_date == last][["ticker", "shares", "ref_close", "atr"]]
# positions you opened by hand in the Alpaca paper account: same stop/target rule, measured from YOUR entry price
manual = pd.DataFrame(columns=["ticker", "entry_px", "stop_px", "target_px"])
alpaca_ok = False                                   # True only when we really read your Alpaca positions
try:
    from market_agent.broker import AlpacaPaper
    broker_pos = AlpacaPaper().positions(); alpaca_ok = True
    from market_agent.trading.book import alerts_apply             # engine funds, crypto and BOXX are monthly holdings, not stop/target trades
    broker_pos = [x for x in broker_pos if alerts_apply(x["symbol"])]
    if broker_pos:
        atr = {}
        for x in broker_pos:
            try: atr[x["symbol"]] = n.atr_abs(P, x["symbol"])          # any ticker we hold price history for (stocks and ETFs like SPY)
            except Exception: pass
        manual = n.broker_position_rows(broker_pos, atr, known=set())      # every stock you really hold, measured from YOUR entry
except Exception as e:
    print(f"(Alpaca positions unavailable: {type(e).__name__})")
# The agent's own paper ledger (forward test) keeps running silently; the messages list ONLY what you hold in Alpaca.
# (If Alpaca cannot be read we fall back to the ledger so you are not told "no open positions" by mistake.)
need = sorted((set(manual.ticker) if alpaca_ok else set(openp.ticker) | set(pend.ticker)) | set(buys.ticker) | set(manual.ticker))
quotes = n.get_quotes(need + ["SPY"]) if True else {}

# yesterday's signals are entered at today's open; the daily ledger only learns that after the close,
# so during the day treat them as open at today's opening price
virtual = []
if a.kind == "hourly":
    for r in pend[pend.signal_date < today].itertuples():
        q = quotes.get(r.ticker)
        if q and q.get("open") and q.get("bar_date") == str(today.date()):
            e = q["open"] * (1 + p.cost_bps / 1e4)
            virtual.append(dict(ticker=r.ticker, entry_px=e, stop_px=e - p.atr_stop * r.atr, target_px=e + p.atr_target * r.atr))
if alpaca_ok:
    pos_src = manual
else:
    pos_src = pd.concat([openp[["ticker", "entry_px", "stop_px", "target_px"]], pd.DataFrame(virtual), manual], ignore_index=True) \
        if len(virtual) or len(openp) or len(manual) else pd.DataFrame(columns=["ticker", "entry_px", "stop_px", "target_px"])
days = {}
for r in openp.itertuples():
    days[r.ticker] = idx.get_loc(last) - idx.get_loc(pd.Timestamp(r.entry_date)) + (1 if a.kind == "hourly" else 0)
exit_on = {}
if alpaca_ok:                                        # day count and time-exit date from YOUR buy date in Alpaca
    days = {}
    try:
        cal = xc.get_calendar("XNYS")
        for t, d in n.position_open_dates(AlpacaPaper().fills()).items(): days[t], exit_on[t] = n.hold_days(cal, d, today)
    except Exception as e: print(f"(buy dates unavailable, no time-exit check: {type(e).__name__})")
pos = n.position_rows(pos_src, quotes, days, exit_on)
if alpaca_ok:                                        # show which sell order you really have, so you need not remember
    try:
        open_orders = AlpacaPaper().orders()
        for r in pos: r["order"] = n.order_text(open_orders, r["ticker"])
    except Exception as e: print(f"(Alpaca orders unavailable: {type(e).__name__})")

# context lines (last daily close), only for tickers we mention
mention = sorted(set(buys.ticker) | set(pos_src.ticker))
ctx = {}
if mention:
    sector = ft.load_sector_map(con)
    ctx = n.context_lines(ft.compute(P, [t for t in mention if t in sector], sector), mention)

# alerts
alerts = n.held_news_alerts(con, list(pos_src.ticker), since_hours={"hourly": 2, "pre_open": 16, "post_close": 24}[a.kind])
for r in pos:
    if r["day"] is not None and abs(r["day"]) >= 3 and r["action"] != "SELL":
        alerts.append(f"{r['ticker']} {r['day']:+.1f}% today")
spy = quotes.get("SPY", {}).get("chg_pct")
if spy is not None and spy <= -1.5: alerts.append(f"Market: SPY {spy:+.1f}% today")
vix = None
try:
    import yfinance as yf; vix = float(yf.Ticker("^VIX").fast_info["last_price"])
except Exception: pass
sma = P["C"]["SPY"].rolling(200).mean().iloc[-1]
market = dict(spy=spy, vix=vix, regime=("risk-on" if P["C"]["SPY"].iloc[-1] > sma else "risk-off"))
when = {"pre_open": f"{today:%a %m/%d}", "post_close": f"{last:%a %m/%d}", "hourly": f"{now:%H:%M} ET"}[a.kind]
record = live.ledger_stats(con) if a.kind == "post_close" else None
msg = n.format_message(a.kind, when, market, buys, pos, alerts, record, ctx)

send, sig, key = True, None, None
if a.kind == "hourly" and not a.note:
    sig = n.signature(buys, pos, alerts); key = f"hourly_sig:{today.date()}"
    prev = con.execute("SELECT value FROM notify_state WHERE key=?", [key]).fetchone()
    empty_sig = n.signature(pd.DataFrame(columns=["ticker"]), [], [])
    send = (sig != empty_sig) and (not prev or prev[0] != sig)       # only if something is happening AND it is new
if a.note: msg = a.note + "\n" + msg
status = n.send_and_remember(con, msg, key, sig, dry=a.no_send) if send else "nothing new"
print(msg)
# the status goes LAST: the scheduler log keeps only the end of each job's output
print({"sent": "telegram: sent", "failed": "telegram: SEND FAILED (the next check tries again)",
       "dry": "[NOT SENT: --no-send]", "nothing new": "[NOT SENT: nothing new this hour]"}[status])
if status == "failed": sys.exit(1)
