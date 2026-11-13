"""Run one text-ingestion pass over every configured source.
    .venv/bin/python scripts/ingest_text.py [--no-yahoo]
"""
import argparse, traceback
from market_agent.db import connect
from market_agent import env
from market_agent.text import fetch, store

ap = argparse.ArgumentParser(); ap.add_argument("--no-yahoo", action="store_true"); a = ap.parse_args()
con = connect(); linker = store.make_linker(con)

def run(job, fn):
    t0 = store.now_utc()
    try:
        res = fn(); store.log_run(con, f"text:{job}", t0, res.get("new", 0), "ok")
        print(f"{job:14} {res}")
    except Exception as e:
        store.log_run(con, f"text:{job}", t0, 0, "error", f"{type(e).__name__}: {e}")
        print(f"{job:14} FAILED {type(e).__name__}: {str(e)[:100]}")

for name in fetch.RSS:
    run(name, lambda n=name: store.store_docs(con, fetch.fetch_rss(n), linker))

if not a.no_yahoo:
    tickers = [r[0] for r in con.execute("""SELECT DISTINCT ticker FROM universe WHERE market='US'""").fetchall()]
    def yahoo():
        docs, failed = fetch.fetch_yahoo(tickers)
        res = store.store_docs(con, docs, linker); res["failed_tickers"] = len(failed); return res
    run("yahoo_ticker", yahoo)

ua = fetch.sec_agent()
if ua:
    from datetime import timedelta
    def sec():
        import pandas as pd
        u = {r[0] for r in con.execute("SELECT DISTINCT ticker FROM universe WHERE market='US'").fetchall()}
        docs, ev, failed = fetch.fetch_sec_recent(fetch.sec_cik_tickers(ua, u), ua, since=store.now_utc() - timedelta(days=30))
        res = store.store_docs(con, docs, linker); res["failed_companies"] = failed
        if ev:   # keep the earnings-event table current (new accessions only)
            df = pd.DataFrame(ev, columns=["ticker", "all_tickers", "cik", "accession", "filing_date", "accepted_at", "items"])
            df["ingested_at"] = store.now_utc(); con.register("evn", df)
            res["new_earnings_events"] = con.execute("""INSERT INTO sec_earnings_events SELECT * FROM evn
                WHERE accession NOT IN (SELECT accession FROM sec_earnings_events) RETURNING 1""").fetchall().__len__()
        if failed > 25: raise RuntimeError(f"{failed} SEC company fetches failed")
        return res
    run("sec_8-K", sec)            # one job covers 8-K / 10-K / 10-Q
else:
    print("sec_*          SKIPPED: set SEC_USER_AGENT in .env (SEC requires a contact in the User-Agent)")

key = env.get("FRED_API_KEY")
if key:
    def fred():
        n = sum(store.store_macro(con, s, fetch.fetch_fred(s, key)) for s in fetch.FRED_SERIES)
        return {"series": len(fetch.FRED_SERIES), "new": n}
    run("fred", fred)
else:
    print("fred           SKIPPED: set FRED_API_KEY in .env")
