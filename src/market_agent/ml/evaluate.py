import numpy as np, pandas as pd
from scipy.stats import spearmanr
from sklearn.metrics import roc_auc_score, log_loss, brier_score_loss

def summary(p: pd.DataFrame, name: str) -> dict:
    p = p.dropna(subset=["y", "r_mult"])
    base = p.y.mean()
    ics = p.groupby("trade_date").apply(
        lambda g: spearmanr(g.p, g.r_mult)[0] if len(g) >= 50 else np.nan, include_groups=False).dropna()
    top = p[p.p >= p.groupby("trade_date").p.transform(lambda s: s.quantile(0.9))]
    return {"model": name, "rows": len(p), "base_rate": base,
            "AUC": roc_auc_score(p.y, p.p), "logloss": log_loss(p.y, p.p),
            "logloss_baseline": log_loss(p.y, np.full(len(p), base)), "brier": brier_score_loss(p.y, p.p),
            "IC_mean": ics.mean(), "IC_t": ics.mean() / ics.std() * np.sqrt(len(ics)),
            "IC_pos_days_%": 100 * (ics > 0).mean(),
            "all_avg_R": p.r_mult.mean(), "top_decile_avg_R": top.r_mult.mean(), "top_decile_hit_%": 100 * top.y.mean()}

def deciles(p: pd.DataFrame) -> pd.DataFrame:
    p = p.dropna(subset=["y", "r_mult"]).copy()
    p["decile"] = pd.qcut(p.p, 10, labels=False, duplicates="drop") + 1
    return p.groupby("decile").agg(avg_p=("p", "mean"), hit_rate=("y", "mean"), avg_R=("r_mult", "mean"), n=("y", "size"))

def by_year(p: pd.DataFrame) -> pd.DataFrame:
    return p.dropna(subset=["y"]).groupby("fold").apply(
        lambda g: pd.Series({"AUC": roc_auc_score(g.y, g.p), "base": g.y.mean(),
                             "top_dec_avgR": g[g.p >= g.p.quantile(0.9)].r_mult.mean(), "all_avgR": g.r_mult.mean()}),
        include_groups=False)
