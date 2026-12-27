"""Kaynak klasörlerdeki (varsayılan: LM Studio) yeni modelleri modeller klasörüne kısayol olarak ekler."""
import asyncio
import json
import os
import re
import threading

from app.config import settings
from app.services import user_settings
from app.services.gguf_metadata import is_listable_model

INTERVAL = 30  # saniye
_kilit = threading.Lock()  # döngü ve "yeniden göster" aynı anda taramasın
_PART = re.compile(r"^(.*)-\d{5}-of-(\d{5})\.gguf$")


def _hidden_file() -> str:
    return os.path.join(os.path.dirname(user_settings.FILE), "hidden_models.json")


def _hidden() -> set:
    """Panelden silinen modellerin adları; bunlar yeniden eklenmez (başka kopyası olsa da)."""
    try:
        with open(_hidden_file(), encoding="utf-8") as f:
            return {p for p in json.load(f) if isinstance(p, str)}
    except Exception:  # yok ya da bozuk
        return set()


def hide(name: str):
    _write(_hidden() | {name})


def restore(name: str) -> bool:
    """Modeli yeniden gösterir (kaynak klasördeyse kısayolu hemen eklenir). Gizli değilse False."""
    if name not in _hidden():
        return False
    _write(_hidden() - {name})
    sync()
    return True


def _write(names: set):
    data = sorted(names)
    os.makedirs(os.path.dirname(_hidden_file()), exist_ok=True)
    with open(_hidden_file() + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(_hidden_file() + ".tmp", _hidden_file())


def _sources():
    """Kaynaklardaki modeller: her biri parça yollarının listesi. Eksik parçalı modeller atlanır."""
    for root in filter(None, settings.MODEL_SOURCE_DIRS.split(":")):
        seen = set()
        for d, dirs, files in os.walk(os.path.abspath(os.path.expanduser(root)), followlinks=True):
            real = os.path.realpath(d)
            if real in seen:  # kısayol döngüsü
                dirs[:] = []
                continue
            seen.add(real)
            for f in sorted(files):
                # dflash-/mtp-: tek başına çalışmayan yardımcı (taslak) modeller
                # UTF-8 olmayan adlar JSON yanıtlarını bozar
                if not is_listable_model(f) or f.lower().startswith(("dflash-", "mtp-")) or not f.isprintable():
                    continue
                m = _PART.match(f)
                names = [f"{m[1]}-{i:05d}-of-{m[2]}.gguf" for i in range(1, int(m[2]) + 1)] if m else [f]
                paths = [os.path.join(d, n) for n in names]
                if paths and all(os.path.isfile(p) for p in paths):
                    yield paths


def sync() -> list:
    """Eksik kısayolları ekler, eklenen model adlarını döndürür. Var olan dosyalara dokunmaz;
    yalnızca hedefi kaybolmuş (taşınmış) bir kısayolun yerine yenisini koyar."""
    with _kilit:
        return _sync()


def _sync() -> list:
    base = settings.MODELS_DIR
    if not os.path.isdir(base):
        return []
    have = {os.path.realpath(os.path.join(base, f)) for f in os.listdir(base)}
    hidden, added = _hidden(), []
    for paths in _sources():
        real = os.path.realpath(paths[0])
        if real in have or os.path.basename(paths[0]) in hidden:
            continue
        links = [(p, os.path.join(base, os.path.basename(p))) for p in paths]
        if any(os.path.exists(l) and os.path.realpath(l) != os.path.realpath(p) for p, l in links):
            continue  # aynı adlı başka bir model zaten listede
        for p, link in reversed(links):  # ilk parça en son: liste yarım model göstermesin
            if not os.path.exists(link):
                if os.path.islink(link):
                    os.unlink(link)
                os.symlink(p, link)
        have.add(real)
        added.append(os.path.basename(paths[0]))
    return added


async def loop():
    while True:
        try:
            if added := await asyncio.to_thread(sync):
                print(f"New models linked: {', '.join(added)}")
        except Exception as e:  # tarama hatası paneli durdurmasın
            print(f"Model scan failed: {e}")
        await asyncio.sleep(INTERVAL)
