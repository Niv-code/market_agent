# Pre-registration: ways to beat (or improve on) simply holding the index

Written 2026-12-28, before any of the results below were computed. Changes go into dated amendments at the bottom.
Context: test A1 showed that buying stocks after SEC filings, with or without AI, lost to SPY; the market engine earned
less than SPY since 2008 and 2016 but fell less. The question now is whether anything beats "hold SPY", or makes a mix
that is worth its cost. Costs: 0.05% a side for funds, 0.25% for crypto; cash earns the 13-week T-bill.

## M. Index + engine mix (is the engine worth holding next to the index?)
Accounts, rebalanced back to their weights at the first session of each month (units drift in between, costs paid):
- M0: 100% SPY (the bar)
- M1: 70% SPY + 30% engine
- M2: 50% SPY + 50% engine
- M3: 30% SPY + 70% engine
- (reference only) today's account: 70% engine + 30% cash
The engine is the live rule (`trading/engine.py`, units backtest). Two versions: ETFs only from 2008-01-01, and the live
universe with BTC/ETH from 2016-01-01 (crypto stays at most 15% of the whole account).
A mix is **worth it** only if, in BOTH versions: its yearly return is at most 1.0 point below M0, its maximum drawdown is at
least 10 points smaller than M0's, and since 2022 its yearly return is at most 1.5 points below M0.
Decision: the passing mix with the highest return is proposed. **If none passes, the proposal is option A: hold the index
(the engine is not worth keeping next to it).**

## F. Factor funds (do the well-known stock "styles" beat the index?)
iShares factor ETFs (MTUM momentum, QUAL quality, VLUE value, USMV minimum volatility), total returns, from 2014-07-01
(one year after their 2013 launch), monthly trades at the first session of the month:
- F1: 50% MTUM + 50% QUAL, rebalanced monthly
- F2: rotation: hold the one fund of {SPY, MTUM, QUAL, VLUE, USMV} with the highest return over months -12..-1
  (the last month skipped), decided at the month's last close
A fund rule **beats the index** only if: yearly return at least 1.0 point above SPY, maximum drawdown no more than
3 points worse than SPY's, and since 2022 a yearly return at least SPY's.
Reported only: the long Kenneth French history of the top momentum and top profitability portfolios (no costs, not
tradable as such).

## Variant log
| Id | Date | What | Result |
|---|---|---|---|
| M1-M3 | 2026-12-28 | Index + engine mixes | **none worth it** |
| F1 | 2026-12-28 | 50% MTUM + 50% QUAL | **does not beat** (+0.3 pt, needs +1.0) |
| F2 | 2026-12-28 | Factor rotation | **does not beat** (-0.5 pt) |
| 13F | 2026-12-28 | Manager "best ideas" | **not built**: the live fund that does it (GURU) lagged SPY (below) |
| R | 2026-12-28 | Rebound after removal from the S&P 500 | **FAIL** (-2.46% a trade vs SPY) |
| D | 2026-12-28 | Hold SPY only around scheduled Fed decisions | **FAIL** (gone after publication) |
| T1 | 2026-12-28 | SPY with a daily 200-day exit | **FAIL** |
| T2 | 2026-12-28 | SPY with a monthly 200-day exit | **FAIL** |

## Amendments

### 2026-12-28: round 2, three more ideas, no leverage (written before any of their numbers was computed)
Variant count in this file after this round: 9 (M1-M3, F1, F2, R, D, T1, T2). Anything that passes goes to the demo account
for months before any real money; a pass here is not proof.

**R. Rebound after removal from the S&P 500.** Index funds must sell a removed stock at one close, whatever the price.
- Events: the Wikipedia article "Historical components of the S&P 500" (snapshot of 2026-12-28 kept in
  `data/research/sp500_changes.html`), rows whose reason names market capitalization (the forced-sale case; removals for
  acquisitions are left out because the stock stops trading), effective dates 2016-01-04 to 2026-11-20 (Alpaca history
  starts 2016; the last needs 20 sessions after it).
- Entry at the close of the last session before the effective date (the close where index funds sell); exit at the close
  20 sessions later. Alpaca SIP daily prices, adjusted, fetched per event window (a reused ticker cannot leak in).
  Cost 0.10% a side (smaller stocks, wider spreads). A stock that stops trading before the exit is closed at its last close.
- Result per trade: stock return minus SPY return over the same days, minus 0.20%.
- **Pass:** mean at least +1.0% per trade, the 90% interval from resampling effective dates (trades on one date move
  together) above 0, and a positive mean in both 2016-2020 and 2021-2026.
- Reported only: the 60-session hold; the result against mid-cap stocks (IJH) instead of SPY.
- If it passes, it becomes a pipeline sleeve (5% of the account, split across open trades).

**D. Hold SPY only around scheduled Fed decisions** (Lucca and Moench found stocks rose before them).
- Dates: scheduled FOMC statement days from federalreserve.gov, 2008-2026 (unscheduled meetings left out).
- Buy SPY at the close of the session before the statement day, sell at the close of the statement day; cash otherwise.
  Cost 0.05% a side. Result per event: SPY return minus that day's T-bill interest minus 0.10%.
- Main period 2015-07-01 onwards (after the finding was published in the Journal of Finance, so new data for it).
- **Pass:** mean at least +0.15% per event, t of at least 2.0, and a positive mean in both 2015-07..2020 and 2021-2026.
- Reported only: 2008-2015-06; the exit at 14:00 ET (the paper's window, before the statement) from Alpaca minute bars.
- If it passes, the ideas' cash (30% of the account, now in BOXX) moves into SPY for those ~8 days a year.

**T. SPY with a 200-day exit** (Faber, published 2007, so 2008+ is new data for it).
- T1: at each close, hold SPY next if its close is above its 200-session average, else cash (T-bill). Trades at that close.
- T2: the same check only at each month's last close.
- Cost 0.05% a side. Periods: 1994-01-01 (SPY from 1993, after a 200-day warm-up) and 2008-01-01, to 2026-12-24; since 2022.
- **Worth it** (the bar of test M): in both periods a yearly return at most 1.0 point below SPY and a maximum drawdown at
  least 10 points smaller, and since 2022 a yearly return at most 1.5 points below SPY.
  **Beats the index:** in addition, a yearly return above SPY's in both periods.

## Results (2026-12-28)
**M (scripts/beat_index.py mix):**

| Account | ETFs only, 2008+ | max DD | since 2022 | with crypto, 2016+ | max DD | since 2022 |
|---|---|---|---|---|---|---|
| M0 100% SPY | 10.9% | -51.9% | 10.8% | 14.3% | -33.7% | 10.8% |
| M1 70/30 | 9.9% | -42.8% | 11.0% | 15.2% | -30.5% | 10.3% |
| M2 50/50 | 9.1% | -36.8% | 11.0% | 15.7% | -30.1% | 9.8% |
| M3 30/70 | 8.1% | -31.0% | 10.9% | 16.0% | -35.3% | 9.2% |
| today (70% engine, 30% cash) | 5.2% | -18.6% | 8.9% | 12.4% | -32.6% | 7.3% |

No mix passes both versions: with ETFs only the drawdown falls but so does the return (M1 is 9 points less deep, short of
10; M2/M3 lose 1.8-2.8 points a year); with crypto the return rises but the drawdown is only 3 points smaller.
**Decision by the rule: none worth it -> option A, hold the index.**

**F (scripts/beat_index.py factors), 2014-07+:** SPY 13.1%/yr (max DD -33.7%, since 2022 10.8%); F1 13.4% (-34.1%, 9.9%);
F2 12.6% (-34.6%, 14.1%). Neither beats the index by the rule. Alone: MTUM 13.7%, QUAL 12.8%, VLUE 11.6%, USMV 10.5%.
The Kenneth French long history (reported only) was not run.

**13F:** not built. Global X Guru (GURU), a listed fund that holds the top 13F conviction ideas of hedge funds, returned
11.8%/yr from 2012-06 to 2026-12 vs SPY 14.8% and equal-weight S&P 500 (RSP) 13.0%, with a deeper drawdown (-38.5% vs
-33.7%): 14 years of real, out-of-sample evidence against the idea. Building it would cost days for a likely fail.

## Results, round 2 (2026-12-28)
**Bug found on the way:** `engine._nyse_days` used the calendar library's default, which starts 2006-12-28, so rows before
2007 were silently dropped. Fixed (the calendar now starts as early as the data). Test T was rerun after the fix; the
earlier tests started in 2008 or later and are not affected; live trading is not affected (it uses recent data only).

**T (scripts/beat_index.py trend):**

| | 1994+ | max DD | 2008+ | max DD | since 2022 | trades a year |
|---|---|---|---|---|---|---|
| SPY | 10.7% | -55.2% | 10.9% | -51.9% | 10.8% | |
| T1 daily | 8.6% | -24.1% | 9.2% | -20.9% | 7.3% | 6.6 |
| T2 monthly | 10.5% | -24.3% | 9.5% | -24.3% | 4.2% | 1.3 |

Both FAIL: the drawdown halves, but since 2008 the return is 1.4-1.7 points a year lower and since 2022 3.5-6.6 points
lower (exits in 2022-2023 and re-entries after the rebound). T2 passed the 1994+ part only.

**D (scripts/beat_index.py fed):** 151 scheduled statement days (8 a year; 7 in 2020). Main period 2015-07..2026: n=91, mean
-0.04% an event after costs, t=-0.38 (2015-07..2020 +0.01%, 2021-2026 -0.09%). **FAIL.** Reported only: 2008..2015-06
+0.40% (t=2.15), so the effect was real until it was published and is gone since; the 14:00 ET exit (2016+, n=87) +0.06%, t=0.56.

**R (scripts/beat_index.py removal):** 97 market-cap removals 2016-01..2026-11, 95 traded (CTVA: too close to today for the
60-session report, FBHS: renamed, no price), none stopped trading. 20 sessions vs SPY after costs: mean **-2.46%** (median
-2.74%, 42% winners), 90% by dates -4.86% .. +0.02%; 2016-2020 -3.04%, 2021-2026 -2.18%. **FAIL**: removed stocks kept
falling, the opposite of the rebound. Reported only: 60 sessions -0.85% vs SPY, -0.10% vs IJH. A short sale of removed
stocks was NOT tested: it is an idea born from this sample and could only be tested on other years (pre-2016,
delisted-inclusive prices), never adopted from these numbers.
