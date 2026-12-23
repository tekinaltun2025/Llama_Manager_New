"""Ağ girişi: yerel (loopback) istemci serbest, uzak istemci parola ile oturum açar."""
import hmac
import ipaddress
import secrets
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel
from starlette.requests import HTTPConnection

from app.config import settings
from app.i18n import L

COOKIE = "lm_session"
SESSION_TTL = 30 * 24 * 3600
MAX_FAILS = 5
LOCK_SECONDS = 60
MAX_TRACKED_IPS = 1024
GLOBAL_MAX_FAILS = 20  # 60 sn içinde uzak istemcilerden toplam hata
MAX_SESSIONS = 100
LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]", "::1"}

_sessions: dict[str, float] = {}  # jeton -> bitiş zamanı
_fails: dict[str, list] = {}  # ip -> [hata sayısı, kilit bitişi]
_recent_fails: list[float] = []  # uzak istemcilerin son hata zamanları


def _peer(scope) -> str:
    client = scope.get("client")
    return client[0] if client else ""


def is_loopback(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_loopback


def _valid(token) -> bool:
    exp = _sessions.get(token) if token else None
    if exp is None:
        return False
    if exp < time.time():
        _sessions.pop(token, None)
        return False
    return True


def _is_prefix(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


class AuthMiddleware:
    """Saf ASGI: hem http hem websocket kapsamını denetler (yalnızca gerçek soket adresi)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        conn = HTTPConnection(scope)
        host = conn.headers.get("host")
        origin = conn.headers.get("origin")
        # Başka siteden gelen istek (CSRF / DNS rebinding): Origin, Host ile aynı olmalı
        if origin and origin not in settings.CORS_ORIGINS and urlsplit(origin).netloc.lower() != (host or "").lower():
            return await self._deny(scope, receive, send, PlainTextResponse(
                L("Cross-origin request refused.", "Başka kaynaktan gelen istek reddedildi."), status_code=403))
        if is_loopback(_peer(scope)):
            name = host.rsplit(":", 1)[0] if host and not host.endswith("]") else host
            if host is not None and name.lower() not in LOCAL_HOSTS:
                return await self._deny(scope, receive, send, PlainTextResponse(
                    L("Unknown host name.", "Bilinmeyen sunucu adı."), status_code=403))
            return await self.app(scope, receive, send)
        path = scope["path"]
        if not settings.AUTH_PASSWORD:
            return await self._deny(scope, receive, send, PlainTextResponse(
                L("Remote access is disabled. Set AUTH_PASSWORD in backend/.env.",
                  "Uzak erişim kapalı. backend/.env içinde AUTH_PASSWORD ayarlayın."), status_code=403))
        protected = (_is_prefix(path, "/api") or _is_prefix(path, "/ws") or _is_prefix(path, "/docs")
                     or path in ("/redoc", "/openapi.json"))
        if (not protected or _is_prefix(path, "/api/auth") or path == "/api/health"
                or _valid(conn.cookies.get(COOKIE))):
            return await self.app(scope, receive, send)
        return await self._deny(scope, receive, send, JSONResponse(
            {"detail": L("Login required", "Giriş gerekli")}, status_code=401))

    @staticmethod
    async def _deny(scope, receive, send, response):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
        else:
            await response(scope, receive, send)


router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    password: str


@router.get("/status")
async def status(request: Request):
    required = not is_loopback(_peer(request.scope))
    return {"required": required, "authenticated": _valid(request.cookies.get(COOKIE))}


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response):
    ip, now = _peer(request.scope), time.time()
    remote = not is_loopback(ip)
    _recent_fails[:] = [t for t in _recent_fails if t > now - LOCK_SECONDS]
    f = _fails.get(ip)
    if (f and f[1] > now) or (remote and len(_recent_fails) > GLOBAL_MAX_FAILS):
        raise HTTPException(status_code=429, detail=L("Too many attempts, try again in a minute",
                                                     "Çok fazla deneme, bir dakika sonra yeniden deneyin"))
    pw = settings.AUTH_PASSWORD
    if not pw or not hmac.compare_digest(body.password.encode(), pw.encode()):
        f = _fails.pop(ip, None)
        if not f or f[1]:  # yeni ya da kilidi bitmiş: sıfırdan say
            f = [0, 0.0]
        f[0] += 1
        if f[0] >= MAX_FAILS:
            f[1] = now + LOCK_SECONDS
        _fails[ip] = f  # sona taşı: en eski kayıt başta kalır
        if remote:
            _recent_fails.append(now)
        while len(_fails) > MAX_TRACKED_IPS:  # en eski kilitsiz kaydı at; kilit erken açılmaz
            old = next((k for k, v in _fails.items() if v[1] <= now), None)
            if old is None:
                break
            _fails.pop(old)
        raise HTTPException(status_code=401, detail=L("Wrong password", "Parola yanlış"))
    _fails.pop(ip, None)
    for t in [t for t, exp in _sessions.items() if exp < now]:
        _sessions.pop(t, None)
    token = secrets.token_urlsafe(32)
    _sessions[token] = now + SESSION_TTL
    while len(_sessions) > MAX_SESSIONS:
        _sessions.pop(next(iter(_sessions)))
    response.set_cookie(COOKIE, token, max_age=SESSION_TTL, path="/", httponly=True, samesite="strict")
    return {"authenticated": True}


@router.post("/logout")
async def logout(request: Request, response: Response):
    _sessions.pop(request.cookies.get(COOKIE), None)
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")
    return {"authenticated": False}
