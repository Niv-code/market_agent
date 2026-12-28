"""Every message the system sends also lands here, for the phone app: a small SQLite file (data/inbox.sqlite) and a push
notification to each phone that turned notifications on. SQLite, not DuckDB: the app reads it while scheduler jobs write,
and DuckDB allows only one process at a time.

Moving off Telegram (plan task 3.4): while data/TELEGRAM_ALERTS_ONLY is absent, Telegram gets everything (the two run side
by side). Once it exists, Telegram only gets warnings (messages starting with ⚠ or 🛑); everything still reaches the app.
"""
from __future__ import annotations
import json, os, sqlite3, time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data/inbox.sqlite"
VAPID_KEY = ROOT / "data/vapid_private.pem"
ALERTS_ONLY = ROOT / "data/TELEGRAM_ALERTS_ONLY"
URGENT = ("⚠", "🛑")
DEDUP_S = 600                     # the same text again within 10 minutes is a retry, not a new message

def _con():
    DB.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB, timeout=10); c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY, ts TEXT, text TEXT, urgent INTEGER)")
    c.execute("CREATE TABLE IF NOT EXISTS subs (endpoint TEXT PRIMARY KEY, sub TEXT, added TEXT)")
    return c

def is_urgent(text: str) -> bool: return text.lstrip().startswith(URGENT)

def telegram_wanted(text: str) -> bool:
    return not ALERTS_ONLY.exists() or is_urgent(text)

def add(text: str, push: bool = True) -> int | None:
    """Store the message and push it to the phones. Returns its id, or None if it was a duplicate. Never raises."""
    try:
        now = datetime.now(timezone.utc)
        with _con() as c:
            last = c.execute("SELECT ts FROM messages WHERE text=? ORDER BY id DESC LIMIT 1", [text]).fetchone()
            if last and (now - datetime.fromisoformat(last[0])).total_seconds() < DEDUP_S: return None
            i = c.execute("INSERT INTO messages (ts, text, urgent) VALUES (?,?,?)", [now.isoformat(timespec="seconds"), text,
                                                                                    int(is_urgent(text))]).lastrowid
        if push: push_all(text)
        return i
    except Exception as e:
        print(f"inbox: not stored ({type(e).__name__})"); return None

def recent(after: int = 0, limit: int = 60) -> list[dict]:
    with _con() as c:
        rows = c.execute("SELECT id, ts, text, urgent FROM messages WHERE id>? ORDER BY ts DESC, id DESC LIMIT ?", [after, limit]).fetchall()
    return [dict(id=i, ts=t, text=x, urgent=bool(u)) for i, t, x, u in rows]

# ------------------------------------------------------------------ push notifications (Web Push, VAPID)
def vapid_public() -> str:
    """The public key the phone needs to subscribe. The private key is made once and stays in data/ (git-ignored)."""
    from py_vapid import Vapid01, b64urlencode
    from cryptography.hazmat.primitives import serialization
    if not VAPID_KEY.exists():
        v = Vapid01(); v.generate_keys(); v.save_key(str(VAPID_KEY)); os.chmod(VAPID_KEY, 0o600)
    v = Vapid01.from_file(str(VAPID_KEY))
    raw = v.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64urlencode(raw)

def subscribe(sub: dict) -> None:
    if not str(sub.get("endpoint", "")).startswith("https://"): raise ValueError("bad subscription")
    with _con() as c:
        c.execute("INSERT OR REPLACE INTO subs VALUES (?,?,?)", [sub["endpoint"], json.dumps(sub), datetime.now(timezone.utc).isoformat()])

def push_all(text: str) -> int:
    """Send to every subscribed phone; drop phones that unsubscribed (HTTP 404/410). Returns how many accepted it."""
    if os.environ.get("PYTEST_CURRENT_TEST") or not VAPID_KEY.exists(): return 0
    from pywebpush import webpush, WebPushException
    lines = text.strip().splitlines() or [""]
    payload = json.dumps(dict(title=lines[0][:80], body="\n".join(lines[1:])[:300], urgent=is_urgent(text)), ensure_ascii=False)
    with _con() as c: subs = c.execute("SELECT endpoint, sub FROM subs").fetchall()
    ok = 0
    for endpoint, sub in subs:
        try:
            # 'sub' is a contact the push services may use; a generic one, so no personal address leaves this machine
            webpush(json.loads(sub), payload, vapid_private_key=str(VAPID_KEY), vapid_claims={"sub": "mailto:market-agent@example.com"},
                    ttl=24 * 3600, timeout=10)
            ok += 1
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            if code in (404, 410):
                with _con() as c: c.execute("DELETE FROM subs WHERE endpoint=?", [endpoint])
            else: print(f"push: failed (HTTP {code})")
        except Exception as e: print(f"push: failed ({type(e).__name__}: {str(e)[:120]})")
    return ok
