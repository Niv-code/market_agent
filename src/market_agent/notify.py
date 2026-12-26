"""Short bottom-line Telegram messages: BUY / SELL / HOLD, price moves, and only-on-change hourly alerts."""
from __future__ import annotations
import hashlib, re, time, requests
from datetime import datetime, timezone
import pandas as pd
from . import env

BAD_EVENTS = {"bankruptcy", "legal", "restructuring", "management", "accounting_restatement", "guidance", "m&a"}

# ------------------------------------------------------------------ transport
TG_RETRY_WAITS = (5, 15, 45)      # seconds. Right after the PC wakes the network can take a while to come back.

def tg_send(text: str, doc_path: str | None = None) -> bool:
    """True only if Telegram accepted the message. Never raises, and never prints exception text (it contains the bot token).
    Every message also goes to the phone app (inbox.py); after the move off Telegram, Telegram only gets warnings."""
    from . import inbox
    inbox.add(text)
    if not inbox.telegram_wanted(text): return True
    tok, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not (tok and chat):
        print("[telegram not configured -> printing]\n" + text); return False
    api = f"https://api.telegram.org/bot{tok}"
    for attempt, wait in enumerate((0,) + TG_RETRY_WAITS, 1):
        if wait: time.sleep(wait)
        try:
            r = requests.post(f"{api}/sendMessage", data={"chat_id": chat, "text": text[:4000]}, timeout=20)
        except requests.exceptions.ConnectionError as e:          # never reached Telegram -> safe to try again
            print(f"telegram: no connection, attempt {attempt} ({type(e).__name__})"); continue
        except requests.exceptions.RequestException as e:         # e.g. read timeout: it may have arrived -> do not send twice
            print(f"telegram: send failed ({type(e).__name__})"); return False
        if r.ok: break
        print(f"telegram: HTTP {r.status_code}, attempt {attempt}")
        if r.status_code != 429 and r.status_code < 500: return False
    else:
        return False
    if doc_path:
        try:
            with open(doc_path, "rb") as f:
                requests.post(f"{api}/sendDocument", data={"chat_id": chat}, files={"document": f}, timeout=60)
        except requests.exceptions.RequestException as e:
            print(f"telegram: document not sent ({type(e).__name__})")
    return True

def send_and_remember(con, msg: str, key: str | None = None, sig: str | None = None, dry: bool = False, sender=None) -> str:
    """Only a message that REALLY reached Telegram is remembered as sent. A dry run touches nothing; a failed send is
    retried by the next check. Returns "dry" | "sent" | "failed"."""
    if dry: return "dry"
    if not (sender or tg_send)(msg): return "failed"
    if key: con.execute("INSERT OR REPLACE INTO notify_state VALUES (?,?,?)", [key, sig, datetime.now(timezone.utc).replace(tzinfo=None)])
    return "sent"

# ------------------------------------------------------------------ intraday quotes
def get_quotes(symbols: list[str]) -> dict:
    """{symbol: {last, prev_close, chg_pct}} via Alpaca market data (free IEX feed); Yahoo as fallback."""
    out = {}
    syms = sorted(set(symbols))
    if not syms: return out
    try:
        r = requests.get("https://data.alpaca.markets/v2/stocks/snapshots", timeout=20,
                         params={"symbols": ",".join(syms), "feed": "iex"},
                         headers={"APCA-API-KEY-ID": env.get("ALPACA_API_KEY"), "APCA-API-SECRET-KEY": env.get("ALPACA_SECRET_KEY")})
        r.raise_for_status()
        for s, d in r.json().items():
            last = (d.get("latestTrade") or {}).get("p"); prev = (d.get("prevDailyBar") or {}).get("c")
            bar = d.get("dailyBar") or {}
            if last and prev: out[s] = dict(last=last, prev_close=prev, chg_pct=100 * (last / prev - 1),
                                            open=bar.get("o"), bar_date=(bar.get("t") or "")[:10])
    except Exception:
        pass
    miss = [s for s in syms if s not in out]
    if miss:
        try:
            import yfinance as yf
            for s in miss:
                fi = yf.Ticker(s).fast_info
                out[s] = dict(last=fi["last_price"], prev_close=fi["previous_close"],
                              chg_pct=100 * (fi["last_price"] / fi["previous_close"] - 1))
        except Exception:
            pass
    return out

# ------------------------------------------------------------------ decisions (pure functions)
MAX_HOLD_SESSIONS = 10      # sell at the close of the 10th trading day AFTER the buy day (same as backtest.Params.max_hold)

def position_open_dates(fills: list[dict]) -> dict:
    """{symbol: ET date of the first buy of the position you hold NOW}, from Alpaca FILL activities (any order)."""
    qty, opened = {}, {}
    for f in sorted(fills, key=lambda f: f["transaction_time"]):
        s = f["symbol"]; before = qty.get(s, 0.0)
        qty[s] = before + float(f["qty"]) * (1 if f["side"] == "buy" else -1)
        if qty[s] <= 1e-9: opened.pop(s, None)                       # sold out: a later buy starts a new count
        elif before <= 1e-9: opened[s] = pd.Timestamp(f["transaction_time"]).tz_convert("America/New_York").date()
    return opened

def hold_days(cal, opened, today) -> tuple:
    """(trading days since the buy day, up to and including today; the date of the 10th one). Holidays do not count."""
    after = pd.Timestamp(opened) + pd.Timedelta(days=1)
    s = cal.sessions_in_range(after, after + pd.Timedelta(days=40))
    return int((s <= pd.Timestamp(today)).sum()), s[MAX_HOLD_SESSIONS - 1].date()

TRAIL_TRIGGER_ATR = 2.0     # price this many ATR above entry -> suggest raising the stop (a message only)
TRAIL_STOP_ATR = 0.5        # ...to this many ATR above entry (just above break-even)
def position_rows(open_pos: pd.DataFrame, quotes: dict, days_held: dict, exit_on: dict | None = None) -> list[dict]:
    """One row per open paper position with the action to take NOW."""
    rows = []
    for p in open_pos.itertuples():
        q = quotes.get(p.ticker)
        lv = dict(entry=p.entry_px, stop=p.stop_px, target=p.target_px,      # levels, shown under every HOLD line
                  held=days_held.get(p.ticker), exit_on=(exit_on or {}).get(p.ticker))
        if not q: rows.append(dict(ticker=p.ticker, action="HOLD", note="no live quote", last=None, day=None, since=None, **lv)); continue
        last = q["last"]; since = 100 * (last / p.entry_px - 1); held = days_held.get(p.ticker, 0)
        if last <= p.stop_px: action, note = "SELL", "stop level hit"
        elif last >= p.target_px: action, note = "SELL", "target reached"
        elif held >= MAX_HOLD_SESSIONS:
            action, note = "SELL", (f"time exit: day {held} of {MAX_HOLD_SESSIONS}, sell by today's close" if held == MAX_HOLD_SESSIONS
                                    else f"time exit overdue: day {held} of {MAX_HOLD_SESSIONS}")
        elif last >= p.entry_px + TRAIL_TRIGGER_ATR * (atr := (p.target_px - p.entry_px) / 4.0):
            # advice only: the agent never changes an order. Target is 4 ATR above entry, so ATR = (target - entry) / 4.
            action, note = "TRAIL", f"+{TRAIL_TRIGGER_ATR:g} ATR reached: consider moving your stop up to {p.entry_px + TRAIL_STOP_ATR * atr:.2f}"
        else:
            action, note = "HOLD", f"stop {p.stop_px:.2f} / target {p.target_px:.2f}"
        rows.append(dict(ticker=p.ticker, action=action, note=note, last=last, day=q["chg_pct"], since=since, **lv))
    return rows

def order_text(orders: list[dict], ticker: str) -> str:
    """What sell order you currently have in Alpaca for this stock (plain words), or a warning if there is none."""
    mine = [o for o in orders if o.get("symbol") == ticker and o.get("side") == "sell"]
    if not mine: return "⚠ no sell order in Alpaca"
    out = []
    for o in mine:
        t = o.get("type") or o.get("order_type")
        if t == "trailing_stop":
            tr = o.get("trail_price") or (f"{o['trail_percent']}%" if o.get("trail_percent") else "?")
            out.append(f"trailing stop ${tr}" + (f" (stop now {float(o['stop_price']):.2f})" if o.get("stop_price") else ""))
        elif t in ("stop", "stop_limit"): out.append(f"stop {float(o['stop_price']):.2f}")
        elif t == "limit": out.append(f"limit sell {float(o['limit_price']):.2f}")
        else: out.append(str(t))
    return " + ".join(out)

def atr_abs(P: dict, t: str, n=14) -> float:
    """14-day Wilder ATR in dollars (adjusted OHLC scaled to the raw price). Works for any ticker with price history, ETFs too."""
    H, L, C = P["H"][t], P["L"][t], P["C"][t]; prev = C.shift()
    tr = pd.concat([H - L, (H - prev).abs(), (L - prev).abs()], axis=1).max(axis=1)
    a = tr.ewm(alpha=1 / n, adjust=False, min_periods=n).mean().iloc[-1]
    return float(a / C.iloc[-1] * P["Craw"][t].iloc[-1])

def broker_position_rows(positions: list[dict], atr: dict, known: set, atr_stop=2.0, atr_target=4.0) -> pd.DataFrame:
    """Positions opened by hand in Alpaca (not in the paper ledger) -> rows with the standard stop/target (2 / 4 ATR from entry).
    A position without a usable ATR is skipped (no alert is better than a wrong one)."""
    rows = []
    for p in positions:
        t = p.get("symbol"); a = atr.get(t)
        if not t or t in known or not a or not (a == a) or a <= 0 or float(p.get("qty", 0)) <= 0: continue
        e = float(p["avg_entry_price"])
        rows.append(dict(ticker=t, entry_px=e, stop_px=e - atr_stop * a, target_px=e + atr_target * a))
    return pd.DataFrame(rows, columns=["ticker", "entry_px", "stop_px", "target_px"])

def context_lines(F: dict, tickers: list[str]) -> dict:
    """One compact descriptive line per ticker from the last daily close. Context, NOT a forecast."""
    out = {}
    for t in tickers:
        try:
            g = lambda k: float(F[k].iloc[-1][t])
            c50, c200, rsi = g("close_vs_sma50"), g("close_vs_sma200"), g("rsi14")
            trend = "uptrend" if c50 > 0 and c200 > 0 else ("downtrend" if c50 < 0 and c200 < 0 else "mixed trend")
            mom = f"overbought, RSI {rsi:.0f}" if rsi > 70 else (f"oversold, RSI {rsi:.0f}" if rsi < 30 else f"RSI {rsi:.0f}")
            res, sup = g("dist_resist20"), g("dist_support20")
            lvl = (f"{abs(100*res):.1f}% below 20d high" if res < 0 else "at/above 20d high") + f", {100*sup:.1f}% above 20d low"
            vol = f"moves ~{100*g('atr14_pct'):.1f}%/day" + (" (volatility rising)" if g("rvol_10d") > 1.3 * g("rvol_63d") else "")
            out[t] = f"{trend}, {mom}, {lvl}, {vol}"
        except Exception:
            out[t] = None
    return out

def _arrow(x): return "▲" if x is not None and x > 0 else ("▼" if x is not None and x < 0 else "•")

def format_message(kind: str, when: str, market: dict, buys: pd.DataFrame, pos: list[dict], alerts: list[str],
                   record: str | None = None, ctx: dict | None = None) -> str:
    ctx = ctx or {}
    c = lambda t: [f"    ↳ {ctx[t]}"] if ctx.get(t) else []
    spy, vix = market.get("spy"), market.get("vix")
    head = {"pre_open": "🌅 PRE-OPEN", "hourly": "🔔", "post_close": "📊 CLOSE"}[kind] + f" {when}"
    mk = []
    if spy is not None: mk.append(f"SPY {spy:+.1f}%")
    if vix is not None: mk.append(f"VIX {vix:.1f}")
    if market.get("regime"): mk.append(market["regime"])
    L = [head + (" · " + " · ".join(mk) if mk else "")]
    if kind != "hourly" or len(buys):
        if len(buys):
            L.append("BUY:")
            for b in buys.itertuples():
                L.append(f" ▸ {b.ticker} — ~{b.shares:.0f} sh, stop {b.ref_close-2*b.atr:.2f}, target {b.ref_close+4*b.atr:.2f}")
                L += c(b.ticker)
        else:
            L.append("BUY: nothing today")
    sells = [p for p in pos if p["action"] == "SELL"]; holds = [p for p in pos if p["action"] != "SELL"]
    if sells:
        L.append("SELL:")
        for p in sells:
            L.append(f" ▸ {p['ticker']} — {p['note']}" + ("" if p["last"] is None else f" (${p['last']:.2f}, {p['since']:+.1f}% since entry)"))
            if p.get("order") and not p["order"].startswith("⚠"): L.append(f"    first cancel your open order: {p['order']}")
            L += c(p["ticker"])
    else:
        L.append("SELL: nothing")
    if holds:
        L.append("HOLD:")
        for p in holds:
            L.append(f" {_arrow(p['day'])} {p['ticker']}" + ("" if p["last"] is None else f" ${p['last']:.2f}  {p['day']:+.1f}% today, {p['since']:+.1f}% since entry"))
            if p.get("stop") is not None:
                atr = (p["target"] - p["entry"]) / 4.0
                L.append(f"    stop {p['stop']:.2f} · target {p['target']:.2f} · +2 ATR at {p['entry'] + TRAIL_TRIGGER_ATR * atr:.2f} → stop {p['entry'] + TRAIL_STOP_ATR * atr:.2f}")
            if p.get("exit_on"):
                day = "bought today" if p["held"] == 0 else f"day {p['held']} of {MAX_HOLD_SESSIONS}"
                L.append(f"    ⏳ {day} · time exit {p['exit_on']:%a %m/%d}")
            if p.get("order"): L.append(f"    {p['order']}" if p["order"].startswith("⚠") else f"    your order: {p['order']}")
            if p["action"] == "TRAIL": L.append(f"    ⬆ {p['note']}")
            L += c(p["ticker"])
    elif not sells:
        L.append("HOLD: no open positions")
    for a in alerts[:3]: L.append("⚠ " + a)
    if record: L.append(record)
    if ctx and any(ctx.values()): L.append("↳ = context from the last close, not a forecast.")
    if kind != "hourly" and len(buys): L.append("Paper only. This rule was not confirmed out-of-sample.")
    return "\n".join(L)

def signature(buys: pd.DataFrame, pos: list[dict], alerts: list[str]) -> str:
    """Hourly messages are sent only when this changes (new action, new alert, new buy)."""
    key = "|".join(sorted(f"B:{t}" for t in buys.ticker) + sorted(f"{p['ticker']}:{p['action']}" for p in pos if p["action"] in ("SELL", "TRAIL"))
                   + sorted(_coarse_pct(a) for a in alerts))
    return hashlib.sha1(key.encode()).hexdigest()

def _coarse_pct(text: str) -> str:
    """'TTWO -3.1% today' and 'TTWO -3.4% today' are the SAME alert; only a move into a new 2%-wide band counts as new.
    (Without this, every 15-minute check had a slightly different percentage -> a new hash -> a duplicate message.)"""
    return re.sub(r"([+-]?\d+(?:\.\d+)?)%", lambda m: f"{int(float(m.group(1)) // 2)}%band", text)

def held_news_alerts(con, tickers: list[str], since_hours=2) -> list[str]:
    if not tickers: return []
    d = con.execute("""SELECT ticker, title, event_type, source FROM (
          SELECT unnest(tickers) ticker, title, event_type, source, reliability, published_at FROM documents
          WHERE ingested_at >= now()::TIMESTAMP - to_hours(?)) WHERE ticker IN (SELECT unnest(?))
          ORDER BY reliability DESC, published_at DESC LIMIT 12""", [since_hours, tickers]).df()
    out = []
    for r in d.itertuples():
        if r.event_type in BAD_EVENTS or r.source.startswith("sec_"):
            out.append(f"{r.ticker}: [{r.event_type}] {r.title[:80]}")
    return out
