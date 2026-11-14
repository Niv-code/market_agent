# Pre-registration: agent_catalyst forward test

Written 2026-11-14, BEFORE the agent has produced any recommendation. Not to be edited after the first idea is logged
(changes go in a dated "Amendments" section at the bottom, never by rewriting this text).

## What is being tested
BUY ideas from the news-catalyst agent (Flash extraction on all S&P 500 news, Pro re-check of top candidates, verifier, score
and trend/liquidity filters). Every idea is logged to `paper_signals` with strategy `agent_catalyst` at the time it is sent.

## Definitions
- Idea return = close-to-close return from the first close after the message was sent to 10 trading days later,
  minus SPY over the same window, minus 0.1% round-trip cost.
- Control = for each idea date, one random S&P 500 stock (same date, same horizon, same cost), drawn 1,000 times.

## Pass criteria (all must hold; evaluated once, when the sample is complete)
1. At least 60 ideas AND at least 8 calendar weeks of operation.
2. Mean idea return (after SPY and costs) is above 0, and the 95% bootstrap interval of the mean is above 0.
3. Mean idea return beats the control's median mean (random picks) at the 95th percentile of the 1,000 draws.
4. Hit rate above 50% and no single stock supplies more than 10% of total profit.

## Failure and in-between
- Fail: criteria 2 or 3 not met with 60+ ideas. The agent stays an information tool only, never a trading signal.
- Not enough data: keep collecting. No early stopping on good results and no peeking-based tuning; weekly checks
  are for bugs and data problems only.
- No real money before a pass AND 3 months of forward results.

## Rules to prevent fooling ourselves
- The scoring formula and prompt are frozen once logging starts (prompt_version recorded per idea). A change starts a new,
  separate test with its own count.
- All ideas are counted, including ones the user ignored. Ideas are never deleted.
- Survivorship: universe is the current S&P 500 each day; delisted/removed names are tracked to their last close.

## Frozen parameters (set 2026-11-14, before any idea was sent; source: src/market_agent/agent/advisor.py)
- Reader: Flash extracts catalysts from every news item that names a linked S&P 500 company; Pro must agree on the
  ticker AND direction for a catalyst to count (prompt version v2).
- Score per stock = strongest catalyst per event type (re-reports never add) x event weight x magnitude/5 x confidence x
  source reliability x 0.5^(age in hours/24); top event counts 1.0, a second distinct event 0.5; positives minus negatives.
  Event weights: earnings/guidance/regulatory/legal 1.0, m&a 0.8, product/restructuring/financing 0.7, capital_return 0.6,
  management/analyst 0.5, macro/other 0.
- Sources: news items and SEC 8-K filings (with press-release text), prompt version v3.
- Earnings blackout: no BUY if the next earnings report is estimated within 10 days (last SEC earnings 8-K + 91 days).
- BUY needs score >= 0.30 and a confirmed catalyst of magnitude >= 3 within the last 48 hours.
- Earnings/guidance news must be within 3 days of the SEC 8-K earnings filing (older = recirculated, already priced in).
- Filters: price >= $10, 20-day dollar volume >= $20M, not in a clear downtrend (below both 50- and 200-day average),
  RSI <= 75, 5-day return <= +12%, today's return between -5% and +6%, SPY above its 200-day average, not held, not
  suggested in the last 5 days. At most 5 BUY ideas per message.
- Sizing and exits: 1% equity risk, stop 2 ATR, target 4 ATR, max position 10%, 10-day horizon (the pre-registered
  return is the 10-session close-to-close return above).
- WATCH items (Flash saw it, Pro did not confirm) and SELL-REVIEW / UPDATE lines are NOT part of this test.

## Amendments
- 2026-11-14 (made BEFORE the first idea was logged; the frozen section above was updated in place for these):
  1. The reader now also reads SEC 8-K filings and their press-release text (prompt v3). Filings were never read before.
  2. New filter: no BUY when the next earnings report is estimated (last SEC earnings 8-K + 91 days) within the 10-day window.
  3. A Pro "critic" risk line and a Pro macro note are added to messages. They are informational and never change which ideas are sent.
  4. Every logged idea carries a fingerprint (params_hash) of all frozen numbers and the prompt version; ideas with different
     fingerprints are separate tests and are never pooled.
  5. Optional automatic Alpaca paper orders (switch: data/AUTO_PAPER_ORDERS) and a 10-session exit; these do not alter the
     pre-registered close-to-close measurement.
  6. Informational ablation: ideas are also compared with random stocks passing the same technical filters (not a pass criterion).
