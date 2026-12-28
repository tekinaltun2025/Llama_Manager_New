"""1.0.34: GGUF Hub kartlarındaki yayıncı logosu. Ağa çıkılmaz."""
import threading
import time
from types import SimpleNamespace as NS

import httpx
import pytest

from app.services import hf_downloader as hd


@pytest.fixture
def hub(monkeypatch):
    """answers: "organizations/ad" -> avatarUrl, durum kodu ya da hata; olmayan adres 404 döner."""
    answers, calls = {}, []

    def get(url, **kw):
        key = url.removeprefix("https://huggingface.co/api/").removesuffix("/avatar")
        calls.append(key)
        a = answers.get(key)
        if isinstance(a, Exception):
            raise a
        if a is None or isinstance(a, int):
            return httpx.Response(a or 404)
        return httpx.Response(200, json={"avatarUrl": a})
    monkeypatch.setattr(hd.httpx, "get", get)
    monkeypatch.setattr(hd.psutil, "virtual_memory", lambda: NS(total=128e9))
    h = hd.HFDownloader()
    files = [NS(rfilename="m-Q4.gguf", size=5e9)]
    tags = ["gguf", "base_model:Base/M", "base_model:quantized:Base/M"]
    repo = NS(id="own/M-GGUF", author="own", downloads=1, likes=1, tags=tags, created_at=None, last_modified=1, siblings=files)
    h.api = NS(list_models=lambda **k: [repo], model_info=lambda i, **k: NS(siblings=files))
    return h, answers, calls


def _url(h):
    return h.search_gguf_models()[0][0]["avatar_url"]


def test_base_owner_wins(hub):
    h, answers, _ = hub
    answers.update({"organizations/Base": "https://cdn/base", "users/own": "https://cdn/own"})
    assert _url(h) == "https://cdn/base"


def test_falls_back_to_repo_owner(hub):
    h, answers, _ = hub
    answers["users/own"] = "https://cdn/own"
    assert _url(h) == "https://cdn/own"


@pytest.mark.parametrize("answer", [None, ValueError("boom"), "http://cdn/x"])
def test_nothing_usable(hub, answer):
    h, answers, _ = hub
    answers.update({"organizations/Base": answer, "organizations/own": answer})
    assert _url(h) is None


@pytest.mark.parametrize("name", ["", "-a", "a/b", "a?x=1", "..", "a\n", "a" * 97])
def test_invalid_name_makes_no_request(hub, name):
    h, _, calls = hub
    assert h._avatar(name) is None and calls == []


def test_404_is_cached_errors_are_not(hub):
    h, answers, calls = hub
    assert _url(h) is None and len(calls) == 4
    assert _url(h) is None and len(calls) == 4
    h._avatars.clear()
    answers.update({"organizations/Base": httpx.ConnectTimeout("x"), "users/own": httpx.ConnectError("x")})
    assert _url(h) is None and h._avatars == {}
    answers.clear()
    answers["organizations/Base"] = "https://cdn/base"
    assert _url(h) == "https://cdn/base"


@pytest.mark.parametrize("key", ["organizations/own", "users/own"])
def test_server_error_is_not_cached(hub, key):
    h, answers, _ = hub
    answers[key] = 500
    assert _url(h) is None and "own" not in h._avatars


def test_one_lookup_per_unique_name(hub):
    h, _, _ = hub
    one = h.api.list_models()[0]
    h.api.list_models = lambda **k: [one] * 20
    asked = []
    h._avatar = asked.append
    assert len(h.search_gguf_models()[0]) == 20 and sorted(asked) == ["Base", "own"]


def test_slow_lookup_does_not_hold_the_search(hub, monkeypatch):
    h, _, _ = hub
    monkeypatch.setattr(hd, "AVATAR_BUDGET", 0.05)
    release = threading.Event()
    h._avatar = lambda name: release.wait(0.5) and None or "https://cdn/late"
    start = time.monotonic()
    try:
        assert _url(h) is None and time.monotonic() - start < 0.4
    finally:
        release.set()
