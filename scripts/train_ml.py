"""Phase 2b: triple-barrier labels + walk-forward LightGBM / logistic baseline.
    .venv/bin/python scripts/train_ml.py            # OOS 2018-2024 (2025+ locked)
    .venv/bin/python scripts/train_ml.py --holdout  # ONE-TIME: also predicts 2025+
"""
import argparse, time, pandas as pd, numpy as np
from datetime import datetime
from market_agent.db import connect
from market_agent.ml import dataset, walkforward as wf, evaluate as ev

ap = argparse.ArgumentParser(); ap.add_argument("--holdout", action="store_true"); a = ap.parse_args()
pd.set_option("display.width", 220); pd.set_option("display.float_format", "{:.4f}".format)
t0 = time.time(); con = connect()
df, cols, idx = dataset.build(con)
df["y"] = (df.r_mult > 0).astype("float32").where(df.r_mult.notna())
print(f"dataset: {len(df):,} rows | {len(cols)} features | labeled {df.y.notna().sum():,} | "
      f"base win-rate {df.y.mean():.3f} | avg R {df.r_mult.mean():.3f} | built in {time.time()-t0:.0f}s", flush=True)

last = int(df.trade_date.max().year) if a.holdout else 2024
years = list(range(2018, last + 1))
res, imp = {}, {}
for name, fac in [("logistic", wf.make_logit), ("lightgbm", wf.make_lgbm)]:
    print(f"\n[{name}] walk-forward", flush=True)
    res[name] = wf.run(df, cols, years, fac, importances=imp if name == "lightgbm" else None)

out = pd.concat([r.assign(model=n) for n, r in res.items()])
con.register("pred", out.assign(trade_date=out.trade_date.dt.date))
con.execute("CREATE OR REPLACE TABLE ml_predictions AS SELECT * FROM pred")

print("\n=== OUT-OF-SAMPLE SUMMARY ===")
print(pd.DataFrame([ev.summary(r, n) for n, r in res.items()]).set_index("model").T.to_string())
for n, r in res.items():
    print(f"\n--- {n}: avg R and hit rate by prediction decile (1=lowest p) ---"); print(ev.deciles(r).to_string())
    print(f"--- {n}: by year ---"); print(ev.by_year(r).to_string())
fi = pd.DataFrame(imp, index=cols).mean(axis=1).sort_values(ascending=False)
print("\n--- lightgbm top 15 features (mean gain, normalized) ---"); print((fi / fi.sum()).head(15).to_string())
con.execute("""CREATE TABLE IF NOT EXISTS experiments (ts TIMESTAMP, name VARCHAR, params VARCHAR, auc DOUBLE, ic_t DOUBLE, top_decile_avg_r DOUBLE)""")
for n, r in res.items():
    s = ev.summary(r, n)
    con.execute("INSERT INTO experiments VALUES (?,?,?,?,?,?)", [datetime.now(), f"ml_{n}", f"years={years[0]}-{years[-1]}", s["AUC"], s["IC_t"], s["top_decile_avg_R"]])
print(f"\ndone in {time.time()-t0:.0f}s")
