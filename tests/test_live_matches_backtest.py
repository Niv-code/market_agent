"""The live pipeline (generate + track) must reproduce the backtester's signals and trade outcomes."""
import numpy as np, pandas as pd
from dataclasses import replace
from market_agent.db import connect
from market_agent import features as ft, events as evs, live
from market_agent.backtest import Params

def test_live_matches_backtest():
    con = connect(); P = ft.load_prices(con)
    sector = ft.load_sector_map(con); stocks = [c for c in P["C"].columns if c in sector]
    raw = live.load_raw(con, stocks)
    Efull = evs.pit_flag(evs.reactions(con, P))                       # what the backtest used
    tr = pd.read_csv("data/backtests/trades_pead.csv", parse_dates=["entry_date", "exit_date"])
    n_sig = n_trade = 0
    for asof in ["2023-02-09", "2024-05-02", "2024-10-31", "2022-08-04", "2019-10-24", "2021-02-04", "2023-10-26", "2020-07-30"]:
        last, rx = live.generate(con, P, asof, 1e9, 99, set())        # unlimited equity/slots: isolate the rule
        live_set = set(rx[rx.status != "skipped"].ticker) | set(rx[rx.skip_reason == "illiquid or price < $10"].ticker)
        bt_set = set(Efull[(Efull.e0 == last) & Efull.signal].ticker)
        assert live_set == bt_set, (asof, live_set ^ bt_set)          # identical signal set (before liquidity)
        n_sig += len(bt_set)
        sig = rx[rx.status == "pending"].assign(status="pending")
        upd = live.track(sig.assign(shares=sig.shares.fillna(1)), raw)
        nxt = tr[tr.entry_date == P["C"].index[P["C"].index.get_loc(last) + 1]]
        for u in upd[upd.status == "closed"].itertuples():
            b = nxt[nxt.ticker == next(t for t in sig.ticker if sig[sig.signal_id == u.signal_id].ticker.iloc[0] == t)]
            if b.empty: continue                                       # backtest skipped it (position cap)
            b = b.iloc[0]; n_trade += 1
            # prices differ by later dividends (raw vs adjusted), so compare OUTCOMES, not price levels
            assert u.exit_reason == b.reason and pd.Timestamp(u.exit_date) == b.exit_date, (asof, b.ticker, u.exit_reason, b.reason)
            # R can differ ~0.1-0.2 when a stock goes ex-dividend inside the hold: the adjusted-price backtest
            # credits the dividend, the raw-price ledger sees the price drop without the cash (known, small)
            assert abs(u.r_mult - b.r) < 0.25, (asof, b.ticker, u.r_mult, b.r)
    assert n_sig > 20 and n_trade >= 5, (n_sig, n_trade)   # cap-limited backtest enters few of them
    print(f"matched {n_sig} signals and {n_trade} trade outcomes")
