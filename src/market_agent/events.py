"""Earnings-reaction events with a POINT-IN-TIME entry threshold.

reactions(): for each earnings 8-K (item 2.02), find reaction day E0 from the SEC acceptance time:
   pre-market filing -> same trading day; after-close (or non-trading day) -> next trading day;
   09:30-16:00 filings are excluded (ambiguous). z0 = (stock - SPY return on E0) / stock's prior 60d vol.
pit_flag(): marks events whose z0 is in the top (1-q) of events from the PRIOR 365 days only,
   so no event ever sees the distribution of its own (or later) earnings season.
"""
from __future__ import annotations
import numpy as np, pandas as pd

def reactions(con, P, min_hist=61, allow_last=False) -> pd.DataFrame:
    C = P["C"]; idx = C.index; td = idx.values
    ev = con.execute("SELECT ticker, accession, accepted_at FROM sec_earnings_events").df()
    ev["acc_et"] = pd.to_datetime(ev.accepted_at).dt.tz_localize("UTC").dt.tz_convert("America/New_York")
    ev = ev.sort_values(["ticker", "acc_et"]).drop_duplicates("accession")
    ev["prev"] = ev.groupby("ticker").acc_et.shift()
    ev = ev[ev.prev.isna() | ((ev.acc_et - ev.prev).dt.days > 20)]
    spy = C["SPY"]; lr = np.log(C / C.shift()); slr = np.log(spy / spy.shift())
    sig = lr.sub(slr, axis=0).rolling(60).std().shift(2)
    rows = []
    for r in ev.itertuples():
        if r.ticker not in C.columns: continue
        d = pd.Timestamp(r.acc_et.date()); t = r.acc_et.hour * 60 + r.acc_et.minute
        pos = int(np.searchsorted(td, d.to_datetime64(), side="left"))
        is_td = pos < len(idx) and idx[pos] == d
        if is_td and 570 <= t < 960: continue
        e0 = pos if (is_td and t < 570) else (pos + 1 if is_td else pos)
        if e0 < min_hist or e0 > len(idx) - (1 if allow_last else 2): continue
        j = C.columns.get_loc(r.ticker); c = C.values[:, j]
        s = sig.values[e0, j]
        if not (np.isfinite(c[e0]) and np.isfinite(c[e0 - 1]) and np.isfinite(s) and s > 0): continue
        abn = (c[e0] / c[e0 - 1] - 1) - (spy.values[e0] / spy.values[e0 - 1] - 1)
        rows.append((r.ticker, idx[e0], abn / s))
    return pd.DataFrame(rows, columns=["ticker", "e0", "z0"]).sort_values("e0").reset_index(drop=True)

def pit_flag(E: pd.DataFrame, q=0.8, window_days=365, min_prior=300) -> pd.DataFrame:
    E = E.copy(); e0 = E.e0.values; z = E.z0.values
    thr = np.full(len(E), np.nan)
    for i in range(len(E)):
        lo = np.searchsorted(e0, e0[i] - np.timedelta64(window_days, "D"), side="left")
        hi = np.searchsorted(e0, e0[i], side="left")             # strictly earlier days only
        if hi - lo >= min_prior: thr[i] = np.quantile(z[lo:hi], q)
    E["thr"] = thr; E["signal"] = E.z0 >= E.thr
    return E
