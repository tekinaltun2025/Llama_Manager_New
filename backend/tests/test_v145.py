"""1.0.45: Safetensors motoru (vLLM): tüm depo indirmesi, Çiftlik kartı, kayıtlı düzen."""
import asyncio
import json
from types import SimpleNamespace as NS

import httpx
import pytest

from app.api import farm
from app.config import settings
from app.services import formats, hf_downloader as hd, user_settings, vllm
from test_farm import client_en as client
from test_v143 import d, kayit, kos, yaz_kayit  # noqa: F401  (sahte çiftlik)

CONFIG = {"architectures": ["LlamaForCausalLM"]}
DEPO = ["model.safetensors", "README.md", "config.json", "tokenizer.json"]


@pytest.fixture
def v(tmp_path, monkeypatch):
    """Sahte vLLM kurulumu; birim, port ve systemd'ye dokunulmaz."""
    (tmp_path / "vllm-bin").write_text("")
    cfg = {"unit": "model-farm-vllm.service", "port": 8091, "bin": str(tmp_path / "vllm-bin"),
           "models_dir": str(tmp_path / "vm"), "state_file": str(tmp_path / "vllm.json")}
    s = NS(cfg=cfg, unit="inactive", calisan=None, exec=[], bos=200.0, dizin=tmp_path / "vm")

    async def exec_(*a, **k):
        s.exec.append(a)
        return 0, ""

    async def unit(name):
        return (s.unit, 0) if name == cfg["unit"] else ("inactive", 0)

    async def served():
        return s.calisan

    async def npu():
        return {"ad": "NPU model", "model": None, "durum": "kapali", "birim": "inactive", "bellek_gb": None}

    async def npu_stop():
        pass

    monkeypatch.setattr(vllm, "CFG", cfg)
    monkeypatch.setattr(farm, "_vllm_beklenen", False)
    monkeypatch.setattr(farm, "_exec", exec_)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_vllm_served", served)
    monkeypatch.setattr(farm, "_npu_info", npu)
    monkeypatch.setattr(farm, "_npu_stop", npu_stop)
    monkeypatch.setattr(farm, "_bos_gb", lambda: s.bos)
    return s


def model_koy(s, ad="org__m", config=CONFIG):
    (s.dizin / ad).mkdir(parents=True)
    (s.dizin / ad / "config.json").write_text(json.dumps(config))
    (s.dizin / ad / "model.safetensors").write_bytes(b"x" * 10)


def depo(h, monkeypatch, config=CONFIG, kirik=()):
    """`h` indiricisine sahte depo ve sunucu takar; istenen dosya adlarını döndürür."""
    govde = {n: json.dumps(config).encode() if n == "config.json" else b"agirlik" for n in DEPO}
    istek = []

    def sunucu(request):
        ad = request.url.path.rsplit("/", 1)[1]
        istek.append(ad)
        if ad in kirik:
            raise httpx.ConnectError("x")
        return httpx.Response(200, content=govde[ad])

    monkeypatch.setattr(hd, "build_hf_headers", lambda: {})
    monkeypatch.setattr(h, "api", NS(model_info=lambda *a, **k: NS(sha="abc", siblings=[
        NS(rfilename=n, size=len(b), blob_id="b1") for n, b in govde.items()])))
    monkeypatch.setattr(h, "_transport", httpx.MockTransport(sunucu))
    return istek


def test_dosya_listesi():
    boyut = dict.fromkeys(["model-2.safetensors", "consolidated.safetensors", "tokenizer.model", "chat.jinja",
                           "config.json", "sub/x.json", "pytorch_model.bin", "a.gguf", ".gitattributes"], 1)
    boyut["bos.txt"] = 0
    assert vllm.dosya_listesi(boyut) == ["config.json", "chat.jinja", "model-2.safetensors", "tokenizer.model"]
    assert vllm.dosya_listesi({"consolidated.safetensors": 1, "params.json": 1}) == ["consolidated.safetensors", "params.json"]


def test_yarim_indirme_listelenmez_ve_yeniden_acilista_surer(v, monkeypatch):
    monkeypatch.setattr(hd, "RETRIES", 1)
    files = ["config.json", "model.safetensors", "tokenizer.json"]

    async def indir(h, kirik=()):
        istek = depo(h, monkeypatch, kirik=kirik)
        i = h.start_download("org/m", "config.json", files)
        await h._tasks[i]
        return h.downloads[i], istek

    async def run():
        ilk, _ = await indir(hd.HFDownloader(), kirik=("tokenizer.json",))
        assert ilk.status == "failed" and vllm.models() == {}
        h = hd.HFDownloader()
        h.load()  # panel yeniden başladı
        assert h.downloads[h._find("org/m", "config.json")].files == files
        son, istek = await indir(h)
        assert son.status == "completed" and istek == ["tokenizer.json"]  # inenler yeniden inmez
        assert sorted(p.name for p in (v.dizin / "org__m").iterdir()) == files
        assert vllm.models() == {"org__m": 7}
        with pytest.raises(FileExistsError, match="org__m"):
            h.start_download("org/m", "config.json", files)

    asyncio.run(run())


def test_listeden_silinen_indirme_bos_klasoru_birakmaz(v, monkeypatch):
    monkeypatch.setattr(hd, "RETRIES", 1)

    async def run():
        h = hd.HFDownloader()
        depo(h, monkeypatch, kirik=("config.json",))
        i = h.start_download("org/m", "config.json", ["config.json"])
        await h._tasks[i]
        assert (v.dizin / "org__m").is_dir()
        assert h.dismiss_download(i) and not (v.dizin / "org__m").exists() and v.dizin.exists()

    asyncio.run(run())


@pytest.mark.parametrize("config, neden", [
    ({"architectures": ["YokForCausalLM"]}, "architecture"),
    ({**CONFIG, "quantization_config": {"quant_method": "bitsandbytes"}}, "AWQ and GPTQ"),
    ({**CONFIG, "text_config": {"quantization_config": {"quant_method": "exl2"}}}, "AWQ and GPTQ"),
])
def test_desteklenmeyen_depo_indirilmez(v, monkeypatch, config, neden):
    depo(hd.hf_downloader, monkeypatch, config)
    monkeypatch.setattr(hd.hf_downloader, "downloads", {})
    r = client.post("/api/gguf/download", json={"model_id": "org/m", "filename": "config.json"})
    assert r.status_code == 409 and neden in r.json()["detail"] and not hd.hf_downloader.downloads
    bilgi = client.get("/api/gguf/hf/repo/org%2Fm?format=safetensors").json()["repo"]
    assert neden in bilgi["reason"] and bilgi["files"] == 3 and bilgi["need_gb"] == 8.0


def test_cok_buyuk_config_okunmaz(v, monkeypatch):
    istek = depo(hd.hf_downloader, monkeypatch, {**CONFIG, "dolgu": "x" * vllm.CONFIG_MAX})
    r = client.get("/api/gguf/hf/repo/org%2Fm?format=awq")
    assert "config.json" in r.json()["repo"]["reason"] and istek == []


def test_secim_yazilamazsa_okunur_hata(v):
    model_koy(v)
    v.cfg["state_file"] = str(v.dizin / "yok" / "vllm.json")
    r = client.post("/api/farm/vllm/model", json={"model": "org__m"})
    assert r.status_code == 502 and r.json()["detail"] == "Model selection could not be saved."


def test_depo_ozeti_yalniz_vllm_turunde(v, monkeypatch):
    depo(hd.hf_downloader, monkeypatch)
    assert "repo" not in client.get("/api/gguf/hf/repo/org%2Fm").json()
    bilgi = client.get("/api/gguf/hf/repo/org%2Fm?format=awq").json()["repo"]
    assert bilgi["reason"] is None and bilgi["files"] == 3


def test_motor_yoksa_eski_davranis(monkeypatch):
    monkeypatch.setattr(formats, "_gpus", lambda: {"amd"})
    assert {f["status"] for f in formats.list_formats() if f["id"] in vllm.FORMATS} == {"software"}
    assert asyncio.run(farm._vllm_info()) is None  # kartın durumu "vllm": null
    assert client.post("/api/farm/vllm/start").status_code == 409
    assert client.post("/api/farm/vllm/model", json={"model": "x"}).status_code == 400
    assert client.post("/api/gguf/download", json={"model_id": "org/m", "filename": "config.json"}).status_code == 409


def test_motor_varsa_hazir_ve_tanim_dosyasi(v, monkeypatch, tmp_path):
    monkeypatch.setattr(formats, "_gpus", lambda: {"amd"})
    assert {f["status"] for f in formats.list_formats() if f["id"] in vllm.FORMATS} == {"ready"}
    with open(farm.DEFAULTS_FILE, encoding="utf-8") as f:
        tanim = json.load(f)
    del tanim["vllm"]
    (tmp_path / "d.json").write_text(json.dumps(tanim))
    assert farm.load_definitions(str(tmp_path / "d.json"))[1] is None
    (tmp_path / "d.json").write_text(json.dumps({**tanim, "vllm": {"port": "x"}}))
    assert "vllm.port" in farm.load_definitions(str(tmp_path / "d.json"))[1]


def test_bellek_yetmezse_baslamaz(v):
    model_koy(v)
    v.bos = 10.0  # 8 gb gerekir, 8 gb pay
    r = client.post("/api/farm/vllm/start")
    assert r.status_code == 409 and "Not enough memory" in r.json()["detail"] and not v.exec


def test_baslatma_komutu_ve_rota_sirasi(v):
    model_koy(v)
    assert client.post("/api/farm/vllm/start").json() == {"durum": "tamam"}
    komut = v.exec[-1]
    assert komut[:4] == ("systemd-run", "--user", "--unit", "model-farm-vllm")
    for parca in ("UnsetEnvironment=HSA_OVERRIDE_GFX_VERSION", "MemorySwapMax=0", "MemoryMax=17G",
                  "--setenv=HF_HUB_OFFLINE=1", str(v.dizin / "org__m")):
        assert parca in komut
    assert komut[komut.index("--host") + 1] == "127.0.0.1"
    assert komut[komut.index("--kv-cache-memory-bytes") + 1] == "4294967296"
    info = client.get("/api/farm/status").json()["vllm"]
    assert info["durum"] == "hata" and "unexpectedly" in info["hata"]  # panelden açıldı, birim yok
    v.unit, v.calisan = "active", "org__m"
    assert client.get("/api/farm/status").json()["vllm"]["durum"] == "acik"
    assert client.get("/api/chat/targets").json()[-1]["id"] == "vllm:org__m"
    assert client.post("/api/farm/vllm/stop").status_code == 200
    assert v.exec[-1] == ("systemctl", "--user", "stop", "model-farm-vllm.service")


def vllm_farm(d, v, monkeypatch):
    """test_v143'ün sahte çiftliğine vLLM birimi ekler."""
    async def exec_(*a, **k):
        if a[0] == "systemd-run":
            v.unit, v.calisan = "active", a[a.index("--served-model-name") + 1]
            d.is_.append(("start", "vllm"))
        elif a[-1] == v.cfg["unit"] and "stop" in a:
            v.unit, v.calisan = "inactive", None
            d.is_.append(("stop", "vllm"))
        return 0, ""

    eski = farm._unit

    async def unit(name):
        return (v.unit, 1) if name == v.cfg["unit"] else await eski(name)

    async def npu():
        return {"ad": "NPU model", "model": None, "durum": "kapali", "birim": "inactive", "bellek_gb": None,
                "uygun": False, "neden": None}

    async def npu_stop():
        pass

    monkeypatch.setattr(farm, "_exec", exec_)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_npu_info", npu)
    monkeypatch.setattr(farm, "_npu_stop", npu_stop)


def test_kayitli_duzen_vllm(d, v, monkeypatch):
    vllm_farm(d, v, monkeypatch)
    model_koy(v)
    v.unit, v.calisan = "active", "org__m"
    kos(farm.preset_save("gunluk"))
    assert kayit() == [{"id": "vllm", "model": "org__m"}]
    v.unit, v.calisan = "inactive", None
    kos(farm.preset("gunluk"))
    assert ("start", "vllm") in d.is_ and v.calisan == "org__m"
    d.is_.clear()
    kos(farm.preset("gunluk"))
    assert ("stop", "vllm") not in d.is_ and ("start", "vllm") not in d.is_  # aynı model: dokunulmaz
    kos(farm.preset("kapat"))
    assert ("stop", "vllm") in d.is_


def test_reddedilen_duzen_hicbir_sey_durdurmaz(d, v, monkeypatch):
    vllm_farm(d, v, monkeypatch)
    model_koy(v)
    v.unit, v.calisan = "active", "org__m"
    yaz_kayit(("standart", "a.gguf"), ("vllm", "yok__model"))
    with pytest.raises(farm.HTTPException) as e:
        kos(farm.preset("gunluk"))
    assert e.value.status_code == 409 and "yok__model" in e.value.detail and d.is_ == []


def test_acilis_duzeni_vllm_aciksa_atlanir(d, v, monkeypatch):
    vllm_farm(d, v, monkeypatch)
    v.unit = "active"
    user_settings.update({"startup_preset": "gunluk"}, farm.PRESETS)
    assert kos(farm.apply_startup_preset()) == "skipped" and d.is_ == []
