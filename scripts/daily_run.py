"""Daily pipeline.
    .venv/bin/python scripts/daily_run.py --mode post_close   # run after ~16:35 ET: refresh, scan, ledger, report
    .venv/bin/python scripts/daily_run.py --mode pre_open     # run ~08:30 ET: overnight news, orders to place
Options: --no-refresh (skip downloads) | --asof YYYY-MM-DD (evaluate that date; no ledger writes in replay)
"""
import argparse, subprocess, sys
from pathlib import Path
import pandas as pd, yaml, exchange_calendars as xc
from market_agent.db import connect
from market_agent import features as ft, live
from market_agent.ingest import universe, prices
from market_agent.backtest import Params

ROOT = Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser()
ap.add_argument("--mode", choices=["post_close", "pre_open"], required=True)
ap.add_argument("--no-refresh", action="store_true"); ap.add_argument("--asof")
a = ap.parse_args()
def refresh():
    wiki = universe.sp500(); diff = universe.compare_sources(); universe.save(wiki)
    if diff["only_wikipedia"] or diff["only_slickcharts"]:
        print("UNIVERSE SOURCES DISAGREE:", diff)
    c0 = connect(); mx = c0.execute("SELECT max(trade_date) FROM prices_latest").fetchone()[0]; c0.close()
    start = str((pd.Timestamp(mx) - pd.Timedelta(days=10)).date())
    bm = yaml.safe_load((ROOT / "config/benchmarks.yaml").read_text())
    c0 = connect(); keep = universe.active(c0); c0.close()
    us = sorted(set(bm["US"]) | set(keep))
    n = prices.ingest("IDX", bm["IDX"], start) + prices.ingest("US", us, start)
    prices.backfill_new("US", us)
    print(f"prices refreshed from {start}: {n} bars")
    subprocess.run([sys.executable, str(ROOT / "scripts/ingest_text.py")], check=False)

if not a.no_refresh and not a.asof: refresh()
con = connect(); live.ensure_tables(con)       # opened after refresh: the text-ingest subprocess needs the file lock

P = ft.load_prices(con)
now_et = pd.Timestamp.now(tz="America/New_York")
last = P["C"].index[P["C"].index <= pd.Timestamp(a.asof or "2100-01-01")][-1]
warn = []
sess = xc.get_calendar("XNYS").sessions_in_range(now_et.date() - pd.Timedelta(days=10), now_et.date()).tz_localize(None)
done = [s for s in sess if (s + pd.Timedelta(hours=16, minutes=30)) <= now_et.tz_localize(None)]
if not a.asof and done and last < done[-1]: warn.append(f"prices end {last.date()} but {done[-1].date()} should be available")
from market_agent.text import health
bad = health.report(con); bad = bad[~bad.status.isin(["OK"])]
if len(bad) and not a.asof: warn.append("stale/failed sources: " + ", ".join(bad.source))

stocks = [c for c in P["C"].columns if c in ft.load_sector_map(con)]
raw = live.load_raw(con, stocks + ["SPY"])
replay = bool(a.asof)

# 1) update the paper ledger with whatever the market did since the last run
sig = con.execute("SELECT * FROM paper_signals").df()
if not replay and len(sig):
    upd = live.track(sig, raw)
    if len(upd): live.save_updates(con, upd)
    print(f"ledger updated: {len(upd)} open/pending signals re-evaluated")

out = ROOT / "reports" / (f"{now_et.date()}_pre_open.md" if a.mode == "pre_open" and not a.asof else f"{(a.asof or str(last.date()))}_{a.mode}.md")
if a.mode == "post_close":
    stat = con.execute("SELECT status, count(*) FROM paper_signals WHERE status IN ('pending','open') GROUP BY 1").fetchall()
    taken = sum(n for _, n in stat); blocked = {r[0] for r in con.execute("SELECT ticker FROM paper_signals WHERE status IN ('pending','open')").fetchall()}
    equity = 100_000 + (con.execute("SELECT coalesce(sum(pnl),0) FROM paper_signals WHERE status='closed'").fetchone()[0])
    try:
        from market_agent.broker import AlpacaPaper
        equity = float(AlpacaPaper().account()["equity"])
    except Exception as e:
        warn.append(f"Alpaca equity unavailable ({type(e).__name__}); sizing from ledger equity")
    last, reactions = live.generate(con, P, a.asof or last, equity, Params().max_positions - taken, blocked)
    if not replay and len(reactions):
        n = live.insert_signals(con, reactions[reactions.status == "pending"])
        print(f"{len(reactions)} earnings reactions evaluated | {n} new pending signals | equity used ${equity:,.0f}")
        reactions = con.execute("SELECT * FROM paper_signals WHERE signal_date=?", [last.date()]).df() if n or len(reactions) else reactions
        # keep skipped decisions in the report too
        sk = live.generate(con, P, last, equity, 0, blocked)[1]; sk = sk[sk.status == "skipped"]
        reactions = pd.concat([reactions[reactions.status.isin(["pending", "open", "closed"])], sk[~sk.ticker.isin(reactions.ticker)]])
    text = live.render_post_close(con, P, raw, last, reactions, warn, ctx=not replay)
else:
    text = live.render_pre_open(con, P, raw, last, now_et.tz_localize(None).normalize(), warn)
out.write_text(text); print(f"report -> {out}")
