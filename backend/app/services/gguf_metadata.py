"""GGUF binary header metadata inspector."""
import mmap
import os
import re
import struct
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from gguf import LlamaFileType

from app.config import settings


_SCALARS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


def _read_kv(mm: mmap.mmap, off: int, vtype: int, keep: bool) -> Tuple[Any, int]:
    """Tek değeri oku. Kısa sayı dizileri (katman başına değerler) liste, diğerleri eleman sayısı döner."""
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
            fmt = f"<{count}{_SCALARS[etype][1]}"
            end = off + struct.calcsize(fmt)
            return (list(struct.unpack_from(fmt, mm, off)) if count <= 1024 else count), end
        for _ in range(count):
            _, off = _read_kv(mm, off, etype, False)
        return count, off
    raise ValueError(f"Bilinmeyen GGUF değer türü: {vtype}")


_QUANT = re.compile(r"(?<![A-Za-z0-9])([IT]?Q\d(?:_[A-Za-z0-9]+)*|MXFP4|BF16|F16|F32)(?![A-Za-z0-9])", re.I)


def _quant_from_name(file_path: str) -> str:
    """Dosya adındaki niceleme etiketi (Q4_K_M, IQ4_XS, BF16...), yoksa "unknown"."""
    found = _QUANT.findall(Path(file_path).name)
    return found[-1].upper() if found else "unknown"


def _header(file_path: str) -> Tuple[Dict[str, Any], int, int, int]:
    """(alanlar, tensör sayısı, alan sayısı, tensör tablosunun yeri). Dosya değişmedikçe bir kez okunur."""
    st = os.stat(file_path)
    return _read_header(file_path, st.st_size, st.st_mtime_ns)


@lru_cache(maxsize=512)
def _read_header(file_path: str, _size: int, _mtime: int) -> Tuple[Dict[str, Any], int, int, int]:
    """GGUF başlığını oku (mmap; tensör verisi okunmaz).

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
    return kv, tensor_count, kv_count, off


def read_gguf_metadata(file_path: str) -> Dict[str, Any]:
    """Model kartının başlık bilgileri. Eksik alan hata vermez."""
    kv, tensor_count, kv_count, _ = _header(file_path)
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


_KV_BYTES = {"f32": 4, "f16": 2, "bf16": 2, "f8_e4m3": 1, "q8_0": 34 / 32, "q5_1": 24 / 32, "q5_0": 22 / 32,
             "q4_1": 20 / 32, "q4_0": 18 / 32, "iq4_nl": 18 / 32}
# Kayan pencereli mimariler: her N katmandan biri tam bağlam tutar (başlıkta yazmıyorsa llama.cpp'nin sabiti)
_SWA_PERIOD = {"gemma2": 2, "gemma3": 6, "gemma3n": 5, "cohere2": 4, "gpt-oss": 2}


def kv_cache_bytes(file_path: str, n_ctx: int, type_k: str = "", type_v: str = "", n_parallel: int = 1) -> int:
    """Bağlam (KV önbelleği) için tahmini bayt. Başlık okunamazsa ya da bağlam bilinmiyorsa 0.
    `-c` tüm yuvaların toplamıdır; yuva sayısı yalnızca kayan pencereyi büyütür (0: llama-server seçer, 4)."""
    if not n_ctx:
        return 0
    try:
        kv = _header(file_path)[0]
        arch = kv["general.architecture"]
        layers = kv[f"{arch}.block_count"] - (kv.get(f"{arch}.attention.shared_kv_layers") or 0)

        def attn(name, default=None):
            return kv.get(f"{arch}.attention.{name}") or default

        def per_layer(v, i):
            return v[i] if isinstance(v, list) else v

        heads = attn("head_count")
        heads_kv = attn("head_count_kv", heads)
        recurrent, interval = attn("recurrent_layers"), kv.get(f"{arch}.full_attention_interval")
        window, pattern = attn("sliding_window"), attn("sliding_window_pattern", _SWA_PERIOD.get(arch))
        size_k = _KV_BYTES.get((type_k or "f16").lower(), 2)
        size_v = _KV_BYTES.get((type_v or "f16").lower(), 2)
        total = 0.0
        for i in range(layers):
            if recurrent[i] if isinstance(recurrent, list) else interval and (i + 1) % interval:
                continue  # bağlamla büyümeyen katman
            swa = bool(window and pattern and (pattern[i] if isinstance(pattern, list) else (i + 1) % pattern))
            cells = min(n_ctx, (window + 512) * (n_parallel or 4)) if swa else n_ctx
            head = kv[f"{arch}.embedding_length"] // per_layer(heads, i) if per_layer(heads, i) else 0
            k, v = attn("key_length", head), attn("value_length", head)
            if swa:
                k, v = attn("key_length_swa", k), attn("value_length_swa", v)
            total += cells * per_layer(heads_kv, i) * (k * size_k + v * size_v)
        return int(total)
    except Exception:  # bozuk ya da tanınmayan başlık: çağıran dosya boyutuna göre hesaplar
        return 0


def mtp_bytes(parts: List[str]) -> int:
    """Hızlandırma (MTP) bloklarının baytı: llama.cpp bunları yalnızca `--spec-type draft-mtp` ile yükler.
    `parts`: modelin bütün parçaları, sırayla. Okunamayan başlıkta 0."""
    try:
        kv = _header(parts[0])[0]
        arch = kv["general.architecture"]
        mtp, blocks = kv.get(f"{arch}.nextn_predict_layers") or 0, kv[f"{arch}.block_count"]
        if not 0 < mtp < blocks:
            return 0
        total = 0
        for path in parts:
            part_kv, tensor_count, _, off = _header(path)
            tensors = []  # (veri içindeki yeri, blok numarası)
            with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
                for _ in range(tensor_count):
                    name, off = _read_kv(mm, off, 8, True)
                    (dims,) = struct.unpack_from("<I", mm, off)
                    off += 4 + 8 * dims + 4
                    block = re.match(r"blk\.(\d+)\.", name)
                    tensors.append((struct.unpack_from("<Q", mm, off)[0], int(block[1]) if block else -1))
                    off += 8
            align = part_kv.get("general.alignment") or 32
            tensors.sort()
            ends = [start for start, _ in tensors[1:]] + [os.path.getsize(path) - (off + align - 1) // align * align]
            if tensors and ends[-1] < tensors[-1][0]:
                return 0  # dosya yarım kalmış
            total += sum(end - start for (start, block), end in zip(tensors, ends) if block >= blocks - mtp)
        return total
    except Exception:  # bozuk ya da tanınmayan başlık: çağıran dosyanın tamamını sayar
        return 0


_TAIL = re.compile(r"(^|[-_.])([IT]?Q\d(_[A-Za-z0-9]+)*|MXFP4|BF16|F16|F32|FP16|UD|i\d|imatrix|GGUF)$", re.I)


def _base(name: str) -> str:
    """Addaki model adı: parça eki, sondaki niceleme/işaret etiketleri atılır, ayraçlar tekleşir."""
    name = re.sub(r"-\d{5}-of-\d{5}$", "", name).strip("-_.")
    while (cut := _TAIL.sub("", name).strip("-_.")) != name:
        name = cut
    return re.sub(r"[-_.]+", "-", name).lower()


def _mmproj_base(stem: str) -> str:
    """"mmproj"dan önceki ad; yoksa sonraki (indirici `<depo>-mmproj-...` üretir)."""
    before, after = re.split("mmproj", stem, maxsplit=1, flags=re.I)
    return _base(before) or _base(after)


def find_mmproj(model_path: str) -> Optional[str]:
    """Modelin mmproj dosyası: ad eşleşmesi (gerçek ve kısayol klasörü); yoksa yalnızca kendi klasöründeki."""
    link = os.path.abspath(model_path)
    real = os.path.realpath(model_path)
    folders = {}  # klasör -> gguf adları; gerçek klasör önce
    for d in (os.path.dirname(real), os.path.dirname(link)):
        try:
            folders[d] = sorted(f for f in os.listdir(d)
                                if f.endswith(".gguf") and os.path.exists(os.path.join(d, f)))
        except OSError:
            pass
    stems = {os.path.basename(p)[:-5] for p in (real, link)}
    mms = {d: [f for f in files if "mmproj" in f.lower()] for d, files in folders.items()}

    def pick(d, cands):  # eşitlikte f16
        return os.path.join(d, next((f for f in cands if re.search(r"(^|[^a-z])f16", f.lower())), cands[0]))

    directory, own = os.path.dirname(real), None
    # Ortak Modeller klasöründeki ya da birden çok modelli klasördeki genel ad başkasının olabilir
    if mms.get(directory) and directory != os.path.realpath(settings.MODELS_DIR):
        others = {_base(f[:-5]) for f in folders[directory] if "mmproj" not in f.lower()
                  and not re.search(r"lora|adapter|draft|^(mtp|dflash)-|imatrix\.gguf$", f, re.I)}
        if not others - {_base(os.path.basename(real)[:-5])}:
            own = pick(directory, mms[directory])

    exact = {f"{s}{x}mmproj.gguf" for s in stems for x in "-."}
    names = {_base(s) for s in stems}
    for match in (lambda f: f in exact, lambda f: _mmproj_base(f[:-5]) in names):
        for d, cands in mms.items():
            if d != directory and own:  # başka klasöre giden kısayol o klasördeki modelindir
                cands = [f for f in cands if not os.path.islink(os.path.join(d, f))]
            if found := [f for f in cands if match(f)]:
                return pick(d, found)
    return own


def detect_mmproj(model_dir: str, model_filename: str) -> Optional[str]:
    """`find_mmproj` için (klasör, dosya adı) biçimi."""
    return find_mmproj(os.path.join(model_dir, model_filename))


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
