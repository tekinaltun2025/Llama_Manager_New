"""Ortak bellek denetimi: bir model başlatılmadan önce yeterli boş bellek var mı?"""
import glob
import os
import re

from fastapi import HTTPException

from app.i18n import L
from app.services import user_settings
from app.services.gguf_metadata import kv_cache_bytes, mtp_bytes

BAGLAM_PAYI = 1.2  # dosya boyutuna eklenen bağlam (KV önbelleği) payı
PAY_TAVANI = 8 * 1024**3  # büyük modelde %20 gerçeğin çok üstüne çıkar


def bos_gb() -> float:
    with open("/proc/meminfo") as f:
        return int(re.search(r"MemAvailable:\s+(\d+)", f.read()).group(1)) / 1024**2


def _parcalar(path: str) -> list:
    """Dosyanın kendisi; çok parçalıysa (-0000K-of-0000N) tüm parçalar. Eksik parça: OSError."""
    path = os.path.realpath(path)
    parts = re.match(r"^(.*)-\d{5}-of-(\d{5})(\.gguf)$", path)
    xs = glob.glob(glob.escape(parts.group(1)) + "-?????-of-" + parts.group(2) + parts.group(3)) if parts else [path]
    if parts and len(xs) != int(parts.group(2)):
        raise FileNotFoundError(path)
    return sorted(xs)


def dosya_bayt(path: str) -> int:
    """Dosya boyutu, tüm parçalarıyla. Eksik dosya ya da parça: OSError."""
    return sum(os.path.getsize(x) for x in _parcalar(path))


def gerekli_gb(paths: list, n_ctx: int = 0, type_k: str = "", type_v: str = "", n_parallel: int = 1,
               mtp: bool = False) -> float:
    """Model (+ mmproj) dosyaları + bağlam payı (%20, en çok 8 GiB), GB. Bağlamın kendisi bu paydan büyükse dosyalar + bağlam.
    `paths[0]` modeldir; bağlam bilinmiyorsa (0) ya da başlık okunamıyorsa yalnızca pay.
    `mtp`: motor modelin hızlandırma (MTP) bloklarını da yüklüyor; yüklemiyorsa sayılmaz."""
    dosya = sum(dosya_bayt(p) for p in paths)
    if paths and not mtp:
        dosya -= mtp_bytes(_parcalar(paths[0]))
    baglam = kv_cache_bytes(os.path.realpath(paths[0]), n_ctx, type_k, type_v, n_parallel) if paths else 0
    return max(min(dosya * BAGLAM_PAYI, dosya + PAY_TAVANI), dosya + baglam) / 1024**3


def kontrol(gerekli: float, bos: float):
    """Sığmıyorsa 409 (gereken ve boş GB ile). Pay: Ayarlar'daki bellek güvenlik payı."""
    if gerekli > bos - user_settings.load()["memory_margin_gb"]:
        gerekli, bos, pay = (x * 1024**3 / 1e9 for x in (gerekli, bos, user_settings.load()["memory_margin_gb"]))  # hesap GiB, gösterim GB
        raise HTTPException(status_code=409, detail=(
            L(f"Not enough memory: need ~{gerekli:.1f} GB, free {bos:.1f} GB, safety margin {pay:.1f} GB. Stop another model first.",
              f"Yeterli bellek yok: gereken ~{gerekli:.1f} GB, boş {bos:.1f} GB, güvenlik payı {pay:.1f} GB. Önce başka bir modeli durdur.")))
