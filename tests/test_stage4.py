"""Stage 4: the agents' board, pipeline strategies (no look-ahead), the fixed criteria, the allocator, critic and review."""
import multiprocessing as mp, numpy as np, pandas as pd, pytest
from market_agent import agents
from market_agent.trading import pipeline, strategies

def _prices(n=900, seed=3):
    idx = pd.bdate_range("2019-01-01", periods=n); r = np.random.default_rng(seed)
    return pd.DataFrame({t: 100 * np.exp(np.cumsum(r.normal(.0003, .012, n))) for t in ("SPY", "SH", "IVV", "VOO", "DBMF")}, index=idx)

@pytest.mark.parametrize("sid", sorted(strategies.REGISTRY))
def test_strategy_uses_no_future_prices(sid):
    """The decision for day k must be the same whether or not the prices after day k exist."""
    s = strategies.REGISTRY[sid]; c = _prices(); full = strategies.decisions(s, c)
    for k in (300, 457, 611, 899):
        assert np.allclose(strategies.decisions(s, c.iloc[:k]).iloc[-1].to_numpy(), full.iloc[k - 1].to_numpy()), (sid, k)

def test_universes_never_overlap_the_engine_or_each_other():
    from market_agent.trading import engine, book
    seen = set(engine.universe()) | {book.CASH}
    for s in strategies.REGISTRY.values():
        assert not (set(s.universe) & seen), s.id; seen |= set(s.universe)

def test_turn_of_month_holds_the_first_three_sessions():
    c = _prices(); s = strategies.REGISTRY["T1"]; r = pipeline.sleeve_backtest(s, c, pd.Series(0.0, index=c.index), cost=0)
    days = r.index[(r != 0).to_numpy()]                                          # NYSE sessions only (holidays dropped)
    pos = pd.Series(1, index=r.index).groupby(r.index.to_period("M")).cumsum()
    assert set(pos[days]) <= {1, 2, 3} and len(days) > 0

def test_criteria():
    idx = pd.bdate_range("2016-01-01", periods=2600); cash = pd.Series(0.0001, index=idx)
    eng = pd.Series(np.random.default_rng(1).normal(.0005, .01, 2600), index=idx)
    good = pd.Series(np.random.default_rng(2).normal(.0006, .004, 2600), index=idx)
    assert pipeline.judge(good, eng, cash)["passed"]
    assert not pipeline.judge(cash * 1.0, eng, cash)["passed"]                  # just cash: does not beat T-bills by 2 points

def _writer(path, who, n):
    from market_agent import agents as a
    a.DB = path
    for i in range(n): a.write(who, "test", {"i": i}, key=f"{who}{i}")

def test_two_agents_write_at_the_same_time(tmp_path):
    """Plan 4.0 done-when: two processes write to the board in parallel with no failure and no lost row."""
    path = tmp_path / "board.sqlite"
    ps = [mp.get_context("spawn").Process(target=_writer, args=(path, w, 300)) for w in ("a", "b")]
    for p in ps: p.start()
    for p in ps: p.join(60)
    assert all(p.exitcode == 0 for p in ps)
    agents.DB = path
    assert len(agents.read("a", "test")) == 300 and len(agents.read("b", "test")) == 300

def test_every_candidate_has_code_and_a_written_rule():
    import yaml; from pathlib import Path
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "config/candidates.yaml").read_text())
    for c in cfg["candidates"]:
        assert c["id"] in strategies.REGISTRY and len(c["rule"]) > 30 and len(c["reason"]) > 30 and c["month"], c["id"]

# ---------------------------------------------------------------- portfolio manager (4.2)
from datetime import datetime, timezone
from market_agent.trading import allocator, book, executor as ex

NOW = datetime(2027, 7, 6, 14, tzinfo=timezone.utc)

def test_allocator_waits_six_months():
    st = {"start": "2027-03-01T14:00:00Z", "shares": {}}
    d = allocator.decide(st, {"engine": -500, "ideas": -300}, {}, NOW)
    assert d["close"] == [] and d["ask_user"] == []

def test_allocator_closes_losing_ideas_and_moves_money_to_a_winning_engine():
    st = {"start": "2027-01-04T14:00:00Z", "shares": {}}
    d = allocator.decide(st, {"engine": 4000, "ideas": -300}, {}, NOW)
    assert d["close"] == ["ideas"] and d["shares"]["ideas"] == 0 and d["shares"]["engine"] == pytest.approx(0.95)

def test_allocator_keeps_money_in_cash_when_the_engine_loses_too_and_asks_the_user():
    st = {"start": "2027-01-04T14:00:00Z", "shares": {}, "sleeve_start": {"M1": "2027-01-04T14:00:00Z"}}
    d = allocator.decide(st, {"engine": -100, "ideas": 50, "M1": -20}, {"M1": 0.05}, NOW)
    assert d["close"] == ["M1"] and "engine" not in d["shares"] and d["ask_user"]      # the engine is never closed by itself

def test_allocator_keeps_a_profitable_part():
    st = {"start": "2027-01-04T14:00:00Z", "shares": {}}
    assert allocator.decide(st, {"engine": 10, "ideas": 1}, {}, NOW)["close"] == []

# ---------------------------------------------------------------- pipeline sleeves in the account (4.3)
from tests.test_trading import FakeBroker, closes6, con   # noqa: F401  (con is a fixture)

def _sleeves(tmp_path, monkeypatch, text):
    f = tmp_path / "sleeves.yaml"; f.write_text(text); monkeypatch.setattr(book, "SLEEVES_FILE", f)

def test_shares_take_pipeline_money_from_the_ideas_part():
    s = book.shares({}, {"M1": 0.05, "T1": 0.05})
    assert s == {"engine": 0.70, "ideas": pytest.approx(0.20), "M1": 0.05, "T1": 0.05} and sum(s.values()) <= 1.0

def test_pipeline_sleeve_cap_and_no_stop_alerts():
    pipe = {"IVV": "M1"}
    snap = book.snapshot(dict(equity="100000", cash="100000"), [], set(), set(), pipe)
    sh = book.shares({}, {"M1": 0.05})
    assert book.check_buy(snap, "M1", "IVV", 5000, sh) is None and "M1 above 5%" in book.check_buy(snap, "M1", "IVV", 6000, sh)
    assert not book.alerts_apply("IVV", pipe) and book.sleeve_of("IVV", set(), pipe) == "M1"

def _prices_m1():
    c = closes6().copy(); n = len(c)
    c["SPY"] = 100 * np.exp(np.linspace(0, .4, n)); c.iloc[-5:, c.columns.get_loc("SPY")] *= 0.95   # a 5% drop in an uptrend
    c["IVV"] = c["SPY"] * 5; c["SH"] = 50.0; c["VOO"] = c["SPY"] * 4.6; c["DBMF"] = 25.0
    return c

def test_approved_sleeve_buys_its_5_percent_and_closing_sells_it(con, tmp_path, monkeypatch):
    _sleeves(tmp_path, monkeypatch, "sleeves:\n  - {id: M1, share: 0.05}\n")
    b = FakeBroker(); c = _prices_m1()
    cy = ex.Cycle(con, b, dry_run=False, closes=c); cy.state["engine_month"] = f"{cy.now:%Y-%m}"
    cy.run(market_open=True)
    assert b.held.get("IVV", 0) == pytest.approx(5000, rel=0.01)                 # 5% of $100k, after the 5-day drop
    st = ex.load_state(); st["sleeve_status"] = {"M1": "closing"}; ex.save_state(st)
    cy = ex.Cycle(con, b, dry_run=False, closes=c); cy.state["sleeve_done"] = {}
    out = cy.run(market_open=True)
    assert b.held.get("IVV", 0) < 1 and ex.load_state()["sleeve_status"]["M1"] == "closed"
    assert any("נסגר" in p for p in out["problems"])

def test_no_sleeves_file_means_no_change(con, tmp_path, monkeypatch):
    monkeypatch.setattr(book, "SLEEVES_FILE", tmp_path / "missing.yaml")
    b = FakeBroker(); ex.Cycle(con, b, dry_run=False, closes=closes6()).run(market_open=True)
    assert "IVV" not in b.held and abs(sum(v for k, v in b.held.items() if k != "BOXX") - 70000) < 5

# ---------------------------------------------------------------- critic (4.6) and monthly review (4.7)
from market_agent.agent import critic_eval

def test_critic_decision_needs_enough_ideas_and_a_clear_gap():
    idx = pd.bdate_range("2027-01-04", periods=120); C = pd.DataFrame({"SPY": 100.0}, index=idx)
    ideas, verdicts = [], []
    for i in range(45):
        t = f"T{i}"; bad = i % 4 == 0                                 # 12 rejected; they fall 3%, the passed rise 1%
        C[t] = 50.0
        C.loc[idx[i + 2]:, t] = 50 * (0.97 if bad else 1.01) * (1 + np.random.default_rng(i).normal(0, .002))
        sid = f"{idx[i].date()}:{t}:agent_catalyst"
        ideas.append(dict(signal_id=sid, ticker=t, sent_at=idx[i] + pd.Timedelta(hours=13)))
        verdicts.append(dict(key=sid, verdict="reject" if bad else "pass"))
    out = critic_eval.evaluate(pd.DataFrame(ideas), C, verdicts)
    assert out["matured"] == 45 and out["rejected"] == 12 and out["gap"] < -0.03 and "propose" in out["decision"]
    few = critic_eval.evaluate(pd.DataFrame(ideas[:20]), C, verdicts)
    assert few["decision"] == "not enough ideas yet"

class _Hist:
    def __init__(self, days, eq): self.h = dict(timestamp=[int(pd.Timestamp(d).timestamp()) for d in days], equity=eq)
    def portfolio_history(self, start, end=None): return self.h

def _review():
    import importlib.util, pathlib
    spec = importlib.util.spec_from_file_location("mr", pathlib.Path(__file__).resolve().parents[1] / "scripts/monthly_review.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

def test_review_separates_a_stuck_position_from_trading():
    mr = _review()
    b = _Hist(["2026-11-30", "2026-12-01", "2026-12-04", "2026-12-31"], [100000, 100100, 93700, 93900])
    a = mr.account_month(b, "2026-12", dead_value=6000)
    assert a["change"] == -6100 and a["dead_drop"] == 6000 and str(a["dead_day"]) == "2026-12-04" and a["trading"] == -100
    a = mr.account_month(b, "2026-12", dead_value=0)                  # nothing stuck: the whole fall is a trading loss
    assert a["trading"] == -6100 and a["dead_drop"] == 0

def test_review_month_profit_per_part_from_the_daily_snapshots():
    mr = _review()
    agents.write("account", "sleeves", {"pnl": {"engine": 100, "ideas": 0}}, key="2026-12-31")
    agents.write("account", "sleeves", {"pnl": {"engine": 250, "ideas": -40}}, key="2027-01-15")
    agents.write("account", "sleeves", {"pnl": {"engine": 400, "ideas": -10}}, key="2027-01-29")
    assert mr.sleeve_month("2027-01") == {"engine": 300, "ideas": -10}
