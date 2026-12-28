"""1.0.16: Ayarlar'daki API adresleri listesi."""
from test_v110 import _proc, client, farm, procs, swap  # noqa: F401


def test_addresses_list_closed_models_and_extras(procs, swap, monkeypatch):  # noqa: F811
    async def npu():
        return {"ad": "NPU", "model": None, "adres": "", "durum": "kapali"}

    async def kapali(id_, running):
        return {"durum": "kapali"}
    monkeypatch.setattr(farm, "_npu_info", npu)
    monkeypatch.setattr(farm, "_item_status", kapali)
    monkeypatch.setattr(farm.settings, "EXTRA_API_ADDRESSES", "standart | Proxy | http://192.0.2.1:9/v1; flash-next||http://192.0.2.1:9/v1; bozuk")
    procs.append(_proc("m.gguf", port=9005))
    swap["standart"] = "ready"
    r = {x["id"]: x for x in client.get("/api/chat/addresses").json()}
    assert r["standart"]["acik"] and r["standart"]["url"].endswith("/v1")
    assert r["flash-next"]["acik"] is False and r["flash-next"]["model"] == "flash-next"
    assert r["extra:standart:http://192.0.2.1:9/v1"] == {"id": "extra:standart:http://192.0.2.1:9/v1", "ad": "Proxy",
                                                "url": "http://192.0.2.1:9/v1", "model": "standart", "acik": True}
    assert sum(k.startswith("extra:") for k in r) == 2 and r["extra:flash-next:http://192.0.2.1:9/v1"]["ad"] == "flash-next"
    assert r["runner:m.gguf"]["url"] == "http://127.0.0.1:9005/v1"
    assert r["stt"]["url"].endswith("/inference") and r["stt"]["model"] is None
    assert "tts" not in r  # adresi tanımlı değil
