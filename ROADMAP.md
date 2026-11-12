# Market Agent Roadmap

Scope: S&P 500 only (Tel Aviv dropped: free Yahoo data lacks pre-2026 Sunday sessions). Free data. Hosted DeepSeek API. Python + DuckDB.
Output: 2 reports/day (US pre-open, US post-close).
Rule: each phase ends with a **gate**. Don't start the next phase until the gate passes.

---

## Phase 0: Environment (DONE)
- [x] Project layout, `pyproject.toml`, DuckDB schema (point-in-time, `ingested_at`)
- [x] `uv` + `.venv` working
- [ ] `.env` file for secrets (DeepSeek key), `.env.example` committed
- [ ] `git init`, first commit

**Gate:** `.venv/bin/python -c "import market_agent"` works.

---

## Phase 1: Price and universe ingestion
- [ ] Run S&P 500 universe load; snapshot daily
- [ ] Backfill ~10 years of daily prices (US)
- [ ] Data-quality checks: missing days vs exchange calendar, gaps, split anomalies, zero volume
- [ ] Add index/ETF/macro-proxy series: SPY, QQQ, sector ETFs, VIX
- [ ] Trading calendar module (`XNYS`, `XTAE`) used by all jobs

**Gate:** quality report shows <1% missing bars; spot-check 10 tickers against a second source.

---

## Phase 2: Technical features and baseline backtest
- [ ] Feature module: returns, ATR, RSI, MACD, MA structure, relative strength vs index/sector, volume anomalies, breakout/base detection, swing-point support/resistance
- [ ] Feature table in DuckDB, computed point-in-time (only data up to t)
- [ ] Backtester: next-bar execution, costs and slippage, weekly holding period, ATR stops
- [ ] Metrics: Sharpe, Sortino, max drawdown, hit rate, payoff, turnover; benchmark vs buy-and-hold
- [ ] Reserve an untouched holdout period (never tuned on)

**Gate:** baseline results exist and are honest. If technicals alone show no edge after costs, that's the number news must beat.

---

## Phase 3: Text ingestion (news, macro, filings)
- [ ] RSS ingest (Fed, BLS, SEC, Reuters/other permitted feeds)
- [ ] GDELT, FRED, SEC EDGAR jobs
- [ ] Dedup near-identical articles, entity linking to tickers/sectors, source reliability weights
- [ ] `documents` table with `published_at` AND `ingested_at`
- [ ] Embeddings + vector index (DuckDB VSS or a local store)
- [ ] Check licensing and ToS for each source

**Gate:** 2+ weeks of continuous ingestion with no silent gaps; freshness alert works.

---

## Phase 4: LLM layer (DeepSeek)
- [ ] `llm.py` wrapper: client, retries, caching by content hash, cost logging, model-agnostic interface
- [ ] News/catalyst agent: JSON schema output (ticker/theme, catalyst, direction, magnitude, confidence, evidence IDs)
- [ ] Verifier: reject output with no evidence or quotes that don't appear in the source
- [ ] Hand-label ~200 items as an evaluation set; measure accuracy
- [ ] Macro/regime agent (risk-on/off, rate path)

**Gate:** catalyst extractor reaches an agreed accuracy on the labeled set; zero uncited claims in output.

---

## Phase 5: Synthesis, risk and reports
- [ ] Scoring: transparent formula or small calibrated model combining technical, news and regime signals
- [ ] Trade card: direction, thesis, conviction, entry, stop, targets, horizon, invalidation
- [ ] Critic pass (what would break the thesis)
- [ ] Risk layer (hard-coded, no LLM override): position size, sector and correlation caps, event blackouts, drawdown breaker
- [ ] Report templates (Markdown/HTML): pre-open and post-close (US)
- [ ] Pre-open: overnight moves, futures, calendar, new catalysts. Post-close: what happened, setup status, levels for tomorrow

**Gate:** both reports generate end-to-end from the database with citations.

---

## Phase 6: Automation and monitoring
- [ ] Scheduler (cron/APScheduler) with timezone-aware triggers per market and holidays
- [ ] Hosting decision: GitHub Actions or a small VPS (WSL sleeps when the PC is off)
- [ ] Delivery: email, Telegram or file output
- [ ] Monitoring: data freshness, job failures, API cost, feature drift

**Gate:** 2 weeks of unattended daily runs with no missed reports.

---

## Phase 7: Evaluation and feedback loop
- [ ] Outcome tracker: after each card's horizon, record hit target / hit stop / return
- [ ] Forward (paper) track record; compare against Phase 2 baseline
- [ ] Ablation: does news add value over technicals alone?
- [ ] Feed historical hit rates back into scoring and confidence
- [ ] Caution: LLM may remember historical outcomes, so rely on forward testing, not historical LLM backtests

**Gate:** at least 3 months of forward results before any real money.

---

## Phase 8: Specialization (optional, later)
- [ ] LoRA fine-tune for output format, catalyst taxonomy and sentiment calibration, using accumulated labeled data
- [ ] Optional paper-trading broker integration
- [ ] Portfolio-level features, long-term investment view

---

## Suggested order and rough effort

| Phase | Effort | Depends on |
|---|---|---|
| 1 Prices | 1-2 days | Phase 0 |
| 2 Features + backtest | 3-5 days | 1 |
| 3 Text ingestion | 3-5 days | 1 (can overlap with 2) |
| 4 LLM layer | 4-6 days | 3 |
| 5 Synthesis + reports | 4-6 days | 2, 4 |
| 6 Automation | 2-3 days | 5 |
| 7 Evaluation | ongoing | 6 |
| 8 Fine-tuning | later | 7 |
