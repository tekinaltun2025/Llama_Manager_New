"""1.0.12: ComfyUI kartının arayüz bağlantısı ve GGUF Hub sıralaması. ComfyUI başlatılmaz."""
import asyncio
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from app.api import farm
from app.services import hf_downloader as hd
from test_v110 import local_app


@pytest.mark.parametrize("active,url", [("active", "http://127.0.0.1:8189"), ("inactive", None)])
def test_comfyui_url_only_while_running(monkeypatch, active, url):
    async def unit(_):
        return active, 0
    monkeypatch.setattr(farm, "_unit", unit)
    o = asyncio.run(farm._item_status("comfyui", {}))
    assert "ComfyUI" in o["ad"] and o["url"] == url


def _repo(**dosyalar):
    return [NS(rfilename=k.replace("__", "-") + ".gguf", size=v) for k, v in dosyalar.items()]


def test_sort_and_fits(monkeypatch):
    cagri, surum = {}, [1]
    repolar = {
        "small": _repo(q4=5e9, q8=9e9, mmproj=1e8, mtp__x=1e9),
        "huge": _repo(**{"q2__00001__of__00002": 100e9, "q2__00002__of__00002": 100e9, "yardimci": 1e6}),
        "unknown": [NS(rfilename="m.gguf", size=None)],
    }

    def list_models(**kw):
        cagri.update(kw)
        return [NS(id=i, author="a", downloads=1, likes=2, tags=[], created_at=None, last_modified=surum[0], siblings=s) for i, s in repolar.items()]
    monkeypatch.setattr(hd.psutil, "virtual_memory", lambda: NS(total=128e9))
    h = hd.HFDownloader()
    h._avatar = lambda name: None  # ağa çıkılmaz
    h.api = NS(list_models=list_models, model_info=lambda i, **k: NS(siblings=repolar[i]))
    d = h.search_gguf_models(sort="likes", fits=True)[0]
    assert [(m["model_id"], m["min_gb"], m["max_gb"]) for m in d] == [("small", 5.0, 9.0)] and cagri["sort"] == "likes"
    d = h.search_gguf_models()[0]
    assert [m["min_gb"] for m in d] == [5.0, 200.0, None] and cagri["sort"] == "downloads"
    repolar["small"] = [NS(rfilename="M.GGUF", size=7e9)]
    surum[0] = 2  # repo güncellendi: önbellek kullanılmaz
    assert h.search_gguf_models()[0][0]["min_gb"] == 7.0
    repolar.pop("small"), repolar.pop("huge")
    with pytest.raises(RuntimeError):
        h.search_gguf_models(fits=True)


def test_bad_sort_rejected():
    assert TestClient(local_app, base_url="http://localhost").post("/api/gguf/hf/search", json={"sort": "x"}).status_code == 422
