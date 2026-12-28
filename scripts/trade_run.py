"""Automatic trading in the Alpaca PAPER account (market engine, agent ideas, cash in BOXX) and its Hebrew messages.
    .venv/bin/python scripts/trade_run.py --mode cycle  [--dry-run] [--no-send]   # one trading cycle (scheduler: every 15 min in market hours)
    .venv/bin/python scripts/trade_run.py --mode report [--no-send]               # daily summary after the close
    .venv/bin/python scripts/trade_run.py --mode weekly [--no-send]               # engine vs its rule, Fridays
    .venv/bin/python scripts/trade_run.py --mode status                           # what the 'מצב' command answers
Orders are sent ONLY when data/AUTO_TRADING exists and --dry-run is absent; otherwise everything is printed, nothing is sent.
"""
import argparse, sys
from datetime import datetime
from zoneinfo import ZoneInfo
from market_agent.broker import AlpacaPaper
from market_agent.db import connect
from market_agent import notify as n
from market_agent.trading import book, engine, executor as ex, report as rp

def status_text() -> str:
    """What the Telegram 'מצב' command answers. No database access, so it works while a job holds the database."""
    from market_agent.trading import status
    d = status.data(AlpacaPaper()); v = d["sleeves"]
    mode = {"paused": "⏸ קניות עצורות", "on": "🟢 מסחר אוטומטי פועל", "off": "⚪ מסחר אוטומטי כבוי"}[d["mode"]]
    held = [r["name"] for r in d["positions"] if r["sleeve"] == "engine"]
    return "\n".join([mode, f"החשבון: {rp.usd(d['equity'])}", f"מנוע השווקים: {rp.usd(v['engine'])}", f"רעיונות הסוכן: {rp.usd(v['ideas'])}",
                      f"ריבית (BOXX): {rp.usd(v['cash'])}", f"מזומן: {rp.usd(d['cash'])}",
                      *(["המנוע מחזיק: " + ", ".join(held)] if held else []),
                      *(["🛑 עצורים: " + ", ".join(rp.SLEEVE_HE[s] for s in d["stopped"])] if d["stopped"] else [])])

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--mode", default="cycle", choices=["cycle", "report", "weekly", "status"])
    ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--no-send", action="store_true")
    a = ap.parse_args()
    send = (lambda m: print(m)) if a.no_send else (lambda m: (print(m), n.tg_send(m))[1])
    if a.mode == "status": print(status_text()); return
    b = AlpacaPaper(); con = connect(); ex.ensure_tables(con)
    now = datetime.now(ZoneInfo("America/New_York"))
    if a.mode == "cycle":
        dry = a.dry_run or not ex.ENABLED.exists()
        if dry: print("DRY RUN: nothing will be sent" + ("" if ex.ENABLED.exists() else " (data/AUTO_TRADING is missing)"))
        is_open = bool(b.clock()["is_open"])
        held = [p["symbol"] for p in b.positions()]
        quotes = n.get_quotes(sorted({r[0] for r in con.execute("SELECT ticker FROM agent_ideas WHERE sent_at >= now()::TIMESTAMP - to_days(2)").fetchall()}))
        out = ex.Cycle(con, b, dry_run=dry).run(market_open=is_open or a.dry_run, quotes=quotes)
        print({k: round(v) for k, v in out["snap"]["val"].items()}, "cash", round(out["snap"]["cash"]))
        msg = rp.trades_message(out["done"], out["problems"])
        if msg: (print if dry else send)(("[DRY RUN]\n" if dry else "") + msg)
        else: print("nothing to do" + ("" if is_open else " (market closed)"))
        if any("נכשלה" in p for p in out["problems"]): sys.exit(1)
    elif a.mode == "report":
        acc = b.account(); pos = b.positions(); dead = ex.dead_symbols(b, pos); ideas = ex.idea_symbols(con)
        st = ex.load_state(); pipe = ex.pipe_now(st); snap = book.snapshot(acc, pos, dead, ideas, pipe)
        if st.get("start"):
            st["pnl"] = {k: round(v, 2) for k, v in book.sleeve_pnl(b.fills(), pos, st["start"], ideas, dead, pipe).items()}; ex.save_state(st)
        if not a.no_send:                               # one snapshot a day on the agents' board: the monthly review reads it
            from market_agent import agents
            agents.write("account", "sleeves", dict(equity=round(snap["equity"], 2), val={k: round(x, 2) for k, x in snap["val"].items()},
                                                    pnl=st.get("pnl", {}), cash=round(snap["cash"], 2)), key=str(now.date()))
        div = rp.missing_dividends(b.fills(), st["start"]) if st.get("start") else 0.0
        names = [book.name(s) for s, h in snap["held"].items() if h["sleeve"] == "engine"]
        send(rp.daily_message(f"{now:%d/%m}", acc, snap, st, div, names))
        st["last_report_equity"] = round(snap["equity"], 2); ex.save_state(st)
    elif a.mode == "weekly":
        st = ex.load_state(); hist = st.setdefault("engine_week", [])
        pos = b.positions(); snap = book.snapshot(b.account(), pos, ex.dead_symbols(b, pos), ex.idea_symbols(con), ex.pipe_now(st))
        val = snap["val"]["engine"]
        flows = sum(r[0] if r[1] == "buy" else -r[0] for r in con.execute(
            "SELECT usd, side FROM trade_log WHERE sleeve='engine' AND status<>'failed' AND ts >= now()::TIMESTAMP - to_days(7)").fetchall())
        if hist and st.get("engine_targets"):
            d = rp.weekly_drift(engine.fetch_closes("3mo"), st["engine_targets"], hist[-1]["value"], val, flows)
            if d: send(f"🔎 בדיקה שבועית של מנוע השווקים\nלפי הכלל: {d['predicted']:+.2%}\nבפועל: {d['real']:+.2%}\n"
                       + ("✅ תואם" if abs(d["gap"]) < 0.01 else f"⚠️ פער של {d['gap']:+.2%}. בודקים אם יש באג או עסקה שלא בוצעה"))
        hist.append(dict(date=str(now.date()), value=round(val, 2))); st["engine_week"] = hist[-12:]; ex.save_state(st)

if __name__ == "__main__": main()
