"""1.0.25: elle açılan model düşerse yalnızca o geri kalkar; başka model istekle açılamaz."""
import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from app.api import farm
from app.models.schemas import LlamaServerParams, ModelStatus
from app.services import manual
from app.services.process_manager import process_manager

PROFILLER = ["only:none", "only:qwen4", "only:Default", "only:qwen4+Default", "only:flash-next"]


@pytest.fixture
def d(monkeypatch):
    s = SimpleNamespace(calisan={}, etkin=None, basla=[], bellek=True, kapali=False)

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
            s.calisan.pop(path.rsplit("/", 1)[1], None)
        return httpx.Response(200, json=govde, request=httpx.Request(method, "http://x" + path))

    async def warm(id_):
        s.basla.append((id_, s.etkin))
        farm._loading.discard(id_)

    async def bellek(basla, serbest):
        if not s.bellek:
            raise HTTPException(409, "bellek yok")

    async def durum(id_, running):
        return {"durum": "acik" if id_ in running else "kapali", "bellek_gb": 0}

    monkeypatch.setattr(farm, "_swap", swap)
    monkeypatch.setattr(farm, "_warm", warm)
    monkeypatch.setattr(farm, "_bellek_kontrol", bellek)
    monkeypatch.setattr(farm, "_item_status", durum)
    monkeypatch.setattr(farm, "_suresiz", lambda i: i != "flash-next")
    monkeypatch.setattr(process_manager, "active_processes", {})
    monkeypatch.setattr(process_manager, "dropped", {})
    farm._loading.clear()
    farm.user_settings.update({"auto_restart": ["qwen4", "Default", "flash-next"]}, None)
    yield s
    farm._loading.clear()
    farm._hatalar.clear()


def kos(*isler):
    async def f():
        for i in isler:
            await i()
            await asyncio.sleep(0)
            await asyncio.sleep(0)
    asyncio.run(f())


def tur(t):
    return lambda: farm.elle_tur(t)


def test_kilit_istekten_once_ve_durdurunca_kalkar(d):
    kos(lambda: farm.start("Default"))
    assert d.basla == [("Default", "only:Default")]
    d.calisan["Default"] = "ready"
    kos(lambda: farm._stop("Default"))
    assert d.etkin is None and manual.load() == []


def test_yalniz_elle_acilan_geri_kalkar(d):
    manual.add("Default")
    kos(tur(0), tur(5))
    assert d.basla == []  # bellek boşalsın diye beklenir
    kos(tur(11))
    assert d.basla == [("Default", "only:Default")]


def test_uc_denemeden_sonra_birakir_kilit_kalkar(d):
    manual.add("Default")
    kos(*[tur(t) for t in range(0, 2000, 5)])
    assert [i for i, _ in d.basla] == ["Default"] * 3 and d.etkin is None and manual.load() == []


def test_bellek_yoksa_deneme_sayilmaz(d):
    manual.add("Default")
    d.bellek = False
    kos(*[tur(t) for t in range(0, 500, 5)])
    assert d.basla == [] and farm._hatalar["Default"] == "bellek yok"
    d.bellek = True
    kos(tur(505))
    assert len(d.basla) == 1


def test_llama_swap_kapaliyken_dustu_sayilmaz(d):
    manual.add("Default")
    d.kapali = True
    with pytest.raises(httpx.ConnectError):
        asyncio.run(farm.elle_tur(100))
    assert manual._durum == {}


def test_sureli_kart_geri_kalkmaz(d):
    manual.add("flash-next")
    kos(*[tur(t) for t in range(0, 100, 5)])
    assert d.basla == [] and d.etkin is None  # kilit de kalkar


def test_yeni_secim_bekleyenin_yerini_alir(d):
    manual.add("Default")
    process_manager.dropped["m"] = object()
    kos(lambda: farm.start("qwen4"))
    assert manual.load() == ["qwen4"] and process_manager.dropped == {} and d.etkin == "only:qwen4"


def test_ikisi_birden_acik(d):
    manual.add("Default")
    d.calisan["Default"] = "ready"
    kos(lambda: farm.start("qwen4"))
    assert manual.load() == ["Default", "qwen4"] and d.etkin == "only:qwen4+Default"


def test_kullanicinin_kendi_profiline_dokunulmaz(d):
    d.etkin = "benim"
    manual.add("Default")
    kos(farm._kilit)
    assert d.etkin == "benim"


def test_bilgisayar_yeniden_baslarsa_liste_bos(d):
    manual.add("Default")
    v = json.load(open(manual.FILE))
    v["boot"] = "baska"
    json.dump(v, open(manual.FILE, "w"))
    assert manual.load() == []


def test_runner_modeli_geri_kalkar_ve_digerlerini_kilitler(d, monkeypatch):
    acilan = []

    async def load(ad, params):
        acilan.append(ad)
        process_manager.active_processes[ad] = SimpleNamespace(status=ModelStatus.RUNNING)

    monkeypatch.setattr(process_manager, "load_model", load)
    monkeypatch.setattr(process_manager, "_need_gb", lambda *a: 0)
    process_manager.dropped["m.gguf"] = SimpleNamespace(
        model_path=farm.settings.MODELS_DIR + "/m.gguf", params=LlamaServerParams(), status=ModelStatus.RUNNING)
    kos(tur(0))
    assert d.etkin == "only:none" and acilan == []
    kos(tur(11), tur(16))
    assert acilan == ["m.gguf"] and process_manager.dropped == {}


def test_runner_durdur_geri_acmaz(d):
    process_manager.dropped["m.gguf"] = object()
    asyncio.run(process_manager.unload_model("m.gguf"))
    assert process_manager.dropped == {}


def test_acilirken_durdurulan_model_yuklenmez(d, monkeypatch):
    asil = farm._kilit

    async def kilit():
        await asyncio.sleep(0.01)
        await asil()

    monkeypatch.setattr(farm, "_kilit", kilit)

    async def f():
        t = asyncio.create_task(farm._start("Default"))
        await asyncio.sleep(0)
        await farm._stop("Default")
        await t
        await asyncio.sleep(0)

    asyncio.run(f())
    assert d.basla == [] and manual.load() == []


def test_turda_tek_model_ve_yuklenen_varken_beklenir(d, monkeypatch):
    acilan = []

    async def load(ad, params):
        acilan.append(ad)
        process_manager.active_processes[ad] = SimpleNamespace(status=ModelStatus.LOADING)

    monkeypatch.setattr(process_manager, "load_model", load)
    monkeypatch.setattr(process_manager, "_need_gb", lambda *a: 0)
    for ad in ("a.gguf", "b.gguf"):
        process_manager.dropped[ad] = SimpleNamespace(
            model_path=f"{farm.settings.MODELS_DIR}/{ad}", params=LlamaServerParams(), status=ModelStatus.RUNNING)
    kos(*[tur(t) for t in range(0, 60, 5)])
    assert acilan == ["a.gguf"]
    process_manager.active_processes["a.gguf"].status = ModelStatus.RUNNING
    kos(tur(60))
    assert acilan == ["a.gguf", "b.gguf"]


def test_duzen_de_yeni_secimdir(d, monkeypatch):
    manual.add("Default")
    monkeypatch.setitem(farm.PRESETS, "x", [("start", "qwen4")])
    kos(lambda: farm.preset("x"))
    assert manual.load() == ["qwen4"]


def test_runnerda_acik_kartin_durdurulmasi_kaydi_siler(d, monkeypatch):
    manual.add("qwen4")

    async def durum(id_, running):
        return {"durum": "acik", "runner_id": "m.gguf", "bellek_gb": 0}

    monkeypatch.setattr(farm, "_item_status", durum)
    try:
        asyncio.run(farm.stop("qwen4"))
    except HTTPException:
        pass
    assert manual.load() == []


def test_baslangic_duzeni_elle_acilanin_yerini_almaz(d, monkeypatch):
    manual.add("Default")
    monkeypatch.setattr(farm.user_settings, "load", lambda p: {"startup_preset": "gunluk", "auto_restart": ["Default"]})
    assert asyncio.run(farm.apply_startup_preset()) == "skipped"
    assert manual.load() == ["Default"] and d.basla == []


def test_llama_swap_yanitsizken_liste_silinmez(d):
    manual.add("Default")
    d.kapali = True
    asyncio.run(farm.yeni_secim("m.gguf"))
    assert manual.load() == ["Default"]
