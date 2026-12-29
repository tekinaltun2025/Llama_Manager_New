"""Safetensors motoru (vLLM): desteklenen modeller, dosya listesi, bellek ihtiyacı. Birimi farm.py yönetir."""
import json
import math
import os
from typing import Optional

from app.i18n import L

FORMATS = ("safetensors", "awq", "gptq")
QUANT = ("awq", "gptq")  # bu makinede denenen nicemlemeler
KV_BAYT = 4 * 1024**3
CONFIG_MAX = 4 * 1024**2  # daha büyük config.json model tanımı değildir, okunmaz
UZANTILAR = (".safetensors", ".json", ".model", ".txt", ".tiktoken", ".jinja")
CFG: Optional[dict] = None  # farm_defaults.json "vllm" bloğu; farm.py açılışta atar

with open(os.path.join(os.path.dirname(__file__), "..", "vllm_architectures.json"), encoding="utf-8") as _f:
    MIMARILER = set(json.load(_f))


def motor() -> Optional[dict]:
    """Ayar bloğu; blok ya da ikili yoksa None."""
    return CFG if CFG and os.path.isfile(CFG["bin"]) else None


def need_gb(weight_bytes: int) -> float:
    """Ağırlıklar + 4 GiB KV önbelleği + 4 GiB motor."""
    return weight_bytes / 1024**3 + 8


def check(config, agirlik: bool) -> Optional[str]:
    """Açılamıyorsa neden, açılabiliyorsa None."""
    if not isinstance(config, dict):
        return L("Unsupported model: it has no readable config.json.", "Desteklenmeyen model: okunabilir bir config.json yok.")
    if not agirlik:
        return L("Unsupported model: it has no safetensors files.", "Desteklenmeyen model: safetensors dosyası yok.")
    mimari = config.get("architectures")
    if not isinstance(mimari, list) or not any(isinstance(a, str) and a in MIMARILER for a in mimari):
        return L("Unsupported model: vLLM does not know this architecture.", "Desteklenmeyen model: vLLM bu mimariyi tanımıyor.")
    metin = config.get("text_config")
    for c in (config, metin if isinstance(metin, dict) else {}):
        q = c.get("quantization_config")
        if q is not None and (not isinstance(q, dict) or q.get("quant_method") not in QUANT):
            return L("Unsupported model: only AWQ and GPTQ quantization can be opened.",
                     "Desteklenmeyen model: yalnızca AWQ ve GPTQ nicemlemesi açılabilir.")
    return None


def agirliklar(adlar: list) -> list:
    """Ağırlık dosyaları; model*.safetensors varken consolidated*.safetensors aynı ağırlığın kopyasıdır."""
    out = [a for a in adlar if a.endswith(".safetensors")]
    return [a for a in out if not a.startswith("consolidated")] if any(a.startswith("model") for a in out) else out


def dosya_listesi(boyutlar: dict) -> list:
    """Depodan inecek kök dosyalar (ad -> boyut). config.json ilk: işçi onu en son adlandırır,
    yani "config.json var" = model tam."""
    adlar = [a for a, b in boyutlar.items()
             if "/" not in a and not a.startswith(".") and a.endswith(UZANTILAR) and b != 0]
    agirlik = set(agirliklar(adlar))
    return sorted((a for a in adlar if not a.endswith(".safetensors") or a in agirlik), key=lambda a: (a != "config.json", a))


def models() -> dict:
    """İndirilmiş ve açılabilen modeller: klasör adı -> ağırlık baytı."""
    out = {}
    try:
        kok = CFG["models_dir"]
        klasorler = sorted(os.listdir(kok), key=str.lower)
    except (OSError, TypeError):
        return out
    for ad in klasorler:
        yol = os.path.join(kok, ad)
        try:
            with open(os.path.join(yol, "config.json"), encoding="utf-8") as f:
                config = json.load(f)
            bayt = sum(os.path.getsize(os.path.join(yol, a)) for a in agirliklar(os.listdir(yol)))
        except (OSError, ValueError, RecursionError):
            continue
        if not check(config, bayt > 0):
            out[ad] = bayt
    return out


def komut(model: str, gerekli_gb: float) -> list:
    """Modeli kendi kullanıcı biriminde açan systemd-run komutu."""
    venv = os.path.dirname(CFG["bin"])
    return ["systemd-run", "--user", "--unit", CFG["unit"].removesuffix(".service"), "--collect",
            "-p", f"MemoryMax={math.ceil(gerekli_gb) + 8}G", "-p", "MemorySwapMax=0", "-p", "TimeoutStopSec=20",
            "-p", "UnsetEnvironment=HSA_OVERRIDE_GFX_VERSION", "--setenv=HF_HUB_OFFLINE=1",
            "--setenv=VLLM_NO_USAGE_STATS=1", f"--setenv=PATH={venv}:/usr/bin:/bin",
            CFG["bin"], "serve", os.path.join(CFG["models_dir"], model), "--served-model-name", model,
            "--host", "127.0.0.1", "--port", str(CFG["port"]), "--kv-cache-memory-bytes", str(KV_BAYT),
            "--max-model-len", "auto", "--max-num-seqs", "4"]
