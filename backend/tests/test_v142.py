"""GGUF dışı model türleri: durumlar ve arama. Ağa çıkılmaz."""
from types import SimpleNamespace as NS

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import gguf
from app.services import formats, hf_downloader as hd


def _status(monkeypatch, gpus, intel=False, apple=False):
    monkeypatch.setattr(formats, "_gpus", lambda: set(gpus))
    monkeypatch.setattr(formats, "_intel_cpu", lambda: intel)
    monkeypatch.setattr(formats, "_apple", lambda: apple)
    return {f["id"]: f["status"] for f in formats.list_formats()}


@pytest.mark.parametrize("gpus, hardware", [
    (["amd"], {"exl3", "tensorrt-llm", "openvino", "mlx", "litert", "executorch"}),
    (["nvidia"], {"openvino", "mlx", "litert", "executorch"}),
    ([], {"safetensors", "awq", "gptq", "bitsandbytes", "exl2", "exl3", "mlc-llm", "openvino", "mlx",
          "tensorrt-llm", "litert", "executorch"}),
])
def test_status_by_gpu(monkeypatch, gpus, hardware):
    s = _status(monkeypatch, gpus)
    assert {k for k, v in s.items() if v == "hardware"} == hardware
    assert s["gguf"] == "ready" and {v for k, v in s.items() if k not in hardware | {"gguf"}} == {"software"}


def test_probes_read_files_and_survive_missing(monkeypatch, tmp_path):
    for i, vendor in enumerate(["0x10de", "0x1002", "0xabcd"]):
        (tmp_path / f"card{i}").mkdir()
        (tmp_path / f"card{i}" / "vendor").write_text(vendor + "\n")
    monkeypatch.setattr(formats, "DRM_VENDORS", str(tmp_path / "card*" / "vendor"))
    monkeypatch.setattr(formats, "CPUINFO", str(tmp_path / "yok"))
    assert formats._gpus() == {"nvidia", "amd"} and formats._intel_cpu() is False


def _hub(monkeypatch, count):
    repos = [NS(id=f"o/{i}", author="o", downloads=1, likes=1, tags=[], created_at=None, last_modified=1,
                siblings=[NS(rfilename="m-Q4.gguf", size=5)]) for i in range(count)]
    calls = []

    def list_models(**k):
        calls.append(k)
        return iter(repos[:k["limit"]])
    h = hd.HFDownloader()
    h.api = NS(list_models=list_models)
    h._avatar = lambda name: None
    return h, calls


def test_gguf_call_unchanged(monkeypatch):
    h, calls = _hub(monkeypatch, 1)
    h._size_range = lambda *a: (5e9, 5e9)
    page = h.search_gguf_models()[0]
    assert page[0]["min_gb"] == 5.0 and page[0]["gguf_files"]
    assert calls == [{"search": None, "author": None, "filter": "gguf", "limit": 20, "sort": "downloads",
                      "direction": -1, "expand": ["author", "createdAt", "downloads", "lastModified", "likes",
                                                  "siblings", "tags"]}]


def test_other_format_filter_and_pages(monkeypatch):
    h, calls = _hub(monkeypatch, 150)
    h._size_range = lambda *a: pytest.fail("boyut sorulmamalı")
    page, nxt, more = h.search_gguf_models(format="awq", fits=True)
    assert (calls[0]["filter"], calls[0]["pipeline_tag"], calls[0]["limit"]) == ("awq", "text-generation", 20)
    assert (len(page), nxt, more) == (20, 20, True)
    assert page[0]["gguf_files"] == [] and page[0]["min_gb"] is None and page[0]["max_gb"] is None
    page, nxt, more = h.search_gguf_models(format="awq", offset=nxt)
    assert (page[0]["model_id"], nxt, more) == ("o/20", 40, True)
    page, nxt, more = h.search_gguf_models(format="awq", offset=90)
    assert (len(page), nxt, more) == (10, 100, False)


def test_unknown_format_is_422():
    app = FastAPI()
    app.include_router(gguf.router)
    client = TestClient(app)
    assert client.post("/api/gguf/hf/search", json={"format": "yok"}).status_code == 422
    assert [f["id"] for f in client.get("/api/gguf/formats").json()] == list(formats.FORMATS)
