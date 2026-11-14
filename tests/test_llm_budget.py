import duckdb, pytest
from market_agent import llm

class FakeResp:
    status_code = 200; text = "x"
    def __init__(self, usage): self._u = usage
    def raise_for_status(self): pass
    def json(self): return {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": self._u}

def _setup(monkeypatch, usage):
    con = duckdb.connect(":memory:")
    monkeypatch.setattr(llm.env, "get", lambda k: "test-key")
    calls = []
    def fake_post(url, json=None, headers=None, timeout=None):
        calls.append(json); return FakeResp(usage)
    monkeypatch.setattr(llm.requests, "post", fake_post)
    return con, calls

MSG = [{"role": "user", "content": "x" * 300}]

def test_cost_math():
    # flash peak: 1M miss in = $0.30, 1M out = $1.20
    assert abs(llm.cost_usd("deepseek-flash", 0, 1_000_000, 1_000_000) - 1.50) < 1e-9
    assert abs(llm.cost_usd("deepseek-v4-pro", 1_000_000, 0, 0) - 0.044) < 1e-9

def test_logs_cost_and_caches(monkeypatch):
    con, calls = _setup(monkeypatch, {"prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200, "completion_tokens": 300})
    a = llm.chat(con, "bulk", MSG, "t"); b = llm.chat(con, "bulk", MSG, "t")
    assert len(calls) == 1 and b["cached"] and b["cost_usd"] == 0 and a["cost_usd"] > 0     # 2nd call served from cache
    assert abs(llm.spent_today(con) - a["cost_usd"]) < 1e-12

def test_hard_cap_blocks_before_sending(monkeypatch):
    con, calls = _setup(monkeypatch, {"prompt_cache_hit_tokens": 0, "prompt_cache_miss_tokens": 100, "completion_tokens": 100})
    llm.ensure_tables(con)
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    con.execute("INSERT INTO llm_usage VALUES (?,?,?,?,0,0,0,?,FALSE)", [now, now.date(), "deepseek-flash", "prev", 0.9999])
    alerts = []
    with pytest.raises(llm.BudgetExceeded):
        llm.chat(con, "deep", MSG, "t", max_tokens=2000, notify=alerts.append)
    assert calls == [] and alerts and "budget" in alerts[0].lower()                          # never reached the API
