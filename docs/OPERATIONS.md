# Market Agent: how the system runs (detailed operations guide)

A decision-support system for US stocks (the S&P 500 only). It reads news and SEC filings all day, asks an AI model what each item
means for each company, scores the results with transparent rules, and sends short **BUY / SELL-REVIEW / UPDATE** messages to
Telegram. It trades **paper money only** (Alpaca demo account). It is a research project that tests one question honestly:

> *Can an AI that reads company news and filings find stocks that beat the market, after costs, on data it has never seen?*

**Nobody has shown that it can, and neither has this project yet.** Everything below is built so the answer comes from data, not hope.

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
   **Exit plan:** sell at the stop, at the target, or else on the **10th trading day after the buy day**. For stocks you hold in
   Alpaca the messages show "day N of 10" and send a SELL on day 10. The agent only tells you; it sells nothing.
   These exits are risk-discipline rules carried over from the earlier backtests; they have **not** been shown to help the news
   agent. The forward test measures each idea over 10 trading days and ignores the stop and the target.
9. **Message and record.** Pro adds a one-line "how this could fail". Every sent idea is logged with a fingerprint of all rules.

Rules live in two files: [catalyst.py](../src/market_agent/agent/catalyst.py) (what the model is told) and
[advisor.py](../src/market_agent/agent/advisor.py) (scoring, filters, sizing).
A plain-language spec with the pass criteria is in [docs/PRE_REGISTRATION_agent_catalyst.md](PRE_REGISTRATION_agent_catalyst.md).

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
| 09:40 ... 15:55, every 15 min | Trading cycle (`trade_run.py --mode cycle`): 10-day exits, monthly engine rebalance, new ideas, cash to BOXX |
| 16:35 | Post-close: prices, ledger, report, two Telegram messages, daily account summary, database backup, dashboard |
| 16:35, first trading day of the month | Monthly review for the month before (`monthly_review.py`): `reports/monthly/<month>.md` + a message |
| always, every ~45 s | Telegram commands (מצב / עצור / המשך) and the heartbeat ping (`HEALTHCHECK_URL` in `.env`) |
| Friday 17:00 | Weekly health check (uptime gaps, LLM spend, forward-test status) and the engine-vs-rule check |

Since 2026-12-28 everything runs on the 24/7 server (see [deploy/](../deploy/)); code updates go through `deploy/update_server.sh`.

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
| `scripts/trade_run.py --mode cycle --dry-run` | What the trading cycle would do now (sends nothing). `--mode status` / `report` / `weekly` too. |
| `scripts/backup_db.py` | Daily database backup (keeps 5, each checked by opening it). |
| `scripts/app_run.py` | The phone app's server (http://127.0.0.1:8080). |
| `pytest -q tests` | All tests (96). |

## Automatic trading (paper account)

How the money is split (limits enforced in `src/market_agent/trading/book.py` before every buy, tested in `tests/test_trading.py`):

| Part | Share of the account | Rule |
|---|---|---|
| Market engine | up to 70% | Monthly: 43 ETFs (US sectors, countries, bonds, gold, commodities, real estate) + BTC/ETH. Holds the 6 strongest with positive 3/6/12-month momentum that are above their 200-day average, 1/6 each. Empty slots stay in BOXX. Crypto at most 15%. Rule: `trading/engine.py`. |
| Agent ideas | up to 30%, 3% each | Bought within a day of the BUY message, with stop and target attached (GTC), sold at day 10. |
| Pipeline sleeves | 5% each, at most 3, taken from the ideas' 30% | Only strategies that passed the pipeline (below) and you approved, listed in `config/sleeves.yaml`. None yet. |
| BOXX | the rest, minus ~1% cash | A T-bill fund whose interest is in its price (paper pays no dividends, so BIL/SGOV would earn nothing). Sold first whenever a buy needs cash. |

No borrowing: a buy larger than the cash on hand is refused (the account has 4x margin). A part that loses 10% of its starting money stops
buying until `המשך`. Positions that can no longer trade (AES, stuck in a merger) are left out of every number.
Every order carries its owner in `client_order_id` (`engine-…`, `ideas-…`, `cash-…`) and is logged in the `trade_log` table.
Restore a backup: stop the scheduler, copy `data/backups/market-<date>.duckdb` over `data/market.duckdb`, start it again.

## The agent network (plan stage 4)

| Agent | Code | What it does |
|---|---|---|
| Shared board | `agents.py` (`data/agents.sqlite`) | Every agent writes its result here (critic verdicts, pipeline results, allocator decisions, daily part values, monthly reviews). SQLite in WAL mode: several agents can write at once, unlike DuckDB. |
| Pipeline | `trading/strategies.py`, `trading/pipeline.py`, `scripts/pipeline_test.py <id>` | One new profit source tested each month by fixed criteria (`docs/PIPELINE.md`); candidates and their rules wait in `config/candidates.yaml`. A pass waits for your approval. |
| Portfolio manager | `trading/allocator.py` | Monthly, before the engine trades: a part that ran 6 months without profit is closed and its money goes to the engine (if the engine makes money) or stays in BOXX. The engine is never closed by itself: you get a message. |
| Critic | `agent/advisor.py` (`critic_review`), `agent/critic_eval.py` | Gives each idea a pass/reject verdict. Shadow mode: it never blocks anything until its measured rule says so (pre-registration amendment 2026-12-28) and you approve. |
| Monthly review | `scripts/monthly_review.py` | Money per part, trades, what was tested, the manager's decision, the critic's numbers, next month's candidate. |

## Phone app

An installable web app (no app store): account value and split, holdings with profit, every message the system sends, a button
that stops new buys, and push notifications. Server: `src/market_agent/app/server.py`, started by `scripts/app_run.py` (port 8080,
this machine only). On the server, Tailscale serves it over HTTPS to your phone: see [deploy/README.md](../deploy/README.md).
- Login: `APP_PASSWORD` in `.env` (10+ characters). 5 wrong tries lock logins for 15 minutes. The app can pause/resume buying, nothing else.
- Every message also lands in `data/inbox.sqlite` and is pushed to phones that turned notifications on.
- Moving off Telegram: create `data/TELEGRAM_ALERTS_ONLY` and Telegram only gets warnings (⚠ / 🛑); everything still reaches the app.

## Switches and controls

| Control | Effect |
|---|---|
| `data/AGENT_ENABLED` (empty file) | Present = the agent sends Telegram messages and logs ideas. Delete it to silence the agent. |
| `data/AUTO_TRADING` (empty file) | Present = automatic orders in the Alpaca **paper** account (see "Automatic trading" below). Absent = the cycle only prints what it would do. |
| `data/TRADING_PAUSED` (empty file) | Present = no new buys (exits, stops and targets keep working). Telegram `עצור` creates it, `המשך` removes it. |
| `config/holdings.yaml` (private, git-ignored; copy from `holdings.example.yaml`) | Stocks you own *outside* the Alpaca paper account (real money, another broker). Alpaca paper positions are read automatically. |
| `config/llm.yaml` | Models, prices and the **$1/day** spending cap (enforced before every call). |

Positions you buy by hand in the Alpaca paper account are picked up within about 15 minutes. They get price alerts with the standard
stop/target (2 and 4 ATR from your entry) and news alerts. The agent never suggests buying something you hold.

## Safety rules

- **Paper only.** [broker.py](../src/market_agent/broker.py) refuses any endpoint except Alpaca's paper API. Orders are dry runs unless explicitly sent.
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
config/        llm.yaml, markets.yaml, benchmarks.yaml, candidates.yaml, sleeves.yaml, holdings.example.yaml (your real holdings.yaml stays local, git-ignored)
docs/          PLAN.md, PIPELINE.md, PRE_REGISTRATION_agent_catalyst.md, PRE_REGISTRATION_engine.md
deploy/        files to run the scheduler on a 24/7 server
tests/         ~120 tests: no-lookahead, verifier, scoring, filters, forward test, orders, trading limits, app, stage 4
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

[ROADMAP.md](../ROADMAP.md) lists what is done and what remains. Remaining items are mostly time-based (uptime gates, 60 ideas over 8 weeks,
3 months before any real money) and the optional move to a server.

*This project is a research tool. Nothing it produces is investment advice.*
