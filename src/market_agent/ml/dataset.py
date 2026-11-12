"""Build the (date, ticker) training table: features at t -> triple-barrier outcome."""
from __future__ import annotations
import numpy as np, pandas as pd
from .. import features as ft
from .labels import triple_barrier

# absolute-level features are not comparable across stocks/time -> excluded from the model
EXCLUDE = {"sma10", "sma20", "sma50", "sma100", "sma200", "atr14", "price_raw", "dollar_vol20"}

def build(con, min_price=10.0, min_dollar_vol=20e6, stop_atr=2.0, target_atr=4.0, max_hold=10):
    P = ft.load_prices(con); sector = ft.load_sector_map(con)
    stocks = sorted(c for c in P["C"].columns if c in sector)
    F = ft.compute(P, stocks, sector)
    idx = F["atr14"].index
    O, H, L, C = (P[k][stocks].reindex(idx) for k in "OHLC")
    r, outc, end_idx = triple_barrier(O, H, L, C, F["atr14"], stop_atr, target_atr, max_hold)

    feats = {k: v for k, v in F.items() if k not in EXCLUDE}
    feats["log_dollar_vol20"] = np.log10(F["dollar_vol20"].clip(lower=1))
    feats["atr_to_price"] = F["atr14_pct"]
    liquid = (F["price_raw"] >= min_price) & (F["dollar_vol20"] >= min_dollar_vol)
    names = list(feats)
    X = pd.concat({k: v.where(liquid) for k, v in feats.items()}, axis=1).stack(level=1, future_stack=True)
    X.index.names = ["trade_date", "ticker"]
    lab = pd.concat({"r_mult": r, "outcome": outc}, axis=1).stack(level=1, future_stack=True)
    lab.index.names = ["trade_date", "ticker"]
    df = X.join(lab[["r_mult", "outcome"]]).dropna(subset=["close_vs_sma200"]).reset_index()
    pos = {d: i for i, d in enumerate(idx)}
    df["t_idx"] = df.trade_date.map(pos).astype(int)
    df["label_end"] = idx[np.clip(end_idx[df.t_idx.values], 0, len(idx) - 1)]
    df.loc[end_idx[df.t_idx.values] < 0, "label_end"] = pd.NaT       # label not yet resolvable
    return df, names, idx
