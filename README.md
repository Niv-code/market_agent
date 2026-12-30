# Multi-Agent Automated Trading System

A Python system that collects US market data, tests trading strategies on 10+ years of history, and trades
the strategies that pass through the Alpaca paper-trading API. It runs 24/7 on a Linux cloud server, with a
mobile web app and Telegram alerts. Every strategy is judged against one bar: simply holding the S&P 500.

## Results
| Question | Answer |
|---|---|
| Does an LLM reading company filings pick better stocks than plain code? | **No.** On 4,500 SEC filings (2022-2026), LLM picks returned -0.42% per trade vs. -0.36% for a rule-based agent (10-day return vs. the S&P 500, after costs). The difference is not significant. |
| Does the market engine beat the S&P 500? | **No.** 9.1% a year vs. 14.3% since 2016, but its worst drawdown was smaller (-25% vs. -34%). |
| Did anything beat the index? | **No.** 20+ strategies (ML stock picking, event-driven, factor funds, index mixes, calendar effects) failed rules written before each test. |

## Architecture
```
Data sources                Storage            Agents                    Execution
Alpaca, SEC EDGAR,   -->    DuckDB      -->    news reader (LLM)   -->   allocator --> Alpaca paper API
RSS news, Yahoo             (prices,           critic (LLM)              risk limits in code
                            filings, news)     portfolio allocator
                                               strategy pipeline   <-->  shared SQLite board
                                               monthly reviewer
Scheduler (APScheduler, 15-minute cycle) · FastAPI mobile web app · Telegram alerts · systemd on a Linux server
```

## The five agents
| Agent | Job | How |
|---|---|---|
| News reader | Reads SEC filings and news, suggests trades | Two LLM stages (DeepSeek): a fast model extracts events, a stronger one confirms; quotes verified in code |
| Critic | Reviews every suggestion | LLM names the most likely way the trade fails |
| Portfolio allocator | Splits capital between the engine, ideas and cash | Rules in code; no leverage, per-part caps |
| Strategy pipeline | Tests one new strategy a month | Backtest against fixed pass criteria |
| Monthly reviewer | Monthly profit vs. the S&P 500 | Report from the broker's account history |

Next to them, a **market engine** holds the 6 strongest markets (stocks, bonds, gold, oil, real estate,
crypto) that are in an uptrend, rebalanced monthly.

## How strategies are tested
- **Rules first:** each test's rule and pass bar are written down before any result is seen (`docs/PRE_REGISTRATION_*.md`).
- **Every variant counted**, because testing many ideas makes a lucky pass likely.
- **Realistic costs**, and automated tests that fail if a backtest uses future data.
- **Statistics:** bootstrap confidence intervals, beta-adjusted checks; company names masked so the LLM cannot recall outcomes.

## Tech stack
Python 3.11 · pandas · NumPy · DuckDB · SQLite · scikit-learn · LightGBM · DeepSeek API · FastAPI ·
APScheduler · systemd · Alpaca, SEC EDGAR and Telegram APIs · pytest (127 tests)

## Repository layout
```
src/market_agent/   ingest/ (data), agent/ (LLM reader and critic), trading/ (engine, allocator, executor),
                    ml/ (walk-forward experiments), app/ (FastAPI web app), agents.py (shared board)
scripts/            scheduled jobs and research scripts (backtests, tests A1 and beat-the-index)
tests/              pytest suite, including look-ahead-bias tests
deploy/             server setup and update scripts
docs/               pre-registered test rules and results; OPERATIONS.md is the detailed guide to how it runs
```

## Running it
    uv sync --extra dev
    cp .env.example .env        # add Alpaca paper, DeepSeek and Telegram keys
    uv run pytest -q

## Notes
- Paper trading only: the broker client refuses any live-money endpoint. Not financial advice.
- Built with AI pair-programming (Claude Code); design, decisions and testing are mine.
