"""Persist documents: dedupe, link tickers, classify, embed, store. Point-in-time via ingested_at."""
from __future__ import annotations
import hashlib
from datetime import datetime, timezone
import numpy as np, pandas as pd
from .enrich import Linker, classify, embed, MODEL, RELIABILITY
from .fetch import RawDoc

DUP_SIM = 0.92        # cosine similarity above which two items are the same story
DUP_WINDOW_DAYS = 3

def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

def make_linker(con) -> Linker:
    u = con.execute("""SELECT ticker, name FROM universe
                       QUALIFY row_number() OVER (PARTITION BY ticker ORDER BY ingested_at DESC)=1""").fetchall()
    return Linker(u)

def doc_id(d: RawDoc) -> str:
    return hashlib.sha1(f"{d.source}|{d.url or d.title}".encode()).hexdigest()

def store_docs(con, docs: list[RawDoc], linker: Linker) -> dict:
    t0 = now_utc()
    uniq: dict[str, RawDoc] = {}                                # in-batch dedupe, MERGING tickers
    for d in docs:
        i = doc_id(d)
        if i in uniq: uniq[i].tickers = sorted(set(uniq[i].tickers) | set(d.tickers))
        else: uniq[i] = d
    if not uniq: return {"fetched": len(docs), "new": 0}
    ids = list(uniq)
    have = {r[0] for r in con.execute("SELECT doc_id FROM documents WHERE doc_id IN (SELECT unnest(?))", [ids]).fetchall()}
    new = {i: uniq[i] for i in ids if i not in have}
    # an already-stored article may now be tagged to more tickers (same URL under several feeds)
    merged = 0
    if have:
        old = dict(con.execute("SELECT doc_id, tickers FROM documents WHERE doc_id IN (SELECT unnest(?))",
                               [sorted(have)]).fetchall())
        for i in have:
            extra = sorted(set(uniq[i].tickers) - set(old[i] or []))
            if extra:
                con.execute("UPDATE documents SET tickers = list_sort(list_distinct(list_concat(tickers, ?))) "
                            "WHERE doc_id = ?", [extra, i]); merged += 1
    if not new: return {"fetched": len(docs), "new": 0, "tickers_merged": merged}

    rows = []
    for i, d in new.items():
        text = f"{d.title}. {d.summary}"
        t_link, m = linker.link(text)
        tickers = sorted(set(d.tickers) | set(t_link))
        method = d.link_method or m
        rows.append(dict(doc_id=i, source=d.source, source_type=d.source_type, title=d.title,
                         summary=d.summary[:2000], url=d.url, published_at=d.published_at or t0,
                         ingested_at=t0, tickers=tickers, link_method=method,
                         event_type=classify(d.title, d.summary, d.source),
                         reliability=RELIABILITY.get(d.source, 0.5)))
    df = pd.DataFrame(rows)

    vec = embed((df.title + ". " + df.summary.str[:500]).tolist())
    # near-duplicate grouping vs recent docs and within this batch
    lo = df.published_at.min() - pd.Timedelta(days=DUP_WINDOW_DAYS)
    rec = con.execute("""SELECT d.doc_id, d.dup_group, e.vec, d.published_at FROM documents d
                         JOIN doc_embeddings e USING(doc_id)
                         WHERE d.source_type <> 'filing' AND d.published_at >= ?""", [lo]).fetchall()
    ref_ids = [r[0] for r in rec]; ref_grp = [r[1] for r in rec]
    ref_pub = [pd.Timestamp(r[3]) for r in rec]
    n0 = len(rec); dim = vec.shape[1]
    ref = np.zeros((n0 + len(df), dim), np.float32)            # preallocated: no O(n^2) copying
    if n0: ref[:n0] = np.array([r[2] for r in rec], dtype=np.float32)
    n, groups = n0, []
    for k in range(len(df)):
        grp = df.doc_id[k]
        if df.source_type[k] == "filing":       # primary documents are unique; never grouped
            groups.append(grp); continue
        pk = pd.Timestamp(df.published_at[k])
        if n:
            s = ref[:n] @ vec[k]
            near = np.abs((np.array(ref_pub[:n], dtype="datetime64[ns]") - pk.to_datetime64())
                          / np.timedelta64(1, "D")) <= DUP_WINDOW_DAYS
            s = np.where(near, s, -1.0); j = int(s.argmax())
            if s[j] >= DUP_SIM: grp = ref_grp[j] or ref_ids[j]
        groups.append(grp)
        ref[n] = vec[k]; n += 1; ref_ids.append(df.doc_id[k]); ref_grp.append(grp); ref_pub.append(pk)
    df["dup_group"] = groups

    con.register("newdocs", df)
    con.execute("""INSERT OR IGNORE INTO documents SELECT doc_id, source, source_type, title, summary, url,
                   published_at, ingested_at, tickers, link_method, event_type, reliability, dup_group FROM newdocs""")
    emb = pd.DataFrame({"doc_id": df.doc_id, "model": MODEL, "vec": [v.tolist() for v in vec]})
    con.register("newemb", emb)
    con.execute("INSERT OR IGNORE INTO doc_embeddings SELECT doc_id, model, vec FROM newemb")
    return {"fetched": len(docs), "new": len(df), "tickers_merged": merged, "linked": int((df.tickers.str.len() > 0).sum()),
            "dups": int((df.dup_group != df.doc_id).sum())}

def store_macro(con, series_id: str, obs: list[tuple]) -> int:
    """Append only new or revised observations (keeps history of revisions)."""
    t0 = now_utc()
    cur = dict(con.execute("""SELECT obs_date, value FROM macro_series WHERE series_id=?
                              QUALIFY row_number() OVER (PARTITION BY obs_date ORDER BY ingested_at DESC)=1""",
                           [series_id]).fetchall())
    rows = [(series_id, d, v, t0) for d, v in obs
            if (pd.Timestamp(d).date() not in cur) or abs(cur[pd.Timestamp(d).date()] - v) > 1e-12]
    if rows:
        con.executemany("INSERT INTO macro_series VALUES (?,?,?,?)", rows)
    return len(rows)

def log_run(con, job: str, t0, rows: int, status: str, detail: str | None = None):
    con.execute("INSERT INTO ingest_log VALUES (?,?,?,?,?,?)", [job, t0, now_utc(), rows, status, detail])


def save_earnings_events(con, ev: list) -> int:
    """New 8-K item-2.02 accessions -> sec_earnings_events (also how we know when each company last reported)."""
    if not ev: return 0
    df = pd.DataFrame(ev, columns=["ticker", "all_tickers", "cik", "accession", "filing_date", "accepted_at", "items"])
    df["ingested_at"] = now_utc(); con.register("evn", df)
    return len(con.execute("""INSERT INTO sec_earnings_events SELECT * FROM evn
        WHERE accession NOT IN (SELECT accession FROM sec_earnings_events) RETURNING 1""").fetchall())

BODY_ITEMS = r"Item (1\.01|1\.03|2\.01|2\.02|2\.05|2\.06|3\.02|4\.02|5\.02|8\.01)"

def fetch_missing_bodies(con, ua: str, days=3, limit=80) -> dict:
    """Download the press-release text for recent 8-Ks that carry news (not just Reg FD / exhibits-only filings)."""
    from .fetch import filing_text
    rows = con.execute("""SELECT d.doc_id, d.url FROM documents d WHERE d.source='sec_8-K'
        AND d.published_at >= now()::TIMESTAMP - to_days(?) AND regexp_matches(d.summary, ?)
        AND NOT EXISTS (SELECT 1 FROM doc_bodies b WHERE b.doc_id=d.doc_id) ORDER BY d.published_at DESC LIMIT ?""",
        [days, BODY_ITEMS, limit]).fetchall()
    ok = bad = 0
    for doc_id_, url in rows:
        try: kind, text = filing_text(url, ua)
        except Exception: kind, text = "failed", ""; bad += 1
        else: ok += 1
        con.execute("INSERT OR REPLACE INTO doc_bodies VALUES (?,?,?,?)", [doc_id_, kind, text, now_utc()])
    return {"bodies_fetched": ok, "bodies_failed": bad}
