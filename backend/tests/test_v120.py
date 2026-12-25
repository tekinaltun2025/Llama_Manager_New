"""1.0.20: bellekten büyük, uzmanları diskten akan model (DeepSeek) ve bellek bekçisi."""
import asyncio
import json
import os
import subprocess

import pytest

from app.api import farm
from app.services import gufo_models as g
from test_farm import calls, client, mem  # noqa: F401
from test_v114 import BETIK, _dosya, _katalog, gufo  # noqa: F401

GB = 1024**3


@pytest.fixture
def buyuk(tmp_path, gufo, monkeypatch):  # noqa: F811
    """300 GB görünen akışlı model, 119 GB bellekli makine."""
    yol = _dosya(tmp_path / "lm/DS.gguf", 9000)
    _katalog([{"bayt": 9000, "taslak": None, "akis": True}])
    monkeypatch.setattr(g.psutil, "virtual_memory", lambda: type("M", (), {"total": 119 * GB})())
    monkeypatch.setattr(g.os.path, "getsize", lambda y: 300 * GB)
    monkeypatch.setattr(farm.memory, "dosya_bayt", lambda y: 300 * GB)
    gufo["stream_cache_gb"] = 64
    return yol, gufo


def test_streamed_model_listed_by_cache_size(buyuk):
    yol, cfg = buyuk
    [m] = g.listele(cfg)
    assert m["arg"] == ["-m", str(yol), "--stream-experts", "--expert-cache-bytes", str(64 * GB), "--speculative", "off",
                        "-j", "1", "--cache-ram-bytes", str(2 * GB)]
    assert g.listele({**cfg, "stream_cache_gb": 100}) == []  # 124 GB sığmaz
    del cfg["stream_cache_gb"]
    assert g.listele(cfg) == []
    _katalog([{"bayt": 9000, "taslak": None, "akis": False}])
    assert g.listele({**cfg, "stream_cache_gb": 64}) == []  # akışsız büyük model gizli kalır


def test_streamed_model_memory_check(buyuk, calls, monkeypatch):  # noqa: F811
    _, cfg = buyuk
    g.MODELLER[:] = g.listele(cfg)
    monkeypatch.setattr(farm, "_bos_gb", lambda: 119.0)  # makinenin gerçek belleği sonucu değiştirmez
    assert client.post("/api/farm/Default/model", json={"dosya": "DS.gguf"}).status_code == 200
    assert farm._gerekli_gb("Default") == 64 + g.AKIS_EK_GB

    async def acik():
        return {"Default": "ready"}

    monkeypatch.setattr(farm, "_swap_running", acik)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *n: [7])
    monkeypatch.setattr(farm, "_rss_gb", lambda pids: 30.0)
    for bos, kod in ((59.0, 409), (60.0, 200)):  # 82 + 8 pay = 90
        monkeypatch.setattr(farm, "_bos_gb", lambda: bos)
        assert client.post("/api/farm/Default/model", json={"dosya": "DS.gguf"}).status_code == kod


def test_old_catalog_without_stream_field_is_refreshed(gufo, monkeypatch):  # noqa: F811
    _katalog([{"bayt": 7, "taslak": None}])
    d = g.katalog_oku()
    assert d["zaman"] == 0 and d["yerlesik"]

    async def cikti(*a, **k):
        return 0, json.dumps({"models": [{"provider": i, "extensionStatus": "built-in", "components": [
            {"option": "--model", "bytes": 5}, {"option": "--mmproj", "bytes": 1}]} for i in ("deepseek41", "x")]}), ""

    monkeypatch.setattr(g, "_gufo", cikti)
    assert [m["akis"] for m in asyncio.run(g._yerlesik("x"))] == [True, False]


@pytest.mark.parametrize("deger", [0, -1, "64", 1.5, True])
def test_stream_cache_definition_checked(tmp_path, deger):
    d = json.load(open(farm.DEFAULTS_FILE, encoding="utf-8"))
    d["gufo"]["stream_cache_gb"] = deger
    (tmp_path / "d.json").write_text(json.dumps(d))
    assert "stream_cache_gb" in farm.load_definitions(str(tmp_path / "d.json"))[1]


@pytest.mark.parametrize("sinir,kod", [("99999", -9), ("0", 0), ("12G", 0)])
def test_serve_script_stops_gufo_on_low_memory(tmp_path, sinir, kod):
    ikili = tmp_path / "gufo"
    ikili.write_text("#!/bin/bash\nexec sleep 3\n")
    ikili.chmod(0o755)
    g.secim_yaz(str(tmp_path / "a"), ["-m", "/x.gguf"])
    r = subprocess.run([BETIK, ikili, tmp_path / "a"], env={**os.environ, "GUFO_MIN_FREE_GB": sinir},
                       timeout=10, capture_output=True, text=True)
    assert (r.returncode, r.stderr) == (kod, "")
