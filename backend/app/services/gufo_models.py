"""Gufo motorunun açabildiği, diskte hazır duran modeller.

Katalog (Gufo'nun yerleşik modelleri + Loom paketleri) günde bir yenilenir; disk 30 saniyede bir taranır.
İkisi de arka planda çalışır, istekler yalnızca bellekteki MODELLER listesini okur."""
import asyncio
import hashlib
import itertools
import json
import os
import re
import stat
import threading
import time

import httpx
import psutil
from fastapi import HTTPException

from app.config import settings
from app.i18n import L
from app.services import memory, model_links, user_settings

TARAMA = 30  # saniye
KATALOG_OMRU = 24 * 3600
KATALOG_DENEME = 3600  # yenilenemeyen katalog bu aralıkla yeniden denenir
HF = "https://huggingface.co"
LOOM_METIN = (None, "text-generation", "image-text-to-text")  # görsel/video üreten paketler Gufo'da çalışmaz
AKIS_SAGLAYICI = "deepseek41"  # bu motorun modelleri bellekten büyüktür, uzmanları diskten akar
AKIS_EK_GB = 18  # önbellek dışındaki kullanım: tahminciyle birlikte ölçülen 18,3 GiB + pay (yoğun ağırlıklar, oturum, tampon)
DSPARK_EK_GB = 5  # DSpark tahmincisinin ölçülen ek kullanımı
_AGIRLIK = (".gguf", ".safetensors")
_PARCA = re.compile(r"^(.*)-(\d{5})-of-(\d{5})\.gguf$")

MODELLER: list = []  # {"dosya": kimlik, "ad", "arg": [gufo argümanları], "dosyalar": [ağırlık yolları], "loom": bool}
_onbellek: dict = {}  # eklenen klasör -> (sonraki tarama zamanı, {yol: boyut})


# --- Katalog ---

def _katalog_dosyasi() -> str:
    return os.path.join(os.path.dirname(user_settings.FILE), "gufo_catalog.json")


def _kilit_denetle(kilit: list) -> list:
    """[ad, boyut, sha256] listesi; biçim bozuksa ValueError/TypeError."""
    if not all(isinstance(ad, str) and type(boyut) is int and re.fullmatch(r"[0-9a-f]{64}", sha) for ad, boyut, sha in kilit):
        raise ValueError("lock")
    return kilit


def katalog_oku() -> dict:
    try:
        with open(_katalog_dosyasi(), encoding="utf-8") as f:
            d = json.load(f)
        if not all(type(m["bayt"]) is int and type(m["taslak"]) in (int, type(None))
                   and type(m.get("dspark")) in (int, type(None)) for m in d["yerlesik"]):
            raise ValueError
        guncel = 0 <= d["zaman"] <= time.time() and all("akis" in m and "dspark" in m for m in d["yerlesik"])
        return {"zaman": d["zaman"] if guncel else 0, "yerlesik": d["yerlesik"],
                "loom": {p: _kilit_denetle(k) for p, k in d["loom"].items()}}
    except Exception:  # yok ya da bozuk
        return {"zaman": 0, "yerlesik": [], "loom": {}}


def _yaz(yol: str, metin: str):
    with open(yol + ".tmp", "w", encoding="utf-8") as f:
        f.write(metin)
    os.replace(yol + ".tmp", yol)


async def _gufo(ikili: str, *args: str, timeout: int) -> tuple:
    """(çıkış kodu, stdout, stderr)"""
    p = await asyncio.create_subprocess_exec(ikili, *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(p.communicate(), timeout)
    finally:
        if p.returncode is None:
            p.kill()
    return p.returncode, out.decode(errors="replace"), err.decode(errors="replace")


async def _yerlesik(ikili: str) -> list:
    rc, out, err = await _gufo(ikili, "model", "list", "--json", timeout=30)
    if rc != 0:
        raise RuntimeError(err.strip()[-200:])
    sonuc = []
    for m in json.loads(out)["models"]:
        bayt = {c["option"]: c["bytes"] for c in m.get("components", [])}
        # Taslak ya da görsel dosyası tanımlayanlar sohbet modelidir (ses, görsel üretme ve gömme modellerinde yok)
        if m["extensionStatus"] == "built-in" and "--model" in bayt and bayt.keys() & {
                "--dflash-model", "--mtp-model", "--dspark-model", "--mmproj"}:
            sonuc.append({"bayt": bayt["--model"], "taslak": bayt.get("--dflash-model"),
                          "dspark": bayt.get("--dspark-model"),
                          "akis": m.get("provider") == AKIS_SAGLAYICI})
    return sonuc


async def _kilit(c: httpx.AsyncClient, paket: str):
    """Paketin ağırlık dosyaları: [ad, boyut, sha256]. Kilit dosyası yoksa None."""
    r = await c.get(f"/{paket}/resolve/main/model.json.lock")
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return _kilit_denetle([[f["origin"].split("/")[-1], f["size"], f["sha256"]]
                           for f in r.json()["files"] if f["origin"].endswith(_AGIRLIK)])


def _istemci() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=HF, timeout=30, follow_redirects=True)


async def katalog_yenile(cfg: dict):
    """Alınamayan bölümün eski hali kalır; hepsi alınmadıysa `zaman` değişmez (yakında yeniden denenir)."""
    eski, tam = katalog_oku(), True
    yeni = {**eski}
    try:
        yeni["yerlesik"] = await _yerlesik(cfg["bin"])
    except Exception as e:
        tam = False
        print(f"Gufo model list failed: {e}")
    try:
        async with _istemci() as c:
            r = await c.get("/api/models", params={"author": "loom-fun", "limit": 500})
            r.raise_for_status()
            paketler = [m["id"] for m in r.json()
                        if cfg["loom_tag"] in m["tags"] and m.get("pipeline_tag") in LOOM_METIN]
            sira = asyncio.Semaphore(8)

            async def al(p):
                async with sira:
                    return await _kilit(c, p)

            sonuc = await asyncio.gather(*map(al, paketler), return_exceptions=True)
        loom = {}
        for p, s in zip(paketler, sonuc):
            if isinstance(s, BaseException):
                tam, s = False, eski["loom"].get(p)
            if s:
                loom[p] = s
        yeni["loom"] = loom
    except Exception as e:
        tam = False
        print(f"Loom package list failed: {type(e).__name__}")
    if tam:
        yeni["zaman"] = time.time()
    os.makedirs(os.path.dirname(_katalog_dosyasi()), exist_ok=True)
    _yaz(_katalog_dosyasi(), json.dumps(yeni))


# --- Disk ---

def depo() -> str:
    """Gufo'nun kendi model klasörü."""
    return os.environ.get("GUFO_MODELS_DIR") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "gufo", "models")


def _boyut(yol: str):
    """Tam inmiş ağırlık dosyasının boyutu; yarım (seyrek, sonu boş, hâlâ yazılan) ya da başlığı bozuk dosyada None."""
    try:
        st = os.stat(yol)
        if not stat.S_ISREG(st.st_mode):  # FIFO vb. açılırsa tarama takılır
            return None
        if st.st_blocks * 512 < st.st_size * 0.99 or 0 <= time.time() - st.st_mtime < TARAMA:
            return None
        with open(yol, "rb") as f:
            bas = f.read(9)
            f.seek(max(0, st.st_size - 4096))
            son = f.read()
        if yol.endswith(".gguf"):
            tamam = bas[:4] == b"GGUF"
        else:  # safetensors: 8 bayt başlık uzunluğu, ardından JSON
            tamam = 0 < int.from_bytes(bas[:8], "little") < st.st_size and bas[8:] == b"{"
        return st.st_size if tamam and any(son) else None
    except OSError:
        return None


def _parcalar(yol: str) -> list:
    d, ad = os.path.split(yol)
    m = _PARCA.match(ad)
    return [os.path.join(d, f"{m[1]}-{i:05d}-of-{m[3]}.gguf") for i in range(1, int(m[3]) + 1)] if m else [yol]


def _gez(kok: str, gorulen: set, eklenen: bool = False) -> dict:
    """Klasördeki tam inmiş ağırlıklar: {yol: boyut}. Eklenen klasörde model_links'teki korumalar geçerli."""
    sonuc, panel, ust = {}, os.path.realpath(settings.MODELS_DIR), os.path.realpath(kok)
    for d, dirs, adlar in os.walk(os.path.abspath(os.path.expanduser(kok)), followlinks=True):
        real = os.path.realpath(d)
        if real in gorulen or (eklenen and real == panel):  # panelin klasörü ayrıca, en sonda gezilir
            dirs[:] = []
            continue
        gorulen.add(real)
        if eklenen:
            dirs[:] = [x for x in dirs if not x.startswith(".") and x not in model_links._ATLA
                       and not model_links._kacak(os.path.join(d, x), ust)]
        sonuc.update({os.path.join(d, a): b for a in sorted(adlar)
                      if a.endswith(_AGIRLIK) and os.path.join(d, a).isprintable() and (b := _boyut(os.path.join(d, a)))})
    return sonuc


def _eklenenler():
    """Farm'da eklenen klasörler. Taraması uzun süren seyrek gezilir; arada önbellekten, silinenler düşülerek."""
    klasorler = [k for k in model_links.folders() if os.path.isdir(k)]
    for k in set(_onbellek) - set(klasorler):  # listeden çıkan ya da diski sökülen: dönünce hemen taranır
        _onbellek.pop(k, None)
    for k in klasorler:
        sonraki, sonuc = _onbellek.get(k, (0, {}))
        bas = time.monotonic()
        if bas >= sonraki:
            sonuc = _gez(k, set(), True)
            son = time.monotonic()
            _onbellek[k] = (son + max(TARAMA, 20 * (son - bas)), sonuc)
        yield {yol: b for yol, b in sonuc.items() if os.path.isfile(yol)}


def tara(cfg: dict) -> tuple:
    """({(ad, boyut): yol}, {toplam bayt: [parça yolları]}). Aynı dosyanın kopyaları ve kısayolları teke iner:
    önce bulunan kalır. MODELS_DIR sonda: oradaki kısayolların yanında başka modellerin dosyaları durur."""
    dosyalar, modeller, gorulen = {}, {}, set()

    def yerlesik(*kokler):
        return (_gez(k, gorulen) for k in kokler if k)

    for boyut in itertools.chain(yerlesik(*settings.MODEL_SOURCE_DIRS.split(":"), *cfg["dirs"]),
                                 _eklenenler(), yerlesik(depo(), settings.MODELS_DIR)):
        for yol, b in boyut.items():
            dosyalar.setdefault((os.path.basename(yol), b), yol)
            parcalar = _parcalar(yol)
            if yol.endswith(".gguf") and yol == parcalar[0] and all(p in boyut for p in parcalar):
                modeller.setdefault(sum(boyut[p] for p in parcalar), parcalar)
    return dosyalar, modeller


def _eklentiler() -> set:
    """Gufo'da kurulu eklenti modüllerinin adları; dosya yoksa ya da bozuksa boş."""
    klasor = os.environ.get("GUFO_EXTENSIONS_DIR") or os.path.join(
        os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "gufo", "extensions")
    try:
        with open(os.path.join(klasor, "installed.json"), encoding="utf-8") as f:
            return {e["name"] for e in json.load(f)["extensions"]}
    except (OSError, ValueError, KeyError, TypeError):
        return set()


def olculen_gb(cfg: dict, arg: list):
    """Seçimin dosya boyutundan bulunamayan bellek gereksinimi (GB): akışlı model ya da tanımlardaki ölçüm. Yoksa None."""
    if gb := akis_gb(arg):
        return gb
    model = _deger(arg, "-m", "--model")
    if not model or not os.path.isabs(model):
        return None
    try:
        bayt = sum(os.stat(p).st_size for p in _parcalar(model))
    except OSError:
        return None
    return next((s["memory_gb"] for s in cfg.get("models", []) if s["bytes"] == bayt), None)


def listele(cfg: dict) -> list:
    """Diskte bütün dosyaları olan ve bu makinenin belleğine sığabilen modeller, model başına tek satır."""
    katalog, (dosyalar, modeller) = katalog_oku(), tara(cfg)
    sinir = psutil.virtual_memory().total / 1024**3 - user_settings.load()["memory_margin_gb"]
    liste, kullanilan = [], set()

    def ekle(dosya, ad, arg, yollar, ana, loom):
        if any(m["dosya"] == dosya for m in liste):
            return  # seçim dosya adıyla yapılır: aynı adlı ikinci model ayırt edilemez
        if kullanilan.isdisjoint(yollar) and (
                olculen_gb(cfg, arg) or sum(map(os.path.getsize, yollar)) * memory.BAGLAM_PAYI / 1024**3) <= sinir:
            kullanilan.update(ana)
            liste.append({"dosya": dosya, "ad": ad, "arg": arg, "dosyalar": yollar, "loom": loom})

    onbellek, gizli = cfg.get("stream_cache_gb"), model_links._hidden()
    for m in katalog["yerlesik"]:
        if m.get("akis") and not onbellek:
            continue
        if (yol := modeller.get(m["bayt"])) and os.path.basename(yol[0]) not in gizli:  # panelden silinen
            taslak = modeller.get(m["taslak"], [])
            dspark = modeller.get(m.get("dspark"), []) if m.get("akis") else []
            ad = os.path.basename(yol[0])
            ekle(ad, re.sub(r"(-\d{5}-of-\d{5})?\.gguf$", "", ad),
                 ["-m", yol[0], *(["--speculative", "dflash2", "--dflash-model", taslak[0]] if taslak else []),
                  *(["--stream-experts", "--expert-cache-bytes", str(onbellek * 1024**3),
                     "--speculative", *(["dspark", "--dspark-model", dspark[0]] if dspark else ["off"]),
                     "-j", "1", "--cache-ram-bytes", str(2 * 1024**3)] if m.get("akis") else [])],
                 yol + taslak + dspark, yol, False)
    eklentiler = _eklentiler()
    for s in cfg.get("models", []):
        if s.get("extension") not in eklentiler:
            continue
        if (yol := modeller.get(s["bytes"])) and os.path.basename(yol[0]) not in gizli:
            taslak = modeller.get(s.get("draft_bytes"), [])
            ad = os.path.basename(yol[0])
            ekle(ad, re.sub(r"(-\d{5}-of-\d{5})?\.gguf$", "", ad),
                 ["-m", yol[0], *s.get("args", []), *([*s.get("draft_args", []), taslak[0]] if taslak else [])],
                 yol + taslak, yol, False)
    for paket, kilit in sorted(katalog["loom"].items()):
        yollar = [dosyalar.get((ad, boyut)) for ad, boyut, _ in kilit]
        if all(yollar):
            ekle(paket, paket.split("/")[-1].removesuffix("-loom") + " (Loom)", ["--model", paket],
                 yollar, [max(yollar, key=os.path.getsize)], True)
    return sorted(liste, key=lambda m: m["ad"].lower())


async def _tarama_dongusu(cfg: dict):
    global MODELLER
    while True:
        try:
            MODELLER = await asyncio.to_thread(listele, cfg)
        except Exception as e:  # tarama hatası paneli durdurmasın
            print(f"Gufo model scan failed: {e}")
        await asyncio.sleep(TARAMA)


async def _katalog_dongusu(cfg: dict):
    while True:
        try:
            if time.time() - katalog_oku()["zaman"] > KATALOG_OMRU:
                await katalog_yenile(cfg)
        except Exception as e:
            print(f"Gufo catalog refresh failed: {e}")
        await asyncio.sleep(KATALOG_DENEME)


async def loop(cfg):
    if cfg and os.path.isfile(cfg["bin"]):  # Gufo kurulu değilse ağa çıkılmaz
        await asyncio.gather(_tarama_dongusu(cfg), _katalog_dongusu(cfg))


# --- Seçim (durum dosyası: satır başına bir gufo argümanı) ---

def secim_oku(durum: str) -> list:
    try:
        with open(durum, encoding="utf-8") as f:
            return f.read().splitlines()
    except (OSError, ValueError):  # yok ya da UTF-8 değil
        return []


def secim_yaz(durum: str, arg: list):
    _yaz(durum, "\n".join(arg) + "\n")


def _deger(arg: list, *adlar: str):
    return next((b for a, b in zip(arg, arg[1:]) if a in adlar), None)


def akis_gb(arg: list):
    """Uzmanları diskten akıtan seçimin bellek gereksinimi (GB); dosya boyutu burada ölçü değildir. Akıtmıyorsa None."""
    onbellek = _deger(arg, "--expert-cache-bytes")
    ek = AKIS_EK_GB + (DSPARK_EK_GB if "--dspark-model" in arg else 0)
    return int(onbellek) / 1024**3 + ek if onbellek else None


def secili_model(arg: list):
    """Seçimin listedeki kimliği: dosya adı ya da Loom paketi."""
    model = _deger(arg, "-m", "--model")
    return os.path.basename(model) if model and os.path.isabs(model) else model


def _kurulum(paket: str):
    """Paketin Gufo deposundaki kaydı (installed.json); kurulu değilse None."""
    try:
        with open(os.path.join(depo(), "installed.json"), encoding="utf-8") as f:
            return next((m for m in json.load(f)["models"] if m.get("source", "").lower() == paket.lower()), None)
    except (OSError, ValueError, KeyError):
        return None


def kurulu(paket: str) -> bool:
    return _kurulum(paket) is not None


def secim_dosyalari(arg: list) -> list:
    """Seçili modelin ağırlık dosyaları (çok parçalıda ilk parça) ve taslağı. Loom paketi kurulu değilse OSError."""
    model = _deger(arg, "-m", "--model")
    if os.path.isabs(model):
        taslak = _deger(arg, "--dflash-model", "--dspark-model", "--mtp-model", "--mtp-gguf")
        return [model] + ([taslak] if taslak else [])
    kayit = _kurulum(model)
    if not kayit:
        raise FileNotFoundError(model)
    yollar = [os.path.join(depo(), kayit["id"], f["path"]) for c in kayit["components"] for f in c["files"]
              if f["path"].endswith(_AGIRLIK)]
    return [y for y in yollar if _parcalar(y)[0] == y]


# --- Loom paketini kurma ---

def _bagla(dosyalar: list, dur: threading.Event):
    """Doğrulanan ağırlıkları Gufo deposuna sabit bağla koyar: kurulum onları ne indirir ne kopyalar."""
    bloblar = os.path.join(depo(), "blobs")
    os.makedirs(bloblar, exist_ok=True)
    eksik = []
    for sha, (yol, boyut) in {sha: (yol, boyut) for yol, boyut, sha in dosyalar}.items():
        if not os.path.exists(b := os.path.join(bloblar, sha)):
            eksik.append((yol, sha))
        elif os.path.getsize(b) != boyut:
            raise HTTPException(status_code=409, detail=L(
                f"Gufo's copy of {os.path.basename(yol)} has the wrong size. Remove this file and try again: {b}",
                f"{os.path.basename(yol)} dosyasının Gufo deposundaki kopyası yanlış boyutta. Şu dosyayı kaldırıp yeniden dene: {b}"))
    for yol, _ in eksik:  # uzun doğrulamadan önce
        if os.stat(yol).st_dev != os.stat(bloblar).st_dev:
            raise HTTPException(status_code=409, detail=L(
                f"{os.path.basename(yol)} is on a different disk than the Gufo model folder. Move it to the same disk.",
                f"{os.path.basename(yol)}, Gufo model klasöründen farklı bir diskte. Aynı diske taşı."))
    for yol, sha in eksik:
        ozet = hashlib.sha256()
        with open(yol, "rb") as f:
            while not dur.is_set() and (blok := f.read(1 << 24)):
                ozet.update(blok)
        if dur.is_set():
            return
        if ozet.hexdigest() != sha:
            raise HTTPException(status_code=409, detail=L(
                f"File is corrupted, download it again: {os.path.basename(yol)}",
                f"Dosya bozuk, yeniden indir: {os.path.basename(yol)}"))
        os.link(os.path.realpath(yol), os.path.join(bloblar, sha))


async def hazirla(paket: str, cfg: dict):
    """Loom paketini diskteki dosyalarla kurar. Kilit yeniden okunur: paket güncellendiyse ve ağırlıkları
    diskte yoksa kurulum hiç başlamaz (başlasa GB'larca indirirdi)."""
    try:
        async with _istemci() as c:
            kilit = await _kilit(c, paket)
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        kilit = None
    if not kilit:
        raise HTTPException(status_code=502, detail=L("Package information could not be downloaded. Check the internet connection.",
                                                      "Paket bilgisi indirilemedi. İnternet bağlantısını kontrol et."))
    dosyalar, _ = await asyncio.to_thread(tara, cfg)
    if eksik := [ad for ad, boyut, _ in kilit if (ad, boyut) not in dosyalar]:
        raise HTTPException(status_code=409, detail=L("Files this package needs are not on the disk: ",
                                                      "Paketin istediği dosyalar diskte yok: ") + ", ".join(eksik))
    dur = threading.Event()
    try:
        await asyncio.to_thread(_bagla, [(dosyalar[ad, boyut], boyut, sha) for ad, boyut, sha in kilit], dur)
        rc, out, err = await _gufo(cfg["bin"], "model", "install", paket, timeout=900)
    except (OSError, asyncio.TimeoutError) as e:
        rc, out, err = 1, "", str(e) or type(e).__name__
    finally:
        dur.set()  # panel kapanırken iptal edilirse doğrulama iş parçacığı kapanışı bekletmesin
    if rc != 0 or not kurulu(paket):
        neden = (err.strip() or out.strip()).splitlines()[-1:] or ["?"]
        raise HTTPException(status_code=502, detail=L("Gufo could not install the package: ", "Gufo paketi kuramadı: ") + neden[0][:300])
