"""Çiftlik: makinedeki yapay zekâ servislerini tek tıkla başlatıp durdurur."""
import asyncio
import os
import glob
import json
import math
import re
import shutil
import signal
import time
from typing import Optional

import httpx
import psutil
from fastapi import APIRouter, Body, HTTPException

from app.config import settings
from app.i18n import L
from app.services.gguf_metadata import is_listable_model
from app.services.hardware_monitor import hardware_monitor
from app.services.process_manager import process_manager

router = APIRouter(prefix="/api/farm", tags=["farm"])

SWAP = "http://127.0.0.1:8080"
FARM_CONFIG = os.path.expanduser("~") + "/Documents/Model_Farm/config.yaml"
STT_PORT = 18089
STT_ENV = os.path.expanduser("~") + "/Documents/Model_Farm/stt.env"
STT_DEFAULT = os.path.expanduser("~") + "/Documents/Diji_V3/models/whisper-gpu/buzzasr-tr-large-v3.ggml.bin"
STT_DIRS = [os.path.expanduser("~") + "/Documents/Diji_V3/models/whisper-gpu", os.path.expanduser("~") + "/.lmstudio/models/Set-1"]
SYSTEMCTL = ["systemctl", "--user"]
NPU_UNIT = "model-farm-npu.service"
NPU_JSON = os.path.dirname(FARM_CONFIG) + "/npu.json"
NPU_DEVICE = "/dev/accel/accel0"
NPU_FLM = "/var/cache/lemonade/bin/flm/npu/flm"
NPU_PORT = 52625
_npu_cache = None  # (zaman, {etiket: footprint}) ya da (zaman, None): flm list başarısız
_npu_lock = asyncio.Lock()

# id -> ((ad_en, ad_tr), (açıklama_en, açıklama_tr), tür, ayrıntı). tür: model | unit  | stt
ITEMS = {
    "qwen4": (("Main model", "Ana model"), ("Main AI for chat, code and image reading.", "Sohbet, kod ve görsel okuma için ana yapay zekâ."), "model", ""),
    "flash-next": (("Deep model", "Derin model"), ("Smarter but slower; for hard tasks.", "Daha akıllı ama yavaş; zor işler için."), "model", ""),
    "ocr": (("Document reading (OCR)", "Belge okuma"), ("Converts documents and tables to text.", "Belge ve tabloları metne çevirir."), "model", ""),
    "stt": (("Speech recognition", "Ses tanıma"), ("Turns speech into text.", "Konuşmayı yazıya çevirir."), "stt", "whisper-server"),
    "tts": (("Natural voice", "Doğal ses"), ("Reads text aloud in a natural voice.", "Yazıyı doğal sesle okur."), "unit", "ema-tts.service"),
    "tts-hizli": (("Fast voice (Supertonic)", "Hızlı ses (Supertonic)"), ("Reads text aloud very fast.", "Yazıyı çok hızlı okur."), "unit", "farm-tts.service"),
    "comfyui": (("Image and video", "Görsel ve video"), ("Generates images, video and music.", "Resim, video ve müzik üretir."), "unit", "comfyui.service"),
}
_loading: set = set()  # arka planda yüklenmekte olan modeller
_tasks: set = set()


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
    return sorted(({"dosya": f, "ad": _ad(f)} for f in _listable()), key=lambda m: m["ad"].lower())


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
    text = open(FARM_CONFIG, encoding="utf-8").read()
    macro = re.search(r'^\s*"m":\s*(\S+)', text, re.M)
    lines = text.split("\n")
    a, b = _slot_span(lines, id_)
    out = []
    for l in lines[a:b]:
        if m := re.match(r"^\s*(?:-m|--mmproj)\s+(\S+)\s*$", l):
            out.append(os.path.realpath(m.group(1).replace("${m}", macro.group(1) if macro else "")))
    return out


def _gerekli_gb(id_: str) -> float:
    """Model + mmproj dosya boyutu (çok parçalıysa tüm parçalar) x 1.2."""
    try:
        dosyalar = [_stt_yol()] if id_ == "stt" else _slot_files(id_)
    except (OSError, TypeError):
        raise HTTPException(status_code=400, detail=L("Farm config file could not be read.", "Çiftlik ayar dosyası okunamadı."))
    toplam = 0
    for f in dosyalar:
        parts = re.match(r"^(.*)-\d{5}-of-(\d{5})(\.gguf)$", f)
        try:
            xs = glob.glob(glob.escape(parts.group(1)) + "-?????-of-" + parts.group(2) + parts.group(3)) if parts else [f]
            if parts and len(xs) != int(parts.group(2)):
                raise OSError
            toplam += sum(os.path.getsize(x) for x in xs)
        except OSError:
            raise HTTPException(status_code=400, detail=(
                L(f"Model file not found: {os.path.basename(f)}. Pick another model on the card.",
                  f"Model dosyası bulunamadı: {os.path.basename(f)}. Karttan başka bir model seç.")))
    return toplam * 1.2 / 1024**3


def _bos_gb() -> float:
    with open("/proc/meminfo") as f:
        return int(re.search(r"MemAvailable:\s+(\d+)", f.read()).group(1)) / 1024**2


SWAP_PARTNER = {"qwen4": "flash-next", "flash-next": "qwen4"}
BELLEK_PAYI_GB = 8


async def _bellek_kontrol(basla: list, serbest: list):
    """Başlatılacak kapalı modeller sığmıyorsa 409. `serbest`: kapanacak yuvalar (belleği boşa sayılır)."""
    running = await _swap_running()
    st = {i: await _item_status(i, running) for i in set(basla) | set(serbest)}
    gerekli = sum(_gerekli_gb(i) for i in basla if st[i]["durum"] == "kapali")
    bos = _bos_gb() + sum(st[i]["bellek_gb"] or 0 for i in serbest if i not in basla and st[i]["durum"] != "kapali")
    if gerekli > bos - BELLEK_PAYI_GB:
        raise HTTPException(status_code=409, detail=(
            L(f"Not enough memory: need ~{gerekli:.1f} GB, free {bos:.1f} GB. Stop another model first.",
              f"Yeterli bellek yok: gereken ~{gerekli:.1f} GB, boş {bos:.1f} GB. Önce başka bir modeli durdur.")))


def _listable() -> list:
    try:
        return sorted(f for f in os.listdir(settings.MODELS_DIR) if is_listable_model(f) and os.path.exists(os.path.join(settings.MODELS_DIR, f)))
    except OSError:
        return []


def _set_slot_model(id_: str, dosya: str):
    """Yuvanın `-m` ve `--mmproj` satırlarını metin olarak günceller (yorum/biçim korunur)."""
    real = os.path.realpath(os.path.join(settings.MODELS_DIR, dosya))
    mm = sorted(f for f in os.listdir(os.path.dirname(real)) if f.endswith(".gguf") and "mmproj" in f.lower())
    mm = next((f for f in mm if f == os.path.splitext(os.path.basename(real))[0] + "-mmproj.gguf"), None) or next((f for f in mm if re.search(r"(^|[^a-z])f16", f.lower())), mm[0] if mm else None)
    text = open(FARM_CONFIG, encoding="utf-8").read()
    lines = text.split("\n")
    a, b = _slot_span(lines, id_)
    body, indent = [], ""
    for l in lines[a:b]:
        if m := re.match(r"^(\s*)-m\s+\S+\s*$", l):
            indent = m.group(1)
            body.append(f"{indent}-m {real}")
            if mm:
                body.append(f"{indent}--mmproj {os.path.join(os.path.dirname(real), mm)}")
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


async def _swap_running() -> dict:
    try:
        r = await _swap("GET", "/running")
        return {m["model"]: m.get("state", "") for m in r.json().get("running", [])}
    except Exception:
        return {}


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


def _rss_gb(pids: list) -> Optional[float]:
    """Süreçlerin (ve çocuklarının) RSS + ekran kartı belleği, GB."""
    total, found, seen = 0, False, set()
    for pid in pids:
        try:
            p = psutil.Process(pid)
            for x in [p] + p.children(recursive=True):
                total += x.memory_info().rss + _gpu_kib(x.pid, seen) * 1024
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


def _runner_by_file() -> dict:
    """Runner Control'de çalışan süreçler: model dosya adı -> süreç."""
    return {os.path.basename(p.model_path): p for p in process_manager.get_all_processes()
            if _runner_durum(p) != "kapali" and p.pid and psutil.pid_exists(p.pid)}


def _runner_durum(p) -> str:
    return {"running": "acik", "loading": "yukleniyor"}.get(getattr(p.status, "value", p.status), "kapali")


async def _item_status(id_: str, running: dict) -> dict:
    ad, aciklama, tur, ayr = ITEMS[id_]
    ad, aciklama = L(*ad), L(*aciklama)
    durum, pids, extra = "kapali", [], {}
    runner = _runner_by_file()
    model = _slot_model(id_) if tur == "model" else None
    try:
        if tur == "model":
            state = running.get(id_)
            if state == "ready":
                durum = "acik"
            elif state == "starting" or (not state and id_ in _loading):
                durum = "yukleniyor"
            rp = runner.get(model)
            pids = [p for p in _pids_by_cmd("llama-server", model) if not rp or p != rp.pid] if state and model else []
            if rp:
                if durum == "kapali":
                    durum = _runner_durum(rp)
                pids.append(rp.pid)
                extra = {"runner_id": rp.model_name, "runner_port": rp.port}
        elif tur == "stt":
            pid = _listener_pid(STT_PORT)
            durum, pids = ("acik", [pid]) if pid else ("kapali", [])
        else:
            active, main = await _unit(ayr)
            durum = {"active": "acik", "activating": "yukleniyor"}.get(active, "kapali")
            pids = [main] if main else []
    except Exception:
        durum, pids = "kapali", []
    return {
        "id": id_, "ad": ad, "aciklama": aciklama, "tur": tur, "durum": durum,
        "bellek_gb": _rss_gb(pids) if durum != "kapali" else None,
        **({"model": model, "runner_acik": model in runner} if tur == "model" else {}),
        **({"model": os.path.basename(_stt_yol())} if tur == "stt" else {}),
        **extra,
    }


@router.get("/status")
async def status():
    running = await _swap_running()
    items, npu = await asyncio.gather(asyncio.gather(*(_item_status(i, running) for i in ITEMS)), _npu_info())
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
        acik = [(o["ad"], o["bellek_gb"]) for o in items if o["durum"] != "kapali" and o["bellek_gb"]]
        acik += [(npu["ad"], npu["bellek_gb"])] if npu["bellek_gb"] else []
        acik += [(r["ad"], r["bellek_gb"]) for r in runner if r["bellek_gb"]]
        sistem = max(0, bellek["toplam_gb"] - bellek["bos_gb"] - sum(g for _, g in acik))
        bellek["dilimler"] = [{"ad": a, "gb": round(g, 1)} for a, g in
                              [(L("System and apps", "Sistem ve uygulamalar"), sistem)] + acik + [(L("Free", "Boş"), bellek["bos_gb"])]]
    return {"ogeler": items, "npu": npu, "runner": runner, "bellek": bellek, "modeller": _modeller(),
            "stt_modeller": [{"dosya": f, "ad": os.path.splitext(f)[0]} for f in sorted(_stt_modeller(), key=str.lower)]}


async def _warm(id_: str):
    """Modeli açmak için ona küçük bir istek atar (llama-swap isteğe göre yükler)."""
    try:
        await _swap("POST", "/v1/chat/completions", timeout=1800, json={
            "model": id_, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1})
    except Exception:
        pass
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
        _loading.add(id_)
        t = asyncio.create_task(_warm(id_))
        _tasks.add(t)
        t.add_done_callback(_tasks.discard)
    elif tur == "stt":
        await _systemctl("start", "farm-stt.service", id_)
    else:
        await _systemctl("start", ayr, id_)


async def _stop(id_: str):
    tur, ayr = ITEMS[id_][2], ITEMS[id_][3]
    if tur == "model":
        _loading.discard(id_)
        try:
            await _swap("POST", f"/api/models/unload/{id_}", timeout=60)
        except httpx.HTTPError:
            pass  # çiftlik zaten kapalı
    elif tur == "stt":
        await _exec(*SYSTEMCTL, "stop", "farm-stt.service")
        pid = _listener_pid(STT_PORT)
        try:
            if pid and psutil.Process(pid).name() == "whisper-server":
                os.kill(pid, signal.SIGTERM)
        except (psutil.Error, ProcessLookupError):
            pass
    else:
        await _systemctl("stop", ayr, id_)


PRESETS = {
    "gunluk": [("stop", "comfyui"), ("start", "qwen4")],
    "derin": [("stop", "comfyui"), ("start", "flash-next")],
    "medya": [("stop", "qwen4"), ("stop", "flash-next"), ("start", "comfyui")],
    "kapat": [("stop", "qwen4"), ("stop", "flash-next"), ("stop", "ocr"),
              ("stop", "comfyui"), ("stop", "tts-hizli")],
}


def _known(table, key):
    if key not in table:
        raise HTTPException(status_code=404, detail=L("Unknown item", "Bilinmeyen öğe"))


async def _unload(model_name: str):
    """Runner sürecini durdurur; durmadıysa ve hâlâ listedeyse hata verir."""
    if not await process_manager.unload_model(model_name) and any(
            p.model_name == model_name for p in process_manager.get_all_processes()):
        raise HTTPException(status_code=502, detail=L(f"Could not stop: {_ad(model_name)}", f"Durdurulamadı: {_ad(model_name)}"))


@router.post("/preset/{ad}")
async def preset(ad: str):
    _known(PRESETS, ad)
    basla = [i for e, i in PRESETS[ad] if e == "start" and ITEMS[i][2] == "model"]
    if basla:
        serbest = [i for e, i in PRESETS[ad] if e == "stop" and ITEMS[i][2] == "model"]
        await _bellek_kontrol(basla, serbest + [SWAP_PARTNER[i] for i in basla if i in SWAP_PARTNER])
    hata = []
    for eylem, id_ in PRESETS[ad]:
        try:
            await (_start if eylem == "start" else _stop)(id_)
        except Exception:
            if ad != "kapat":
                raise
            hata.append(L(*ITEMS[id_][0]))
    if ad == "kapat":
        try:
            await _npu_stop()
        except Exception:
            hata.append(L("NPU model", "NPU modeli"))
        for p in list(process_manager.get_all_processes()):
            try:
                await _unload(p.model_name)
            except Exception:
                hata.append(_ad(p.model_name))
    if hata:
        raise HTTPException(status_code=502, detail=L("Could not stop: ", "Durdurulamadı: ") + ", ".join(hata))
    return {"durum": "tamam", "duzen": ad}


@router.post("/runner/{model_name}/stop")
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
    return {
        "id": "npu", "ad": L("NPU model", "NPU modeli"),
        "aciklama": L("Small model on the NPU; low power, leaves the GPU free",
                      "NPU'da küçük model; az güç harcar, ekran kartını boş bırakır"),
        "durum": durum, "birim": active, "uygun": neden is None, "neden": neden, "model": model,
        "modeller": list(modeller), "footprint_gb": modeller.get(model),
        "adres": f"http://127.0.0.1:{NPU_PORT}/v1",
        "bellek_gb": modeller.get(model) if durum in ("acik", "yukleniyor") else None,
    }


async def _npu_stop():
    if (await _unit(NPU_UNIT))[0] in ("", "inactive"):
        return
    rc, _ = await _exec(*SYSTEMCTL, "stop", NPU_UNIT)
    if rc != 0:
        raise HTTPException(status_code=502, detail=L("Service could not be stopped: NPU model", "Servis durdurulamadı: NPU modeli"))


@router.post("/npu/start")
async def npu_start():
    async with _npu_lock:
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
        if gerekli > bos - BELLEK_PAYI_GB:
            raise HTTPException(status_code=409, detail=(
                L(f"Not enough memory: need ~{gerekli:.1f} GB, free {bos:.1f} GB. Stop another model first.",
                  f"Yeterli bellek yok: gereken ~{gerekli:.1f} GB, boş {bos:.1f} GB. Önce başka bir modeli durdur.")))
        if info["durum"] == "hata":
            await _exec(*SYSTEMCTL, "reset-failed", NPU_UNIT)
        rc, _ = await _exec("systemd-run", *SYSTEMCTL[1:], "--unit", NPU_UNIT.removesuffix(".service"), "--collect",
                            "-p", f"MemoryMax={math.ceil(gerekli) + 4}G", _flm(), "serve", info["model"],
                            "--host", "127.0.0.1", "--port", str(NPU_PORT))
        if rc != 0:
            raise HTTPException(status_code=502, detail=L("Service could not be started: NPU model", "Servis başlatılamadı: NPU modeli"))
        return {"durum": "tamam"}


@router.post("/npu/stop")
async def npu_stop():
    await _npu_stop()
    return {"durum": "tamam"}


@router.post("/npu/model")
async def npu_set_model(govde: dict = Body(...)):
    info = await _npu_info()
    if info["durum"] not in ("kapali", "hata"):
        raise HTTPException(status_code=409, detail=L("Stop the NPU model before changing it.", "Değiştirmeden önce NPU modelini durdur."))
    if govde.get("model") not in info["modeller"]:
        raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
    with open(NPU_JSON + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"model": govde["model"]}, f)
    os.replace(NPU_JSON + ".tmp", NPU_JSON)
    global _npu_cache
    _npu_cache = None
    return {"durum": "tamam"}


@router.post("/{id_}/start")
async def start(id_: str):
    _known(ITEMS, id_)
    if ITEMS[id_][2] in ("model", "stt"):
        if (await _item_status(id_, await _swap_running()))["durum"] != "kapali":
            return {"durum": "tamam"}
        await _bellek_kontrol([id_], [SWAP_PARTNER[id_]] if id_ in SWAP_PARTNER else [])
    await _start(id_)
    return {"durum": "tamam"}


@router.post("/{id_}/stop")
async def stop(id_: str):
    _known(ITEMS, id_)
    if ITEMS[id_][2] == "model":
        running = await _swap_running()
        rid = (await _item_status(id_, running)).get("runner_id")
        if rid:  # Runner Control'de de açık
            if id_ in running or id_ in _loading:
                await _stop(id_)
            await _unload(rid)
            return {"durum": "tamam"}
    await _stop(id_)
    return {"durum": "tamam"}


@router.post("/{id_}/model")
async def set_model(id_: str, govde: dict = Body(...)):
    if id_ not in ITEMS or ITEMS[id_][2] not in ("model", "stt"):
        raise HTTPException(status_code=404, detail=L("Unknown model slot", "Bilinmeyen model yuvası"))
    dosya = govde.get("dosya")
    if not isinstance(dosya, str):
        raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
    if id_ == "stt":
        if dosya not in _stt_modeller():
            raise HTTPException(status_code=400, detail=L("Model is not in the list", "Model listede yok"))
        await _stop(id_)
        with open(STT_ENV + ".tmp", "w", encoding="utf-8") as f:
            f.write(f"STT_MODEL={_stt_modeller()[dosya]}\n")
        os.replace(STT_ENV + ".tmp", STT_ENV)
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
