# Market Agent Roadmap (refreshed 2026-11-14, after the upgrade round)

> Superseded: the current plan and task tracker is docs/PLAN.md (generated from dashboard/plan.yaml).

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

## Phase 4: LLM layer: DONE
- [x] `llm.py`: retries, cache, cost log, hard $1/day cap
- [x] Catalyst extractor + plain-code verifier (quote must be in source, ticker must be linked)
- [x] Evaluation: v1 Flash 84.5% / Pro 89.5%; v2 on a FRESH unseen sample (50 items, you spot-checked 20 with 100% agreement): Flash 88%, Pro 98%
- [x] Ticker must be named and be the subject (prompt v2); `financing` event type
- [x] Prompt v3: reads SEC 8-K filings and their press-release text (checked by hand on 30 real filings)
- [x] Macro note (Pro, one line in the pre-open message, informational)
- [ ] Optional later: evaluate v3 on filings with a labeled set (only eyeballed so far)

## Phase 5: Synthesis, risk, reports: DONE
- [x] Hard-coded risk layer (1% risk, 2 ATR stop, 4 ATR target, 10% max position)
- [x] Step 4 agent (src/market_agent/agent/advisor.py, scripts/agent_run.py): frozen score + filters (freshness, earnings blackout, trend, liquidity, overbought, regime)
- [x] Message: BUY ideas with price, reason, size, stop, target; WATCH / SELL-REVIEW / UPDATE
- [x] Critic pass (Pro): one "how this fails" line per BUY idea (informational)

## Phase 6: Automation: DONE except time-based gates
- [x] Scheduler: pre-open, hourly, post-close, **15-minute SEC fast path 07:10-19:55 ET**, Friday weekly health check
- [x] Windows auto-start (Startup folder), heartbeat (the agent always sends the pre-open message)
- [x] Server kit for 24/7 hosting: deploy/ (setup script, systemd unit, README). Not provisioned: needs your server
- [ ] Gate: 2 weeks unattended with no missed hours (weekly check reports it)
- [ ] Gate: 2+ weeks of continuous ingestion (same)
- [ ] Decision: move to a server (free Oracle VM or ~$4/month); recommended before the forward test gets long

## Phase 7: Evaluation (forward test): RUNNING from the first sent idea
- [x] Pass criteria frozen before any idea: docs/PRE_REGISTRATION_agent_catalyst.md (+ parameter fingerprint on every idea)
- [x] Every sent BUY idea logged; scripts/forward_report.py [--ablation] scores it (bootstrap CI, random control, technical-only control)
- [x] Optional paper orders with real fills (switch: data/AUTO_PAPER_ORDERS) and 10-session exit
- [ ] 60+ ideas over 8+ weeks, then the verdict
- [ ] Gate: 3 months of forward results before any real money

## Phase 8: Optional, later
- [ ] Fine-tuning, paid data, real-money execution: only after a forward-test PASS
