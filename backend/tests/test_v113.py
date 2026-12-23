"""1.0.13: Gufo kartı. Gerçek model başlatılmaz."""
import asyncio
import json

from app.api import farm
from test_farm import calls, client, mem  # noqa: F401


def test_gufo_model_is_fixed(calls):
    assert client.post("/api/farm/qwen4-gufo/model", json={"dosya": "x.gguf"}).status_code == 400
    assert calls == []
    assert asyncio.run(farm._item_status("qwen4-gufo", {}))["sabit"] is True
    assert asyncio.run(farm._item_status("qwen4", {}))["sabit"] is False


def test_gufo_process_memory_found(monkeypatch):
    monkeypatch.setattr(farm, "_slot_model", lambda _: "m.gguf")
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *n: [7] if n == ("gufo", "m.gguf") else [])
    monkeypatch.setattr(farm, "_rss_gb", lambda pids: 30.0 if pids == [7] else None)
    o = asyncio.run(farm._item_status("qwen4-gufo", {"qwen4-gufo": "ready"}))
    assert (o["durum"], o["bellek_gb"]) == ("acik", 30.0)


def test_every_big_model_frees_the_others(mem, calls):
    mem["gerekli"] = 13.0  # tek başına sığmaz (20 - 8)
    for acik, acilan in (("qwen4", "qwen4-gufo"), ("qwen4-gufo", "qwen4"), ("qwen4-gufo", "flash-next")):
        mem["durum"], mem["bellek"] = {acik: "acik"}, {acik: 20.0}
        assert client.post(f"/api/farm/{acilan}/start").status_code == 200


def test_swap_partners_single_string_still_valid(tmp_path):
    d = json.load(open(farm.DEFAULTS_FILE, encoding="utf-8"))
    f = tmp_path / "d.json"
    for v, gecerli in (("flash-next", True), (["flash-next"], True), (["yok"], False), ([["a"]], False), (5, False)):
        d["swap_partners"] = {"qwen4": v}
        f.write_text(json.dumps(d))
        assert (farm.load_definitions(str(f))[1] is None) is gecerli
