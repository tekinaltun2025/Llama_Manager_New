"""1.0.43: Günlük / Derin inceleme / Medya düzenine açık modelleri kaydet, Başlat ile aynısını geri aç."""
import asyncio
import json
import os
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.api import farm
from app.config import settings
from app.services import gufo_models, manual, user_settings
from app.services.process_manager import process_manager

PROFILLER = ["only:none", "only:standart", "only:Fast", "only:standart+Fast", "only:flash-next"]
GB = 1024**3


@pytest.fixture
def d(tmp_path, monkeypatch):
    """Sahte çiftlik: gerçek ayar dosyaları, llama-swap, systemd, süreç ve NPU'ya dokunulmaz."""
    models = tmp_path / "models"
    models.mkdir()
    for ad in ("a.gguf", "b.gguf", "c.gguf", "g.gguf"):
        (models / ad).write_bytes(b"x")
    stt = tmp_path / "stt"
    stt.mkdir()
    (stt / "w.bin").write_bytes(b"x")
    cfg, env, npu_json, secim = (tmp_path / n for n in ("config.yaml", "stt.env", "npu.json", "model.args"))
    cfg.write_text("models:\n" + "".join(
        f"  {i}:\n    cmd: |\n      llama-server\n      -m {models / m}\n      -c 0\n    ttl: 0\n"
        for i, m in (("standart", "a.gguf"), ("flash-next", "b.gguf"), ("ocr", "c.gguf"))))
    env.write_text(f"STT_MODEL={stt / 'w.bin'}\n")
    secim.write_text(f"-m\n{models / 'g.gguf'}\n")
    for ad, yol in (("FARM_CONFIG", cfg), ("STT_ENV", env), ("NPU_JSON", npu_json)):
        monkeypatch.setattr(farm, ad, str(yol))
    monkeypatch.setattr(farm, "GUFO", {"state_file": str(secim)})
    monkeypatch.setattr(farm, "STT_DIRS", [str(stt)])
    monkeypatch.setattr(farm, "RELOAD_BEKLE", 0)
    monkeypatch.setattr(settings, "MODELS_DIR", str(models))
    monkeypatch.setattr(gufo_models, "MODELLER", [])
    monkeypatch.setattr(gufo_models, "listele", lambda cfg: [])  # gerçek disk taranmaz

    s = SimpleNamespace(cfg=cfg, env=env, secim=secim, npu_json=npu_json, models=models, calisan={}, etkin=None,
                        birim=set(), is_=[], yazma=0, bos=200.0, npu_acik=False, npu_duruyor=False, runner={}, kapali=False)

    async def swap(method, path, **kw):
        if s.kapali:
            raise httpx.ConnectError("x")
        govde = {}
        if path == "/running":
            govde = {"running": [{"model": k, "state": v} for k, v in s.calisan.items()]}
        elif path == "/api/profiles":
            govde = {"active": s.etkin, "profiles": [{"id": p} for p in PROFILLER]}
        elif path == "/api/profiles/active":
            s.etkin = kw["json"]["name"]
        elif path.startswith("/api/models/unload/"):
            id_ = path.rsplit("/", 1)[1]
            if s.calisan.pop(id_, None):
                s.is_.append(("stop", id_))
        return httpx.Response(200, json=govde, request=httpx.Request(method, "http://x" + path))

    async def warm(id_):
        s.is_.append(("start", id_))
        s.calisan[id_] = "ready"
        farm._loading.discard(id_)

    async def exec_(*args, **kw):
        if args[0] == "systemd-run":
            s.is_.append(("start", "npu"))
            s.npu_acik = True
        elif "stop" in args:
            unit = args[-1]
            if unit == farm.NPU_UNIT:
                s.npu_acik = False
                s.is_.append(("stop", "npu"))
            elif unit in s.birim:
                s.birim.discard(unit)
                s.is_.append(("stop", unit))
        elif "start" in args:
            s.birim.add(args[-1])
            s.is_.append(("start", args[-1]))
        return 0, ""

    async def unit(ad):
        if ad == farm.NPU_UNIT and s.npu_duruyor:
            return ("deactivating", 1)
        acik = s.npu_acik if ad == farm.NPU_UNIT else ad in s.birim
        return ("active", 1) if acik else ("inactive", 0)

    async def npu_kurulu(flm):
        return {"n1": 4.0, "n2": 4.0}

    async def npu_hazir():
        return True

    async def npu_model():
        return (json.loads(npu_json.read_text())["model"] if npu_json.exists() else "n1") if s.npu_acik else None

    yaz = farm._set_slot_model

    def set_slot(id_, dosya):
        s.yazma += 1
        yaz(id_, dosya)
        s.calisan.clear()  # -watch-config: açık bütün modeller kapanır

    stt_birim = farm.ITEMS["stt"][3]
    monkeypatch.setattr(farm, "_swap", swap)
    monkeypatch.setattr(farm, "_warm", warm)
    monkeypatch.setattr(farm, "_exec", exec_)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_npu_installed", npu_kurulu)  # _npu_info gerçek: "modeller" bir listedir
    monkeypatch.setattr(farm, "_npu_ready", npu_hazir)
    monkeypatch.setattr(farm, "NPU_DEVICE", str(cfg.parent))
    monkeypatch.setattr(farm, "_npu_model", npu_model)
    monkeypatch.setattr(farm, "_flm", lambda: "flm")
    monkeypatch.setattr(farm, "_set_slot_model", set_slot)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: 999999999 if stt_birim in s.birim else None)
    monkeypatch.setattr(farm, "_rss_gb", lambda pids, ozel=False: 30.0 if pids else None)
    monkeypatch.setattr(farm, "_swap_pids", lambda id_, model: [1])
    monkeypatch.setattr(farm, "_runner_by_file", lambda: s.runner)
    monkeypatch.setattr(farm, "_bos_gb", lambda: s.bos)
    monkeypatch.setattr(process_manager, "active_processes", {})
    monkeypatch.setattr(process_manager, "dropped", {})
    farm._loading.clear()
    yield s
    farm._loading.clear()
    farm._hatalar.clear()


def kos(coro):
    async def f():
        sonuc = await coro
        for _ in range(3):
            await asyncio.sleep(0)
        return sonuc
    return asyncio.run(f())


def kayit(ad="gunluk"):
    return user_settings.load()["saved_modes"].get(ad)


def yaz_kayit(*ogeler, ad="gunluk"):
    user_settings.update({"saved_modes": {ad: [{"id": i, "model": m} for i, m in ogeler]}}, farm.PRESETS)


def birim(id_):
    return farm.ITEMS[id_][3]


def test_kaydet_acik_olanlari_alir_ve_ustune_yazar(d):
    d.calisan.update({"standart": "ready", "Fast": "starting"})
    d.birim.add(birim("comfyui"))
    d.npu_acik = True
    kos(farm.preset_save("gunluk"))
    assert kayit() == [{"id": "standart", "model": "a.gguf"}, {"id": "Fast", "model": "g.gguf"},
                       {"id": "comfyui", "model": None}, {"id": "npu", "model": "n1"}]
    d.calisan.clear()
    d.birim.clear()
    d.npu_acik = False
    d.calisan["ocr"] = "ready"
    kos(farm.preset_save("gunluk"))
    assert kayit() == [{"id": "ocr", "model": "c.gguf"}]


def test_kaydet_yalniz_runnerda_acik_olani_almaz(d):
    d.runner["a.gguf"] = SimpleNamespace(status="running", pid=1, port=1, model_name="a.gguf")
    with pytest.raises(HTTPException) as e:
        kos(farm.preset_save("gunluk"))
    assert e.value.status_code == 400 and kayit() is None


@pytest.mark.parametrize("ad, kod", [("gunluk", 400), ("kapat", 400), ("yok", 404)])
def test_kaydet_reddi(d, ad, kod):
    if ad == "kapat":
        d.calisan["standart"] = "ready"
    with pytest.raises(HTTPException) as e:
        kos(farm.preset_save(ad))
    assert e.value.status_code == kod


def test_kayit_yoksa_yerlesik_duzen(d):
    kos(farm.preset("gunluk"))
    assert d.is_ == [("start", "standart")]


def test_ayni_modele_dokunulmaz(d):
    d.calisan["standart"] = "ready"
    onceki = d.cfg.read_bytes()
    yaz_kayit(("standart", "a.gguf"), ("Fast", "g.gguf"))  # Gufo listesi boş: seçim aynı, denetlenmez
    kos(farm.preset("gunluk"))
    assert d.is_ == [("start", "Fast")] and d.yazma == 0 and d.cfg.read_bytes() == onceki
    assert sorted(manual.load()) == ["Fast", "standart"] and d.etkin == "only:standart+Fast"


def test_degisen_model_bir_kez_yazar_hepsi_yeniden_acilir(d):
    d.calisan.update({"standart": "ready", "ocr": "ready", "Fast": "ready"})
    yaz_kayit(("standart", "b.gguf"), ("Fast", "g.gguf"), ("ocr", "c.gguf"))
    kos(farm.preset("gunluk"))
    assert d.yazma == 1 and farm._slot_model("standart") == "b.gguf"
    assert [i for e, i in d.is_ if e == "start"] == ["standart", "Fast", "ocr"]
    assert sorted(manual.load()) == ["Fast", "standart"]


@pytest.mark.parametrize("kurulum", [
    [("standart", "yok.gguf")],
    [("standart", "a.gguf"), ("Fast", "yok.gguf")],
    [("stt", "yok.bin")],
    [("npu", "yok")],
    [("silinmis-kart", None)],
])
def test_model_yoksa_409_hicbir_sey_degismez(d, kurulum):
    d.calisan["ocr"] = "ready"
    d.birim.add(birim("comfyui"))
    onceki = d.cfg.read_bytes(), d.secim.read_bytes(), d.env.read_bytes()
    yaz_kayit(*kurulum)
    with pytest.raises(HTTPException) as e:
        kos(farm.preset("gunluk"))
    assert e.value.status_code == 409 and d.is_ == [] and manual.load() == []
    assert (d.cfg.read_bytes(), d.secim.read_bytes(), d.env.read_bytes()) == onceki


def test_bellek_yetmezse_409_hicbir_sey_degismez(d):
    d.calisan["ocr"] = "ready"
    d.bos = -40  # kapanacak ocr (30 GB) boşa sayılsa da yetmez
    onceki = d.cfg.read_bytes()
    yaz_kayit(("standart", "b.gguf"))
    with pytest.raises(HTTPException) as e:
        kos(farm.preset("gunluk"))
    assert e.value.status_code == 409 and d.is_ == [] and d.yazma == 0 and d.cfg.read_bytes() == onceki


def test_bellek_kapanacak_modeli_bos_sayar_runner_payini_saymaz(d):
    d.calisan["ocr"] = "ready"
    d.bos = -10  # pay 8 GB: yalnızca kapanan ocr'ın 30 GB'ı yer açar
    yaz_kayit(("standart", "a.gguf"))
    d.runner["c.gguf"] = SimpleNamespace(status="running", pid=1, port=1, model_name="c.gguf")
    with pytest.raises(HTTPException):
        kos(farm.preset("gunluk"))
    d.runner.clear()
    kos(farm.preset("gunluk"))
    assert d.is_ == [("stop", "ocr"), ("start", "standart")]


def test_stt_tts_kapanmaz_digerleri_kapanir(d):
    d.calisan["ocr"] = "ready"
    d.birim.update({birim("stt"), birim("tts"), birim("tts-hizli")})
    yaz_kayit(("comfyui", None))
    kos(farm.preset("gunluk"))
    assert d.birim == {birim("stt"), birim("tts"), birim("comfyui")} and ("stop", "ocr") in d.is_


def test_dusmus_sohbet_karti_medyada_geri_gelmez(d):
    manual.add("standart")
    yaz_kayit(("comfyui", None), ad="medya")
    kos(farm.preset("medya"))
    assert manual.load() == []


def test_stt_ve_gufo_secimi_degisir(d, monkeypatch):
    (d.env.parent / "stt" / "v.bin").write_bytes(b"x")
    yeni = str(d.models / "a.gguf")
    monkeypatch.setattr(gufo_models, "MODELLER", [{"dosya": "a.gguf", "ad": "a", "arg": ["-m", yeni], "loom": False}])
    d.birim.add(birim("stt"))
    yaz_kayit(("Fast", "a.gguf"), ("stt", "v.bin"))
    kos(farm.preset("gunluk"))
    assert farm._slot_model("Fast") == "a.gguf" and farm._stt_yol().endswith("v.bin") and d.yazma == 0
    assert d.is_[0] == ("stop", birim("stt")) and sorted(d.is_[1:]) == [("start", "Fast"), ("start", birim("stt"))]


def test_npu_baslar_degisir_ve_durur(d):
    yaz_kayit(("npu", "n2"))
    kos(asyncio.wait_for(farm.preset("gunluk"), 5))  # kilit iki kez alınmaz
    assert d.is_ == [("start", "npu")] and json.loads(d.npu_json.read_text()) == {"model": "n2"}
    d.is_.clear()
    kos(farm.preset("gunluk"))
    assert d.is_ == []
    yaz_kayit(("npu", "n1"))
    kos(farm.preset("gunluk"))
    assert d.is_ == [("stop", "npu"), ("start", "npu")]
    d.is_.clear()
    yaz_kayit(("standart", "a.gguf"))
    kos(farm.preset("gunluk"))
    assert d.is_ == [("stop", "npu"), ("start", "standart")]


def test_runnerda_acik_kayitli_kart_yine_de_baslar(d):
    d.runner["a.gguf"] = SimpleNamespace(status="running", pid=1, port=1, model_name="a.gguf")
    yaz_kayit(("standart", "a.gguf"))
    kos(farm.preset("gunluk"))
    assert d.is_ == [("start", "standart")]


def test_duran_npu_acik_sayilmaz(d):
    d.npu_duruyor = True
    yaz_kayit(("npu", "n1"))
    with pytest.raises(HTTPException) as e:
        kos(farm.preset("gunluk"))
    assert e.value.status_code == 409 and d.is_ == []
    with pytest.raises(HTTPException) as e:
        kos(farm.preset_save("derin"))
    assert e.value.status_code == 400


def test_kapat_kaydi_yok_sayar(d):
    yaz_kayit(("standart", "a.gguf"), ad="kapat")
    kos(farm.preset("kapat"))
    assert ("start", "standart") not in d.is_


@pytest.mark.parametrize("deger", [
    [], {"yok": [{"id": "standart", "model": None}]}, {"gunluk": []}, {"gunluk": [{"id": "standart"}]},
    {"gunluk": [{"id": 1, "model": None}]}, {"gunluk": [{"id": "standart", "model": 1}]},
])
def test_gecersiz_kayit_reddedilir(deger):
    with pytest.raises(HTTPException) as e:
        user_settings.update({"saved_modes": deger}, farm.PRESETS)
    assert e.value.status_code == 400 and user_settings.load()["saved_modes"] == {}


def test_status_kayitli(d, monkeypatch):
    async def metrics():
        raise RuntimeError

    monkeypatch.setattr(farm.hardware_monitor, "get_all_metrics", metrics)
    yaz_kayit(("standart", "a.gguf"), ("comfyui", None), ("npu", "n1"), ("eski", None))
    duzen = {o["ad"]: o for o in kos(farm.status())["duzenler"]}
    etiket = duzen["gunluk"]["kayitli"]
    assert etiket[0].endswith(": a") and etiket[1] == farm.L(*farm.ITEMS["comfyui"][0])
    assert etiket[2].endswith(": n1") and etiket[3] == "eski"
    assert duzen["derin"]["kayitli"] is None and not duzen["kapat"]["kaydedilebilir"]


def beklerken(monkeypatch, is_):
    """config yazıldıktan sonraki yeniden yükleme beklemesi sürerken `is_` çalışır."""
    monkeypatch.setattr(farm, "RELOAD_BEKLE", 0.05)

    async def f():
        ana = asyncio.create_task(farm.preset("gunluk"))
        await asyncio.sleep(0.02)
        await is_()
        await ana
        for _ in range(3):
            await asyncio.sleep(0)
    asyncio.run(f())


@pytest.mark.parametrize("durdur, kalan", [("tek", ["standart"]), ("hepsi", [])])
def test_beklerken_durdurulan_baslamaz(d, monkeypatch, durdur, kalan):
    yaz_kayit(("standart", "b.gguf"), ("Fast", "g.gguf"), ("npu", "n1"))

    async def bas():
        if durdur == "hepsi":
            await farm.preset("kapat")
        else:
            await farm.stop("Fast")
            await farm.npu_stop()

    beklerken(monkeypatch, bas)
    assert [i for e, i in d.is_ if e == "start"] == kalan and manual.load() == kalan


def test_beklerken_sohbet_kilidi_kalkmaz(d, monkeypatch):
    d.calisan["standart"] = "ready"
    yaz_kayit(("standart", "b.gguf"), ("Fast", "g.gguf"))
    gorulen = []

    async def bas():
        await farm.elle_tur(0)
        gorulen.append((d.etkin, sorted(manual.load())))

    beklerken(monkeypatch, bas)
    assert gorulen == [("only:standart+Fast", ["Fast", "standart"])]


def test_llama_swap_yanit_vermezse_kayit_korunur(d):
    yaz_kayit(("standart", "a.gguf"))
    d.kapali = True
    d.birim.add(birim("comfyui"))
    with pytest.raises(HTTPException) as e:
        kos(farm.preset_save("gunluk"))
    assert e.value.status_code == 502 and kayit() == [{"id": "standart", "model": "a.gguf"}]


def test_gecersiz_duzen_digerlerini_silmez(d):
    iyi = [{"id": "standart", "model": "a.gguf"}]
    os.makedirs(os.path.dirname(user_settings.FILE), exist_ok=True)
    with open(user_settings.FILE, "w", encoding="utf-8") as f:
        json.dump({"saved_modes": {"gunluk": iyi, "derin": [], "eski": iyi}}, f)
    user_settings.update({"language": "tr"}, farm.PRESETS)
    assert user_settings.load(farm.PRESETS)["saved_modes"] == {"gunluk": iyi}


@pytest.mark.parametrize("ad", ["gunluk", "medya"])
def test_kayit_kilit_icinde_okunur(d, ad):
    async def f():
        await farm._basla_kilidi.acquire()
        is_ = asyncio.create_task(farm.preset(ad))
        await asyncio.sleep(0.01)
        yaz_kayit(("ocr", "c.gguf"), ad=ad)  # sırada öndeki Kaydet
        farm._basla_kilidi.release()
        await is_
        for _ in range(3):
            await asyncio.sleep(0)
    os.makedirs(os.path.dirname(user_settings.FILE), exist_ok=True)
    asyncio.run(f())
    assert d.is_ == [("start", "ocr")]


def test_npu_secimi_yazilamazsa_502(d, monkeypatch):
    monkeypatch.setattr(farm, "NPU_JSON", str(d.models / "yok" / "npu.json"))
    yaz_kayit(("npu", "n2"))
    with pytest.raises(HTTPException) as e:
        kos(farm.preset("gunluk"))
    assert e.value.status_code == 502


def test_modeli_okunamayan_kart_kaydedilmez(d, monkeypatch):
    monkeypatch.setattr(farm, "_slot_model", lambda i: None)
    d.calisan["standart"] = "ready"
    with pytest.raises(HTTPException) as e:
        kos(farm.preset_save("gunluk"))
    assert e.value.status_code == 400 and farm.L(*farm.ITEMS["standart"][0]) in e.value.detail and kayit() is None
