"""The agents' shared board (plan task 4.0): data/agents.sqlite.

Each agent writes its structured result here (who, what kind, about what, the result as JSON), and the next agent reads it.
SQLite in WAL mode lets several processes write at the same time (each write waits up to 30 s for its turn, it never fails
on a busy file), and lets anyone read while others write. This is what DuckDB (data/market.duckdb) cannot do: there only one
process may have the file open for writing, so the scheduled jobs still run one after another and keep the heavy data
(prices, filings, news). Agent outputs, decisions and reviews live here.

Kinds in use: critic/verdict (4.6), allocator/decision (4.2), pipeline/result (4.3), review/month (4.7), account/sleeves (daily).
"""
from __future__ import annotations
import json, sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1].parent
DB = ROOT / "data/agents.sqlite"

def _con():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=30)
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA busy_timeout=30000")
    c.execute("""CREATE TABLE IF NOT EXISTS outputs (id INTEGER PRIMARY KEY, ts TEXT NOT NULL, agent TEXT NOT NULL, kind TEXT NOT NULL,
                 key TEXT, payload TEXT NOT NULL)""")
    c.execute("CREATE INDEX IF NOT EXISTS outputs_lookup ON outputs (agent, kind, key)")
    return c

def write(agent: str, kind: str, payload: dict, key: str | None = None, ts: datetime | None = None) -> int:
    """Add one result. Results are never edited: a newer row for the same (agent, kind, key) supersedes the older one."""
    t = (ts or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    with _con() as c:
        return c.execute("INSERT INTO outputs (ts, agent, kind, key, payload) VALUES (?,?,?,?,?)",
                         [t, agent, kind, key, json.dumps(payload, ensure_ascii=False, default=str)]).lastrowid

def read(agent: str, kind: str, key: str | None = None, since: str | None = None, latest_per_key: bool = True) -> list[dict]:
    """Rows as dicts (payload merged in, plus ts and key). With latest_per_key, only the newest row for each key."""
    q, args = "SELECT ts, key, payload FROM outputs WHERE agent=? AND kind=?", [agent, kind]
    if key is not None: q += " AND key=?"; args.append(key)
    if since: q += " AND ts>=?"; args.append(since)
    with _con() as c: rows = c.execute(q + " ORDER BY id", args).fetchall()
    out = [dict(json.loads(p), ts=t, key=k) for t, k, p in rows]
    if latest_per_key:
        last = {}
        for r in out: last[r["key"]] = r
        out = list(last.values())
    return out
