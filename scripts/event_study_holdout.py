"""Post-earnings-drift event study (pre-registered; see ROADMAP notes).

H1: stocks in the TOP quintile of earnings-day abnormal reaction (within their quarter) earn
    higher market-adjusted returns over the next 5/10 trading days than the average earnings event,
    after 10 bps round-trip costs.  Evidence bar: quarterly spread t-stat > 2.3 (Bonferroni, 2 horizons).
No lookahead: reaction observed at close of E0, entry at OPEN of E0+1.
Events with E0+12 trading days after 2024-12-31 are dropped (2025+ holdout stays locked).
    .venv/bin/python scripts/event_study.py
"""
import numpy as np, pandas as pd
from market_agent.db import connect
from market_agent import features as ft

COST = 0.0010                       # 10 bps round trip
HORIZONS = (5, 10)
LAST_OK = pd.Timestamp("2100-01-01")
pd.set_option("display.width", 200); pd.set_option("display.float_format", "{:.3f}".format)

con = connect(); P = ft.load_prices(con)
C, O = P["C"], P["O"]; idx = C.index; spyC, spyO = C["SPY"].values, O["SPY"].values
ev = con.execute("SELECT * FROM sec_earnings_events").df()
ev["acc_et"] = pd.to_datetime(ev.accepted_at).dt.tz_localize("UTC").dt.tz_convert("America/New_York")
n0 = len(ev)
ev = ev.sort_values(["ticker", "acc_et"]).drop_duplicates("accession")
# one event per company per ~quarter: drop a filing if the same company filed another within 20 days before
ev["prev"] = ev.groupby("ticker").acc_et.shift()
ev = ev[(ev.prev.isna()) | ((ev.acc_et - ev.prev).dt.days > 20)]

tradingdays = idx.values
rows, skipped = [], {"intraday": 0, "no_prices": 0, "range": 0}
logret = np.log(C / C.shift()); spy_lr = np.log(C["SPY"] / C["SPY"].shift())
sig = (logret.sub(spy_lr, axis=0)).rolling(60).std().shift(2)        # vol scale known before the event
for r in ev.itertuples():
    if r.ticker not in C.columns: skipped["no_prices"] += 1; continue
    d = pd.Timestamp(r.acc_et.date()); t = r.acc_et.hour * 60 + r.acc_et.minute
    pos = int(np.searchsorted(tradingdays, d.to_datetime64(), side="left"))     # first trading day >= d
    is_td = pos < len(idx) and idx[pos] == d
    if is_td and 570 <= t < 960: skipped["intraday"] += 1; continue              # 09:30-16:00 filings excluded
    e0 = pos if (is_td and t < 570) else (pos + 1 if is_td else pos)             # pre-market -> same day
    if e0 < 61 or e0 + max(HORIZONS) + 1 >= len(idx) or idx[e0 + max(HORIZONS) + 2 - 2] > LAST_OK:
        skipped["range"] += 1; continue
    j = C.columns.get_loc(r.ticker)
    c, o = C.values[:, j], O.values[:, j]
    if not (np.isfinite(c[e0]) and np.isfinite(c[e0 - 1]) and np.isfinite(o[e0 + 1])): skipped["no_prices"] += 1; continue
    abn0 = (c[e0] / c[e0 - 1] - 1) - (spyC[e0] / spyC[e0 - 1] - 1)
    s = sig.values[e0, j]
    if not np.isfinite(s) or s <= 0: skipped["no_prices"] += 1; continue
    rec = dict(ticker=r.ticker, e0=idx[e0], abn0=abn0, z0=abn0 / s)
    for h in HORIZONS:
        if not np.isfinite(c[e0 + h]): rec[f"abn{h}"] = np.nan; continue
        stock = c[e0 + h] / o[e0 + 1] - 1 - COST
        mkt = spyC[e0 + h] / spyO[e0 + 1] - 1
        rec[f"abn{h}"] = stock - mkt
    rows.append(rec)
E = pd.DataFrame(rows)
E = E[E.e0 >= "2025-01-01"].reset_index(drop=True)      # HOLDOUT events only
E["q"] = E.e0.dt.to_period("Q"); E["week"] = E.e0.dt.to_period("W")
E["quint"] = E.groupby("q").z0.transform(lambda s: pd.qcut(s.rank(method="first"), 5, labels=False) + 1 if len(s) >= 25 else np.nan)
E = E.dropna(subset=["quint"]); E["quint"] = E.quint.astype(int)
print(f"events: raw {n0} -> used {len(E)} | skipped {skipped} | {E.e0.min().date()} .. {E.e0.max().date()}")
print(f"reaction z: mean {E.z0.mean():.2f}, sd {E.z0.std():.2f} | avg |abn day-0 move|: {100*E.abn0.abs().mean():.2f}%")

def cluster_t(x, cl):
    x = np.asarray(x, float); cl = np.asarray(cl); m = x.mean()
    se = np.sqrt(sum((x[cl == c] - m).sum() ** 2 for c in np.unique(cl))) / len(x)
    return m / se if se > 0 else np.nan

for h in HORIZONS:
    col = f"abn{h}"; D = E.dropna(subset=[col])
    print(f"\n===== {h}-day market-adjusted return AFTER costs (entry next open), by reaction quintile =====")
    tab = D.groupby("quint").apply(lambda g: pd.Series({
        "n": len(g), "avg_%": 100 * g[col].mean(), "median_%": 100 * g[col].median(),
        "hit_%": 100 * (g[col] > 0).mean(), "t(clustered)": cluster_t(g[col], g.week)}), include_groups=False)
    print(tab.to_string())
    allm = D[col].mean()
    # quarterly spreads (Fama-MacBeth style): top quintile minus average event; top minus bottom
    qq = D.groupby(["q", "quint"])[col].mean().unstack()
    top_vs_all = (qq[5] - D.groupby("q")[col].mean()).dropna()
    top_vs_bot = (qq[5] - qq[1]).dropna()
    for nm, s in [("TOP quintile minus average event", top_vs_all), ("TOP minus BOTTOM quintile", top_vs_bot)]:
        print(f"{nm}: mean {100*s.mean():.2f}% | quarterly t = {s.mean()/s.std()*np.sqrt(len(s)):.2f} | "
              f"positive in {100*(s>0).mean():.0f}% of {len(s)} quarters")
    yr = D.assign(y=D.e0.dt.year).groupby("y").apply(
        lambda g: 100 * (g[g.quint == 5][col].mean() - g[col].mean()), include_groups=False)
    print("top-quintile excess vs avg event, by year (%):", {int(k): round(v, 2) for k, v in yr.items()})
    print(f"(reference: average event abnormal return = {100*allm:.2f}%  <- survivorship drift, not a signal)")
E.to_csv("data/event_study_events_holdout.csv", index=False)
