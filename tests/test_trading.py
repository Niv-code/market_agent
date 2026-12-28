"""Automatic trading: limits, engine rule, executor order flow (fake broker), reports and Telegram commands. No network."""
import duckdb, numpy as np, pandas as pd, pytest
from datetime import datetime, timezone
from market_agent.trading import book, engine, executor as ex, report as rp, commands

ACC = dict(equity="100000", cash="100000", last_equity="100000")

def snap(cash=100000.0, positions=(), dead=(), ideas=()):
    eq = cash + sum(float(p["market_value"]) for p in positions)
    return book.snapshot(dict(equity=str(eq), cash=str(cash)), list(positions), set(dead), set(ideas))

def pos(s, mv, qty=1): return dict(symbol=s, market_value=str(mv), qty=str(qty), avg_entry_price=str(mv / qty))

# ---------------------------------------------------------------- limits (task 1.1)
def test_never_buys_with_borrowed_money():
    s = snap(cash=5000.0, positions=[pos("BOXX", 95000)])
    assert "no borrowing" in book.check_buy(s, "engine", "XLE", 6000)
    assert book.check_buy(s, "engine", "XLE", 5000) is None

def test_engine_ideas_crypto_and_single_idea_caps():
    s = snap(cash=40000.0, positions=[pos("XLE", 60000)])
    assert "70%" in book.check_buy(s, "engine", "XLV", 11000)
    s = snap(cash=100000.0, positions=[])
    assert "3%" in book.check_buy(s, "ideas", "AAPL", 3600)
    assert book.check_buy(s, "ideas", "AAPL", 3000) is None
    s = snap(cash=80000.0, positions=[pos("BTCUSD", 14000), pos("XLE", 6000)])
    assert "crypto" in book.check_buy(s, "engine", "ETH-USD", 2000)
    s = snap(cash=72000.0, positions=[pos(f"S{i}", 2800) for i in range(10)], ideas={f"S{i}" for i in range(10)})
    assert "30%" in book.check_buy(s, "ideas", "NEW", 3000)

def test_dead_positions_are_not_money():
    s = snap(cash=94000.0, positions=[pos("AES", 6000)], dead={"AES"})
    assert s["equity"] == 94000 and s["val"]["dead"] == 6000 and "AES" not in s["held"]

def test_crypto_spellings_are_one_asset():
    assert book.key("BTC/USD") == book.key("BTC-USD") == "BTCUSD" and book.to_order("BTCUSD") == "BTC/USD"
    assert book.sleeve_of("BTCUSD", set()) == "engine" and book.sleeve_of("BOXX", set()) == "cash"

def test_client_id_carries_owner():                                   # task 1.2
    cid = book.client_id("engine", "BTC/USD")
    assert cid.startswith("engine-") and "BTCUSD" in cid and len(cid) < 128

def test_engine_funds_get_no_stop_alerts():                           # task 1.3
    assert not book.alerts_apply("XLE") and not book.alerts_apply("BOXX") and not book.alerts_apply("BTCUSD")
    assert book.alerts_apply("AAPL")

# ---------------------------------------------------------------- engine rule (task 2.1, 2.2)
def _closes(trends: dict, n=300):
    idx = pd.bdate_range("2025-01-01", periods=n)
    return pd.DataFrame({t: 100 * np.exp(np.linspace(0, g, n)) for t, g in trends.items()}, index=idx)

def test_engine_holds_top6_uptrends_only():
    c = _closes({"A": .5, "B": .4, "C": .3, "D": .2, "E": .1, "F": .05, "G": .02, "DOWN": -.3})
    w = engine.target_weights(c)
    assert set(w[w > 0].index) == {"A", "B", "C", "D", "E", "F"} and abs(w.sum() - 1) < 1e-9

def test_empty_slots_stay_in_cash():
    w = engine.target_weights(_closes({"A": .5, "B": .3, "DOWN": -.3, "DOWN2": -.1}))
    assert abs(w.sum() - 2 / 6) < 1e-9

def test_crypto_capped_at_15pct_of_account():
    c = _closes({"BTC-USD": .9, "ETH-USD": .8, "A": .5, "B": .4, "C": .3, "D": .2})
    t = engine.targets_usd(c, 100000)
    assert abs(t["BTC/USD"] + t["ETH/USD"] - 15000) < 1 and abs(sum(t.values()) - 15000 - 4 * 70000 / 6) < 1

def test_plan_sells_leavers_and_ignores_small_drift():
    held = {"XLE": dict(sleeve="engine", value=11000), "GLD": dict(sleeve="engine", value=11000), "BOXX": dict(sleeve="cash", value=5000)}
    sells, buys = engine.plan({"XLE": 11500, "XLV": 11667}, held, band=2000)
    assert sells == [("GLD", 11000, True)] and buys == [("XLV", 11667, False)]

def test_backtest_uses_next_close_and_costs():
    c = _closes({"A": .5, "B": .4}, n=400); r = engine.backtest(c, pd.Series(0.0, index=c.index))
    assert len(r) == len(engine.sessions(c)) and r.iloc[:253].abs().sum() == 0 and r.sum() > 0

# ---------------------------------------------------------------- executor with a fake broker
class FakeBroker:
    def __init__(self, cash=100000.0, held=None, open_=True):
        self.cash, self.held, self.sent = cash, dict(held or {}), []
    def account(self): return dict(equity=str(self.cash + sum(self.held.values())), cash=str(self.cash))
    def positions(self): return [pos(s, v) for s, v in self.held.items() if v > 0.01]
    def asset(self, s): return dict(status="inactive" if s == "AES" else "active", tradable=s != "AES")
    def fills(self): return []
    def order(self, i): return dict(status="filled")
    def market_order(self, symbol, side, cid, notional=None, qty=None, dry_run=True):
        k = book.key(symbol); self.sent.append((side, k, round(notional, 2)))
        if side == "buy":
            assert notional <= self.cash + 0.01, f"borrowed money for {k}"
            self.cash -= notional; self.held[k] = self.held.get(k, 0) + notional
        else: self.cash += notional; self.held[k] -= notional
        return dict(id=None, status="filled")
    def close_position(self, s, dry_run=True):
        self.sent.append(("close", s, round(self.held.get(s, 0), 2))); self.cash += self.held.pop(s, 0); return {}
    def bracket_buy(self, s, qty, stop, target, dry_run=True, client_order_id=None):
        return self.market_order(s, "buy", client_order_id, notional=qty * 100.0)

@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "STATE", tmp_path / "state.json"); monkeypatch.setattr(ex, "PAUSED", tmp_path / "PAUSED")
    c = duckdb.connect()
    c.execute("CREATE TABLE agent_ideas (signal_id VARCHAR, sent_at TIMESTAMP, ticker VARCHAR, event VARCHAR, price DOUBLE, shares INTEGER, stop_px DOUBLE, target_px DOUBLE)")
    c.execute("CREATE TABLE prices_latest (ticker VARCHAR, trade_date DATE)")
    return c

def closes6():
    return _closes({"XLE": .5, "XLV": .4, "XLP": .3, "VNQ": .2, "XLU": .1, "USO": .6, "GLD": -.2})

def test_first_cycle_invests_70pct_and_parks_rest_in_boxx(con):
    b = FakeBroker(cash=94485.0, held={"AES": 6016.0})
    out = ex.Cycle(con, b, dry_run=False, closes=closes6()).run(market_open=True)
    eq = 94485.0
    assert abs(sum(v for k, v in b.held.items() if k not in ("BOXX", "AES")) - 0.7 * eq) < 5
    assert abs(b.held["BOXX"] - (b.cash + b.held["BOXX"] - 0.01 * eq)) < 5 and 0 <= b.cash <= 0.02 * eq
    assert not out["problems"] and b.held["AES"] == 6016.0

def test_second_cycle_same_month_does_nothing(con):
    b = FakeBroker(); ex.Cycle(con, b, dry_run=False, closes=closes6()).run(market_open=True); n = len(b.sent)
    ex.Cycle(con, b, dry_run=False, closes=closes6()).run(market_open=True)
    assert len(b.sent) == n

def test_idea_bought_by_selling_boxx_first_and_capped(con):
    b = FakeBroker(cash=1000.0, held={"BOXX": 99000.0})
    con.execute("INSERT INTO agent_ideas VALUES ('d:AAPL', ?, 'AAPL', 'earnings', 100.0, 500, 90.0, 120.0)",
                [datetime.now(timezone.utc).replace(tzinfo=None)])
    c = ex.Cycle(con, b, dry_run=False, closes=closes6()); c.state["engine_month"] = f"{c.now:%Y-%m}"
    c.run(market_open=True, quotes={"AAPL": {"last": 100.0}})
    first_boxx_sale = next(i for i, x in enumerate(b.sent) if x[0] == "sell" and x[1] == "BOXX")
    first_aapl = next(i for i, x in enumerate(b.sent) if x[1] == "AAPL")
    assert first_boxx_sale < first_aapl and b.held["AAPL"] == 3000.0          # 30 shares x $100 = 3% of $100k, not 500 shares

def test_pause_blocks_buys_but_not_cash_sweep(con):
    ex.PAUSED.touch(); b = FakeBroker()
    out = ex.Cycle(con, b, dry_run=False, closes=closes6()).run(market_open=True)
    assert set(b.held) == {"BOXX"} and all(x[1] == "BOXX" for x in b.sent)

def test_market_closed_sends_nothing(con):
    b = FakeBroker(); ex.Cycle(con, b, dry_run=False, closes=closes6()).run(market_open=False)
    assert b.sent == []

def test_sleeve_stops_after_10pct_loss():
    fills = [dict(transaction_time="2026-12-28T15:00:00Z", symbol="XLE", side="buy", qty="100", price="700")]
    pnl = book.sleeve_pnl(fills, [pos("XLE", 62000, 100)], "2026-12-28T00:00:00Z", set(), set())
    assert pnl["engine"] == -8000

# ---------------------------------------------------------------- reports and commands (tasks 1.8, 2.6)
def test_missing_dividends_counts_shares_held_before_ex_date():
    fills = [dict(transaction_time="2026-12-28T15:00:00Z", symbol="XLE", side="buy", qty="100", price="90")]
    d = pd.Series([0.8, 0.8], index=pd.DatetimeIndex(["2026-12-20", "2027-03-20"]))
    assert rp.missing_dividends(fills, "2026-12-28T00:00:00Z", dividends_of=lambda s: d) == pytest.approx(80.0)

def test_trades_message_is_hebrew_and_sums_cash_moves():
    m = rp.trades_message([("buy", "engine", "XLE", 11000, "נכנס לדירוג"), ("buy", "cash", "BOXX", 500, ""), ("buy", "cash", "BOXX", 300, "")], [])
    assert "קנייה: אנרגיה (XLE) $11,000" in m and m.count("BOXX") == 1 and "$800" in m
    assert rp.trades_message([], []) is None

def test_commands_only_from_owner(tmp_path, monkeypatch):
    monkeypatch.setattr(ex, "PAUSED", tmp_path / "P"); monkeypatch.setattr(ex, "STATE", tmp_path / "s.json")
    u = lambda chat, text: dict(update_id=1, message=dict(chat=dict(id=chat), text=text))
    assert commands.parse(u(999, "עצור"), "123") is None
    assert commands.parse(u(123, "עצור"), "123") == "pause"
    commands.act("pause", lambda: ""); assert ex.PAUSED.exists()
    commands.act("resume", lambda: ""); assert not ex.PAUSED.exists()
    assert commands.act("status", lambda: "ok") == "ok"

def test_sweep_never_borrows_after_a_failed_step(con):
    """An order that is executed but whose confirmation fails must not make the cash sweep spend money we no longer have."""
    class Flaky(FakeBroker):
        def market_order(self, symbol, side, cid, notional=None, qty=None, dry_run=True):
            r = super().market_order(symbol, side, cid, notional, qty, dry_run)
            if symbol == "XLV": raise RuntimeError("timeout after the order was executed")
            return r
    b = Flaky()
    out = ex.Cycle(con, b, dry_run=False, closes=closes6()).run(market_open=True)
    assert b.cash >= 0 and any("XLV" in p for p in out["problems"])
    assert sum(b.held.values()) + b.cash == pytest.approx(100000.0)

def test_daily_message_ignores_dead_positions_in_day_change():
    s = snap(cash=94485.0, positions=[pos("AES", 6016)], dead={"AES"})
    m = rp.daily_message("26/12", dict(equity="100501", last_equity="94485"), s, {"last_report_equity": 94485.0}, 0.0, [])
    assert "6,016 (" not in m and "+" not in m and "AES" in m and "$94,485" in m

def test_engine_ignores_weekend_rows_from_crypto():
    """Crypto adds weekend rows. The rule's 3/6/12 months and 200-day average count US trading days only."""
    idx = pd.date_range("2024-01-01", periods=600, freq="D")
    rng = np.random.default_rng(1)
    c = pd.DataFrame({t: 100 * np.exp(np.cumsum(rng.normal(g / 600, .01, 600))) for t, g in
                      {"SPY": .3, "A": .5, "B": .2, "C": -.1, "BTC-USD": .6}.items()}, index=idx)
    c.loc[c.index.dayofweek >= 5, ["SPY", "A", "B", "C"]] = np.nan           # stock funds do not trade on weekends
    trading_only = c[c["SPY"].notna()]
    filled = c.ffill(limit=3)                                                   # weekend rows filled with Friday's price
    assert engine.target_weights(filled).equals(engine.target_weights(engine.sessions(trading_only)))
    assert len(engine.sessions(filled)) == len(engine.sessions(trading_only)) < len(trading_only) + 1


def test_backtest_holds_units_and_trim_only_cuts_crypto():
    """Between monthly trades the weights drift (units are held); the E2 trim sells only crypto, and only above the line."""
    c = _closes({"SPY": .2, "A": .5, "B": .4, "C": .3, "D": .2, "BTC-USD": 20.0}, n=420)
    cash = pd.Series(0.0, index=c.index)
    plain, trimmed = engine.backtest(c, cash), engine.backtest(c, cash, trim=(0.20, 0.15))
    assert (plain != trimmed).any() and trimmed.sum() < plain.sum()           # BTC rises fastest, so cutting it costs here
