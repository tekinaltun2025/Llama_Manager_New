"""2.0.0: donanım geçmişi (5 sn örnekleme) ve /api/hardware/history. Uygulama ömrü (lifespan) çalışmaz."""
import asyncio
import threading

import pytest
from fastapi.testclient import TestClient

from app.services import hardware_monitor as hm
from test_v110 import local_app

monitor = hm.hardware_monitor
client = TestClient(local_app, base_url="http://localhost")


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monitor.history.clear()
    monkeypatch.setattr(monitor, "_gpu_metrics", lambda: {"gpu_util": 42.0})
    yield
    monitor.history.clear()


def test_sample_and_maxlen(monkeypatch):
    monitor.sample()
    s = monitor.history[0]
    assert set(s) == {"t", "cpu", "gpu", "ram"} and s["gpu"] == 42.0 and 0 < s["ram"] <= 100
    monkeypatch.setattr(monitor, "_gpu_metrics", dict)
    for _ in range(70):
        monitor.sample()
    assert len(monitor.history) == 61 and monitor.history[-1]["gpu"] is None


def test_loop_survives_error(monkeypatch):
    calls = []

    def sample():
        calls.append(threading.get_ident())  # psutil CPU tabanı iş parçacığına bağlı
        if len(calls) == 1:
            raise OSError("sysfs")
        if len(calls) == 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(hm, "HISTORY_STEP", 0)
    monkeypatch.setattr(monitor, "sample", sample)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(monitor.loop())
    assert calls == [threading.get_ident()] * 3


def test_endpoint():
    monitor.sample()
    body = client.get("/api/hardware/history").json()
    assert body["now"] >= body["samples"][0]["t"] and len(body["samples"]) == 1
