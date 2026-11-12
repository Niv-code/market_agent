"""Phase 1 smoke test: small universe + 5 tickers. Run from project root:
    .venv/bin/python scripts/test_ingest.py
"""
from market_agent.db import connect
from market_agent.ingest import universe, prices

df = universe.sp500()
print(f"S&P 500 universe: {universe.save(df)} tickers")

print("US prices:", prices.ingest("US", ["AAPL", "MSFT", "NVDA"], start="2024-01-01"), "rows")

con = connect()
print(con.execute("""
    SELECT market, ticker, count(*) bars, min(trade_date) first, max(trade_date) last,
           round(min(close),2) min_close, round(max(close),2) max_close
    FROM prices_daily GROUP BY 1,2 ORDER BY 1,2""").df().to_string(index=False))
