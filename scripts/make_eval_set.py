"""Build the labeling spreadsheet. Both models label ~200 sampled news items; you check the ROWS WHERE THEY
DISAGREE plus a random 40% of the agreements.   .venv/bin/python scripts/make_eval_set.py [--n 200]"""
import argparse, json
import numpy as np, pandas as pd
from market_agent.db import connect
from market_agent import llm
from market_agent.agent import catalyst as cat

ap = argparse.ArgumentParser(); ap.add_argument("--n", type=int, default=200); a = ap.parse_args()
con = connect(); cat.ensure_tables(con); rng = np.random.default_rng(7)
alert = lambda m: print("ALERT:", m)

df = con.execute("""SELECT doc_id, source, title, summary, tickers, published_at, event_type FROM documents
    WHERE source_type='news' AND len(tickers)>0 AND dup_group=doc_id""").df()
df = df[~df.title.str.contains(cat.PROMO)]
# stratified by the cheap rule-based event type so rarer event types are represented
per = max(a.n // df.event_type.nunique(), 5)
sample = pd.concat([g.sample(min(len(g), per), random_state=7) for _, g in df.groupby("event_type")])
if len(sample) < a.n: sample = pd.concat([sample, df.drop(sample.index).sample(a.n - len(sample), random_state=7)])
sample = sample.head(a.n).reset_index(drop=True)
print(f"sampled {len(sample)} items; event mix: {sample.event_type.value_counts().to_dict()}")

rows = []
for i, d in enumerate(sample.itertuples()):
    rec = dict(doc_id=d.doc_id, title=d.title, summary=(d.summary or "")[:300], tickers=",".join(d.tickers), source=d.source)
    for tier in ("bulk", "deep"):
        r = cat.extract(con, d, tier, purpose="eval", notify=alert, store=False)
        top = max(r["valid"], key=lambda c: c["magnitude"], default=None)
        rec[f"{tier}_ticker"] = top["ticker"] if top else ""
        rec[f"{tier}_event"] = top["event"] if top else "NONE"
        rec[f"{tier}_direction"] = top["direction"] if top else "NONE"
        rec[f"{tier}_n_rejected"] = len(r["rejected"]); rec[f"{tier}_quote"] = top["quote"] if top else ""
    rows.append(rec)
    if (i + 1) % 25 == 0: print(f"  {i+1}/{len(sample)}  spent today ${llm.spent_today(con):.3f}", flush=True)
E = pd.DataFrame(rows)
E["agree"] = (E.bulk_ticker == E.deep_ticker) & (E.bulk_event == E.deep_event) & (E.bulk_direction == E.deep_direction)
E.to_csv("data/eval/all_labels_both_models.csv", index=False)
show = pd.concat([E[~E.agree], E[E.agree].sample(frac=0.4, random_state=7)])
show["weight"] = np.where(show.agree, 1 / 0.4, 1.0)               # agreements were subsampled -> re-weight in scoring
show = show.sample(frac=1, random_state=3).reset_index(drop=True)  # shuffle so you can't tell which rows are disagreements
out = show[["doc_id", "title", "summary", "tickers", "bulk_ticker", "bulk_event", "bulk_direction",
            "deep_ticker", "deep_event", "deep_direction", "weight"]].copy()
out.columns = ["doc_id", "title", "summary", "tickers", "flash_ticker", "flash_event", "flash_direction",
               "pro_ticker", "pro_event", "pro_direction", "weight"]
for c in ["flash_ok", "pro_ok", "correct_event", "correct_direction", "notes"]: out[c] = ""
out.to_csv("data/eval/label_me.csv", index=False, encoding="utf-8-sig")
print(f"\nagree on {E.agree.sum()}/{len(E)} ({100*E.agree.mean():.0f}%) | rows for you to check: {len(out)}")
print(f"verifier rejections: flash {E.bulk_n_rejected.sum()}, pro {E.deep_n_rejected.sum()}")
print(f"spent today: ${llm.spent_today(con):.3f} of ${llm.CFG['daily_cap_usd']:.2f}  -> data/eval/label_me.csv")
