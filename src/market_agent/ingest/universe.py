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
