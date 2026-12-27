import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import auth
from app.api import farm
from app.config import settings
from app.main import app, DIST_DIR


def as_client(host, base_url="http://localhost"):
    """Starlette 0.27 TestClient istemci adresini ayarlatmaz; kapsamı sarmalayıp değiştiririz."""
    async def wrapped(scope, receive, send):
        await app(dict(scope, client=(host, 50000)), receive, send)
    return TestClient(wrapped, base_url=base_url)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    auth._sessions.clear()
    auth._fails.clear()
    auth._recent_fails.clear()
    monkeypatch.setattr(settings, "AUTH_PASSWORD", "s3cret")

    async def running():
        return {}

    async def unit(name):
        return ("inactive", 0)

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *a: [])
    yield
    auth._sessions.clear()
    auth._fails.clear()
    auth._recent_fails.clear()


def test_loopback_needs_no_password(monkeypatch):
    for host in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
        c = as_client(host)
        assert c.get("/api/farm/status").status_code == 200
        assert c.get("/api/auth/status").json()["required"] is False
    monkeypatch.setattr(settings, "AUTH_PASSWORD", "")
    assert as_client("127.0.0.1").get("/api/farm/status").status_code == 200
    # parola boşken yerelden bile oturum açılamaz
    assert as_client("127.0.0.1").post("/api/auth/login", json={"password": ""}).status_code == 401


def test_remote_without_password_is_refused(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_PASSWORD", "")
    c = as_client("203.0.113.5")
    for path in ("/", "/api/health", "/api/auth/status", "/api/farm/status"):
        r = c.get(path)
        assert r.status_code == 403
        assert "AUTH_PASSWORD" in r.text
    assert c.post("/api/auth/login", json={"password": ""}).status_code == 403
    assert as_client("testclient").get("/api/health").status_code == 403  # IP değilse yerel sayılmaz


def test_remote_with_password_needs_login():
    c = as_client("203.0.113.5")
    assert c.get("/api/farm/status").status_code == 401
    assert c.get("/api/farm/status", headers={"X-Lang": "tr"}).json()["detail"] == "Giriş gerekli"
    assert c.get("/api/health").status_code == 200
    assert c.get("/").status_code == 200
    assert c.get("/api/auth/status").json() == {"required": True, "authenticated": False}


def test_wrong_password_and_lockout():
    c = as_client("203.0.113.9")
    for _ in range(5):
        assert c.post("/api/auth/login", json={"password": "nope"}).status_code == 401
    assert c.post("/api/auth/login", json={"password": "s3cret"}).status_code == 429
    # başka IP etkilenmez
    assert as_client("203.0.113.10").post("/api/auth/login", json={"password": "s3cret"}).status_code == 200


def test_login_then_logout():
    c = as_client("203.0.113.5")
    r = c.post("/api/auth/login", json={"password": "s3cret"})
    assert r.status_code == 200
    cookie = r.headers["set-cookie"].lower()
    assert "lm_session=" in cookie and "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert c.get("/api/farm/status").status_code == 200
    assert c.get("/api/auth/status").json() == {"required": True, "authenticated": True}
    token = c.cookies.get("lm_session")
    assert c.post("/api/auth/logout").status_code == 200
    assert token not in auth._sessions
    c.cookies.set("lm_session", token)  # eski jetonla yeniden deneme
    assert c.get("/api/farm/status").status_code == 401


def test_websocket_from_remote_without_cookie_is_refused(monkeypatch):
    with pytest.raises(WebSocketDisconnect) as e:
        with as_client("203.0.113.5").websocket_connect("/ws/processes"):
            pass
    assert e.value.code == 1008
    monkeypatch.setattr(settings, "AUTH_PASSWORD", "")
    with pytest.raises(WebSocketDisconnect):
        with as_client("203.0.113.5").websocket_connect("/ws/hardware"):
            pass


def test_spa_fallback_does_not_leave_dist():
    import os
    if not os.path.isdir(DIST_DIR):
        pytest.skip("frontend/dist yok")
    r = as_client("203.0.113.5").get("/..%2f..%2fbackend%2fapp%2fconfig.py")
    assert "AUTH_PASSWORD" not in r.text


def test_cross_origin_and_foreign_host_refused(monkeypatch):
    monkeypatch.setattr(settings, "CORS_ORIGINS", ["http://localhost:5173"])
    local = as_client("127.0.0.1")
    assert local.get("/api/farm/status", headers={"Origin": "http://evil.example"}).status_code == 403
    assert local.post("/api/auth/logout", headers={"Origin": "null"}).status_code == 403
    assert local.get("/api/farm/status", headers={"Origin": "http://localhost"}).status_code == 200
    assert local.get("/api/farm/status", headers={"Origin": settings.CORS_ORIGINS[0]}).status_code == 200
    with pytest.raises(WebSocketDisconnect) as e:
        with local.websocket_connect("/ws/processes", headers={"Origin": "http://evil.example"}):
            pass
    assert e.value.code == 1008
    # DNS rebinding: loopback bağlantı ama yabancı Host adı
    assert as_client("127.0.0.1", "http://evil.example:8001").get("/api/health").status_code == 403
    assert as_client("127.0.0.1", "http://testserver").get("/api/health").status_code == 403
    assert as_client("::1").get("/api/health", headers={"Host": "[::1]:8001"}).status_code == 200
    assert as_client("127.0.0.1", "http://127.0.0.1:8001").get("/api/health").status_code == 200
    with pytest.raises(WebSocketDisconnect):
        with as_client("127.0.0.1", "http://evil.example").websocket_connect("/ws/processes"):
            pass


def test_global_lockout_and_eviction_keeps_lock(monkeypatch):
    monkeypatch.setattr(auth, "MAX_TRACKED_IPS", 2)
    a = as_client("198.51.100.1")
    for _ in range(5):
        a.post("/api/auth/login", json={"password": "nope"})
    for host in ("198.51.100.2", "198.51.100.3"):  # yer açmak için eski kilitsiz kayıt atılır
        as_client(host).post("/api/auth/login", json={"password": "nope"})
    assert a.post("/api/auth/login", json={"password": "s3cret"}).status_code == 429
    for i in range(14):  # toplam 21 uzak hata
        as_client(f"198.51.100.{10 + i}").post("/api/auth/login", json={"password": "nope"})
    assert as_client("198.51.100.200").post("/api/auth/login", json={"password": "s3cret"}).status_code == 429
    assert as_client("127.0.0.1").post("/api/auth/login", json={"password": "s3cret"}).status_code == 200


def test_docs_need_login_for_remote():
    remote = as_client("203.0.113.5")
    for path in ("/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"):
        assert remote.get(path).status_code == 401
    assert as_client("127.0.0.1").get("/openapi.json").status_code == 200


def test_nul_byte_path_is_not_500():
    assert as_client("127.0.0.1").get("/a%00b").status_code in (200, 404)


def test_disabled_text_is_translated(monkeypatch):
    monkeypatch.setattr(settings, "AUTH_PASSWORD", "")
    r = as_client("203.0.113.5").get("/", headers={"X-Lang": "tr"})
    assert r.status_code == 403 and "Uzak erişim kapalı" in r.text


def test_sessions_capped_and_expired_purged():
    auth._sessions["old"] = 0.0
    local = as_client("127.0.0.1")
    first = None
    for _ in range(101):
        local.post("/api/auth/login", json={"password": "s3cret"})
        first = first or local.cookies.get("lm_session")
    assert "old" not in auth._sessions
    assert len(auth._sessions) == 100 and first not in auth._sessions
