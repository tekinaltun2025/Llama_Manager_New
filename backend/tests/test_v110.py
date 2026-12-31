"""1.0.10: düzenlenebilir ayarlar, model silme, bağlan bilgisi, hata nedeni ve kayıt, boşta durdurma,
başlangıç düzeni, deneme kutuları. Gerçek süreç, systemd ya da canlı servis çağrısı yok: hepsi sahte."""
import asyncio
import json
import os
from datetime import datetime, timedelta
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import farm, models as models_api
from app.main import app
from app.models.schemas import ModelStatus
from app.services import idle, memory, user_settings
from app.services.process_manager import process_manager


async def local_app(scope, receive, send):
    await app(dict(scope, client=("127.0.0.1", 50000)), receive, send)


client = TestClient(local_app, base_url="http://localhost")


def _proc(name, port=9001, status=ModelStatus.RUNNING, path="", started=None):
    return NS(model_name=name, model_path=path or name, port=port, status=status, pid=1, unit=None,
              started_at=started or datetime.now())


@pytest.fixture
def procs(monkeypatch):
    lst = []
    monkeypatch.setattr(process_manager, "get_all_processes", lambda: lst)
    return lst


@pytest.fixture
def swap(monkeypatch):
    """llama-swap /running sahte; NPU yok."""
    state = {}

    async def running():
        return dict(state)

    async def no_npu():
        return None

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_npu_model", no_npu)
    return state


# --- 1. ayarlar ---

def test_settings_defaults_and_atomic_write():
    r = client.get("/api/settings")
    assert r.status_code == 200 and r.json()["values"] == user_settings.DEFAULTS
    assert {p["id"] for p in r.json()["presets"]} == set(farm.PRESETS) - set(farm.TUMUNU_KAPAT)
    r = client.put("/api/settings", json={"memory_margin_gb": 4, "language": "tr", "startup_preset": "gunluk"})
    assert r.status_code == 200 and r.json()["values"]["memory_margin_gb"] == 4
    saved = json.load(open(user_settings.FILE))
    assert saved["language"] == "tr" and saved["startup_preset"] == "gunluk" and saved["runner_default_ctx"] == 4096
    assert not os.path.exists(user_settings.FILE + ".tmp")


@pytest.mark.parametrize("body", [
    {"memory_margin_gb": True}, {"memory_margin_gb": 65}, {"runner_default_ctx": "4096"},
    {"idle_unload_minutes": -1}, {"language": "de"}, {"startup_preset": "yok"},
    {"AUTH_PASSWORD": "x"}, {"MODELS_DIR": "/tmp"}, [1, 2],
])
def test_settings_bad_values_400(body):
    r = client.put("/api/settings", json=body, headers={"X-Lang": "tr"})
    assert r.status_code == 400 and r.json()["detail"]
    assert not os.path.exists(user_settings.FILE)


def test_settings_corrupt_file_falls_back():
    os.makedirs(os.path.dirname(user_settings.FILE))
    open(user_settings.FILE, "w").write("{bozuk")
    assert user_settings.load() == user_settings.DEFAULTS
    open(user_settings.FILE, "w").write(json.dumps({"memory_margin_gb": "x", "idle_unload_minutes": 5}))
    s = user_settings.load()
    assert s["memory_margin_gb"] == 8 and s["idle_unload_minutes"] == 5


def test_margin_and_language_follow_settings():
    memory.kontrol(10.0, 20.0)  # pay 8: sığar
    user_settings.update({"memory_margin_gb": 12, "language": "tr"}, farm.PRESETS)
    with pytest.raises(Exception) as e:
        memory.kontrol(10.0, 20.0)
    assert e.value.status_code == 409
    # X-Lang yoksa varsayılan dil ayardan gelir
    assert client.put("/api/settings", json={"x": 1}).json()["detail"].startswith("Bilinmeyen")
    assert client.put("/api/settings", json={"x": 1}, headers={"X-Lang": "en"}).json()["detail"].startswith("Unknown")


def test_arena_uses_runner_defaults(monkeypatch):
    from app.api import arena
    user_settings.update({"runner_default_ctx": 8192, "runner_default_gpu_layers": 10}, farm.PRESETS)
    got = {}

    async def load(name, params, **kw):
        got["p"] = params
        raise FileNotFoundError

    monkeypatch.setattr(process_manager, "get_process_by_model", lambda m: None)
    monkeypatch.setattr(process_manager, "load_model", load)
    req = arena.CompareRequest(model_a="a.gguf", model_b="b.gguf", prompt="x", params={"n_ctx": 2048}, auto_load=True)
    with pytest.raises(Exception):
        asyncio.run(arena._ensure_running("a.gguf", req))
    assert got["p"].n_ctx == 2048 and got["p"].n_gpu_layers == 10


# --- 2. model silme ve disk ---

@pytest.fixture
def mdir(tmp_path, monkeypatch, procs, swap):
    d, other = tmp_path / "models", tmp_path / "other"
    d.mkdir()
    other.mkdir()
    monkeypatch.setattr(models_api.settings, "MODELS_DIR", str(d))
    return d, other


def test_delete_symlink_keeps_target(mdir):
    d, other = mdir
    (other / "real.gguf").write_bytes(b"x" * 10)
    os.symlink(other / "real.gguf", d / "link.gguf")
    r = client.delete("/api/models/link.gguf")
    assert r.status_code == 200 and r.json()["deleted"] == ["link.gguf"]
    assert not os.path.lexists(d / "link.gguf") and (other / "real.gguf").exists()


def test_delete_split_parts_only_this_model(mdir):
    d, other = mdir
    for i in (1, 2):
        (other / f"big-0000{i}-of-00002.gguf").write_bytes(b"x")
        os.symlink(other / f"big-0000{i}-of-00002.gguf", d / f"big-0000{i}-of-00002.gguf")
        (d / f"b-0000{i}-of-00002.gguf").write_bytes(b"y")
    (d / "mmproj-b.gguf").write_bytes(b"m")
    r = client.delete("/api/models/b-00001-of-00002.gguf")
    assert r.status_code == 200 and sorted(r.json()["deleted"]) == ["b-00001-of-00002.gguf", "b-00002-of-00002.gguf"]
    assert (d / "mmproj-b.gguf").exists() and (d / "big-00002-of-00002.gguf").exists()
    r = client.delete("/api/models/big-00001-of-00002.gguf")  # kısayol parçalar: hedefler kalır
    assert r.status_code == 200 and len(os.listdir(other)) == 2 and os.listdir(d) == ["mmproj-b.gguf"]


@pytest.mark.parametrize("name,code", [
    ("..%2Fx.gguf", 400), ("a%2F..%2F..%2Fx.gguf", 400), ("sub/x.gguf", 400), (".runner-units.json", 400),
    ("mmproj-b.gguf", 400), ("b-00002-of-00002.gguf", 400), ("yok.gguf", 404),
])
def test_delete_refuses(mdir, name, code):
    d, _ = mdir
    (d / "sub").mkdir()
    (d / "sub" / "x.gguf").write_bytes(b"x")
    (d / ".runner-units.json").write_text("{}")
    (d / "mmproj-b.gguf").write_bytes(b"m")
    assert client.delete(f"/api/models/{name}").status_code == code
    assert (d / "sub" / "x.gguf").exists() and (d / ".runner-units.json").exists()


def test_delete_running_409(mdir, procs, swap, monkeypatch):
    d, _ = mdir
    (d / "m.gguf").write_bytes(b"x")
    procs.append(_proc("m.gguf", path=str(d / "m.gguf")))
    assert client.delete("/api/models/m.gguf").status_code == 409
    procs.clear()
    swap["standart"] = "ready"
    monkeypatch.setattr(farm, "_slot_files", lambda id_: [os.path.realpath(d / "m.gguf")] if id_ == "standart" else [])

    async def liste():
        return dict(swap)

    monkeypatch.setattr(farm, "_swap_liste", liste)
    assert client.delete("/api/models/m.gguf").status_code == 409
    swap.clear()
    assert client.delete("/api/models/m.gguf").status_code == 200


def test_disk_usage(mdir):
    d, other = mdir
    (d / "a.gguf").write_bytes(b"x" * 100)
    os.symlink(other / "gone.gguf", d / "broken.gguf")
    r = client.get("/api/models/disk").json()
    assert r["total_bytes"] > 0 and r["free_bytes"] >= 0
    assert r["models"] == [{"name": "a.gguf", "size_bytes": 100, "link": False, "harici": False},
                           {"name": "broken.gguf", "size_bytes": None, "link": True, "harici": False}]


# --- 3. bağlan bilgisi ---

def test_connect_info(procs, swap, monkeypatch):
    procs.append(_proc("m.gguf", port=9005))
    procs.append(_proc("loading.gguf", status=ModelStatus.LOADING))
    swap.update({"standart": "ready", "flash-next": "starting"})
    monkeypatch.setattr(farm, "SWAP", "http://127.0.0.1:8080")
    r = client.get("/api/chat/connect").json()
    assert r == [
        {"id": "runner:m.gguf", "source": "runner", "model": "m.gguf", "base_url": "http://127.0.0.1:9005/v1", "local_only": True},
        {"id": "farm:standart", "source": "farm", "model": "standart", "base_url": "http://127.0.0.1:8080/v1", "local_only": True},
    ]
    monkeypatch.setattr(farm.settings, "LLAMA_SERVER_HOST", "0.0.0.0")
    r = client.get("/api/chat/connect", headers={"Host": "localhost"}).json()
    assert r[0]["base_url"] == "http://localhost:9005/v1" and r[0]["local_only"] is False


# --- 4. hata nedeni ve kayıt ---

def test_failed_unit_and_model_reason(monkeypatch, swap):
    async def unit(name):
        return ("failed", 0) if name == "farm-tts.service" else ("inactive", 0)

    async def ex(*a, timeout=30):
        return 0, "exit-code\n"

    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_exec", ex)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *a: [])
    monkeypatch.setitem(farm._hatalar, "standart", "ReadTimeout")
    st = {o["id"]: o for o in client.get("/api/farm/status").json()["ogeler"]}
    assert st["tts-hizli"]["durum"] == "hata" and "exit-code" in st["tts-hizli"]["hata"]
    assert st["standart"]["durum"] == "hata" and "ReadTimeout" in st["standart"]["hata"]
    assert st["flash-next"]["durum"] == "kapali" and st["flash-next"]["hata"] is None


def test_npu_unexpected_stop_is_hata(monkeypatch):
    state = {"active": "active"}

    async def unit(name):
        return (state["active"], 7)

    async def ex(*a, timeout=30):
        return 0, ""

    async def ready():
        return True

    async def installed(flm):
        return {"m1": 4.0}

    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_exec", ex)
    monkeypatch.setattr(farm, "_npu_ready", ready)
    monkeypatch.setattr(farm, "_npu_installed", installed)
    monkeypatch.setattr(farm, "_flm", lambda: "/x/flm")
    monkeypatch.setattr(farm.os.path, "exists", lambda p: True)
    monkeypatch.setattr(farm, "_npu_beklenen", True)  # panelden başlatıldı
    state["active"] = "inactive"  # --collect: çöken birim kaldırıldı
    info = asyncio.run(farm._npu_info())
    assert info["durum"] == "hata" and "unexpectedly" in info["hata"]
    asyncio.run(farm._npu_stop())
    assert asyncio.run(farm._npu_info())["durum"] == "kapali"


def test_warm_records_error_unless_stopped(monkeypatch):
    async def bad(*a, **k):
        raise httpx.ConnectError("x")

    monkeypatch.setattr(farm, "_swap", bad)
    farm._loading.add("standart")
    asyncio.run(farm._warm("standart"))
    assert farm._hatalar.pop("standart") == "ConnectError"
    asyncio.run(farm._warm("standart"))  # _loading'de değil: Durdur ile kesildi
    assert "standart" not in farm._hatalar


def test_log_endpoint(monkeypatch):
    calls = []

    async def ex(*a, timeout=30):
        calls.append((a, timeout))
        return 0, "\n".join(f"line {i}" for i in range(80))

    class R:
        text = "[INFO] <standart> ok\n[INFO] <standart-big> no\n[WARN] starting standart failed\nother"

    async def sw(method, path, **kw):
        assert (method, path) == ("GET", "/logs")
        return R()

    monkeypatch.setattr(farm, "_exec", ex)
    monkeypatch.setattr(farm, "_swap", sw)
    r = client.get("/api/farm/tts-hizli/log").json()["satirlar"]
    assert len(r) == 50 and r[-1] == "line 79"
    assert calls[0] == (("journalctl", "--user", "-u", "farm-tts.service", "-n", "50", "--no-pager", "-o", "cat"), 5)
    client.get("/api/farm/npu/log")
    assert calls[1][0][3] == farm.NPU_UNIT
    assert client.get("/api/farm/standart/log").json()["satirlar"] == ["[INFO] <standart> ok", "[WARN] starting standart failed"]
    assert client.get("/api/farm/x.service/log").status_code == 404 and len(calls) == 2


def test_start_proceeds_when_failed(monkeypatch, swap):
    async def unit(name):
        return ("failed", 0)

    async def ex(*a, timeout=30):
        return 0, "exit-code"

    started = []

    async def start(id_):
        started.append(id_)

    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_exec", ex)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    monkeypatch.setattr(farm, "_gerekli_gb", lambda id_: 1.0)
    monkeypatch.setattr(memory, "bos_gb", lambda: 100.0)
    monkeypatch.setattr(farm, "_bos_gb", lambda: 100.0)
    monkeypatch.setattr(farm, "_start", start)
    assert client.post("/api/farm/stt/start").status_code == 200 and started == ["stt"]


# --- 5. boşta durdurma ---

@pytest.mark.parametrize("last,busy,minutes,want", [
    (0, False, 10, True), (0, None, 10, False), (0, True, 10, False), (0, False, 0, False), (500, False, 10, False),
])
def test_should_unload(last, busy, minutes, want):
    assert idle.should_unload(last, busy, 1000, minutes) is want


def test_idle_check_once(monkeypatch, procs):
    old = datetime.now() - timedelta(hours=2)
    procs += [_proc("bos.gguf", started=old), _proc("bilinmez.gguf", started=old),
              _proc("mesgul.gguf", started=old), _proc("sohbet.gguf", started=old)]
    activity = {"bos.gguf": False, "bilinmez.gguf": None, "mesgul.gguf": True, "sohbet.gguf": False}
    stopped = []

    async def busy(p):
        return activity[p.model_name]

    async def unload(name):
        stopped.append(name)
        return True

    monkeypatch.setattr(idle, "_busy", busy)
    monkeypatch.setattr(process_manager, "unload_model", unload)
    for k in list(idle._son):
        idle._son.pop(k)
    assert asyncio.run(idle.check_once()) == []  # varsayılan 0: kapalı
    user_settings.update({"idle_unload_minutes": 30}, farm.PRESETS)
    t = datetime.now().timestamp()
    assert asyncio.run(idle.check_once(t)) == [] and not stopped  # ilk görüş: süre şimdi başlar
    idle._son["sohbet.gguf"] = t + 25 * 60  # panelden sohbet
    assert asyncio.run(idle.check_once(t + 31 * 60)) == ["bos.gguf"] and stopped == ["bos.gguf"]


def test_idle_busy_from_slots(monkeypatch):
    replies = iter([[{"id": 0, "id_task": 1, "is_processing": False}],
                    [{"id": 0, "id_task": 1, "is_processing": False}],
                    [{"id": 0, "id_task": 2, "is_processing": False}]])

    class C:
        def __init__(self, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def get(self, url):
            assert url.endswith(":9001/slots")
            return NS(status_code=200, json=lambda: next(replies))

    monkeypatch.setattr(idle.httpx, "AsyncClient", C)
    p = _proc("slots.gguf")
    idle._imza.pop("slots.gguf", None)
    assert [asyncio.run(idle._busy(p)) for _ in range(3)] == [False, False, True]

    class Bad(C):
        async def get(self, url):
            return NS(status_code=404, json=lambda: {"error": "x"})

    monkeypatch.setattr(idle.httpx, "AsyncClient", Bad)
    assert asyncio.run(idle._busy(p)) is None


# --- 6. başlangıç düzeni ---

def test_startup_preset(monkeypatch, swap, procs):
    called = []

    async def preset(ad):
        called.append(ad)

    async def unit(name):
        return ("inactive", 0)

    swap_up = []

    async def sw(method, path, **kw):
        if not swap_up:
            raise httpx.ConnectError("down")
        return httpx.Response(200, request=httpx.Request("GET", "http://x"))

    monkeypatch.setattr(farm, "preset", preset)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_swap", sw)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    assert asyncio.run(farm.apply_startup_preset()) is None and not called  # varsayılan: yok
    user_settings.update({"startup_preset": "gunluk"}, farm.PRESETS)
    assert asyncio.run(farm.apply_startup_preset()) == "skipped" and not called  # llama-swap kapalı
    swap_up.append(1)
    swap["standart"] = "ready"
    assert asyncio.run(farm.apply_startup_preset()) == "skipped" and not called
    swap.clear()
    procs.append(_proc("m.gguf"))
    assert asyncio.run(farm.apply_startup_preset()) == "skipped" and not called
    procs.clear()
    assert asyncio.run(farm.apply_startup_preset()) == "gunluk" and called == ["gunluk"]


# --- 7. deneme kutuları ---

@pytest.fixture
def upstream(monkeypatch):
    """httpx.AsyncClient sahte: gönderilen istekleri kaydeder."""
    sent = []

    class C:
        def __init__(self, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def post(self, url, **kw):
            sent.append((url, kw))
            if "speech" in url:
                return httpx.Response(200, content=b"RIFF", headers={"content-type": "audio/wav"})
            if "inference" in url:
                return httpx.Response(200, json={"text": " merhaba "})
            return httpx.Response(200, json={"choices": [{"message": {"content": "metin"}}]})

    monkeypatch.setattr(farm.httpx, "AsyncClient", C)
    return sent


def test_try_not_running_409_never_calls(upstream, swap, monkeypatch):
    async def unit(name):
        return ("inactive", 0)

    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    swap["ocr"] = "starting"
    img = {"file": ("a.png", b"x", "image/png")}
    assert client.post("/api/farm/ocr/try", files=img).status_code == 409
    assert client.post("/api/farm/stt/try", files={"file": ("a.wav", b"x", "audio/wav")}).status_code == 409
    assert client.post("/api/farm/tts-hizli/try", data={"text": "x"}).status_code == 409
    assert client.post("/api/farm/standart/try", data={"text": "x"}).status_code == 404
    assert upstream == []


def test_try_limits_and_proxy(upstream, swap, monkeypatch):
    async def unit(name):
        return ("active", 1)

    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: 1)
    monkeypatch.setattr(farm, "DENE_SINIR", 10)
    swap["ocr"] = "ready"
    assert client.post("/api/farm/ocr/try", files={"file": ("a.png", b"x" * 11, "image/png")}).status_code == 413
    assert client.post("/api/farm/ocr/try", files={"file": ("a.txt", b"x", "text/plain")}).status_code == 400
    assert client.post("/api/farm/tts-hizli/try", data={"text": "  "}).status_code == 400
    assert upstream == []
    r = client.post("/api/farm/ocr/try", files={"file": ("a.png", b"img", "image/png")})
    assert r.json() == {"text": "metin"} and upstream[-1][1]["json"]["model"] == "ocr"
    assert upstream[-1][1]["json"]["messages"][0]["content"][0]["image_url"]["url"] == "data:image/png;base64,aW1n"
    r = client.post("/api/farm/stt/try", files={"file": ("a.wav", b"wav", "audio/wav")})
    assert r.json() == {"text": "merhaba"} and upstream[-1][0] == f"http://127.0.0.1:{farm.STT_PORT}/inference"
    r = client.post("/api/farm/tts-hizli/try", data={"text": "selam"}, headers={"X-Lang": "tr"})
    assert r.content == b"RIFF" and r.headers["content-type"] == "audio/wav"
    assert upstream[-1][1]["json"] == {"input": "selam", "lang": "tr"}


def test_definitions_try_validation(tmp_path):
    d = json.load(open(farm.DEFAULTS_FILE))
    d["items"][0]["try"] = {"kind": "tts", "url": "http://x"}  # model kartında tts olmaz
    p = tmp_path / "defs.json"
    p.write_text(json.dumps(d))
    defs, err = farm.load_definitions(str(p))
    assert err and "try.kind" in err and defs["items"][0].get("try") is None


# --- 1.0.10 düzeltmeleri ---

def test_settings_deep_nested_json_falls_back():
    os.makedirs(os.path.dirname(user_settings.FILE))
    open(user_settings.FILE, "w").write("[" * 100000)
    assert user_settings.load() == user_settings.DEFAULTS
    assert client.get("/api/settings").status_code == 200  # dil ara katmanı da ayarı okur


def test_settings_write_error_clean():
    os.makedirs(user_settings.FILE)  # settings.json bir klasör
    r = client.put("/api/settings", json={"memory_margin_gb": 4}, headers={"X-Lang": "tr"})
    assert r.status_code == 500 and r.json()["detail"].startswith("Ayarlar kaydedilemedi")
    assert not os.path.exists(user_settings.FILE + ".tmp")


def test_try_checks_before_body(upstream, swap, monkeypatch):
    def parsed(self, **k):
        raise AssertionError("gövde ayrıştırıldı")

    monkeypatch.setattr(farm.Request, "form", parsed)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    swap["ocr"] = "ready"
    big = {"content-length": str(farm.DENE_SINIR + farm.DENE_EK + 1)}
    assert client.post("/api/farm/standart/try", content=b"x", headers=big).status_code == 404
    assert client.post("/api/farm/stt/try", content=b"x", headers=big).status_code == 409
    assert client.post("/api/farm/ocr/try", content=b"x", headers=big).status_code == 413
    assert client.post("/api/farm/ocr/try", content=iter([b"x"])).status_code == 411  # chunked: uzunluk yok
    assert client.post("/api/farm/ocr/try", content=b"x", headers={"content-length": "1x"}).status_code == 400
    assert upstream == []


def test_idle_slot_without_activity_fields_is_unknown(monkeypatch):
    class C:
        def __init__(self, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def get(self, url):
            return NS(status_code=200, json=lambda: [{"id": 0}])

    monkeypatch.setattr(idle.httpx, "AsyncClient", C)
    assert asyncio.run(idle._busy(_proc("bilinmez.gguf"))) is None


def test_connect_host_is_validated(procs, swap, monkeypatch):
    from app.api import chat
    procs.append(_proc("m.gguf", port=9005))
    monkeypatch.setattr(farm.settings, "LLAMA_SERVER_HOST", "0.0.0.0")

    def url(host):
        return asyncio.run(chat.connect_info(NS(url=NS(hostname=host))))[0]["base_url"]

    assert url("evil$(x)") == url("a/b") == url("") == "http://127.0.0.1:9005/v1"
    assert url("192.168.1.5") == "http://192.168.1.5:9005/v1"
    assert url("fe80::1") == "http://[fe80::1]:9005/v1"
