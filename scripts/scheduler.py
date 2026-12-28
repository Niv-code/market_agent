"""Always-on scheduler (America/New_York, NYSE calendar). Start it once and leave it running:
    nohup .venv/bin/python scripts/scheduler.py >> logs/scheduler.log 2>&1 &
    .venv/bin/python scripts/scheduler.py --show          # print the schedule and exit
    .venv/bin/python scripts/scheduler.py --once hourly   # run one job now (ignores market hours), then exit
Missed pre-open / close runs (PC asleep) are reported once, with your positions, as soon as it is awake again.
Jobs:  08:30 pre-open | 09:30,10:30,...,15:30 + 16:00 hourly scan | 16:35 post-close | every 15 min 07:10-19:55 SEC fast path + agent | Fri 17:00 weekly check.  Trading days only.
"""
import argparse, subprocess, sys, threading, time, traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd, exchange_calendars as xc
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from market_agent import catchup as cu

ROOT = Path(__file__).resolve().parents[1]; PY = str(ROOT / ".venv/bin/python"); ET = ZoneInfo("America/New_York")
cal = xc.get_calendar("XNYS"); lock = threading.Lock()
STATE = ROOT / "data/job_state.json"
_price_alert_day = [None]; _next_catchup = [0.0]

def log(m): print(f"{datetime.now(ET):%Y-%m-%d %H:%M:%S} ET | {m}", flush=True)

def alert(text):
    try:
        from market_agent import notify
        if not notify.tg_send(text): log(f"could not send alert: {text[:90]}")      # tg_send already retried for ~1 minute
    except Exception as e: log(f"could not send alert: {type(e).__name__}")           # never log the text of e: it can hold the token

def sh(args, label, timeout=1500):
    log(f"{label}: start")
    r = subprocess.run([PY, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-12:])
    log(f"{label}: exit {r.returncode}\n{tail}")
    return r.returncode == 0

def first_session_of_month(now: datetime) -> bool:
    """True on the first NYSE trading day of the month: the monthly review runs after its close, for the month before."""
    import exchange_calendars as xc, pandas as pd
    cal = xc.get_calendar("XNYS"); d = pd.Timestamp(now.date())
    s = cal.sessions_in_range(d.replace(day=1), d + pd.Timedelta(days=1)).tz_localize(None)
    return len(s) > 0 and s[0] == d

def in_session(now: datetime, until_close=True) -> bool:
    d = pd.Timestamp(now.date())
    if not cal.is_session(d): return False
    if until_close:                                  # early-close days (e.g. day after Thanksgiving)
        close = cal.session_close(d).tz_convert(ET)
        return pd.Timestamp(now) <= close + pd.Timedelta(minutes=5)
    return True

def fresh_prices():
    """If a close run was missed the database is behind; load the prices before the agent reads them. Alerts once a day."""
    if not sh(["scripts/refresh_prices.py"], "price check", timeout=900) and _price_alert_day[0] != datetime.now(ET).date():
        _price_alert_day[0] = datetime.now(ET).date()
        alert("⚠ Scheduler: daily prices are still out of date; today's levels and ideas may use old closes.")

def catch_up():
    """One message when the pre-open or close run was missed. Runs only when no job is running."""
    if time.time() < _next_catchup[0] or not lock.acquire(blocking=False): return
    try:
        now = datetime.now(ET); missed = cu.missed_runs(cal, now, cu.load(STATE))
        if not missed: return
        _next_catchup[0] = time.time() + 600                      # if sending fails, try again in 10 minutes
        log(f"missed runs: {missed}")
        fresh_prices()
        d = pd.Timestamp(now.date())
        is_open = cal.is_session(d) and cal.session_open(d) <= pd.Timestamp(now) <= cal.session_close(d)
        if sh(["scripts/notify_run.py", "--kind", "hourly", "--note", cu.note(missed, is_open)], "catch-up message", timeout=600):
            cu.mark_reported(STATE, missed)
    except Exception:
        log(traceback.format_exc())
    finally:
        lock.release()

def job(kind, force=False):
    def run():
        now = datetime.now(ET)
        if not force and not in_session(now, until_close=(kind == "hourly")): log(f"{kind}: not a trading session, skipped"); return
        with lock:
            try:
                if kind in ("fast", "pre_open", "hourly"): fresh_prices()
                if kind == "weekly":
                    if not sh(["scripts/weekly_check.py"], "weekly check"): alert("⚠ Scheduler: weekly check failed.")
                    sh(["scripts/trade_run.py", "--mode", "weekly"], "trade weekly")
                    return
                if kind == "fast":                       # SEC 8-Ks + press-release text, then the agent reads them (incl. after-hours earnings)
                    if sh(["scripts/sec_fast.py"], "sec_fast", timeout=900):
                        if not sh(["scripts/agent_run.py", "--kind", "hourly"], "agent fast", timeout=2400): alert("⚠ Scheduler: agent fast step failed.")
                        # open positions (stop / target / +2 ATR advice) every 15 min in regular hours; it only sends when something is new
                        if 9.5 <= now.hour + now.minute / 60 <= 16 and not sh(["scripts/notify_run.py", "--kind", "hourly"], "notify fast"):
                            alert("⚠ Scheduler: position check (fast) failed.")
                        if 9.5 <= now.hour + now.minute / 60 < 16 and not sh(["scripts/trade_run.py", "--mode", "cycle"], "trade cycle", timeout=900):
                            alert("⚠️ מחזור המסחר האוטומטי נכשל. פרטים בלוג.")
                    else: alert("⚠ Scheduler: SEC fast poll failed.")
                    return
                if kind == "pre_open":
                    ok = sh(["scripts/ingest_text.py"], "ingest(full)") and sh(["scripts/daily_run.py", "--mode", "pre_open", "--no-refresh"], "pre_open report")
                elif kind == "hourly":
                    ok = sh(["scripts/ingest_text.py", "--no-yahoo"], "ingest(light)")
                else:
                    ok = sh(["scripts/daily_run.py", "--mode", "post_close"], "post_close pipeline")
                if ok:                                   # step 4 agent: its own message; a failure alerts but never blocks the main report
                    if not sh(["scripts/agent_run.py", "--kind", kind], f"agent {kind}", timeout=2400):
                        alert(f"⚠ Scheduler: agent '{kind}' step failed (main report unaffected). See logs/scheduler.log.")
                if ok: ok = sh(["scripts/notify_run.py", "--kind", kind], f"notify {kind}")
                if not ok: alert(f"⚠ Scheduler: '{kind}' job FAILED. Check logs/scheduler.log on your PC.")
                if kind == "post_close":
                    if not sh(["scripts/trade_run.py", "--mode", "report"], "trade report"): alert("⚠️ הסיכום היומי של החשבון נכשל.")
                    if not sh(["scripts/backup_db.py"], "backup", timeout=600): alert("⚠️ הגיבוי היומי של מסד הנתונים נכשל.")
                    if first_session_of_month(now) and not sh(["scripts/monthly_review.py"], "monthly review", timeout=900):
                        alert("⚠️ הסקירה החודשית נכשלה.")
                if kind in ("pre_open", "post_close"): sh(["scripts/build_dashboard.py"], "dashboard", timeout=300)
                if kind in cu.RUNS: cu.mark_done(STATE, kind, str(now.date()))       # it ran (a failure was already alerted)
            except Exception:
                log(traceback.format_exc()); alert(f"⚠ Scheduler: '{kind}' crashed: {traceback.format_exc().splitlines()[-1][:200]}")
    return run

ap = argparse.ArgumentParser(); ap.add_argument("--show", action="store_true"); ap.add_argument("--once", choices=["pre_open", "hourly", "post_close", "fast", "weekly"])
a = ap.parse_args()
import os
if (ROOT / "data/MOVED_TO_SERVER").exists() and not os.environ.get("INVOCATION_ID") and not a.show:   # systemd (the server) sets INVOCATION_ID
    sys.exit("data/MOVED_TO_SERVER exists: the system runs on the server, not on this machine")
if a.once: job(a.once, force=True)(); sys.exit(0)

sched = BlockingScheduler(timezone=ET)
_last_tick = [time.time()]

def tick():
    """Wakes the scheduler every 45 s. APScheduler's own wait uses a clock that STOPS while the PC sleeps, so without this it
    would keep sleeping long after the PC wakes and silently miss jobs. Also reports any gap that overlapped a market day."""
    now = time.time(); gap = now - _last_tick[0]; _last_tick[0] = now
    if gap > 300:
        t1 = datetime.fromtimestamp(now, ET); t0 = datetime.fromtimestamp(now - gap, ET)
        log(f"gap of {gap/60:.0f} min detected (PC asleep or offline): {t0:%a %H:%M} -> {t1:%a %H:%M} ET")
        if cal.is_session(pd.Timestamp(t1.date())) or cal.is_session(pd.Timestamp(t0.date())):
            alert(f"⚠ Scheduler was frozen {gap/60:.0f} min ({t0:%a %H:%M} to {t1:%a %H:%M} ET), probably the PC slept or the lid was closed. "
                  f"Jobs in that window were skipped.")
    threading.Thread(target=catch_up, daemon=True).start()   # in its own thread, so a slow send never delays gap detection
    threading.Thread(target=side_tasks, daemon=True).start()

_last_ping = [0.0]; _tr = []
def side_tasks():
    """Telegram commands (מצב / עצור / המשך) and the external heartbeat. Neither touches the database."""
    try:
        from market_agent.trading import commands
        from market_agent import notify
        if not _tr:
            import importlib.util
            spec = importlib.util.spec_from_file_location("trade_run", ROOT / "scripts/trade_run.py"); m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m); _tr.append(m)
        commands.poll(_tr[0].status_text, notify.tg_send)
    except Exception as e: log(f"telegram commands: {type(e).__name__}")
    url = __import__("market_agent.env", fromlist=["get"]).get("HEALTHCHECK_URL")
    if url and time.time() - _last_ping[0] > 300:
        try: __import__("requests").get(url, timeout=10); _last_ping[0] = time.time()
        except Exception: pass

opts = dict(coalesce=True, max_instances=1, misfire_grace_time=1800)
sched.add_job(job("pre_open"), CronTrigger(day_of_week="mon-fri", hour=8, minute=30, timezone=ET), id="pre_open", **opts)
sched.add_job(job("hourly"), CronTrigger(day_of_week="mon-fri", hour="9-15", minute=30, timezone=ET), id="hourly_half", **opts)
sched.add_job(job("hourly"), CronTrigger(day_of_week="mon-fri", hour=16, minute=0, timezone=ET), id="hourly_close", **opts)
sched.add_job(job("post_close"), CronTrigger(day_of_week="mon-fri", hour=16, minute=35, timezone=ET), id="post_close", **opts)
sched.add_job(tick, "interval", seconds=45, id="tick", coalesce=True, max_instances=1, misfire_grace_time=60)
sched.add_job(job("fast"), CronTrigger(day_of_week="mon-fri", hour="7-19", minute="10,25,40,55", timezone=ET), id="fast", **opts)
sched.add_job(job("weekly"), CronTrigger(day_of_week="fri", hour=17, minute=0, timezone=ET), id="weekly", **opts)
if a.show:
    sched.start(paused=True) if False else None
    now = datetime.now(ET)
    for j in sched.get_jobs():
        t = j.trigger.get_next_fire_time(None, now); print(f"{j.id:14s} next: {t:%a %Y-%m-%d %H:%M %Z}")
    sys.exit(0)
log("scheduler started; sending heartbeat"); alert("🟢 Market agent scheduler started (pre-open 08:30, hourly 09:30-16:00, post-close 16:35 ET).")
try: sched.start()
except (KeyboardInterrupt, SystemExit): log("scheduler stopped")
