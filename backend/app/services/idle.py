"""Boşta kalan Runner modellerini Ayarlar'daki süre dolunca durdurur (0 = kapalı, varsayılan)."""
import asyncio
import time
from typing import Optional

import httpx

from app.config import settings
from app.models.schemas import ModelStatus
from app.services import user_settings
from app.services.process_manager import process_manager

_son: dict = {}  # model adı -> son etkinlik zamanı (panelden sohbet ya da kendi portunda iş)
_imza: dict = {}  # model adı -> son /slots görev imzası


def touch(model_name: str):
    _son[model_name] = time.time()


def should_unload(last: float, busy: Optional[bool], now: float, minutes: int) -> bool:
    """busy None ise (etkinlik bilinmiyor) asla durdurmaz."""
    return minutes > 0 and busy is False and now - last >= minutes * 60


async def _busy(p) -> Optional[bool]:
    """Modelin kendi portunda iş var mı: işlenen istek ya da son bakıştan beri yeni görev.
    llama-server /slots yoksa ya da okunamazsa None."""
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"http://{settings.LLAMA_SERVER_HOST}:{p.port}/slots")
        slots = r.json()
        if r.status_code != 200 or not isinstance(slots, list) or not slots:
            return None
        if any("is_processing" not in s and "id_task" not in s for s in slots):
            return None  # etkinlik bilinmiyor: asla boşaltma
        imza = [(s.get("id"), s.get("id_task")) for s in slots]
        degisti = p.model_name in _imza and _imza[p.model_name] != imza
        _imza[p.model_name] = imza
        return any(s.get("is_processing") for s in slots) or degisti
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


async def check_once(now: Optional[float] = None) -> list:
    """Bir tur: süresi dolan boştaki modelleri durdurur, durdurulanların adlarını döndürür."""
    minutes = user_settings.load()["idle_unload_minutes"]
    if minutes <= 0:
        return []
    now = now or time.time()
    canli, durdurulan = set(), []
    for p in list(process_manager.get_all_processes()):
        if p.status != ModelStatus.RUNNING:
            continue
        canli.add(p.model_name)
        busy = await _busy(p)
        if busy:
            _son[p.model_name] = now
        last = _son.setdefault(p.model_name, now)  # ilk görüşte etkinlik bilinmez: süre şimdi başlar
        if should_unload(last, busy, now, minutes) and await process_manager.unload_model(p.model_name):
            durdurulan.append(p.model_name)
    for k in set(_son) - canli:
        _son.pop(k, None)
    for k in set(_imza) - canli:
        _imza.pop(k, None)
    return durdurulan


async def loop(interval: int = 60):
    while True:
        await asyncio.sleep(interval)
        try:
            stopped = await check_once()
            if stopped:
                print(f"Idle auto-unload stopped: {', '.join(stopped)}")
        except Exception as e:
            print(f"Idle check failed: {e}")
