"""Technical / statistical features, computed point-in-time.

Everything is built from wide (date x ticker) frames using only rolling/ewm/shift
operations that look BACKWARD. Prices are dividend+split adjusted via
f = adj_close / close (OHLC scaled by f), so indicators are continuous.
tests/test_no_lookahead.py verifies truncating history never changes a feature.
"""
from __future__ import annotations
import numpy as np, pandas as pd

SECTOR_ETF = {"Information Technology": "XLK", "Financials": "XLF", "Energy": "XLE",
              "Health Care": "XLV", "Consumer Discretionary": "XLY",
              "Consumer Staples": "XLP", "Industrials": "XLI", "Materials": "XLB",
              "Utilities": "XLU", "Real Estate": "XLRE", "Communication Services": "XLC"}

def load_prices(con) -> dict:
    """Wide frames for ALL US tickers (stocks + ETFs) plus VIX."""
    df = con.execute("""SELECT ticker, trade_date, open, high, low, close, adj_close, volume
                        FROM prices_latest WHERE market IN ('US','IDX')""").df()
    df["trade_date"] = pd.to_datetime(df["trade_date"])
    w = {k: df.pivot(index="trade_date", columns="ticker", values=k).sort_index()
         for k in ["open", "high", "low", "close", "adj_close", "volume"]}
    # keep only real US trading dates: Yahoo's ^VIX has rows on US holidays when nothing else trades,
    # and those stub dates would punch NaN holes into every rolling window
    for k in w: w[k] = w[k][w[k]["SPY"].notna()]
    f = w["adj_close"] / w["close"]
    out = {"O": w["open"] * f, "H": w["high"] * f, "L": w["low"] * f,
           "C": w["adj_close"], "V": w["volume"], "Craw": w["close"]}
    return out

def load_sector_map(con) -> dict:
    u = con.execute("""SELECT ticker, sector FROM universe
                       QUALIFY row_number() OVER (PARTITION BY ticker ORDER BY ingested_at DESC)=1""").df()
    return dict(zip(u.ticker, u.sector))

def _wilder(x: pd.DataFrame, n: int) -> pd.DataFrame:
    return x.ewm(alpha=1 / n, adjust=False, min_periods=n).mean()

def compute(P: dict, stocks: list[str], sector: dict, bench=("SPY",)) -> dict:
    """Return {feature_name: wide DataFrame (date x stock)}."""
    O, H, L, C, V, Craw = (P[k][stocks] for k in ["O", "H", "L", "C", "V", "Craw"])
    spy = P["C"]["SPY"]; spy1 = spy.pct_change()
    valid = C.notna()
    F: dict[str, pd.DataFrame] = {}
    ret1 = C.pct_change(); lr = np.log(C / C.shift())

    # returns / momentum
    for n in (1, 5, 10, 21, 63, 126, 252):
        F[f"ret_{n}d"] = C.pct_change(n)
    F["mom_12_1"] = C.shift(21) / C.shift(252) - 1
    F["dist_52w_high"] = C / H.rolling(252, min_periods=200).max() - 1
    F["dist_52w_low"] = C / L.rolling(252, min_periods=200).min() - 1

    # trend
    for n in (10, 20, 50, 100, 200):
        sma = C.rolling(n).mean(); F[f"sma{n}"] = sma; F[f"close_vs_sma{n}"] = C / sma - 1
    F["sma50_slope10"] = F["sma50"] / F["sma50"].shift(10) - 1
    F["sma200_slope20"] = F["sma200"] / F["sma200"].shift(20) - 1
    F["golden_cross"] = (F["sma50"] > F["sma200"]).astype("float32").where(F["sma200"].notna())

    # volatility / ATR
    tr = np.maximum(H - L, np.maximum((H - C.shift()).abs(), (L - C.shift()).abs()))
    atr = _wilder(tr, 14); F["atr14"] = atr; F["atr14_pct"] = atr / C
    for n in (10, 21, 63):
        F[f"rvol_{n}d"] = lr.rolling(n).std() * np.sqrt(252)
    sd20 = C.rolling(20).std(); sma20 = F["sma20"]
    F["bb_width"] = 4 * sd20 / sma20
    F["bb_squeeze"] = (F["bb_width"] <= F["bb_width"].rolling(120).min() * 1.1).astype("float32").where(F["bb_width"].rolling(120).min().notna())
    F["zscore20"] = (C - sma20) / sd20

    # oscillators
    d = C.diff(); gain = d.clip(lower=0); loss = -d.clip(upper=0)
    rs = _wilder(gain, 14) / _wilder(loss, 14)
    F["rsi14"] = 100 - 100 / (1 + rs)
    ema12, ema26 = C.ewm(span=12, adjust=False).mean(), C.ewm(span=26, adjust=False).mean()
    macd = ema12 - ema26; sig = macd.ewm(span=9, adjust=False).mean()
    F["macd"], F["macd_signal"], F["macd_hist"] = macd / C, sig / C, (macd - sig) / C
    ll, hh = L.rolling(14).min(), H.rolling(14).max()
    F["stoch_k14"] = 100 * (C - ll) / (hh - ll)
    up, dn = H.diff(), -L.diff()
    ok = up.notna() & dn.notna()
    pdm = up.where((up > dn) & (up > 0), 0.0).where(ok); mdm = dn.where((dn > up) & (dn > 0), 0.0).where(ok)
    pdi, mdi = 100 * _wilder(pdm, 14) / atr, 100 * _wilder(mdm, 14) / atr
    F["adx14"] = _wilder(100 * (pdi - mdi).abs() / (pdi + mdi), 14)

    # volume
    vavg = V.shift(1).rolling(20).mean()
    F["rel_volume20"] = V / vavg
    F["volume_spike"] = (F["rel_volume20"] > 2).astype("float32").where(F["rel_volume20"].notna())
    obv = (np.sign(d).fillna(0) * V).cumsum()
    F["obv_chg20_norm"] = obv.diff(20) / V.rolling(20).mean()
    F["dollar_vol20"] = (Craw * V).rolling(20).mean()
    F["price_raw"] = Craw

    # price action
    res20, res55 = H.shift().rolling(20).max(), H.shift().rolling(55).max()
    F["breakout20"] = (C > res20).astype("float32").where(res20.notna())
    F["breakout55"] = (C > res55).astype("float32").where(res55.notna())
    F["inside_day"] = ((H < H.shift()) & (L > L.shift())).astype("float32").where(H.shift().notna())
    F["outside_day"] = ((H > H.shift()) & (L < L.shift())).astype("float32").where(H.shift().notna())
    F["gap_pct"] = O / C.shift() - 1
    F["dist_support20"] = C / L.rolling(20).min() - 1
    F["dist_resist20"] = C / res20 - 1

    # relative strength
    spy63 = spy.pct_change(63)
    F["rs_spy_63d"] = F["ret_63d"].sub(spy63, axis=0)
    etf_ret = {e: P["C"][e].pct_change(63) for e in set(SECTOR_ETF.values()) if e in P["C"]}
    sec = pd.DataFrame({t: etf_ret.get(SECTOR_ETF.get(sector.get(t)), pd.Series(np.nan, index=C.index))
                        for t in stocks}, index=C.index)
    F["rs_sector_63d"] = F["ret_63d"] - sec
    F["rs_rank_63d"] = F["ret_63d"].rank(axis=1, pct=True)
    F["rs_rank_126d"] = F["ret_126d"].rank(axis=1, pct=True)

    # statistics
    F["beta_126d"] = ret1.rolling(126).cov(spy1).div(spy1.rolling(126).var(), axis=0)
    F["corr_spy_63d"] = ret1.rolling(63).corr(spy1)

    # market regime (same value for every stock on a date)
    v50 = F["sma50"].notna()
    breadth = ((C > F["sma50"]) & v50).sum(axis=1) / v50.sum(axis=1).replace(0, np.nan)
    vix = P["C"]["^VIX"]
    reg = {"spy_above_200": (spy > spy.rolling(200).mean()).astype("float32").where(spy.rolling(200).mean().notna()),
           "breadth_50": breadth, "vix": vix, "vix_chg5": vix.pct_change(5),
           "spy_ret_21d": spy.pct_change(21)}
    for k, s in reg.items():
        F[k] = pd.DataFrame(np.repeat(s.reindex(C.index).values[:, None], len(stocks), axis=1),
                            index=C.index, columns=stocks)
    return {k: v.where(valid).astype("float32") for k, v in F.items()}

def to_long(F: dict) -> pd.DataFrame:
    df = pd.concat(F, axis=1).stack(level=1, future_stack=True)
    df.index.names = ["trade_date", "ticker"]
    return df.dropna(how="all").reset_index()

def save(con, F: dict) -> int:
    df = to_long(F); df["trade_date"] = df["trade_date"].dt.date
    con.register("feat", df)
    con.execute("CREATE OR REPLACE TABLE features AS SELECT * FROM feat")
    return len(df)
