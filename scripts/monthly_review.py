"""Monthly review (plan task 4.7): what made money, what lost, what was tested, what closed, and what is next.
    .venv/bin/python scripts/monthly_review.py --month 2026-12 [--no-send]
The scheduler runs it after the close of the first trading day of each month, for the month that ended.
Writes reports/monthly/<month>.md, records it on the agents' board, and sends a short version (Telegram + app)."""
import argparse, re
from datetime import date
from pathlib import Path
import pandas as pd, yaml
from market_agent import agents, notify as n
from market_agent.broker import AlpacaPaper
from market_agent.db import connect
from market_agent.trading import executor as ex, report as rp, strategies

ROOT = Path(__file__).resolve().parents[1]
SLEEVE_HE = {**rp.SLEEVE_HE, **{k: s.name for k, s in strategies.REGISTRY.items()}}

def month_bounds(m: str):
    a = pd.Period(m, "M"); return a.start_time.date(), a.end_time.date()

def account_month(b, m, dead_value: float = 0.0):
    """Account value at the start and end of the month (Alpaca's daily history). Alpaca drops a stuck position (AES) from
    that history on one day; that day's fall is not a trading loss, so it is shown apart: a one-day fall within 15% of the
    stuck positions' value is taken as that drop."""
    lo, hi = month_bounds(m)
    h = b.portfolio_history(str(lo - pd.Timedelta(days=7)), str(hi))
    s = pd.Series(h["equity"], index=pd.to_datetime(h["timestamp"], unit="s").normalize()).dropna()
    s = s[~s.index.duplicated(keep="last")]
    before, inside = s[s.index < pd.Timestamp(lo)], s[(s.index >= pd.Timestamp(lo)) & (s.index <= pd.Timestamp(hi))]
    if inside.empty: return None
    start = float(before.iloc[-1] if len(before) else inside.iloc[0]); end = float(inside.iloc[-1])
    d = pd.concat([pd.Series([start]), inside]).diff().iloc[1:]; d.index = inside.index
    dropped, day = 0.0, None
    if dead_value > 0 and len(d) and abs(d.min() + dead_value) <= 0.15 * dead_value:
        dropped, day = dead_value, d.idxmin().date()
    return dict(start=start, end=end, change=end - start, dead_drop=dropped, dead_day=day, trading=end - start + dropped)

def sleeve_month(m):
    """Profit per part this month, from the daily snapshots on the board (first and last of the month)."""
    lo, hi = month_bounds(m)
    rows = [r for r in agents.read("account", "sleeves") if str(lo) <= r["key"] <= str(hi)]
    if len(rows) < 1: return {}
    first, last = rows[0]["pnl"], rows[-1]["pnl"]
    prev = [r for r in agents.read("account", "sleeves") if r["key"] < str(lo)]
    base = prev[-1]["pnl"] if prev else {k: 0.0 for k in last}
    return {k: last.get(k, 0.0) - base.get(k, 0.0) for k in last if k != "cash"}

def pipeline_month(m):
    rows = [l for l in (ROOT / "docs/PIPELINE.md").read_text().splitlines() if l.startswith(f"| {m} |")]
    eng = [l for l in (ROOT / "docs/PRE_REGISTRATION_engine.md").read_text().splitlines()
           if re.match(rf"\| E\d+ \| {m}", l)]
    cand = yaml.safe_load((ROOT / "config/candidates.yaml").read_text())["candidates"]
    nxt = next((c for c in sorted(cand, key=lambda c: str(c["month"])) if c["status"] == "waiting"), None)
    return rows, eng, nxt

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--month", default=str(pd.Period(date.today(), "M") - 1)); ap.add_argument("--no-send", action="store_true")
    a = ap.parse_args(); m = a.month; lo, hi = month_bounds(m)
    b = AlpacaPaper(); st = ex.load_state(); con = connect()
    pos = b.positions(); dead = ex.dead_symbols(b, pos)
    acct = account_month(b, m, sum(float(p["market_value"]) for p in pos if p["symbol"] in dead)); by_sleeve = sleeve_month(m)
    trades = con.execute("""SELECT sleeve, count(*), sum(CASE WHEN side='buy' THEN usd ELSE 0 END), sum(CASE WHEN side='sell' THEN usd ELSE 0 END)
                            FROM trade_log WHERE status<>'failed' AND ts >= ? AND ts < ? + INTERVAL 1 DAY GROUP BY 1 ORDER BY 1""",
                         [lo, hi]).fetchall() if con.execute("SELECT count(*) FROM information_schema.tables WHERE table_name='trade_log'").fetchall()[0][0] else []
    ideas = con.execute("SELECT count(*) FROM agent_ideas WHERE sent_at >= ? AND sent_at < ? + INTERVAL 1 DAY", [lo, hi]).fetchall()[0][0]
    rows, eng, nxt = pipeline_month(m)
    alloc = agents.read("allocator", "decision", key=str(pd.Period(m, "M") + 1))
    from market_agent.agent import critic_eval, forward as fw
    from market_agent import features as ft
    allideas = fw.drop_errors(con.execute("SELECT * FROM agent_ideas").df())
    crit = critic_eval.evaluate(allideas, ft.load_prices(con)["C"], agents.read("critic", "verdict")) if len(allideas) else None

    L = [f"# סקירה חודשית: {m}", ""]
    if not acct: L += ["## כסף", "- אין נתוני חשבון לחודש הזה"]
    else:
        L += ["## כסף", f"- רווח/הפסד מהמסחר החודש: **{rp.sgn(acct['trading'])}** ({acct['trading'] / acct['start']:+.2%})"]
        if acct["dead_drop"]:
            L.append(f"- בנוסף, ב-{acct['dead_day']} Alpaca הוציאה מערך החשבון מניות תקועות ({', '.join(sorted(dead))}, "
                     f"{rp.usd(acct['dead_drop'])}): מיזוג שחשבון הדמו לא משלים. זה לא הפסד מסחר")
        L.append(f"- ערך החשבון לפי Alpaca: {rp.usd(acct['start'])} ← {rp.usd(acct['end'])}")
    for k, v in by_sleeve.items():
        if abs(v) >= 1: L.append(f"- {SLEEVE_HE.get(k, k)}: {rp.sgn(v)}")
    if st.get("pnl"): L.append("- מאז תחילת המסחר האוטומטי: " + ", ".join(f"{SLEEVE_HE.get(k, k)} {rp.sgn(v)}" for k, v in st["pnl"].items() if k != "cash" and abs(v) >= 1))
    L += ["", "## עסקאות"] + ([f"- {SLEEVE_HE.get(s, s)}: {c} עסקאות, קניות {rp.usd(bu or 0)}, מכירות {rp.usd(se or 0)}" for s, c, bu, se in trades]
                             or ["- לא היו עסקאות אוטומטיות"])
    L.append(f"- רעיונות קנייה שהסוכן שלח: {ideas}")
    L += ["", "## מה נבדק"] + ([f"- צינור: {r}" for r in rows] + [f"- מנוע השווקים: {r}" for r in eng] or ["- לא נבדק מקור חדש החודש ⚠️"])
    L += ["", "## מנהל התיק"]
    L += [f"- {t}" for t in (alloc[0]["notes"] + alloc[0]["ask_user"])] if alloc else ["- ההחלטה לחודש הבא תתקבל במחזור המסחר הראשון שלו"]
    L += ["", "## הסוכן המבקר"]
    if crit: L.append(f"- {crit['matured']} רעיונות שהסתיימו עם פסיקה ({crit['rejected']} נפסלו). {crit['decision']}"
                      + (f". פער: {crit['gap']:+.2%}" if crit.get("gap") is not None else ""))
    else: L.append("- אין עדיין רעיונות עם פסיקה")
    L += ["", "## החודש הבא", f"- בדיקה בצינור: {nxt['id']}, {nxt['name']}" if nxt else "- אין מועמד שממתין: צריך להוסיף מועמדים ל-config/candidates.yaml ⚠️"]
    text = "\n".join(L) + "\n"
    out = ROOT / f"reports/monthly/{m}.md"; out.parent.mkdir(parents=True, exist_ok=True); out.write_text(text)
    agents.write("review", "month", dict(month=m, text=text, account=acct, sleeves=by_sleeve), key=m)
    short = "\n".join(l.replace("## ", "▪ ").replace("# ", "🗓 ") for l in L if l and not l.startswith("- צינור: |"))
    print(text)
    if not a.no_send: n.tg_send(short[:3500])

if __name__ == "__main__": main()
