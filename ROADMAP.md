# Market Agent Roadmap (refreshed 2026-11-14)

Scope: S&P 500 only (Tel Aviv dropped). Free data. Hosted DeepSeek API ($1/day cap). Python + DuckDB. Paper trading via Alpaca.
Output: Telegram, short bottom-line messages (pre-open, hourly changes, post-close).
Rule: each phase ends with a **gate**. Honest results only; the 2025+ historical holdout is consumed, so new ideas are tested forward only.

---

## Phase 0: Environment: DONE
- [x] Layout, pyproject, uv + .venv, DuckDB schema (point-in-time)
- [x] `.env` for keys, `.env.example`
- [x] git repo (2 commits; latest work uncommitted: config/llm.yaml, scripts/apply_spotcheck.py)

## Phase 1: Prices and universe: DONE
- [x] S&P 500 universe, ~10y daily prices, quality checks, Tiingo cross-check, NYSE calendar, benchmarks

## Phase 2: Features and baseline backtest: DONE
- [x] 60 features, backtester with costs, walk-forward ML
- Result: technicals and ML show **no edge**; earnings-reaction rule **not confirmed** on the holdout (holdout now used up)

## Phase 3: Text ingestion: DONE (gate partly open)
- [x] News RSS/Yahoo, SEC filings (per-company), FRED, dedup, ticker linking, embeddings
- [x] Freshness monitor
- [ ] Gate: 2+ weeks of continuous ingestion without gaps (only just started)

## Phase 4: LLM layer: MOSTLY DONE
- [x] `llm.py`: retries, cache, cost log, hard $1/day cap
- [x] Step 1: catalyst extractor (DeepSeek, JSON)
- [x] Step 2: plain-code verifier (quote must be in source, ticker must be linked)
- [x] Step 3: evaluation set labeled. Flash **84.5%**, Pro **89.5%** (you checked 20 rows, 90% agreement with Claude)
- [x] Fix ticker linking: item must name the company (prompt v2 + `about_tickers`, skips the LLM call otherwise)
- [x] Added `financing` event type (prompt v2)
- [x] Re-eval under v2 on the same 111 items: Flash 94.5%, Pro 93.0% (tuned on these items, so optimistic; Pro now misses 5 real catalysts). Needs a fresh unseen sample
- [x] Step 4 built (src/market_agent/agent/advisor.py, scripts/agent_run.py), wired into the scheduler; messages stay OFF until you create data/AGENT_ENABLED
- [ ] Macro/regime agent (later, optional)

## Phase 5: Synthesis, risk, reports: PARTLY DONE
- [x] Hard-coded risk layer (1% risk, ATR stop, 10% max position, 10 positions max)
- [x] Pre-open / post-close / hourly Telegram messages, price context lines
- [x] Score formula + trend/liquidity/freshness/regime filters (frozen in the pre-registration)
- [x] Each BUY idea shows price, reason, size, stop, target
- [ ] Critic pass on top ideas (Pro): "what would break this?"

## Phase 6: Automation: PARTLY DONE
- [x] Scheduler (APScheduler, NYSE hours, holidays), cost and freshness alerts
- [x] Scheduler restarted 2026-11-14 (next run Mon 08:30 ET)
- [x] Auto-start at Windows logon (Startup folder: MarketAgentScheduler.vbs). Untested across a reboot; PC sleep still stops it
- [ ] Gate: 2 weeks unattended with no missed reports
- [ ] Cloud server decision, only if forward results are profitable

## Phase 7: Evaluation (forward test): STARTED 2026-11-13
- [x] Ledger (`paper_signals`) and outcome tracker
- [x] Pass criteria written before any idea: docs/PRE_REGISTRATION_agent_catalyst.md
- [x] Every SENT BUY idea is logged (paper_signals status 'idea' + agent_ideas); `scripts/forward_report.py` scores them vs the pre-registered criteria
- [ ] Ablation: does news add value over technicals alone?
- [ ] Gate: 3 months of forward results before any real money

## Phase 8: Optional, later
- [ ] Fine-tune on accumulated labels, Alpaca auto-orders (paper, only with your OK), long-term view

---

## Step 4 in detail (what we build next)
1. **Daily scan of all 503 stocks:** Flash reads every new news item (~$0.15-0.30/day), verifier checks each answer.
2. **Score each stock:** direction x size x confidence x source reliability x recency, then filter by trend, liquidity, not overheated, ATR.
3. **Pro re-checks top ~20** candidates and anything you hold (~$0.05-0.10/day).
4. **Telegram:** BUY ideas (reason, stop, target, size), SELL/avoid flags for held stocks, important updates. Labeled "idea to research, unproven".
5. **Log every idea** to the ledger for the forward test.
