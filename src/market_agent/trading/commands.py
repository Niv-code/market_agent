"""Telegram commands: מצב / עצור / המשך (or /status /pause /resume). Only messages from YOUR chat id are obeyed.
Polled by the scheduler every ~45 s (getUpdates); the last handled update id is kept in data/tg_offset."""
from __future__ import annotations
from pathlib import Path
import requests
from .. import env
from . import executor

ROOT = Path(__file__).resolve().parents[3]
OFFSET = ROOT / "data/tg_offset"
CMDS = {"מצב": "status", "/status": "status", "עצור": "pause", "/pause": "pause", "המשך": "resume", "/resume": "resume", "/start": "status"}

def parse(update: dict, chat_id: str) -> str | None:
    m = update.get("message") or {}
    if str((m.get("chat") or {}).get("id")) != str(chat_id): return None          # anyone else is ignored
    return CMDS.get((m.get("text") or "").strip().split("@")[0].lower())

def act(cmd: str, status_text) -> str:
    st = executor.load_state()
    if cmd == "pause":
        executor.PAUSED.touch(); return "⏸ הקניות נעצרו. מכירות לפי סטופ, יעד ויום 10 ממשיכות. כדי להמשיך: המשך"
    if cmd == "resume":
        executor.PAUSED.unlink(missing_ok=True)
        if st.get("stopped"): st["stopped"] = []; executor.save_state(st)
        return "▶️ הקניות חזרו לפעול."
    return status_text()

def poll(status_text, send) -> int:
    """Handle new commands. Returns how many were handled. Never raises (the scheduler must keep running)."""
    tok, chat = env.get("TELEGRAM_BOT_TOKEN"), env.get("TELEGRAM_CHAT_ID")
    if not (tok and chat): return 0
    off = int(OFFSET.read_text()) if OFFSET.exists() else 0
    try:
        r = requests.get(f"https://api.telegram.org/bot{tok}/getUpdates", params={"offset": off, "timeout": 0}, timeout=15)
        ups = r.json().get("result", []) if r.ok else []
    except Exception: return 0
    n = 0
    for u in ups:
        OFFSET.write_text(str(u["update_id"] + 1))
        cmd = parse(u, chat)
        if cmd:
            try: send(act(cmd, status_text)); n += 1
            except Exception as e: send(f"⚠️ הפקודה נכשלה: {type(e).__name__}")
    return n
