"""Build reports/dashboard.html: live status + the V2 plan (dashboard/plan.yaml), one self-contained page.
    .venv/bin/python scripts/build_dashboard.py
Reads a COPY of the database, so it never blocks the scheduler. Sends nothing and places no orders.
Shows real paper-account profit. The per-idea forward score stays hidden until 60 ideas (pre-registration)."""
import collections, json, re, shutil, sys, tempfile
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import duckdb, exchange_calendars as xc, pandas as pd, yaml
ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "src"))
from market_agent.agent.forward import ERROR_IDEAS

FAST_RUNS = 13 * 4                       # scheduler: minutes 10,25,40,55 of hours 7-19 ET
TEST_START, NEED = "2026-11-16", 60
ASSETS = [("QQQ", "נאסד״ק 100"), ("MDY", "מניות בינוניות"), ("IWM", "מניות קטנות"), ("EFA", "שווקים מפותחים"),
          ("EEM", "שווקים מתעוררים"), ("IEF", "אג״ח ממשלתי 7–10"), ("TLT", "אג״ח ממשלתי ארוך"), ("HYG", "אג״ח קונצרני בסיכון"),
          ("GLD", "זהב"), ("DBC", "סחורות"), ("VNQ", "נדל״ן")]

def uptime(sessions):
    n = collections.Counter()
    for l in open(ROOT / "logs/scheduler.out", errors="replace"):
        m = re.match(r"(\d{4}-\d\d-\d\d) \d\d:\d\d:\d\d ET \| sec_fast: exit 0", l)
        if m: n[m[1]] += 1
    return [dict(d=s, n=n[s]) for s in sessions]

def assets():
    import yfinance as yf
    px = yf.download([a for a, _ in ASSETS], period="2y", auto_adjust=False, progress=False)   # trend on the traded price, 12-month return with dividends
    out = []
    for t, name in ASSETS:
        s, r = px["Close"][t].dropna(), px["Adj Close"][t].dropna()
        if len(s) < 253: continue
        out.append(dict(t=t, name=name, gap=float(s.iloc[-1] / s.rolling(200).mean().iloc[-1] - 1), y=float(r.iloc[-1] / r.iloc[-253] - 1), d=str(s.index[-1].date())))
    return out

def account(spy):
    """Paper account: what is invested, profit per ticker (all fills + open positions) and SPY over the same days."""
    from market_agent.broker import AlpacaPaper
    b = AlpacaPaper(); a = b.account(); pnl = collections.defaultdict(float); first = None
    for f in b.fills():
        pnl[f["symbol"]] += (1 if f["side"] != "buy" else -1) * float(f["qty"]) * float(f["price"]); first = min(first or f["transaction_time"], f["transaction_time"])
    pos = [dict(t=p["symbol"], v=float(p["market_value"])) for p in b.positions()]
    for p in pos: pnl[p["t"]] += p["v"]
    base = spy[spy.d.astype(str) < first[:10]].c.iloc[-1] if first else None
    return dict(equity=float(a["equity"]), cash=float(a["cash"]), pos=pos, since=first[:10] if first else None, start=100_000,
                pnl=sorted(pnl.items(), key=lambda x: -x[1]), spy=float(spy.c.iloc[-1] / base - 1) if first else None)

def main():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "ro.duckdb"; shutil.copy(ROOT / "data/market.duckdb", db)
        con = duckdb.connect(str(db), read_only=True); q = lambda s, a=None: con.execute(s, a or []).fetchall()
        spy = pd.DataFrame(q("SELECT trade_date, adj_close FROM prices_latest WHERE ticker='SPY' ORDER BY 1"), columns=["d", "c"])
        spy["a"] = spy.c.rolling(200).mean(); s = spy.tail(180)
        ideas = q("SELECT ticker, CAST(sent_at AS DATE) FROM agent_ideas ORDER BY sent_at")
        since = [TEST_START]
        funnel = [("פריטים שנאספו", q("SELECT count(*) FROM documents WHERE ingested_at>=?", since)[0][0]),
                  ("נקראו על ידי AI", q("SELECT count(DISTINCT doc_id) FROM catalyst_runs WHERE ts>=? AND model LIKE '%flash%'", since)[0][0]),
                  ("נמצא בהם אירוע", q("SELECT count(DISTINCT doc_id) FROM catalyst_runs WHERE ts>=? AND model LIKE '%flash%' AND n_valid>0", since)[0][0]),
                  ("אירוע חיובי וחזק, אושר", q("SELECT count(DISTINCT doc_id) FROM catalysts WHERE extracted_at>=? AND model LIKE '%pro%' AND direction='positive' AND magnitude>=3", since)[0][0]),
                  ("רעיונות קנייה", len(ideas))]
        spend = [(str(d), float(v)) for d, v in q("SELECT day, sum(cost_usd) FROM llm_usage WHERE NOT cached GROUP BY 1 ORDER BY 1 DESC LIMIT 10")]
        con.close()
    now = datetime.now(ZoneInfo("America/New_York")); cal = xc.get_calendar("XNYS")
    ses = [str(d.date()) for d in cal.sessions_in_range(TEST_START, str(now.date())) if d.date() < now.date()]
    try: acc = account(spy)
    except Exception as e: acc = None; print("paper account unavailable:", type(e).__name__)
    held = {t for t, _ in acc["pnl"]} if acc else set()
    errors = sum((t, str(d)) in ERROR_IDEAS for t, d in ideas)
    data = dict(built=datetime.now().strftime("%d/%m/%Y %H:%M"), account=acc, bought=sorted({t for t, _ in ideas} & held), need=NEED, ideas=len(ideas), errors=errors,
                last_idea=str(ideas[-1][1]) if ideas else None, runs_max=FAST_RUNS, uptime=uptime(ses), funnel=funnel, spend=spend,
                spy=[dict(d=str(r.d)[:10], c=round(r.c, 2), a=round(r.a, 2)) for r in s.itertuples()], assets=assets(),
                plan=yaml.safe_load(open(ROOT / "dashboard/plan.yaml")))
    js = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    for w in ("8-K", "/send-to-project"): js = js.replace("\u200e" + w, w).replace(w, "\u2066" + w + "\u2069")     # keep left-to-right terms intact in Hebrew text
    out = ROOT / "reports/dashboard.html"; out.parent.mkdir(exist_ok=True)
    out.write_text((ROOT / "dashboard/template.html").read_text().replace("/*DATA*/null", js)); print("written", out)
    print({k: data[k] for k in ("account", "bought", "ideas", "errors", "funnel", "assets")})


def tracker():
    """docs/PLAN.md: the task tracker, generated from dashboard/plan.yaml (edit the YAML, then rebuild)."""
    P = yaml.safe_load(open(ROOT / "dashboard/plan.yaml")); T = [t for g in P["todo"] for t in g["tasks"]]
    n = collections.Counter(t["status"] for t in T)
    out = ["# תוכנית העבודה ומעקב משימות", "", "> נוצר אוטומטית מ-`dashboard/plan.yaml` על ידי `scripts/build_dashboard.py`. לא לערוך ידנית.", "",
           f"**{len(T)} משימות:** " + ", ".join(f"{k} {v}" for k, v in n.items()), "", "סטטוס: ☐ לא התחיל · ◐ בעבודה · ☑ בוצע", ""]
    for g in P["todo"]:
        out += [f"## {g['name']}", "", g["goal"], "", "| | # | משימה | מי | סיימנו כש | בסיס |", "|---|---|---|---|---|---|"]
        out += [f"| {dict(בוצע='☑', בעבודה='◐').get(t['status'], '☐')} | {t['id']} | **{t['t']}**<br>{t['d']} | {t['who']} | {t['done_when']} | {t['e']} |" for t in g["tasks"]]
        out.append("")
    out += ["## כלל עצירה", "", P["exit_rule"], ""]
    (ROOT / "docs/PLAN.md").write_text("\n".join(out)); print("written docs/PLAN.md")

if __name__ == "__main__": main(); tracker()
