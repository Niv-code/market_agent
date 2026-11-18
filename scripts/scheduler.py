"""Always-on scheduler (America/New_York, NYSE calendar). Start it once and leave it running:
    nohup .venv/bin/python scripts/scheduler.py >> logs/scheduler.log 2>&1 &
    .venv/bin/python scripts/scheduler.py --show          # print the schedule and exit
    .venv/bin/python scripts/scheduler.py --once hourly   # run one job now (ignores market hours), then exit
Jobs:  08:30 pre-open | 09:30,10:30,...,15:30 + 16:00 hourly scan | 16:35 post-close | every 15 min 07:10-19:55 SEC fast path + agent | Fri 17:00 weekly check.  Trading days only.
"""
import argparse, subprocess, sys, threading, time, traceback
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd, exchange_calendars as xc
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

ROOT = Path(__file__).resolve().parents[1]; PY = str(ROOT / ".venv/bin/python"); ET = ZoneInfo("America/New_York")
cal = xc.get_calendar("XNYS"); lock = threading.Lock()

def log(m): print(f"{datetime.now(ET):%Y-%m-%d %H:%M:%S} ET | {m}", flush=True)

def alert(text):
    try:
        sys.path.insert(0, str(ROOT / "src")); from market_agent import notify; notify.tg_send(text)
    except Exception as e: log(f"could not send alert: {e}")

def sh(args, label, timeout=1500):
    log(f"{label}: start")
    r = subprocess.run([PY, *args], cwd=ROOT, capture_output=True, text=True, timeout=timeout)
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-6:])
    log(f"{label}: exit {r.returncode}\n{tail}")
    return r.returncode == 0

def in_session(now: datetime, until_close=True) -> bool:
    d = pd.Timestamp(now.date())
    if not cal.is_session(d): return False
    if until_close:                                  # early-close days (e.g. day after Thanksgiving)
        close = cal.session_close(d).tz_convert(ET)
        return pd.Timestamp(now) <= close + pd.Timedelta(minutes=5)
    return True

def job(kind, force=False):
    def run():
        now = datetime.now(ET)
        if not force and not in_session(now, until_close=(kind == "hourly")): log(f"{kind}: not a trading session, skipped"); return
        with lock:
            try:
                if kind == "weekly":
                    if not sh(["scripts/weekly_check.py"], "weekly check"): alert("⚠ Scheduler: weekly check failed.")
                    return
                if kind == "fast":                       # SEC 8-Ks + press-release text, then the agent reads them (incl. after-hours earnings)
                    if sh(["scripts/sec_fast.py"], "sec_fast", timeout=900):
                        if not sh(["scripts/agent_run.py", "--kind", "hourly"], "agent fast", timeout=2400): alert("⚠ Scheduler: agent fast step failed.")
                        # open positions (stop / target / +2 ATR advice) every 15 min in regular hours; it only sends when something is new
                        if 9.5 <= now.hour + now.minute / 60 <= 16 and not sh(["scripts/notify_run.py", "--kind", "hourly"], "notify fast"):
                            alert("⚠ Scheduler: position check (fast) failed.")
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
            except Exception:
                log(traceback.format_exc()); alert(f"⚠ Scheduler: '{kind}' crashed: {traceback.format_exc().splitlines()[-1][:200]}")
    return run

ap = argparse.ArgumentParser(); ap.add_argument("--show", action="store_true"); ap.add_argument("--once", choices=["pre_open", "hourly", "post_close", "fast", "weekly"])
a = ap.parse_args()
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
            alert(f"⚠ Scheduler was frozen {gap/60:.0f} min ({t0:%a %H:%M} to {t1:%a %H:%M} ET), probably the PC slept. "
                  f"Jobs in that window were skipped. Turn off Windows sleep while plugged in.")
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
