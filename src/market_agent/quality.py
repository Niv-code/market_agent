"""Phase 1 data-quality checks on prices_latest."""
import pandas as pd
from .calendar import us_sessions

def run(con) -> dict:
    px = con.execute("SELECT * FROM prices_latest WHERE market = 'US'").df()
    px["trade_date"] = pd.to_datetime(px["trade_date"])
    out = {}

    # reference sessions per market
    ref = {"US": us_sessions(str(px[px.market == "US"].trade_date.min().date()),
                             str(px[px.market == "US"].trade_date.max().date()))}

    rows = []
    for (m, t), g in px.groupby(["market", "ticker"]):
        r = ref[m]; r = r[(r >= g.trade_date.min()) & (r <= g.trade_date.max())]
        have = set(g.trade_date)
        missing = [d for d in r if d not in have]
        rets = g.sort_values("trade_date").close.pct_change().abs()
        rows.append(dict(market=m, ticker=t, bars=len(g), expected=len(r),
                         missing=len(missing), missing_pct=round(100 * len(missing) / max(len(r), 1), 2),
                         jumps_gt35pct=int((rets > 0.35).sum()),
                         zero_vol=int((g.volume.fillna(0) == 0).sum()),
                         bad_ohlc=int(((g.high < g.low) | (g.close > g.high * 1.001) |
                                       (g.close < g.low * 0.999)).sum())))
    out["per_ticker"] = pd.DataFrame(rows)
    return out

def summarize(res: dict) -> str:
    df = res["per_ticker"]
    tot = lambda m: df[df.market == m]
    lines = []
    for m in ("US",):
        d = tot(m)
        if d.empty: continue
        lines.append(f"{m}: {len(d)} tickers | missing bars {d.missing.sum()}/{d.expected.sum()} "
                     f"= {100*d.missing.sum()/d.expected.sum():.2f}% | "
                     f"tickers >1% missing: {int((d.missing_pct > 1).sum())} | "
                     f"jump flags: {int(d.jumps_gt35pct.sum())} | bad OHLC rows: {int(d.bad_ohlc.sum())}")
    return "\n".join(lines)
