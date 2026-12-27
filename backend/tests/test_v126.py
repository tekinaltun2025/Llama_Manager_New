"""GGUF Hub indirici: duraklat/sürdür/iptal, parçalı model, hedef yolu, ilerleme. Ağ yok."""
import asyncio
import os
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import farm
from app.config import settings
from app.services import hf_downloader as hd
from test_v110 import local_app

DATA = bytes(range(256)) * 40


class Server:
    """HF + CDN taklidi: /resolve/ yönlendirir, CDN Range ile verir. `gate` kapalıyken yarıda bekler."""

    def __init__(self, ranges=True):
        self.ranges, self.requests, self.gate, self.hold = ranges, [], None, None

    def __call__(self, request):
        if request.url.host != "cdn.test":
            name = request.url.path.rsplit("/", 1)[1]
            self.requests.append(request)
            return httpx.Response(302, headers={"location": f"https://cdn.test/{name}"})
        self.requests.append(request)
        rng = request.headers.get("range")
        start = int(rng[6:-1]) if rng and self.ranges else 0
        headers = {"content-range": f"bytes {start}-{len(DATA) - 1}/{len(DATA)}"} if start else {}
        hold = self.hold and self.hold in request.url.path

        async def body():
            yield DATA[start:start + 1000]
            if hold:
                await self.gate.wait()
            yield DATA[start + 1000:]
        return httpx.Response(206 if start else 200, headers=headers, content=body())


@pytest.fixture
def models(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(hd, "build_hf_headers", lambda: {"Authorization": "Bearer t"})
    return tmp_path / "models"


def _downloader(server, *names):
    h = hd.HFDownloader()
    h.api = NS(model_info=lambda *a, **k: NS(sha="abc", siblings=[NS(rfilename=n, size=len(DATA), blob_id="b1") for n in names]))
    h._transport = httpx.MockTransport(server)
    return h


async def _wait(cond):
    for _ in range(500):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timeout")


def test_pause_resume_cancel(models):
    server = Server()
    h = _downloader(server, "sub/M.GGUF")

    async def run():
        server.gate, server.hold = asyncio.Event(), "M.GGUF"
        i = h.start_download("o/r", "sub/M.GGUF")
        task = h._tasks[i]
        assert h.start_download("o/r", "sub/M.GGUF") == i and h._tasks[i] is task  # tek işçi
        d = h.downloads[i]
        await _wait(lambda: d.downloaded_bytes == 1000)
        assert d.total_bytes == len(DATA) and 0 < d.percent < 100 and d.speed_mbps > 0 and d.eta_seconds > 0
        await h.pause_download(i)
        assert task.done() and d.status == "paused" and d.speed_mbps == 0
        server.gate.set()
        await asyncio.sleep(0.05)
        [part] = d.partials
        assert os.path.getsize(part) == 1000 and os.listdir(models) == [os.path.basename(part)]

        server.hold = None
        assert h.start_download("o/r", "sub/M.GGUF") == i
        await _wait(lambda: h.downloads[i].status == "completed")
        assert server.requests[-1].headers["range"] == "bytes=1000-"
        assert (models / "M.gguf").read_bytes() == DATA and os.listdir(models) == ["M.gguf"]
        assert await h.cancel_download(i) and h.downloads[i].status == "completed"  # etkisiz
        assert (models / "M.gguf").exists()
        with pytest.raises(FileExistsError):
            h.start_download("other/r", "M.gguf")

        (models / "M.gguf").unlink()
        server.gate, server.hold = asyncio.Event(), "M.GGUF"
        i = h.start_download("o/r", "sub/M.GGUF")
        await _wait(lambda: h.downloads[i].downloaded_bytes == 1000)
        assert h.dismiss_download(i) is False
        await h.cancel_download(i)
        assert h.downloads[i].status == "cancelled" and os.listdir(models) == []
        assert h.dismiss_download(i) and i not in h.downloads

    asyncio.run(run())
    origin, cdn = server.requests[:2]
    assert origin.headers["authorization"] == "Bearer t" and "authorization" not in cdn.headers


def test_range_ignored_restarts(models):
    h = _downloader(Server(ranges=False), "m.gguf")
    models.mkdir()
    (models / "m.gguf.b1.part").write_bytes(b"x" * 500)

    async def run():
        i = h.start_download("o/r", "m.gguf")
        await _wait(lambda: h.downloads[i].status == "completed")

    asyncio.run(run())
    assert (models / "m.gguf").read_bytes() == DATA


def test_split_is_one_download_and_hidden_until_done(models):
    names = [f"q/m-{i:05d}-of-00003.gguf" for i in (1, 2, 3)]
    server = Server()
    h = _downloader(server, *names)

    async def run():
        server.gate, server.hold = asyncio.Event(), "m-00003"
        i = h.start_download("o/r", names[0])
        d = h.downloads[i]
        await _wait(lambda: d.downloaded_bytes == 2 * len(DATA) + 1000)
        assert len(h.downloads) == 1 and d.total_bytes == 3 * len(DATA) and d.status == "downloading"
        assert farm._listable() == []
        server.gate.set()
        await _wait(lambda: d.status == "completed")

    asyncio.run(run())
    assert sorted(os.listdir(models)) == [os.path.basename(n) for n in names]
    assert farm._listable() == ["m-00001-of-00003.gguf"]


def test_bad_names_and_missing_files(models):
    h = _downloader(Server(), "m-00001-of-00002.gguf")

    async def run():
        for name in ("../x.gguf", "/etc/x.gguf", "a/../x.gguf", ".x.gguf", "x.bin"):
            with pytest.raises(ValueError):
                h.start_download("o/r", name)
        for name in ("yok.gguf", "m-00001-of-00002.gguf"):  # depoda yok / eksik parça
            i = h.start_download("o/r", name)
            await _wait(lambda: h.downloads[i].status == "failed")
            assert "Not found" in h.downloads[i].error_message

    asyncio.run(run())
    assert farm._listable() == []


def test_listing_failure_is_502(monkeypatch):
    def fail(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(hd.hf_downloader, "api", NS(model_info=fail))
    r = TestClient(local_app, base_url="http://localhost").get("/api/gguf/hf/repo/o/r")
    assert r.status_code == 502 and "down" in r.json()["detail"]


def test_oversize_fails_at_once_and_stuck_server_gives_up(models, monkeypatch):
    calls = []

    async def no_sleep(_):
        pass

    def big(request):
        calls.append(1)
        return httpx.Response(200, content=DATA + b"x")

    def stuck(request):  # Range'i yok sayar, hep aynı yerde kopar
        calls.append(1)

        async def body():
            yield DATA[:100]
            raise httpx.ReadError("cut")
        return httpx.Response(200, content=body())

    async def run(server):
        h = _downloader(server, "m.gguf")
        i = h.start_download("o/r", "m.gguf")
        for _ in range(500):
            if h.downloads[i].status == "failed":
                return
            await real_sleep(0.01)
        raise AssertionError("timeout")

    real_sleep = asyncio.sleep
    monkeypatch.setattr(hd.asyncio, "sleep", no_sleep)
    asyncio.run(run(big))
    assert len(calls) == 1 and os.listdir(models) == []
    calls.clear()
    asyncio.run(run(stuck))
    assert len(calls) == hd.RETRIES  # aynı yerde kopmalar sayacı sıfırlamaz


def test_dismiss_keeps_partial_in_use(models):
    server = Server()
    h = _downloader(server, "m.gguf")

    def broken(request):
        return httpx.Response(404)

    async def run():
        h._transport = httpx.MockTransport(broken)
        failed = h.start_download("a/r", "m.gguf")
        await _wait(lambda: h.downloads[failed].status == "failed")
        h._transport = httpx.MockTransport(server)
        server.gate, server.hold = asyncio.Event(), "m.gguf"
        live = h.start_download("b/r", "m.gguf")
        await _wait(lambda: h.downloads[live].downloaded_bytes == 1000)
        assert h.dismiss_download(failed) and (models / "m.gguf.b1.part").exists()
        server.gate.set()
        await _wait(lambda: h.downloads[live].status == "completed")

    asyncio.run(run())
    assert (models / "m.gguf").read_bytes() == DATA


def test_existing_split_part_is_kept_if_size_matches(models):
    names = [f"m-{i:05d}-of-00002.gguf" for i in (1, 2)]
    server = Server()
    h = _downloader(server, *names)
    models.mkdir()

    async def run(status):
        i = h.start_download("o/r", names[0])
        await _wait(lambda: h.downloads[i].status == status)

    (models / names[0]).write_bytes(b"short")
    asyncio.run(run("failed"))
    assert not server.requests and (models / names[0]).read_bytes() == b"short"
    (models / names[0]).write_bytes(DATA)
    asyncio.run(run("completed"))
    assert {r.url.path.rsplit("/", 1)[1] for r in server.requests} == {names[1]}
    assert (models / names[1]).read_bytes() == DATA
    with pytest.raises(FileExistsError):
        h.start_download("o/r", names[0])


def test_cancel_then_pause_and_restart(models):
    server = Server()
    h = _downloader(server, "m.gguf")

    async def run():
        server.gate, server.hold = asyncio.Event(), "m.gguf"
        i = h.start_download("o/r", "m.gguf")
        await _wait(lambda: h.downloads[i].downloaded_bytes == 1000)
        await asyncio.gather(h.cancel_download(i), h.pause_download(i))
        assert h.downloads[i].status == "cancelled" and os.listdir(models) == []

        h.start_download("o/r", "m.gguf")
        await _wait(lambda: h.downloads[i].downloaded_bytes == 1000)
        cancel = asyncio.ensure_future(h.cancel_download(i))
        await asyncio.sleep(0)  # iptal henüz bitmedi
        server.hold = None
        assert h.start_download("o/r", "m.gguf") == i
        await cancel
        await _wait(lambda: h.downloads[i].status == "completed")

    asyncio.run(run())
    assert (models / "m.gguf").read_bytes() == DATA
