"""Daily OHLCV ingestion via yfinance (free, unofficial -> validate hard)."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import pandas as pd
import yfinance as yf
from ..db import connect

TZ = {"US": "America/New_York"}
FINAL_AFTER = {"US": "16:30"}  # local time a daily bar is final

def fetch(tickers: list[str], market: str, start: str = "2015-01-01") -> pd.DataFrame:
    frames, bsize = [], 100
    for i in range(0, len(tickers), bsize):
        batch = tickers[i:i + bsize]
        raw = yf.download(batch, start=start, auto_adjust=False, group_by="ticker",
                          progress=False, threads=True)
        for t in batch:
            try:
                df = (raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw).dropna(subset=["Close"]).reset_index()
            except KeyError:
                print(f"  no data: {t}"); continue
            df = df.rename(columns={"Date": "trade_date", "Open": "open", "High": "high",
                                    "Low": "low", "Close": "close",
                                    "Adj Close": "adj_close", "Volume": "volume"})
            df["market"], df["ticker"], df["source"] = market, t, "yfinance"
            frames.append(df[["market", "ticker", "trade_date", "open", "high", "low",
                              "close", "adj_close", "volume", "source"]])
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

def _bar_market(ticker: str, market: str) -> str:
    return "US"  # indices/ETFs follow the US session

def drop_unfinished(df: pd.DataFrame, market: str) -> pd.DataFrame:
    """Never store a bar for a session that has not closed yet."""
    if df.empty:
        return df
    keep = pd.Series(True, index=df.index)
    td = pd.to_datetime(df["trade_date"])
    for m, g in df.groupby(df["ticker"].map(lambda t: _bar_market(t, market))):
        now = datetime.now(ZoneInfo(TZ[m]))
        if now.strftime("%H:%M") < FINAL_AFTER[m]:
            keep[g.index] = td[g.index] < pd.Timestamp(now.date())
    if (~keep).any():
        print(f"  dropped {int((~keep).sum())} unfinished bar(s)")
    return df[keep]

def validate(df: pd.DataFrame) -> pd.DataFrame:
    bad = (df.high < df.low) | (df.close <= 0) | df.close.isna()
    if bad.any():
        print(f"  validate: dropping {int(bad.sum())} bad rows")
    return df[~bad]

def ingest(market: str, tickers: list[str], start: str = "2015-01-01") -> int:
    con = connect()
    t0 = datetime.now(timezone.utc).replace(tzinfo=None)
    df = validate(drop_unfinished(fetch(tickers, market, start), market))
    if df.empty:
        return 0
    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.date
    df["ingested_at"] = t0
    con.register("df", df)
    con.execute("""INSERT INTO prices_daily SELECT market,ticker,trade_date,open,high,low,
                   close,adj_close,volume,source,ingested_at FROM df""")
    con.execute("INSERT INTO ingest_log VALUES (?,?,?,?,?,?)",
                [f"prices:{market}", t0, datetime.now(timezone.utc).replace(tzinfo=None),
                 len(df), "ok", None])
    return len(df)


def backfill_new(market: str, tickers: list[str], start: str = "2015-01-01") -> list[str]:
    """Full history for stocks that just joined the index (the daily refresh only loads the last ~10 days).
    Each ticker is backfilled once; a young company that simply has little history is not downloaded again and again."""
    con = connect()
    con.execute("CREATE TABLE IF NOT EXISTS price_backfills (ticker VARCHAR PRIMARY KEY, done_at TIMESTAMP)")
    have = dict(con.execute("SELECT ticker, count(*) FROM prices_latest WHERE market=? GROUP BY ticker", [market]).fetchall())
    done = {r[0] for r in con.execute("SELECT ticker FROM price_backfills").fetchall()}
    con.close()
    new = [t for t in tickers if have.get(t, 0) < 260 and t not in done]
    if not new: return []
    ingest(market, new, start)
    con = connect()
    for t in new: con.execute("INSERT OR REPLACE INTO price_backfills VALUES (?, ?)", [t, datetime.now(timezone.utc).replace(tzinfo=None)])
    con.close()
    print(f"backfilled full history for new index members: {new}")
    return new
