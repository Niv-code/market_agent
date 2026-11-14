import pandas as pd
from market_agent.agent import advisor as adv, orders
from market_agent.text import fetch
from tests.test_advisor import row, GOOD, NOW

def test_exhibit_and_cover_page_handling():
    assert fetch.pick_exhibit(["a8k.htm", "d123dex991.htm", "logo.jpg"]) == "d123dex991.htm"
    assert fetch.pick_exhibit(["a8k.htm", "R1.htm"]) is None
    assert fetch.strip_cover("UNITED STATES SEC ... cover page ... Item 2.02 Results of Operations. Revenue rose").startswith("Item 2.02")

def test_earnings_blackout_blocks_buys_before_the_next_report():
    sc = adv.score_catalysts(pd.DataFrame([row(event="product")]), NOW); ctx = {"AAA": GOOD}
    soon = {"AAA": NOW + pd.Timedelta(days=4)}; far = {"AAA": NOW + pd.Timedelta(days=60)}
    b = adv.build_ideas(sc, ctx, set(), set(), 1e5, True, next_earn=soon, now=NOW)
    assert not b["buy"] and "earnings expected" in b["blocked"][0]["why"]
    assert adv.build_ideas(sc, ctx, set(), set(), 1e5, True, next_earn=far, now=NOW)["buy"]

def test_params_hash_is_stable_and_detects_a_change():
    h = adv.params_hash(); assert h == adv.params_hash()
    old = adv.MIN_SCORE; adv.MIN_SCORE = 0.31
    try: assert adv.params_hash() != h
    finally: adv.MIN_SCORE = old

class FakeBroker:
    def __init__(self, held=(), pend=()): self.held, self.pend, self.sent, self.closed = held, pend, [], []
    def positions(self): return [{"symbol": s} for s in self.held]
    def orders(self, status="open"): return [{"symbol": s} for s in self.pend]
    def bracket_buy(self, sym, qty, stop, target, dry_run=True): self.sent.append((sym, qty, stop, target, dry_run)); return {"id": "x1"}
    def close_position(self, sym, dry_run=True): self.closed.append((sym, dry_run))

def test_orders_skip_held_and_ordered_and_pass_stop_target():
    b = FakeBroker(held=["AAA"], pend=["BBB"]); buys = [dict(ticker=t, shares=10, stop=9.0, target=12.0) for t in ("AAA", "BBB", "CCC")]
    res = orders.place(buys, b, dry_run=False)
    assert [r["result"] for r in res][:2] == ["skipped: already held/ordered"] * 2 and b.sent == [("CCC", 10, 9.0, 12.0, False)]

def test_exit_due_after_ten_sessions_and_closes_only_held():
    idx = pd.bdate_range("2026-11-02", periods=40)
    ideas = pd.DataFrame([dict(ticker="AAA", sent_at=pd.Timestamp("2026-11-04 15:00")), dict(ticker="BBB", sent_at=pd.Timestamp("2026-11-16 15:00"))])
    due = orders.exits_due(ideas, idx, pd.Timestamp("2026-11-18"))             # AAA entered 11-04 -> 10th session after = 11-18
    assert due == ["AAA"]
    b = FakeBroker(held=["AAA"]); orders.close_due(["AAA", "ZZZ"], b, dry_run=False); assert b.closed == [("AAA", False)]
