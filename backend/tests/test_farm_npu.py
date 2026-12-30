import json

import pytest

from app.api import farm
from test_farm import client, client_en

LIST = json.dumps({"models": [
    {"name": "gemma4-it:e4b", "footprint": 5.1}, {"name": "d3:edge", "footprint": 0.58}]})


@pytest.fixture
def npu(monkeypatch, tmp_path):
    st = {"unit": "inactive", "free": 40.0, "exec": []}

    async def exec_(*a, **k):
        st["exec"].append(a)
        return 0, LIST if "list" in a else ""

    async def unit(name):
        return st["unit"], 0

    async def ready():
        return True

    monkeypatch.setattr(farm, "_npu_cache", None)
    monkeypatch.setattr(farm, "NPU_JSON", str(tmp_path / "npu.json"))
    monkeypatch.setattr(farm, "NPU_DEVICE", str(tmp_path))
    monkeypatch.setattr(farm, "_flm", lambda: "/x/flm")
    monkeypatch.setattr(farm, "_exec", exec_)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_npu_ready", ready)
    monkeypatch.setattr(farm, "_bos_gb", lambda: st["free"])
    return st


def test_status_flm_missing(npu, monkeypatch):
    monkeypatch.setattr(farm, "_flm", lambda: None)
    info = client_en.get("/api/farm/status").json()["npu"]
    assert info["uygun"] is False and "flm" in info["neden"] and info["modeller"] == []
    assert client_en.post("/api/farm/npu/start").status_code == 409


def test_status_installed_list(npu):
    info = client_en.get("/api/farm/status").json()["npu"]
    assert info["modeller"] == ["gemma4-it:e4b", "d3:edge"]
    assert info["model"] == "gemma4-it:e4b" and info["durum"] == "kapali"
    assert info["adres"] == "http://127.0.0.1:52625/v1"


def test_status_no_model(npu, monkeypatch):
    async def exec_(*a, **k):
        return 0, json.dumps({"models": []})

    monkeypatch.setattr(farm, "_exec", exec_)
    assert client_en.get("/api/farm/status").json()["npu"]["model"] is None
    assert client_en.post("/api/farm/npu/start").status_code == 409


def test_running_slice_in_memory_bar(npu):
    npu["unit"] = "active"
    data = client_en.get("/api/farm/status").json()
    assert data["npu"]["durum"] == "acik"
    if data["bellek"].get("dilimler"):
        assert {"id": "npu", "ad": "NPU model", "gb": 5.1} in data["bellek"]["dilimler"]


def test_start_refused_when_memory_short(npu):
    npu["free"] = 10.0  # 5.1 gb gerekir, 8 gb pay
    r = client_en.post("/api/farm/npu/start")
    assert r.status_code == 409 and "Not enough memory" in r.json()["detail"]
    assert not any(a[0] == "systemd-run" for a in npu["exec"])


def test_start_command(npu, monkeypatch):
    monkeypatch.setattr(farm.settings, "FLM_CORS_ORIGINS", "")
    assert client.post("/api/farm/npu/start").status_code == 200
    assert npu["exec"][-1] == (
        "systemd-run", "--user", "--unit", "model-farm-npu", "--collect", "-p", "MemoryMax=10G",
        "/x/flm", "serve", "gemma4-it:e4b", "--host", "127.0.0.1", "--port", "52625")


def test_start_allows_proxy_origin(npu, monkeypatch):
    monkeypatch.setattr(farm.settings, "FLM_CORS_ORIGINS", "http://192.0.2.1:52625")
    assert client.post("/api/farm/npu/start").status_code == 200
    assert npu["exec"][-1][-2:] == ("--cors-origins", "http://192.0.2.1:52625")


def test_stop(npu):
    npu["unit"] = "active"
    assert client.post("/api/farm/npu/stop").status_code == 200
    assert npu["exec"][-1] == ("systemctl", "--user", "stop", "model-farm-npu.service")


def test_select_model(npu):
    assert client.post("/api/farm/npu/model", json={"model": "d3:edge"}).status_code == 200
    assert client_en.get("/api/farm/status").json()["npu"]["model"] == "d3:edge"
    assert client.post("/api/farm/npu/model", json={"model": "yok"}).status_code == 400


def test_select_refused_while_running(npu):
    npu["unit"] = "active"
    r = client_en.post("/api/farm/npu/model", json={"model": "d3:edge"})
    assert r.status_code == 409 and "Stop" in r.json()["detail"]


def test_kapat_stops_npu(npu, monkeypatch):
    async def noop(i):
        pass

    monkeypatch.setattr(farm, "_stop", noop)
    monkeypatch.setattr(farm, "_start", noop)
    monkeypatch.setattr(farm.process_manager, "get_all_processes", lambda: [])
    npu["unit"] = "active"
    assert client.post("/api/farm/preset/kapat").status_code == 200
    assert ("systemctl", "--user", "stop", "model-farm-npu.service") in npu["exec"]
    npu["exec"].clear()
    assert client.post("/api/farm/preset/medya").status_code == 200
    assert ("systemctl", "--user", "stop", "model-farm-npu.service") not in npu["exec"]


def _npu_status():
    return client_en.get("/api/farm/status").json()["npu"]


def test_failed_unit_reset_then_start(npu):
    npu["unit"] = "failed"
    assert _npu_status()["durum"] == "hata"
    assert client.post("/api/farm/npu/model", json={"model": "d3:edge"}).status_code == 200
    assert client.post("/api/farm/npu/start").status_code == 200
    cmds = [a[0] if a[0] == "systemd-run" else a[2] for a in npu["exec"] if "list" not in a]
    assert cmds[-2:] == ["reset-failed", "systemd-run"]


def test_non_string_model_in_json(npu):
    for bad in ([1], {"a": 1}, 5):
        open(farm.NPU_JSON, "w").write(json.dumps({"model": bad}))
        farm._npu_cache = None
        assert _npu_status()["model"] == "gemma4-it:e4b"


@pytest.mark.parametrize("fp", [None, "x", -1, 0, float("nan")])
def test_bad_footprint_refuses_start(npu, monkeypatch, fp):
    async def exec_(*a, **k):
        npu["exec"].append(a)
        return 0, json.dumps({"models": [{"name": "m:1", "footprint": fp}]}).replace("NaN", "NaN")

    monkeypatch.setattr(farm, "_exec", exec_)
    assert _npu_status()["modeller"] == ["m:1"]
    r = client_en.post("/api/farm/npu/start")
    assert r.status_code == 409 and "unknown" in r.json()["detail"]
    assert not any(a[0] == "systemd-run" for a in npu["exec"])


@pytest.mark.parametrize("rc,out", [(1, ""), (0, "not json"), (0, "[]")])
def test_list_failure_is_unavailable(npu, monkeypatch, rc, out):
    async def exec_(*a, **k):
        return rc, out

    monkeypatch.setattr(farm, "_exec", exec_)
    info = _npu_status()
    assert info["uygun"] is False and "could not list" in info["neden"]


def test_list_cached_and_invalidated(npu):
    _npu_status()
    _npu_status()
    assert sum("list" in a for a in npu["exec"]) == 1
    client.post("/api/farm/npu/model", json={"model": "d3:edge"})
    _npu_status()
    assert sum("list" in a for a in npu["exec"]) == 2


def test_deactivating_is_busy(npu):
    npu["unit"] = "deactivating"
    assert _npu_status()["durum"] != "kapali"
    r = client_en.post("/api/farm/npu/start")
    assert r.status_code == 409 and "stopping" in r.json()["detail"]
    assert not any(a[0] == "systemd-run" for a in npu["exec"])


def test_simultaneous_starts_launch_once(npu, monkeypatch):
    import asyncio
    import httpx

    orig = farm._exec

    async def exec_(*a, **k):
        if a[0] == "systemd-run":
            await asyncio.sleep(0.05)
            npu["unit"] = "activating"
        return await orig(*a, **k)

    monkeypatch.setattr(farm, "_exec", exec_)

    async def go():
        t = httpx.ASGITransport(app=farm_app)
        async with httpx.AsyncClient(transport=t, base_url="http://localhost") as c:
            return await asyncio.gather(c.post("/api/farm/npu/start"), c.post("/api/farm/npu/start"))

    from app.main import app as farm_app
    rs = asyncio.run(go())
    assert [r.status_code for r in rs] == [200, 200]
    assert sum(a[0] == "systemd-run" for a in npu["exec"]) == 1
