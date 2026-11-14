"""Re-run the SAME labeled items under the current prompt version, carrying labels over where the answer is unchanged.
Never touches label_me.csv. Output: data/eval/v2_results.csv   (rows with blank v2_*_ok need a label)
    .venv/bin/python scripts/rerun_eval_v2.py            # run the models
    .venv/bin/python scripts/rerun_eval_v2.py --score    # accuracy from v2_results.csv"""
import argparse, math
import numpy as np, pandas as pd
from market_agent.db import connect
from market_agent import llm
from market_agent.agent import catalyst as cat

ap = argparse.ArgumentParser(); ap.add_argument("--score", action="store_true"); a = ap.parse_args()
OUT = "data/eval/v2_results.csv"
if a.score:
    E = pd.read_csv(OUT); w = E.weight
    for m in ("flash", "pro"):
        ok = E[f"v2_{m}_ok"].astype(str).str.lower().str[0]
        k = ok.isin(["y", "n"])
        p = np.average((ok[k] == "y"), weights=w[k]); n = k.sum()
        print(f"{m:5s} v2 accuracy {100*p:.1f}%  (+-{196*math.sqrt(p*(1-p)/n):.1f} pts, {n} labeled of {len(E)})")
    print(f"unlabeled rows left: {(~E.v2_flash_ok.isin(['y','n']) | ~E.v2_pro_ok.isin(['y','n'])).sum()}")
    raise SystemExit
con = connect(); cat.ensure_tables(con); alert = lambda m: print("ALERT:", m)
L = pd.read_csv("data/eval/label_me.csv")
docs = con.execute(f"SELECT doc_id, source, title, summary, tickers, published_at FROM documents WHERE doc_id IN {tuple(L.doc_id)}").df().set_index("doc_id")
rows, skipped = [], 0
for i, r in L.iterrows():
    d = docs.loc[r.doc_id]; d.doc_id = r.doc_id
    rec = dict(doc_id=r.doc_id, title=r.title, summary=str(r.summary)[:300], tickers=r.tickers, weight=r.weight)
    for m, tier in (("flash", "bulk"), ("pro", "deep")):
        res = cat.extract(con, d, tier, purpose="eval_v2", notify=alert, store=False)
        skipped += bool(res.get("skipped"))
        top = max(res["valid"], key=lambda c: c["magnitude"], default=None)
        v2 = (top["ticker"] if top else "", top["event"] if top else "NONE", top["direction"] if top else "NONE")
        v1 = tuple("" if (isinstance(x, float) and math.isnan(x)) else x for x in (r[f"{m}_ticker"], r[f"{m}_event"], r[f"{m}_direction"]))
        same = v1 == v2
        rec.update({f"{m}_v1": "/".join(v1), f"{m}_v2": "/".join(v2), f"v2_{m}_ok": r[f"{m}_ok"] if same else "",
                    f"{m}_changed": not same})
    rows.append(rec)
    if (i + 1) % 25 == 0: print(f"  {i+1}/{len(L)}  spent today ${llm.spent_today(con):.3f}", flush=True)
E = pd.DataFrame(rows); E.to_csv(OUT, index=False, encoding="utf-8-sig")
print(f"items skipped without an LLM call (company not named): {skipped} model-runs")
print(f"changed answers needing a label: flash {E.flash_changed.sum()}, pro {E.pro_changed.sum()}")
print(f"spent today ${llm.spent_today(con):.3f} of ${llm.CFG['daily_cap_usd']:.2f} -> {OUT}")
