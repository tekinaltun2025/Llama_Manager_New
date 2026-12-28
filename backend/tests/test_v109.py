"""1.0.9: ortak bellek denetimi, sohbet hedefleri, Runner systemd birimleri, Çiftlik tanım dosyası.
Gerçek süreç/systemd çağrısı yok: hepsi sahte."""
import asyncio
import json
import os
from datetime import datetime
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app.api import farm
from app.main import app
from app.models.schemas import ActiveModelProcess, LlamaServerParams, ModelStatus
from app.services import memory
from app.services import process_manager as pm_mod
from app.services.process_manager import ProcessManager, process_manager


async def local_app(scope, receive, send):
    await app(dict(scope, client=("127.0.0.1", 50000)), receive, send)


client = TestClient(local_app, base_url="http://localhost")


@pytest.fixture
def pm(tmp_path, monkeypatch):
    """Geçici model dizinli, gerçek komut çalıştırmayan süreç yöneticisi."""
    (tmp_path / "m.gguf").write_bytes(b"x" * 1000)
    monkeypatch.setattr(pm_mod.settings, "MODELS_DIR", str(tmp_path))
    p = ProcessManager()
    monkeypatch.setattr(p, "_server_help_text", lambda: "", raising=False)
    monkeypatch.setattr(pm_mod, "_server_help_text", lambda *a: "", raising=False)
    monkeypatch.setattr(p, "_port_is_free", lambda port: True, raising=False)
    calls = []

    async def fake_exec(*args, timeout=30):
        calls.append(args)
        if args[:4] == ("systemctl", "--user", "show", "-p"):
            return 0, "4242\n"
        return 0, ""

    async def no_watch(name):
        pass

    monkeypatch.setattr(pm_mod, "_exec", fake_exec)
    monkeypatch.setattr(pm_mod, "_systemd", lambda: True)
    monkeypatch.setattr(pm_mod, "_systemd_run_help", lambda: "  --expand-environment=BOOL\n")
    monkeypatch.setattr(p, "_watch_unit", no_watch)
    monkeypatch.setattr(memory, "bos_gb", lambda: 100.0)
    p.calls = calls
    return p


# --- ortak bellek denetimi ---

def test_memory_kontrol_409_message():
    with pytest.raises(Exception) as e:
        memory.kontrol(20.0, 25.0)
    assert e.value.status_code == 409 and "need ~21.5 GB, free 26.8 GB" in e.value.detail
    memory.kontrol(10.0, 25.0)  # sığar: hata yok


def test_runner_load_409_and_force(pm, monkeypatch):
    monkeypatch.setattr(process_manager, "load_model", pm.load_model)
    monkeypatch.setattr(memory, "bos_gb", lambda: 8.0)  # pay (8 GB) düşünce yer yok
    r = client.post("/api/runner/load", json={"model_name": "m.gguf", "params": {}})
    assert r.status_code == 409 and "Not enough memory" in r.json()["detail"] and not pm.calls
    r = client.post("/api/runner/load", json={"model_name": "m.gguf", "params": {}, "force": True})
    assert r.status_code == 200 and r.json()["unit"] == "llama-runner-9001"


def test_arena_autoload_409(pm, monkeypatch):
    monkeypatch.setattr(process_manager, "load_model", pm.load_model)
    monkeypatch.setattr(process_manager, "get_process_by_model", lambda m: None)
    monkeypatch.setattr(memory, "bos_gb", lambda: 8.0)

    async def ready(source, model):
        return "http://x"

    monkeypatch.setattr(farm, "chat_url", ready)
    r = client.post("/api/arena/compare", json={"model_a": "m.gguf", "model_b": "standart", "source_b": "farm", "prompt": "hi", "auto_load": True})
    assert r.status_code == 409 and "Not enough memory" in r.json()["detail"]


# --- sohbet hedefleri ve vekil ---

@pytest.fixture
def farm_state(monkeypatch):
    state = {"swap": {"standart": "ready", "flash-next": "starting", "ocr": "ready"}, "npu": None}

    async def running():
        return dict(state["swap"])

    async def npu_model():
        return state["npu"]

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_npu_model", npu_model)
    monkeypatch.setattr(process_manager, "get_all_processes", lambda: [
        NS(model_name="r.gguf", status=ModelStatus.RUNNING), NS(model_name="y.gguf", status=ModelStatus.LOADING)])
    return state


def test_chat_targets(farm_state):
    ids = [t["id"] for t in client.get("/api/chat/targets").json()]
    assert ids == ["runner:r.gguf", "farm:standart"]  # yükleniyor olanlar ve ocr yok
    farm_state["npu"] = "gemma4-it:e4b"
    t = client.get("/api/chat/targets").json()
    assert t[-1]["id"] == "npu:gemma4-it:e4b" and t[-1]["source"] == "npu"
    assert t[1]["label"] == "Main model"


def test_chat_proxy_refuses_not_ready_farm(farm_state, monkeypatch):
    def no_http(*a, **k):
        raise AssertionError("llama-swap'a istek gitmemeli")

    monkeypatch.setattr("httpx.AsyncClient", no_http)
    for model in ("flash-next", "ocr", "yok"):
        r = client.post("/api/chat", json={"model_name": model, "source": "farm", "prompt": "hi", "stream": False})
        assert r.status_code == 409, model
    r = client.post("/api/chat", json={"model_name": "x", "source": "npu", "prompt": "hi", "stream": False})
    assert r.status_code == 409


# --- Runner systemd birimleri ---

def test_runner_start_builds_systemd_run(pm, tmp_path):
    import asyncio
    info = asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    cmd = pm.calls[0]
    log = str(tmp_path / ".logs" / "m.gguf_9001.log")
    assert cmd[:6] == ("systemd-run", "--user", "--collect", "--unit", "llama-runner-9001", "--expand-environment=no")
    assert cmd[6] == f"--working-directory={os.getcwd()}" and cmd[7:9] == ("-p", "MemoryMax=5G")
    assert cmd[9:13] == ("-p", f"StandardOutput=truncate:{log}", "-p", f"StandardError=truncate:{log}")
    assert "-m" in cmd and cmd[cmd.index("-m") + 1] == str(tmp_path / "m.gguf")
    assert info.unit == "llama-runner-9001" and info.pid == 4242
    saved = json.loads((tmp_path / ".runner-units.json").read_text())
    assert saved["llama-runner-9001"]["model_name"] == "m.gguf" and "pid" not in saved["llama-runner-9001"]
    asyncio.run(pm.unload_model("m.gguf"))
    assert pm.calls[-1] == ("systemctl", "--user", "stop", "llama-runner-9001")
    assert json.loads((tmp_path / ".runner-units.json").read_text()) == {}


def test_runner_falls_back_without_systemd(pm, monkeypatch):
    import asyncio
    monkeypatch.setattr(pm_mod, "_systemd", lambda: False)
    started = []

    async def fake_spawn(*args, **kw):
        started.append(args)
        raise RuntimeError("stop here")

    monkeypatch.setattr(pm_mod.asyncio, "create_subprocess_exec", fake_spawn)
    with pytest.raises(RuntimeError):
        asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    assert started and started[0][0] != "systemd-run" and not pm.calls


def test_rediscovery_from_json_and_units(pm, tmp_path, monkeypatch):
    import asyncio
    params = LlamaServerParams(n_ctx=8192)
    entry = ActiveModelProcess(model_name="m.gguf", model_path=str(tmp_path / "m.gguf"), pid=1, port=9003,
                               status=ModelStatus.RUNNING, started_at=datetime(2026, 1, 1), log_file="",
                               params=params, unit="llama-runner-9003")
    gone = dict(entry.model_dump(mode="json", exclude={"pid", "status"}), model_name="old.gguf", unit="llama-runner-9009")
    (tmp_path / ".runner-units.json").write_text(json.dumps({
        "llama-runner-9003": entry.model_dump(mode="json", exclude={"pid", "status"}), "llama-runner-9009": gone}))

    async def fake_exec(*args, timeout=30):
        pm.calls.append(args)
        if "list-units" in args:
            return 0, "llama-runner-9003.service loaded active running /usr/bin/llama-server\n"
        if "MainPID" in args:
            return 0, "777\n"
        return 0, ""

    monkeypatch.setattr(pm_mod, "_exec", fake_exec)
    assert asyncio.run(pm.adopt_units()) == ["m.gguf"]
    p = pm.active_processes["m.gguf"]
    assert (p.unit, p.port, p.pid, p.params.n_ctx) == ("llama-runner-9003", 9003, 777, 8192)
    assert 9003 in pm._used_ports
    assert list(json.loads((tmp_path / ".runner-units.json").read_text())) == ["llama-runner-9003"]  # ölü kayıt silindi


def test_kapat_preset_skips_runner_units(monkeypatch):
    async def noop(*a):
        pass

    unloaded = []

    async def unload(name):
        unloaded.append(name)
        return True

    monkeypatch.setattr(farm, "_stop", noop)
    monkeypatch.setattr(farm, "_npu_stop", noop)
    monkeypatch.setattr(farm.process_manager, "get_all_processes", lambda: [
        NS(model_name="unit.gguf", unit="llama-runner-9001"), NS(model_name="eski.gguf", unit=None)])
    monkeypatch.setattr(farm.process_manager, "unload_model", unload)
    assert client.post("/api/farm/preset/kapat").status_code == 200
    assert unloaded == ["eski.gguf"]


def test_shutdown_keeps_runner_units(monkeypatch):
    async def none():
        return []

    unloaded = []

    async def unload(name):
        unloaded.append(name)

    mk = lambda n, u: ActiveModelProcess(model_name=n, model_path=n, pid=1, port=9001, status=ModelStatus.RUNNING,
                                         started_at=datetime.now(), log_file="", params=LlamaServerParams(), unit=u)
    monkeypatch.setattr(process_manager, "adopt_units", none)
    monkeypatch.setattr(process_manager, "adopt_existing", none)
    monkeypatch.setattr(process_manager, "unload_model", unload)
    monkeypatch.setattr(process_manager, "active_processes", {"a": mk("a", "llama-runner-9001"), "b": mk("b", None)})
    with TestClient(app):
        pass
    assert unloaded == ["b"]


# --- Çiftlik tanım dosyası ---

def test_definitions_default_matches_builtin():
    d, hata = farm.load_definitions("")
    assert hata is None and [i["id"] for i in d["items"]] == list(farm.ITEMS)
    assert farm.PRESETS["kapat"][-1] == ("stop", "tts-hizli") and farm.TUMUNU_KAPAT == {"kapat"}


def test_definitions_valid_file(tmp_path):
    d, _ = farm.load_definitions("")
    d["items"] = [i for i in d["items"] if i["id"] != "comfyui"]
    d["presets"] = [{"id": "x", "name": {"en": "X", "tr": "X"}, "note": {"en": "n", "tr": "n"}, "steps": [["start", "standart"]]}]
    d["farm_config"] = "~/farm.yaml"
    f = tmp_path / "defs.json"
    f.write_text(json.dumps(d))
    got, hata = farm.load_definitions(str(f))
    assert hata is None and "comfyui" not in [i["id"] for i in got["items"]]
    assert not got["farm_config"].startswith("~")


@pytest.mark.parametrize("bozuk", ["{not json", json.dumps({"items": []}), "missing"])
def test_definitions_invalid_file_falls_back(tmp_path, bozuk):
    f = tmp_path / "defs.json"
    if bozuk != "missing":
        f.write_text(bozuk)
    got, hata = farm.load_definitions(str(f))
    assert hata and str(f) in hata and [i["id"] for i in got["items"]] == list(farm.ITEMS)


def test_definitions_bad_step_reason(tmp_path):
    d, _ = farm.load_definitions("")
    d["presets"][0]["steps"] = [["start", "nope"]]
    f = tmp_path / "defs.json"
    f.write_text(json.dumps(d))
    _, hata = farm.load_definitions(str(f))
    assert "presets[0].steps" in hata


def test_status_exposes_definition_error(monkeypatch):
    monkeypatch.setattr(farm, "DEFS_HATA", "/x.json: bad")

    async def none():
        return {}

    async def unit(name):
        return ("inactive", 0)

    async def info():
        return {"ad": "NPU model", "bellek_gb": None}

    monkeypatch.setattr(farm, "_swap_running", none)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_npu_info", info)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *a: [])
    b = client.get("/api/farm/status").json()
    assert b["tanim_hatasi"].endswith("/x.json: bad") and [p["ad"] for p in b["duzenler"]][:1] == ["gunluk"]


# --- 1.0.9 hata düzeltmeleri ---

def test_load_reuses_loading_entry(pm):
    first = asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    n = len(pm.calls)
    assert asyncio.run(pm.load_model("m.gguf", LlamaServerParams())) is first and len(pm.calls) == n


def test_load_stops_failed_unit_before_restart(pm):
    asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    pm.active_processes["m.gguf"].status = ModelStatus.FAILED
    info = asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    stops = [c for c in pm.calls if c[:3] == ("systemctl", "--user", "stop")]
    assert stops == [("systemctl", "--user", "stop", "llama-runner-9001")] and info.status == ModelStatus.LOADING


def test_watch_unit_stays_loading_then_stops_on_timeout(tmp_path, monkeypatch):
    monkeypatch.setattr(pm_mod.settings, "MODELS_DIR", str(tmp_path))
    p = ProcessManager()
    calls, seen = [], []

    async def fake_exec(*args, timeout=30):
        calls.append(args)
        return 0, ""

    async def fast_sleep(_):
        seen.append(p.active_processes["m"].status if "m" in p.active_processes else None)
        if calls:  # durdurulduktan sonra süreç biter
            alive[0] = False

    alive = [True]
    monkeypatch.setattr(pm_mod, "_exec", fake_exec)
    monkeypatch.setattr(pm_mod, "UNIT_READY_TIMEOUT", 5)
    monkeypatch.setattr(pm_mod.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr(pm_mod.psutil, "pid_exists", lambda pid: alive[0])
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: (_ for _ in ()).throw(OSError("sağlık yok")))
    p.active_processes["m"] = ActiveModelProcess(
        model_name="m", model_path="m", pid=55, port=9001, status=ModelStatus.LOADING,
        started_at=datetime.now(), log_file="", params=LlamaServerParams(), unit="llama-runner-9001")
    asyncio.run(p._watch_unit("m"))
    assert set(seen[:5]) == {ModelStatus.LOADING}  # birim yaşarken FAILED denmez
    assert calls == [("systemctl", "--user", "stop", "llama-runner-9001")] and "m" not in p.active_processes


def _units_exec(pm, units, pids):
    async def fake_exec(*args, timeout=30):
        pm.calls.append(args)
        if "list-units" in args:
            return 0, "".join(f"{u}.service loaded active running x\n" for u in units)
        if "MainPID" in args:
            return 0, f"{pids[args[-1]]}\n"
        return 0, ""
    return fake_exec


def test_rediscovery_lists_two_units_of_same_model(pm, tmp_path, monkeypatch):
    rec = lambda port: ActiveModelProcess(model_name="m.gguf", model_path="m", pid=1, port=port, status=ModelStatus.RUNNING,
                                          started_at=datetime(2026, 1, 1), log_file="", params=LlamaServerParams(),
                                          unit=f"llama-runner-{port}").model_dump(mode="json", exclude={"pid", "status"})
    (tmp_path / ".runner-units.json").write_text(json.dumps({"llama-runner-9001": rec(9001), "llama-runner-9002": rec(9002)}))
    monkeypatch.setattr(pm_mod, "_exec", _units_exec(pm, ["llama-runner-9001", "llama-runner-9002"],
                                                     {"MainPID": 0, "llama-runner-9001": 11, "llama-runner-9002": 12}))
    assert asyncio.run(pm.adopt_units()) == ["m.gguf", "m.gguf :9002"]
    saved = json.loads((tmp_path / ".runner-units.json").read_text())
    assert [v["model_name"] for v in saved.values()] == ["m.gguf", "m.gguf"]  # ek yalnızca listede
    asyncio.run(pm.unload_model("m.gguf :9002"))
    assert pm.calls[-1] == ("systemctl", "--user", "stop", "llama-runner-9002")


def test_rediscovery_without_registry_uses_default_params(pm, tmp_path, monkeypatch):
    (tmp_path / ".runner-units.json").write_text("{bozuk")
    monkeypatch.setattr(pm_mod, "_exec", _units_exec(pm, ["llama-runner-9005"], {"llama-runner-9005": 99999999}))
    assert asyncio.run(pm.adopt_units()) == ["llama-runner-9005"]
    p = pm.active_processes["llama-runner-9005"]
    assert (p.port, p.status, p.unit) == (9005, ModelStatus.LOADING, "llama-runner-9005")
    assert "9005" not in (tmp_path / ".runner-units.json").read_text()  # tahmini ayar gerçek diye kaydedilmez


def test_concurrent_loads_get_distinct_ports_and_one_unit_per_model(pm, tmp_path):
    (tmp_path / "n.gguf").write_bytes(b"x")

    async def go():
        return await asyncio.gather(pm.load_model("m.gguf", LlamaServerParams()), pm.load_model("m.gguf", LlamaServerParams()),
                                    pm.load_model("n.gguf", LlamaServerParams()))
    a, a2, b = asyncio.run(go())
    runs = [c[4] for c in pm.calls if c[0] == "systemd-run"]
    assert a is a2 and sorted(runs) == ["llama-runner-9001", "llama-runner-9002"] and a.port != b.port


def test_falls_back_when_user_bus_unreachable(pm, monkeypatch):
    async def fake_exec(*args, timeout=30):
        pm.calls.append(args)
        return 1, ""  # systemd-run ve show-environment başarısız

    spawned = []

    async def fake_spawn(*args, **kw):
        spawned.append(args)
        return NS(pid=321, returncode=None)

    monkeypatch.setattr(pm_mod, "_exec", fake_exec)
    monkeypatch.setattr(pm_mod.asyncio, "create_subprocess_exec", fake_spawn)
    monkeypatch.setattr(pm, "_health_check_process", lambda *a: asyncio.sleep(0))
    info = asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    assert spawned and info.unit is None and info.pid == 321


def test_memorymax_includes_context_allowance_and_mmproj(pm, tmp_path):
    with open(tmp_path / "m.gguf", "wb") as f:
        f.truncate(int(4.5 * 1024**3))  # seyrek dosya: diskte yer tutmaz
    with open(tmp_path / "proj.gguf", "wb") as f:
        f.truncate(int(1.0 * 1024**3))
    # (4.5 + 1.0) * 1.2 = 6.6 -> 7 + 4 = 11G (pay ve mmproj olmasa 9G olurdu)
    asyncio.run(pm.load_model("m.gguf", LlamaServerParams(mmproj="proj.gguf"), force=True))
    assert "MemoryMax=11G" in pm.calls[0]


def test_dollar_escaped_without_expand_environment(pm, monkeypatch):
    monkeypatch.setattr(pm_mod, "_systemd_run_help", lambda: "")
    asyncio.run(pm.load_model("m.gguf", LlamaServerParams(lora_adapter="a$b")))
    cmd = pm.calls[0]
    assert "--expand-environment=no" not in cmd and "a$$b" in cmd


def test_params_port_is_ignored(pm):
    info = asyncio.run(pm.load_model("m.gguf", LlamaServerParams(port=7777)))
    cmd = pm.calls[0]
    assert cmd[cmd.index("--port") + 1] == "9001" and info.port == 9001 and "7777" not in cmd


def test_arena_checks_farm_before_runner_autoload(pm, monkeypatch, farm_state):
    monkeypatch.setattr(process_manager, "load_model", pm.load_model)
    monkeypatch.setattr(process_manager, "get_process_by_model", lambda m: None)
    r = client.post("/api/arena/compare", json={"model_a": "m.gguf", "model_b": "flash-next", "source_b": "farm", "prompt": "hi"})
    assert r.status_code == 409 and not pm.calls  # Runner modeli boşuna yüklenmedi


@pytest.mark.parametrize("exc,code", [("ConnectError", 502), ("ReadTimeout", 504)])
def test_farm_proxy_upstream_errors(farm_state, monkeypatch, exc, code):
    import httpx

    class Boom:
        def __init__(self, *a, timeout=None, **k):
            assert timeout.connect == 5.0 and timeout.read == 300.0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            pass

        async def post(self, *a, **k):
            raise getattr(httpx, exc)("x")

    monkeypatch.setattr("httpx.AsyncClient", Boom)
    r = client.post("/api/chat", json={"model_name": "standart", "source": "farm", "prompt": "hi", "stream": False})
    assert r.status_code == code and "standart" in r.json()["detail"]


def test_farm_proxy_stream_connect_error(farm_state, monkeypatch):
    import httpx

    class Boom:
        def __init__(self, *a, **k):
            pass

        def build_request(self, *a, **k):
            return None

        async def send(self, *a, **k):
            raise httpx.ConnectError("x")

        async def aclose(self):
            pass

    monkeypatch.setattr("httpx.AsyncClient", Boom)
    r = client.post("/api/chat", json={"model_name": "standart", "source": "farm", "prompt": "hi", "stream": True})
    assert r.status_code == 502


def test_stop_during_start_stops_unit(pm, monkeypatch):
    real = pm_mod._exec

    async def exec_then_stop(*args, timeout=30):
        rc = await real(*args, timeout=timeout)
        if args[0] == "systemd-run":
            pm.active_processes.pop("m.gguf", None)  # Durdur, systemd-run sürerken geldi
        return rc

    monkeypatch.setattr(pm_mod, "_exec", exec_then_stop)
    asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    assert pm.calls[-1] == ("systemctl", "--user", "stop", "llama-runner-9001") and not pm._read_units()


def test_definitions_recursion_error_falls_back(tmp_path):
    f = tmp_path / "deep.json"
    f.write_text("[" * 100000 + "]" * 100000)
    defs, err = farm.load_definitions(str(f))
    assert err and defs["items"] == farm.load_definitions("")[0]["items"]


# --- yol dışına çıkma koruması ---

@pytest.mark.parametrize("name", ["../x.gguf", "/etc/passwd", "a/../../x.gguf"])
def test_bad_model_names_rejected(pm, monkeypatch, name):
    monkeypatch.setattr(process_manager, "load_model", pm.load_model)
    monkeypatch.setattr(process_manager, "preview_command", pm.preview_command)
    for url in ("/api/runner/load", "/api/runner/preview"):
        r = client.post(url, json={"model_name": name, "params": {}})
        assert r.status_code == 400 and "Invalid model name" in r.json()["detail"], url
    assert not pm.calls


def test_nested_and_symlinked_models_load(pm, tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "n.gguf").write_bytes(b"x")
    other = tmp_path.parent / f"{tmp_path.name}-other"
    other.mkdir()
    (other / "real.gguf").write_bytes(b"x")
    (tmp_path / "link.gguf").symlink_to(other / "real.gguf")  # klasör dışını gösteren bağ: yüklenmeli
    a = asyncio.run(pm.load_model("sub/n.gguf", LlamaServerParams()))
    b = asyncio.run(pm.load_model("link.gguf", LlamaServerParams()))
    assert a.model_path == str(tmp_path / "sub" / "n.gguf") and a.log_file.endswith("sub_n.gguf_9001.log")
    assert b.model_path == str(tmp_path / "link.gguf") and b.unit == "llama-runner-9002"


def test_listed_models_pass_name_check(tmp_path, monkeypatch):
    (tmp_path / "a.gguf").write_bytes(b"x")
    (tmp_path / "b.gguf").symlink_to(tmp_path / "a.gguf")
    monkeypatch.setattr(pm_mod.settings, "MODELS_DIR", str(tmp_path))
    names = [m["name"] for m in client.get("/api/models/").json()]
    assert names and all(pm_mod._model_file(n) == str(tmp_path / n) for n in names)


# --- 2. tur düzeltmeleri ---

def _entry(name, port, path, unit=None, pid=0, **params):
    return ActiveModelProcess(model_name=name, model_path=path, pid=pid, port=port, status=ModelStatus.RUNNING,
                              started_at=datetime(2026, 1, 1), log_file="", params=LlamaServerParams(**params), unit=unit)


def test_http_stop_duplicate_and_nested_names(pm, tmp_path, monkeypatch):
    monkeypatch.setattr(process_manager, "unload_model", pm.unload_model)
    pm.active_processes["m.gguf"] = _entry("m.gguf", 9001, str(tmp_path / "m.gguf"), "llama-runner-9001")
    pm.active_processes["m.gguf :9002"] = _entry("m.gguf :9002", 9002, str(tmp_path / "m.gguf"), "llama-runner-9002")
    pm.active_processes["sub/n.gguf"] = _entry("sub/n.gguf", 9003, str(tmp_path / "sub/n.gguf"), "llama-runner-9003")
    assert client.post("/api/runner/unload/m.gguf%20%3A9002").status_code == 200
    assert pm.calls[-1] == ("systemctl", "--user", "stop", "llama-runner-9002") and "m.gguf" in pm.active_processes
    assert client.post("/api/farm/runner/sub%2Fn.gguf/stop").status_code == 200
    assert pm.calls[-1] == ("systemctl", "--user", "stop", "llama-runner-9003")


def test_restart_duplicate_uses_file_name_and_params(pm, tmp_path):
    pm.active_processes["m.gguf :9005"] = _entry("m.gguf :9005", 9005, str(tmp_path / "m.gguf"), "llama-runner-9005", n_ctx=8192)
    info = asyncio.run(pm.restart_model("m.gguf :9005"))
    assert info.model_name == "m.gguf" and info.params.n_ctx == 8192


def test_restart_refused_when_params_unknown(pm, tmp_path, monkeypatch):
    (tmp_path / ".runner-units.json").write_text("{}")
    monkeypatch.setattr(pm_mod, "_exec", _units_exec(pm, ["llama-runner-9005"], {"llama-runner-9005": 99999999}))
    asyncio.run(pm.adopt_units())
    with pytest.raises(Exception) as e:
        asyncio.run(pm.restart_model("llama-runner-9005"))
    assert e.value.status_code == 409 and "llama-runner-9005" in pm.active_processes


def test_adopt_existing_skips_process_of_adopted_unit(pm, tmp_path, monkeypatch):
    import builtins, io
    pm.active_processes["m.gguf"] = _entry("m.gguf", 9007, str(tmp_path / "m.gguf"), "llama-runner-9007", pid=0)
    proc = NS(info={"pid": 555, "cmdline": ["/x/llama-server", "-m", str(tmp_path / "m.gguf"), "--port", "9007"],
                    "create_time": 0, "name": "llama-server"})
    monkeypatch.setattr(pm_mod.psutil, "process_iter", lambda attrs=None: [proc])
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: io.StringIO(
        "0::/user.slice/app.slice/llama-runner-9007.service\n") if p == "/proc/555/cgroup" else real_open(p, *a, **k))
    assert asyncio.run(pm.adopt_existing()) == [] and list(pm.active_processes) == ["m.gguf"]
    assert pm.active_processes["m.gguf"].pid == 555


def test_adopt_existing_starts_watcher(pm, tmp_path, monkeypatch):
    watched = []

    async def watch(name):
        watched.append(name)

    monkeypatch.setattr(pm, "_watch_unit", watch)
    proc = NS(info={"pid": 556, "cmdline": ["/x/llama-server", "-m", str(tmp_path / "m.gguf"), "--port", "9008"],
                    "create_time": 0, "name": "llama-server"})
    monkeypatch.setattr(pm_mod.psutil, "process_iter", lambda attrs=None: [proc])

    async def go():
        names = await pm.adopt_existing()
        await asyncio.sleep(0)
        return names
    assert asyncio.run(go()) == ["m.gguf"] and watched == ["m.gguf"]


def test_unit_kept_when_systemd_run_times_out_but_unit_active(pm, monkeypatch):
    async def fake_exec(*args, timeout=30):
        pm.calls.append(args)
        if args[0] == "systemd-run":
            return 1, ""  # zaman aşımı
        if "is-active" in args:
            return 0, "active\n"
        return (0, "4242\n") if "MainPID" in args else (0, "")

    monkeypatch.setattr(pm_mod, "_exec", fake_exec)
    info = asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    assert info.unit == "llama-runner-9001" and "m.gguf" in pm.active_processes


def test_unit_kept_when_registry_write_fails(pm, monkeypatch):
    def boom(info):
        raise OSError("disk dolu")

    monkeypatch.setattr(pm, "_remember_unit", boom)
    info = asyncio.run(pm.load_model("m.gguf", LlamaServerParams()))
    assert pm.active_processes["m.gguf"] is info and info.pid == 4242


@pytest.mark.parametrize("name", ["", "/etc/x", "a/b", "..", "x..y"])
def test_preset_names_rejected(monkeypatch, tmp_path, name):
    p = ProcessManager.__new__(ProcessManager)
    p.presets, p._presets_dir = {}, str(tmp_path)
    monkeypatch.setattr(process_manager, "save_preset", p.save_preset)
    r = client.post("/api/runner/presets", json={"name": name, "params": {}})
    assert r.status_code == 400 and "Invalid preset name" in r.json()["detail"]
    assert not list(tmp_path.iterdir())
    if name:
        monkeypatch.setattr(process_manager, "delete_preset", p.delete_preset)
        assert client.delete(f"/api/runner/presets/{name.replace('/', '%2F')}").status_code in (400, 404, 405)


def test_fallback_health_check_waits_then_terminates(monkeypatch, tmp_path):
    p = ProcessManager.__new__(ProcessManager)
    p.active_processes, p._used_ports, p._callbacks = {}, set(), []
    p.active_processes["m"] = _entry("m", 9001, "m", pid=7)
    p.active_processes["m"].status = ModelStatus.LOADING
    seen = []

    class Proc:
        returncode = None

        def terminate(self):
            self.returncode = -15

        async def wait(self):
            seen.append(("end", p.active_processes["m"].status))

    class Log:
        async def close(self):
            pass

    async def fast_sleep(_):
        seen.append(p.active_processes["m"].status)

    monkeypatch.setattr(pm_mod, "UNIT_READY_TIMEOUT", 5)
    monkeypatch.setattr(pm_mod.asyncio, "sleep", fast_sleep)
    monkeypatch.setattr("httpx.AsyncClient", lambda *a, **k: (_ for _ in ()).throw(OSError("yok")))
    proc = Proc()
    asyncio.run(p._health_check_process("m", proc, Log()))
    assert seen[:5] == [ModelStatus.LOADING] * 5 and seen[-1] == ("end", ModelStatus.FAILED)
    assert proc.returncode == -15 and "m" not in p.active_processes


def test_adopt_units_lists_transitional_states(pm, tmp_path):
    asyncio.run(pm.adopt_units())
    lu = next(c for c in pm.calls if "list-units" in c)
    assert "--state=active,activating,deactivating,reloading" in lu
