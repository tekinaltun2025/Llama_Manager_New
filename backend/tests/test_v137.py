"""1.0.37: GGUF Hub aşağı kaydırdıkça sonraki modeller. Ağa çıkılmaz."""
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app.services import hf_downloader as hd
from test_v110 import local_app


def _hub(monkeypatch, count, no_gguf=(), too_big=(), fail_once=()):
    def files(i):
        name = "readme.md" if i in no_gguf else "m-Q4.gguf"
        return [NS(rfilename=name, size=500e9 if i in too_big else 5e9)]
    repos = [NS(id=f"o/{i}", author="o", downloads=1, likes=1, tags=[], created_at=None, last_modified=1, siblings=files(i))
             for i in range(count)]
    asked, failing = [], set(fail_once)

    def list_models(**k):
        asked.append(k["limit"])
        return iter(repos[:k["limit"]])

    def model_info(model_id, **k):
        i = int(model_id.split("/")[1])
        if i in failing:
            failing.remove(i)
            raise OSError("timeout")
        return NS(siblings=files(i))
    monkeypatch.setattr(hd.psutil, "virtual_memory", lambda: NS(total=128e9))
    h = hd.HFDownloader()
    h.api = NS(list_models=list_models, model_info=model_info)
    h._avatar = lambda name: None
    return h, asked


def _ids(page):
    return [int(m["model_id"].split("/")[1]) for m in page]


def _scroll(h, **kw):
    """İstemci gibi: offset = önceki yanıtın next_offset'i."""
    got, offset, more = [], 0, True
    while more:
        page, nxt, more = h.search_gguf_models(offset=offset, **kw)
        assert nxt > offset or not more  # imleç hep ilerler
        got, offset = got + _ids(page), nxt
    return got, offset


def test_pages_follow_listing_order(monkeypatch):
    h, asked = _hub(monkeypatch, 150)
    pages = [h.search_gguf_models(offset=o) for o in (0, 20, 40)]
    assert [(_ids(p), n, more) for p, n, more in pages] == [(list(range(o, o + 20)), o + 20, True) for o in (0, 20, 40)]
    assert asked == [20, 40, 60]


def test_cap(monkeypatch):
    h, asked = _hub(monkeypatch, 150)
    page, nxt, more = h.search_gguf_models(offset=90)
    assert _ids(page) == list(range(90, 100)) and nxt == 100 and more is False
    asked.clear()
    assert h.search_gguf_models(offset=100) == ([], 100, False) and h.search_gguf_models(offset=-1) == ([], -1, False)
    assert asked == []
    assert _scroll(h) == (list(range(100)), 100)


def test_entries_without_gguf_neither_shorten_nor_repeat(monkeypatch):
    dropped = set(range(0, 250, 5))
    h, asked = _hub(monkeypatch, 250, no_gguf=dropped)
    assert _scroll(h) == ([i for i in range(100) if i not in dropped], 100)
    assert len(asked) <= 6


def test_one_dropped_entry(monkeypatch):
    h, _ = _hub(monkeypatch, 150, no_gguf={3})
    got, _end = _scroll(h)
    assert len(got) == 99 and got == [i for i in range(100) if i != 3]


def test_failed_size_lookup_does_not_shift_pages(monkeypatch):
    h, _ = _hub(monkeypatch, 60, fail_once={5})
    assert _scroll(h, fits=True) == ([i for i in range(60) if i != 5], 60)


def test_fully_dropped_page_continues(monkeypatch):
    h, _ = _hub(monkeypatch, 150, no_gguf=set(range(20)))
    assert h.search_gguf_models() == ([], 20, True)
    assert _ids(h.search_gguf_models(offset=20)[0]) == list(range(20, 40))


def test_short_listing_ends(monkeypatch):
    h, _ = _hub(monkeypatch, 30)
    assert h.search_gguf_models()[1:] == (20, True)
    page, nxt, more = h.search_gguf_models(offset=20)
    assert _ids(page) == list(range(20, 30)) and nxt == 30 and more is False


@pytest.mark.parametrize("count", [90, 150])
def test_fits_pages_over_fitting_models(monkeypatch, count):
    big = set(range(0, count, 3))
    h, _ = _hub(monkeypatch, count, too_big=big)
    assert _scroll(h, fits=True) == ([i for i in range(min(count, 100)) if i not in big], min(count, 100))


def test_route_passes_offset_and_returns_cursor(monkeypatch):
    seen = {}

    def search(**k):
        seen.update(k)
        return [], 63, True
    monkeypatch.setattr(hd.hf_downloader, "search_gguf_models", search)
    r = TestClient(local_app, base_url="http://localhost").post("/api/gguf/hf/search", json={"offset": 40})
    assert r.json() == {"models": [], "has_more": True, "next_offset": 63} and seen["offset"] == 40
