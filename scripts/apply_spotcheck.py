"""Merge your 20 spot-check labels over Claude's, report how often you disagreed, re-score."""
import pandas as pd, subprocess, sys
base = pd.read_csv("data/eval/label_me_claude_labels.csv")
mine = pd.read_csv("data/eval/spot_check_20.csv").dropna(subset=["your_flash_ok", "your_pro_ok"])
for c in ["flash_ok", "pro_ok", "notes"]: base[c] = base[c].astype("object")
dis = n = 0
for _, r in mine.iterrows():
    i = base.index[base.doc_id == r.doc_id][0]
    for m in ("flash", "pro"):
        yours = str(r[f"your_{m}_ok"]).strip().lower()[:1]
        n += 1; dis += yours != base.at[i, f"{m}_ok"]
        base.at[i, f"{m}_ok"] = yours
    base.at[i, "notes"] = "user label"
print(f"your labels: {len(mine)} rows; you disagreed with Claude on {dis} of {n} answers ({dis/max(n,1):.0%})")
base.to_csv("data/eval/label_me.csv", index=False)
subprocess.run([sys.executable, "scripts/score_eval.py"])
