"""Universe loaders. NOTE: current constituents only -> survivorship bias.
Snapshot daily so history accumulates from today onward."""
from datetime import datetime, timezone
from io import StringIO
import pandas as pd, requests
from ..db import connect

UA = {"User-Agent": "market-agent research script"}

def sp500() -> pd.DataFrame:
    html = requests.get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies",
                        headers=UA, timeout=30).text
    t = pd.read_html(StringIO(html))[0]
    return pd.DataFrame({"market": "US", "ticker": t["Symbol"].str.replace(".", "-", regex=False),
                         "name": t["Security"], "sector": t["GICS Sector"], "index_name": "SP500"})

def save(df: pd.DataFrame) -> int:
    if len(df) < MIN_SNAPSHOT:
        print(f"S&P 500 list has only {len(df)} rows: NOT saved (keeping the previous list)"); return 0
    con = connect()
    df = df.assign(added_on=None, removed_on=None,
                   ingested_at=datetime.now(timezone.utc).replace(tzinfo=None))
    con.register("df", df)
    con.execute("INSERT INTO universe SELECT market,ticker,name,sector,index_name,added_on,removed_on,ingested_at FROM df")
    return len(df)


def sp500_slickcharts() -> pd.DataFrame:
    """Second source: slickcharts.com (has index weights, no sector)."""
    html = requests.get("https://www.slickcharts.com/sp500", headers=UA, timeout=30).text
    t = pd.read_html(StringIO(html))[0]
    return pd.DataFrame({"market": "US",
                         "ticker": t["Symbol"].str.replace(".", "-", regex=False),
                         "name": t["Company"],
                         "weight_pct": t["Weight"].str.rstrip("%").astype(float),
                         "index_name": "SP500"})


def compare_sources() -> dict:
    """Flag disagreement between Wikipedia and Slickcharts constituent lists."""
    a, b = set(sp500()["ticker"]), set(sp500_slickcharts()["ticker"])
    return {"wikipedia": len(a), "slickcharts": len(b),
            "only_wikipedia": sorted(a - b), "only_slickcharts": sorted(b - a)}


MIN_SNAPSHOT = 480          # a list much shorter than ~503 means the page changed or broke: never let it shrink the index

def members(con) -> set[str]:
    """Tickers in the NEWEST saved S&P 500 snapshot (the index as it is now)."""
    last = con.execute("SELECT max(ingested_at) FROM universe WHERE market='US' AND index_name='SP500'").fetchone()[0]
    return {r[0] for r in con.execute("SELECT ticker FROM universe WHERE market='US' AND ingested_at=?", [last]).fetchall()}

def active(con, keep_days: int = 30) -> list[str]:
    """What to keep downloading: today's members, plus stocks the agent suggested in the last 30 days (the forward test
    needs their prices) and stocks you hold. A stock that left the index stops being updated; its old data is KEPT."""
    s = members(con)
    for q in ("SELECT ticker FROM agent_ideas WHERE sent_at >= now()::TIMESTAMP - to_days(?)",
              "SELECT ticker FROM paper_signals WHERE status IN ('open','pending') AND ? >= 0"):
        try: s |= {r[0] for r in con.execute(q, [keep_days]).fetchall()}
        except Exception: pass
    try:
        from ..broker import AlpacaPaper
        s |= {x["symbol"] for x in AlpacaPaper().positions()}
    except Exception: pass
    return sorted(s)
