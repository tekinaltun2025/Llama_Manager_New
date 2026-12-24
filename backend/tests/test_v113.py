"""1.0.13: Gufo kartı. Gerçek model başlatılmaz."""
import asyncio
import json

from app.api import farm
from test_farm import calls, client, mem  # noqa: F401


def test_fixed_model_cannot_be_changed(calls, monkeypatch):
    monkeypatch.setattr(farm, "SABIT", {"ocr"})
    assert client.post("/api/farm/ocr/model", json={"dosya": "x.gguf"}).status_code == 400
    assert calls == []
    assert asyncio.run(farm._item_status("ocr", {}))["sabit"] is True
    assert asyncio.run(farm._item_status("qwen4", {}))["sabit"] is False


def test_deep_model_swaps_with_the_others(mem, calls):
    mem["gerekli"] = 13.0  # tek başına sığmaz (20 - 8)
    for acik, acilan in (("qwen4", "flash-next"), ("qwen4-gufo", "flash-next"), ("flash-next", "qwen4-gufo")):
        mem["durum"], mem["bellek"] = {acik: "acik"}, {acik: 20.0}
        assert client.post(f"/api/farm/{acilan}/start").status_code == 200


def test_swap_partners_single_string_still_valid(tmp_path):
    d = json.load(open(farm.DEFAULTS_FILE, encoding="utf-8"))
    f = tmp_path / "d.json"
    for v, gecerli in (("flash-next", True), (["flash-next"], True), (["yok"], False), ([["a"]], False), (5, False)):
        d["swap_partners"] = {"qwen4": v}
        f.write_text(json.dumps(d))
        assert (farm.load_definitions(str(f))[1] is None) is gecerli
