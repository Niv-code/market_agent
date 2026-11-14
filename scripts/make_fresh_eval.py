"""Fresh, never-seen eval sample (excludes every doc used before). Random, not stratified, so accuracy is unbiased.
    .venv/bin/python scripts/make_fresh_eval.py [--n 50]    -> data/eval/fresh_results.csv"""
import argparse
import pandas as pd
from market_agent.db import connect
from market_agent import llm
from market_agent.agent import catalyst as cat

ap = argparse.ArgumentParser(); ap.add_argument("--n", type=int, default=50); a = ap.parse_args()
con = connect(); cat.ensure_tables(con); alert = lambda m: print("ALERT:", m)
seen = set(pd.read_csv("data/eval/all_labels_both_models.csv").doc_id) | set(pd.read_csv("data/eval/label_me.csv").doc_id)
df = con.execute("""SELECT doc_id, source, title, summary, tickers, published_at FROM documents
    WHERE source_type='news' AND len(tickers)>0 AND dup_group=doc_id""").df()
df = df[~df.title.str.contains(cat.PROMO) & ~df.doc_id.isin(seen)]
sample = df.sample(a.n, random_state=21).reset_index(drop=True)
print(f"pool {len(df)} unseen items, sampled {len(sample)}")
rows = []
for i, d in enumerate(sample.itertuples()):
    rec = dict(doc_id=d.doc_id, title=d.title, summary=(d.summary or "")[:300], tickers=",".join(d.tickers))
    for m, tier in (("flash", "bulk"), ("pro", "deep")):
        r = cat.extract(con, d, tier, purpose="eval_fresh", notify=alert, store=False)
        top = max(r["valid"], key=lambda c: c["magnitude"], default=None)
        rec.update({f"{m}_ticker": top["ticker"] if top else "", f"{m}_event": top["event"] if top else "NONE",
                    f"{m}_direction": top["direction"] if top else "NONE", f"{m}_skipped": bool(r.get("skipped"))})
    rows.append(rec)
pd.DataFrame(rows).to_csv("data/eval/fresh_results.csv", index=False, encoding="utf-8-sig")
print(f"done. spent today ${llm.spent_today(con):.3f} of ${llm.CFG['daily_cap_usd']:.2f}")
