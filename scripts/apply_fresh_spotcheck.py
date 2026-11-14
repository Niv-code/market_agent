"""Merge your fresh spot-check labels over Claude's, report disagreement, re-score the fresh sample."""
import pandas as pd, math
base = pd.read_csv("data/eval/fresh_claude_labels.csv").fillna("")
mine = pd.read_csv("data/eval/fresh_spot_check_20.csv").dropna(subset=["your_flash_ok", "your_pro_ok"])
dis = n = 0
for _, r in mine.iterrows():
    i = base.index[base.doc_id == r.doc_id][0]
    for m in ("flash", "pro"):
        y = str(r[f"your_{m}_ok"]).strip().lower()[:1]; n += 1; dis += y != base.at[i, f"{m}_ok"]; base.at[i, f"{m}_ok"] = y
print(f"you labeled {len(mine)} rows; disagreed with Claude on {dis} of {n} answers ({dis/max(n,1):.0%})")
base.to_csv("data/eval/fresh_labels_final.csv", index=False, encoding="utf-8-sig")
for m in ("flash", "pro"):
    p = (base[f"{m}_ok"] == "y").mean(); print(f"{m:5s} fresh accuracy {100*p:.0f}% (+-{196*math.sqrt(p*(1-p)/len(base)):.0f} pts, n={len(base)})")
