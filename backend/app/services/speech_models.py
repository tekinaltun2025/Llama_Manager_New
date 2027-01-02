"""Dış bir yerel uygulamanın konuşma modelleri (STT, TTS...): salt okunur liste.

Kaynak yanıt vermezse son başarılı liste, hepsi kapalı olarak gösterilir (backend/data/speech_models.json)."""
import asyncio
import ipaddress
import json
import os
from urllib.parse import urlsplit

import httpx

from app.config import settings

FILE = os.path.join(os.path.dirname(__file__), "..", "..", "data", "speech_models.json")
ZAMAN_ASIMI = 1.0
EN_BUYUK = 256 * 1024  # yanıt boyu sınırı (bayt)
EN_COK = 50
SECENEKLER = {
    "kind": ("stt", "tts", "turn", "vad"),
    "role": ("main", "backup", "helper"),
    "location": ("local", "cloud"),
    "device": ("gpu", "cpu", "npu", "cloud"),
}


def _yerel(url: str) -> bool:
    """Yalnız bu makine ya da özel ağ adresine istek atılır."""
    try:
        u = urlsplit(url)
        return u.scheme in ("http", "https") and (
            u.hostname == "localhost" or ipaddress.ip_address(u.hostname or "").is_private)
    except ValueError:
        return False


def _yazi(v, n: int) -> str:
    return v.strip()[:n] if isinstance(v, str) else ""


def _temizle(d) -> dict:
    """Bilinen alanlar, kısaltılmış metinler. Bozuk kayıt atlanır; üst yapı bozuksa ValueError."""
    if not isinstance(d, dict) or not isinstance(d.get("models"), list):
        raise ValueError("models")
    models = {}
    for m in d["models"]:
        if not isinstance(m, dict):
            continue
        id_, ad = _yazi(m.get("id"), 80), _yazi(m.get("name"), 80)
        if not id_ or not ad or id_ in models or len(models) >= EN_COK:
            continue
        models[id_] = {
            "id": id_, "name": ad,
            **{k: m.get(k) if m.get(k) in secenek else None for k, secenek in SECENEKLER.items()},
            "running": m.get("running") is True,
            "detail": _yazi(m.get("detail"), 160),
        }
    return {"app": _yazi(d.get("app"), 40), "version": _yazi(d.get("version"), 20), "models": list(models.values())}


def _token() -> str:
    """Okunamayan ya da geçersiz token yok sayılır. Değeri hiçbir yere yazılmaz."""
    dosya = settings.SPEECH_STATUS_TOKEN_FILE.strip()
    t = settings.SPEECH_STATUS_TOKEN
    if dosya:
        try:
            with open(os.path.expanduser(dosya), encoding="ascii") as f:
                t = f.read(4096)
        except (OSError, ValueError):
            return ""
    t = t.strip()
    return t if len(t) <= 512 and t.isascii() and t.isprintable() else ""


async def _iste(url: str) -> dict:
    token = _token()
    baslik = {"Authorization": f"Bearer {token}"} if token else {}
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=ZAMAN_ASIMI) as c:
        async with c.stream("GET", url, headers=baslik) as r:
            if r.status_code in (401, 403):
                raise PermissionError
            if r.status_code != 200:
                raise ValueError(f"HTTP {r.status_code}")
            govde = b""
            async for parca in r.aiter_bytes():
                govde += parca
                if len(govde) > EN_BUYUK:
                    raise ValueError("too large")
    return _temizle(json.loads(govde))


def _oku() -> dict:
    try:
        with open(FILE, encoding="utf-8") as f:
            return _temizle(json.load(f))
    except Exception:  # yok ya da bozuk: istek bozulmasın
        return {"app": "", "version": "", "models": []}


def _yaz(data: dict):
    try:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with open(FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(FILE + ".tmp", FILE)
    except OSError as e:
        print(f"Speech model cache could not be saved: {e}")


async def durum() -> dict:
    url = settings.SPEECH_STATUS_URL.strip()
    if not url:
        return {"app": "", "version": "", "models": [], "source_online": False}
    hata = {}
    if _yerel(url):
        try:
            data = await asyncio.wait_for(_iste(url), ZAMAN_ASIMI)
        except PermissionError:
            hata = {"source_error": "auth"}
        except Exception:  # kapalı, yavaş ya da bozuk yanıt
            pass
        else:
            # running değişimi dosyaya yazılmaz: kapalıyken hepsi zaten kapalı gösterilir
            kalici = {**data, "models": [{**m, "running": False} for m in data["models"]]}
            if kalici != _oku():
                _yaz(kalici)
            return {**data, "source_online": True}
    data = _oku()
    for m in data["models"]:
        m["running"] = False
    return {**data, "source_online": False, **hata}
