"""Elle açılan modeller: düşerse yalnızca onlar geri kalkar, başka model onların yerine açılamaz.

Çiftlik kartları `farm` modülünden, Runner modelleri process_manager.dropped üzerinden izlenir.
Kilit, llama-swap'ın `only:<id>+<id>` / `only:none` adlı profilleridir (config.yaml); tanımlı değilse
yalnızca geri kaldırma çalışır."""
import asyncio
import json
import os
import time

FILE = os.path.join(os.path.dirname(__file__), "..", "..", "data", "manual_models.json")
BOOT_ID = "/proc/sys/kernel/random/boot_id"
DENEME = 3      # art arda bu kadar başarısız açılıştan sonra bırakılır
BEKLE = 10      # düşen modelin belleği boşalsın diye ilk bekleme (sn); her denemede iki katına çıkar
SAGLAM = 120    # bu kadar açık kalan modelin deneme sayacı sıfırlanır (sn)

_durum: dict = {}  # ad -> {"n": deneme, "sonra": en erken deneme zamanı, "acik": açık görüldüğü an}


def _boot() -> str:
    try:
        with open(BOOT_ID) as f:
            return f.read().strip()
    except OSError:
        return ""


def load() -> list:
    """Bu açılışta elle açılmış kartlar. Bilgisayar yeniden başladıysa boş: model kendiliğinden yüklenmez."""
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        return [i for i in d["models"] if isinstance(i, str)] if d["boot"] == _boot() else []
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _yaz(ids: list):
    try:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with open(FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump({"boot": _boot(), "models": ids}, f)
        os.replace(FILE + ".tmp", FILE)
    except OSError as e:
        print(f"Manual model list could not be saved: {e}")


def add(id_: str, kapanan=()):
    """Kullanıcı kartı açtı; `kapanan`: onunla birlikte açık kalamayan kartlar."""
    _yaz([i for i in load() if i != id_ and i not in kapanan] + [id_])


def remove(id_: str):
    _durum.pop(id_, None)
    ids = load()
    if id_ in ids:
        _yaz([i for i in ids if i != id_])


def reset(ad: str):
    _durum.pop(ad, None)


def saglam(ad: str, now: float):
    d = _durum.get(ad)
    if d:
        d["acik"] = d["acik"] or now
        if now - d["acik"] >= SAGLAM:
            _durum.pop(ad)


def sirada(ad: str, now: float) -> bool:
    """Düşmüş modeli şimdi açmayı denemeli mi?"""
    d = _durum.setdefault(ad, {"n": 0, "sonra": now + BEKLE, "acik": None})
    d["acik"] = None
    return d["n"] < DENEME and now >= d["sonra"]


def denendi(ad: str, now: float):
    d = _durum[ad]
    d["n"] += 1
    d["sonra"] = now + BEKLE * 2 ** d["n"]


def bitti(ad: str) -> bool:
    return _durum.get(ad, {}).get("n", 0) >= DENEME


async def loop(tur, interval: int = 5):
    while True:
        try:
            await tur(time.time())
        except Exception as e:
            print(f"Manual model check failed: {type(e).__name__}: {e}")
        await asyncio.sleep(interval)
