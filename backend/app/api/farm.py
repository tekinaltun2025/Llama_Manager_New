"""Çiftlik: makinedeki yapay zekâ servislerini tek tıkla başlatıp durdurur."""
import asyncio
import base64
import os
import json
import math
import re
import shutil
import signal
import time
from contextvars import ContextVar
from functools import partial
from typing import Optional
from urllib.parse import urlparse

import httpx
import psutil
from fastapi import APIRouter, Body, HTTPException, Request, Response
from starlette.datastructures import UploadFile

from app.config import settings
from app.i18n import L, set_lang
from app.services.gguf_metadata import find_mmproj, is_listable_model
from app.services.hardware_monitor import hardware_monitor
from app.services import gufo_models, manual, memory, model_links, user_settings, vllm
from app.models.schemas import ModelStatus
from app.services.process_manager import process_manager

router = APIRouter(prefix="/api/farm", tags=["farm"])

DEFAULTS_FILE = os.path.join(os.path.dirname(__file__), "..", "farm_defaults.json")
_ACIKLAMA = {"en", "tr"}


def _iki_dil(d, yer: str) -> tuple:
    if not isinstance(d, dict) or set(d) != _ACIKLAMA or not all(isinstance(v, str) for v in d.values()):
        raise ValueError(f"{yer} must be {{\"en\": ..., \"tr\": ...}}")
    return d["en"], d["tr"]


def _liste(v) -> list:
    return [v] if isinstance(v, str) else v


def _denetle(d: dict):
    """Tanım dosyasının yapısını denetler; bozuksa ValueError (İngilizce teknik ayrıntı)."""
    def gerek(kosul, mesaj):
        if not kosul:
            raise ValueError(mesaj)

    def port(v, yer):
        gerek(isinstance(v, int) and not isinstance(v, bool) and 0 < v < 65536, f"{yer} must be a port number")

    def metin(v, yer):
        gerek(isinstance(v, str) and v, f"{yer} must be a non-empty string")

    gerek(isinstance(d, dict), "top level must be an object")
    for k in ("swap_url", "farm_config"):
        metin(d.get(k), k)
    stt, npu = d.get("stt"), d.get("npu")
    gerek(isinstance(stt, dict) and isinstance(npu, dict), "stt and npu must be objects")
    port(stt.get("port"), "stt.port")
    for k in ("env", "default", "process"):
        metin(stt.get(k), f"stt.{k}")
    gerek(isinstance(stt.get("dirs"), list), "stt.dirs must be a list")
    for x in stt["dirs"]:
        metin(x, "stt.dirs[]")
    port(npu.get("port"), "npu.port")
    for k in ("unit", "state_file", "device", "flm"):
        metin(npu.get(k), f"npu.{k}")
    v = d.get("vllm")
    if v is not None:
        gerek(isinstance(v, dict), "vllm must be an object")
        port(v.get("port"), "vllm.port")
        for k in ("unit", "bin", "models_dir", "state_file"):
            metin(v.get(k), f"vllm.{k}")
    gufo = d.get("gufo")
    if gufo is not None:
        gerek(isinstance(gufo, dict), "gufo must be an object")
        for k in ("bin", "state_file", "loom_tag"):
            metin(gufo.get(k), f"gufo.{k}")
        gerek(isinstance(gufo.get("dirs"), list), "gufo.dirs must be a list")
        for x in gufo["dirs"]:
            metin(x, "gufo.dirs[]")
        onbellek = gufo.get("stream_cache_gb", 1)
        gerek(type(onbellek) is int and onbellek > 0, "gufo.stream_cache_gb must be a positive integer")
        modeller = gufo.get("models", [])
        gerek(isinstance(modeller, list) and all(isinstance(m, dict) for m in modeller), "gufo.models must be a list of objects")
        for m in modeller:
            gerek(all(type(x) is int and x > 0 for x in (m.get("bytes"), m.get("memory_gb"), m.get("draft_bytes", 1))),
                  "gufo.models[] bytes, memory_gb and draft_bytes must be positive integers")
            gerek(isinstance(m.get("extension", ""), str), "gufo.models[].extension must be a string")
            gerek(all(isinstance(a, list) and all(isinstance(x, str) for x in a)
                      for a in (m.get("args", []), m.get("draft_args", []))),
                  "gufo.models[] args and draft_args must be lists of strings")
    items = d.get("items")
    gerek(isinstance(items, list) and items, "items must be a non-empty list")
    turler = {}
    for n, i in enumerate(items):
        gerek(isinstance(i, dict), f"items[{n}] must be an object")
        metin(i.get("id"), f"items[{n}].id")
        gerek(i["id"] not in turler, f"items[{n}].id is duplicated")
        gerek(i.get("type") in ("model", "unit", "stt"), f"items[{n}].type must be model, unit or stt")
        if i["type"] != "model":
            metin(i.get("unit"), f"items[{n}].unit")
        gerek(isinstance(i.get("chat", True), bool), f"items[{n}].chat must be true or false")
        gerek(isinstance(i.get("fixed_model", False), bool), f"items[{n}].fixed_model must be true or false")
        gerek("engine" not in i or (i["engine"] == "gufo" and i["type"] == "model" and gufo is not None
                                    and not any(x.get("engine") for x in items[:n])),
              f"items[{n}].engine must be gufo, on a single model item, with a gufo section")
        if "url" in i:
            gerek(isinstance(i["url"], str) and i["url"].startswith(("http://", "https://")), f"items[{n}].url must be an http URL")
        if "try" in i:
            t = i["try"]
            gerek(isinstance(t, dict) and {"stt": "stt", "tts": "unit", "ocr": "model"}.get(t.get("kind")) == i["type"],
                  f"items[{n}].try.kind must be stt (stt item), tts (unit item) or ocr (model item)")
            if t["kind"] == "tts":
                gerek(isinstance(t.get("url"), str) and t["url"].startswith(("http://", "https://")), f"items[{n}].try.url must be an http URL")
        _iki_dil(i.get("name"), f"items[{n}].name")
        _iki_dil(i.get("description"), f"items[{n}].description")
        turler[i["id"]] = i["type"]
    ortak = d.get("swap_partners")
    gerek(isinstance(ortak, dict) and all(
        turler.get(k) == "model" and isinstance(v, (str, list)) and all(isinstance(x, str) and turler.get(x) == "model" for x in _liste(v))
        for k, v in ortak.items()), "swap_partners must map model ids to a model id or a list of model ids")
    presets = d.get("presets")
    gerek(isinstance(presets, list), "presets must be a list")
    adlar = set()
    for n, p in enumerate(presets):
        gerek(isinstance(p, dict), f"presets[{n}] must be an object")
        metin(p.get("id"), f"presets[{n}].id")
        gerek(p["id"] not in adlar, f"presets[{n}].id is duplicated")
        adlar.add(p["id"])
        _iki_dil(p.get("name"), f"presets[{n}].name")
        _iki_dil(p.get("note"), f"presets[{n}].note")
        gerek(isinstance(p.get("all_off", False), bool), f"presets[{n}].all_off must be true or false")
        gerek(isinstance(p.get("steps"), list) and all(
            isinstance(s, list) and len(s) == 2 and s[0] in ("start", "stop") and s[1] in turler for s in p["steps"]),
            f"presets[{n}].steps must be [\"start\"|\"stop\", item id] pairs")


def _yollari_ac(d: dict) -> dict:
    e = os.path.expanduser
    d["farm_config"] = e(d["farm_config"])
    d["stt"].update(env=e(d["stt"]["env"]), default=e(d["stt"]["default"]), dirs=[e(x) for x in d["stt"]["dirs"]])
    d["npu"].update(state_file=e(d["npu"]["state_file"]), flm=e(d["npu"]["flm"]))
    if d.get("vllm"):
        d["vllm"].update({k: e(d["vllm"][k]) for k in ("bin", "models_dir", "state_file")})
    if d.get("gufo"):
        d["gufo"].update(bin=e(d["gufo"]["bin"]), state_file=e(d["gufo"]["state_file"]), dirs=[e(x) for x in d["gufo"]["dirs"]])
    return d


def load_definitions(path: str = "") -> tuple:
    """(tanımlar, hata). Dosya yoksa yerleşik tanımlar; bozuksa yerleşik tanımlar + neden."""
    with open(DEFAULTS_FILE, encoding="utf-8") as f:
        varsayilan = json.load(f)
    if not path:
        return _yollari_ac(varsayilan), None
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            d = json.load(f)
        _denetle(d)
        return _yollari_ac(d), None
    except Exception as e:  # bozuk her dosya (RecursionError dahil) yerleşik tanımlara döner
        return _yollari_ac(varsayilan), f"{path}: {e or type(e).__name__}"


DEFS, DEFS_HATA = load_definitions(settings.FARM_DEFINITIONS_FILE)
vllm.CFG = DEFS.get("vllm")
SWAP = DEFS["swap_url"]
FARM_CONFIG = DEFS["farm_config"]
STT_PORT = DEFS["stt"]["port"]
STT_ENV = DEFS["stt"]["env"]
STT_DEFAULT = DEFS["stt"]["default"]
STT_DIRS = DEFS["stt"]["dirs"]
STT_PROCESS = DEFS["stt"]["process"]
SYSTEMCTL = ["systemctl", "--user"]
NPU_UNIT = DEFS["npu"]["unit"]
NPU_JSON = DEFS["npu"]["state_file"]
NPU_DEVICE = DEFS["npu"]["device"]
NPU_FLM = DEFS["npu"]["flm"]
NPU_PORT = DEFS["npu"]["port"]
RELOAD_BEKLE = 3  # config.yaml yazılınca llama-swap'ın (-watch-config) yeniden yüklemesi beklenir (sn)
_npu_cache = None  # (zaman, {etiket: footprint}) ya da (zaman, None): flm list başarısız
_npu_beklenen = False  # panelden başlatıldı, Durdur denmedi (--collect: çöken birim "failed" kalmaz)
_vllm_beklenen = False  # aynısı vLLM birimi için

# id -> ((ad_en, ad_tr), (açıklama_en, açıklama_tr), tür, birim). tür: model | unit | stt
ITEMS = {i["id"]: (_iki_dil(i["name"], ""), _iki_dil(i["description"], ""), i["type"], i.get("unit", ""))
         for i in DEFS["items"]}
SOHBET = {i["id"]: i.get("chat", True) for i in DEFS["items"]}  # llama-swap modeli sohbet edilebilir mi
DENE = {i["id"]: i["try"] for i in DEFS["items"] if "try" in i}  # "Dene" kutusu: {"kind": stt|tts|ocr, "url": ...}
SABIT = {i["id"] for i in DEFS["items"] if i.get("fixed_model")}  # modeli karttan değiştirilemez
GUFO = DEFS.get("gufo")
GUFO_ID = next((i["id"] for i in DEFS["items"] if i.get("engine")), None)  # modeli config.yaml'da değil, seçim dosyasında
URLLER = {i["id"]: i["url"] for i in DEFS["items"] if "url" in i}  # çalışırken açılabilen web arayüzü
_loading: set = set()  # arka planda yüklenmekte olan modeller
_durduruluyor: set = set()  # Durdur'a basıldı, henüz kapanmadı: açık görülse de yeniden istenmiş sayılmaz
_durdurulan: set = set()  # kullanıcının Durdur dedikleri: süren kayıtlı düzen bunları başlatmaz
_basla_kilidi = asyncio.Lock()  # bellek denetimi + başlatma tek parça: eşzamanlı iki başlatma aynı belleği saymaz
_hatalar: dict = {}  # id -> son başlatma hatası (llama-swap /running hatayı bildirmez)
_tasks: set = set()
_gufo_hazirlik = {"ad": None, "hata": None}  # hazırlanan Loom paketi ve son hazırlık hatası
ACILIS_FILE = os.path.join(os.path.dirname(__file__), "..", "..", "data", "startup_boot.json")  # son açılışın boot_id'si
ACILIS_ARA = 3  # llama-swap ve yükleme yoklaması arası (sn)
ACILIS_SWAP_TUR = 100  # llama-swap en çok 5 dk beklenir
ACILIS_YUKLEME_TUR = 300  # bir yükleme en çok 15 dk beklenir
ACILIS_DOSYA_ARA = 15  # eksik model dosyası (diski sonradan bağlanır) yeniden denenir
ACILIS_DOSYA_TUR = 40  # en çok 10 dk
_acilis_hatalari: list = []
# açılışın kendi başlatma çağrısında "hâlâ uygun mu" sorusu; None: kullanıcının çağrısı
_acilis_sarti: ContextVar = ContextVar("acilis_sarti", default=None)
_acilis_iptal = False  # kullanıcı elle düzen uyguladı: açılışın geri kalanı yapılmaz


def _slot_span(lines: list, id_: str):
    """config.yaml'da yuvanın satır aralığı (başlık satırından sonraki blok)."""
    start = next((i for i, l in enumerate(lines) if re.match(rf'^  "?{re.escape(id_)}"?:\s*$', l)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines))
                if re.match(r'^(\S|  "?[\w.-]+"?:)', lines[i])), len(lines))
    return start + 1, end


def _slot_model(id_: str) -> Optional[str]:
    """Yuvanın şu anki `-m` dosya adı."""
    if id_ == GUFO_ID:
        return gufo_models.secili_model(gufo_models.secim_oku(GUFO["state_file"]))
    try:
        lines = open(FARM_CONFIG, encoding="utf-8").read().splitlines()
        a, b = _slot_span(lines, id_)
        path = next(m.group(1) for l in lines[a:b] if (m := re.match(r"^\s*-m\s+(\S+)\s*$", l)))
        real = os.path.realpath(path)
        return next((f for f in _listable() if os.path.realpath(os.path.join(settings.MODELS_DIR, f)) == real),
                    os.path.basename(path))
    except Exception:
        return None


def _ad(dosya: str) -> str:
    return re.sub(r"(-\d{5}-of-\d{5})?\.gguf$", "", dosya)


def _modeller() -> list:
    return sorted(({"dosya": f, "ad": _ad(f), "harici": model_links.is_external(os.path.join(settings.MODELS_DIR, f))}
                   for f in _listable()), key=lambda m: m["ad"].lower())


def _stt_modeller() -> dict:
    """Whisper dosyaları: ad -> tam yol (kırık kısayollar atlanır)."""
    out = {}
    for d in STT_DIRS:
        try:
            for f in os.listdir(d):
                if f.endswith(".bin") and os.path.exists(os.path.join(d, f)):
                    out[f] = os.path.join(d, f)
        except OSError:
            pass
    return out


def _stt_yol() -> str:
    try:
        m = re.search(r"^STT_MODEL=(\S+)", open(STT_ENV, encoding="utf-8").read(), re.M)
        return m.group(1) if m else STT_DEFAULT
    except OSError:
        return STT_DEFAULT


def _slot_files(id_: str) -> list:
    """Yuvanın `-m` ve `--mmproj` dosyalarının gerçek yolları (`${m}` makrosu açılır)."""
    if id_ == GUFO_ID:
        arg = gufo_models.secim_oku(GUFO["state_file"])
        return [os.path.realpath(f) for f in gufo_models.secim_dosyalari(arg)] if arg else []
    text = open(FARM_CONFIG, encoding="utf-8").read()
    macro = re.search(r'^\s*"m":\s*(\S+)', text, re.M)
    lines = text.split("\n")
    a, b = _slot_span(lines, id_)
    out = []
    for l in lines[a:b]:
        if m := re.match(r"^\s*(?:-m|--mmproj)\s+(\S+)\s*$", l):
            out.append(os.path.realpath(m.group(1).replace("${m}", macro.group(1) if macro else "")))
    return out


def _gerekli_gb(id_: str, dosya: Optional[str] = None) -> float:
    """Model + mmproj dosyaları (çok parçalıysa tüm parçalar) ve bağlam için gereken bellek.
    `dosya`: seçili olan yerine bu modelle (Gufo kartında kullanılmaz, argümanlarıyla `_gufo_gb`)."""
    try:
        if dosya is None:
            dosyalar = [_stt_yol()] if id_ == "stt" else _slot_files(id_)
        elif id_ == "stt":
            dosyalar = [_stt_modeller()[dosya]]
        else:
            yol = os.path.join(settings.MODELS_DIR, dosya)
            mm = find_mmproj(yol)
            dosyalar = [os.path.realpath(f) for f in (yol, mm) if f]
        if id_ == GUFO_ID and not dosyalar:
            raise FileNotFoundError
    except (OSError, TypeError):
        if id_ == GUFO_ID:
            raise HTTPException(status_code=400, detail=L("Pick a model on the card first.", "Önce karttan bir model seç."))
        raise HTTPException(status_code=400, detail=L("Farm config file could not be read.", "Çiftlik ayar dosyası okunamadı."))
    if id_ == GUFO_ID:
        return _gufo_gb(gufo_models.secim_oku(GUFO["state_file"]))
    return _dosya_gb(dosyalar, *(_slot_baglam(id_) if id_ != "stt" else ()))


def _slot_baglam(id_: str) -> tuple:
    """Yuvanın komutundaki bağlam, KV türleri, paralel istek sayısı ve MTP bloklarının yüklenip yüklenmediği."""
    lines = [l if not l.lstrip().startswith("#") else "" for l in open(FARM_CONFIG, encoding="utf-8").read().split("\n")]
    a, b = _slot_span(lines, id_)
    metin = "\n".join(lines[a:b])
    makrolar = re.search(r"^macros:.*?(?=^\S|\Z)", "\n".join(lines), re.M | re.S)

    def bul(bayrak, varsayilan):
        m = re.search(rf"(?:^|\s)(?:{bayrak})[ =]+(\S+)", metin)
        return m.group(1) if m else varsayilan

    def sayi(bayrak):
        v = bul(bayrak, "")
        return int(v) if v.isdigit() else 0

    return (sayi("-c|--ctx-size"), bul("-ctk|--cache-type-k", ""), bul("-ctv|--cache-type-v", ""), sayi("-np|--parallel"),
            "draft-mtp" in metin + (makrolar.group() if makrolar else ""))


def _gufo_gb(arg: list) -> float:
    # eksik dosya burada yakalanır; Gufo'nun MTP bloklarını yükleyip yüklemediği bilinmiyor, sayılır
    dosya = _dosya_gb(gufo_models.secim_dosyalari(arg), 0, "", "", 1, True)
    return gufo_models.olculen_gb(GUFO, arg) or dosya


def _dosya_gb(dosyalar: list, *baglam) -> float:
    for f in dosyalar:
        try:
            memory.dosya_bayt(f)
        except OSError:
            raise HTTPException(status_code=400, detail=(
                L(f"Model file not found: {os.path.basename(f)}. Pick another model on the card.",
                  f"Model dosyası bulunamadı: {os.path.basename(f)}. Karttan başka bir model seç.")))
    return memory.gerekli_gb(dosyalar, *baglam)


_bos_gb = memory.bos_gb
SWAP_PARTNER = {k: _liste(v) for k, v in DEFS["swap_partners"].items()}  # id -> o açılınca kapanan yuvalar


async def _bellek_kontrol(basla: list, serbest: list):
    """Başlatılacak kapalı modeller sığmıyorsa 409. `serbest`: kapanacak yuvalar (belleği boşa sayılır)."""
    running = await _swap_running()
    st = {i: await _item_status(i, running) for i in set(basla) | set(serbest)}
    gerekli = sum(_gerekli_gb(i) for i in basla if st[i]["durum"] in ("kapali", "hata"))
    bos = _bos_gb() + sum(st[i]["bellek_gb"] or 0 for i in serbest if i not in basla and st[i]["durum"] not in ("kapali", "hata"))
    memory.kontrol(gerekli, bos - await _bekleyen_gb(set(serbest) - set(basla)))


async def _bekleyen_gb(haric=()) -> float:
    """Yüklenmekte olan modellerin daha ayırmadığı bellek: boş görünür ama birazdan dolacak."""
    running, toplam = await _swap_running(), 0.0
    for i, (_, _, tur, _) in ITEMS.items():
        if tur == "model" and i not in haric and running.get(i, "") != "ready" and (i in running or i in _loading):
            try:
                toplam += max(0, _gerekli_gb(i) - (_rss_gb(_swap_pids(i, _slot_model(i)), ozel=True) or 0))
            except HTTPException:
                pass  # dosyası yok: açılamaz
    for p in process_manager.get_all_processes():
        if p.status == ModelStatus.LOADING:
            try:
                toplam += max(0, process_manager._need_gb(p.model_path, p.params) - (_rss_gb([p.pid] if p.pid else [], ozel=True) or 0))
            except OSError:
                pass
    return toplam + await _npu_bekleyen_gb() + (0 if "vllm" in haric else await _vllm_bekleyen_gb())


async def _npu_bekleyen_gb() -> float:
    """Yüklenen NPU modelinin daha ayırmadığı bellek."""
    active, pid = await _unit(NPU_UNIT)
    if active not in ("active", "activating"):
        return 0.0
    info = await _npu_info()
    if info["durum"] != "yukleniyor":
        return 0.0
    return max(0.0, (info["footprint_gb"] or 0) - (_rss_gb([pid] if pid else [], ozel=True) or 0))


async def _vllm_bekleyen_gb() -> float:
    """Yüklenen vLLM modelinin daha ayırmadığı bellek."""
    info = await _vllm_info()
    if not info or info["durum"] != "yukleniyor" or info["birim"] == "deactivating":
        return 0.0
    _, pid = await _unit(vllm.CFG["unit"])
    return max(0.0, (info["footprint_gb"] or 0) - (_rss_gb([pid] if pid else [], ozel=True) or 0))


async def runner_baslat(ad: str, params, force: bool = False):
    """Runner modelini, çiftlikle ortak başlatma kilidi altında açar."""
    async with _basla_kilidi:
        return await process_manager.load_model(ad, params, force=force, bekleyen=await _bekleyen_gb())


async def uses_file(real: str) -> bool:
    """Açık ya da yüklenen bir çiftlik yuvası bu dosyayı (gerçek yol) kullanıyor mu? Bilinemiyorsa 409."""
    try:
        running = await _swap_liste()
    except httpx.ConnectError:
        running = {}  # llama-swap çalışmıyor: onda açık model yok
    except Exception:
        raise HTTPException(status_code=409, detail=L(
            "llama-swap did not answer, so it is unknown whether this model is in use. Try again in a moment.",
            "llama-swap yanıt vermedi; bu modelin kullanılıp kullanılmadığı bilinmiyor. Birazdan yeniden dene."))
    for id_, (_, _, tur, _) in ITEMS.items():
        if tur == "model" and (id_ in running or id_ in _loading):
            try:
                if real in _slot_files(id_):
                    return True
            except (OSError, TypeError):
                return True  # bilinmiyorsa silme
    return False


def _listable() -> list:
    try:
        return sorted(f for f in os.listdir(settings.MODELS_DIR) if is_listable_model(f) and os.path.exists(os.path.join(settings.MODELS_DIR, f)))
    except OSError:
        return []


def _set_slot_model(id_: str, dosya: str):
    """Yuvanın `-m` ve `--mmproj` satırlarını metin olarak günceller (yorum/biçim korunur)."""
    real = os.path.realpath(os.path.join(settings.MODELS_DIR, dosya))
    mm = find_mmproj(os.path.join(settings.MODELS_DIR, dosya))
    text = open(FARM_CONFIG, encoding="utf-8").read()
    lines = text.split("\n")
    a, b = _slot_span(lines, id_)
    body, indent = [], ""
    for l in lines[a:b]:
        if m := re.match(r"^(\s*)-m\s+\S+\s*$", l):
            indent = m.group(1)
            body.append(f"{indent}-m {real}")
            if mm:
                body.append(f"{indent}--mmproj {mm}")
        elif not re.match(r"^\s*--mmproj\s+\S+\s*$", l):
            body.append(l)
    tmp = FARM_CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines[:a] + body + lines[b:]))
    os.replace(tmp, FARM_CONFIG)


async def _exec(*args: str, timeout: int = 30) -> tuple:
    p = None
    try:
        # Sistem birimi olarak çalışırken kullanıcı veri yolu yok; systemctl --user için gerekli.
        env = {**os.environ}
        env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        p = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env
        )
        out, _ = await asyncio.wait_for(p.communicate(), timeout)
        return p.returncode, out.decode(errors="replace")
    except Exception:
        if p and p.returncode is None:
            p.kill()
        return 1, ""


async def _swap(method: str, path: str, **kw):
    async with httpx.AsyncClient(timeout=kw.pop("timeout", 5)) as c:
        return await c.request(method, SWAP + path, **kw)


async def _swap_liste() -> dict:
    """llama-swap'ta açık modeller (id -> durum); yanıt alınamazsa hata verir."""
    r = await _swap("GET", "/running")
    r.raise_for_status()
    return {m["model"]: m.get("state", "") for m in r.json().get("running", [])}


async def _swap_running() -> dict:
    try:
        return await _swap_liste()
    except Exception:
        return {}


async def _swap_proxies() -> Optional[dict]:
    """Hazır modellerin kendi adresleri (id -> url); llama-swap yanıt vermezse None."""
    try:
        r = await _swap("GET", "/running", timeout=1.5)
        r.raise_for_status()
        return {m["model"]: m["proxy"].rstrip("/") for m in r.json().get("running", [])
                if m.get("state") == "ready" and m.get("proxy")}
    except Exception:
        return None


async def _unit(unit: str) -> tuple:
    """(ActiveState, MainPID)"""
    _, out = await _exec(*SYSTEMCTL, "show", "-p", "ActiveState", "-p", "MainPID", unit)
    kv = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    return kv.get("ActiveState", ""), int(kv.get("MainPID") or 0)


def _listener_pid(port: int) -> Optional[int]:
    try:
        for c in psutil.net_connections("tcp"):
            if c.status == "LISTEN" and c.laddr.port == port:
                return c.pid
    except Exception:
        pass
    return None


def _gpu_kib(pid: int, seen: set) -> int:
    """Sürecin ekran kartı belleği (fdinfo drm-total-vram + gtt); aynı drm istemcisi bir kez sayılır."""
    toplam = 0
    try:
        fds = os.listdir(f"/proc/{pid}/fdinfo")
    except OSError:
        return 0
    for fd in fds:
        try:
            info = dict(l.split(":", 1) for l in open(f"/proc/{pid}/fdinfo/{fd}").read().splitlines() if ":" in l)
        except OSError:
            continue
        cid = info.get("drm-client-id")
        key = (info.get("drm-pdev"), cid)
        if cid is None or key in seen:
            continue
        seen.add(key)
        for k in ("drm-total-vram", "drm-total-gtt"):
            m = re.match(r"\s*(\d+)", info.get(k, ""))
            toplam += int(m.group(1)) if m else 0
    return toplam


def _rss_gb(pids: list, ozel: bool = False) -> Optional[float]:
    """Süreçlerin (ve çocuklarının) RSS + ekran kartı belleği, GB. `ozel`: dosya sayfaları sayılmaz
    (yükleme sırasında modelin okunan dosyası RSS'te görünür ama bellek hâlâ boş sayılır)."""
    total, found, seen = 0, False, set()
    for pid in pids:
        try:
            p = psutil.Process(pid)
            for x in [p] + p.children(recursive=True):
                mem = x.memory_info()
                total += mem.rss - (mem.shared if ozel else 0) + _gpu_kib(x.pid, seen) * 1024
            found = True
        except psutil.Error:
            pass
    return round(total / 1024**3, 1) if found else None


def _pids_by_cmd(*needles: str) -> list:
    out = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        cmd = " ".join(p.info["cmdline"] or [])
        if all(n in cmd for n in needles):
            out.append(p.info["pid"])
    return out


def _swap_pids(id_: str, model: Optional[str]) -> list:
    """Kartın süreçleri. Gufo aynı dosyayı ana modelle birlikte açabilir: dosyadan değil kartın adından bulunur."""
    if not model:
        return []
    return _pids_by_cmd(*(("gufo", f"--served-model-name {id_}") if id_ == GUFO_ID else ("llama-server", model)))


def _runner_by_file() -> dict:
    """Runner Control'de çalışan süreçler: model dosya adı -> süreç."""
    return {os.path.basename(p.model_path): p for p in process_manager.get_all_processes()
            if _runner_durum(p) != "kapali" and p.pid and psutil.pid_exists(p.pid)}


def _runner_durum(p) -> str:
    return {"running": "acik", "loading": "yukleniyor"}.get(getattr(p.status, "value", p.status), "kapali")


async def _unit_hatasi(unit: str) -> str:
    _, out = await _exec(*SYSTEMCTL, "show", "-p", "Result", "--value", unit)
    neden = out.strip() or "?"
    return L(f"Service failed ({neden}). See the log.", f"Servis hata verdi ({neden}). Kayda bak.")


async def _item_status(id_: str, running: dict) -> dict:
    ad, aciklama, tur, ayr = ITEMS[id_]
    ad, aciklama = L(*ad), L(*aciklama)
    durum, pids, extra, hata = "kapali", [], {}, None
    runner = _runner_by_file()
    model = _slot_model(id_) if tur == "model" else None
    try:
        if tur == "model":
            state = running.get(id_)
            if state == "ready":
                durum = "acik"
            elif state == "starting" or (not state and id_ in _loading):
                durum = "yukleniyor"
            rp = runner.get(model) if id_ != GUFO_ID else None
            pids = [p for p in _swap_pids(id_, model) if not rp or p != rp.pid] if state else []
            if rp:
                if durum == "kapali":
                    durum = _runner_durum(rp)
                pids.append(rp.pid)
                extra = {"runner_id": rp.model_name, "runner_port": rp.port}
            if id_ == GUFO_ID:
                extra["hazirlanan"], hata = _gufo_hazirlik["ad"], _gufo_hazirlik["hata"]
        elif tur == "stt":
            pid = _listener_pid(STT_PORT)
            durum, pids = ("acik", [pid]) if pid else ("kapali", [])
            if not pid and (await _unit(ayr))[0] == "failed":
                durum, hata = "hata", await _unit_hatasi(ayr)
        else:
            active, main = await _unit(ayr)
            durum = {"active": "acik", "activating": "yukleniyor"}.get(active, "kapali")
            pids = [main] if main else []
            if active == "failed":
                durum, hata = "hata", await _unit_hatasi(ayr)
    except Exception:
        durum, pids = "kapali", []
    if tur == "model" and durum == "kapali" and id_ in _hatalar:
        durum, hata = "hata", L("Start failed: ", "Başlatılamadı: ") + _hatalar[id_]
    tahmin = None
    if tur == "model" and durum in ("kapali", "hata"):
        try:
            tahmin = round(_gerekli_gb(id_), 1)
        except HTTPException:
            pass  # model seçili değil ya da dosyası yok
    return {
        "id": id_, "ad": ad, "aciklama": aciklama, "tur": tur, "durum": durum,
        "bellek_gb": _rss_gb(pids) if durum in ("acik", "yukleniyor") else None,
        "hata": hata, "dene": DENE[id_]["kind"] if id_ in DENE and durum == "acik" else None,
        "url": URLLER.get(id_) if durum == "acik" else None, "tahmin_gb": tahmin,
        "otomatik": id_ in user_settings.load()["auto_restart"] if id_ in SWAP_PARTNER and _suresiz(id_) else None,
        **({"model": model, "runner_acik": model in runner, "sabit": id_ in SABIT} if tur == "model" else {}),
        **({"model": os.path.basename(_stt_yol())} if tur == "stt" else {}),
        **extra,
    }


@router.get("/status")
async def status():
    running = await _swap_running()
    items, npu, v = await asyncio.gather(asyncio.gather(*(_item_status(i, running) for i in ITEMS)), _npu_info(), _vllm_info())
    eslesen = {o["runner_id"] for o in items if "runner_id" in o}
    runner = [{"id": p.model_name, "ad": _ad(p.model_name), "port": p.port,
               "durum": _runner_durum(p),
               "bellek_gb": _rss_gb([p.pid])}
              for p in process_manager.get_all_processes() if p.model_name not in eslesen]
    try:
        m = await hardware_monitor.get_all_metrics()
        bellek = {"kullanilan_gb": round(m.ram_used / 1024, 1), "toplam_gb": round(m.ram_total / 1024, 1)}
    except Exception:
        bellek = {"kullanilan_gb": None, "toplam_gb": None}
    try:
        bellek["bos_gb"] = round(_bos_gb(), 1)
    except Exception:
        bellek["bos_gb"] = None
    if None not in bellek.values():
        # yalnızca Runner'da açık olan kart, renk eşleşsin diye Runner kimliğiyle gider
        acik = [(f"runner:{o['runner_id']}" if "runner_id" in o and o["id"] not in running else o["id"], o["ad"], o["bellek_gb"])
                for o in items if o["durum"] != "kapali" and o["bellek_gb"]]
        acik += [("npu", npu["ad"], npu["bellek_gb"])] if npu["bellek_gb"] else []
        acik += [("vllm", v["ad"], v["bellek_gb"])] if v and v["bellek_gb"] else []
        acik += [(f"runner:{r['id']}", r["ad"], r["bellek_gb"]) for r in runner if r["bellek_gb"]]
        sistem = max(0, bellek["toplam_gb"] - bellek["bos_gb"] - sum(g for *_, g in acik))
        bellek["dilimler"] = [{"id": i, "ad": a, "gb": round(g, 1)} for i, a, g in
                              [("system", L("System and apps", "Sistem ve uygulamalar"), sistem)] + acik
                              + [("free", L("Free", "Boş"), bellek["bos_gb"])]]
    ayar = user_settings.load(PRESETS)
    kayitlar = ayar["saved_modes"]
    for i, o in zip([*ITEMS, "npu", "vllm"], [*items, npu, *([v] if v else [])]):
        o["acilis"] = i in ayar["startup_cards"]
    return {"ogeler": items, "npu": npu, "vllm": v, "runner": runner, "bellek": bellek, "modeller": _modeller(),
            "gufo_modeller": [{"dosya": m["dosya"], "ad": m["ad"], "harici": any(map(model_links.is_external, m["dosyalar"]))}
                              for m in gufo_models.MODELLER],
            "duzenler": [{"ad": k, "baslik": L(*a), "not": L(*n), "kaydedilebilir": k not in TUMUNU_KAPAT,
                          "acilis": k == ayar["startup_preset"] and k not in TUMUNU_KAPAT,
                          "kayitli": [_kayit_etiketi(e) for e in kayitlar[k]] if k in kayitlar and k not in TUMUNU_KAPAT else None}
                         for k, (a, n) in PRESET_ADLARI.items()],
            "tanim_hatasi": L("Farm definitions file ignored, using built-in defaults: ",
                              "Çiftlik tanım dosyası yok sayıldı, yerleşik tanımlar kullanılıyor: ") + DEFS_HATA if DEFS_HATA else None,
            "acilis_hatasi": L("Run at startup failed: ", "Açılışta çalıştırılamadı: ") + "; ".join(_acilis_hatalari)
            if _acilis_hatalari else None,
            "stt_modeller": [{"dosya": f, "ad": os.path.splitext(f)[0], "harici": model_links.is_external(yol)}
                             for f, yol in sorted(_stt_modeller().items(), key=lambda x: x[0].lower())]}


async def _warm(id_: str):
    """Modeli açmak için ona küçük bir istek atar (llama-swap isteğe göre yükler)."""
    try:
        r = await _swap("POST", "/v1/chat/completions", timeout=1800, json={
            "model": id_, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1})
        if r.status_code >= 400 and id_ in _loading:
            _hatalar[id_] = r.text.strip()[:300] or f"HTTP {r.status_code}"
    except Exception as e:
        if id_ in _loading:  # Durdur ile kesildiyse hata sayılmaz
            _hatalar[id_] = type(e).__name__
    finally:
        _loading.discard(id_)


async def _systemctl(eylem: str, birim: str, id_: str):
    rc, _ = await _exec(*SYSTEMCTL, eylem, birim)
    if rc != 0:
        ad = L(*ITEMS[id_][0])
        raise HTTPException(status_code=502, detail=(
            L(f"Service could not be started: {ad}", f"Servis başlatılamadı: {ad}") if eylem == "start"
            else L(f"Service could not be stopped: {ad}", f"Servis durdurulamadı: {ad}")))


async def _start(id_: str):
    tur, ayr = ITEMS[id_][2], ITEMS[id_][3]
    if tur == "model":
        _hatalar.pop(id_, None)
        _durduruluyor.discard(id_)
        _loading.add(id_)
        if id_ in SWAP_PARTNER:  # sohbet modeli: elle açıldı, kilit istekten önce ona göre ayarlanır
            manual.add(id_, SWAP_PARTNER[id_])
            await _kilit()
            if id_ not in _loading:  # beklerken Durdur'a basıldı
                return
        t = asyncio.create_task(_warm(id_))
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)
    else:
        await _systemctl("start", ayr, id_)


def _kapananlari_dus(running: dict):
    """Kapanan kartı "durduruluyor" listesinden çıkarır: bundan sonra açılırsa yeni bir istektir."""
    _durduruluyor.intersection_update(i for i, s in running.items() if s not in ("stopping", "stopped", "shutdown"))


async def _stop(id_: str):
    tur, ayr = ITEMS[id_][2], ITEMS[id_][3]
    if tur == "model":
        _loading.discard(id_)
        _durduruluyor.add(id_)
        _hatalar.pop(id_, None)
        try:
            if id_ in SWAP_PARTNER:
                manual.remove(id_)
            await _swap("POST", f"/api/models/unload/{id_}", timeout=60)
            await _kilit()
            _kapananlari_dus(await _swap_liste())
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            pass  # çiftlik zaten kapalı
    elif tur == "stt":
        await _exec(*SYSTEMCTL, "stop", ayr)
        pid = _listener_pid(STT_PORT)
        try:
            if pid and psutil.Process(pid).name() == STT_PROCESS:
                os.kill(pid, signal.SIGTERM)
        except (psutil.Error, ProcessLookupError):
            pass
    else:
        await _systemctl("stop", ayr, id_)


async def _kilit():
    """Elle açılan model varken istekle başka sohbet modeli açılmasın: uygun llama-swap profilini seçer.
    Zaten açık olan modele dokunmaz. Elle açılan yoksa kilit kalkar."""
    try:
        r = await _swap("GET", "/api/profiles")
        r.raise_for_status()
        d = r.json()
        adlar, etkin = {p.get("id") or p.get("name") for p in d["profiles"]}, d["active"]
        if etkin and not etkin.startswith("only:"):
            return  # kullanıcının kendi profili
        elle = set(manual.load())
        hedef = None
        if elle or process_manager.get_all_processes() or process_manager.dropped:
            for izin in (elle | set(await _swap_running()), elle):
                hedef = "only:" + ("+".join(i for i in ITEMS if i in izin and i in SWAP_PARTNER) or "none")
                if hedef in adlar:
                    break
            else:
                hedef = None
        if hedef != etkin:
            await _swap("PUT", "/api/profiles/active", json={"name": hedef})
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        pass  # llama-swap kapalı ya da profilleri tanımıyor


def _suresiz(id_: str) -> bool:
    """Kart boşta kapanmıyor mu (ttl 0)? Süreli kartın kapanması düşme sayılmaz."""
    if id_ == GUFO_ID:
        return True
    try:
        lines = open(FARM_CONFIG, encoding="utf-8").read().splitlines()
    except OSError:
        return False
    a, b = _slot_span(lines, id_) or (0, 0)
    return any(re.match(r"^\s*ttl:\s*0\s*(#.*)?$", l) for l in lines[a:b])


async def yeni_secim(ad: str):
    """Kullanıcı elle bir model açıyor: düşmüş, geri açılmayı bekleyen modellerin yerini alır."""
    manual.reset(ad)
    process_manager.dropped.clear()
    acik = await _swap_proxies()
    if acik is None:
        return  # llama-swap yanıt vermiyor: açık olan da düşmüş sanılmasın
    acik = set(acik) | set(await _swap_running())
    for i in manual.load():
        if i not in acik and i not in _loading:
            manual.remove(i)


async def elle_tur(now: float):
    """Bir tur: kilidi korur; otomatik geri kaldırması açık olan kart düşmüşse bellek yetiyorsa geri açar.
    Turda en çok bir model açılır ve yüklenen varken beklenir."""
    await _kilit()
    running = await _swap_liste()  # yanıt yoksa tur atlanır: "hepsi düştü" sanılmasın
    if _basla_kilidi.locked():
        return  # kullanıcı bir model başlatıyor: sonraki turda bakılır
    async with _basla_kilidi:
        await _geri_kaldir(now, running)


async def _geri_kaldir(now: float, running: dict):
    otomatik = user_settings.load()["auto_restart"]
    _kapananlari_dus(running)
    yukleniyor = (_loading or any(s != "ready" for s in running.values())
                  or any(p.status == ModelStatus.LOADING for p in process_manager.get_all_processes()))
    for id_ in otomatik:  # açık görülen kart, elle başlatılmamış olsa da istenmiş sayılır
        rakip = SWAP_PARTNER.get(id_, [])
        if (id_ in SWAP_PARTNER and running.get(id_) == "ready" and id_ not in manual.load() and id_ not in _durduruluyor
                and not any(r in running or r in _loading or r in manual.load() for r in rakip) and _suresiz(id_)):
            manual.add(id_)
    for id_ in manual.load():
        if id_ not in ITEMS:
            continue
        if running.get(id_) == "ready":
            manual.saglam(id_, now)
        elif id_ in running or id_ in _loading:
            continue
        elif id_ not in otomatik or not _suresiz(id_) or manual.bitti(id_) or any(r in running for r in SWAP_PARTNER.get(id_, [])):
            # geri kaldırılmayacak, boşta kapandı, denemeleri bitti ya da yerine başkası açıldı: kilidi de bırakır (sonraki tur)
            manual.remove(id_)
        elif manual.sirada(id_, now) and not yukleniyor:
            try:
                await _bellek_kontrol([id_], [])
            except HTTPException as e:
                _hatalar[id_] = e.detail  # bellek boşalınca yeniden denenir
                continue
            if id_ not in manual.load():
                continue  # denetim sürerken Durdur'a basıldı
            manual.denendi(id_, now)
            print(f"Restarting dropped model: {id_}")
            await _start(id_)
            return
    await process_manager.restore_dropped(now, not yukleniyor)


PRESETS = {p["id"]: [tuple(x) for x in p["steps"]] for p in DEFS["presets"]}
PRESET_ADLARI = {p["id"]: (_iki_dil(p["name"], ""), _iki_dil(p["note"], "")) for p in DEFS["presets"]}
TUMUNU_KAPAT = {p["id"] for p in DEFS["presets"] if p.get("all_off")}  # hatada durmaz; NPU ve Runner süreçlerini de kapatır


def _known(table, key):
    if key not in table:
        raise HTTPException(status_code=404, detail=L("Unknown item", "Bilinmeyen öğe"))


async def _unload(model_name: str):
    """Runner sürecini durdurur; durmadıysa ve hâlâ listedeyse hata verir."""
    if not await process_manager.unload_model(model_name) and any(
            p.model_name == model_name for p in process_manager.get_all_processes()):
        raise HTTPException(status_code=502, detail=L(f"Could not stop: {_ad(model_name)}", f"Durdurulamadı: {_ad(model_name)}"))


def _kart_adi(id_: str) -> str:
    if id_ == "vllm":
        return L("Safetensors model", "Safetensors modeli")
    return L("NPU model", "NPU modeli") if id_ == "npu" else L(*ITEMS[id_][0]) if id_ in ITEMS else id_


def _kayit_etiketi(e: dict) -> str:
    id_, model = e["id"], e["model"]
    if not model:
        return _kart_adi(id_)
    if id_ == GUFO_ID:
        model = next((m["ad"] for m in gufo_models.MODELLER if m["dosya"] == model), _ad(model))
    elif id_ not in ("npu", "vllm"):
        model = _ad(model).removesuffix(".bin")
    return f"{_kart_adi(id_)}: {model}"


@router.post("/preset/{ad}/save")
async def preset_save(ad: str):
    """Şu an açık kartları ve modellerini düzene kaydeder (önceki kaydın üstüne)."""
    _known(PRESETS, ad)
    if ad in TUMUNU_KAPAT:
        raise HTTPException(status_code=400, detail=L("This mode cannot be saved.", "Bu düzen kaydedilemez."))
    async with _basla_kilidi:
        try:
            running = await _swap_liste()  # yanıt yoksa model kartları eksik kaydedilmesin
        except Exception:
            raise HTTPException(status_code=502, detail=L("llama-swap did not answer, so nothing was saved. Try again in a moment.",
                                                          "llama-swap yanıt vermedi, hiçbir şey kaydedilmedi. Birazdan yeniden dene."))
        kayit = []
        for id_, (_, _, tur, _) in ITEMS.items():
            st = await _item_status(id_, running)
            # model kartı yalnızca llama-swap'ta açıksa: Runner Control'de açık olan sayılmaz
            if st["durum"] in ("acik", "yukleniyor") and (tur != "model" or id_ in running or id_ in _loading):
                if tur == "model" and not st.get("model"):
                    raise HTTPException(status_code=400, detail=L(
                        f"The selected model of {_kart_adi(id_)} could not be read, so nothing was saved.",
                        f"{_kart_adi(id_)} kartının seçili modeli okunamadı, hiçbir şey kaydedilmedi."))
                kayit.append({"id": id_, "model": st.get("model")})
        npu = await _npu_info()
        if npu["durum"] in ("acik", "yukleniyor") and npu["birim"] != "deactivating":
            kayit.append({"id": "npu", "model": await _npu_model() or npu["model"]})
        v = await _vllm_info()
        if v and v["durum"] in ("acik", "yukleniyor") and v["birim"] != "deactivating":
            kayit.append({"id": "vllm", "model": v["model"]})
        if not kayit:
            raise HTTPException(status_code=400, detail=L("Start the models you want first, then save.",
                                                          "Önce istediğin modelleri başlat, sonra kaydet."))
        kayitlar = user_settings.load(PRESETS)["saved_modes"]
        user_settings.update({"saved_modes": {**kayitlar, ad: kayit}}, PRESETS)
    return {"durum": "tamam", "duzen": ad}


async def _kayitli_baslat(ad: str, kayit: list):
    """Kaydedilmiş düzeni açar: önce her şey denetlenir (model, bellek), sonra kapat -> seç -> başlat."""
    _durdurulan.clear()  # buradan sonra basılan Durdur, düzenin başlatmasını iptal eder
    istenen = {e["id"]: e["model"] for e in kayit}
    npu_var, npu_model = "npu" in istenen, istenen.pop("npu", None)
    vllm_var, vllm_model = "vllm" in istenen, istenen.pop("vllm", None)
    running = await _swap_running()
    st = {i: await _item_status(i, running) for i in ITEMS}
    # model kartı yalnızca llama-swap'ta açıksa dolu: Runner Control'de açık olan yine de başlatılır
    dolu = {i for i in ITEMS if st[i]["durum"] in ("acik", "yukleniyor")
            and (ITEMS[i][2] != "model" or i in running or i in _loading)}

    def yok(id_, model, neden=""):
        raise HTTPException(status_code=409, detail=L(
            f"Saved model is not available: {_kart_adi(id_)}: {model}. {neden}Nothing was changed.",
            f"Kayıtlı model kullanılamıyor: {_kart_adi(id_)}: {model}. {neden}Hiçbir şey değiştirilmedi."))

    degisen, gufo_arg = set(), None
    for id_, model in istenen.items():
        if id_ not in ITEMS:
            yok(id_, model)
        tur = ITEMS[id_][2]
        if tur not in ("model", "stt") or (model and model == st[id_].get("model")):
            continue  # seçim aynı: listede olmasa da (klasör dışı dosya, tarama bitmemiş) çalışır
        degisen.add(id_)
        if not model or id_ in SABIT:
            yok(id_, model)
        if id_ == GUFO_ID:
            modeller = gufo_models.MODELLER or await asyncio.to_thread(gufo_models.listele, GUFO)  # açılışta tarama bitmemiş olabilir
            m = next((m for m in modeller if m["dosya"] == model), None)
            if not m or (m["loom"] and not gufo_models.kurulu(model)):
                yok(id_, model)
            if _gufo_hazirlik["ad"]:
                yok(id_, model, L(f"{_gufo_hazirlik['ad']} is being prepared. ", f"{_gufo_hazirlik['ad']} hazırlanıyor. "))
            gufo_arg = m["arg"]
        elif (model not in _stt_modeller() if tur == "stt" else
              model not in _listable() or not os.path.isfile(os.path.join(settings.MODELS_DIR, model))):
            yok(id_, model)

    npu = await _npu_info()
    npu_acik = npu["durum"] in ("acik", "yukleniyor") and npu["birim"] != "deactivating"
    npu_basla, npu_gb = False, None
    if npu_var:
        npu_basla = not npu_acik or (await _npu_model() or npu["model"]) != npu_model
        if npu_basla:
            npu_gb = (await _npu_installed(_flm()) or {}).get(npu_model) if npu["uygun"] else None
            if npu_gb is None:
                yok("npu", npu_model, f"{npu['neden']} " if npu["neden"] else "")
            if npu["birim"] == "deactivating":
                yok("npu", npu_model, L("It is still stopping, try again. ", "Hâlâ duruyor, tekrar dene. "))

    v = await _vllm_info()
    vllm_acik = bool(v) and v["durum"] in ("acik", "yukleniyor") and v["birim"] != "deactivating"
    vllm_basla, vllm_gb = False, None
    if vllm_var:
        vllm_basla = not vllm_acik or v["model"] != vllm_model
        if vllm_basla:
            bayt = vllm.models().get(vllm_model) if v else None
            if bayt is None:
                yok("vllm", vllm_model)
            if v["birim"] == "deactivating":
                yok("vllm", vllm_model, L("It is still stopping, try again. ", "Hâlâ duruyor, tekrar dene. "))
            vllm_gb = vllm.need_gb(bayt)
    vllm_kapat = vllm_acik and (vllm_basla or not vllm_var)

    # config.yaml yazılırsa llama-swap açık bütün modellerini kapatır
    yaz = any(i != GUFO_ID and ITEMS[i][2] == "model" for i in degisen)
    basla = [i for i in ITEMS if i in istenen and (
        i in degisen or i not in dolu or (yaz and ITEMS[i][2] == "model" and (i in running or i in _loading)))]
    # "Hepsini kapat"ın kapattıklarından kayıtta olmayanlar; kapalı görünen model de durdurulur (düşmüşse geri gelmesin)
    kapat_kapsami = {i for d in TUMUNU_KAPAT for e, i in PRESETS[d] if e == "stop"}
    kapat = [i for i in ITEMS if (i in kapat_kapsami and i not in istenen and (ITEMS[i][2] == "model" or i in dolu))
             or (yaz and ITEMS[i][2] == "model" and (i in running or i in _loading))]

    gerekli = 0.0
    for i in basla:
        if ITEMS[i][2] not in ("model", "stt"):
            continue
        try:
            if i == GUFO_ID and i in degisen:
                gerekli += _gufo_gb(gufo_arg)
            else:
                gerekli += _gerekli_gb(i, istenen[i]) if i in degisen else _gerekli_gb(i)
        except (HTTPException, OSError, TypeError) as e:  # TypeError: kart config.yaml'da yok
            yok(i, istenen[i], f"{e.detail} " if isinstance(e, HTTPException) else "")
    if npu_basla:
        gerekli += npu_gb
    if vllm_basla:
        gerekli += vllm_gb
    if gerekli:
        # Runner süreciyle paylaşılan kartın belleği boşalacak sayılmaz
        bos = _bos_gb() + sum(st[i]["bellek_gb"] or 0 for i in set(kapat) | set(basla)
                              if i in dolu and "runner_id" not in st[i])
        if npu_acik and (npu_basla or not npu_var):
            bos += npu["bellek_gb"] or 0
        if vllm_kapat:
            bos += v["bellek_gb"] or 0
        memory.kontrol(gerekli, bos - await _bekleyen_gb(set(kapat) | set(basla) | ({"vllm"} if vllm_kapat else set())))

    for i in kapat:
        await _stop(i)
    if not npu_var or (npu_basla and npu_acik):
        await _npu_stop()
    if not vllm_var or vllm_kapat:
        await _vllm_stop()
    for i in basla:
        if i not in degisen:
            continue
        if i not in kapat:
            await _stop(i)
        try:
            if i == GUFO_ID:
                gufo_models.secim_yaz(GUFO["state_file"], gufo_arg)
            elif ITEMS[i][2] == "stt":
                _stt_yaz(istenen[i])
            else:
                _set_slot_model(i, istenen[i])
        except OSError:
            raise HTTPException(status_code=502, detail=L("Model selection could not be saved.", "Model seçimi kaydedilemedi."))
    # sohbet kilidi bekleme başlamadan kurulur: aradaki denetim turu kilidi kaldırmasın
    for i in basla:
        if i in SWAP_PARTNER and i not in _durdurulan:
            await yeni_secim(i)
    for i in ITEMS:
        if i in istenen and i in SWAP_PARTNER and i not in _durdurulan and (i in basla or i in running or i in _loading):
            if i not in basla:
                _durduruluyor.discard(i)  # zaten açık: artık kullanıcı istiyor
            manual.add(i, SWAP_PARTNER[i])
    await _kilit()
    if yaz:
        await asyncio.sleep(RELOAD_BEKLE)
    for i in basla:
        if i not in _durdurulan:
            await _start(i)
    if npu_basla and "npu" not in _durdurulan:
        if npu_model != npu["model"]:
            try:
                _npu_yaz(npu_model)
            except OSError:
                raise HTTPException(status_code=502, detail=L("Model selection could not be saved.", "Model seçimi kaydedilemedi."))
        await _npu_calistir(npu_model, npu_gb, npu["durum"] == "hata")
    if vllm_basla and "vllm" not in _durdurulan:
        await _vllm_calistir(vllm_model, vllm_gb, v["durum"] == "hata")
    return {"durum": "tamam", "duzen": ad}


@router.post("/preset/{ad}")
async def preset(ad: str):
    global _acilis_iptal
    _known(PRESETS, ad)
    if _acilis_sarti.get() is None:
        _acilis_iptal = True
    _hata_temizle()
    basla = [i for e, i in PRESETS[ad] if e == "start" and ITEMS[i][2] == "model"]
    if all(e == "stop" for e, _ in PRESETS[ad]) and (
            ad in TUMUNU_KAPAT or ad not in user_settings.load(PRESETS)["saved_modes"]):
        return await _preset(ad, basla)  # yalnızca durduran düzen başlatma kilidini beklemez
    async with _basla_kilidi:
        if await _acilis_vazgec():
            return {"durum": "atlandi"}
        # kayıt kilit içinde okunur: sırada öndeki Kaydet sayılır
        kayit = None if ad in TUMUNU_KAPAT else user_settings.load(PRESETS)["saved_modes"].get(ad)
        if kayit:
            return await _kayitli_baslat(ad, kayit)
        return await _preset(ad, basla)


async def _preset(ad: str, basla: list):
    if basla:
        serbest = [i for e, i in PRESETS[ad] if e == "stop" and ITEMS[i][2] == "model"]
        await _bellek_kontrol(basla, serbest + [p for i in basla for p in SWAP_PARTNER.get(i, [])])
        for i in basla:
            if i in SWAP_PARTNER:
                await yeni_secim(i)
    hata = []
    for eylem, id_ in PRESETS[ad]:
        if eylem == "stop":
            _durdurulan.add(id_)
        try:
            await (_start if eylem == "start" else _stop)(id_)
        except Exception:
            if ad not in TUMUNU_KAPAT:
                raise
            hata.append(L(*ITEMS[id_][0]))
    if ad in TUMUNU_KAPAT:
        process_manager.dropped.clear()
        _durdurulan.add("npu")
        try:
            await _npu_stop()
        except Exception:
            hata.append(L("NPU model", "NPU modeli"))
        _durdurulan.add("vllm")
        try:
            await _vllm_stop()
        except Exception:
            hata.append(_kart_adi("vllm"))
        for p in list(process_manager.get_all_processes()):
            if getattr(p, "unit", None):
                continue  # ayrı systemd biriminde: yalnızca açık Durdur ile kapanır
            try:
                await _unload(p.model_name)
            except Exception:
                hata.append(_ad(p.model_name))
    if hata:
        raise HTTPException(status_code=502, detail=L("Could not stop: ", "Durdurulamadı: ") + ", ".join(hata))
    return {"durum": "tamam", "duzen": ad}


@router.post("/runner/{model_name:path}/stop")
async def runner_stop(model_name: str):
    if not await process_manager.unload_model(model_name):
        raise HTTPException(status_code=404, detail=L("Process not found", "Süreç bulunamadı"))
    return {"durum": "tamam"}


def _flm() -> Optional[str]:
    return settings.FLM_BIN or shutil.which("flm") or (NPU_FLM if os.path.isfile(NPU_FLM) else None)


async def _npu_ready() -> bool:
    try:
        async with httpx.AsyncClient(timeout=2) as c:
            return (await c.get(f"http://127.0.0.1:{NPU_PORT}/v1/models")).status_code == 200
    except httpx.HTTPError:
        return False


async def _npu_installed(flm: str) -> Optional[dict]:
    """İndirilmiş modeller (etiket -> footprint GB ya da None); flm başarısızsa None. 30 sn önbellekli."""
    global _npu_cache
    if _npu_cache and time.monotonic() - _npu_cache[0] < 30:
        return _npu_cache[1]
    rc, out = await _exec(flm, "list", "--filter", "installed", "--json", timeout=5)
    try:
        if rc != 0:
            raise ValueError
        modeller = {}
        for m in json.loads(out)["models"]:
            fp = m.get("footprint")
            ok = isinstance(fp, (int, float)) and not isinstance(fp, bool) and math.isfinite(fp) and fp > 0
            modeller[m["name"]] = float(fp) if ok else None
    except (ValueError, KeyError, TypeError, AttributeError):
        modeller = None
    _npu_cache = (time.monotonic(), modeller)
    return modeller


async def _npu_info() -> dict:
    """NPU kartı: durum, indirilmiş modeller (etiket -> footprint GB), seçili model."""
    flm = _flm()
    neden = (None if flm and os.path.exists(NPU_DEVICE) else
             L("FastFlowLM (flm) not found.", "FastFlowLM (flm) bulunamadı.") if not flm else
             L("NPU device not found.", "NPU aygıtı bulunamadı."))
    modeller = {}
    if not neden:
        modeller = await _npu_installed(flm)
        if modeller is None:
            neden, modeller = L("flm could not list models.", "flm modelleri listeleyemedi."), {}
    try:
        with open(NPU_JSON, encoding="utf-8") as f:
            model = json.load(f)["model"]
    except (OSError, ValueError, KeyError, TypeError):
        model = None
    if not isinstance(model, str) or model not in modeller:
        model = next(iter(modeller), None)
    active, _ = await _unit(NPU_UNIT)
    durum = {"active": "acik", "activating": "yukleniyor", "deactivating": "yukleniyor", "failed": "hata"}.get(active, "kapali")
    if durum == "acik" and not await _npu_ready():
        durum = "yukleniyor"
    if durum == "kapali" and _npu_beklenen:
        durum = "hata"
    return {
        "id": "npu", "ad": L("NPU model", "NPU modeli"),
        "aciklama": L("Small model on the NPU; low power, leaves the GPU free",
                      "NPU'da küçük model; az güç harcar, ekran kartını boş bırakır"),
        "durum": durum, "birim": active, "uygun": neden is None, "neden": neden, "model": model,
        "hata": (await _unit_hatasi(NPU_UNIT) if active == "failed" else
                 L("NPU model stopped unexpectedly. See the log.", "NPU modeli beklenmedik biçimde durdu. Kayda bak."))
                if durum == "hata" else None,
        "modeller": list(modeller), "footprint_gb": modeller.get(model),
        "adres": f"http://127.0.0.1:{NPU_PORT}/v1",
        "bellek_gb": modeller.get(model) if durum in ("acik", "yukleniyor") else None,
    }


async def _npu_stop():
    global _npu_beklenen
    _npu_beklenen = False
    if (await _unit(NPU_UNIT))[0] in ("", "inactive"):
        return
    rc, _ = await _exec(*SYSTEMCTL, "stop", NPU_UNIT)
    if rc != 0:
        raise HTTPException(status_code=502, detail=L("Service could not be stopped: NPU model", "Servis durdurulamadı: NPU modeli"))


async def _npu_model() -> Optional[str]:
    """Çalışan ve hazır NPU modelinin etiketi (birimin `flm serve <etiket>` komutundan); yoksa None."""
    active, pid = await _unit(NPU_UNIT)
    if active != "active" or not pid or not await _npu_ready():
        return None
    try:
        cmd = psutil.Process(pid).cmdline()
        return cmd[cmd.index("serve") + 1]
    except (psutil.Error, ValueError, IndexError):
        return None


async def _vllm_served() -> Optional[str]:
    """vLLM'in yanıt verdiği model adı; hazır değilse None."""
    try:
        async with httpx.AsyncClient(timeout=2, trust_env=False) as c:
            r = await c.get(f"http://127.0.0.1:{vllm.CFG['port']}/v1/models")
            return r.json()["data"][0]["id"] if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
        return None


async def _vllm_info() -> Optional[dict]:
    """Safetensors kartı; motor yoksa None."""
    m = vllm.motor()
    if not m:
        return None
    modeller = vllm.models()
    try:
        with open(m["state_file"], encoding="utf-8") as f:
            model = json.load(f)["model"]
    except (OSError, ValueError, KeyError, TypeError):
        model = None
    if not isinstance(model, str) or model not in modeller:
        model = next(iter(modeller), None)
    active, pid = await _unit(m["unit"])
    durum = {"active": "acik", "activating": "yukleniyor", "deactivating": "yukleniyor", "failed": "hata"}.get(active, "kapali")
    if durum == "acik":
        calisan = await _vllm_served()
        durum, model = ("acik", calisan) if calisan else ("yukleniyor", model)
    if durum == "kapali" and _vllm_beklenen:
        durum = "hata"
    bayt = modeller.get(model)
    return {
        "id": "vllm", "ad": _kart_adi("vllm"),
        "aciklama": L("Opens Safetensors, AWQ and GPTQ models with vLLM on the graphics card",
                      "Safetensors, AWQ ve GPTQ modellerini vLLM ile ekran kartında açar"),
        "durum": durum, "birim": active, "uygun": True, "neden": None, "model": model,
        "hata": (await _unit_hatasi(m["unit"]) if active == "failed" else
                 L("Safetensors model stopped unexpectedly. See the log.", "Safetensors modeli beklenmedik biçimde durdu. Kayda bak."))
                if durum == "hata" else None,
        "modeller": [{"ad": a, "harici": model_links.is_external(os.path.join(m["models_dir"], a))} for a in modeller],
        "footprint_gb": None if bayt is None else vllm.need_gb(bayt),
        "adres": f"http://127.0.0.1:{m['port']}/v1",
        "bellek_gb": _rss_gb([pid] if pid else []) if durum in ("acik", "yukleniyor") else None,
    }


async def _vllm_stop():
    global _vllm_beklenen
    _vllm_beklenen = False
    m = vllm.motor()
    if not m or (await _unit(m["unit"]))[0] in ("", "inactive"):
        return
    rc, _ = await _exec(*SYSTEMCTL, "stop", m["unit"])
    if rc != 0:
        raise HTTPException(status_code=502, detail=L("Service could not be stopped: Safetensors model",
                                                      "Servis durdurulamadı: Safetensors modeli"))


async def _vllm_model() -> Optional[str]:
    """Çalışan ve hazır vLLM modeli; birim kapalıysa porttaki başka bir sunucuya bakılmaz."""
    m = vllm.motor()
    if not m or (await _unit(m["unit"]))[0] != "active":
        return None
    return await _vllm_served()


def _vllm_yaz(model: str):
    yol = vllm.CFG["state_file"]
    with open(yol + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"model": model}, f)
    os.replace(yol + ".tmp", yol)


async def _vllm_calistir(model: str, gerekli: float, hatali: bool):
    """vLLM birimini açar. Denetimleri (bellek dahil) ve başlatma kilidini çağıran yapar."""
    global _vllm_beklenen
    if hatali:
        await _exec(*SYSTEMCTL, "reset-failed", vllm.CFG["unit"])
    try:
        _vllm_yaz(model)  # yüklenirken kart ve kayıtlı düzen hangi model olduğunu bilsin
    except OSError:
        raise HTTPException(status_code=502, detail=L("Model selection could not be saved.", "Model seçimi kaydedilemedi."))
    rc, _ = await _exec(*vllm.komut(model, gerekli))
    if rc != 0:
        raise HTTPException(status_code=502, detail=L("Service could not be started: Safetensors model",
                                                      "Servis başlatılamadı: Safetensors modeli"))
    _vllm_beklenen = True


async def chat_targets() -> list:
    """Şu an hazır, sohbet edilebilen çiftlik ve NPU modelleri. Hiçbir modeli başlatmaz."""
    out = [{"source": "farm", "model": m, "label": L(*ITEMS[m][0]) if m in ITEMS else m}
           for m, state in (await _swap_running()).items() if state == "ready" and SOHBET.get(m, True)]
    npu = await _npu_model()
    if npu:
        out.append({"source": "npu", "model": npu, "label": f"{L('NPU model', 'NPU modeli')} · {npu}"})
    v = await _vllm_model()
    if v:
        out.append({"source": "vllm", "model": v, "label": f"{_kart_adi('vllm')} · {v}"})
    return out


async def chat_url(source: str, model: str) -> str:
    """Hazır çiftlik/NPU modelinin sohbet adresi. Hazır değilse 409: llama-swap'a yüklü olmayan
    bir model adı gitmez (gitse o modeli yükler, başka modeli kapatırdı)."""
    if source == "farm" and SOHBET.get(model, True) and (await _swap_running()).get(model) == "ready":
        return SWAP + "/v1/chat/completions"
    if source == "npu" and model and await _npu_model() == model:
        return f"http://127.0.0.1:{NPU_PORT}/v1/chat/completions"
    if source == "vllm" and model and await _vllm_model() == model:
        return f"http://127.0.0.1:{vllm.CFG['port']}/v1/chat/completions"
    raise HTTPException(status_code=409, detail=L(
        f"'{model}' is not running or not ready. Start it on the Farm page first.",
        f"'{model}' çalışmıyor ya da hazır değil. Önce Çiftlik sayfasından başlat."))


async def connect_targets() -> list:
    """Bağlan bilgisi için hazır çiftlik ve NPU modelleri: dinlenen adres ve model adı."""
    u = urlparse(SWAP)
    out = [{"source": "farm", "model": m, "host": u.hostname or "", "port": u.port or 80}
           for m, state in (await _swap_running()).items() if state == "ready"]
    npu = await _npu_model()
    if npu:
        out.append({"source": "npu", "model": npu, "host": "127.0.0.1", "port": NPU_PORT})
    v = await _vllm_model()
    if v:
        out.append({"source": "vllm", "model": v, "host": "127.0.0.1", "port": vllm.CFG["port"]})
    return out


async def addresses() -> list:
    """Kartların ve NPU modelinin API adresleri, kapalı olanlar da dahil. Hiçbir şeyi başlatmaz."""
    running = await _swap_running()
    out = [{"id": i, "ad": L(*ad), "url": SWAP + "/v1", "model": i, "acik": running.get(i) == "ready"}
           for i, (ad, _, tur, _) in ITEMS.items() if tur == "model"]
    for satir in filter(None, (s.strip() for s in settings.EXTRA_API_ADDRESSES.split(";"))):
        model, ad, url = ([x.strip() for x in satir.split("|")] + ["", ""])[:3]
        if url:
            out.append({"id": f"extra:{model}:{url}", "ad": ad or model, "url": url, "model": model, "acik": running.get(model) == "ready"})
    npu = await _npu_info()
    if npu["model"]:
        out.append({"id": "npu", "ad": npu["ad"], "url": npu["adres"], "model": npu["model"], "acik": npu["durum"] == "acik"})
    v = await _vllm_info()
    if v and v["model"]:
        out.append({"id": "vllm", "ad": v["ad"], "url": v["adres"], "model": v["model"], "acik": v["durum"] == "acik"})
    for i, (ad, _, tur, _) in ITEMS.items():
        url = f"http://127.0.0.1:{STT_PORT}/inference" if tur == "stt" else DENE.get(i, {}).get("url") or URLLER.get(i)
        if tur != "model" and url:
            out.append({"id": i, "ad": L(*ad), "url": url, "model": None,
                        "acik": (await _item_status(i, running))["durum"] == "acik"})
    return out


async def _baska_calisiyor(ad: str, ayar: dict, running: dict) -> bool:
    """Düzenin kaydında olmayan bir şey çalışıyor mu? (kayıtsız düzende: herhangi bir şey)"""
    ogeler = [await _item_status(i, running) for i in ITEMS]
    acik = set(running) | {i for i, o in zip(ITEMS, ogeler) if o["durum"] not in ("kapali", "hata")}
    if (await _unit(NPU_UNIT))[0] not in ("", "inactive", "failed"):
        acik.add("npu")
    if vllm.motor() and (await _unit(vllm.CFG["unit"]))[0] not in ("", "inactive", "failed"):
        acik.add("vllm")
    kayit = [] if ad in TUMUNU_KAPAT else ayar.get("saved_modes", {}).get(ad, [])
    return bool(process_manager.get_all_processes() or acik - {e["id"] for e in kayit})


async def apply_startup_preset() -> Optional[str]:
    """Ayarlar'daki başlangıç düzenini bir kez uygular. Yalnızca ayar seçiliyse, çalışan bir şey yoksa
    (kayıtlı düzende: çalışanların hepsi kayıttaysa) ve bellek yetiyorsa (düzenin kendi denetimi). Varsayılan: yok."""
    ayar = user_settings.load(PRESETS)
    ad = ayar["startup_preset"]
    if not ad:
        return None

    def atla(en, tr):
        _acilis_hata(L(*PRESET_ADLARI[ad][0]), L(en, tr))
        return "skipped"

    # yalnızca gerçekten düşmüş olan sayılır: açık duran model de elle açılanlar listesinde olabilir
    if set(manual.load()) & set(ayar["auto_restart"]) - set(await _swap_running()) or process_manager.dropped:
        return atla("skipped, a dropped model comes back instead", "atlandı, onun yerine düşen model geri geliyor")
    try:  # llama-swap henüz ayakta değilse "hiçbir şey çalışmıyor" sanılmasın
        (await _swap("GET", "/running")).raise_for_status()
    except Exception:
        return atla("skipped, llama-swap is not reachable", "atlandı, llama-swap'a ulaşılamıyor")
    if await _baska_calisiyor(ad, ayar, await _swap_running()):
        return atla("skipped, something is already running", "atlandı, çalışan başka bir şey var")
    try:
        if (await preset(ad) or {}).get("durum") == "atlandi":
            return "skipped"
    except HTTPException as e:
        _acilis_hata(L(*PRESET_ADLARI[ad][0]), e.detail)
        return "failed"
    print(f"Startup preset applied: {ad}")
    return ad


# --- Açılışta çalıştır ---

def _hata_temizle():
    """Kullanıcı elle bir şey başlattı ya da seçimi değiştirdi: eski açılış hatası gösterilmez."""
    if _acilis_sarti.get() is None:
        _acilis_hatalari.clear()


def _acilis_hata(ad: str, neden: str):
    if _acilis_iptal:
        return
    _acilis_hatalari.append(f"{ad}: {neden}")
    print(f"Run at startup: {ad}: {neden}")


def _neden(e: Exception) -> str:
    return e.detail if isinstance(e, HTTPException) else type(e).__name__


async def _uyu(sn: float):
    await asyncio.sleep(sn)


def _acilis_isareti() -> bool:
    """Bu bilgisayar açılışında ilk kez mi? İşareti yazar; okunamıyor ya da yazılamıyorsa hiçbir şey başlatılmaz."""
    boot = manual._boot()
    if not boot:
        return False
    try:
        with open(ACILIS_FILE, encoding="utf-8") as f:
            if f.read().strip() == boot:
                return False
    except (OSError, ValueError):
        pass
    try:
        os.makedirs(os.path.dirname(ACILIS_FILE), exist_ok=True)
        with open(ACILIS_FILE + ".tmp", "w", encoding="utf-8") as f:
            f.write(boot)
        os.replace(ACILIS_FILE + ".tmp", ACILIS_FILE)
    except OSError as e:
        print(f"Run at startup skipped, boot marker could not be written: {e}")
        return False
    return True


def _durum_secimi(yol: str) -> Optional[str]:
    """NPU / Safetensors durum dosyasındaki seçim; listede olup olmadığına bakmaz."""
    try:
        with open(yol, encoding="utf-8") as f:
            model = json.load(f)["model"]
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return model if isinstance(model, str) else None


async def _eksik_model(id_: str, model: Optional[str] = None) -> Optional[str]:
    """Kartın modeli henüz diskte yoksa adı (diski sonradan bağlanabilir). Başka sorunlar None: onları
    başlatma kendisi bildirir. `model`: kayıtlı düzendeki; None: karttaki seçim."""
    if id_ == "npu":
        info = await _npu_info()
        model = model or _durum_secimi(NPU_JSON)
        return model if info["uygun"] and model and model not in info["modeller"] else None
    if id_ == "vllm":
        if not vllm.motor():
            return None
        model = model or _durum_secimi(vllm.CFG["state_file"])
        return model if model and model not in vllm.models() else None
    if id_ not in ITEMS or ITEMS[id_][2] not in ("model", "stt"):
        return None
    tur = ITEMS[id_][2]
    simdiki = os.path.basename(_stt_yol()) if tur == "stt" else _slot_model(id_)
    if model and model != simdiki:
        if id_ == GUFO_ID:
            modeller = gufo_models.MODELLER or await asyncio.to_thread(gufo_models.listele, GUFO)
            var = any(m["dosya"] == model for m in modeller)
        elif tur == "stt":
            var = model in _stt_modeller()
        else:
            var = model in _listable() and os.path.isfile(os.path.join(settings.MODELS_DIR, model))
        return None if var else model
    try:
        yollar = [_stt_yol()] if tur == "stt" else _slot_files(id_)
    except FileNotFoundError:
        return simdiki if id_ == GUFO_ID else None  # Gufo paketi henüz görünmüyor
    except (OSError, TypeError):
        return None
    for yol in yollar:
        try:
            memory.dosya_bayt(yol)
        except OSError:
            return os.path.basename(yol)
    return None


async def _yukleme_bekle():
    """Süren yükleme bitene dek bekler: NPU ile ekran kartı aynı anda ağır yüklenmez."""
    for _ in range(ACILIS_YUKLEME_TUR):
        running = await _swap_running()
        v = await _vllm_info()
        if not (_loading or "starting" in running.values() or (await _npu_info())["durum"] == "yukleniyor"
                or (v and v["durum"] == "yukleniyor")):
            return
        await _uyu(ACILIS_ARA)
    raise HTTPException(status_code=409, detail=L("loading did not finish in time", "yükleme zamanında bitmedi"))


async def _acilis_durumu(id_: str, running: dict) -> dict:
    if id_ == "npu":
        return await _npu_info()
    if id_ == "vllm":
        return await _vllm_info() or {"durum": "kapali", "hata": None}
    return await _item_status(id_, running)


async def _acilis_vazgec() -> bool:
    """Açılışın başlatması: kilit alındıktan sonra, bir şey değiştirmeden önce yeniden sorulur."""
    sart = _acilis_sarti.get()
    return sart is not None and not await sart()


async def _acilis_cagir(sart, cagri):
    jeton = _acilis_sarti.set(sart)
    try:
        return await cagri()
    finally:
        _acilis_sarti.reset(jeton)


# Aşağıdaki iki denetimde beklemeler önce: kullanıcının Durdur'u, işareti ve iptali en son okunur.
async def _kart_uygun(id_: str) -> bool:
    running = await _swap_liste()
    acik = (await _acilis_durumu(id_, running))["durum"] in ("acik", "yukleniyor")
    return not (acik or _acilis_iptal or id_ in _durdurulan or id_ not in user_settings.load(PRESETS)["startup_cards"]
                or any(r in running or r in _loading for r in [id_, *SWAP_PARTNER.get(id_, [])]))


async def _kombin_uygun(ad: str, ids: set) -> bool:
    baska = await _baska_calisiyor(ad, user_settings.load(PRESETS), await _swap_liste())
    return not (baska or _acilis_iptal or ids & _durdurulan or user_settings.load(PRESETS)["startup_preset"] != ad)


async def _acilis_karti(id_: str) -> Optional[str]:
    """Bir kartı açar ve yüklemesini bekler. Model dosyası henüz yoksa adını döndürür (yeniden denenir).
    Zaten açıksa ya da birlikte açık kalamayanı açıksa dokunmaz."""
    if _acilis_iptal:
        return None
    await _yukleme_bekle()
    if not await _kart_uygun(id_):
        return None
    if eksik := await _eksik_model(id_):
        return eksik
    cagri = npu_start if id_ == "npu" else vllm_start if id_ == "vllm" else partial(start, id_)
    await _acilis_cagir(partial(_kart_uygun, id_), cagri)
    await _yukleme_bekle()
    sonuc = await _acilis_durumu(id_, await _swap_running())
    if sonuc["durum"] == "hata":
        _acilis_hata(_kart_adi(id_), sonuc["hata"])
    return None


async def _acilis_kartlar():
    secili = user_settings.load(PRESETS)["startup_cards"]
    bekleyen = [i for i in [*ITEMS, "npu", "vllm"] if i in secili]
    for tur in range(ACILIS_DOSYA_TUR + 1):
        eksik = {}
        for id_ in bekleyen:
            try:
                if yok := await _acilis_karti(id_):
                    eksik[id_] = yok
            except Exception as e:  # biri düşse de diğerleri sürer
                _acilis_hata(_kart_adi(id_), _neden(e))
        bekleyen = list(eksik)
        if not bekleyen:
            return
        if tur < ACILIS_DOSYA_TUR:
            await _uyu(ACILIS_DOSYA_ARA)
    for id_, yok in eksik.items():
        _acilis_hata(_kart_adi(id_), L(f"model file not found: {yok}", f"model dosyası bulunamadı: {yok}"))


async def _acilis_kombin(ad: str):
    """Kombinin modellerinden biri henüz diskte yoksa bekler, sonra düzeni uygular."""
    for tur in range(ACILIS_DOSYA_TUR + 1):
        ayar = user_settings.load(PRESETS)
        kayit = None if ad in TUMUNU_KAPAT else ayar["saved_modes"].get(ad)
        istenen = ([(e["id"], e["model"]) for e in kayit] if kayit
                   else [(i, None) for e, i in PRESETS[ad] if e == "start"])
        if _acilis_iptal or ayar["startup_preset"] != ad or _durdurulan & {i for i, _ in istenen}:
            return
        eksik = None
        for id_, model in istenen:
            if yok := await _eksik_model(id_, model):
                eksik = f"{_kart_adi(id_)}: {yok}"
                break
        if not eksik:
            sart = partial(_kombin_uygun, ad, {i for i, _ in istenen})
            if await _acilis_cagir(sart, apply_startup_preset) == ad:
                await _yukleme_bekle()  # yükleme hatası arka planda çıkar
                running = await _swap_running()
                for id_, _ in istenen:
                    sonuc = await _acilis_durumu(id_, running)
                    if sonuc["durum"] == "hata":
                        _acilis_hata(_kart_adi(id_), sonuc["hata"])
            return
        if tur < ACILIS_DOSYA_TUR:
            await _uyu(ACILIS_DOSYA_ARA)
    _acilis_hata(L(*PRESET_ADLARI[ad][0]), L(f"model file not found: {eksik}", f"model dosyası bulunamadı: {eksik}"))


async def acilis():
    """Panel görevi: bilgisayar açılışı başına bir kez açılış seçimini çalıştırır (kombin, yoksa kartlar)."""
    try:
        if not _acilis_isareti():
            return
        ayar = user_settings.load(PRESETS)
        set_lang(ayar["language"])
        if not ayar["startup_preset"] and not ayar["startup_cards"]:
            return
        for _ in range(ACILIS_SWAP_TUR):
            try:
                await _swap_liste()
                break
            except Exception:
                await _uyu(ACILIS_ARA)
        else:
            _acilis_hata("llama-swap", L("did not answer, nothing was started", "yanıt vermedi, hiçbir şey başlatılmadı"))
            return
        ad = user_settings.load(PRESETS)["startup_preset"]  # beklerken değişmiş olabilir
        if ad and ad not in TUMUNU_KAPAT:  # eskiden kaydedilmiş "hepsini kapat" yok sayılır
            await _acilis_kombin(ad)
        else:
            await _acilis_kartlar()
    except Exception as e:  # görev sessizce ölmesin
        _acilis_hata(L("Startup", "Açılış"), _neden(e))


@router.get("/{id_}/log")
async def item_log(id_: str):
    """Kartın son ~50 kayıt satırı (salt okunur). Birim adı istemciden değil, sunucu tanımlarından gelir."""
    if id_ == "npu":
        unit = NPU_UNIT
    elif id_ == "vllm" and vllm.motor():
        unit = vllm.CFG["unit"]
    else:
        _known(ITEMS, id_)
        tur, unit = ITEMS[id_][2], ITEMS[id_][3]
        if tur == "model":
            try:
                metin = (await _swap("GET", "/logs", timeout=5)).text
            except httpx.HTTPError:
                metin = ""
            desen = re.compile(rf"(?<![\w-]){re.escape(id_)}(?![\w-])")
            return {"satirlar": [l for l in metin.splitlines() if desen.search(l)][-50:]}
    _, out = await _exec("journalctl", "--user", "-u", unit, "-n", "50", "--no-pager", "-o", "cat", timeout=5)
    return {"satirlar": out.splitlines()[-50:]}


DENE_SINIR = 20 * 1024 * 1024  # ses ve görsel üst sınırı
DENE_METIN = 2000
DENE_EK = 64 * 1024  # multipart sınırları ve alan başlıkları için pay


@router.post("/{id_}/try")
async def try_item(id_: str, request: Request):
    """Deneme kutusu: ses -> yazı (stt), yazı -> ses (tts), görsel -> yazı (ocr).
    Yalnızca servis zaten çalışıyorsa; hiçbir şeyi başlatmaz (kapalıysa 409)."""
    if id_ not in DENE:
        raise HTTPException(status_code=404, detail=L("This card has no test box.", "Bu kartta deneme kutusu yok."))
    tur = DENE[id_]["kind"]
    if tur == "ocr":  # llama-swap'a yalnızca hazır modelin adı gider (gitmezse modeli yüklerdi)
        hazir = (await _swap_running()).get(id_) == "ready"
    elif tur == "stt":
        hazir = _listener_pid(STT_PORT) is not None
    else:
        hazir = (await _unit(ITEMS[id_][3]))[0] == "active"
    if not hazir:
        ad = L(*ITEMS[id_][0])
        raise HTTPException(status_code=409, detail=L(f"{ad} is not running. Start it first.", f"{ad} çalışmıyor. Önce başlat."))
    # Gövde ayrıştırılmadan önce boyut: Content-Length yoksa 411, büyükse 413
    uzunluk = request.headers.get("content-length")
    if uzunluk is None:
        raise HTTPException(status_code=411, detail=L("Content-Length is required.", "Content-Length gerekli."))
    if not (uzunluk.isascii() and uzunluk.isdigit()):
        raise HTTPException(status_code=400, detail=L("Invalid Content-Length.", "Geçersiz Content-Length."))
    if int(uzunluk) > DENE_SINIR + DENE_EK:
        raise HTTPException(status_code=413, detail=L("File is larger than 20 MB.", "Dosya 20 MB'tan büyük."))
    async with request.form() as form:
        file, text = form.get("file"), form.get("text")
        if not isinstance(file, UploadFile):
            file = None
        if tur == "tts":
            if not isinstance(text, str) or not text.strip() or len(text) > DENE_METIN:
                raise HTTPException(status_code=400, detail=L(f"Enter 1-{DENE_METIN} characters of text.", f"1-{DENE_METIN} karakter yazı gir."))
        else:
            veri = await file.read(DENE_SINIR + 1) if file else b""
            if len(veri) > DENE_SINIR:
                raise HTTPException(status_code=413, detail=L("File is larger than 20 MB.", "Dosya 20 MB'tan büyük."))
            tip = (file.content_type or "") if file else ""
            dosya_adi = (file.filename or "audio.wav") if file else "audio.wav"
            if not veri or (tur == "ocr" and not tip.startswith("image/")):
                raise HTTPException(status_code=400, detail=L("Choose an image file." if tur == "ocr" else "Choose an audio file.",
                                                              "Bir görsel dosyası seç." if tur == "ocr" else "Bir ses dosyası seç."))
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(300.0 if tur == "ocr" else 120.0, connect=5.0)) as c:
            if tur == "stt":
                r = await c.post(f"http://127.0.0.1:{STT_PORT}/inference", data={"response_format": "json"},
                                 files={"file": (dosya_adi, veri, tip or "audio/wav")})
            elif tur == "tts":
                r = await c.post(DENE[id_]["url"], json={"input": text.strip(), "lang": L("en", "tr")})
            else:
                r = await c.post(SWAP + "/v1/chat/completions", json={
                    "model": id_, "temperature": 0, "max_tokens": 4096,
                    "messages": [{"role": "user", "content": [
                        {"type": "image_url", "image_url": {"url": f"data:{tip};base64,{base64.b64encode(veri).decode()}"}},
                        {"type": "text", "text": "OCR:"}]}]})
        if r.status_code >= 400:
            raise HTTPException(status_code=502, detail=L("Service error: ", "Servis hatası: ") + r.text[:300])
        if tur == "tts":
            return Response(r.content, media_type=r.headers.get("content-type", "audio/wav"))
        return {"text": (r.json()["text"] if tur == "stt" else r.json()["choices"][0]["message"]["content"]).strip()}
    except httpx.TimeoutException:
        raise HTTPException(status_code=504, detail=L("No response in time.", "Zamanında yanıt gelmedi."))
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
        raise HTTPException(status_code=502, detail=L(f"Could not reach the service ({type(e).__name__}).",
                                                      f"Servise ulaşılamadı ({type(e).__name__})."))


@router.post("/npu/start")
async def npu_start():
    _hata_temizle()
    async with _basla_kilidi:
        if await _acilis_vazgec():
            return {"durum": "tamam"}
        info = await _npu_info()
        if not info["uygun"]:
            raise HTTPException(status_code=409, detail=info["neden"])
        if not info["model"]:
            raise HTTPException(status_code=409, detail=L("No NPU model downloaded.", "NPU modeli indirilmemiş."))
        if info["birim"] == "deactivating":
            raise HTTPException(status_code=409, detail=L("NPU model is stopping, try again in a moment.", "NPU modeli duruyor, birazdan tekrar dene."))
        if info["durum"] not in ("kapali", "hata"):
            return {"durum": "tamam"}
        gerekli, bos = info["footprint_gb"], _bos_gb()
        if gerekli is None:
            raise HTTPException(status_code=409, detail=L("Memory need of this NPU model is unknown.", "Bu NPU modelinin bellek ihtiyacı bilinmiyor."))
        memory.kontrol(gerekli, bos - await _bekleyen_gb())
        await _npu_calistir(info["model"], gerekli, info["durum"] == "hata")
        return {"durum": "tamam"}


async def _npu_calistir(model: str, gerekli: float, hatali: bool):
    """NPU birimini açar. Denetimleri (bellek dahil) ve başlatma kilidini çağıran yapar."""
    global _npu_beklenen
    if hatali:
        await _exec(*SYSTEMCTL, "reset-failed", NPU_UNIT)
    rc, _ = await _exec("systemd-run", *SYSTEMCTL[1:], "--unit", NPU_UNIT.removesuffix(".service"), "--collect",
                        "-p", f"MemoryMax={math.ceil(gerekli) + 4}G", _flm(), "serve", model,
                        "--host", "127.0.0.1", "--port", str(NPU_PORT),
                        *(["--cors-origins", settings.FLM_CORS_ORIGINS] if settings.FLM_CORS_ORIGINS else []))
    if rc != 0:
        raise HTTPException(status_code=502, detail=L("Service could not be started: NPU model", "Servis başlatılamadı: NPU modeli"))
    _npu_beklenen = True


@router.post("/npu/stop")
async def npu_stop():
    _durdurulan.add("npu")
    await _npu_stop()
    return {"durum": "tamam"}


@router.post("/npu/model")
async def npu_set_model(govde: dict = Body(...)):
    info = await _npu_info()
    if info["durum"] not in ("kapali", "hata"):
        raise HTTPException(status_code=409, detail=L("Stop the NPU model before changing it.", "Değiştirmeden önce NPU modelini durdur."))
    if govde.get("model") not in info["modeller"]:
        raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
    _npu_yaz(govde["model"])
    return {"durum": "tamam"}


def _npu_yaz(model: str):
    with open(NPU_JSON + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"model": model}, f)
    os.replace(NPU_JSON + ".tmp", NPU_JSON)
    global _npu_cache
    _npu_cache = None


@router.post("/vllm/start")
async def vllm_start():
    _hata_temizle()
    async with _basla_kilidi:
        if await _acilis_vazgec():
            return {"durum": "tamam"}
        info = await _vllm_info()
        if not info:
            raise HTTPException(status_code=409, detail=L("vLLM not found.", "vLLM bulunamadı."))
        if not info["model"]:
            raise HTTPException(status_code=409, detail=L("No model downloaded.", "Model indirilmemiş."))
        if info["birim"] == "deactivating":
            raise HTTPException(status_code=409, detail=L("Safetensors model is stopping, try again in a moment.",
                                                          "Safetensors modeli duruyor, birazdan tekrar dene."))
        if info["durum"] not in ("kapali", "hata"):
            return {"durum": "tamam"}
        gerekli = info["footprint_gb"]
        if gerekli is None:
            raise HTTPException(status_code=409, detail=L("Model is not in the list", "Model listede yok"))
        memory.kontrol(gerekli, _bos_gb() - await _bekleyen_gb())
        await _vllm_calistir(info["model"], gerekli, info["durum"] == "hata")
        return {"durum": "tamam"}


@router.post("/vllm/stop")
async def vllm_stop():
    _durdurulan.add("vllm")
    await _vllm_stop()
    return {"durum": "tamam"}


@router.post("/vllm/model")
async def vllm_set_model(govde: dict = Body(...)):
    info = await _vllm_info()
    if info and info["durum"] not in ("kapali", "hata"):
        raise HTTPException(status_code=409, detail=L("Stop the Safetensors model before changing it.",
                                                      "Değiştirmeden önce Safetensors modelini durdur."))
    if not info or govde.get("model") not in [m["ad"] for m in info["modeller"]]:
        raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
    try:
        _vllm_yaz(govde["model"])
    except OSError:
        raise HTTPException(status_code=502, detail=L("Model selection could not be saved.", "Model seçimi kaydedilemedi."))
    return {"durum": "tamam"}


@router.post("/{id_}/start")
async def start(id_: str):
    _known(ITEMS, id_)
    _hata_temizle()
    if id_ == GUFO_ID:
        _gufo_hazirlik["hata"] = None
    async with _basla_kilidi:
        if await _acilis_vazgec():
            return {"durum": "tamam"}
        return await _baslat(id_)


async def _baslat(id_: str):
    if ITEMS[id_][2] in ("model", "stt"):
        if (await _item_status(id_, await _swap_running()))["durum"] not in ("kapali", "hata"):
            if id_ in SWAP_PARTNER and id_ in await _swap_running():
                _durduruluyor.discard(id_)
                manual.add(id_, SWAP_PARTNER[id_])  # istekle açılmıştı, artık kullanıcı istiyor
                await _kilit()
            return {"durum": "tamam"}
        await _bellek_kontrol([id_], SWAP_PARTNER.get(id_, []))
    if id_ in SWAP_PARTNER:  # yeni seçim, düşmüş ve geri açılmayı bekleyen modellerin yerini alır
        await yeni_secim(id_)
    await _start(id_)
    return {"durum": "tamam"}


@router.post("/{id_}/stop")
async def stop(id_: str):
    _known(ITEMS, id_)
    _durdurulan.add(id_)
    if ITEMS[id_][2] == "model":
        manual.remove(id_)
        _durduruluyor.add(id_)
        running = await _swap_running()
        rid = (await _item_status(id_, running)).get("runner_id")
        if rid:  # Runner Control'de de açık
            if id_ in running or id_ in _loading:
                await _stop(id_)
            await _unload(rid)
            return {"durum": "tamam"}
    await _stop(id_)
    return {"durum": "tamam"}


def _ac_kapa(govde: dict) -> bool:
    on = govde.get("on")
    if not isinstance(on, bool):
        raise HTTPException(status_code=400, detail=L("\"on\" must be true or false.", "\"on\" true ya da false olmalı."))
    return on


@router.post("/preset/{ad}/startup")
async def preset_startup(ad: str, govde: dict = Body(...)):
    """Açılışta bu kombin çalışsın mı? Tek seçim; hiçbir modeli açmaz ya da kapatmaz."""
    _known(PRESETS, ad)
    on = _ac_kapa(govde)
    if ad in TUMUNU_KAPAT:
        raise HTTPException(status_code=400, detail=L("This mode cannot run at startup.", "Bu düzen açılışta çalıştırılamaz."))
    if on or user_settings.load(PRESETS)["startup_preset"] == ad:
        user_settings.update({"startup_preset": ad if on else None}, PRESETS)
    _hata_temizle()
    return {"durum": "tamam", "acilis": on}


@router.post("/{id_}/startup")
async def card_startup(id_: str, govde: dict = Body(...)):
    """Açılışta bu kart çalışsın mı? Birlikte açık kalamayanların işareti kalkar; model açmaz."""
    if id_ not in ("npu", "vllm"):
        _known(ITEMS, id_)
    on = _ac_kapa(govde)
    cikan = {id_, *(SWAP_PARTNER.get(id_, []) if on else [])}
    ids = [i for i in user_settings.load(PRESETS)["startup_cards"] if i not in cikan] + [id_] * on
    user_settings.update({"startup_cards": ids}, PRESETS)
    _hata_temizle()
    return {"durum": "tamam", "acilis": on}


@router.post("/{id_}/auto-restart")
async def auto_restart(id_: str, govde: dict = Body(...)):
    """Kart düşerse kendiliğinden geri kalksın mı? Kapalı bir modeli açmaz."""
    if id_ not in SWAP_PARTNER:
        raise HTTPException(status_code=404, detail=L("Unknown item", "Bilinmeyen öğe"))
    on = _ac_kapa(govde)
    if on and not _suresiz(id_):
        raise HTTPException(status_code=400, detail=L("This model closes itself when idle, so it cannot be brought back.",
                                                      "Bu model boşta kalınca kendiliğinden kapanır, geri kaldırılamaz."))
    if on and id_ not in await _swap_running() and id_ not in _loading:
        manual.remove(id_)  # önceden düşmüş: ayar açıldı diye yüklenmesin
    ids = [i for i in user_settings.load(PRESETS)["auto_restart"] if i != id_] + [id_] * on
    user_settings.update({"auto_restart": ids}, PRESETS)
    return {"durum": "tamam", "otomatik": on}


async def _gufo_sec(arg: list):
    async with _basla_kilidi:
        await _gufo_yaz(arg)


async def _gufo_yaz(arg: list):
    """Seçimi yazar. Kart açıksa yalnızca o kapanıp yeni modelle açılır; yeni model sığmıyorsa hiçbir şey değişmez."""
    running = await _swap_running()
    acik = GUFO_ID in _loading or GUFO_ID in running
    if acik:
        kendi = (await _item_status(GUFO_ID, running))["bellek_gb"] or 0
        memory.kontrol(_gufo_gb(arg), _bos_gb() + kendi - await _bekleyen_gb({GUFO_ID}))
    try:
        gufo_models.secim_yaz(GUFO["state_file"], arg)
    except OSError:
        raise HTTPException(status_code=502, detail=L("Model selection could not be saved.", "Model seçimi kaydedilemedi."))
    if acik:
        await _stop(GUFO_ID)
        await _start(GUFO_ID)


async def _gufo_hazirla(m: dict):
    """Loom paketini arka planda kurar, bitince seçer."""
    try:
        await gufo_models.hazirla(m["dosya"], GUFO)
        await _gufo_sec(m["arg"])
    except Exception as e:
        _gufo_hazirlik["hata"] = f"{m['ad']}: {e.detail if isinstance(e, HTTPException) else type(e).__name__}"
    finally:
        _gufo_hazirlik["ad"] = None


def _stt_yaz(dosya: str):
    with open(STT_ENV + ".tmp", "w", encoding="utf-8") as f:
        f.write(f"STT_MODEL={_stt_modeller()[dosya]}\n")
    os.replace(STT_ENV + ".tmp", STT_ENV)


@router.post("/{id_}/model")
async def set_model(id_: str, govde: dict = Body(...)):
    if id_ not in ITEMS or ITEMS[id_][2] not in ("model", "stt"):
        raise HTTPException(status_code=404, detail=L("Unknown model slot", "Bilinmeyen model yuvası"))
    if id_ in SABIT:
        raise HTTPException(status_code=400, detail=L("This card's model cannot be changed.", "Bu kartın modeli değiştirilemez."))
    dosya = govde.get("dosya")
    if not isinstance(dosya, str):
        raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
    if id_ == GUFO_ID:
        m = next((m for m in gufo_models.MODELLER if m["dosya"] == dosya), None)
        if not m:
            raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
        if _gufo_hazirlik["ad"]:
            raise HTTPException(status_code=409, detail=L(f"{_gufo_hazirlik['ad']} is being prepared. Wait for it to finish.",
                                                          f"{_gufo_hazirlik['ad']} hazırlanıyor. Bitmesini bekle."))
        _gufo_hazirlik["hata"] = None
        if m["loom"] and not gufo_models.kurulu(dosya):
            _gufo_hazirlik["ad"] = m["ad"]
            t = asyncio.create_task(_gufo_hazirla(m))
            _tasks.add(t)
            t.add_done_callback(_tasks.discard)
        else:
            await _gufo_sec(m["arg"])
        return {"durum": "tamam"}
    if id_ == "stt":
        if dosya not in _stt_modeller():
            raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
        await _stop(id_)
        _stt_yaz(dosya)
        return {"durum": "tamam"}
    if dosya not in _listable():
        raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
    if not os.path.isfile(os.path.join(settings.MODELS_DIR, dosya)):
        raise HTTPException(status_code=400, detail=L("Model file not found", "Model dosyası bulunamadı"))
    await _stop(id_)
    try:
        _set_slot_model(id_, dosya)
    except OSError:
        raise HTTPException(status_code=400, detail=L("Model file could not be read", "Model dosyası okunamadı"))
    return {"durum": "tamam"}
