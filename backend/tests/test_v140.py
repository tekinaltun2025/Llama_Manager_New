"""1.0.40: Fast (Gufo) listesi Farm'da eklenen model klasörlerini de tarar. Gerçek klasör ve ağ kullanılmaz."""
import os
import time
from types import SimpleNamespace

import pytest

from app.services import gufo_models as g, model_links
from test_v114 import PAKET, _dosya, _katalog, _kilit, gufo  # noqa: F401


@pytest.fixture
def disk(tmp_path, monkeypatch, gufo):  # noqa: F811
    monkeypatch.setattr(g, "_onbellek", {})
    d = tmp_path / "disk"
    d.mkdir()
    _ekli(d)
    return d


def _ekli(*klasorler):
    model_links._write_json(model_links._folders_file(), [str(k) for k in klasorler])


def test_draft_from_added_folder(disk, gufo):  # noqa: F811
    ana = _dosya(disk / "q/Q.gguf", 9000)
    taslak = _dosya(disk / "q/dflash-Q.gguf", 5000)
    _katalog([{"bayt": 9000, "taslak": 5000}])
    [m] = g.listele(gufo)
    assert m["arg"] == ["-m", str(ana), "--speculative", "dflash2", "--dflash-model", str(taslak)]


def test_loom_package_from_added_folder(disk, gufo):  # noqa: F811
    kilit = _kilit(_dosya(disk / "p/Muse.gguf", 9000),
                   _dosya(disk / "p/w.safetensors", 7000, (100).to_bytes(8, "little") + b"{"))
    _katalog(loom={PAKET: kilit})
    assert [m["dosya"] for m in g.listele(gufo)] == [PAKET]


def test_unplug_delete_and_return(disk, gufo):  # noqa: F811
    p1 = _dosya(disk / "Q-00001-of-00002.gguf", 9000)
    p2 = _dosya(disk / "Q-00002-of-00002.gguf", 8000)
    _katalog([{"bayt": 17000, "taslak": None}])
    assert g.listele(gufo)[0]["dosya"] == p1.name
    g._onbellek[str(disk)] = (float("inf"), g._onbellek[str(disk)][1])
    p2.rename(disk / "sakla")  # önbellekteki parça diskte yok
    assert g.listele(gufo) == []
    (disk / "sakla").rename(p2)
    disk.rename(disk.parent / "yok")
    assert g.listele(gufo) == []
    (disk.parent / "yok").rename(disk)
    assert g.listele(gufo)[0]["dosya"] == p1.name and g._onbellek[str(disk)][0] != float("inf")


def test_slow_folder_is_walked_rarely(disk, gufo, monkeypatch):  # noqa: F811
    saat, gezilen = [1000.0], []
    monkeypatch.setattr(g, "time", SimpleNamespace(monotonic=lambda: saat[0], time=time.time))
    gercek = g._gez

    def gez(kok, gorulen, eklenen=False):
        if eklenen:
            gezilen.append(kok)
            saat[0] += 5  # tarama 5 sn sürmüş gibi
        return gercek(kok, gorulen, eklenen)

    monkeypatch.setattr(g, "_gez", gez)
    g.tara(gufo)
    saat[0] += 99
    g.tara(gufo)
    assert len(gezilen) == 1
    saat[0] += 1
    g.tara(gufo)
    assert len(gezilen) == 2


def test_hidden_and_escaping_links_skipped(disk, gufo, tmp_path):  # noqa: F811
    kok = disk / "kok"
    _dosya(kok / "ok.gguf", 9000)
    _dosya(kok / ".gizli/h.gguf", 8000)
    _dosya(kok / "node_modules/n.gguf", 7000)
    _dosya(disk / "disarida.gguf", 6000)
    (kok / "ust").symlink_to(disk)
    _ekli(kok)
    dosyalar, _ = g.tara(gufo)
    assert sorted(ad for ad, _ in dosyalar) == ["ok.gguf"]


def test_removed_folder_cache_unused(disk, gufo):  # noqa: F811
    _dosya(disk / "Q.gguf", 9000)
    _katalog([{"bayt": 9000, "taslak": None}])
    assert g.listele(gufo)
    _ekli()
    assert g.listele(gufo) == [] and g._onbellek == {}


def test_hidden_model_stays_out(disk, gufo):  # noqa: F811
    _dosya(disk / "Q.gguf", 9000)
    _katalog([{"bayt": 9000, "taslak": None}])
    model_links.hide("Q.gguf")
    assert g.listele(gufo) == []
    model_links.restore("Q.gguf")
    assert [m["dosya"] for m in g.listele(gufo)] == ["Q.gguf"]


def test_fifo_is_not_opened(tmp_path):
    os.mkfifo(tmp_path / "f.gguf")
    os.utime(tmp_path / "f.gguf", (1, 1))
    assert g._boyut(str(tmp_path / "f.gguf")) is None
