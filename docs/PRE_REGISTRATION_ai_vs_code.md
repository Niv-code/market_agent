# Pre-registration: does the AI reader beat a code-only agent? (test A1)

Written 2026-12-28, before any filing text was read by the AI and before any return in the test window was looked at.
Changes after this date go into dated amendments at the bottom; nothing above them is edited.

## Why
Stage 5 of the plan spends money on AI reading of thousands of SEC filings. That is worth it only if the AI picks better
trades than plain code that uses the filing's own SEC item codes (free, no AI). If it does not, the AI leaves trading and its
30% of the account goes to the market engine (with the user's approval), and stage 5 continues without a reading budget.

## Data
- Companies: every company in SEC `company_tickers_exchange.json` listed on Nasdaq, NYSE or Cboe (taken 2026-12-28).
  Companies that were delisted before that day are NOT included (survivorship bias). Both agents are judged on the same
  filings, so the comparison is affected far less than the absolute returns; the absolute returns are reported as biased.
- Filings: every 8-K of those companies from 2015-07-01 (SEC submissions JSON, with its item codes and acceptance time).
- Prices: Alpaca daily bars (SIP feed, adjusted for splits and dividends), which map renamed tickers to their history.
  The $10 price filter uses adjusted prices, so it is slightly stricter in the past; the same for both agents.

## One trade per filing, the same for both agents
- Decision uses only what was known: the features at the last close BEFORE the filing's acceptance time.
- Entry: the close of the first session whose close is after the acceptance time (as `agent/forward.py`).
- Result: the stock's return over the next 10 sessions minus SPY's, minus 0.1% cost (the forward test's numbers).
- Shared filters (the live agent's, `agent/advisor.py`, unchanged): price >= $10, 20-day dollar volume >= $20M, not below
  both the 50- and 200-day averages, day return between -5% and +6%, RSI14 <= 75, 5-day return <= +12%, SPY above its
  200-day average, no earnings report expected within the 10 days (last item 2.02 + 91 days), the company's own 8-K did not
  report a change of control (item 5.01) in the last 30 days, and no second idea in the same stock within 5 calendar days. The live S&P 500 membership rule is dropped: this test covers all listed companies.
- Filings that fail a shared filter are never read by the AI (they could not become a trade for either agent).

## The two agents
- **Code agent:** on 2016-01-01..2021-12-31 (training), for each item code except 9.01 (exhibits), the mean result of
  filings that carry it and pass the shared filters. Codes with at least 300 filings, a mean of at least +0.10% and t >= 2.0
  are "buy codes". In the test, the code agent buys every sampled filing with a buy code. If no code qualifies, the code
  agent buys every sampled filing (the simplest code agent).
- **AI agent:** the live pipeline unchanged (prompt v3, DeepSeek Flash then Pro on non-neutral Flash catalysts of
  magnitude >= 2, the live score, BUY at score >= 0.30 with a Pro-confirmed catalyst of magnitude >= 3, the live 3-day
  earnings-freshness rule). Input is what the live agent gets for an 8-K: the title, the item list and up to 3,000
  characters of the press release (EX-99.1) or the filing body. News articles are not part of this test.

## Sample read by the AI (fixed seed 20261228)
- 2,800 filings from 2025-07-01..2026-12-08: after the models' reported knowledge cutoff (May 2025, from secondary sources),
  read as the live agent reads them.
- 1,700 filings from 2022-01-01..2025-06-30: before the cutoff, so company names and tickers are replaced by
  "the Company" / "XXXX" to keep the model from remembering what happened next.
- Drawn at random from the filings that pass the shared filters in each window.
- Spend: at most $4.00 in total, enforced in code (one-time job cap approved by the user 2026-12-28; the live $1/day cap is
  unchanged). After 200 filings the real cost is measured; if the projection is above $4 the job stops and asks.

## Decision (on the 4,500 sampled filings)
diff = mean result of AI buys - mean result of code-agent buys. 90% interval from 10,000 bootstrap draws of filings
(paired: a filing bought by both counts in both).
- **AI wins:** at least 100 AI buys, diff >= +0.50 point, the interval's low end above 0, the AI buys' mean above 0, and
  diff above 0 in the after-cutoff part alone.
- **AI loses:** at least 100 AI buys and (diff <= 0 or the AI buys' mean <= 0).
- **Unclear:** anything else (including fewer than 100 AI buys). Reported as is, with the cost of a larger sample.
Also reported, not part of the decision: both agents vs buying every sampled filing, hit rates, each window separately,
and the code agent on all test filings (not only the sample).

## What happens next
- Wins: the AI stays; stage 5 continues with AI reading.
- Loses: proposal to remove the AI from trading and move its share to the engine (user decides).
- Unclear: the user decides whether a larger sample is worth its cost.

## Variant log
| Id | Date | What | Result |
|---|---|---|---|
| A1 | 2026-12-28 | This test (with the 2026-12-28 amendments) | **AI LOSES** (below) |

## Amendments
- 2026-12-28 (approved by the user; written before any filing was read by the AI and before any test-window return was
  looked at; nothing above is changed):
  1. The 90% interval comes from a bootstrap of calendar WEEKS (by entry date), not of single filings: filings of the same
     week move together, so the per-filing interval would be too narrow.
  2. A second result per filing: the stock's return minus beta x SPY's return minus 0.1%, beta from the 252 sessions before
     the decision (at least 126). "AI wins" now also needs the beta-adjusted diff above 0 with its week-bootstrap 90%
     interval above 0. The other rules are unchanged.
  3. Reported only (not part of the decision): on every read filing, the mean result of filings the AI scored above 0 minus
     those it scored below 0 (with its week-bootstrap interval), and the rank correlation of the AI score with the result.
- 2026-12-28 (cost check after 200 filings, before any result was looked at): the measured cost projected $5.01 for the
  sample (Pro was asked on 39% of filings, not about a third, and wrote longer answers). The user raised the one-time job cap
  to $5.10 so the full 4,500-filing sample is read as registered. Nothing else changes.
- 2026-12-28 (at 500 filings read, no result looked at): the projection reached $5.10, equal to the cap. The cost check is
  the one after 200 filings, which the user answered by raising the cap; from here only the hard $5.10 cap applies. If it
  stops the job before the end, both agents are judged on the filings that were read (the reading order is a fixed random
  order, so the cut is not chosen), and the number not read is reported.

## Result (2026-12-28, 4,499 of 4,500 filings read, one SEC time-out; AI cost $4.98)
Code agent: no item code qualified in training (every code averaged below SPY after costs), so it buys every filing.

| | mean 10-day result after SPY and 0.1% | buys | hit rate |
|---|---|---|---|
| AI agent | -0.42% | 1,111 | 46% |
| Code agent (every filing) | -0.36% | 4,385 | 46% |
| AI, after the cutoff (Jul 2025+) | -0.31% | 726 | 46% |
| Code, after the cutoff | -0.12% | 2,713 | 47% |
| AI, before the cutoff (names hidden) | -0.63% | 385 | |
| Code, before the cutoff | -0.76% | 1,672 | |

- diff AI - code: -0.06% (90% interval by weeks -0.48% .. +0.35%); after the cutoff alone -0.20%.
- Beta-adjusted diff: +0.01% (-0.37% .. +0.40%).
- **Verdict by the rule: AI LOSES** (diff <= 0 and the AI buys' mean <= 0, with 1,111 AI buys).
- Reported only, not part of the decision: filings the AI scored negative did worse than those it scored positive
  (-1.68% over 190 vs -0.31% over 1,321; +1.37%, 90% interval +0.18% .. +2.65%); rank correlation of score with result +0.001.
  This is a lead for a NEW test on new data, not a finding.
- Also: buying stocks after an 8-K with the live filters lost to SPY in every window, with or without AI, and the
  survivorship bias of this data can only make the real numbers worse.
