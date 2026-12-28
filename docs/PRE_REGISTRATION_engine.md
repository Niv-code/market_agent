# Market engine: rules, changes and every variant tried

The live rule is in `src/market_agent/trading/engine.py` (fixed 2026-12-26). This file is written BEFORE each test is run.
A change goes live only if it passes the criteria written here, and only after the user approves it. Every variant tried is
listed, including the ones that fail. No subset or setting is picked after looking at results.

## Variant log

| # | Date | Variant | Result |
|---|---|---|---|
| E0 | 2026-12-26 | The live rule: 43 ETFs + BTC/ETH (crypto <= 15% of the account), top 6, monthly | live |
| E1 | 2026-12-28 | E0 + 11 funds (below) | **FAIL** on all 4 criteria: 13.2% vs 16.3%/yr, max drawdown -49.2% vs -43.7% |
| E2 | 2026-12-28 | E0 + mid-month crypto trim: above 20% of the account, sell back to 15% | **FAIL**: drawdown unchanged (-44.9%), the trim almost never fired |

## E1 (2026-12-28): 11 more markets (plan task 4.4)

**Added funds** (all active, tradable and fractional on Alpaca, checked 2026-12-28):
INDA India, EIS Israel, KSA Saudi Arabia, SOXX semiconductors, ITA defense, XBI biotech, ICLN clean energy, CIBR cyber
security, CPER copper, UNG natural gas, URA uranium.

**Test.** `engine.backtest` (the live code), same rule, costs 0.05%/side (crypto 0.25%), cash = 13-week T-bill. A fund enters
only once it has 252 trading days of history (KSA and CIBR from late 2016).
Compared with E0 on the live setup (with crypto, capped), from 2016-01-01 to 2026-12-24.

**E1 passes only if ALL hold:**
1. Return since 2016 is at least **0.5 percentage points a year** higher than E0.
2. Max drawdown since 2016 is no more than **3 points** worse than E0.
3. Since 2022 the return is not more than 0.5 points a year below E0 (the gain must not come only from old years).
4. Without crypto (ETFs only), the return since 2016 is not below E0 without crypto (the gain is not luck with crypto timing).

**If it fails:** none of the 11 is added. Choosing the "good" ones after seeing results would be tuning, so that is not allowed;
a new variant needs a written reason first and is counted here.

**Known bias, written down in advance:** the list was chosen in 2026, when it is known that semiconductors, defense and uranium
did very well. To partly offset this, it also holds themes that did badly (clean energy, biotech, natural gas). Even so the
result overstates what can be expected. The ETF list itself has survivorship bias (all of them still exist).

**If it passes:** the 11 funds enter the engine at the next monthly rebalance after the user approves, as a dated change in
`engine.py`, logged here.

**E1 result (run 2026-12-28, after the text above was written).** FAIL on all four criteria. Nothing is added.

| since 2016 | E0 | E1 |
|---|---|---|
| with crypto | 16.3%/yr, max drawdown -43.7% | 13.2%/yr, -49.2% |
| with crypto, since 2022 | 9.0%/yr | 5.2%/yr |
| ETFs only | 9.7%/yr, -24.4% | 6.2%/yr, -33.4% |

Why: high-volatility theme funds (clean energy, biotech, natural gas, uranium, semiconductors) reach the top of the ranking after
a jump and fall faster than a monthly check can exit. Share of months held: SOXX 51%, URA 26%, XBI 20%, ICLN 18%, ITA 17%.
The idea behind the test was also wrong: E0 already had an empty slot (money in cash) in only 3% of months since 2016.

## Backtest change (2026-12-28, before E2): hold units, like the account

Until now `engine.backtest` kept the weights fixed every day, as if the portfolio were rebalanced daily. The account holds units
and trades only monthly, so weights drift. The backtest now does the same. This is a measurement fix, not a rule change.
E0 with it: ETFs only 9.1%/yr since 2016 (was 9.7%), with crypto 16.2%/yr, max drawdown -44.9% (was 16.3%, -43.7%).
E1 was measured with the old backtest; it failed by 3 points a year, far more than this 0.1-0.6 point change.

## E2 (2026-12-28): trim crypto between monthly trades

**Reason, written before the test:** the 15% crypto cap is only checked when buying. Between monthly trades bitcoin can rise
far past it and then fall. The largest fall of E0 since 2016 (-44.9%) began at the crypto peak of January 2018.

**Rule.** Every trading day, if BTC + ETH are worth more than 20% of the account, sell both (in proportion) back to 15%. The
money waits in cash until the monthly trade. Numbers fixed in advance (the 15% is the existing cap; 20% is a quarter above it);
no other thresholds are tried.

**Test.** `engine.backtest(..., trim=(0.20, 0.15))` against E0, from 2016-01-01 to 2026-12-24, crypto cost 0.25%/side.

**E2 passes only if ALL hold:**
1. Max drawdown since 2016 improves by at least **3 points**.
2. Return since 2016 is no more than **1 point a year** lower.
3. Since 2022 the return is no more than **0.5 points a year** lower.

**E2 result (run 2026-12-28, after the text above was written).** FAIL on criterion 1. Return 16.3% vs 16.2%/yr, max drawdown
-44.9% in both, since 2022 equal. The reason written before the test was wrong: crypto almost never passed 20% of the account.
Bitcoin was the only crypto fund until late 2018, held at 1/6 of the engine (about 12% of the account). The fall from January
2018 to March 2020 is bitcoin's 2018 crash at that weight plus the March 2020 crash, not drift past the cap. The engine-level
drawdown also overstates the account's: the engine is 70% of the account, the rest is in BOXX and stock ideas.
