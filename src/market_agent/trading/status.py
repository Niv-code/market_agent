"""The account as plain data, for the phone app and the Telegram 'מצב' command. Reads Alpaca and data/ files only, never
the database, so it answers even while a scheduler job holds the database."""
from __future__ import annotations
import re, subprocess
from datetime import datetime, timezone
from pathlib import Path
from . import book, executor as ex

ROOT = Path(__file__).resolve().parents[3]
LOG = ROOT / "logs/scheduler.out"
LOG_TS = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) ET \|")

def mode() -> str:
    return "paused" if ex.PAUSED.exists() else ("on" if ex.ENABLED.exists() else "off")

def health(log_path: Path = LOG) -> dict:
    """Is the scheduler alive: process present, and the newest timestamped line in its log."""
    try: running = subprocess.run(["pgrep", "-f", "scripts/scheduler.py"], capture_output=True).returncode == 0
    except Exception: running = None
    last = None
    try:
        with open(log_path, "rb") as f:
            f.seek(0, 2); f.seek(max(0, f.tell() - 200_000))
            for line in f.read().decode("utf-8", "ignore").splitlines():
                m = LOG_TS.match(line)
                if m: last = m.group(1)
    except OSError: pass
    return dict(running=running, last_log_et=last)

def data(broker) -> dict:
    acc, pos = broker.account(), broker.positions(); st = ex.load_state()
    dead = ex.dead_symbols(broker, pos)
    snap = book.snapshot(acc, pos, dead, set(st.get("idea_symbols", [])))
    eq = snap["equity"] or 1.0
    rows = []
    for p in pos:
        s = p["symbol"]
        if s in dead: continue
        rows.append(dict(symbol=s, name=book.name(s), sleeve=snap["held"][s]["sleeve"], value=float(p["market_value"]),
                         pct=float(p["market_value"]) / eq, pnl=float(p.get("unrealized_pl") or 0),
                         pnl_pct=float(p.get("unrealized_plpc") or 0)))
    rows.sort(key=lambda r: (r["sleeve"], -r["value"]))
    prev = st.get("last_report_equity")
    return dict(time=datetime.now(timezone.utc).isoformat(timespec="seconds"), mode=mode(), equity=snap["equity"],
                change=(snap["equity"] - prev) if prev else None, cash=snap["cash"],
                sleeves={k: snap["val"][k] for k in ("engine", "ideas", "cash", "manual")}, crypto=snap["val"]["crypto"],
                caps=book.CAPS, positions=rows, dead=[dict(symbol=s, value=float(p["market_value"])) for p in pos if p["symbol"] in dead],
                stopped=st.get("stopped", []), pnl=st.get("pnl", {}), engine_month=st.get("engine_month"), health=health())
