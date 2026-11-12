"""Second-source check: our Yahoo-sourced prices vs Tiingo (adjusted close)."""
import os
from pathlib import Path
import pandas as pd, requests

def _key() -> str:
    for line in (Path(__file__).resolve().parents[2] / ".env").read_text().splitlines():
        if line.startswith("TIINGO_API_KEY="):
            return line.split("=", 1)[1].strip()
    return os.environ.get("TIINGO_API_KEY", "")

def tiingo(ticker: str, start: str, end: str) -> pd.DataFrame:
    r = requests.get(f"https://api.tiingo.com/tiingo/daily/{ticker}/prices",
                     params={"startDate": start, "endDate": end},
                     headers={"Authorization": f"Token {_key()}"}, timeout=30)
    r.raise_for_status()
    d = pd.DataFrame(r.json())
    d["trade_date"] = pd.to_datetime(d["date"]).dt.tz_localize(None).dt.normalize()
    return d[["trade_date", "adjClose", "close", "volume"]]

def compare(con, tickers, start, end, tol=0.005) -> pd.DataFrame:
    rows = []
    for t in tickers:
        ours = con.execute("SELECT trade_date, adj_close, volume FROM prices_latest "
                           "WHERE ticker=? AND trade_date BETWEEN ? AND ?", [t, start, end]).df()
        ours["trade_date"] = pd.to_datetime(ours["trade_date"])
        m = ours.merge(tiingo(t, start, end), on="trade_date", how="outer", indicator=True)
        both = m[m._merge == "both"]
        rel = (both.adj_close / both.adjClose - 1).abs()
        # returns-based check removes any constant adjustment-anchor difference
        r1 = both.adj_close.pct_change(); r2 = both.adjClose.pct_change()
        rows.append(dict(ticker=t, days_both=len(both),
                         only_ours=int((m._merge == "left_only").sum()),
                         only_tiingo=int((m._merge == "right_only").sum()),
                         level_diff_gt_tol=int((rel > tol).sum()),
                         max_level_diff_pct=round(100 * rel.max(), 3),
                         return_diff_gt_0_5pct=int(((r1 - r2).abs() > 0.005).sum())))
    return pd.DataFrame(rows)
