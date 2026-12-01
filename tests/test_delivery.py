"""Delivery bugs found 2026-12-01: dry runs / failed sends remembered as sent, no retry after wake, token in error text."""
from datetime import datetime
from zoneinfo import ZoneInfo
import duckdb, exchange_calendars as xc, requests
from market_agent import catchup as cu, notify as n

ET = ZoneInfo("America/New_York"); CAL = xc.get_calendar("XNYS")
at = lambda s: datetime.fromisoformat(s).replace(tzinfo=ET)

def _state_db():
    c = duckdb.connect(); c.execute("CREATE TABLE notify_state (key VARCHAR PRIMARY KEY, value VARCHAR, updated_at TIMESTAMP)")
    return c, lambda: c.execute("SELECT count(*) FROM notify_state").fetchone()[0]

def test_only_a_delivered_message_is_remembered():
    c, rows = _state_db(); calls = []
    assert n.send_and_remember(c, "m", "k", "s", dry=True, sender=lambda m: calls.append(m) or True) == "dry" and not calls and rows() == 0
    assert n.send_and_remember(c, "m", "k", "s", sender=lambda m: False) == "failed" and rows() == 0      # next check retries
    assert n.send_and_remember(c, "m", "k", "s", sender=lambda m: True) == "sent" and rows() == 1

class _R:
    def __init__(self, code): self.status_code, self.ok = code, code == 200

def _fake(monkeypatch, outcomes):
    seen = []
    def post(*a, **k):
        seen.append(1); o = outcomes[min(len(seen), len(outcomes)) - 1]
        if isinstance(o, Exception): raise o
        return _R(o)
    monkeypatch.setattr(n.requests, "post", post); monkeypatch.setattr(n, "TG_RETRY_WAITS", (0, 0, 0))
    monkeypatch.setattr(n.env, "get", lambda k, *a: "123456:SECRETTOKEN" if "TOKEN" in k else "42")
    return seen

def test_retries_until_the_network_is_back(monkeypatch, capsys):
    err = requests.exceptions.ConnectionError("url /bot123456:SECRETTOKEN/sendMessage name resolution")
    seen = _fake(monkeypatch, [err, err, 200])
    assert n.tg_send("hi") is True and len(seen) == 3
    assert "SECRETTOKEN" not in capsys.readouterr().out

def test_gives_up_without_raising_or_leaking(monkeypatch, capsys):
    seen = _fake(monkeypatch, [requests.exceptions.ConnectionError("/bot123456:SECRETTOKEN/")])
    assert n.tg_send("hi") is False and len(seen) == 4
    assert "SECRETTOKEN" not in capsys.readouterr().out

def test_no_retry_when_it_may_have_arrived_or_cannot_work(monkeypatch):
    seen = _fake(monkeypatch, [requests.exceptions.ReadTimeout("x")]); assert n.tg_send("hi") is False and len(seen) == 1
    seen = _fake(monkeypatch, [401]); assert n.tg_send("hi") is False and len(seen) == 1
    seen = _fake(monkeypatch, [502, 200]); assert n.tg_send("hi") is True and len(seen) == 2

def test_missed_runs_from_the_real_week():
    done = {"done": {"pre_open": "2026-11-27", "post_close": "2026-11-27"}}
    assert cu.missed_runs(CAL, at("2026-11-30 08:45"), done) == []                        # still inside the grace period
    assert cu.missed_runs(CAL, at("2026-11-30 09:14"), done) == [("pre_open", "2026-11-30")]
    done = {"done": {"pre_open": "2026-11-30", "post_close": "2026-11-27"}}              # lid closed at 15:51 Monday
    assert cu.missed_runs(CAL, at("2026-12-01 06:06"), done) == [("post_close", "2026-11-30")]
    assert cu.missed_runs(CAL, at("2026-11-30 16:50"), done) == []                        # not overdue yet

def test_missed_runs_skip_holidays_and_report_only_once(tmp_path):
    st = {"done": {"pre_open": "2026-11-25", "post_close": "2026-11-25"}}
    assert cu.missed_runs(CAL, at("2026-11-26 12:00"), st) == []                          # Thanksgiving: nothing to miss
    f = tmp_path / "s.json"; cu.mark_done(f, "pre_open", "2026-12-01"); cu.mark_done(f, "post_close", "2026-11-27")
    miss = cu.missed_runs(CAL, at("2026-12-01 06:06"), cu.load(f)); assert miss == [("post_close", "2026-11-30")]
    cu.mark_reported(f, miss); assert cu.missed_runs(CAL, at("2026-12-01 07:00"), cu.load(f)) == []

def test_note_and_expected_price_date():
    t = cu.note([("post_close", "2026-11-30")], market_open=False)
    assert "close summary (Mon 11/30)" in t and "market closed" in t
    assert str(cu.expected_last_session(CAL, at("2026-12-01 08:30")).date()) == "2026-11-30"   # the bug: pre-open ran on 11/27
    assert str(cu.expected_last_session(CAL, at("2026-11-30 15:00")).date()) == "2026-11-27"
    assert str(cu.expected_last_session(CAL, at("2026-11-30 17:30")).date()) == "2026-11-30"
    assert str(cu.expected_last_session(CAL, at("2026-11-28 12:00")).date()) == "2026-11-27"   # Saturday
