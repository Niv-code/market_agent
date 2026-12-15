import numpy as np, pandas as pd
from market_agent.agent import advisor as adv, forward as fw
from market_agent.backtest import Params

NOW = pd.Timestamp("2026-11-16 15:00")
def row(**kw):
    b = dict(doc_id="d1", ticker="AAA", event="earnings", direction="positive", magnitude=4, confidence=0.9, reason="beat and raise",
             title="AAA beats", source="sec_8-K", reliability=1.0, published_at=NOW - pd.Timedelta(hours=1),
             pro_ran=1, pro_agrees=1, pro_conflict=0)
    return {**b, **kw}
GOOD = dict(price=50.0, dvol=100e6, rsi=55.0, ret5=0.02, ret1=0.01, c50=0.03, c200=0.10, atr_pct=0.02)

def test_confirmed_positive_scores_and_decays():
    s = adv.score_catalysts(pd.DataFrame([row()]), NOW).iloc[0]
    assert s.score > adv.MIN_SCORE and s.n_conf == 1
    old = adv.score_catalysts(pd.DataFrame([row(published_at=NOW - pd.Timedelta(hours=48))]), NOW).iloc[0]
    assert old.score < s.score / 3                                    # two half-lives later

def test_pro_disagreement_never_counts_as_confirmed():
    s = adv.score_catalysts(pd.DataFrame([row(pro_agrees=0, pro_conflict=1)]), NOW).iloc[0]
    assert s.score == 0 and s.n_conf == 0
    s2 = adv.score_catalysts(pd.DataFrame([row(pro_agrees=0, pro_conflict=0)]), NOW).iloc[0]       # Pro said NONE
    assert s2.score == 0 and s2.unconfirmed > 0

def test_macro_and_other_events_carry_no_weight():
    assert adv.score_catalysts(pd.DataFrame([row(event="macro")]), NOW).iloc[0].score == 0

def test_filters():
    p = Params(); assert adv.filter_reason(GOOD, p) is None
    assert adv.filter_reason({**GOOD, "price": 5}, p) and adv.filter_reason({**GOOD, "dvol": 1e6}, p)
    assert adv.filter_reason({**GOOD, "c50": -.1, "c200": -.1}, p) == "downtrend"
    assert adv.filter_reason({**GOOD, "rsi": 80}, p) == "overbought"
    assert "5 days" in adv.filter_reason({**GOOD, "ret5": 0.2}, p)

def test_buy_sell_watch_routing():
    sc = adv.score_catalysts(pd.DataFrame([row(), row(doc_id="d2", ticker="BBB", direction="negative"),
                                           row(doc_id="d3", ticker="CCC", pro_agrees=0)]), NOW)
    ctx = {t: GOOD for t in "ABC"} | {"AAA": GOOD, "BBB": GOOD, "CCC": GOOD}
    ideas = adv.build_ideas(sc, ctx, held={"BBB"}, recent_buys=set(), equity=100_000, regime_on=True)
    assert [b["ticker"] for b in ideas["buy"]] == ["AAA"] and [s["ticker"] for s in ideas["sell"]] == ["BBB"]
    assert [w["ticker"] for w in ideas["watch"]] == ["CCC"]
    b = ideas["buy"][0]; assert b["stop"] < b["price"] < b["target"] and 1 <= b["shares"] <= 0.10 * 100_000 / 50

def test_no_buy_when_market_below_200dma_or_recently_sent():
    sc = adv.score_catalysts(pd.DataFrame([row()]), NOW); ctx = {"AAA": GOOD}
    assert not adv.build_ideas(sc, ctx, set(), set(), 1e5, regime_on=False)["buy"]
    assert not adv.build_ideas(sc, ctx, set(), {"AAA"}, 1e5, regime_on=True)["buy"]

def test_held_stock_is_never_a_buy_and_message_is_short():
    sc = adv.score_catalysts(pd.DataFrame([row()]), NOW)
    ideas = adv.build_ideas(sc, {"AAA": GOOD}, {"AAA"}, set(), 1e5, True)
    assert not ideas["buy"] and ideas["update"]
    msg = adv.format_message("hourly", "10:30 ET", {"spy": .3, "vix": 15, "regime": "risk-on"}, ideas)
    assert len(msg.splitlines()) <= 8 and "Not advice" in msg

def test_position_size_respects_risk_and_cap():
    p = Params(); assert adv.size_position(50, 1.0, 100_000, p) == 200            # risk: 1000/(2*1)=500 -> cap 10%: 200
    assert adv.size_position(50, 0, 100_000, p) == 0

# ---------------------------------------------------------------- forward test
def prices(n=40):
    idx = pd.bdate_range("2026-11-02", periods=n)
    spy = pd.Series(100.0, idx); a = pd.Series(100.0 * 1.01 ** np.arange(n), idx)       # AAA +1%/day, SPY flat
    return pd.DataFrame({"SPY": spy, "AAA": a, "BBB": 100.0, "CCC": 100.0}, index=idx)

def test_entry_session_uses_next_close_when_sent_after_4pm():
    s = prices().index
    assert fw.entry_session(pd.Timestamp("2026-11-04 15:00"), s) == pd.Timestamp("2026-11-04")        # 10:00 ET -> today's close
    assert fw.entry_session(pd.Timestamp("2026-11-04 22:00"), s) == pd.Timestamp("2026-11-05")        # 17:00 ET -> next close

def test_mature_returns_net_of_spy_and_cost_and_immature_skipped():
    C = prices(); ideas = pd.DataFrame([dict(signal_id="a", ticker="AAA", sent_at=pd.Timestamp("2026-11-04 15:00")),
                                        dict(signal_id="b", ticker="AAA", sent_at=pd.Timestamp("2026-12-24 15:00"))])
    m = fw.mature_returns(ideas, C); assert len(m) == 1
    assert abs(m.net.iloc[0] - (1.01 ** 10 - 1 - fw.COST)) < 1e-9

def test_evaluate_refuses_to_declare_pass_on_a_small_sample():
    C = prices(); ideas = pd.DataFrame([dict(signal_id="a", ticker="AAA", sent_at=pd.Timestamp("2026-11-04 15:00"))])
    out = fw.evaluate(ideas, C, ["AAA", "BBB", "CCC"], now=pd.Timestamp("2026-11-20"))
    assert not out["enough_data"] and "NOT ENOUGH DATA" in out["verdict"]

def test_one_story_reported_many_times_counts_once():
    one = adv.score_catalysts(pd.DataFrame([row()]), NOW).iloc[0].score
    many = adv.score_catalysts(pd.DataFrame([row(doc_id=f"d{i}") for i in range(6)]), NOW).iloc[0].score
    assert abs(many - one) < 1e-9                                      # six articles on the same event = one event
    two = adv.score_catalysts(pd.DataFrame([row(), row(doc_id="d2", event="guidance")]), NOW).iloc[0].score
    assert one < two < 2 * one                                         # a second distinct event adds only half

def test_skip_when_price_already_disagrees_or_jumped():
    p = Params()
    assert "disagrees" in adv.filter_reason({**GOOD, "ret1": -0.06}, p)
    assert "jumped" in adv.filter_reason({**GOOD, "ret1": 0.08}, p)

def test_old_earnings_news_is_rejected_but_fresh_or_unknown_is_not():
    sc = adv.score_catalysts(pd.DataFrame([row()]), NOW); ctx = {"AAA": GOOD}
    old = {"AAA": NOW - pd.Timedelta(days=8)}; fresh = {"AAA": NOW - pd.Timedelta(days=1)}
    b = adv.build_ideas(sc, ctx, set(), set(), 1e5, True, last_earn=old, now=NOW)
    assert not b["buy"] and "old news" in b["blocked"][0]["why"]
    assert adv.build_ideas(sc, ctx, set(), set(), 1e5, True, last_earn=fresh, now=NOW)["buy"]
    assert adv.build_ideas(sc, ctx, set(), set(), 1e5, True, last_earn={}, now=NOW)["buy"]       # unknown date: cannot disprove
    sc2 = adv.score_catalysts(pd.DataFrame([row(event="analyst")]), NOW)                          # analyst news is not an earnings story
    assert adv.build_ideas(sc2, ctx, set(), set(), 1e5, True, last_earn=old, now=NOW)["buy"]

def test_ablation_control_uses_only_stocks_passing_the_same_filters():
    idx = pd.bdate_range("2026-11-02", periods=30); st = ["AAA", "BAD", "OK1", "OK2"]
    C = pd.DataFrame({"SPY": 100.0, "AAA": 100.0, "BAD": 100.0 * 0.99 ** np.arange(30), "OK1": 100.0 * 1.01 ** np.arange(30), "OK2": 100.0 * 1.01 ** np.arange(30)}, index=idx)
    one = lambda v: pd.DataFrame({t: v for t in st}, index=idx)
    F = dict(price_raw=one(50.0), dollar_vol20=one(1e8), rsi14=one(50.0), ret_5d=one(0.0), ret_1d=one(0.0),
             close_vs_sma50=one(0.05), close_vs_sma200=one(0.05))
    F["close_vs_sma50"]["BAD"] = -0.1; F["close_vs_sma200"]["BAD"] = -0.1             # BAD is in a downtrend: must never be drawn
    w = pd.DataFrame([dict(entry=idx[5], exit=idx[15])])
    m = fw.filtered_control_means(w, F, C, st, n=200)
    assert m.min() > -0.01                                                               # AAA flat gives -COST; BAD (-10% over the window) would show here

def test_closest_candidates_are_listed_with_reasons_only_when_no_buy():
    weak = adv.score_catalysts(pd.DataFrame([row(magnitude=3, confidence=0.6, source="yahoo_ticker", reliability=0.8)]), NOW)
    ctx = {"AAA": GOOD}
    ideas = adv.build_ideas(weak, ctx, set(), set(), 1e5, True)
    assert not ideas["buy"] and ideas["near"] and "below" in ideas["near"][0]["why"]
    down = adv.build_ideas(adv.score_catalysts(pd.DataFrame([row()]), NOW), {"AAA": {**GOOD, "c50": -.1, "c200": -.1}}, set(), set(), 1e5, True)
    assert down["near"][0]["why"] == "downtrend"
    assert "Closest candidates" in adv.format_message("post_close", "Mon", {}, down)
    assert "Closest candidates" not in adv.format_message("hourly", "10:30", {}, down)


def test_live_price_gap_is_shown_but_changes_nothing_else():
    b = dict(ticker="TXT", price=81.63, shares=122, stop=76.65, target=91.60, score=0.63, event="m&a", reason="Divestiture refocuses Textron.", title="8-K")
    ideas = dict(buy=[b], watch=[], sell=[], update=[], blocked=[], near=[])
    adv.add_live_price(ideas["buy"], {"TXT": dict(last=84.525)})
    m = adv.format_message("hourly", "07:56 ET", {}, ideas)
    assert "now $84.53" in m and "+3.5%" in m and "$81.63 close" in m
    assert (b["price"], b["stop"], b["target"], b["shares"]) == (81.63, 76.65, 91.60, 122)      # levels untouched
    q = dict(b); ideas2 = dict(buy=[q], watch=[], sell=[], update=[], blocked=[], near=[])
    adv.add_live_price(ideas2["buy"], {"TXT": dict(last=81.70)})                                  # +0.1%: below the display threshold
    assert "now $" not in adv.format_message("hourly", "10:30 ET", {}, ideas2)
    adv.add_live_price([dict(ticker="ZZZ", price=10.0)], {})                                       # no quote: no crash


def test_company_that_was_acquired_is_never_a_buy():
    """TECH (Bio-Techne) 2026-12-02: its own 8-K said the buyer completed the takeover (Item 5.01). Must not be a BUY."""
    scores = adv.score_catalysts(pd.DataFrame([row(ticker="TECH", event="m&a", title="Merck KGaA completes acquisition of Bio-Techne"),
                                               row(doc_id="d2", ticker="BUYR", event="m&a", title="BUYR completes acquisition")]), NOW)
    ctx = {"TECH": GOOD, "BUYR": GOOD}
    gone = {"TECH": pd.Timestamp("2026-12-02 16:25")}
    out = adv.build_ideas(scores, ctx, set(), set(), 100_000, True, gone=gone, now=NOW)
    assert [b["ticker"] for b in out["buy"]] == ["BUYR"]                          # the buyer stays eligible
    assert any(b["ticker"] == "TECH" and "acquired" in b["why"] for b in out["blocked"])
    assert adv.taken_over_reason("TECH", None) is None and adv.taken_over_reason("ZZZ", gone) is None


def test_known_error_idea_is_left_out_of_the_forward_result_but_counted_openly():
    ideas = pd.DataFrame([dict(signal_id="a", ticker="TECH", sent_at=pd.Timestamp("2026-12-02 16:41")),
                          dict(signal_id="b", ticker="AAA", sent_at=pd.Timestamp("2026-12-02 16:41"))])
    assert list(fw.drop_errors(ideas).ticker) == ["AAA"]
    out = fw.evaluate(ideas, pd.DataFrame({"SPY": [1.0]}, index=pd.DatetimeIndex(["2026-12-01"])), ["AAA"])
    assert out["excluded_errors"] == 1 and out["n_ideas"] == 1


def test_missing_price_history_never_passes_a_filter():
    """A new index member has only days of data: no 200-day average, no ATR. That must block, not slip through."""
    p = Params()
    for k in ("c200", "c50", "atr_pct", "dvol", "rsi", "ret5"):
        assert adv.filter_reason({**GOOD, k: float("nan")}, p) == "not enough price history", k
    assert adv.filter_reason({k: v for k, v in GOOD.items() if k != "c200"}, p) == "not enough price history"


def test_stock_that_left_the_index_is_never_a_buy_but_members_list_missing_changes_nothing():
    scores = adv.score_catalysts(pd.DataFrame([row(ticker="OLD"), row(doc_id="d2", ticker="AAA")]), NOW)
    ctx = {"OLD": GOOD, "AAA": GOOD}
    out = adv.build_ideas(scores, ctx, set(), set(), 100_000, True, members={"AAA"}, now=NOW)
    assert [b["ticker"] for b in out["buy"]] == ["AAA"]
    assert any(b["ticker"] == "OLD" and "S&P 500" in b["why"] for b in out["blocked"])
    assert len(adv.build_ideas(scores, ctx, set(), set(), 100_000, True, members=None, now=NOW)["buy"]) == 2
