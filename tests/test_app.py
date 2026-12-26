"""Phone app: login, no access without it, pause/resume, the message inbox and the move off Telegram. No network."""
import time, pytest
from fastapi.testclient import TestClient
from market_agent import inbox, notify as n
from market_agent.app import server
from market_agent.trading import executor as ex
from tests.test_trading import FakeBroker

PW = "correct-horse-battery"

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "SECRET_FILE", tmp_path / "secret"); monkeypatch.setattr(server, "DASHBOARD", tmp_path / "dash.html")
    monkeypatch.setattr(ex, "PAUSED", tmp_path / "PAUSED"); monkeypatch.setattr(ex, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(ex, "ENABLED", tmp_path / "AUTO")
    monkeypatch.setattr(server.env, "get", lambda k: PW if k == "APP_PASSWORD" else None)
    server.FAILS.clear(); server._cache.clear()
    return TestClient(server.create_app(broker_factory=lambda: FakeBroker(cash=90000.0, held={"XLE": 10000.0})))

def login(c, pw=PW): return c.post("/api/login", json={"password": pw})

def test_refuses_to_start_without_a_real_password(monkeypatch):
    monkeypatch.setattr(server.env, "get", lambda k: "short")
    with pytest.raises(RuntimeError): server.create_app()

def test_nothing_without_login(client):
    for path in ("/api/status", "/api/messages", "/api/push/key", "/dashboard"): assert client.get(path).status_code == 401
    assert client.post("/api/pause", headers={"x-app": "1"}).status_code == 401 and not ex.PAUSED.exists()
    assert client.get("/").status_code == 200                      # the login page itself is public

def test_wrong_passwords_lock_logins(client):
    for _ in range(5): assert login(client, "wrong").status_code == 401
    assert login(client).status_code == 429                         # even the right one, for 15 minutes

def test_status_after_login(client):
    assert login(client).status_code == 200
    d = client.get("/api/status").json()
    assert d["equity"] == 100000 and d["sleeves"]["engine"] == 10000 and d["positions"][0]["name"] == "אנרגיה"

def test_pause_needs_app_header_and_resume_clears_sleeve_stop(client):
    login(client)
    assert client.post("/api/pause").status_code == 403 and not ex.PAUSED.exists()      # a request from another site lacks the header
    assert client.post("/api/pause", headers={"x-app": "1"}).json()["mode"] == "paused" and ex.PAUSED.exists()
    ex.save_state({"stopped": ["ideas"]})
    client.post("/api/resume", headers={"x-app": "1"})
    assert not ex.PAUSED.exists() and ex.load_state()["stopped"] == []

def test_forged_or_expired_session_is_refused(client):
    assert not server.valid_token("9999999999.deadbeef")
    assert not server.valid_token(server.make_token(now=time.time() - 31 * 86400))
    assert server.valid_token(server.make_token())

def test_every_telegram_message_reaches_the_inbox_once(monkeypatch):
    monkeypatch.setattr(n.env, "get", lambda k: None)                # Telegram not configured: still stored
    n.tg_send("📊 סיכום יום"); n.tg_send("📊 סיכום יום")                # a retry is not a second message
    assert [m["text"] for m in inbox.recent()] == ["📊 סיכום יום"]

def test_after_the_move_telegram_gets_only_warnings(monkeypatch):
    inbox.ALERTS_ONLY.touch(); sent = []
    monkeypatch.setattr(n.env, "get", lambda k: "x")
    monkeypatch.setattr(n.requests, "post", lambda *a, **k: sent.append(k["data"]["text"]) or type("R", (), {"ok": True})())
    assert n.tg_send("🟢 קנייה: XLE") is True and n.tg_send("⚠️ המערכת לא עונה") is True
    assert sent == ["⚠️ המערכת לא עונה"] and len(inbox.recent()) == 2

def test_messages_feed(client):
    login(client); inbox.add("ראשונה", push=False); inbox.add("⚠ שנייה", push=False)
    m = client.get("/api/messages").json()
    assert [x["text"] for x in m] == ["⚠ שנייה", "ראשונה"] and m[0]["urgent"]
    assert client.get(f"/api/messages?after={m[0]['id']}").json() == []

def test_push_is_encrypted_and_dead_phones_are_dropped(monkeypatch):
    """Real VAPID key and real encryption; only the final HTTP call to the push service is faked."""
    import base64, pywebpush
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives import serialization
    b64 = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    assert len(inbox.vapid_public()) > 80 and inbox.VAPID_KEY.exists()
    for i in (1, 2): inbox.subscribe({"endpoint": f"https://push.example/{i}", "keys": {"p256dh": b64(pub), "auth": b64(b"0123456789abcdef")}})
    calls = []
    class R:
        def __init__(s, code): s.status_code, s.text, s.content, s.headers, s.reason = code, "", b"", {}, "Gone"
    monkeypatch.setattr(pywebpush.requests, "post", lambda url, **k: calls.append((url, k["headers"])) or R(410 if url.endswith("/2") else 201))
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    assert inbox.push_all("🟢 קנייה\nXLE $11,023") == 1
    assert all("vapid" in h.get("Authorization", "").lower() and h.get("Content-Encoding") == "aes128gcm" for _, h in calls)
    assert [x["endpoint"] for x in [{"endpoint": e} for e, in __import__("sqlite3").connect(inbox.DB).execute("SELECT endpoint FROM subs")]] == ["https://push.example/1"]
