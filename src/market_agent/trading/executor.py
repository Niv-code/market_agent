"""One trading cycle against the Alpaca PAPER account:
  1. ideas whose 10th session has come are sold      (risk-reducing: runs even when buying is paused)
  2. monthly: the market engine rebalances            (sells first, then buys)
  3. new agent ideas are bought                        (3% each, 30% total, with stop and target attached)
  4. idle cash goes to BOXX, missing cash comes from BOXX
Every buy is checked by book.check_buy first, so total positions never exceed equity (the account has 4x margin; we never use it).
Switches: data/AUTO_TRADING must exist to send orders; data/TRADING_PAUSED stops new buys (cash sweep still runs).
"""
from __future__ import annotations
import json, math, time
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
from . import book, engine

ROOT = Path(__file__).resolve().parents[3]
STATE = ROOT / "data/trading_state.json"
ENABLED, PAUSED = ROOT / "data/AUTO_TRADING", ROOT / "data/TRADING_PAUSED"
IDEA_MAX_AGE_H = 26                     # an idea is bought only within ~1 day of being sent

def ensure_tables(con):
    con.execute("""CREATE TABLE IF NOT EXISTS trade_log (client_order_id VARCHAR PRIMARY KEY, order_id VARCHAR, ts TIMESTAMP,
                   sleeve VARCHAR, symbol VARCHAR, side VARCHAR, usd DOUBLE, qty DOUBLE, signal_id VARCHAR, status VARCHAR, note VARCHAR)""")

def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}

def save_state(s: dict) -> None:
    STATE.write_text(json.dumps(s, indent=1, ensure_ascii=False))

def idea_symbols(con) -> set:
    return {r[0] for r in con.execute("SELECT DISTINCT symbol FROM trade_log WHERE sleeve='ideas' AND side='buy' AND status<>'failed'").fetchall()}

def dead_symbols(broker, positions) -> set:
    """Positions whose asset can no longer be traded (e.g. bought-out companies: paper never pays them out)."""
    dead = set()
    for p in positions:
        try:
            a = broker.asset(p["symbol"])
            if a.get("status") != "active" or not a.get("tradable"): dead.add(p["symbol"])
        except Exception: pass
    return dead

class Cycle:
    def __init__(self, con, broker, dry_run: bool, log=print, closes: pd.DataFrame | None = None, now=None):
        self.con, self.b, self.dry, self.log = con, broker, dry_run, log
        self.closes, self.now = closes, now or datetime.now(timezone.utc)
        self.done, self.problems = [], []
        ensure_tables(con); self.state = load_state()

    # ------------------------------------------------------------------ plumbing
    def refresh(self):
        self.positions = self.b.positions(); self.dead = dead_symbols(self.b, self.positions)
        self.ideas = idea_symbols(self.con)
        self.snap = book.snapshot(self.b.account(), self.positions, self.dead, self.ideas)

    def _record(self, cid, order, sleeve, symbol, side, usd, qty=None, signal_id=None, status="sent", note=None):
        self.con.execute("INSERT OR REPLACE INTO trade_log VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         [cid, (order or {}).get("id"), self.now.replace(tzinfo=None), sleeve, symbol, side, usd, qty, signal_id, status, note])

    def _wait(self, order, secs=30) -> dict:
        if self.dry or not order or not order.get("id"): return {**(order or {}), "status": "filled"}
        for _ in range(secs):
            o = self.b.order(order["id"])
            if o["status"] in ("filled", "canceled", "rejected", "expired"): return o
            time.sleep(1)
        return o

    def _filled_usd(self, o, fallback):
        try: return float(o["filled_qty"]) * float(o["filled_avg_price"])
        except (KeyError, TypeError, ValueError): return fallback

    def sell(self, sleeve, symbol, usd, full=False, why=""):
        cid = book.client_id(sleeve, symbol)
        try:
            if full: o = self.b.close_position(book.key(symbol), dry_run=self.dry) or {}
            else: o = self.b.market_order(book.to_order(symbol), "sell", cid, notional=round(usd, 2), dry_run=self.dry)
            o = self._wait(o)                    # always wait: the next buy must be paid with this sale's cash, not with margin
            got = usd if self.dry else self._filled_usd(o, usd)
            self._record(cid, o, sleeve, symbol, "sell", got, note=why); book.apply_sell(self.snap, symbol, got)
            self.done.append(("sell", sleeve, symbol, got, why))
        except Exception as e:
            self.problems.append(f"מכירה של {symbol} נכשלה: {str(e)[:120]}"); self._record(cid, None, sleeve, symbol, "sell", usd, status="failed", note=str(e)[:200])

    def buy(self, sleeve, symbol, usd, why="", signal_id=None, bracket=None) -> bool:
        if PAUSED.exists() and sleeve != "cash": self.problems.append(f"{symbol}: הקניות עצורות"); return False
        if sleeve in self.state.get("stopped", []): self.problems.append(f"{symbol}: החלק '{sleeve}' עצור אחרי הפסד"); return False
        if sleeve != "cash": self.raise_cash(usd)
        reason = book.check_buy(self.snap, sleeve, symbol, usd)
        if reason: self.problems.append(f"{symbol} לא נקנתה: {reason}"); return False
        cid = book.client_id(sleeve, symbol)
        try:
            if bracket:
                qty, stop, target = bracket
                o = self.b.bracket_buy(symbol, qty, stop, target, dry_run=self.dry, client_order_id=cid)
            else:
                o = self.b.market_order(book.to_order(symbol), "buy", cid, notional=round(usd, 2), dry_run=self.dry)
            o = self._wait(o); got = self._filled_usd(o, usd) if o.get("status") == "filled" else usd
            self._record(cid, o, sleeve, symbol, "buy", got, qty=bracket[0] if bracket else None, signal_id=signal_id,
                         status=o.get("status", "sent")); book.apply_buy(self.snap, sleeve, symbol, got)
            self.done.append(("buy", sleeve, symbol, got, why)); return True
        except Exception as e:
            self.problems.append(f"קנייה של {symbol} נכשלה: {str(e)[:120]}")
            self._record(cid, None, sleeve, symbol, "buy", usd, signal_id=signal_id, status="failed", note=str(e)[:200]); return False

    def raise_cash(self, need):
        """Sell just enough BOXX so the next buy is paid with real cash, never with margin."""
        short = need - self.snap["cash"]
        boxx = self.snap["held"].get(book.CASH, {}).get("value", 0.0)
        if short > 0 and boxx > 1: self.sell("cash", book.CASH, min(short + 1, boxx), full=short + 1 >= boxx, why="מימון קנייה")

    # ------------------------------------------------------------------ steps
    def exits(self):
        from ..agent import orders, forward as fw
        bought = self.con.execute("""SELECT a.* FROM agent_ideas a JOIN trade_log t ON t.signal_id=a.signal_id
                                     WHERE t.side='buy' AND t.status<>'failed'""").df()
        if bought.empty: return
        sessions = pd.DatetimeIndex(self.con.execute("SELECT DISTINCT trade_date FROM prices_latest WHERE ticker='SPY' ORDER BY 1").df().trade_date)
        today = pd.Timestamp.now(tz="America/New_York").normalize().tz_localize(None)
        for t in orders.exits_due(bought, sessions, today):
            h = self.snap["held"].get(t)
            if h and h["sleeve"] == "ideas": self.sell("ideas", t, h["value"], full=True, why="יום 10: סוף תקופת ההחזקה")

    def rebalance(self, force=False):
        month = f"{self.now:%Y-%m}"
        if not force and self.state.get("engine_month") == month: return
        if PAUSED.exists() or "engine" in self.state.get("stopped", []): return
        closes = self.closes if self.closes is not None else engine.fetch_closes()
        if len(closes) < 260: self.problems.append("מנוע השווקים: אין מספיק מחירים, החלוקה נדחתה"); return
        targets = engine.targets_usd(closes, self.snap["equity"])
        sells, buys = engine.plan(targets, self.snap["held"], band=0.02 * self.snap["equity"])
        for s, usd, full in sells: self.sell("engine", s, usd, full=full, why="יצא מהדירוג" if full else "איזון")
        for s, usd, _ in buys: self.buy("engine", s, usd, why="נכנס לדירוג")
        self.state["engine_month"] = month; self.state["engine_targets"] = targets
        self.log(f"engine targets: { {k: round(v) for k, v in targets.items()} }")

    def new_ideas(self, quotes: dict):
        t = pd.Timestamp(self.now); t = t.tz_convert("UTC").tz_localize(None) if t.tzinfo else t      # agent_ideas.sent_at is naive UTC
        since = t - pd.Timedelta(hours=IDEA_MAX_AGE_H)
        rows = self.con.execute("""SELECT * FROM agent_ideas WHERE sent_at >= ? AND signal_id NOT IN
                                   (SELECT coalesce(signal_id,'') FROM trade_log WHERE status<>'failed')""", [since]).df()
        for r in rows.itertuples():
            px = (quotes.get(r.ticker) or {}).get("last") or r.price
            if not (r.stop_px < px < r.target_px): self.problems.append(f"{r.ticker}: המחיר כבר מחוץ לטווח הסטופ והיעד, לא נקנתה"); continue
            qty = min(int(r.shares), math.floor(book.CAPS["idea_each"] * self.snap["equity"] / px))
            if qty < 1: continue
            self.buy("ideas", r.ticker, qty * px, why=f"רעיון: {r.event}", signal_id=r.signal_id, bracket=(qty, r.stop_px, r.target_px))

    def sweep(self):
        """Keep about 1% in cash; the rest earns interest in BOXX."""
        eq, cash = self.snap["equity"], self.snap["cash"]; buf = book.CAPS["cash_buffer"] * eq
        if cash > buf + max(100, 0.005 * eq): self.buy("cash", book.CASH, cash - buf, why="ריבית על מזומן פנוי")
        elif cash < 0: self.raise_cash(-cash + buf)

    def stop_check(self):
        """A sleeve that lost 10% of its starting money stops buying (its open positions keep their own exits)."""
        st = self.state
        if "start" not in st: return
        pnl = book.sleeve_pnl(self.b.fills(), self.positions, st["start"], self.ideas, self.dead)
        st["pnl"] = {k: round(v, 2) for k, v in pnl.items()}
        for sl in ("engine", "ideas"):
            cap = st["capital"][sl]
            if pnl[sl] <= -book.CAPS["sleeve_stop"] * cap and sl not in st.setdefault("stopped", []):
                st["stopped"].append(sl); self.problems.append(f"🛑 {'מנוע השווקים' if sl == 'engine' else 'רעיונות הסוכן'} הפסיד 10% "
                                                               f"(${pnl[sl]:,.0f}) ועצר קניות. 'המשך' בטלגרם מפעיל אותו שוב.")

    def run(self, market_open: bool, quotes: dict | None = None) -> dict:
        self.refresh()
        if "start" not in self.state and not self.dry:
            self.state.update(start=self.now.isoformat(timespec="seconds").replace("+00:00", "Z"),
                              capital={sl: round(book.CAPS[sl] * self.snap["equity"], 2) for sl in ("engine", "ideas")}, stopped=[])
        self.stop_check()
        if market_open:
            self.exits(); self.rebalance(); self.new_ideas(quotes or {})
            if not self.dry: self.refresh()          # the sweep always works from the broker's real numbers, never from our bookkeeping
            self.sweep()
        self.state["idea_symbols"] = sorted(idea_symbols(self.con))
        if not self.dry: save_state(self.state)
        return dict(done=self.done, problems=self.problems, snap=self.snap, state=self.state)
