import pandas as pd
from market_agent import notify as n

def _pos(**kw):
    base = dict(ticker="AAA", entry_px=100.0, stop_px=95.0, target_px=110.0)
    return pd.DataFrame([{**base, **kw}])

def test_actions():
    q = lambda p: {"AAA": dict(last=p, prev_close=100.0, chg_pct=0.0)}
    assert n.position_rows(_pos(), q(103.0), {"AAA": 3})[0]["action"] == "HOLD"
    assert n.position_rows(_pos(), q(94.9), {"AAA": 3})[0]["note"] == "stop level hit"
    assert n.position_rows(_pos(), q(110.5), {"AAA": 3})[0]["note"] == "target reached"
    assert n.position_rows(_pos(), q(103.0), {"AAA": 9})[0]["action"] == "HOLD"
    r = n.position_rows(_pos(), q(103.0), {"AAA": 10})[0]
    assert r["action"] == "SELL" and "day 10" in r["note"]
    assert n.position_rows(_pos(), {}, {})[0]["note"] == "no live quote"        # never crash without a quote

def test_trail_advice_at_2_atr_is_a_message_only():
    q = lambda p: {"AAA": dict(last=p, prev_close=100.0, chg_pct=1.0)}
    assert n.position_rows(_pos(), q(104.9), {"AAA": 3})[0]["action"] == "HOLD"        # entry 100, ATR 2.5 -> trigger at 105
    r = n.position_rows(_pos(), q(105.0), {"AAA": 3})[0]
    assert r["action"] == "TRAIL" and "101.25" in r["note"]                              # entry + 0.5 ATR
    assert n.position_rows(_pos(), q(110.5), {"AAA": 3})[0]["note"] == "target reached"  # target still wins
    m = n.format_message("hourly", "10:30 ET", {}, pd.DataFrame(columns=["ticker"]), [r], [])
    assert "SELL: nothing" in m and "consider moving your stop up to 101.25" in m
    e = pd.DataFrame(columns=["ticker"])
    assert n.signature(e, [r], []) != n.signature(e, [], [])                              # an hourly message is sent when it appears

def test_hold_lines_show_levels_and_your_real_sell_order():
    q = {"AAA": dict(last=101.0, prev_close=100.0, chg_pct=1.0)}
    r = n.position_rows(_pos(), q, {"AAA": 3})[0]                       # entry 100, stop 95, target 110 -> ATR 2.5
    r["order"] = n.order_text([dict(symbol="AAA", side="sell", type="trailing_stop", trail_price="4.65", stop_price="116.2")], "AAA")
    m = n.format_message("hourly", "10:30 ET", {}, pd.DataFrame(columns=["ticker"]), [r], [])
    assert "stop 95.00 · target 110.00 · +2 ATR at 105.00 → stop 101.25" in m
    assert "your order: trailing stop $4.65 (stop now 116.20)" in m
    assert n.order_text([], "AAA").startswith("⚠ no sell order")                                   # unprotected position is called out
    assert n.order_text([dict(symbol="AAA", side="sell", type="stop", stop_price="95")], "AAA") == "stop 95.00"
    assert n.order_text([dict(symbol="BBB", side="sell", type="stop", stop_price="95")], "AAA").startswith("⚠")   # other stock's order does not count

def test_message_is_short_and_decisive():
    buys = pd.DataFrame([dict(ticker="NEWCO", shares=120, ref_close=50.0, atr=1.5)])
    pos = n.position_rows(pd.concat([_pos(), _pos(ticker="BBB", entry_px=20.0, stop_px=19.0, target_px=22.0)]),
                          {"AAA": dict(last=94.0, prev_close=97.0, chg_pct=-3.1), "BBB": dict(last=20.5, prev_close=20.0, chg_pct=2.5)}, {"AAA": 4, "BBB": 4})
    m = n.format_message("post_close", "11/13", dict(spy=0.4, vix=17.5, regime="risk-on"), buys, pos, [])
    assert "BUY:" in m and "NEWCO" in m and "SELL:" in m and "AAA" in m and "HOLD:" in m and "BBB" in m
    assert len(m) < 900, len(m)
    none = n.format_message("hourly", "10:30 ET", dict(spy=-0.1), buys.iloc[0:0], [], [])
    assert "SELL: nothing" in none and "no open positions" in none

def test_hourly_signature_only_changes():
    e = pd.DataFrame(columns=["ticker"])
    s1 = n.signature(e, [], []); assert s1 == n.signature(e, [], [])
    assert s1 != n.signature(e, [], ["AAA: [legal] lawsuit"])


def test_signature_ignores_small_percentage_wiggles_but_not_new_alerts():
    e = pd.DataFrame(columns=["ticker"])
    s = lambda *al: n.signature(e, [], list(al))
    assert s("Market: SPY -2.3% today") == s("Market: SPY -2.8% today")          # same band -> no duplicate message
    assert s("TTWO -3.1% today") == s("TTWO -3.4% today")
    assert s("Market: SPY -2.3% today") != s("Market: SPY -4.6% today")          # a clearly bigger move IS news
    assert s("TTWO -3.1% today") != s("TTWO +3.1% today")                        # direction matters
    assert s("TTWO -3.1% today") != s("AES -3.1% today")                         # another stock is a new alert
    assert s("TTWO: [legal] lawsuit filed") != s()                               # news alerts still trigger

def test_day_count_starts_at_your_real_buy_and_skips_holidays():
    import exchange_calendars as xc
    from datetime import date
    f = lambda t, side, q, s="AAA": dict(symbol=s, side=side, qty=str(q), transaction_time=t)
    fills = [f("2026-11-02T15:00:00Z", "buy", 10), f("2026-11-05T15:00:00Z", "sell", 10),          # an old, closed position
             f("2026-11-18T14:31:26Z", "buy", 33), f("2026-11-18T14:33:39Z", "buy", 7), f("2026-11-24T15:00:00Z", "sell", 5),
             f("2026-11-20T15:00:00Z", "buy", 1, "BBB"), f("2026-11-23T15:00:00Z", "sell", 1, "BBB")]
    assert n.position_open_dates(list(reversed(fills))) == {"AAA": date(2026, 11, 18)}             # partial sale keeps the date
    cal = xc.get_calendar("XNYS")
    assert n.hold_days(cal, date(2026, 11, 18), date(2026, 11, 18)) == (0, date(2026, 12, 3))
    assert n.hold_days(cal, date(2026, 11, 18), date(2026, 12, 1)) == (8, date(2026, 12, 3))       # Thanksgiving not counted
    assert n.hold_days(cal, date(2026, 11, 18), date(2026, 12, 3))[0] == 10

def test_time_exit_message():
    q = {"AAA": dict(last=103.0, prev_close=102.0, chg_pct=1.0)}
    from datetime import date
    e = pd.DataFrame(columns=["ticker"])
    hold = n.position_rows(_pos(), q, {"AAA": 8}, {"AAA": date(2026, 12, 3)})
    assert "day 8 of 10 · time exit Thu 12/03" in n.format_message("hourly", "10:30 ET", {}, e, hold, [])
    due = n.position_rows(_pos(), q, {"AAA": 10}, {"AAA": date(2026, 12, 3)}); due[0]["order"] = "trailing stop $21"
    m = n.format_message("hourly", "10:30 ET", {}, e, due, [])
    assert "SELL:" in m and "sell by today's close" in m and "first cancel your open order: trailing stop $21" in m
    assert n.signature(e, due, []) != n.signature(e, hold, [])                                     # so it is actually sent
    assert "overdue: day 12" in n.position_rows(_pos(), q, {"AAA": 12})[0]["note"]
    assert n.position_rows(_pos(), {"AAA": dict(last=94.0, chg_pct=-1.0)}, {"AAA": 10})[0]["note"] == "stop level hit"

def test_context_lines():
    import numpy as np
    idx = pd.date_range("2026-01-01", periods=2)
    mk = lambda v: pd.DataFrame({"AAA": [v, v]}, index=idx)
    F = {"close_vs_sma50": mk(0.05), "close_vs_sma200": mk(0.10), "rsi14": mk(75.0), "dist_resist20": mk(-0.02),
         "dist_support20": mk(0.06), "atr14_pct": mk(0.021), "rvol_10d": mk(0.40), "rvol_63d": mk(0.25)}
    c = n.context_lines(F, ["AAA", "MISSING"])
    assert "uptrend" in c["AAA"] and "overbought" in c["AAA"] and "2.0% below 20d high" in c["AAA"] and "volatility rising" in c["AAA"]
    assert c["MISSING"] is None                                                   # never crash on missing data
    m = n.format_message("post_close", "11/13", {}, pd.DataFrame(columns=["ticker"]), n.position_rows(_pos(), {"AAA": dict(last=101.0, prev_close=100.0, chg_pct=1.0)}, {"AAA": 2}), [], ctx=c)
    assert "↳ uptrend" in m and "not a forecast" in m


def test_broker_position_rows_stop_target_from_entry_and_skips_known_or_bad_atr():
    pos = [dict(symbol="AAA", qty="10", avg_entry_price="100"), dict(symbol="BBB", qty="5", avg_entry_price="50"),
           dict(symbol="CCC", qty="5", avg_entry_price="20"), dict(symbol="DDD", qty="0", avg_entry_price="30")]
    rows = n.broker_position_rows(pos, {"AAA": 2.0, "BBB": 1.0, "CCC": float("nan"), "DDD": 1.0}, known={"BBB"})
    assert list(rows.ticker) == ["AAA"]                                  # BBB already tracked, CCC no ATR, DDD empty
    r = rows.iloc[0]; assert (r.entry_px, r.stop_px, r.target_px) == (100.0, 96.0, 108.0)
    acts = {x["ticker"]: x["action"] for x in n.position_rows(rows, {"AAA": dict(last=95.0, chg_pct=-1.0)}, {})}
    assert acts["AAA"] == "SELL"                                         # below the 2 ATR stop -> alert


def test_atr_abs_works_for_an_etf_style_ticker_without_sector_data():
    import numpy as np
    idx = pd.bdate_range("2026-01-01", periods=60); c = pd.Series(100.0 + np.arange(60) * 0.0, idx)
    P = {"H": pd.DataFrame({"SPY": c + 1.0}), "L": pd.DataFrame({"SPY": c - 1.0}), "C": pd.DataFrame({"SPY": c}), "Craw": pd.DataFrame({"SPY": c})}
    for k in P: P[k].index = idx
    assert abs(n.atr_abs(P, "SPY") - 2.0) < 1e-6                         # high-low range 2 every day -> ATR 2.0
