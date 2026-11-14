"""Score both models against YOUR labels.   .venv/bin/python scripts/score_eval.py
In label_me.csv fill flash_ok and pro_ok with y or n (y = ticker, event AND direction all correct).
If a model was wrong, optionally write the right values in correct_event / correct_direction."""
import numpy as np, pandas as pd
from market_agent.db import connect
d = pd.read_csv("data/eval/label_me.csv", encoding="utf-8-sig", dtype=str).fillna("")
d["weight"] = d.weight.astype(float)
lab = d[(d.flash_ok.str.lower().isin(["y", "n"])) & (d.pro_ok.str.lower().isin(["y", "n"]))]
print(f"labeled rows: {len(lab)} of {len(d)}")
if len(lab) < 40: raise SystemExit("label at least ~40 rows (100 is better) before scoring")
for m in ("flash", "pro"):
    ok = (lab[f"{m}_ok"].str.lower() == "y").astype(float); w = lab.weight
    p = (ok * w).sum() / w.sum(); se = np.sqrt(p * (1 - p) / len(lab))
    print(f"{m:6s} accuracy (weighted to the full sample): {100*p:.1f}%  (±{196*se:.1f} pts, 95% range)")
con = connect()
print(con.execute("""SELECT model, count(*) calls, round(sum(cost_usd),4) cost_usd, round(avg(cost_usd),5) per_item
                     FROM llm_usage WHERE purpose='eval' AND NOT cached GROUP BY 1""").df().to_string(index=False))
