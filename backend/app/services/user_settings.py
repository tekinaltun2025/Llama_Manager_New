"""Arayüzden değiştirilebilen ayarlar (backend/data/settings.json). Gizli bilgi tutulmaz."""
import json
import os

from fastapi import HTTPException

from app.i18n import L

FILE = os.path.join(os.path.dirname(__file__), "..", "..", "data", "settings.json")
DEFAULTS = {
    "language": "en",
    "memory_margin_gb": 8,
    "runner_default_ctx": 4096,
    "runner_default_gpu_layers": 99,
    "idle_unload_minutes": 0,
    "startup_preset": None,
    "auto_restart": [],  # düşerse geri kaldırılacak çiftlik kartları
    "startup_cards": [],  # açılışta çalıştırılacak kartlar (kombin seçiliyse yok sayılır)
    "saved_modes": {},  # düzen kimliği -> [{"id": kart, "model": model ya da None}]
}
RANGES = {
    "memory_margin_gb": (0, 64),
    "runner_default_ctx": (256, 1048576),
    "runner_default_gpu_layers": (0, 999),
    "idle_unload_minutes": (0, 1440),
}


def _check(key, value, presets) -> bool:
    if key == "language":
        return value in ("en", "tr")
    if key == "startup_preset":
        return value is None or (isinstance(value, str) and (presets is None or value in presets))
    if key in ("auto_restart", "startup_cards"):
        return isinstance(value, list) and all(isinstance(i, str) for i in value)
    if key == "saved_modes":
        return isinstance(value, dict) and all(
            (presets is None or ad in presets) and isinstance(kayit, list) and kayit and all(
                isinstance(e, dict) and e.keys() == {"id", "model"} and isinstance(e["id"], str)
                and (e["model"] is None or isinstance(e["model"], str)) for e in kayit)
            for ad, kayit in value.items())
    lo, hi = RANGES[key]
    return isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi


def load(presets=None) -> dict:
    """Kayıtlı ayarlar; dosya yoksa ya da bozuksa varsayılanlar (geçersiz değer varsayılana döner)."""
    try:
        with open(FILE, encoding="utf-8") as f:
            saved = json.load(f)
        if not isinstance(saved, dict):
            saved = {}
    except Exception:  # bozuk, çok derin iç içe (RecursionError) vb.: asla istek bozulmasın
        saved = {}
    out = dict(DEFAULTS)
    for k, v in saved.items():
        if k == "saved_modes" and isinstance(v, dict):  # yalnızca bozuk düzen atılır, diğer kayıtlar kalır
            v = {ad: x for ad, x in v.items() if _check(k, {ad: x}, presets)}
        if k in DEFAULTS and _check(k, v, presets):
            out[k] = v
    return out


def update(changes, presets) -> dict:
    """Değişiklikleri denetler ve atomik yazar. Bilinmeyen anahtar ya da geçersiz değer: 400."""
    if not isinstance(changes, dict):
        raise HTTPException(status_code=400, detail=L("Settings must be an object.", "Ayarlar bir nesne olmalı."))
    for k, v in changes.items():
        if k not in DEFAULTS:
            raise HTTPException(status_code=400, detail=L(f"Unknown setting: {k}", f"Bilinmeyen ayar: {k}"))
        if not _check(k, v, presets):
            raise HTTPException(status_code=400, detail=L(f"Invalid value for {k}.", f"{k} için geçersiz değer."))
    data = {**load(presets), **changes}
    try:
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        with open(FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(FILE + ".tmp", FILE)
    except OSError as e:
        try:
            os.unlink(FILE + ".tmp")
        except OSError:
            pass
        raise HTTPException(status_code=500, detail=L(f"Settings could not be saved: {e.strerror or e}",
                                                      f"Ayarlar kaydedilemedi: {e.strerror or e}"))
    return data
