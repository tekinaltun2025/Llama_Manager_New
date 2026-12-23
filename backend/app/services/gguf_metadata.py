import re
"""GGUF binary header metadata inspector."""
import mmap
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from gguf import LlamaFileType
from pydantic import BaseModel


class GGUFMetadata(BaseModel):
    architecture: str
    block_count: int
    context_length: int
    embedding_length: int
    vocab_size: int
    file_type: str
    tensor_count: int
    kv_count: int
    chat_template: Optional[str] = None
    mmproj_path: Optional[str] = None
    lora_adapters: List[str] = []


_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


def _read_kv(mm: mmap.mmap, off: int, vtype: int, keep: bool) -> Tuple[Any, int]:
    """Tek değeri oku. Diziler için yalnızca eleman sayısı döner (değerler atlanır)."""
    if vtype in _SCALARS:
        fmt = _SCALARS[vtype]
        n = struct.calcsize(fmt)
        return struct.unpack_from(fmt, mm, off)[0], off + n
    if vtype == 8:
        (n,) = struct.unpack_from("<Q", mm, off)
        off += 8
        val = bytes(mm[off:off + n]).decode("utf-8", errors="replace") if keep else None
        return val, off + n
    if vtype == 9:
        etype, count = struct.unpack_from("<IQ", mm, off)
        off += 12
        if etype in _SCALARS:
            return count, off + count * struct.calcsize(_SCALARS[etype])
        for _ in range(count):
            _, off = _read_kv(mm, off, etype, False)
        return count, off
    raise ValueError(f"Bilinmeyen GGUF değer türü: {vtype}")


_QUANT = re.compile(r"(?<![A-Za-z0-9])([IT]?Q\d(?:_[A-Za-z0-9]+)*|MXFP4|BF16|F16|F32)(?![A-Za-z0-9])", re.I)


def _quant_from_name(file_path: str) -> str:
    """Dosya adındaki niceleme etiketi (Q4_K_M, IQ4_XS, BF16...), yoksa "unknown"."""
    found = _QUANT.findall(Path(file_path).name)
    return found[-1].upper() if found else "unknown"


def read_gguf_metadata(file_path: str) -> Dict[str, Any]:
    """GGUF başlığını oku (mmap; tensör verisi okunmaz). Eksik alan hata vermez.

    gguf.GGUFReader kullanılmıyor: kurulu gguf 0.10.0, numpy 2.x ile çalışmıyor.
    """
    kv: Dict[str, Any] = {}
    with open(file_path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
        magic, _version, tensor_count, kv_count = struct.unpack_from("<4sIQQ", mm, 0)
        if magic != b"GGUF":
            raise ValueError("GGUF magic invalid")
        off = 24
        for _ in range(kv_count):
            (klen,) = struct.unpack_from("<Q", mm, off)
            key = bytes(mm[off + 8:off + 8 + klen]).decode("utf-8", errors="replace")
            off += 8 + klen
            (vtype,) = struct.unpack_from("<I", mm, off)
            kv[key], off = _read_kv(mm, off + 4, vtype, True)

    arch = kv.get("general.architecture") or "unknown"
    ft = kv.get("general.file_type")
    try:
        ft = LlamaFileType(ft).name.replace("MOSTLY_", "") if ft is not None else "unknown"
    except ValueError:  # okuyucunun tanımadığı tür: dosya adındaki etikete düş
        ft = _quant_from_name(file_path)
    return {
        "architecture": arch,
        "block_count": kv.get(f"{arch}.block_count") or 0,
        "context_length": kv.get(f"{arch}.context_length") or 0,
        "embedding_length": kv.get(f"{arch}.embedding_length") or 0,
        "vocab_size": kv.get("tokenizer.ggml.tokens") or 0,
        "file_type": ft,
        "tensor_count": tensor_count,
        "kv_count": kv_count,
        "chat_template": kv.get("tokenizer.chat_template"),
        "rope_type": kv.get(f"{arch}.rope.scaling.type"),
    }


def detect_mmproj(model_dir: str, model_filename: str) -> Optional[str]:
    """Look for an accompanying mmproj.gguf file in the same directory."""
    base = Path(model_filename).stem
    directory = Path(model_dir)
    candidates = [
        directory / f"{base}.mmproj.gguf",
        directory / "mmproj.gguf",
        directory / f"{base}-mmproj.gguf",
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return None


def detect_lora_adapters(model_dir: str) -> List[str]:
    """Look for LoRA adapter files (*.gguf with lora in name) in the same directory."""
    directory = Path(model_dir)
    adapters: List[str] = []
    if directory.exists():
        for f in directory.iterdir():
            name = f.name.lower()
            if name.endswith(".gguf") and ("lora" in name or "adapter" in name):
                adapters.append(str(f))
    return adapters


def is_listable_model(filename: str) -> bool:
    """Listede gösterilecek mi: mmproj ve çok parçalı modellerin 2+ parçaları gizlenir."""
    if not filename.endswith(".gguf") or "mmproj" in filename.lower():
        return False
    m = re.search(r"-(\d{5})-of-\d{5}\.gguf$", filename)
    return not m or m.group(1) == "00001"
