"""Research view: the best positive-catalyst stocks of the last N days and why each passes or fails the agent's checks.
NOT part of the forward test (nothing is logged or sent). Use it when you want ideas on a quiet day.
    .venv/bin/python scripts/candidates.py [--days 5] [--extract] [--top 12]"""
import argparse
import pandas as pd
from market_agent.db import connect
from market_agent import features as ft, llm, notify as n
from market_agent.agent import advisor as adv
from market_agent.backtest import Params

ap = argparse.ArgumentParser(); ap.add_argument("--days", type=int, default=5); ap.add_argument("--top", type=int, default=12)
ap.add_argument("--extract", action="store_true", help="first read any not-yet-processed items from the window (costs a few cents)")
a = ap.parse_args(); hours = 24 * a.days
con = connect(); now = pd.Timestamp.now(tz="UTC").tz_localize(None)
if a.extract:
    print("reading new items...", adv.extract_new(con, hours, 400, notify=n.tg_send), f"| spend today ${llm.spent_today(con):.3f}")
sc = adv.score_catalysts(adv.load_catalysts(con, hours), now)
sc = sc[(sc.score > 0.12) & (sc.n_conf > 0)].sort_values("score", ascending=False).head(a.top + 15)
P = ft.load_prices(con); sector = ft.load_sector_map(con)
ctx = adv.ticker_context(ft.compute(P, [t for t in sc.ticker if t in sector], sector), list(sc.ticker))
spy = P["C"]["SPY"]; regime = spy.iloc[-1] > spy.rolling(200).mean().iloc[-1]
last, nxt, held, p = adv.last_earnings(con), adv.expected_next_earnings(con), adv.holdings(con), Params()
rows = []
for r in sc.itertuples():
    c = ctx.get(r.ticker, {}); why = (adv.filter_reason(c, p) if c else "no price data") or adv.stale_reason(r.top_event, r.ticker, last, now) \
        or adv.blackout_reason(r.ticker, nxt, now) or (None if regime else "market below 200-day average") or ("already held" if r.ticker in held else None)
    if why is None and not (r.score >= adv.MIN_SCORE and r.top_mag >= adv.MIN_MAG): why = f"score {r.score:.2f} below the {adv.MIN_SCORE} bar"
    rows.append(dict(ticker=r.ticker, score=round(r.score, 2), event=r.top_event, price=round(c.get("price", float("nan")), 2),
                     status="PASSES ALL CHECKS" if why is None else f"no: {why}", why_news=(r.reason or "")[:90]))
df = pd.DataFrame(rows).head(a.top)
print(f"Window: last {a.days} days | market regime: {'risk-on' if regime else 'risk-off'} | holdings: {sorted(held) or 'none'}\n")
print(df.to_string(index=False))
print("\nResearch list only. 'PASSES ALL CHECKS' names would be sent as BUY ideas by the agent; everything else was rejected for the reason shown.")
