"""2.0.1: "Açılışta çalıştır": kombin ya da tek tek kartlar, bilgisayar açılışı başına bir kez."""
import asyncio
import json
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi import HTTPException

from app.api import farm
from app.models.schemas import ModelStatus
from app.services import manual, user_settings, vllm
from app.services.process_manager import process_manager
from test_farm import client_en as client

GERCEK_START = farm.start
GERCEK_VLLM_START = farm.vllm_start


@pytest.fixture
def d(tmp_path, monkeypatch):
    """Sahte çiftlik: llama-swap, kart durumları, dosyalar, NPU. Gerçek bekleme yok."""
    s = NS(calisan={}, swap_yok=0, basla=[], uyku=0, bellek_yok=set(), yuk_hatasi=set(), yok=set(),
           npu="kapali", uyaninca=lambda: None, boot=tmp_path / "boot_id")
    s.boot.write_text("boot-1")
    gercek_uyku = asyncio.sleep

    async def uyu(sn):
        s.uyku += 1
        s.uyaninca()
        await gercek_uyku(0)

    async def swap(method, path, **kw):
        if s.swap_yok:
            s.swap_yok -= 1
            raise httpx.ConnectError("x")
        govde = {"running": [{"model": k, "state": v} for k, v in s.calisan.items()]} if path == "/running" else {}
        return httpx.Response(200, json=govde, request=httpx.Request(method, "http://x" + path))

    async def durum(id_, running):
        if id_ in farm._hatalar:
            return {"id": id_, "durum": "hata", "hata": farm._hatalar[id_], "bellek_gb": None}
        return {"id": id_, "durum": "acik" if id_ in running else "kapali", "hata": None, "bellek_gb": 0}

    async def baslat(id_):
        if id_ in s.bellek_yok:
            raise HTTPException(409, "not enough memory")
        s.basla.append(id_)
        if id_ in s.yuk_hatasi:
            farm._hatalar[id_] = "crashed"
        else:
            s.calisan[id_] = "ready"
        return {"durum": "tamam"}

    async def eksik(id_, model=None):
        return "m.gguf" if id_ in s.yok else None

    async def unit(name):
        return ("inactive", 0)

    async def npu_info():
        return {"ad": "NPU", "durum": s.npu, "hata": None, "bellek_gb": None}

    async def vllm_info():
        return None

    async def npu_start():
        s.basla.append("npu")

    async def vllm_start():
        s.basla.append("vllm")

    monkeypatch.setattr(manual, "BOOT_ID", str(s.boot))
    monkeypatch.setattr(process_manager, "active_processes", {})
    monkeypatch.setattr(process_manager, "dropped", {})
    for ad, f in [("_uyu", uyu), ("_swap", swap), ("_item_status", durum), ("_unit", unit), ("_npu_info", npu_info),
                  ("_vllm_info", vllm_info), ("start", baslat), ("npu_start", npu_start), ("vllm_start", vllm_start),
                  ("_eksik_model", eksik)]:
        monkeypatch.setattr(farm, ad, f)
    farm._loading.clear()
    farm._durdurulan.clear()
    yield s
    farm._hatalar.clear()
    farm._durdurulan.clear()


def sec(**k):
    user_settings.update(k, farm.PRESETS)


def ac():
    asyncio.run(farm.acilis())


def test_llama_swap_gec_gelir_ve_ayni_acilista_ikinci_kez_calismaz(d):
    d.swap_yok = 3
    sec(startup_cards=["Fast"])
    ac()
    assert d.basla == ["Fast"] and d.uyku == 3
    d.calisan.clear()
    ac()
    assert d.basla == ["Fast"]
    d.boot.write_text("boot-2")
    ac()
    assert d.basla == ["Fast", "Fast"]


def test_secim_yokken_de_isaret_yazilir(d):
    ac()
    sec(startup_cards=["Fast"])
    ac()
    assert d.basla == []


def test_boot_kimligi_okunamazsa_hicbir_sey_baslamaz(d):
    d.boot.unlink()
    sec(startup_cards=["Fast"])
    ac()
    assert d.basla == []


def test_kombin_kartlari_bastirir(d, monkeypatch):
    async def uygula():
        d.basla.append("kombin")

    monkeypatch.setattr(farm, "apply_startup_preset", uygula)
    sec(startup_preset="gunluk", startup_cards=["Fast"])
    ac()
    assert d.basla == ["kombin"]


def test_kartlar_sirayla_bir_hata_digerini_durdurmaz(d):
    d.bellek_yok = {"standart"}
    sec(startup_cards=["vllm", "npu", "Fast", "standart"])
    ac()
    assert d.basla == ["Fast", "npu", "vllm"]
    assert len(farm._acilis_hatalari) == 1 and "not enough memory" in farm._acilis_hatalari[0]


def test_arka_plan_yukleme_hatasi_sonraki_basarida_silinmez(d):
    d.yuk_hatasi = {"standart"}
    sec(startup_cards=["standart", "Fast"])
    ac()
    assert d.basla == ["standart", "Fast"] and "crashed" in farm._acilis_hatalari[0]
    r = client.get("/api/farm/status").json()
    assert "crashed" in r["acilis_hatasi"]
    client.post("/api/farm/Fast/startup", json={"on": False})
    assert farm._acilis_hatalari == []


def test_gercek_start_onceki_acilis_hatasini_silmez(d, monkeypatch):
    sira = []

    async def warm(id_):
        sira.append(id_)
        if id_ == "standart":
            farm._hatalar[id_] = "crashed"
        else:
            d.calisan[id_] = "ready"
        farm._loading.discard(id_)

    async def bellek(basla, serbest):
        pass

    monkeypatch.setattr(farm, "start", GERCEK_START)
    monkeypatch.setattr(farm, "_warm", warm)
    monkeypatch.setattr(farm, "_bellek_kontrol", bellek)
    sec(startup_cards=["standart", "Fast"])
    ac()
    assert sira == ["standart", "Fast"] and "crashed" in farm._acilis_hatalari[0]


def test_kombinin_yukleme_hatasi_bildirilir(d, monkeypatch):
    async def uygula():
        farm._hatalar["Fast"] = "crashed"
        return "gunluk"

    monkeypatch.setattr(farm, "apply_startup_preset", uygula)
    user_settings.update({"saved_modes": {"gunluk": [{"id": "Fast", "model": "m.gguf"}]}}, farm.PRESETS)
    sec(startup_preset="gunluk")
    ac()
    assert len(farm._acilis_hatalari) == 1 and "crashed" in farm._acilis_hatalari[0]


def test_zaten_acik_ya_da_esi_acik_kart_atlanir(d):
    d.calisan = {"flash-next": "ready"}
    sec(startup_cards=["Fast", "flash-next"])
    ac()
    assert d.basla == [] and d.calisan == {"flash-next": "ready"}


def test_onceki_yukleme_bitmeden_sonraki_baslamaz(d):
    d.npu = "yukleniyor"
    goren = []

    def uyaninca():
        goren.append(list(d.basla))
        d.npu = "kapali"

    d.uyaninca = uyaninca
    sec(startup_cards=["Fast"])
    ac()
    assert goren == [[]] and d.basla == ["Fast"]


def test_eksik_dosya_sonradan_gelir(d):
    d.yok = {"standart"}

    def uyaninca():
        if d.uyku == 2:
            d.yok.clear()

    d.uyaninca = uyaninca
    sec(startup_cards=["standart", "Fast"])
    ac()
    assert d.basla == ["Fast", "standart"] and farm._acilis_hatalari == []


def test_gelmeyen_dosya_sureli_denenir(d):
    d.yok = {"standart"}
    sec(startup_cards=["standart"])
    ac()
    assert d.basla == [] and d.uyku == farm.ACILIS_DOSYA_TUR and "m.gguf" in farm._acilis_hatalari[0]


def test_kombin_eksik_modeli_bekler(d, monkeypatch):
    async def uygula():
        d.basla.append(("kombin", d.uyku))

    monkeypatch.setattr(farm, "apply_startup_preset", uygula)
    user_settings.update({"saved_modes": {"gunluk": [{"id": "Fast", "model": "m.gguf"}]}}, farm.PRESETS)
    sec(startup_preset="gunluk")
    d.yok = {"Fast"}
    d.uyaninca = d.yok.clear
    ac()
    assert d.basla == [("kombin", 1)]


def test_vllm_secili_modeli_yoksa_baska_model_eksik_sayilir(tmp_path, monkeypatch):
    (tmp_path / "bin").write_text("")
    (tmp_path / "vllm.json").write_text(json.dumps({"model": "org__yok"}))
    monkeypatch.setattr(vllm, "CFG", {"bin": str(tmp_path / "bin"), "state_file": str(tmp_path / "vllm.json")})
    monkeypatch.setattr(vllm, "models", lambda: {"org__baska": 1})
    assert asyncio.run(farm._eksik_model("vllm")) == "org__yok"
    (tmp_path / "vllm.json").write_text(json.dumps({"model": "org__baska"}))
    assert asyncio.run(farm._eksik_model("vllm")) is None


def test_npu_secili_modeli_listede_yoksa_eksik(tmp_path, monkeypatch):
    async def info():
        return {"uygun": True, "modeller": ["a:1b"], "model": "a:1b"}

    (tmp_path / "npu.json").write_text(json.dumps({"model": "b:2b"}))
    monkeypatch.setattr(farm, "NPU_JSON", str(tmp_path / "npu.json"))
    monkeypatch.setattr(farm, "_npu_info", info)
    assert asyncio.run(farm._eksik_model("npu")) == "b:2b"


def test_kart_dosyasi_yoksa_eksik(tmp_path, monkeypatch):
    yol = tmp_path / "m.gguf"
    monkeypatch.setattr(farm, "_slot_model", lambda i: "m.gguf")
    monkeypatch.setattr(farm, "_slot_files", lambda i: [str(yol)])
    assert asyncio.run(farm._eksik_model("standart")) == "m.gguf"
    yol.write_bytes(b"x")
    assert asyncio.run(farm._eksik_model("standart")) is None


@pytest.mark.parametrize("calisan,elle,sonuc", [
    ({"Fast": "ready"}, ["Fast"], "gunluk"),  # geçit açmış, kayıtta var: uygulanır
    ({"flash-next": "ready"}, [], "skipped"),  # kayıtta olmayan açık
    ({}, ["Fast"], "skipped"),  # düşmüş model geri geliyor
])
def test_calisanlar_kaydin_alt_kumesiyse_kombin_uygulanir(d, monkeypatch, calisan, elle, sonuc):
    async def preset(ad):
        d.basla.append(ad)

    monkeypatch.setattr(farm, "preset", preset)
    user_settings.update({"saved_modes": {"gunluk": [{"id": "Fast", "model": None}, {"id": "standart", "model": None}]}},
                         farm.PRESETS)
    sec(startup_preset="gunluk", auto_restart=["Fast"])
    for i in elle:
        manual.add(i)
    d.calisan = calisan
    assert asyncio.run(farm.apply_startup_preset()) == sonuc
    assert bool(farm._acilis_hatalari) == (sonuc == "skipped")
    assert d.basla == (["gunluk"] if sonuc == "gunluk" else [])


def test_uclar_ve_durum(d):
    def post(yol, on=True):
        return client.post(f"/api/farm/{yol}/startup", json={"on": on})

    def ayar():
        return user_settings.load(farm.PRESETS)

    assert post("standart").status_code == 200 and post("npu").status_code == 200 and post("vllm").status_code == 200
    post("flash-next")  # eşi standart listeden çıkar
    assert ayar()["startup_cards"] == ["npu", "vllm", "flash-next"]
    post("preset/gunluk")
    post("preset/derin")
    post("preset/gunluk", False)  # seçili olmayanı kapatmak bir şey değiştirmez
    assert ayar()["startup_preset"] == "derin"
    r = client.get("/api/farm/status").json()
    assert [p["ad"] for p in r["duzenler"] if p["acilis"]] == ["derin"]
    assert r["npu"]["acilis"] is True and r["acilis_hatasi"] is None
    assert {o["id"] for o in r["ogeler"] if o["acilis"]} == {"flash-next"}
    post("preset/derin", False)
    assert ayar()["startup_preset"] is None and d.basla == []
    assert post("yok").status_code == 404 and post("preset/yok").status_code == 404
    assert post("preset/kapat").status_code == 400 and post("Fast", "evet").status_code == 400


def test_ayarlar_kart_secimini_degistirmez(d):
    sec(startup_cards=["Fast"])
    r = client.put("/api/settings", json={"startup_cards": [], "memory_margin_gb": 9})
    assert r.status_code == 200 and r.json()["values"]["startup_cards"] == ["Fast"]


@pytest.fixture
def gercek(d, monkeypatch):
    """Gerçek start: kilit, denetim ve _loading; yalnızca yükleme ve bellek sahte."""
    async def warm(id_):
        d.basla.append(id_)
        d.calisan[id_] = "ready"
        farm._loading.discard(id_)

    async def bellek(basla, serbest):
        pass

    monkeypatch.setattr(farm, "start", GERCEK_START)
    monkeypatch.setattr(farm, "_warm", warm)
    monkeypatch.setattr(farm, "_bellek_kontrol", bellek)
    return d


def kilitte(is_):
    """Açılış başlatma kilidinde beklerken `is_` yapılır."""
    async def f():
        await farm._basla_kilidi.acquire()
        a = asyncio.create_task(farm.acilis())
        for _ in range(50):
            await asyncio.sleep(0)
        await is_()
        farm._basla_kilidi.release()
        await a
        for _ in range(10):
            await asyncio.sleep(0)

    asyncio.run(f())


@pytest.mark.parametrize("ne", ["durdur", "isaret", "es"])
def test_kilit_beklerken_vazgecilen_kart_baslamaz(gercek, ne):
    async def is_():
        if ne == "durdur":
            await farm.stop("standart")
        elif ne == "isaret":
            await farm.card_startup("standart", {"on": False})
        else:
            gercek.calisan["flash-next"] = "ready"  # kullanıcı eşini açtı

    sec(startup_cards=["standart"])
    kilitte(is_)
    assert gercek.basla == [] and farm._acilis_hatalari == []


@pytest.mark.parametrize("ne", ["durdur", "secim", "baska"])
def test_kilit_beklerken_vazgecilen_kombin_uygulanmaz(gercek, monkeypatch, ne):
    async def kayitli(ad, kayit):
        gercek.basla.append(ad)

    async def is_():
        if ne == "durdur":
            await farm.stop("standart")
        elif ne == "secim":
            await farm.preset_startup("gunluk", {"on": False})
        else:
            gercek.calisan["flash-next"] = "ready"

    monkeypatch.setattr(farm, "_kayitli_baslat", kayitli)
    user_settings.update({"saved_modes": {"gunluk": [{"id": "standart", "model": "m.gguf"}]}}, farm.PRESETS)
    sec(startup_preset="gunluk")
    kilitte(is_)
    assert gercek.basla == [] and farm._acilis_hatalari == []


def test_kullanici_duzeni_acilisin_kalanini_iptal_eder(gercek, monkeypatch):
    """Durdur, kayıtlı düzen _durdurulan'ı silse de geçerli kalır."""
    async def kayitli(ad, kayit):
        farm._durdurulan.clear()

    async def kullanici():
        await farm.stop("ocr")
        await farm.preset("gunluk")
        gercek.yok.clear()

    def uyaninca():
        if gercek.uyku == 1:
            asyncio.ensure_future(kullanici())

    monkeypatch.setattr(farm, "_kayitli_baslat", kayitli)
    user_settings.update({"saved_modes": {"gunluk": [{"id": "standart", "model": "m.gguf"}]}}, farm.PRESETS)
    gercek.yok = {"ocr"}
    gercek.uyaninca = uyaninca
    sec(startup_cards=["ocr"])
    ac()
    assert gercek.basla == [] and farm._acilis_hatalari == []


def test_hepsini_kapat_acilis_secimi_degildir(d):
    assert "kapat" not in [p["id"] for p in client.get("/api/settings").json()["presets"]]
    sec(startup_preset="kapat", startup_cards=["Fast"])  # eskiden Ayarlar'dan kaydedilmiş
    assert not any(p["acilis"] for p in client.get("/api/farm/status").json()["duzenler"])
    ac()
    assert d.basla == ["Fast"]


def test_kilit_beklerken_durdurulan_vllm_baslamaz(gercek, monkeypatch):
    async def durdur_vllm():
        pass

    monkeypatch.setattr(farm, "vllm_start", GERCEK_VLLM_START)
    monkeypatch.setattr(farm, "_vllm_stop", durdur_vllm)
    sec(startup_cards=["vllm"])
    kilitte(farm.vllm_stop)
    assert farm._acilis_hatalari == []
