"""Collect historical earnings 8-Ks (Item 2.02) for the S&P 500 from SEC submissions JSON.
Stores exact SEC acceptance timestamps (UTC) -> point-in-time safe.
    .venv/bin/python scripts/fetch_sec_history.py
"""
import threading, time, requests
import pandas as pd
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from market_agent.db import connect
from market_agent.text import fetch

UA = fetch.sec_agent(); assert UA, "SEC_USER_AGENT missing in .env"
FROM = "2015-06-01"
lock, last = threading.Lock(), [0.0]

def get(url):
    with lock:                                   # global limiter: <= ~8 requests/second
        wait = last[0] + 0.125 - time.time()
        if wait > 0: time.sleep(wait)
        last[0] = time.time()
    r = requests.get(url, headers={"User-Agent": UA}, timeout=30); r.raise_for_status(); return r.json()

def rows_from(block, tickers, cik):
    out = []
    for i, form in enumerate(block.get("form", [])):
        items = block["items"][i] if block.get("items") else ""
        if form != "8-K" or "2.02" not in items.split(","): continue
        if block["filingDate"][i] < FROM: continue
        ts = block["acceptanceDateTime"][i]
        out.append((tickers[0], ",".join(tickers), cik, block["accessionNumber"][i], block["filingDate"][i],
                    datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None), items))
    return out

def company(args):
    cik, tickers = args
    try:
        j = get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        rows = rows_from(j["filings"]["recent"], tickers, cik)
        for f in j["filings"].get("files", []):
            if f.get("filingTo", "9999") >= FROM:
                rows += rows_from(get(f"https://data.sec.gov/submissions/{f['name']}"), tickers, cik)
        return rows, None
    except Exception as e:
        return [], f"{tickers[0]}: {type(e).__name__} {str(e)[:60]}"

con = connect()
u = {r[0] for r in con.execute("SELECT DISTINCT ticker FROM universe WHERE market='US'").fetchall()}
cmap = fetch.sec_cik_tickers(UA, u); print(f"{len(cmap)} companies", flush=True)
allrows, errs = [], []
with ThreadPoolExecutor(4) as ex:
    for n, (rows, err) in enumerate(ex.map(company, cmap.items()), 1):
        allrows += rows
        if err: errs.append(err)
        if n % 50 == 0: print(f"  {n}/{len(cmap)} companies, {len(allrows)} earnings 8-Ks, {len(errs)} errors", flush=True)
df = pd.DataFrame(allrows, columns=["ticker", "all_tickers", "cik", "accession", "filing_date", "accepted_at", "items"])
df["ingested_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
con.register("ev", df)
con.execute("CREATE OR REPLACE TABLE sec_earnings_events AS SELECT * FROM ev")
print(f"saved {len(df)} events | errors: {len(errs)}", errs[:5])
