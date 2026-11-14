"""Fast SEC path (every 15 min in market hours): new 8-K filings + their press-release text, so the agent reads the
primary source instead of a news site's rewrite hours later.   .venv/bin/python scripts/sec_fast.py [--days 3] [--limit 80]"""
import argparse
from datetime import timedelta
from market_agent.db import connect
from market_agent.text import fetch, store

ap = argparse.ArgumentParser(); ap.add_argument("--days", type=int, default=3); ap.add_argument("--limit", type=int, default=80)
a = ap.parse_args()
ua = fetch.sec_agent()
if not ua: raise SystemExit("SEC_USER_AGENT missing in .env")
con = connect(); linker = store.make_linker(con); t0 = store.now_utc()
u = {r[0] for r in con.execute("SELECT DISTINCT ticker FROM universe WHERE market='US'").fetchall()}
docs, ev, failed = fetch.fetch_sec_recent(fetch.sec_cik_tickers(ua, u), ua, since=t0 - timedelta(days=a.days))
res = store.store_docs(con, docs, linker); res["new_earnings_events"] = store.save_earnings_events(con, ev)
res.update(store.fetch_missing_bodies(con, ua, a.days, a.limit)); res["failed_companies"] = failed
store.log_run(con, "text:sec_fast", t0, res.get("new", 0), "ok" if failed <= 25 else "error", None if failed <= 25 else f"{failed} failed")
print(res)
if failed > 25: raise SystemExit(f"{failed} SEC company fetches failed")
