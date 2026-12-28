"""1.0.17: kullanım örnekleyici (hız, günlük toplamlar) ve /api/usage."""
import asyncio
import json
import time

import httpx
from fastapi.testclient import TestClient

from app.api import farm
from test_v110 import local_app
from app.services import usage

client = TestClient(local_app, base_url="http://localhost")
NOW = time.time()


class Fake:
    """llama-swap /running ve modelin kendi /slots, /metrics uçları."""

    def __init__(self, monkeypatch):
        self.task, self.decoded, self.read, self.busy = 1, 0, 0, False
        self.counters = None  # None: 501
        self.fail_metrics = False
        self.paths = []
        monkeypatch.setattr(farm, "_swap_proxies", self.proxies)
        monkeypatch.setattr(usage.process_manager, "get_all_processes", lambda: [])
        self.http = httpx.AsyncClient(transport=httpx.MockTransport(self.handle))

    async def proxies(self):
        return {"standart": "http://192.0.2.1:10003"}

    def handle(self, request):
        self.paths.append(request.url.path)
        if request.url.path == "/slots":
            return httpx.Response(200, json=[{"id": 0, "id_task": self.task, "is_processing": self.busy,
                                              "n_prompt_tokens_processed": self.read, "prompt": "secret",
                                              "next_token": [{"n_decoded": self.decoded}]}])
        if self.fail_metrics:
            raise httpx.ReadTimeout("slow")
        if self.counters is None:
            return httpx.Response(501)
        return httpx.Response(200, text="# HELP x\nllamacpp:prompt_tokens_total %s\nllamacpp:tokens_predicted_total %s\n" % self.counters)

    def step(self, t, **kw):
        for k, v in kw.items():
            setattr(self, k, v)
        asyncio.run(usage.sample(self.http, NOW + t))
        return usage._models.get("standart")

    def today(self):
        return usage._days.get(usage._day(NOW), {}).get("standart")


def test_speed_new_task_and_fallback(monkeypatch):
    f = Fake(monkeypatch)
    # ilk örnek: token yalnızca taban, süren istek sayılır
    assert f.step(0, task=7, decoded=50, busy=True)["hiz"] is None
    assert f.today() == {"prompt": 0, "uretilen": 0, "istek": 1, "yaklasik": False}
    m = f.step(2, decoded=114)
    assert m["hiz"] == 32.0 and m["durum"] == "uretiyor" and m["no_metrics"]
    assert f.today() == {"prompt": 0, "uretilen": 64, "istek": 1, "yaklasik": True}
    f.step(4, task=9, decoded=10, read=30)  # yeni görev: değerin kendisi
    assert f.today() == {"prompt": 30, "uretilen": 74, "istek": 2, "yaklasik": True}
    f.step(6, decoded=4, read=0)  # küçülme
    assert f.today()["uretilen"] == 78
    m = f.step(8, decoded=0, busy=False)
    assert m["hiz"] == 0 and m["durum"] == "bosta"
    assert f.paths.count("/metrics") == 1  # 501 veren süreç yeniden sorulmaz
    assert set(f.paths) == {"/slots", "/metrics"} and "secret" not in json.dumps(usage._days)


def test_counters_baseline_reset_and_timeout(monkeypatch):
    f = Fake(monkeypatch)
    f.counters = (100, 1000)
    f.step(0, task=1, busy=True)
    assert f.today() == {"prompt": 0, "uretilen": 0, "istek": 1, "yaklasik": False}  # geçmiş token eklenmez
    f.step(2, counters=(110, 1050), decoded=20)
    assert f.today() == {"prompt": 10, "uretilen": 50, "istek": 1, "yaklasik": False}
    f.step(4, fail_metrics=True, decoded=40)  # sayaç yanıt vermedi: slot artışı sayılmaz
    assert f.today()["uretilen"] == 50 and not usage._models["standart"]["no_metrics"]
    f.step(6, fail_metrics=False, counters=(5, 7))  # yeniden başlama
    assert f.today() == {"prompt": 15, "uretilen": 57, "istek": 1, "yaklasik": False}


def test_prune_save_and_broken_file(tmp_path):
    usage._add(NOW - 40 * 86400, "standart", uretilen=1)
    usage._add(NOW, "standart", uretilen=2)
    usage.save(NOW)
    with open(usage.FILE, encoding="utf-8") as fh:
        assert list(json.load(fh)) == [usage._day(NOW)]
    usage.reset()
    usage.load(NOW)
    assert usage._days[usage._day(NOW)]["standart"]["uretilen"] == 2
    with open(usage.FILE, "w", encoding="utf-8") as fh:
        fh.write('{"x": [1')
    usage.load(NOW)
    assert usage._days == {}


def test_api_shape(monkeypatch):
    f = Fake(monkeypatch)
    f.step(-4, task=1, busy=True)
    f.step(-2, decoded=20)
    d = client.get("/api/usage", headers={"X-Lang": "en"}).json()
    assert d["canli"] == [{"id": "standart", "ad": "Main model", "hiz": 10.0, "durum": "uretiyor", "yaklasik": True,
                           "en_yuksek": 10.0}]
    assert d["seri"][-1]["h"] == {"standart": 10.0}
    assert len(d["gunler"]) == 14 and d["gunler"][-1]["modeller"]["standart"]["uretilen"] == 20
    assert d["adlar"] == {"standart": "Main model"}


def test_swap_proxies_direct_and_failure(monkeypatch):
    async def running(method, path, **kw):
        assert (method, path) == ("GET", "/running")
        return httpx.Response(200, request=httpx.Request(method, "http://x"), json={"running": [
            {"model": "standart", "state": "ready", "proxy": "http://192.0.2.1:10003/"},
            {"model": "ocr", "state": "starting", "proxy": "http://192.0.2.1:10004"}]})

    async def down(method, path, **kw):
        raise httpx.ConnectError("down")

    proxies = farm._swap_proxies
    f = Fake(monkeypatch)
    monkeypatch.setattr(farm, "_swap_proxies", proxies)  # gerçek işlev, sahte llama-swap
    urls = []
    f.http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: urls.append(str(r.url)) or f.handle(r)))
    monkeypatch.setattr(farm, "_swap", running)
    assert asyncio.run(farm._swap_proxies()) == {"standart": "http://192.0.2.1:10003"}
    f.step(0)
    monkeypatch.setattr(farm, "_swap", down)
    assert asyncio.run(farm._swap_proxies()) is None
    f.step(2)  # adresler korunur
    assert urls.count("http://192.0.2.1:10003/slots") == 2


def test_slow_model_times_out_and_state_clears(monkeypatch):
    f = Fake(monkeypatch)
    f.step(0, task=1, busy=True)
    assert usage._models["standart"]["durum"]

    async def drip(r):
        await asyncio.sleep(5)
    f.http = httpx.AsyncClient(transport=httpx.MockTransport(drip))
    monkeypatch.setattr(usage, "TIMEOUT", 0.05)
    f.step(2)
    assert usage._models["standart"]["hiz"] is None and usage._models["standart"]["durum"] is None


def test_reopened_model_counts_from_zero(monkeypatch):
    f = Fake(monkeypatch)
    f.counters = (10, 100)
    f.step(0)

    async def none():
        return {}
    open_ = farm._swap_proxies
    monkeypatch.setattr(farm, "_swap_proxies", none)
    f.step(2)
    monkeypatch.setattr(farm, "_swap_proxies", open_)
    f.step(4, counters=(500, 900))
    assert (f.today()["prompt"], f.today()["uretilen"]) == (500, 900)


def test_partial_intervals_do_not_lower_speed(monkeypatch):
    f = Fake(monkeypatch)
    f.step(-2)
    assert f.step(0, task=2, busy=True, decoded=46)["hiz"] == 23.0  # tam aralık yok: geçici değer
    assert f.step(2, decoded=279)["hiz"] == 116.5
    assert f.step(4, decoded=0, busy=False)["hiz"] in (0.0, 116.5)
    assert f.step(6)["hiz"] == 0
