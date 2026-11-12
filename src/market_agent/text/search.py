"""Semantic search over stored documents (brute-force cosine; fine up to ~1e5 docs)."""
import numpy as np, pandas as pd
from .enrich import embed

def search(con, query: str, k=10, since: str | None = None, ticker: str | None = None,
           as_of: str | None = None, one_per_story=True) -> pd.DataFrame:
    """as_of: only documents we had INGESTED by this UTC time (point-in-time safe)."""
    where, args = ["1=1"], []
    if since: where.append("d.ingested_at >= ?"); args.append(since)
    if as_of: where.append("d.ingested_at <= ?"); args.append(as_of)
    if ticker: where.append("list_contains(d.tickers, ?)"); args.append(ticker)
    rows = con.execute(f"""SELECT d.doc_id, d.source, d.title, d.published_at, d.ingested_at, d.tickers,
                           d.event_type, d.reliability, d.dup_group, d.url, e.vec
                           FROM documents d JOIN doc_embeddings e USING(doc_id) WHERE {' AND '.join(where)}""", args).df()
    if rows.empty: return rows
    M = np.array(rows.pop("vec").tolist(), dtype=np.float32)
    rows["score"] = M @ embed([query])[0]
    rows = rows.sort_values("score", ascending=False)
    if one_per_story: rows = rows.drop_duplicates("dup_group")
    return rows.head(k).reset_index(drop=True)
