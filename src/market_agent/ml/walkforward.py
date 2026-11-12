"""Walk-forward training with purge/embargo. Each fold trains ONLY on rows whose label was
fully resolved before the test period starts (label_end < test_start)."""
from __future__ import annotations
import numpy as np, pandas as pd
from lightgbm import LGBMClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

def make_lgbm(seed=0):
    # fixed, conservative settings chosen a priori (NOT tuned on test folds)
    return LGBMClassifier(n_estimators=300, learning_rate=0.03, num_leaves=15, min_child_samples=2000,
                          subsample=0.7, subsample_freq=1, colsample_bytree=0.7, reg_lambda=10.0,
                          random_state=seed, n_jobs=10, verbose=-1)

def make_logit():
    return make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                         LogisticRegression(C=0.05, max_iter=300))

def run(df: pd.DataFrame, cols: list[str], test_years, factory, label="y", importances=None):
    out = []
    for y in test_years:
        ts, te = pd.Timestamp(f"{y}-01-01"), pd.Timestamp(f"{y}-12-31")
        tr = df[(df.label_end < ts) & df[label].notna()]
        te_df = df[(df.trade_date >= ts) & (df.trade_date <= te)].copy()
        if len(tr) < 50_000 or te_df.empty: continue
        m = factory().fit(tr[cols].values, tr[label].values)
        te_df["p"] = m.predict_proba(te_df[cols].values)[:, 1]
        te_df["fold"] = y; te_df["n_train"] = len(tr)
        out.append(te_df[["trade_date", "ticker", "p", "y", "r_mult", "outcome", "fold", "n_train"]])
        if importances is not None and hasattr(m, "booster_"):
            importances[y] = m.booster_.feature_importance("gain")
        print(f"  fold {y}: train {len(tr):,} rows -> test {len(te_df):,}", flush=True)
    return pd.concat(out, ignore_index=True)
