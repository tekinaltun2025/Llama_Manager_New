"""Kaynak klasörlerdeki (varsayılan: LM Studio) ve kullanıcının eklediği klasörlerdeki modelleri
modeller klasörüne kısayol olarak ekler; hedefi kaybolan kısayolu kaldırır."""
import asyncio
import getpass
import json
import os
import re
import threading
import time

from fastapi import HTTPException

from app.config import settings
from app.i18n import L
from app.services import user_settings
from app.services.gguf_metadata import is_listable_model

INTERVAL = 30  # saniye
_kilit = threading.Lock()  # döngü ve "yeniden göster" aynı anda taramasın
_PART = re.compile(r"^(.*)-\d{5}-of-(\d{5})\.gguf$")
_ATLA = {"node_modules", "site-packages", "__pycache__", "lost+found"}  # yalnızca eklenen klasörlerde
_SISTEM = ("/proc", "/sys", "/dev")
_durum = {}  # klasör yolu -> son tarama bilgisi
_liste_kilidi = threading.Lock()  # model_folders.json oku-yaz; tarama kilidinden ayrı (liste beklemesin)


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
    _write_json(_hidden_file(), sorted(names))


def _write_json(path: str, data: list):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(path + ".tmp", path)


def _folders_file() -> str:
    return os.path.join(os.path.dirname(user_settings.FILE), "model_folders.json")


def folders() -> list:
    """Kullanıcının eklediği model klasörleri; dosya yoksa ya da bozuksa boş."""
    try:
        with open(_folders_file(), encoding="utf-8") as f:
            data = json.load(f)
        return [p for p in data if isinstance(p, str) and p.isprintable() and os.path.isabs(p)] if isinstance(data, list) else []
    except Exception:
        return []


def _builtin() -> list:
    return [os.path.abspath(os.path.expanduser(r)) for r in settings.MODEL_SOURCE_DIRS.split(":") if r]


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def is_external(path: str) -> bool:
    """Dosyanın kendisi takılıp çıkarılan bir diskte mi (kısayol izlenir)."""
    return os.path.realpath(path).startswith(("/run/media/", "/media/"))


def _state(folder: str) -> dict:
    return _durum.setdefault(folder, {"found": None, "next": 0, "missing": False, "pending": False, "running": False})


def _kacak(path: str, root: str) -> bool:
    """Sistem klasörüne ya da taranan kökün kendisine/üstüne giden klasör kısayolu (ör. Wine z: -> /)."""
    if not os.path.islink(path):
        return False
    real = os.path.realpath(path)
    return _inside(root, real) or any(_inside(real, x) for x in _SISTEM)


def _walk(root: str, user: bool = False):
    """Klasördeki modeller: her biri parça yollarının listesi. Eksik parçalı modeller atlanır."""
    seen, base, top = set(), os.path.realpath(settings.MODELS_DIR), os.path.realpath(root)
    for d, dirs, files in os.walk(root, followlinks=True):
        real = os.path.realpath(d)
        if real in seen or (user and real == base):  # kısayol döngüsü ya da panelin kendi kısayolları
            dirs[:] = []
            continue
        seen.add(real)
        if user:  # gizli ve paket klasörleri taranmaz
            dirs[:] = [x for x in dirs if not x.startswith(".") and x not in _ATLA
                       and not _kacak(os.path.join(d, x), top)]
        for f in sorted(files):
            # dflash-/mtp-: tek başına çalışmayan yardımcı (taslak) modeller
            # UTF-8 olmayan adlar JSON yanıtlarını bozar
            if not is_listable_model(f) or f.lower().startswith(("dflash-", "mtp-")) or not f.isprintable():
                continue
            m = _PART.match(f)  # is_listable_model 2+ parçaları zaten eler
            names = [f"{m[1]}-{i:05d}-of-{m[2]}.gguf" for i in range(1, int(m[2]) + 1)] if m else [f]
            paths = [os.path.join(d, n) for n in names]
            if paths and all(os.path.isfile(p) for p in paths):
                yield paths


def _sources():
    """Önce MODEL_SOURCE_DIRS (her turda), sonra eklenen klasörler. Eklenen klasör, son taraması uzun
    sürdüyse seyrek taranır; arada önceki sonuç kullanılır. Bağlı olmayan klasör sessizce atlanır."""
    for root in _builtin():
        found = list(_walk(root))
        _state(root)["found"] = found
        yield from found
    for folder in folders():
        st = _state(folder)
        if not os.path.isdir(folder):
            st.update(missing=True, pending=False)
            continue
        if st["found"] is None or st["missing"] or st["pending"] or time.monotonic() >= st["next"]:
            st.update(running=True, missing=False, pending=False)
            try:
                start = time.monotonic()
                st["found"] = list(_walk(folder, user=True))
                end = time.monotonic()
                st["next"] = end + max(INTERVAL, 20 * (end - start))
            finally:
                st["running"] = False
        yield from (p for p in st["found"] if all(os.path.isfile(x) for x in p))


def sync() -> list:
    """Hedefi kaybolmuş kısayolları kaldırır, eksik kısayolları ekler, eklenen model adlarını döndürür.
    Var olan dosyalara dokunmaz."""
    with _kilit:
        return _sync()


def _sync() -> list:
    base = settings.MODELS_DIR
    if not os.path.isdir(base):
        return []
    for f in os.listdir(base):  # silinen dosya / çıkarılan disk: yalnızca kısayol kaldırılır
        p = os.path.join(base, f)
        if not os.path.islink(p):
            continue
        parts, m = [p], _PART.match(f)
        if m and f.endswith(f"-00001-of-{m[2]}.gguf"):  # parçalı model: biri eksikse hepsinin kısayolu
            parts = [os.path.join(base, f"{m[1]}-{i:05d}-of-{m[2]}.gguf") for i in range(1, int(m[2]) + 1)]
        if not all(os.path.exists(x) for x in parts):
            for x in filter(os.path.islink, parts):
                os.unlink(x)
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


def listing() -> dict:
    out = []
    for path, builtin in [(p, True) for p in _builtin()] + [(p, False) for p in folders()]:
        st = _durum.get(path) or {}
        exists, found = os.path.isdir(path), st.get("found")
        out.append({"path": path, "builtin": builtin, "exists": exists,
                    "models": None if found is None else len(found),
                    "scanning": exists and bool(found is None or st.get("missing") or st.get("pending") or st.get("running"))})
    return {"folders": out}


def _hata(en: str, tr: str):
    raise HTTPException(status_code=400, detail=L(en, tr))


def add_folder(path: str):
    """Klasörü denetleyip listeye yazar; taramayı çağıran başlatır."""
    p = os.path.expanduser(path)
    if not p.isprintable() or not os.path.isabs(p):
        _hata("Enter a full folder path.", "Klasörün tam yolunu yaz.")
    p = os.path.abspath(p)
    if not os.path.isdir(p):
        _hata("Folder not found.", "Klasör bulunamadı.")
    if not os.access(p, os.R_OK | os.X_OK):
        _hata("This folder cannot be read.", "Bu klasör okunamıyor.")
    real = os.path.realpath(p)
    if real == "/" or any(_inside(real, x) for x in _SISTEM):
        _hata("This system folder cannot be added.", "Bu sistem klasörü eklenemez.")
    if _inside(real, os.path.realpath(settings.MODELS_DIR)):
        _hata("This is the panel's own models folder.", "Bu, panelin kendi model klasörü.")
    with _liste_kilidi:
        items = folders()
        if any(os.path.realpath(x) == real for x in _builtin() + items):
            _hata("This folder is already in the list.", "Bu klasör zaten listede.")
        _durum.pop(p, None)
        _write_json(_folders_file(), items + [p])


def remove_folder(path: str):
    """Klasörü listeden ve yalnızca ona ait kısayolları modeller klasöründen kaldırır. Dosyalar silinmez."""
    if path in _builtin():
        _hata("Default folders cannot be removed.", "Varsayılan klasörler kaldırılamaz.")
    with _liste_kilidi:
        items = folders()
        if path not in items:
            _hata("This folder is not in the list.", "Bu klasör listede değil.")
        items.remove(path)
        _write_json(_folders_file(), items)
    with _kilit:  # süren tarama bitsin; yoksa kaldırılan kısayolları yeniden ekleyebilir
        found = (_durum.pop(path, None) or {}).get("found")
        if found is None and os.path.isdir(path):
            found = list(_walk(path, user=True))
        # Yol önekine değil tarama sonucuna bakılır: model klasöre kısayolla bağlı olabilir
        gone = {os.path.realpath(p) for paths in found or [] for p in paths}
        gone -= {os.path.realpath(p) for src in _builtin() + folders()
                 for paths in (_durum.get(src) or {}).get("found") or [] for p in paths}
        base = settings.MODELS_DIR
        for f in os.listdir(base) if os.path.isdir(base) else []:
            link = os.path.join(base, f)
            if os.path.islink(link) and os.path.realpath(link) in gone:
                os.unlink(link)


def rescan():
    for folder in folders():
        _state(folder)["pending"] = True


def browse(path: str = None) -> dict:
    """Klasör seçici için alt klasörler; dosya adları hiç dönmez."""
    home = os.path.expanduser("~")
    p = os.path.expanduser(path) if path else home
    if not p.isprintable() or not os.path.isabs(p) or not os.path.isdir(p):
        _hata("Folder not found.", "Klasör bulunamadı.")
    p = os.path.abspath(p)

    def subdirs(d):
        with os.scandir(d) as it:
            found = [{"name": e.name, "path": e.path} for e in it
                     if e.name.isprintable() and not e.name.startswith(".")
                     and os.path.isdir(e.path) and os.access(e.path, os.R_OK | os.X_OK)]
        return sorted(found, key=lambda x: x["name"].lower())

    try:
        dirs = subdirs(p)
    except OSError:
        _hata("This folder cannot be read.", "Bu klasör okunamıyor.")
    places = [{"name": os.path.basename(home) or home, "path": home}]
    for root in (f"/run/media/{getpass.getuser()}", f"/media/{getpass.getuser()}", "/mnt"):
        try:
            places += subdirs(root)
        except OSError:
            pass
    return {"path": p, "parent": None if p == "/" else os.path.dirname(p), "dirs": dirs, "places": places}


async def loop():
    while True:
        try:
            if added := await asyncio.to_thread(sync):
                print(f"New models linked: {', '.join(added)}")
        except Exception as e:  # tarama hatası paneli durdurmasın
            print(f"Model scan failed: {e}")
        await asyncio.sleep(INTERVAL)
