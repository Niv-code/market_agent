"""Friday health check sent to Telegram: uptime gaps, ingestion, LLM spend, Flash/Pro confirmation rate, forward-test status.
    .venv/bin/python scripts/weekly_check.py [--no-send]
Looks for bugs and data problems only; never tune the agent on forward results (see the pre-registration)."""
import argparse
import pandas as pd, exchange_calendars as xc
from market_agent.db import connect
from market_agent import llm, notify as n
from market_agent.agent import advisor as adv, forward as fw

ap = argparse.ArgumentParser(); ap.add_argument("--no-send", action="store_true"); a = ap.parse_args()
con = connect(); fw.ensure_tables(con)
now = pd.Timestamp.now(tz="America/New_York"); L = [f"📋 WEEKLY CHECK {now:%a %m/%d}"]

# 1) uptime: market hours (9:30-16:00 ET) in the last 7 days with no successful text ingestion
cal = xc.get_calendar("XNYS"); days = cal.sessions_in_range((now - pd.Timedelta(days=7)).date(), now.date()).tz_localize(None)
runs = con.execute("""SELECT started_at FROM ingest_log WHERE job IN ('text:sec_8-K','text:sec_fast') AND status='ok'
                      AND started_at >= now()::TIMESTAMP - to_days(8)""").df()
ts = pd.to_datetime(runs.started_at).dt.tz_localize("UTC").dt.tz_convert("America/New_York") if len(runs) else pd.Series([], dtype="datetime64[ns, America/New_York]")
hours = [(d + pd.Timedelta(hours=h)) for d in days for h in range(10, 16) if d + pd.Timedelta(hours=h + 1) <= now.tz_localize(None)]
missed = [h for h in hours if not ((ts.dt.tz_localize(None) >= h) & (ts.dt.tz_localize(None) < h + pd.Timedelta(hours=1))).any()]
L.append(f"Uptime: {len(hours) - len(missed)}/{len(hours)} market hours covered" + (f" · missed: {', '.join(f'{m:%a %H}h' for m in missed[:6])}" if missed else " ✓"))

# 2) LLM spend and Flash/Pro agreement
spent = con.execute("SELECT coalesce(sum(cost_usd),0), count(*) FROM llm_usage WHERE ts >= now()::TIMESTAMP - to_days(7)").fetchone()
L.append(f"LLM: ${spent[0]:.2f} over 7 days ({spent[1]} calls), cap ${llm.CFG['daily_cap_usd']:.2f}/day")
df = adv.load_catalysts(con, hours=24 * 7); df = df[(df.direction != "neutral") & (df.magnitude >= 2) & (df.pro_ran > 0)]
if len(df):
    rate = (df.pro_agrees > 0).mean(); L.append(f"Pro confirms {100*rate:.0f}% of Flash catalysts" + (" ⚠ unusual, check feeds/models" if rate < .25 or rate > .95 else ""))

# 3) ideas and forward test
ideas = con.execute("SELECT * FROM agent_ideas ORDER BY sent_at").df()
wk = int((pd.to_datetime(ideas.sent_at) >= pd.Timestamp.utcnow().tz_localize(None) - pd.Timedelta(days=7)).sum()) if len(ideas) else 0
L.append(f"BUY ideas: {wk} this week, {len(ideas)} total (pass test needs {fw.MIN_IDEAS}+ over {fw.MIN_WEEKS}+ weeks)")
if len(ideas):
    from market_agent import features as ft
    P = ft.load_prices(con); sector = ft.load_sector_map(con)
    o = fw.evaluate(ideas, P["C"], [t for t in P["C"].columns if t in sector])
    if "mean_net" in o: L.append(f"Forward so far ({o['n_mature']} mature): mean {100*o['mean_net']:+.2f}%/10d net, hit {100*o['hit_rate']:.0f}% — {o['verdict']}")
    hs = ideas.params_hash.dropna().unique()
    if len(hs) > 1: L.append(f"⚠ {len(hs)} different parameter sets used: separate tests")
msg = "\n".join(L); print(msg)
if not a.no_send: print("sent" if n.tg_send(msg) else "send failed")
