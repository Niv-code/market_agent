# The monthly pipeline: a new profit source tested each month (plan task 4.3)

## How it works
1. **Candidates** wait in `config/candidates.yaml`, each with its reason and exact rule written BEFORE its test. One a month.
2. **Test:** `.venv/bin/python scripts/pipeline_test.py <id>` runs the strategy's code (`trading/strategies.py`, the same code
   that would trade) on history, holding units like the account and paying costs, and judges it by the criteria below.
   The result is appended here and to the agents' board. A failed candidate is never re-run with changed settings; a changed
   idea is a new candidate with its own written reason.
3. **Passed** → waits for the user's approval. Approved → a line in `config/sleeves.yaml` makes it a separate part of the paper
   account with 5% of the money (taken from the part kept for the agent's ideas, which is mostly idle in BOXX), its own
   10% loss stop, and its own profit line in the daily summary.
4. **Six months later** the portfolio manager (`trading/allocator.py`) closes it if it has not made money; its 5% goes back.
5. The monthly review (`scripts/monthly_review.py`) lists what was tested, what is live, and the next candidate.

## Criteria (fixed 2026-12-28, the same for every candidate)
Period: 2016-01-01 to the last full day, or from one year after the candidate's first price if it is younger (said in the result).
Costs: 0.05% a side (0.25% for crypto). Cash: 13-week T-bill. "The account" = engine 70% + the candidate 5% + cash 25%, compared
with engine 70% + cash 30% (what the money does today).

A candidate passes only if ALL hold:
1. **Beats cash clearly:** its own return is at least 2 points a year above T-bills.
2. **Helps the account:** the account's return is higher by at least 0.1 point a year, and its max drawdown is no more than
   0.5 point worse.
3. **Still works:** since 2022 its own return is above T-bills.
4. **Not one lucky year:** without its best calendar year, its own return is still above T-bills.

Known limits, the same for all: the history was seen before (no untouched test period exists for US index data), and the live
trade happens at the first cycle of the next session, while the backtest trades at the next close.

## Results
| Month | Id | Candidate | Period | Own return / yr | T-bills / yr | Account return | Account max drawdown | Result |
|---|---|---|---|---|---|---|---|---|
| 2026-12 | D1 | הגנה בשוק יורד (קרן הפוכה ל-S&P 500) | 2016-01-04 → | -4.5% | 2.3% | 12.03% vs 12.35% | -32.5% vs -32.6% | **נכשל**: beats cash by 2 pts, helps the account, works since 2022, not one lucky year |
