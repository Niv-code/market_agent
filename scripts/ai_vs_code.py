"""Test A1: does the AI reader beat a code-only agent? Rules: docs/PRE_REGISTRATION_ai_vs_code.md (written first).
Runs on the laptop with its own database (data/research/ai_vs_code.duckdb), never touching the live server or market.duckdb.
    .venv/bin/python scripts/ai_vs_code.py filings     # SEC: every 8-K of every listed company since 2015-07 (free, ~30 min)
    .venv/bin/python scripts/ai_vs_code.py prices      # Alpaca: daily prices of those companies since 2015 (free, ~20 min)
    .venv/bin/python scripts/ai_vs_code.py prepare     # shared filters, training of the code agent, the fixed sample
    .venv/bin/python scripts/ai_vs_code.py read        # the AI reads the sample (costs money: hard cap $4.00)
    .venv/bin/python scripts/ai_vs_code.py evaluate    # the decision, by the pre-registered rule
"""
from __future__ import annotations
import argparse, json, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import duckdb, numpy as np, pandas as pd, requests

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data/research/ai_vs_code.duckdb"
EXCHANGES = {"Nasdaq", "NYSE", "CBOE"}
SINCE = "2015-07-01"

def db():
    DB.parent.mkdir(parents=True, exist_ok=True); return duckdb.connect(str(DB))

# ------------------------------------------------------------------ step 1: filings
class SecClient:
    """SEC allows 10 requests a second; stay at 8."""
    def __init__(self, ua): self.s = requests.Session(); self.s.headers["User-Agent"] = ua; self.lock = threading.Lock(); self.last = 0.0
    def get(self, url, tries=4):
        for k in range(tries):
            with self.lock:
                w = self.last + 0.125 - time.time()
                if w > 0: time.sleep(w)
                self.last = time.time()
            try:
                r = self.s.get(url, timeout=30)
                if r.status_code == 404: return None
                if r.status_code in (429, 503): time.sleep(5 * (k + 1)); continue
                r.raise_for_status(); return r.json()
            except requests.RequestException:
                time.sleep(2 * (k + 1))
        raise RuntimeError(f"SEC failed: {url}")

def _rows(block: dict, cik: int) -> list[tuple]:
    out = []
    for i, form in enumerate(block.get("form", [])):
        if form != "8-K" or block["filingDate"][i] < SINCE: continue
        ts = (block.get("acceptanceDateTime") or block["filingDate"])[i]
        out.append((cik, block["accessionNumber"][i], ts, block["filingDate"][i], (block.get("items") or [""] * (i + 1))[i],
                    block["primaryDocument"][i]))
    return out

def step_filings():
    from market_agent.text import fetch
    sec = SecClient(fetch.sec_agent())
    j = sec.get("https://www.sec.gov/files/company_tickers_exchange.json")
    cos = pd.DataFrame(j["data"], columns=j["fields"])
    cos = cos[cos.exchange.isin(EXCHANGES)]
    comp = cos.groupby("cik").agg(name=("name", "first"), ticker=("ticker", "first"), exchange=("exchange", "first"),
                                  all_tickers=("ticker", lambda x: ",".join(x))).reset_index()
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS companies (cik BIGINT PRIMARY KEY, name VARCHAR, ticker VARCHAR, exchange VARCHAR, all_tickers VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS filings (cik BIGINT, accession VARCHAR PRIMARY KEY, accepted VARCHAR, filed DATE, items VARCHAR, primary_doc VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS fetched (cik BIGINT PRIMARY KEY)")
    con.register("c", comp); con.execute("INSERT OR REPLACE INTO companies SELECT cik, name, ticker, exchange, all_tickers FROM c")
    done = {r[0] for r in con.execute("SELECT cik FROM fetched").fetchall()}
    todo = [int(c) for c in comp.cik if int(c) not in done]
    print(f"{len(comp)} companies, {len(todo)} to fetch", flush=True)

    def one(cik):
        s = sec.get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        if not s: return cik, []
        rows = _rows(s["filings"]["recent"], cik)
        for f in s["filings"].get("files", []):
            if f.get("filingTo", "9999") >= SINCE:
                b = sec.get(f"https://data.sec.gov/submissions/{f['name']}")
                if b: rows += _rows(b, cik)
        return cik, rows

    n = 0; t0 = time.time()
    with ThreadPoolExecutor(4) as ex:
        for cik, rows in ex.map(one, todo):
            if rows: con.executemany("INSERT OR IGNORE INTO filings VALUES (?,?,?,?,?,?)", rows)
            con.execute("INSERT OR IGNORE INTO fetched VALUES (?)", [cik]); n += 1
            if n % 500 == 0: print(f"  {n}/{len(todo)} companies, {time.time() - t0:.0f}s", flush=True)
    print(con.execute("SELECT count(*), count(DISTINCT cik), min(filed), max(filed) FROM filings").fetchall())

def step_filings_zip(path=ROOT / "data/research/submissions.zip"):
    """The same as step_filings, from SEC's nightly bulk file (one download instead of ~40,000 requests)."""
    import zipfile
    from market_agent.text import fetch
    sec = SecClient(fetch.sec_agent())
    j = sec.get("https://www.sec.gov/files/company_tickers_exchange.json")
    cos = pd.DataFrame(j["data"], columns=j["fields"]); cos = cos[cos.exchange.isin(EXCHANGES)]
    comp = cos.groupby("cik").agg(name=("name", "first"), ticker=("ticker", "first"), exchange=("exchange", "first"),
                                  all_tickers=("ticker", lambda x: ",".join(x))).reset_index()
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS companies (cik BIGINT PRIMARY KEY, name VARCHAR, ticker VARCHAR, exchange VARCHAR, all_tickers VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS filings (cik BIGINT, accession VARCHAR PRIMARY KEY, accepted VARCHAR, filed DATE, items VARCHAR, primary_doc VARCHAR)")
    con.execute("CREATE TABLE IF NOT EXISTS fetched (cik BIGINT PRIMARY KEY)")
    con.register("c", comp); con.execute("INSERT OR REPLACE INTO companies SELECT cik, name, ticker, exchange, all_tickers FROM c")
    z = zipfile.ZipFile(path); names = set(z.namelist()); t0 = time.time(); rows = []
    for k, cik in enumerate(int(c) for c in comp.cik):
        main = f"CIK{cik:010d}.json"
        if main not in names: continue
        s = json.loads(z.read(main)); rows += _rows(s["filings"]["recent"], cik)
        for f in s["filings"].get("files", []):
            if f.get("filingTo", "9999") >= SINCE and f["name"] in names: rows += _rows(json.loads(z.read(f["name"])), cik)
        if len(rows) > 200_000: _insert(con, rows); rows = []
        if k % 1000 == 0: print(f"  {k}/{len(comp)} companies, {time.time() - t0:.0f}s", flush=True)
    if rows: _insert(con, rows)
    print(con.execute("SELECT count(*), count(DISTINCT cik), min(filed), max(filed) FROM filings").fetchall())

def _insert(con, rows, table="filings", cols=("cik", "accession", "accepted", "filed", "items", "primary_doc")):
    """DuckDB inserts row by row are slow: insert a whole DataFrame at once."""
    df = pd.DataFrame(rows, columns=list(cols)).drop_duplicates(cols[1] if table == "filings" else list(cols[:2]))
    con.register("_rows", df); con.execute(f"INSERT OR IGNORE INTO {table} SELECT * FROM _rows"); con.unregister("_rows")

# ------------------------------------------------------------------ step 2: prices
def alpaca_symbol(t: str) -> str: return t.replace("-", ".")

def step_prices(start="2015-01-01", end="2026-12-24"):
    from market_agent.broker import AlpacaPaper
    h = AlpacaPaper().h; con = db()
    con.execute("CREATE TABLE IF NOT EXISTS bars (ticker VARCHAR, d DATE, o DOUBLE, h DOUBLE, l DOUBLE, c DOUBLE, v DOUBLE, PRIMARY KEY (ticker, d))")
    con.execute("CREATE TABLE IF NOT EXISTS priced (ticker VARCHAR PRIMARY KEY)")
    want = [r[0] for r in con.execute("""SELECT DISTINCT c.ticker FROM companies c JOIN filings f USING (cik)""").fetchall()] + ["SPY"]
    done = {r[0] for r in con.execute("SELECT ticker FROM priced").fetchall()}
    todo = [t for t in want if t not in done]; print(f"{len(todo)} tickers to price", flush=True)
    last = [0.0]
    def get(params):
        for k in range(5):
            w = last[0] + 0.32 - time.time()                    # Alpaca free data: 200 requests a minute
            if w > 0: time.sleep(w)
            last[0] = time.time()
            r = requests.get("https://data.alpaca.markets/v2/stocks/bars", headers=h, params=params, timeout=60)
            if r.status_code == 429: time.sleep(10 * (k + 1)); continue
            r.raise_for_status(); return r.json()
        raise RuntimeError("Alpaca kept refusing")
    t0 = time.time()
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]; amap = {alpaca_symbol(t): t for t in batch}; tok = None; rows = []
        while True:
            p = dict(symbols=",".join(amap), timeframe="1Day", start=start, end=end, adjustment="all", feed="sip", limit=10000)
            if tok: p["page_token"] = tok
            j = get(p)
            for sym, bars in (j.get("bars") or {}).items():
                rows += [(amap.get(sym, sym), b["t"][:10], b["o"], b["h"], b["l"], b["c"], b["v"]) for b in bars]
            tok = j.get("next_page_token")
            if not tok: break
        if rows: _insert(con, rows, "bars", ("ticker", "d", "o", "h", "l", "c", "v"))
        con.executemany("INSERT OR IGNORE INTO priced VALUES (?)", [[t] for t in batch])
        if (i // 50) % 10 == 0: print(f"  {i + len(batch)}/{len(todo)} tickers, {len(rows)} bars in batch, {time.time() - t0:.0f}s", flush=True)
    print(con.execute("SELECT count(*), count(DISTINCT ticker), min(d), max(d) FROM bars").fetchall())

# ------------------------------------------------------------------ step 3: shared filters, code agent, sample
HORIZON, COST = 10, 0.001
TRAIN = ("2016-01-01", "2021-12-31")
WINDOWS = {"after_cutoff": ("2025-07-01", "2026-12-08", 2800, False), "before_cutoff": ("2022-01-01", "2025-06-30", 1700, True)}
SEED = 20261228

def _sessions(lo="2015-01-01", hi="2027-01-31") -> pd.DatetimeIndex:
    import exchange_calendars as xc
    return xc.get_calendar("XNYS").sessions_in_range(lo, hi).tz_localize(None)

def _features(g: pd.DataFrame, spy_ret: pd.Series | None = None) -> pd.DataFrame:
    """The live agent's features (market_agent/features.py formulas) for one stock, by session, plus its beta to SPY."""
    from market_agent.features import _wilder
    C, H, L, V = g.c, g.h, g.l, g.v
    f = pd.DataFrame(index=g.index)
    f["price"] = C; f["dvol"] = (C * V).rolling(20).mean(); f["ret1"] = C.pct_change(); f["ret5"] = C.pct_change(5)
    f["c50"] = C / C.rolling(50).mean() - 1; f["c200"] = C / C.rolling(200).mean() - 1
    tr = np.maximum(H - L, np.maximum((H - C.shift()).abs(), (L - C.shift()).abs())); f["atr_pct"] = _wilder(tr, 14) / C
    d = C.diff(); f["rsi"] = 100 - 100 / (1 + _wilder(d.clip(lower=0), 14) / _wilder(-d.clip(upper=0), 14))
    if spy_ret is not None:
        r = C.pct_change(fill_method=None); m = spy_ret.reindex(r.index)
        f["beta"] = r.rolling(252, min_periods=126).cov(m) / m.rolling(252, min_periods=126).var()
    return f

def shared_filter(x) -> str | None:
    """The live agent's filters (advisor.filter_reason with Params defaults) plus regime, earnings and takeover rules."""
    from market_agent.agent import advisor as adv
    from market_agent.backtest import Params
    p = Params()
    ctx = dict(price=x.price, dvol=x.dvol, rsi=x.rsi, ret5=x.ret5, ret1=x.ret1, c50=x.c50, c200=x.c200, atr_pct=x.atr_pct)
    why = adv.filter_reason(ctx, p)
    if why: return why
    if not x.regime: return "market below its 200-day average"
    if x.next_earn_days is not None and 0 <= x.next_earn_days <= adv.BLACKOUT_DAYS: return "earnings expected within 10 days"
    if x.taken_over: return "change of control in the last 30 days"
    return None

def step_prepare():
    from market_agent.agent import forward as fw
    con = db(); S = _sessions()
    f = con.execute("""SELECT f.*, c.ticker, c.name FROM filings f JOIN companies c USING (cik)""").df()
    f["acc_utc"] = pd.to_datetime(f.accepted.str.replace("Z", "", regex=False).str.slice(0, 19))
    f = f.sort_values("acc_utc").reset_index(drop=True)
    f["entry"] = [fw.entry_session(t, S) for t in f.acc_utc]
    f = f[f.entry.notna()].copy(); f["entry"] = pd.to_datetime(f.entry)
    pos = S.get_indexer(f.entry); f["decide"] = S[pos - 1]; f["exit"] = [S[i + HORIZON] if i + HORIZON < len(S) else pd.NaT for i in pos]
    # earnings and takeover history from the filings themselves (known at the filing time)
    is_e = f["items"].fillna("").str.contains("2.02", regex=False); is_t = f["items"].fillna("").str.contains("5.01", regex=False)
    f["last_earn"] = f.acc_utc.where(is_e).groupby(f.cik).ffill(); f["last_take"] = f.acc_utc.where(is_t).groupby(f.cik).ffill()
    f["next_earn_days"] = ((f.last_earn + pd.Timedelta(days=91)) - f.acc_utc).dt.total_seconds() / 86400
    f["taken_over"] = ((f.acc_utc - f.last_take).dt.total_seconds() / 86400).le(30)
    spy = con.execute("SELECT d, c FROM bars WHERE ticker='SPY' ORDER BY d").df(); spy["d"] = pd.to_datetime(spy.d)
    spy = spy.set_index("d").c.reindex(S).ffill(limit=3); spy200 = spy.rolling(200).mean()
    out = []
    groups = list(f.groupby("ticker")); t0 = time.time()
    for k, (t, ft) in enumerate(groups):
        g = con.execute("SELECT d, o, h, l, c, v FROM bars WHERE ticker=? ORDER BY d", [t]).df()
        if g.empty: continue
        g["d"] = pd.to_datetime(g.d); g = g.set_index("d").reindex(S[(S >= g.d.min()) & (S <= g.d.max())])   # NYSE sessions only
        feats = _features(g, spy.pct_change(fill_method=None))
        x = feats.reindex(ft.decide).reset_index(drop=True); ft = ft.reset_index(drop=True).join(x)
        ce, cx = g.c.reindex(ft.entry).to_numpy(), g.c.reindex(ft.exit).to_numpy()
        se, sx = spy.reindex(ft.entry).to_numpy(), spy.reindex(ft.exit).to_numpy()
        ft["result"] = (cx / ce - 1) - (sx / se - 1) - COST
        ft["result_beta"] = (cx / ce - 1) - ft.beta.to_numpy() * (sx / se - 1) - COST
        ft["regime"] = (spy.reindex(ft.decide) > spy200.reindex(ft.decide)).to_numpy()
        out.append(ft)
        if k % 1000 == 0: print(f"  {k}/{len(groups)} stocks, {time.time() - t0:.0f}s", flush=True)
    ev = pd.concat(out, ignore_index=True)
    ev["next_earn_days"] = ev.next_earn_days.astype(object).where(ev.next_earn_days.notna(), None)
    ev["why"] = [shared_filter(x) for x in ev.itertuples()]
    ev["passes"] = ev.why.isna() & ev.result.notna()
    keep = ["cik", "ticker", "name", "accession", "accepted", "acc_utc", "last_earn", "items", "primary_doc", "entry", "exit", "price", "dvol",
            "ret1", "ret5", "rsi", "c50", "c200", "atr_pct", "beta", "regime", "why", "passes", "result", "result_beta"]
    con.execute("DROP TABLE IF EXISTS events"); con.register("ev", ev[keep]); con.execute("CREATE TABLE events AS SELECT * FROM ev")
    print(con.execute("SELECT count(*), sum(passes::INT), count(DISTINCT ticker) FROM events").fetchall(), "events, passing, stocks")
    print(ev.why.value_counts().head(12).to_string())

    # code agent: buy codes from the training years only
    tr = ev[ev.passes & (ev.acc_utc >= TRAIN[0]) & (ev.acc_utc <= TRAIN[1] + " 23:59")]
    rows = []
    for code, g in tr.assign(code=tr["items"].fillna("").str.split(",")).explode("code").groupby("code"):
        code = code.strip()
        if not code or code == "9.01": continue
        r = g.result; n = len(r); m = r.mean(); t = m / (r.std(ddof=1) / np.sqrt(n)) if n > 1 and r.std() > 0 else 0.0
        rows.append(dict(code=code, n=n, mean=m, t=t, buy=bool(n >= 300 and m >= 0.001 and t >= 2.0)))
    rules = pd.DataFrame(rows).sort_values("t", ascending=False)
    con.execute("DROP TABLE IF EXISTS code_rules"); con.register("r", rules); con.execute("CREATE TABLE code_rules AS SELECT * FROM r")
    print("\ncode agent, training 2016-2021 (mean 10-day result after SPY and costs):")
    print(rules.to_string(index=False, formatters={"mean": "{:+.2%}".format, "t": "{:.1f}".format}))

    # the fixed sample
    rng = np.random.default_rng(SEED); parts = []
    for w, (lo, hi, n, masked) in WINDOWS.items():
        pool = ev[ev.passes & (ev.acc_utc >= lo) & (ev.acc_utc <= hi + " 23:59")].sort_values("accession")
        pick = pool.iloc[np.sort(rng.choice(len(pool), size=min(n, len(pool)), replace=False))].assign(window=w, masked=masked)
        parts.append(pick); print(f"sample {w}: {len(pick)} of {len(pool)} filings that pass the shared filters")
    smp = pd.concat(parts)[["accession", "window", "masked"]]
    con.execute("DROP TABLE IF EXISTS sample"); con.register("s", smp); con.execute("CREATE TABLE sample AS SELECT * FROM s")

# ------------------------------------------------------------------ step 4: the AI reads the sample (costs money)
JOB_CAP, CHECK_AT = 5.10, 200
_SUFFIX = r"(?i)[,.]?\s+(inc|corp|corporation|co|company|ltd|limited|plc|holdings?|group|lp|llc|n\.?v|s\.?a|ag|se|trust|bancorp)\.?$"

def name_core(name: str) -> str:
    import re
    n = (name or "").strip()
    for _ in range(3): n = re.sub(_SUFFIX, "", n).strip()
    return n

def mask(text: str, name: str, ticker: str) -> str:
    """Hide the company: its name (with and without the legal suffix) and its ticker. Imperfect by nature (product names
    and executives stay), which the pre-registration says."""
    import re
    out = text or ""
    for n in sorted({name or "", name_core(name)}, key=len, reverse=True):
        if len(n) >= 3: out = re.sub(re.escape(n), "the Company", out, flags=re.I)
    if ticker: out = re.sub(rf"\b{re.escape(ticker)}\b", "XXXX", out)
    return out

def summary_of(items: str) -> str:
    from market_agent.text.fetch import SEC_ITEMS
    xs = [x.strip() for x in (items or "").split(",") if x.strip()]
    return "; ".join(f"Item {x}: {SEC_ITEMS.get(x, '')}".strip() for x in xs)

def read_one(cur, row, ua, budget) -> dict:
    """One filing through the live pipeline: text -> Flash -> (Pro) -> live score -> BUY or not."""
    from types import SimpleNamespace
    from market_agent import llm
    from market_agent.agent import advisor as adv, catalyst as cat
    from market_agent.text import fetch
    url = f"https://www.sec.gov/Archives/edgar/data/{row.cik}/{row.accession.replace('-', '')}/{row.primary_doc}"
    kind, body = fetch.filing_text(url, ua)
    name, tk = row.name, row.ticker
    title, summ = f"8-K - {name} ({tk})", summary_of(row.items)
    if row.masked: title, body, tk = "8-K - the Company (XXXX)", mask(body, name, row.ticker), "XXXX"
    d = SimpleNamespace(doc_id=row.accession, source="sec_8-K", published_at=row.acc_utc, title=title, summary=summ, tickers=[tk], body=body)
    hay = f"{title} {summ} {body[:3000]}"; cost = 0.0; out = dict(accession=row.accession, kind=kind, chars=len(body))
    if len(body) <= 200:                                   # the live agent never reads an 8-K with almost no text
        out.update(flash="[]", pro="[]", flash_rejects=0, pro_rejects=0, score=0.0, top_mag=0, top_event="", stale="", ai_buy=False, cost=0.0)
        return out
    def run(tier, purpose):
        nonlocal cost
        budget.check()
        r = llm.chat(cur, tier, cat.build_messages(d, [tk]), purpose, max_tokens=800, thinking=False)
        budget.add(r["cost_usd"]); cost += r["cost_usd"]
        ok, bad = cat.verify(r["text"], hay, [tk]); return ok, bad, r["text"]
    fl, fbad, ftext = run("bulk", "a1_flash"); pro, pbad, ptext = [], [], ""
    if any(c["direction"] != "neutral" and c["magnitude"] >= 2 for c in fl): pro, pbad, ptext = run("deep", "a1_pro")
    rows = [dict(doc_id=row.accession, ticker=tk, event=c["event"], direction=c["direction"], magnitude=c["magnitude"],
                 confidence=c["confidence"], reason=c["reason"], title=title, source="sec_8-K", reliability=1.0,
                 published_at=row.acc_utc, pro_ran=int(bool(ptext)),
                 pro_agrees=sum(p["direction"] == c["direction"] for p in pro),
                 pro_conflict=sum(p["direction"] != c["direction"] for p in pro)) for c in fl]
    sc = adv.score_catalysts(pd.DataFrame(rows), pd.Timestamp(row.acc_utc)) if rows else pd.DataFrame()
    buy, score, mag, event, why = False, 0.0, 0, "", ""
    if len(sc):
        r0 = sc.iloc[0]; score, mag, event = float(r0.score), int(r0.top_mag), str(r0.top_event)
        if score >= adv.MIN_SCORE and mag >= adv.MIN_MAG:
            last = {tk: pd.Timestamp(row.last_earn)} if pd.notna(row.last_earn) else {}
            why = adv.stale_reason(event, tk, last, pd.Timestamp(row.acc_utc)) or ""
            buy = not why
    out.update(flash=json.dumps(fl), pro=json.dumps(pro), flash_rejects=len(fbad), pro_rejects=len(pbad), score=score,
               top_mag=mag, top_event=event, stale=why, ai_buy=buy, cost=cost)
    return out

class Budget:
    """The one-time job cap, shared by all reader threads. Counts every dollar this job spent, on any day."""
    def __init__(self, spent): self.spent = spent; self.lock = threading.Lock()
    def check(self):
        with self.lock:
            if self.spent + 0.01 > JOB_CAP: raise RuntimeError(f"job cap reached: ${self.spent:.2f} of ${JOB_CAP:.2f}")
    def add(self, c):
        with self.lock: self.spent += c

def step_read(workers=10):
    from market_agent import llm
    from market_agent.text import fetch
    con = db(); llm.ensure_tables(con)
    llm.CFG["daily_cap_usd"] = JOB_CAP              # this process only: the job's own cap below is the real limit
    con.execute("""CREATE TABLE IF NOT EXISTS ai_reads (accession VARCHAR PRIMARY KEY, kind VARCHAR, chars INT, flash VARCHAR, pro VARCHAR,
                   flash_rejects INT, pro_rejects INT, score DOUBLE, top_mag INT, top_event VARCHAR, stale VARCHAR, ai_buy BOOLEAN, cost DOUBLE)""")
    todo = con.execute("""SELECT e.cik, e.ticker, e.name, e.accession, e.acc_utc, e.last_earn, e.items, e.primary_doc, s.masked, s.window
                          FROM sample s JOIN events e USING (accession) WHERE accession NOT IN (SELECT accession FROM ai_reads)
                          ORDER BY hash(accession)""").df()        # a fixed, mixed order: the cost check sees both windows
    spent = con.execute("SELECT coalesce(sum(cost_usd), 0) FROM llm_usage WHERE purpose LIKE 'a1_%'").fetchone()[0]
    done = con.execute("SELECT count(*) FROM ai_reads").fetchone()[0]; total = done + len(todo)
    budget = Budget(spent); ua = fetch.sec_agent(); lock = threading.Lock(); errors = []
    print(f"{len(todo)} filings to read, {done} done, ${spent:.2f} spent so far", flush=True)
    def work(row):
        cur = con.cursor()
        try: return read_one(cur, row, ua, budget)
        except RuntimeError as e:
            if "job cap" in str(e): raise
            errors.append(f"{row.accession}: {e}"); return None
        except Exception as e:
            errors.append(f"{row.accession}: {type(e).__name__} {e}"); return None
        finally: cur.close()
    rows = list(todo.itertuples()); i = 0
    while i < len(rows):
        n_done = con.execute("SELECT count(*) FROM ai_reads").fetchone()[0]
        step = CHECK_AT - n_done if n_done < CHECK_AT else 300
        chunk = rows[i:i + max(step, 1)]; i += len(chunk)
        with ThreadPoolExecutor(workers) as ex:
            for r in ex.map(work, chunk):
                if r:
                    with lock:
                        con.execute("INSERT OR REPLACE INTO ai_reads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                    [r[k] for k in ("accession", "kind", "chars", "flash", "pro", "flash_rejects", "pro_rejects",
                                                    "score", "top_mag", "top_event", "stale", "ai_buy", "cost")])
        n_done = con.execute("SELECT count(*) FROM ai_reads").fetchone()[0]
        proj = budget.spent / max(n_done, 1) * total
        print(f"  {n_done}/{total} read, ${budget.spent:.2f} spent, projected ${proj:.2f}, {len(errors)} errors", flush=True)
        if n_done == CHECK_AT and proj > JOB_CAP:            # the one cost check the rules call for, after the first 200
            print(f"STOP: the projected cost ${proj:.2f} is above the ${JOB_CAP:.2f} cap. Ask the user before going on."); break
    for e in errors[:10]: print("  error:", e)

# ------------------------------------------------------------------ step 5: the decision
def step_evaluate(draws=10_000):
    con = db()
    df = con.execute("""SELECT s.window, s.masked, e.accession, e.ticker, e.acc_utc, e.entry, e.items, e.result, e.result_beta,
                               a.ai_buy, a.score, a.top_event, a.accession IS NOT NULL AS was_read
                        FROM sample s JOIN events e USING (accession) LEFT JOIN ai_reads a USING (accession)""").df()
    n_unread = int((~df.was_read).sum())
    if n_unread: print(f"NOTE: {n_unread} sampled filings were not read (errors or the cap); both agents are judged on the read ones only")
    df = df[df.was_read].copy(); df["ai_buy"] = df.ai_buy.astype(bool)
    rules = con.execute("SELECT code FROM code_rules WHERE buy").df().code.tolist()
    df["code_buy"] = df["items"].fillna("").map(lambda s: any(x.strip() in rules for x in s.split(","))) if rules else True
    df = df.sort_values("acc_utc")
    for col in ("ai_buy", "code_buy"):                       # no second idea in the same stock within 5 calendar days
        last = {}; keep = []
        for r in df.itertuples():
            b = getattr(r, col)
            if b and r.ticker in last and (r.acc_utc - last[r.ticker]).days < 5: b = False
            if b: last[r.ticker] = r.acc_utc
            keep.append(b)
        df[col] = keep
    res = df.result.to_numpy(); A = df.ai_buy.to_numpy(); K = df.code_buy.to_numpy()
    week = pd.to_datetime(df.entry).dt.to_period("W").astype(str).to_numpy()
    lo, hi = week_interval(res, A, K, week, draws)
    m = lambda mask: (float(res[mask].mean()) if mask.sum() else float("nan"), int(mask.sum()), float((res[mask] > 0).mean()) if mask.sum() else float("nan"))
    ai, code, allf = m(A), m(K), m(np.ones(len(df), bool))
    diff = ai[0] - code[0]
    post = df.window.eq("after_cutoff").to_numpy(); ai_p, code_p = m(A & post), m(K & post)
    diff_post = ai_p[0] - code_p[0]
    rb = df.result_beta.to_numpy(); okb = np.isfinite(rb)
    diff_b = float(rb[A & okb].mean() - rb[K & okb].mean()) if (A & okb).any() and (K & okb).any() else float("nan")
    lo_b, hi_b = week_interval(np.nan_to_num(rb), A & okb, K & okb, week, draws)
    if ai[1] < 100: verdict = "UNCLEAR (fewer than 100 AI buys)"
    elif diff <= 0 or ai[0] <= 0: verdict = "AI LOSES"
    elif diff >= 0.005 and lo > 0 and ai[0] > 0 and diff_post > 0 and diff_b > 0 and lo_b > 0: verdict = "AI WINS"
    else: verdict = "UNCLEAR"
    print(f"code agent buy codes (training 2016-2021): {rules or 'none -> buys every filing'}")
    print(f"{'':14}{'mean':>8}{'buys':>7}{'hit':>7}")
    for k, v in (("AI agent", ai), ("code agent", code), ("every filing", allf), ("AI after cutoff", ai_p), ("code after cutoff", code_p)):
        print(f"{k:14}{v[0]:+8.2%}{v[1]:7d}{v[2]:7.0%}")
    for w in ("after_cutoff", "before_cutoff"):
        x = df.window.eq(w).to_numpy(); print(f"  {w}: AI {m(A & x)[0]:+.2%} ({m(A & x)[1]}), code {m(K & x)[0]:+.2%} ({m(K & x)[1]})")
    print(f"diff AI - code: {diff:+.2%} (90% interval by weeks {lo:+.2%} .. {hi:+.2%}); after the cutoff alone {diff_post:+.2%}")
    print(f"beta-adjusted diff: {diff_b:+.2%} (90% interval {lo_b:+.2%} .. {hi_b:+.2%})")
    rd = df[df.was_read]; P, N = (rd.score > 0).to_numpy(), (rd.score < 0).to_numpy(); r_rd = rd.result.to_numpy()
    if P.any() and N.any():
        plo, phi = week_interval(r_rd, P, N, pd.to_datetime(rd.entry).dt.to_period("W").astype(str).to_numpy(), draws)
        rho = pd.Series(rd.score.to_numpy()).corr(pd.Series(r_rd), method="spearman")
        print(f"(reported only) AI positive {r_rd[P].mean():+.2%} ({P.sum()}) vs AI negative {r_rd[N].mean():+.2%} ({N.sum()}): "
              f"{r_rd[P].mean() - r_rd[N].mean():+.2%} (90% {plo:+.2%} .. {phi:+.2%}); rank correlation of score with result {rho:+.3f}")
    print("VERDICT:", verdict)
    allk = con.execute("SELECT items, result FROM events WHERE passes AND acc_utc >= '2022-01-01'").df()
    if rules:
        cb = allk["items"].fillna("").map(lambda s: any(x.strip() in rules for x in s.split(",")))
        print(f"(extra) code agent on ALL test filings 2022+: {allk.result[cb].mean():+.2%} over {int(cb.sum())} buys; every filing {allk.result.mean():+.2%}")
    return dict(verdict=verdict, ai=ai, code=code, diff=diff, lo=lo, hi=hi, diff_post=diff_post, diff_beta=diff_b, lo_beta=lo_b)

def week_interval(res, A, K, week, draws=10_000, q=(0.05, 0.95)):
    """90% interval of mean(res[A]) - mean(res[K]) from a bootstrap of whole weeks (filings of a week move together)."""
    codes, w = np.unique(week, return_inverse=True); nw = len(codes)
    sA, nA = np.bincount(w, res * A, nw), np.bincount(w, A.astype(float), nw)
    sK, nK = np.bincount(w, res * K, nw), np.bincount(w, K.astype(float), nw)
    rng = np.random.default_rng(SEED); out = []
    for _ in range(max(draws // 1000, 1)):
        cnt = np.stack([np.bincount(rng.integers(0, nw, nw), minlength=nw) for _ in range(1000)]).astype(float)
        out.append(cnt @ sA / np.maximum(cnt @ nA, 1) - cnt @ sK / np.maximum(cnt @ nK, 1))
    lo, hi = np.quantile(np.concatenate(out), q); return float(lo), float(hi)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("step", choices=["filings", "filings_zip", "prices", "prepare", "read", "evaluate"]); a = ap.parse_args()
    {"filings": step_filings, "filings_zip": step_filings_zip, "prices": step_prices, "prepare": step_prepare, "read": step_read, "evaluate": step_evaluate}[a.step]()
