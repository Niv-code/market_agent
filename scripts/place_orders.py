"""Turn the ledger's PENDING signals into Alpaca PAPER bracket orders.
    .venv/bin/python scripts/place_orders.py            # DRY RUN (default): prints what would be sent
    .venv/bin/python scripts/place_orders.py --send     # actually sends to the PAPER account (asks you to type 'yes')
Run before the open, after reading the pre-open report. Time-exits (day 10) are listed; close them with --send-exits.
"""
import argparse, sys
from market_agent.db import connect
from market_agent.broker import AlpacaPaper
from market_agent import live

ap = argparse.ArgumentParser(); ap.add_argument("--send", action="store_true"); ap.add_argument("--send-exits", action="store_true")
a = ap.parse_args()
con = connect(); live.ensure_tables(con); b = AlpacaPaper()
acct = b.account(); print(f"Alpaca PAPER account: equity ${float(acct['equity']):,.2f} | status {acct['status']} | market open: {b.clock()['is_open']}")
pend = con.execute("""SELECT * FROM paper_signals WHERE status='pending' AND alpaca_order_id IS NULL
                      AND shares >= 1 ORDER BY signal_date, z0 DESC""").df()
held = {p["symbol"] for p in b.positions()} | {o["symbol"] for o in b.orders("open")}
todo = []
for r in pend.itertuples():
    if r.ticker in held: print(f"skip {r.ticker}: already held / has an open order at Alpaca"); continue
    todo.append(r)
    stop, tgt = round(r.ref_close - 2 * r.atr, 2), round(r.ref_close + 4 * r.atr, 2)
    b.bracket_buy(r.ticker, int(r.shares), stop, tgt, dry_run=True)
print(f"\n{len(todo)} order(s) ready. Stop/target are based on the signal-day close (the ledger re-bases them on the real fill).")
if a.send and todo:
    if input("Type 'yes' to send these to the PAPER account: ").strip().lower() != "yes": sys.exit("aborted, nothing sent")
    for r in todo:
        o = b.bracket_buy(r.ticker, int(r.shares), round(r.ref_close - 2 * r.atr, 2), round(r.ref_close + 4 * r.atr, 2), dry_run=False)
        con.execute("UPDATE paper_signals SET alpaca_order_id=? WHERE signal_id=?", [o["id"], r.signal_id]); print("sent", r.ticker, o["id"])
due = con.execute("SELECT ticker FROM paper_signals WHERE status='open'").fetchall()
for (t,) in due: print(f"open position {t}: time-exit handled via report ('exit at next close'); use --send-exits on that day")
if a.send_exits:
    print("exits not auto-selected: close a specific ticker with AlpacaPaper().close_position('XYZ', dry_run=False)")
