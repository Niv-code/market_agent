"""    .venv/bin/python scripts/crosscheck.py"""
from market_agent.db import connect
from market_agent.crosscheck import compare
T = "AAPL MSFT NVDA TSLA GOOGL AMZN KO XOM JPM SPY".split()   # splits + dividends + ETF
print(compare(connect(), T, "2020-01-01", "2026-11-06").to_string(index=False))
