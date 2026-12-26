"""The phone app's server: account status, the message feed, pause/resume, push sign-up and the dashboard.
    .venv/bin/python scripts/app_run.py            # http://127.0.0.1:8080 (only this machine)
On the server it is reached through Tailscale HTTPS (deploy/README.md), so it is never open to the internet.

What it can do: read, and pause or resume NEW buys. It cannot buy, sell or change any limit; a stolen password can at most stop buying.
Login: APP_PASSWORD from .env. After 5 wrong passwords in 15 minutes, every login is refused for 15 minutes.
"""
from __future__ import annotations
import hashlib, hmac, secrets, time
from pathlib import Path
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from .. import env, inbox
from ..trading import executor as ex, status

ROOT = Path(__file__).resolve().parents[3]
STATIC = Path(__file__).parent / "static"
SECRET_FILE = ROOT / "data/app_secret"
DASHBOARD = ROOT / "reports/dashboard.html"
SESSION_DAYS = 30
COOKIE = "ma_session"
FAILS: list[float] = []
_cache: dict = {}

def _secret() -> bytes:
    if not SECRET_FILE.exists():
        SECRET_FILE.parent.mkdir(parents=True, exist_ok=True); SECRET_FILE.write_text(secrets.token_hex(32)); SECRET_FILE.chmod(0o600)
    return SECRET_FILE.read_text().strip().encode()

def make_token(now: float | None = None) -> str:
    exp = str(int((now or time.time()) + SESSION_DAYS * 86400))
    return exp + "." + hmac.new(_secret(), exp.encode(), hashlib.sha256).hexdigest()

def valid_token(tok: str | None, now: float | None = None) -> bool:
    try: exp, sig = (tok or "").split(".", 1)
    except ValueError: return False
    good = hmac.new(_secret(), exp.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, good) and exp.isdigit() and int(exp) > (now or time.time())

def password() -> str:
    p = env.get("APP_PASSWORD") or ""
    if len(p) < 10: raise RuntimeError("APP_PASSWORD in .env is missing or shorter than 10 characters")
    return p

def create_app(broker_factory=None) -> FastAPI:
    password()                                                      # refuse to start without a real password
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    broker = broker_factory or (lambda: __import__("market_agent.broker", fromlist=["AlpacaPaper"]).AlpacaPaper())

    def need_login(req: Request):
        if not valid_token(req.cookies.get(COOKIE)): raise HTTPException(401, "login")

    def need_post(req: Request):
        need_login(req)                                             # plus a header other sites cannot send: no cross-site requests
        if req.headers.get("x-app") != "1": raise HTTPException(403, "bad request")

    @app.middleware("http")
    async def headers(req: Request, call_next):
        r = await call_next(req)
        r.headers.update({"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY",
                          "Cache-Control": "no-store"})
        return r

    for name, kind in (("index.html", "text/html"), ("app.js", "text/javascript"), ("sw.js", "text/javascript"),
                       ("manifest.webmanifest", "application/manifest+json"), ("icon-192.png", "image/png"), ("icon-512.png", "image/png")):
        def page(name=name, kind=kind): return FileResponse(STATIC / name, media_type=kind)
        app.get("/" if name == "index.html" else f"/{name}")(page)

    @app.post("/api/login")
    async def login(req: Request):
        now = time.time(); FAILS[:] = [t for t in FAILS if now - t < 900]
        if len(FAILS) >= 5: raise HTTPException(429, "יותר מדי ניסיונות. נסה שוב בעוד רבע שעה.")
        body = await req.json()
        if not hmac.compare_digest(str(body.get("password", "")).encode(), password().encode()):
            FAILS.append(now); raise HTTPException(401, "סיסמה שגויה")
        r = JSONResponse({"ok": True})
        r.set_cookie(COOKIE, make_token(), max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
                     secure=req.url.scheme == "https" or req.headers.get("x-forwarded-proto") == "https")
        return r

    @app.post("/api/logout")
    def logout():
        r = JSONResponse({"ok": True}); r.delete_cookie(COOKIE); return r

    @app.get("/api/status")
    def get_status(req: Request):
        need_login(req)
        if _cache.get("t", 0) > time.time() - 20: return _cache["d"]          # Alpaca is asked at most every 20 s
        try: d = status.data(broker())
        except Exception as e: raise HTTPException(502, f"אין חיבור ל-Alpaca ({type(e).__name__})")
        _cache.update(t=time.time(), d=d); return d

    @app.get("/api/messages")
    def messages(req: Request, after: int = 0):
        need_login(req); return inbox.recent(after)

    @app.post("/api/pause")
    def pause(req: Request):
        need_post(req); ex.PAUSED.touch(); _cache.clear()
        inbox.add("⏸ הקניות נעצרו מהאפליקציה. מכירות לפי סטופ, יעד ויום 10 ממשיכות.", push=False); return {"mode": status.mode()}

    @app.post("/api/resume")
    def resume(req: Request):
        need_post(req); ex.PAUSED.unlink(missing_ok=True); _cache.clear()
        st = ex.load_state()
        if st.get("stopped"): st["stopped"] = []; ex.save_state(st)
        inbox.add("▶️ הקניות חזרו לפעול (מהאפליקציה).", push=False); return {"mode": status.mode()}

    @app.get("/api/push/key")
    def push_key(req: Request):
        need_login(req); return {"key": inbox.vapid_public()}

    @app.post("/api/push/subscribe")
    async def push_subscribe(req: Request):
        need_post(req)
        try: inbox.subscribe(await req.json())
        except (ValueError, KeyError): raise HTTPException(400, "bad subscription")
        n = inbox.push_all("✅ ההתראות פועלות\nמעכשיו כל הודעה של המערכת תגיע גם לכאן.")
        return {"ok": True, "delivered": n}

    @app.get("/dashboard")
    def dashboard(req: Request):
        need_login(req)
        if not DASHBOARD.exists(): raise HTTPException(404, "הדשבורד עוד לא נבנה")
        return FileResponse(DASHBOARD, media_type="text/html")

    return app
