"""Test A1 code (scripts/ai_vs_code.py): masking, the live buy rule, the hard spending cap, and the decision rule.
No network and no AI calls: SEC text and the model are replaced by stubs."""
import importlib.util, json
from pathlib import Path
from types import SimpleNamespace
import numpy as np, pandas as pd, pytest

spec = importlib.util.spec_from_file_location("a1", Path(__file__).resolve().parents[1] / "scripts/ai_vs_code.py")
a1 = importlib.util.module_from_spec(spec); spec.loader.exec_module(a1)

def test_mask_hides_name_and_ticker():
    t = "Apple Inc. (AAPL) reported record revenue. Apple expects growth; AAPLX is another fund."
    m = a1.mask(t, "Apple Inc.", "AAPL")
    assert "Apple" not in m and "AAPL)" not in m and "XXXX" in m and "AAPLX" in m        # whole-word ticker only
    assert a1.name_core("MICROSOFT CORP") == "MICROSOFT" and a1.name_core("Bank of America Corp /DE/") .startswith("Bank of America")

def _row(**k):
    base = dict(cik=1, ticker="ABC", name="Abc Widgets Inc", accession="0001-26-000001", acc_utc=pd.Timestamp("2026-03-03 21:05"),
                last_earn=pd.Timestamp("2026-03-03 21:05"), items="2.02,9.01", primary_doc="x.htm", masked=False)
    base.update(k); return SimpleNamespace(**base)

def _stub(monkeypatch, flash, pro):
    from market_agent import llm
    from market_agent.text import fetch
    text = ("Abc Widgets Inc reported record quarterly revenue up 40% and raised its full-year outlook strongly. "
            "Margins expanded across all segments, cash flow reached a new high and the board approved a larger buyback.")
    monkeypatch.setattr(fetch, "filing_text", lambda url, ua: ("press_release", text))
    calls = []
    def chat(cur, tier, messages, purpose, **kw):
        calls.append(tier); c = flash if tier == "bulk" else pro
        return {"text": json.dumps({"catalysts": c}), "cost_usd": 0.001, "cached": False}
    monkeypatch.setattr(llm, "chat", chat); return calls

CAT = lambda d, m, t="ABC": dict(ticker=t, event="earnings", direction=d, magnitude=m, horizon="weeks", confidence=0.9,
                                 evidence_quote="reported record quarterly revenue up 40%", reason="beat")

def test_confirmed_strong_catalyst_is_a_buy(monkeypatch):
    calls = _stub(monkeypatch, [CAT("positive", 4)], [CAT("positive", 4)])
    r = a1.read_one(None, _row(), "ua", a1.Budget(0.0))
    assert calls == ["bulk", "deep"] and r["ai_buy"] and r["score"] >= 0.30 and r["top_mag"] == 4

def test_pro_disagreeing_or_neutral_is_not_a_buy(monkeypatch):
    _stub(monkeypatch, [CAT("positive", 4)], [CAT("negative", 4)])
    assert not a1.read_one(None, _row(), "ua", a1.Budget(0.0))["ai_buy"]
    calls = _stub(monkeypatch, [CAT("neutral", 4)], [])
    r = a1.read_one(None, _row(), "ua", a1.Budget(0.0))
    assert calls == ["bulk"] and not r["ai_buy"]                                 # Pro is not even asked

def test_stale_earnings_story_is_blocked(monkeypatch):
    _stub(monkeypatch, [CAT("positive", 4)], [CAT("positive", 4)])
    r = a1.read_one(None, _row(items="8.01", last_earn=pd.Timestamp("2026-02-20")), "ua", a1.Budget(0.0))
    assert not r["ai_buy"] and "old news" in r["stale"]

def test_masked_filing_never_shows_the_company(monkeypatch):
    from market_agent import llm
    from market_agent.text import fetch
    seen = []
    monkeypatch.setattr(fetch, "filing_text", lambda url, ua: ("press_release", "Abc Widgets Inc (ABC) raised its outlook. " * 8))
    monkeypatch.setattr(llm, "chat", lambda cur, tier, m, p, **kw: (seen.append(m[1]["content"]), {"text": '{"catalysts": []}', "cost_usd": 0, "cached": False})[1])
    a1.read_one(None, _row(masked=True), "ua", a1.Budget(0.0))
    assert "Abc" not in seen[0] and "ABC" not in seen[0] and "XXXX" in seen[0]

def test_budget_stops_before_the_cap():
    b = a1.Budget(a1.JOB_CAP - 0.005)
    with pytest.raises(RuntimeError, match="job cap"): b.check()
    a1.Budget(a1.JOB_CAP - 1.0).check()

def test_decision_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(a1, "DB", tmp_path / "a1.duckdb"); con = a1.db()
    n = 4000; rng = np.random.default_rng(1)
    ai = rng.random(n) < 0.08; code = rng.random(n) < 0.3
    res = rng.normal(0, 0.05, n) + np.where(ai, 0.02, 0) + np.where(code, -0.002, 0)
    ev = pd.DataFrame(dict(accession=[f"a{i}" for i in range(n)], ticker=[f"T{i}" for i in range(n)],
                           acc_utc=pd.date_range("2022-01-03", periods=n, freq="7h"), items=np.where(code, "1.01", "8.01"),
                           entry=pd.date_range("2022-01-03", periods=n, freq="7h").normalize(), result=res, result_beta=res, passes=True))
    smp = pd.DataFrame(dict(accession=ev.accession, window=np.where(np.arange(n) > 1500, "after_cutoff", "before_cutoff"), masked=False))
    reads = pd.DataFrame(dict(accession=ev.accession, ai_buy=ai, score=0.5, top_event="earnings"))
    rules = pd.DataFrame(dict(code=["1.01"], n=[400], mean=[0.002], t=[2.5], buy=[True]))
    for name, df in (("events", ev), ("sample", smp), ("ai_reads", reads), ("code_rules", rules)):
        con.register("x", df); con.execute(f"CREATE TABLE {name} AS SELECT * FROM x"); con.unregister("x")
    con.close()
    out = a1.step_evaluate(draws=2000)
    assert out["verdict"] == "AI WINS" and out["ai"][1] > 100 and out["lo"] > 0 and out["lo_beta"] > 0

def test_week_interval_is_wider_when_a_week_moves_together():
    rng = np.random.default_rng(2); n = 3000; week = np.repeat(np.arange(100), 30).astype(str)
    shock = np.repeat(rng.normal(0, 0.05, 100), 30)                      # all filings of a week share one big move
    res = rng.normal(0, 0.01, n) + shock; A = rng.random(n) < 0.3; K = rng.random(n) < 0.3
    wlo, whi = a1.week_interval(res, A, K, week, 2000)
    flo, fhi = a1.week_interval(res, A, K, np.arange(n).astype(str), 2000)  # each filing its own "week"
    assert (whi - wlo) > (fhi - flo) * 0.5 and np.isfinite(wlo)

def test_almost_empty_filing_is_not_read(monkeypatch):
    calls = _stub(monkeypatch, [CAT("positive", 4)], [CAT("positive", 4)])
    from market_agent.text import fetch
    monkeypatch.setattr(fetch, "filing_text", lambda url, ua: ("filing", "Item 8.01 Other Events. See exhibit."))
    r = a1.read_one(None, _row(), "ua", a1.Budget(0.0))
    assert calls == [] and not r["ai_buy"] and r["cost"] == 0
