"""1.0.46: Gufo eklenti modelleri ve ölçülmüş bellek gereksinimi (tanımlardaki `models`)."""
import json

import pytest

from app.api import farm
from app.services import gufo_models as g
from test_farm import calls, client, mem  # noqa: F401
from test_v114 import _dosya, _katalog, gufo  # noqa: F401

GB = 1024**3


@pytest.fixture
def ek(tmp_path, gufo, monkeypatch):  # noqa: F811
    """İki parçalı model, taslağı ve kurulu eklenti; dosya tahmini 300 GB, makine 119 GB."""
    monkeypatch.setenv("GUFO_EXTENSIONS_DIR", str(tmp_path / "eklenti"))
    yol = _dosya(tmp_path / "lm/M-00001-of-00002.gguf", 9000)
    _dosya(tmp_path / "lm/M-00002-of-00002.gguf", 8000)
    taslak = _dosya(tmp_path / "lm/taslak.gguf", 5000)
    monkeypatch.setattr(g.psutil, "virtual_memory", lambda: type("M", (), {"total": 119 * GB})())
    monkeypatch.setattr(g.os.path, "getsize", lambda y: 150 * GB)
    monkeypatch.setattr(farm.memory, "dosya_bayt", lambda y: 150 * GB)
    gufo["models"] = [{"bytes": 17000, "extension": "mimo_v26", "memory_gb": 100, "args": ["-j", "1"],
                       "draft_bytes": 5000, "draft_args": ["--mtp-gguf"]}]
    (tmp_path / "eklenti").mkdir()
    _kur(tmp_path, "mimo_v26")
    return yol, taslak, gufo


def _kur(tmp_path, ad):
    (tmp_path / "eklenti/installed.json").write_text(json.dumps({"schema": 1, "extensions": [{"name": ad, "version": "1.0.0"}]}))


def test_listed_only_when_installed(tmp_path, ek):
    yol, taslak, cfg = ek
    [m] = g.listele(cfg)
    assert (m["ad"], m["arg"]) == ("M", ["-m", str(yol), "-j", "1", "--mtp-gguf", str(taslak)])
    assert str(taslak) in m["dosyalar"]
    _kur(tmp_path, "baska")
    assert g.listele(cfg) == []
    for bozuk in ("{", "[]", '{"extensions": [1]}'):
        (tmp_path / "eklenti/installed.json").write_text(bozuk)
        assert g.listele(cfg) == []
    (tmp_path / "eklenti/installed.json").unlink()
    assert g.listele(cfg) == []


def test_without_draft_and_missing_draft(ek, monkeypatch):
    yol, taslak, cfg = ek
    arg = g.listele(cfg)[0]["arg"]
    taslak.unlink()
    assert g.listele(cfg)[0]["arg"] == ["-m", str(yol), "-j", "1"]
    for bayrak in ("--mtp-gguf", "--mtp-model"):
        assert g.secim_dosyalari(["-m", str(yol), bayrak, str(taslak)]) == [str(yol), str(taslak)]
    monkeypatch.setattr(farm.memory, "dosya_bayt", lambda y: open(y).close())
    with pytest.raises(farm.HTTPException) as e:
        farm._gufo_gb(arg)
    assert e.value.status_code == 400


def test_measured_memory_for_start(ek, calls, monkeypatch):  # noqa: F811
    _, _, cfg = ek
    g.MODELLER[:] = g.listele(cfg)
    assert farm._gufo_gb(g.MODELLER[0]["arg"]) == 100

    async def acik():
        return {"Fast": "ready"}

    monkeypatch.setattr(farm, "_swap_running", acik)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *n: [7])
    monkeypatch.setattr(farm, "_rss_gb", lambda pids: 30.0)
    for bos, kod in ((77.0, 409), (78.0, 200)):  # 100 + 8 pay = 108
        monkeypatch.setattr(farm, "_bos_gb", lambda: bos)
        assert client.post("/api/farm/Fast/model", json={"dosya": "M-00001-of-00002.gguf"}).status_code == kod


def test_row_without_extension_only_gives_memory(ek):
    yol, _, cfg = ek
    cfg["models"] = [{"bytes": 17000, "memory_gb": 98}]
    _katalog([{"bayt": 17000, "taslak": None}])
    [m] = g.listele(cfg)
    assert m["arg"] == ["-m", str(yol)] and farm._gufo_gb(m["arg"]) == 98
    del cfg["models"]
    assert g.listele(cfg) == []  # dosya tahmini sınırı aşar


def test_hidden_model_stays_hidden(ek, monkeypatch):
    yol, _, cfg = ek
    monkeypatch.setattr(g.model_links, "_hidden", lambda: {yol.name})
    assert g.listele(cfg) == []


def _tanim(tmp_path, degistir):
    d = json.load(open(farm.DEFAULTS_FILE, encoding="utf-8"))
    degistir(d["gufo"])
    (tmp_path / "d.json").write_text(json.dumps(d))
    return farm.load_definitions(str(tmp_path / "d.json"))[1]


def test_definitions_without_models_load(tmp_path):
    assert _tanim(tmp_path, lambda s: s.pop("models")) is None
    assert _tanim(tmp_path, lambda s: None) is None


@pytest.mark.parametrize("deger", [
    {}, [1], [{"bytes": 1}], [{"bytes": True, "memory_gb": 1}], [{"bytes": 1, "memory_gb": 0}],
    [{"bytes": 1, "memory_gb": 1, "args": "x"}], [{"bytes": 1, "memory_gb": 1, "draft_args": [1]}],
    [{"bytes": 1, "memory_gb": 1, "extension": 1}]])
def test_invalid_row_rejected(tmp_path, deger):
    assert "gufo.models" in _tanim(tmp_path, lambda s: s.update(models=deger))
