"""Step 4: the daily advisor over all S&P 500 stocks.

news -> Flash extracts catalysts -> Pro confirms each one -> transparent score -> technical/liquidity/regime filters
-> short list of BUY ideas, WATCH items, SELL-REVIEW and UPDATE lines for stocks you hold.

Every number below is FROZEN (see docs/PRE_REGISTRATION_agent_catalyst.md). Changing one starts a new test.
Nothing here is proven to make money; ideas are logged and judged forward only.
"""
from __future__ import annotations
import numpy as np, pandas as pd, yaml
from pathlib import Path
from .. import llm
from ..backtest import Params
from . import catalyst as cat

ROOT = Path(__file__).resolve().parents[3]

# ----------------------------------------------------------------------------- frozen parameters
SIGN = {"positive": 1, "negative": -1, "neutral": 0}
EVENT_W = {"earnings": 1.0, "guidance": 1.0, "regulatory": 1.0, "legal": 1.0, "m&a": 0.8, "product": 0.7,
           "restructuring": 0.7, "financing": 0.7, "capital_return": 0.6, "management": 0.5, "analyst": 0.5,
           "macro": 0.0, "other": 0.0}
HALF_LIFE_H = 24.0          # a catalyst's weight halves every 24 hours
LOOKBACK_H = 48             # only news from the last 48 hours counts
MIN_MAG = 3                 # a BUY needs at least one confirmed catalyst of magnitude >= 3
MIN_SCORE = 0.30            # |score| needed for a BUY / SELL-REVIEW
SCORE_CAP = 1.5
MAX_BUY = 5                 # at most 5 BUY ideas per message
MAX_WATCH = 2
NEAR_MIN, MAX_NEAR = 0.15, 3   # 'closest candidates' research lines (never logged, never part of the test)
REPEAT_DAYS = 5             # don't re-send a BUY for the same stock within 5 calendar days
RSI_MAX, RET5_MAX = 75.0, 0.12   # "don't chase": skip if overbought or already up >12% in 5 days
RET1_MIN, RET1_MAX = -0.05, 0.06  # market must not already disagree (<-5% today) or have already jumped (>+6% today)
STALE_DAYS = 3              # earnings/guidance news counts only within 3 days of the actual report (SEC 8-K item 2.02)
BLACKOUT_DAYS = 10          # no BUY if the next earnings report is expected within the 10-day holding window (gap risk)
EARNINGS_GAP_DAYS = 91      # next report estimated as last SEC earnings filing + 91 days
SECOND_EVENT_W = 0.5        # a second distinct event on the same stock counts half; repeats of one event never add

# ----------------------------------------------------------------------------- extraction
def extract_new(con, hours=LOOKBACK_H, limit=150, notify=None) -> dict:
    """Flash on every new news item, then Pro on every non-neutral Flash catalyst. Stops cleanly at the daily cap."""
    cat.ensure_tables(con)
    st = dict(flash_docs=0, flash_skipped=0, flash_catalysts=0, pro_docs=0, cost=0.0, budget_stop=False)
    try:
        for d in cat.candidates(con, limit, "bulk", hours=hours).itertuples():
            r = cat.extract(con, d, "bulk", purpose="agent_flash", notify=notify)
            st["flash_docs"] += 1; st["flash_skipped"] += bool(r.get("skipped"))
            st["flash_catalysts"] += len(r["valid"]); st["cost"] += r["cost"]
        for d in _needs_pro(con, hours).itertuples():
            r = cat.extract(con, d, "deep", purpose="agent_pro_confirm", notify=notify)
            st["pro_docs"] += 1; st["cost"] += r["cost"]
    except llm.BudgetExceeded:
        st["budget_stop"] = True
    return st

def _needs_pro(con, hours) -> pd.DataFrame:
    fm, pm, v = llm.CFG["models"]["bulk"], llm.CFG["models"]["deep"], cat.PROMPT_VERSION
    return con.execute("""SELECT DISTINCT d.doc_id, d.source, d.title, d.summary, d.tickers, d.published_at, b.body
        FROM catalysts c JOIN documents d USING (doc_id) LEFT JOIN doc_bodies b USING (doc_id)
        WHERE c.model=? AND c.prompt_version=? AND c.direction<>'neutral' AND c.magnitude>=2
          AND d.published_at >= now()::TIMESTAMP - to_hours(?)
          AND NOT EXISTS (SELECT 1 FROM catalyst_runs r WHERE r.doc_id=c.doc_id AND r.model=? AND r.prompt_version=?)
        ORDER BY d.published_at DESC""", [fm, v, hours, pm, v]).df()

# ----------------------------------------------------------------------------- scoring (pure, tested)
def load_catalysts(con, hours=LOOKBACK_H) -> pd.DataFrame:
    fm, pm, v = llm.CFG["models"]["bulk"], llm.CFG["models"]["deep"], cat.PROMPT_VERSION
    return con.execute("""SELECT f.doc_id, f.ticker, f.event, f.direction, f.magnitude, f.confidence, f.reason,
          d.title, d.source, d.reliability, d.published_at,
          (SELECT count(*) FROM catalyst_runs r WHERE r.doc_id=f.doc_id AND r.model=? AND r.prompt_version=?) AS pro_ran,
          (SELECT count(*) FROM catalysts p WHERE p.doc_id=f.doc_id AND p.ticker=f.ticker AND p.direction=f.direction
             AND p.model=? AND p.prompt_version=?) AS pro_agrees,
          (SELECT count(*) FROM catalysts p WHERE p.doc_id=f.doc_id AND p.ticker=f.ticker AND p.direction<>f.direction
             AND p.model=? AND p.prompt_version=?) AS pro_conflict
        FROM catalysts f JOIN documents d USING (doc_id)
        WHERE f.model=? AND f.prompt_version=? AND d.published_at >= now()::TIMESTAMP - to_hours(?)""",
        [pm, v, pm, v, pm, v, fm, v, hours]).df()

def score_catalysts(df: pd.DataFrame, now: pd.Timestamp) -> pd.DataFrame:
    """One row per ticker: confirmed score (Flash AND Pro agree on direction), plus what Pro did not confirm."""
    cols = ["ticker", "score", "unconfirmed", "n_conf", "top_mag", "top_event", "reason", "title", "source", "doc_id"]
    if df.empty: return pd.DataFrame(columns=cols)
    d = df.copy()
    age_h = (now - pd.to_datetime(d.published_at)).dt.total_seconds().clip(lower=0) / 3600
    d["w"] = (d.direction.map(SIGN) * d.event.map(EVENT_W).fillna(0) * d.magnitude / 5 * d.confidence
              * d.reliability.fillna(0.5) * 0.5 ** (age_h / HALF_LIFE_H))
    d["status"] = np.where(d.pro_agrees > 0, "confirmed", np.where(d.pro_conflict > 0, "conflict",
                           np.where(d.pro_ran > 0, "pro_none", "pending")))
    rows = []
    def side(g):            # strongest per event type (re-reports of one event never add up), then top two events: 1.0 + 0.5
        w = g.groupby("event").w.apply(lambda x: x.abs().max()).sort_values(ascending=False).values
        return float(w[0] + SECOND_EVENT_W * (w[1] if len(w) > 1 else 0)) if len(w) else 0.0
    for t, g in d.groupby("ticker"):
        c = g[g.status == "confirmed"]; u = g[g.status.isin(["pro_none", "pending"])]
        top = c.loc[c.w.abs().idxmax()] if len(c) else (u.loc[u.w.abs().idxmax()] if len(u) else g.iloc[0])
        net = lambda x: side(x[x.w > 0]) - side(x[x.w < 0])
        rows.append(dict(ticker=t, score=float(np.clip(net(c), -SCORE_CAP, SCORE_CAP)),
                         unconfirmed=float(np.clip(net(u), -SCORE_CAP, SCORE_CAP)), n_conf=len(c),
                         top_mag=int(c.magnitude.max()) if len(c) else 0, top_event=top.event,
                         reason=top.reason, title=top.title, source=top.source, doc_id=top.doc_id))
    return pd.DataFrame(rows, columns=cols)

def filter_reason(ctx: dict, p: Params) -> str | None:
    """Why a stock can NOT be a BUY right now (None = passes). ctx has price, dvol, rsi, ret5, c50, c200."""
    if not np.isfinite(ctx.get("price", np.nan)): return "no price"
    if any(not np.isfinite(ctx.get(k, np.nan)) for k in ("dvol", "rsi", "ret5", "c50", "c200", "atr_pct")):
        return "not enough price history"                # e.g. a new index member: never let missing data pass a filter
    if ctx["price"] < p.min_price: return f"price under ${p.min_price:.0f}"
    if ctx["dvol"] < p.min_dollar_vol: return "illiquid"
    if ctx["c50"] < 0 and ctx["c200"] < 0: return "downtrend"
    if ctx.get("ret1", 0) <= RET1_MIN: return f"market disagrees: {100*ctx['ret1']:.0f}% today"
    if ctx.get("ret1", 0) >= RET1_MAX: return f"already jumped {100*ctx['ret1']:.0f}% today"
    if ctx["rsi"] > RSI_MAX: return "overbought"
    if ctx["ret5"] > RET5_MAX: return f"already up {100*ctx['ret5']:.0f}% in 5 days"
    return None

def size_position(price, atr, equity, p: Params) -> int:
    if not (np.isfinite(atr) and atr > 0 and price > 0): return 0
    return int(np.floor(min(p.risk_pct * equity / (p.atr_stop * atr), p.max_pos_pct * equity / price)))

def last_earnings(con) -> dict:
    """{ticker: timestamp of the latest earnings 8-K}: used to reject earnings stories recirculated days later."""
    df = con.execute("""SELECT t, max(published_at) FROM (SELECT unnest(tickers) t, published_at FROM documents
                        WHERE source='sec_8-K' AND event_type='earnings') GROUP BY t""").fetchall()
    return {t: pd.Timestamp(d) for t, d in df}

def expected_next_earnings(con) -> dict:
    """{ticker: estimated next earnings date} = latest SEC earnings 8-K + 91 days (an estimate, +-1 week)."""
    rows = con.execute("SELECT ticker, max(accepted_at) FROM sec_earnings_events GROUP BY ticker").fetchall()
    return {t: pd.Timestamp(d) + pd.Timedelta(days=EARNINGS_GAP_DAYS) for t, d in rows}

def taken_over(con, days: int = 30) -> dict:
    """{ticker: filing time}: companies whose OWN SEC 8-K reports a change in control (Item 5.01) = they were bought and are
    being delisted. Their price is pinned to the deal price, so there is nothing left to gain. (The BUYER files Item 2.01 only.)"""
    rows = con.execute("""SELECT t, max(published_at) FROM (SELECT unnest(tickers) t, published_at FROM documents
                          WHERE source='sec_8-K' AND summary LIKE '%Item 5.01%' AND published_at >= now()::TIMESTAMP - to_days(?))
                          GROUP BY t""", [days]).fetchall()
    return {t: pd.Timestamp(d) for t, d in rows}

def taken_over_reason(ticker: str, gone: dict | None) -> str | None:
    if gone and ticker in gone: return f"company was acquired / is being delisted (8-K {gone[ticker]:%b %d})"
    return None

def not_member_reason(ticker: str, members: set | None) -> str | None:
    if members and ticker not in members: return "no longer in the S&P 500"
    return None

def blackout_reason(ticker: str, next_earn: dict, now: pd.Timestamp) -> str | None:
    e = next_earn.get(ticker)
    if e is not None and 0 <= (e - now).total_seconds() / 86400 <= BLACKOUT_DAYS:
        return f"earnings expected ~{e:%b %d} (gap risk)"
    return None

def stale_reason(event: str, ticker: str, last_earn: dict, now: pd.Timestamp) -> str | None:
    if event in ("earnings", "guidance") and ticker in last_earn:
        days = (now - last_earn[ticker]).total_seconds() / 86400
        if days > STALE_DAYS: return f"old news: earnings reported {days:.0f} days ago"
    return None

def build_ideas(scores: pd.DataFrame, ctx: dict, held: set, recent_buys: set, equity: float, regime_on: bool,
                p: Params | None = None, last_earn: dict | None = None, now: pd.Timestamp | None = None,
                next_earn: dict | None = None, gone: dict | None = None, members: set | None = None) -> dict:
    """-> dict(buy=[...], watch=[...], sell=[...], update=[...]); each item a plain dict. Pure function."""
    p = p or Params(); out = dict(buy=[], watch=[], sell=[], update=[], blocked=[], near=[])
    for r in scores.sort_values("score", ascending=False).itertuples():
        c = ctx.get(r.ticker, {})
        item = dict(ticker=r.ticker, score=r.score, event=r.top_event, reason=r.reason, title=r.title, mag=r.top_mag, doc_id=r.doc_id)
        if r.ticker in held:
            if r.score <= -MIN_SCORE: out["sell"].append(item)
            elif r.n_conf and r.top_mag >= 4: out["update"].append(item)
            continue
        if r.score >= MIN_SCORE and r.top_mag >= MIN_MAG:
            why = (not_member_reason(r.ticker, members) or taken_over_reason(r.ticker, gone)
                   or (filter_reason(c, p) if c else "no price data"))
            if why is None and last_earn is not None: why = stale_reason(r.top_event, r.ticker, last_earn, now or pd.Timestamp.utcnow().tz_localize(None))
            if why is None and next_earn is not None: why = blackout_reason(r.ticker, next_earn, now or pd.Timestamp.utcnow().tz_localize(None))
            if why is None and not regime_on: why = "market below its 200-day average (no new buys)"
            if why is None and r.ticker in recent_buys: why = "already suggested in the last 5 days"
            if why: out["blocked"].append({**item, "why": why}); out["near"].append({**item, "why": why}); continue
            atr = c["atr_pct"] * c["price"]; sh = size_position(c["price"], atr, equity, p)
            if sh < 1: out["blocked"].append({**item, "why": "position size < 1 share"}); continue
            out["buy"].append({**item, "price": c["price"], "atr": atr, "shares": sh,
                               "stop": c["price"] - p.atr_stop * atr, "target": c["price"] + p.atr_target * atr})
        elif r.score >= NEAR_MIN and r.n_conf > 0:                       # confirmed but below the bar: research note only
            out["near"].append({**item, "why": f"score {r.score:.3f} is below the {MIN_SCORE:.2f} bar" if r.score < MIN_SCORE else "needs a stronger catalyst (magnitude >= 3)"})
        elif (r.unconfirmed >= MIN_SCORE and r.ticker not in recent_buys and c and filter_reason(c, p) is None and not taken_over_reason(r.ticker, gone)
              and not not_member_reason(r.ticker, members)
              and (last_earn is None or not stale_reason(r.top_event, r.ticker, last_earn, now or pd.Timestamp.utcnow().tz_localize(None)))):
            out["watch"].append({**item, "score": r.unconfirmed})          # Flash saw it, Pro did not confirm: look, don't buy
    out["buy"] = out["buy"][:MAX_BUY]; out["watch"] = out["watch"][:MAX_WATCH]
    out["near"] = sorted(out["near"], key=lambda x: -x["score"])[:MAX_NEAR]
    return out

# ----------------------------------------------------------------------------- context from daily features
def ticker_context(F: dict, tickers: list[str]) -> dict:
    ctx = {}
    for t in tickers:
        try:
            g = lambda k: float(F[k].iloc[-1][t])
            ctx[t] = dict(price=g("price_raw"), dvol=g("dollar_vol20"), rsi=g("rsi14"), ret5=g("ret_5d"), ret1=g("ret_1d"),
                          c50=g("close_vs_sma50"), c200=g("close_vs_sma200"), atr_pct=g("atr14_pct"))
        except Exception:
            pass
    return ctx

def holdings(con) -> set:
    """Stocks you hold: config/holdings.yaml + open paper ledger positions + Alpaca paper positions."""
    s = set()
    f = ROOT / "config/holdings.yaml"
    if f.exists(): s |= set((yaml.safe_load(f.read_text()) or {}).get("tickers") or [])
    try:
        s |= {r[0] for r in con.execute("SELECT ticker FROM paper_signals WHERE status IN ('open','pending')").fetchall()}
    except Exception: pass
    try:
        from ..broker import AlpacaPaper
        s |= {x["symbol"] for x in AlpacaPaper().positions()}
    except Exception: pass
    return s

# ----------------------------------------------------------------------------- message
def _short(s, n=70): s = (s or "").strip().rstrip("."); return s if len(s) <= n else s[:n - 1] + "…"

GAP_SHOW_PCT = 0.5   # show the live price under a BUY idea when it differs from the last close by at least this much (display only)

def add_live_price(buys: list[dict], quotes: dict) -> None:
    """Attach the live price and its % gap vs the close the idea was priced on. Display only: never changes score, filters or levels."""
    for b in buys:
        q = quotes.get(b["ticker"]) or {}; last = q.get("last")
        if last and last == last and b.get("price"):
            b["now"] = float(last); b["gap_pct"] = 100 * (float(last) / b["price"] - 1)

def format_message(kind: str, when: str, market: dict, ideas: dict, stats: dict | None = None, macro: str | None = None) -> str:
    head = {"pre_open": "🌅 AGENT PRE-OPEN", "hourly": "🧠 AGENT", "post_close": "📊 AGENT CLOSE"}[kind] + f" {when}"
    mk = [x for x in (f"SPY {market['spy']:+.1f}%" if market.get("spy") is not None else None,
                      f"VIX {market['vix']:.1f}" if market.get("vix") is not None else None, market.get("regime")) if x]
    L = [head + (" · " + " · ".join(mk) if mk else "")]
    if ideas["buy"]:
        L.append("BUY ideas:")
        for b in ideas["buy"]:
            L.append(f" ▸ {b['ticker']} ${b['price']:.2f} — {_short(b['reason'])} [{b['event']}, score {b['score']:.2f}]")
            L.append(f"    ~{b['shares']} sh, stop {b['stop']:.2f}, target {b['target']:.2f}")
            g = b.get("gap_pct")
            if g is not None and abs(g) >= GAP_SHOW_PCT:       # display only: levels above are NOT recalculated
                L.append(f"    ⚡ now ${b['now']:.2f} ({g:+.1f}% vs the ${b['price']:.2f} close above)")
            if b.get("risk"): L.append(f"    ⚠ risk: {b['risk']}")
        L.append("⏳ Plan: exit at the stop or the target, otherwise sell on the 10th trading day after you buy.")
    else:
        L.append("BUY: no idea passed all checks")
    if not ideas["buy"] and ideas.get("near") and kind != "hourly":
        L.append("Closest candidates (rejected, research only):")
        for x in ideas["near"]:
            L.append(f" · {x['ticker']} {x['event']} {x['score']:.2f} — {x['why']}")
    for w in ideas["watch"]:
        L.append(f"👀 WATCH {w['ticker']} — {_short(w['reason'])} (second model did not confirm)")
    for s in ideas["sell"]:
        L.append(f"🔻 SELL-REVIEW {s['ticker']} — {_short(s['reason'])} [{s['event']}]")
    for u in ideas["update"]:
        L.append(f"ℹ UPDATE {u['ticker']} — {_short(u['reason'])} [{u['event']}]")
    if macro: L.append(f"Macro: {macro}")
    if stats and kind != "hourly":
        L.append(f"Read {stats.get('flash_docs', 0)} new items, {stats.get('flash_catalysts', 0)} catalysts, "
                 f"{stats.get('pro_docs', 0)} double-checked.")
    L.append("Unproven news-based ideas, paper-tested only. Not advice.")
    return "\n".join(L)

def signature(ideas: dict) -> str:
    import hashlib
    key = "|".join(sorted(f"{k}:{x['ticker']}" for k in ("buy", "watch", "sell", "update") for x in ideas[k]))
    return hashlib.sha1(key.encode()).hexdigest() if key else ""


def params_hash() -> str:
    """Fingerprint of every frozen number + prompt version. Logged with each idea: a change = a different test."""
    import hashlib, json
    p = Params()
    blob = json.dumps(dict(sign=SIGN, ev=EVENT_W, hl=HALF_LIFE_H, lb=LOOKBACK_H, mag=MIN_MAG, sc=MIN_SCORE, cap=SCORE_CAP,
                           buy=MAX_BUY, rep=REPEAT_DAYS, rsi=RSI_MAX, r5=RET5_MAX, r1=(RET1_MIN, RET1_MAX), st=STALE_DAYS,
                           bo=(BLACKOUT_DAYS, EARNINGS_GAP_DAYS), sec=SECOND_EVENT_W, pv=cat.PROMPT_VERSION,
                           models=llm.CFG["models"], params=(p.risk_pct, p.max_pos_pct, p.atr_stop, p.atr_target,
                                                            p.min_price, p.min_dollar_vol)), sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:12]

# ----------------------------------------------------------------------------- informational Pro notes (never change which ideas are sent)
def _doc_text(con, doc_id) -> str:
    r = con.execute("""SELECT d.title, d.summary, b.body FROM documents d LEFT JOIN doc_bodies b USING (doc_id)
                       WHERE d.doc_id=?""", [doc_id]).fetchone()
    return "" if not r else f"{r[0]}. {r[1] or ''} {(r[2] or '')[:1500]}"

def critic(con, idea: dict, notify=None) -> str:
    """Pro, skeptical: the most likely way this particular trade fails. One short line; informational only."""
    return critic_review(con, idea, notify)["risk"]

CRITIC_VERSION = "c2"

def critic_review(con, idea: dict, notify=None) -> dict:
    """The critic agent (plan 4.6), one Pro call: the main risk plus a verdict. Shadow mode: the verdict is recorded and
    measured (agent/critic_eval.py) but never changes which ideas are sent or bought, until the rule in the pre-registration
    (amendment 2026-12-28) says otherwise and the user approves."""
    import json
    msgs = [{"role": "system", "content": "You are a skeptical risk analyst. Given a news item and a proposed swing trade, name the single "
             "most likely way it fails (what the market may already know, a hidden negative, a timing risk). Use only the text. "
             "Then give a verdict: 'reject' ONLY if the text itself gives a concrete reason this trade is likely to lose within "
             "10 trading days (for example the good news is already in the price, a cut or a loss is buried in it, new shares "
             "are being sold, a deal price is below the market price); otherwise 'pass'. "
             'Reply JSON only: {"risk": "<one sentence, at most 22 words>", "verdict": "pass" or "reject", '
             '"why": "<the concrete reason if reject, else empty>"}'},
            {"role": "user", "content": f"Trade: BUY {idea['ticker']} at about {idea['price']:.2f}, stop {idea['stop']:.2f}, "
             f"target {idea['target']:.2f}, 10 trading days.\nNews: {_doc_text(con, idea.get('doc_id'))[:2500]}"}]
    try:
        r = llm.chat(con, "deep", msgs, "agent_critic", max_tokens=220, thinking=False, notify=notify)
        j = json.loads(r["text"]); v = str(j.get("verdict", "")).lower()
        return dict(risk=str(j.get("risk", ""))[:160], verdict=v if v in ("pass", "reject") else "none", why=str(j.get("why", ""))[:200])
    except Exception:
        return dict(risk="", verdict="none", why="")

def macro_note(con, notify=None) -> str:
    """Pro: two plain sentences on today's macro backdrop from the last day's headlines and FRED. Informational only."""
    from .. import live
    h = [r[0] for r in con.execute("""SELECT title FROM documents WHERE source IN ('cnbc_top','mw_top','fed_press') AND dup_group=doc_id
          AND published_at >= now()::TIMESTAMP - to_hours(24) ORDER BY published_at DESC LIMIT 14""").fetchall()]
    m = live._macro(con); facts = "; ".join(f"{k} {v[0]:.2f}" for k, v in m.items())
    if not h: return ""
    msgs = [{"role": "system", "content": "Summarize the US macro/market backdrop in at most 30 words (rates, inflation, Fed, "
             "risk appetite). Facts only from the text. No predictions, no advice. Plain text."},
            {"role": "user", "content": f"Latest macro data: {facts}\nHeadlines:\n- " + "\n- ".join(h)}]
    try:
        return llm.chat(con, "deep", msgs, "agent_macro", max_tokens=140, json_mode=False, thinking=False, notify=notify)["text"].strip()[:220]
    except Exception:
        return ""
