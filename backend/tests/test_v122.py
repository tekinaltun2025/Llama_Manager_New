"""1.0.22: modelin ulaştığı en yüksek hız."""
import os

from app.api import farm
from app.services import usage
from test_v117 import Fake, NOW


def test_peak_kept_per_model_file_and_saved(monkeypatch):
    dosya = ["A.gguf"]
    monkeypatch.setattr(farm, "_slot_model", lambda i: dosya[0])
    f = Fake(monkeypatch)
    f.step(0, busy=True)
    f.step(2, decoded=80)
    f.step(4, decoded=100)  # yavaşladı: rekor düşmez
    f.step(6, decoded=0, busy=False)
    assert usage._peaks == {"standart|A.gguf": 40.0}
    usage.save(NOW)
    usage.reset()
    usage.load(NOW)
    assert usage._peaks == {"standart|A.gguf": 40.0}
    dosya[0] = "B.gguf"  # karta başka model: kendi rekoru
    f.step(8, busy=True)
    f.step(10, decoded=20)
    assert usage._peaks == {"standart|A.gguf": 40.0, "standart|B.gguf": 10.0}


def test_late_sample_is_not_a_peak(monkeypatch):
    f = Fake(monkeypatch)
    f.step(0, busy=True)
    f.step(2, decoded=80)
    monkeypatch.setattr(usage, "GEC", -1)
    f.step(4, decoded=216)
    monkeypatch.setattr(usage, "GEC", 5)
    f.step(6, decoded=230, busy=False)  # geç örnek ortalama yoluyla da sızmaz
    assert list(usage._peaks.values()) == [40.0]


def test_broken_peak_file_starts_empty():
    os.makedirs(os.path.dirname(usage.FILE))
    with open(usage._peaks_file(), "w", encoding="utf-8") as fh:
        fh.write("[1")
    usage.load(NOW)
    assert usage._peaks == {}
    with open(usage._peaks_file(), "w", encoding="utf-8") as fh:
        fh.write('{"a|A.gguf": NaN, "b|B.gguf": 5}')
    usage.load(NOW)
    assert usage._peaks == {"b|B.gguf": 5.0}
