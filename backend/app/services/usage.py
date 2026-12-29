"""Ana sayfanın kullanım verisi: açık modellerin anlık token hızı ve günlük toplamları.

/slots ve /metrics her zaman modelin kendi adresinden okunur: llama-swap'ın /upstream yolu
boşta kapanma süresini sıfırlar ve kapalı modeli açar. /slots yanıtından yalnızca sayılar alınır.
"""
import asyncio
import json
import os
import time
from collections import deque
from datetime import date, timedelta
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter

from app.api import farm
from app.config import settings
from app.i18n import L
from app.models.schemas import ModelStatus
from app.services.process_manager import process_manager

router = APIRouter(prefix="/api", tags=["usage"])

FILE = os.path.join(os.path.dirname(__file__), "..", "..", "data", "usage.json")
INTERVAL = 2
TIMEOUT = 1.5
SAVE_EVERY = 30
WINDOW = 600  # saniye: hız grafiği
KEEP_DAYS = 30
SHOW_DAYS = 14
GEC = 0.2  # saniye: daha geç gelen örnekte hız olduğundan yüksek çıkabilir, rekor sayılmaz
FIELDS = ("prompt", "uretilen", "istek")


def reset():
    global _days, _peaks, _models, _counters, _swap, _series, _dirty, _saved_at
    _days = {}  # gün -> id -> {prompt, uretilen, istek, yaklasik}
    _peaks = {}  # "id|model dosyası" -> görülen en yüksek hız
    _models = {}  # id -> açık modelin son örneği (model kapanınca silinir)
    _counters = {}  # id -> [prompt, üretilen] /metrics tabanı (model kapansa da durur)
    _swap = {}  # llama-swap /running yanıt vermezse son bilinen adresler
    _series = deque(maxlen=WINDOW // INTERVAL)  # (zaman, {id: hız})
    _dirty, _saved_at = False, time.monotonic()


reset()


def _day(now: float) -> str:
    return date.fromtimestamp(now).isoformat()


def _prune(now: float):
    limit = (date.fromtimestamp(now) - timedelta(days=KEEP_DAYS - 1)).isoformat()
    for d in [d for d in _days if d < limit]:
        del _days[d]


def _peaks_file() -> str:
    return os.path.join(os.path.dirname(FILE), "peak_speeds.json")


def _write(path: str, data: dict):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(path + ".tmp", path)


def load(now: float = None):
    """Dosya yoksa ya da bozuksa boş başlar."""
    global _days, _peaks
    try:
        with open(_peaks_file(), encoding="utf-8") as f:
            _peaks = {k: float(v) for k, v in json.load(f).items() if 0 < float(v) < float("inf")}
    except Exception:
        _peaks = {}
    try:
        with open(FILE, encoding="utf-8") as f:
            _days = {d: {i: {**{k: int(v[k]) for k in FIELDS}, "yaklasik": bool(v["yaklasik"])}
                         for i, v in models.items()} for d, models in json.load(f).items()}
    except Exception:
        _days = {}
    _prune(now or time.time())


def save(now: float = None):
    """Yalnızca değiştiyse, atomik yazar; yazılamazsa sonraki turda yeniden dener."""
    global _dirty, _saved_at
    if not _dirty:
        return
    _prune(now or time.time())
    _saved_at = time.monotonic()
    try:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        _write(FILE, _days)
        _write(_peaks_file(), _peaks)
        _dirty = False
    except OSError as e:
        print(f"Usage data could not be saved: {e}")


def _add(now: float, id_: str, prompt: int = 0, uretilen: int = 0, istek: int = 0, yaklasik: bool = False):
    global _dirty
    if not (prompt or uretilen or istek):
        return
    v = _days.setdefault(_day(now), {}).setdefault(id_, {"prompt": 0, "uretilen": 0, "istek": 0, "yaklasik": False})
    v["prompt"] += prompt
    v["uretilen"] += uretilen
    v["istek"] += istek
    v["yaklasik"] = v["yaklasik"] or bool(yaklasik and (prompt or uretilen))
    _dirty = True


async def _get(client, url: str):
    try:
        return await asyncio.wait_for(client.get(url), TIMEOUT)  # httpx sınırı okuma başınadır, bu toplam süredir
    except (httpx.HTTPError, asyncio.TimeoutError):
        return None


def _slots(r):
    """/slots yanıtındaki sayılar: id -> (görev, üretilen, okunan, işliyor); okunamazsa None."""
    try:
        if r.status_code != 200:
            return None
        out = {}
        for s in r.json():
            nt = s.get("next_token") or {}
            nt = nt[0] if isinstance(nt, list) else nt
            out[s.get("id")] = (s.get("id_task"), int(nt.get("n_decoded") or 0),
                                int(s.get("n_prompt_tokens_processed") or 0), bool(s.get("is_processing")))
        return out
    except Exception:
        return None


def _counter(r):
    """/metrics sayaçları [prompt, üretilen]; yoksa None."""
    try:
        v = dict(l.split()[:2] for l in r.text.splitlines() if l.startswith("llamacpp:"))
        return [int(float(v[f"llamacpp:{k}_total"])) for k in ("prompt_tokens", "tokens_predicted")]
    except Exception:
        return None


async def _sample_model(client, id_: str, proxy: str, now: float, start: float):
    global _dirty
    m = _models.get(id_)
    if not m or m["proxy"] != proxy:
        m = _models[id_] = {"proxy": proxy, "slots": None, "t": None, "rates": deque(maxlen=3),
                            "hiz": None, "durum": None, "no_metrics": False,
                            "rekor": f"{id_}|{farm._slot_model(id_)}"}
    urls = [f"{proxy}/slots"] + ([] if m["no_metrics"] else [f"{proxy}/metrics"])
    res = await asyncio.gather(*(_get(client, u) for u in urls))
    late = time.monotonic() - start > GEC

    metrics = res[1] if len(res) > 1 else None
    if metrics is not None and metrics.status_code in (404, 501):
        m["no_metrics"] = True
    elif metrics is not None and (new := _counter(metrics)):
        old = _counters.get(id_)
        _counters[id_] = new
        if old:  # küçüldüyse süreç yeniden başlamıştır: yeni değerin kendisi
            prompt, uretilen = (n - o if n >= o else n for n, o in zip(new, old))
            _add(now, id_, prompt=prompt, uretilen=uretilen)

    slots = _slots(res[0]) if res[0] is not None else None
    if slots is None:
        m["hiz"] = m["durum"] = None
        return
    prompt = uretilen = istek = 0
    for sid, (task, decoded, read, busy) in slots.items():
        old = (m["slots"] or {}).get(sid)
        if old is None:  # ilk görüş: token yalnızca taban; meşgul slot (modeli açan istek) sayılır
            istek += busy
            continue
        same = task == old[0]
        uretilen += decoded - old[1] if same and decoded >= old[1] else decoded
        prompt += read - old[2] if same and read >= old[2] else read
        if task in (None, -1):
            istek += busy and not old[3]
        else:
            istek += not same
    busy = [s for s in slots.values() if s[3]]
    onceki, m["durum"] = m["durum"], "uretiyor" if any(s[1] > 0 for s in busy) else "okuyor" if busy else "bosta"
    if not busy and not uretilen:
        m["rates"].clear()
        m["hiz"] = 0.0
    elif m["t"] is not None and now > m["t"]:
        rate = uretilen / (now - m["t"])
        if onceki == m["durum"] == "uretiyor":
            m["rates"].append(rate)
        elif m["durum"] == "okuyor":
            m["rates"].clear()
        # üretimin aralık ortasında başladığı ya da bittiği örnek düşük çıkar: yalnızca tam aralık yoksa gösterilir
        m["hiz"] = round(sum(m["rates"]) / len(m["rates"]) if m["rates"] else rate, 1)
        if late:
            m["rates"].clear()  # şişmiş olabilen hız sonraki ortalamalara da girmez
        elif m["hiz"] > _peaks.get(m["rekor"], 0):
            _peaks[m["rekor"]] = m["hiz"]
            _dirty = True
    m["slots"], m["t"] = slots, now
    # /metrics varsa token toplamı sayaçtan gelir: iki kaynak birden sayılmaz
    if m["no_metrics"]:
        _add(now, id_, prompt=prompt, uretilen=uretilen, istek=istek, yaklasik=True)
    else:
        _add(now, id_, istek=istek)


async def sample(client, now: float = None):
    global _swap
    now, start = now or time.time(), time.monotonic()
    swap = await farm._swap_proxies()
    if swap is not None:
        _swap = swap
    targets = dict(_swap)
    ports = {urlparse(u).port for u in targets.values()}
    for p in process_manager.get_all_processes():
        if p.status == ModelStatus.RUNNING and p.port not in ports:
            targets[f"runner:{p.model_name}"] = f"http://{settings.LLAMA_SERVER_HOST}:{p.port}"
    for id_ in set(_models) - set(targets):
        del _models[id_]
        if id_ in _counters:
            _counters[id_] = [0, 0]  # kapandığı görüldü: yeni süreç sıfırdan sayar
    for r in await asyncio.gather(*(_sample_model(client, i, u, now, start) for i, u in targets.items()),
                                  return_exceptions=True):
        if isinstance(r, Exception):
            print(f"Usage sample failed: {r}")
    _series.append((now, {i: m["hiz"] for i, m in _models.items() if m["hiz"] is not None}))


async def loop():
    load()
    async with httpx.AsyncClient(timeout=TIMEOUT, trust_env=False) as client:
        delay = INTERVAL
        while True:
            await asyncio.sleep(delay)
            start = time.monotonic()
            try:
                await sample(client)
                if time.monotonic() - _saved_at >= SAVE_EVERY:
                    save()
            except Exception as e:
                print(f"Usage sampling failed: {e}")
            delay = max(0.1, INTERVAL - (time.monotonic() - start))


def _name(id_: str) -> str:
    if id_.startswith("runner:"):
        return farm._ad(id_[len("runner:"):])
    if id_ == "vllm":
        return L("Safetensors model", "Safetensors modeli")
    if id_ == "npu":
        return L("NPU model", "NPU modeli")
    return L(*farm.ITEMS[id_][0]) if id_ in farm.ITEMS else id_


@router.get("/usage")
async def usage():
    """Bellekteki veri; hiçbir modele sorgu yapmaz."""
    now = time.time()
    today = date.fromtimestamp(now)
    days = [(today - timedelta(days=n)).isoformat() for n in range(SHOW_DAYS - 1, -1, -1)]
    series = [{"t": t, "h": h} for t, h in _series if t >= now - WINDOW]
    ids = set(_models).union(*(p["h"] for p in series), *(_days.get(d, {}) for d in days))
    return {
        "simdi": now,
        "canli": [{"id": i, "ad": _name(i), "hiz": m["hiz"], "durum": m["durum"], "yaklasik": m["no_metrics"],
                   "en_yuksek": _peaks.get(m["rekor"])}
                  for i, m in _models.items()],
        "seri": series,
        "gunler": [{"gun": d, "modeller": _days.get(d, {})} for d in days],
        "adlar": {i: _name(i) for i in ids},
    }
