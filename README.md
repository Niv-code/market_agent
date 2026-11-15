# Market Agent

A decision-support system for US stocks (the S&P 500 only). It reads news and SEC filings all day, asks an AI model what each item
means for each company, scores the results with transparent rules, and sends short **BUY / SELL-REVIEW / UPDATE** messages to
Telegram. It trades **paper money only** (Alpaca demo account). It is a research project that tests one question honestly:

> *Can an AI that reads company news and filings find stocks that beat the market, after costs, on data it has never seen?*

**Nobody has shown that it can, and neither has this project yet.** Everything below is built so the answer comes from data, not hope.

---

## Where we stand (honest status)

| Question | Answer so far |
|---|---|
| Do price-based rules (trends, indicators, machine learning) beat the market? | **No.** Both the baseline backtests and the walk-forward ML were about equal to or worse than just holding SPY. |
| Does the "buy after a strong earnings reaction" rule work? | **Not confirmed.** It passed on 2016-24 data, then failed the one-shot test on the untouched 2025+ data (Sharpe 1.00 vs 1.30 for random earnings events). That test is now used up. |
| Does the AI read news correctly? | **Mostly.** On a fresh, never-seen sample of 50 items: Flash 88%, Pro 98% (small sample; labels first drafted by Claude, 20 rows spot-checked by the owner with 100% agreement). |
| Do the agent's BUY ideas make money? | **Unknown.** This is what the forward test measures, starting from the first idea it sends. |

The only honest benchmark is **holding SPY** (the S&P 500 index fund). Any idea has to beat that after costs.
There is no real-money step until the forward test passes *and* three further months of results exist.

---

## How the agent decides to suggest a stock

```
news + SEC 8-K filings ──► name check ──► Flash reads ──► code verifies ──► Pro confirms ──► score ──► filters ──► message
   (every 15 min)        (is the stock   (cheap model:   (is the quote    (stronger model:   (fresh,    (trend, liquidity,   (+ logged for
                          really named?)  event, +/-,     really in the    must agree on      sized,     old news, earnings   the forward
                                          size, quote)    source?)         stock + direction) weighted)  soon, market)         test)
```

1. **Collect.** SEC 8-K filings plus their press-release text every 15 minutes (07:10-19:55 ET), and news from Yahoo, CNBC, MarketWatch and the Fed.
2. **Name check.** An item counts for a stock only if it actually names the company (stops "Bank of Canada" being filed under Colgate).
3. **Flash reads** each item (DeepSeek, cheap): which stock, event type, positive/negative, size 1-5, confidence, exact quote.
4. **Plain code verifies.** No model involved. An answer whose quote is not in the source, or whose stock was not linked, is thrown away.
5. **Pro confirms** (DeepSeek, stronger). It must agree on the *same stock and direction*. A "no catalyst" from Pro stops a BUY.
6. **Score** = event weight x size x confidence x source reliability x freshness (halves every 24 h, only the last 48 h count).
   One event counts once however many articles repeat it. A BUY needs a score of 0.30 or more and a confirmed catalyst of size 3+.
7. **Filters** reject the stock if: earnings news is more than 3 days after the SEC filing (old news), the next earnings report is
   expected within 10 days, price under $10 or thin trading, a clear downtrend, overbought (RSI above 75), already up more than 12% in
   5 days, today's move outside -5%..+6%, SPY below its 200-day average, or you already hold it / it was suggested in the last 5 days.
8. **Size and levels:** risk 1% of the account, stop 2 ATR below, target 4 ATR above, no position over 10% of the account, at most 5 ideas per message.
9. **Message and record.** Pro adds a one-line "how this could fail". Every sent idea is logged with a fingerprint of all rules.

Rules live in two files: [catalyst.py](src/market_agent/agent/catalyst.py) (what the model is told) and
[advisor.py](src/market_agent/agent/advisor.py) (scoring, filters, sizing).
A plain-language spec with the pass criteria is in [docs/PRE_REGISTRATION_agent_catalyst.md](docs/PRE_REGISTRATION_agent_catalyst.md).

The agent does **not** learn on its own and does not build a starter portfolio. With nothing held it behaves the same: it suggests
a stock only when an idea passes every check, so there can be days or weeks without one. Cash is a valid position.

---

## What runs when (the scheduler)

Start it once and leave it running. Times are US Eastern, trading days only.

| Time (ET) | Job |
|---|---|
| 08:30 | Pre-open: full news refresh, report, two Telegram messages (your positions + the agent) |
| every 15 min, 07:10-19:55 | SEC fast path (new filings + press-release text), then the agent reads them (covers after-hours earnings) |
| 09:30 ... 15:30, 16:00 | Hourly scan: message only if something changed |
| 16:35 | Post-close: prices, ledger, report, two Telegram messages |
| Friday 17:00 | Weekly health check (uptime gaps, LLM spend, forward-test status) |

The PC must be on and awake during the US market day (about 15:30-23:40 Israel time). See [deploy/](deploy/) for moving it to a 24/7 server.

## What the Telegram messages look like

```
🧠 AGENT 10:30 ET · SPY -0.4% · VIX 19.3 · risk-on
BUY ideas:
 ▸ XYZ $84.20 — Raised full-year guidance after strong Q3 beat [guidance, score 0.62]
    ~118 sh, stop 80.10, target 92.40
    ⚠ risk: Earnings gap already priced in; could fade after the open.
Unproven news-based ideas, paper-tested only. Not advice.
```
```
🔔 10:30 ET · SPY -0.4% · VIX 19.3 · risk-on
SELL: nothing
HOLD:
 ▲ SPY $751.20  +0.3% today, +0.2% since entry
```
(XYZ is an invented example.) On quiet days the agent says "no idea passed all checks" and lists the closest candidates with the reason each failed.

---

## Setup

Requirements: Linux or WSL2, Python 3.10+, [uv](https://docs.astral.sh/uv/). No GPU needed (the AI runs on DeepSeek's servers).

```bash
uv sync --extra dev                 # install everything
cp .env.example .env                # then fill in the keys (see below); .env is git-ignored, never share it
```

| Key in `.env` | What it is for |
|---|---|
| `DEEPSEEK_API_KEY` | The AI models (Flash and Pro). Prepaid balance; daily spend is hard-capped. |
| `ALPACA_API_KEY`, `ALPACA_SECRET_KEY` | Your Alpaca **paper** account (balances, positions, optional paper orders). |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Where messages are sent. |
| `SEC_USER_AGENT` | Contact string SEC requires, e.g. `"MarketAgentResearch you@example.com"`. |
| `FRED_API_KEY` | Free macro data (rates, inflation). |
| `TIINGO_API_KEY` | Second price source used to cross-check Yahoo. |

First-time data load (once, takes a while; each step prints what it did):

```bash
.venv/bin/python scripts/run_phase1.py            # S&P 500 list + 10 years of prices + quality report
.venv/bin/python scripts/build_features.py        # technical features
.venv/bin/python scripts/fetch_sec_history.py     # earnings-filing history (used for freshness and the earnings blackout)
.venv/bin/python scripts/ingest_text.py           # news + filings + macro
.venv/bin/python scripts/llm_check.py             # verifies the DeepSeek key and model names
.venv/bin/python scripts/alpaca_check.py          # verifies the Alpaca paper connection (no orders)
```

Run the scheduler (and see its plan):

```bash
.venv/bin/python scripts/scheduler.py --show                         # print the schedule
nohup .venv/bin/python scripts/scheduler.py >> logs/scheduler.out 2>&1 &
```

## Everyday commands

| Command | What it does |
|---|---|
| `scripts/candidates.py --days 5 --extract` | Research view: best positive-news stocks and why each passes or fails the checks. Logs nothing. |
| `scripts/agent_run.py --kind hourly --no-send` | Run the agent now and print the message without sending it. |
| `scripts/forward_report.py [--ablation]` | Forward-test status against the pre-registered criteria. Bugs and data problems only; never tune on it. |
| `scripts/weekly_check.py --no-send` | The Friday health check, printed. |
| `scripts/freshness.py` | Is every data source up to date? |
| `scripts/place_orders.py` | Old earnings-rule orders (dry run unless `--send`). |
| `pytest -q tests` | All tests (44). |

## Switches and controls

| Control | Effect |
|---|---|
| `data/AGENT_ENABLED` (empty file) | Present = the agent sends Telegram messages and logs ideas. Delete it to silence the agent. |
| `data/AUTO_PAPER_ORDERS` (empty file) | Present = BUY ideas also become Alpaca **paper** bracket orders (stop + target) with a 10-session exit. Off by default. |
| `config/holdings.yaml` | Stocks you own *outside* the Alpaca paper account (real money, another broker). Alpaca paper positions are read automatically. |
| `config/llm.yaml` | Models, prices and the **$1/day** spending cap (enforced before every call). |

Positions you buy by hand in the Alpaca paper account are picked up within about 15 minutes. They get price alerts with the standard
stop/target (2 and 4 ATR from your entry) and news alerts. The agent never suggests buying something you hold.

## Safety rules

- **Paper only.** [broker.py](src/market_agent/broker.py) refuses any endpoint except Alpaca's paper API. Orders are dry runs unless explicitly sent.
- **Secrets** live only in `.env` (git-ignored). Never paste keys into chat, code or commits.
- **Spend cap.** Each call checks the day's worst-case cost first and stops when the cap would be exceeded. Typical use: about $0.15-0.30 per day.
- **The AI never has the last word on risk.** Sizing, stops and filters are plain code the model cannot override.
- **Verification.** Every AI answer is checked in code (the quote must exist in the source). Anything unverifiable is rejected and logged.

## How we keep the results honest

- **Point-in-time data.** Each document stores when it was *published* and when *we saw it*. Backtests use the second. A test (`test_no_lookahead`) proves features never peek ahead.
- **Pre-registration.** Pass criteria and every rule number were written down **before** the first idea was sent, and are fingerprinted on every idea. Changing a rule starts a separate test; ideas with different fingerprints are never pooled.
- **Forward test, not backtest.** The historical holdout is used up. From the first sent idea, results are judged on new data: 10-session return vs SPY and costs, vs random stocks, and vs random stocks that pass the same technical filters.
- **Pass bar:** at least 60 ideas over at least 8 weeks; mean net return above zero with its 95% interval above zero; beats the random control; hit rate above 50%; no stock supplying more than 10% of profit. Not enough data means "not enough data", never a pass.
- **Known biases:** the stock list is today's S&P 500 (survivorship); the agent reads news that is often hours old, so some price reaction is already done.

## Project map

```
src/market_agent/
  agent/       catalyst.py (prompt + verifier), advisor.py (score, filters, message), forward.py (the test), orders.py (paper orders)
  text/        fetch.py (RSS, SEC, FRED, filing text), enrich.py (cleaning, ticker linking), store.py, health.py, search.py
  ingest/      prices.py, universe.py (S&P 500 list)        ml/  walk-forward machine-learning experiments (no edge found)
  features.py (60 technical features)  backtest.py  events.py  live.py (paper ledger, reports)  notify.py (Telegram)
  llm.py (DeepSeek client, cache, cost cap)  broker.py (Alpaca paper)  db.py (DuckDB schema)  calendar.py  quality.py
scripts/       everything you run by hand or the scheduler runs (see tables above)
config/        llm.yaml, holdings.yaml, markets.yaml, benchmarks.yaml
docs/          PRE_REGISTRATION_agent_catalyst.md
deploy/        files to run the scheduler on a 24/7 server
tests/         44 tests: no-lookahead, verifier, scoring, filters, forward test, orders, Telegram, budget
data/          market.duckdb and evaluation files (git-ignored; back it up yourself)      logs/  reports/
```

Data lives in one DuckDB file (`data/market.duckdb`). DuckDB allows one writer at a time, so scripts that write must not run
at the same moment; the scheduler runs its jobs one after another for this reason.

## Known limits

- The extractor was checked on filings by eye (30 real 8-Ks) but not yet on a labeled set.
- The "next earnings date" is an estimate (last SEC earnings filing + 91 days).
- News sites recirculate stories; the freshness rule removes most but not all of the lag.
- If the PC sleeps or is off during market hours, jobs are skipped and news may be missed.
- Evaluation labels were first drafted by an AI and spot-checked by the owner, a small sample.

## More

[ROADMAP.md](ROADMAP.md) lists what is done and what remains. Remaining items are mostly time-based (uptime gates, 60 ideas over 8 weeks,
3 months before any real money) and the optional move to a server.

*This project is a research tool. Nothing it produces is investment advice.*
