"""GGUF Hub'ın aradığı model türleri ve bu makinede açılıp açılamadıkları."""
import glob
import platform

from app.i18n import L
from app.services import vllm

DRM_VENDORS = "/sys/class/drm/card*/device/vendor"
CPUINFO = "/proc/cpuinfo"
GPU_IDS = {"0x10de": "nvidia", "0x1002": "amd", "0x8086": "intel"}

# id (Hugging Face etiketi) -> (görünen ad, donanım koşulu)
FORMATS = {
    "gguf": ("GGUF", None),
    "safetensors": ("Safetensors", "nvidia_amd"),
    "awq": ("AWQ", "nvidia_amd"),
    "gptq": ("GPTQ", "nvidia_amd"),
    "bitsandbytes": ("bitsandbytes", "nvidia_amd"),
    "exl2": ("EXL2", "nvidia_amd"),
    "exl3": ("EXL3", "nvidia"),
    "onnx": ("ONNX", None),
    "ctranslate2": ("CTranslate2", None),
    "mlc-llm": ("MLC", "gpu"),
    "openvino": ("OpenVINO", "intel"),
    "mlx": ("MLX", "apple"),
    "tensorrt-llm": ("TensorRT-LLM", "nvidia"),
    "litert": ("LiteRT", "device"),
    "executorch": ("ExecuTorch", "device"),
}


def _gpus() -> set:
    found = set()
    for path in glob.glob(DRM_VENDORS):
        try:
            with open(path) as f:
                found.add(GPU_IDS.get(f.read().strip()))
        except OSError:
            pass
    return found - {None}


def _intel_cpu() -> bool:
    try:
        with open(CPUINFO) as f:
            return "GenuineIntel" in f.read()
    except OSError:
        return False


def _apple() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def list_formats() -> list:
    """Tür tablosu; durum: ready, hardware (donanım tutmuyor) ya da software (motor henüz yok)."""
    gpus = _gpus()
    needs = {
        "nvidia_amd": (bool(gpus & {"nvidia", "amd"}), L("an NVIDIA or AMD GPU", "NVIDIA ya da AMD ekran kartı")),
        "nvidia": ("nvidia" in gpus, L("an NVIDIA GPU", "NVIDIA ekran kartı")),
        "gpu": (bool(gpus), L("a GPU", "bir ekran kartı")),
        "intel": ("intel" in gpus or _intel_cpu(), L("an Intel processor or GPU", "Intel işlemci ya da ekran kartı")),
        "apple": (_apple(), L("an Apple Silicon Mac", "Apple Silicon Mac")),
        "device": (False, L("a phone or embedded device", "telefon ya da gömülü cihaz")),
    }
    out = []
    for fid, (name, need) in FORMATS.items():
        ok, what = needs[need] if need else (True, "")
        if not ok:
            status, reason = "hardware", L(f"Unsupported hardware: needs {what}", f"Desteklenmeyen donanım: {what} gerekir")
        elif fid != "gguf" and not (fid in vllm.FORMATS and vllm.motor()):
            status, reason = "software", L("Unsupported software: this panel has no engine for it yet",
                                           "Desteklenmeyen yazılım: bu panelde motoru henüz yok")
        else:
            status, reason = "ready", None
        out.append({"id": fid, "name": name, "status": status, "reason": reason})
    return out
