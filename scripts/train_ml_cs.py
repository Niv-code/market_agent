"""Variant 2: regime-neutral CROSS-SECTIONAL model.
 - drops market-wide features (VIX, breadth, SPY return...) so it can only pick stocks, not time the market
 - rank-normalizes every feature within each date
 - target: did this stock beat that day's median outcome (relative win)
    .venv/bin/python scripts/train_ml_cs.py
"""
import time, pandas as pd, numpy as np
from datetime import datetime
from market_agent.db import connect
from market_agent.ml import dataset, walkforward as wf, evaluate as ev

REGIME = ["spy_above_200", "breadth_50", "vix", "vix_chg5", "spy_ret_21d"]
pd.set_option("display.width", 220); pd.set_option("display.float_format", "{:.4f}".format)
t0 = time.time(); con = connect()
df, cols, idx = dataset.build(con)
cols = [c for c in cols if c not in REGIME]
g = df.groupby("trade_date")
for c in cols:                                   # per-date percentile rank, float32 to save memory
    df[c] = g[c].rank(pct=True).astype("float32")
med = g.r_mult.transform("median")
df["y"] = (df.r_mult > med).astype("float32").where(df.r_mult.notna())
print(f"{len(df):,} rows | {len(cols)} stock-specific rank features | rel. win-rate {df.y.mean():.3f}", flush=True)

years = list(range(2018, 2025)); imp = {}
p = wf.run(df, cols, years, wf.make_lgbm, importances=imp)
con.register("pred", p.assign(trade_date=p.trade_date.dt.date, model="lgbm_crosssec"))
con.execute("CREATE OR REPLACE TABLE ml_predictions_cs AS SELECT * FROM pred")

s = ev.summary(p, "lgbm_crosssec")
print("\n=== OUT-OF-SAMPLE (cross-sectional) ==="); print(pd.Series(s).to_string())
print("\n--- avg R by prediction decile ---"); print(ev.deciles(p).to_string())
print("--- by year ---"); print(ev.by_year(p).to_string())
fi = pd.DataFrame(imp, index=cols).mean(axis=1).sort_values(ascending=False)
print("\n--- top 12 features ---"); print((fi / fi.sum()).head(12).to_string())

# log all ML variants (counted for multiple-testing)
con.execute("CREATE TABLE IF NOT EXISTS experiments (ts TIMESTAMP, name VARCHAR, params VARCHAR, auc DOUBLE, ic_t DOUBLE, top_decile_avg_r DOUBLE)")
con.execute("DELETE FROM experiments WHERE name LIKE 'ml_%'")
prev = con.execute("SELECT * FROM ml_predictions").df(); prev["trade_date"] = pd.to_datetime(prev.trade_date)
rows = [(m, ev.summary(prev[prev.model == m], m)) for m in prev.model.unique()] + [("lgbm_crosssec", s)]
for n, r in rows:
    con.execute("INSERT INTO experiments VALUES (?,?,?,?,?,?)",
                [datetime.now(), f"ml_{n}", "years=2018-2024", float(r["AUC"]), float(r["IC_t"]), float(r["top_decile_avg_R"])])
print("\nexperiments logged:", con.execute("SELECT count(*) FROM experiments").fetchone()[0], f"| {time.time()-t0:.0f}s")
