"""What did the scheduler miss while the PC was asleep, and is the price data up to date?  Pure functions + a tiny JSON state file."""
from __future__ import annotations
import json
from datetime import datetime, timedelta
from pathlib import Path
import pandas as pd

RUNS = {"pre_open": (8, 30), "post_close": (16, 35)}   # the two messages you get on every trading day (ET)
GRACE = timedelta(minutes=30)                          # same as the scheduler's misfire_grace_time: until then it still runs them itself
NAMES = {"pre_open": "the pre-open run", "post_close": "the close summary"}

def _at(day, hm, tz):
    return datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=tz)

def missed_runs(cal, now: datetime, state: dict) -> list[tuple[str, str]]:
    """[(kind, 'YYYY-MM-DD')] that can no longer run on their own, never ran, and were not reported yet.
    pre_open: only today's, and only before the post-close time. post_close: only the most recent one."""
    done, reported = state.get("done", {}), set(state.get("reported", []))
    out = []
    today = pd.Timestamp(now.date())
    if cal.is_session(today) and _at(today, RUNS["pre_open"], now.tzinfo) + GRACE < now < _at(today, RUNS["post_close"], now.tzinfo):
        out.append(("pre_open", str(today.date())))
    d = cal.date_to_session(today, direction="previous")
    if _at(d, RUNS["post_close"], now.tzinfo) + GRACE >= now: d = cal.previous_session(d)
    out.append(("post_close", str(d.date())))
    return [(k, day) for k, day in out if done.get(k, "") < day and f"{k}:{day}" not in reported]

def note(missed: list[tuple[str, str]], market_open: bool) -> str:
    what = "; ".join(f"{NAMES[k]} ({pd.Timestamp(day):%a %m/%d})" for k, day in sorted(missed, key=lambda x: x[1]))
    txt = f"⏰ The agent was offline and missed: {what}. It is running again. Your positions now:"
    return txt if market_open else txt + "\n(market closed: prices are from the last trading session)"

def expected_last_session(cal, now: datetime) -> pd.Timestamp:
    """The newest session whose daily bar should already be in the database."""
    today = pd.Timestamp(now.date())
    d = cal.date_to_session(today, direction="previous")
    if d == today and _at(d, RUNS["post_close"], now.tzinfo) > now: d = cal.previous_session(d)
    return d

def load(path: Path) -> dict:
    try: return json.loads(Path(path).read_text())
    except (OSError, ValueError): return {}

def _save(path: Path, state: dict):
    path = Path(path); path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp"); tmp.write_text(json.dumps(state, indent=1)); tmp.replace(path)

def mark_done(path: Path, kind: str, day: str):
    s = load(path); s.setdefault("done", {})[kind] = day; _save(path, s)

def mark_reported(path: Path, missed: list[tuple[str, str]]):
    s = load(path); s["reported"] = (s.get("reported", []) + [f"{k}:{d}" for k, d in missed])[-30:]; _save(path, s)
