"""1.0.23: akış modeli DSpark tahmincisi diskteyse onunla açılır; varsayılan ön bellek 72 GB."""
import json

from app.api import farm
from app.services import gufo_models as g
from test_v114 import _dosya, _katalog, gufo  # noqa: F401
from test_v120 import GB, buyuk  # noqa: F401

KAYIT = {"bayt": 9000, "taslak": None, "akis": True, "dspark": 5000}


def test_drafter_used_when_on_disk(buyuk, tmp_path):  # noqa: F811
    yol, cfg = buyuk
    _katalog([KAYIT])
    [m] = g.listele(cfg)
    assert m["arg"][m["arg"].index("--speculative"):][:2] == ["--speculative", "off"]
    assert m["dosyalar"] == [str(yol)]

    t = _dosya(tmp_path / "ek/dspark.gguf", 5000)
    [m] = g.listele(cfg)
    assert m["arg"] == ["-m", str(yol), "--stream-experts", "--expert-cache-bytes", str(64 * GB),
                        "--speculative", "dspark", "--dspark-model", str(t), "-j", "1", "--cache-ram-bytes", str(2 * GB)]
    assert m["dosyalar"] == [str(yol), str(t)]
    assert g.secim_dosyalari(m["arg"]) == [str(yol), str(t)]
    assert g.akis_gb(m["arg"]) == 64 + g.AKIS_EK_GB + 5


def test_old_catalog_without_drafter_field_is_stale(gufo):  # noqa: F811
    _katalog([{"bayt": 7, "taslak": None, "akis": False}])
    d = g.katalog_oku()
    assert d["zaman"] == 0 and d["yerlesik"]
    _katalog([{**KAYIT, "dspark": "x"}])
    assert g.katalog_oku()["yerlesik"] == []


def test_default_stream_cache():
    with open(farm.DEFAULTS_FILE, encoding="utf-8") as f:
        assert json.load(f)["gufo"]["stream_cache_gb"] == 72
