"""1.0.47: motorun yüklemediği hızlandırma (MTP) blokları bellek hesabında sayılmaz."""
import os
import struct

import pytest

from app.api import farm
from app.services import gguf_metadata, memory

GIB = 1024**3


def _gguf(path, tensors, blocks=3, mtp=1, arch="glm5-next"):
    """Tensörlü küçük GGUF; `tensors`: (ad, bayt) listesi, baytlar 32'nin katı."""
    def text(s):
        return struct.pack("<Q", len(s)) + s.encode()

    kv = text("general.architecture") + struct.pack("<I", 8) + text(arch)
    alanlar = {f"{arch}.block_count": blocks, f"{arch}.nextn_predict_layers": mtp}
    kv += b"".join(text(k) + struct.pack("<II", 4, v) for k, v in alanlar.items())
    tablo, yer = b"", 0
    for ad, boy in tensors:
        tablo += text(ad) + struct.pack("<IQIQ", 1, boy, 24, yer)
        yer += boy
    bas = b"GGUF" + struct.pack("<IQQ", 3, len(tensors), 1 + len(alanlar)) + kv + tablo
    path.write_bytes(bas + b"\0" * (-len(bas) % 32 + yer))
    return str(path)


def test_mtp_bloklari_tum_parcalarda_sayilir(tmp_path):
    a = _gguf(tmp_path / "m-00001-of-00002.gguf", [("blk.2.a.weight", 64), ("blk.0.a.weight", 320), ("output.weight", 96)])
    b = _gguf(tmp_path / "m-00002-of-00002.gguf", [("blk.1.a.weight", 32), ("blk.2.nextn.weight", 640)])
    assert gguf_metadata.mtp_bytes([a, b]) == 64 + 640
    boy = os.path.getsize(a) + os.path.getsize(b)
    assert memory.dosya_bayt(a) == boy
    assert memory.gerekli_gb([a]) == pytest.approx((boy - 704) * 1.2 / GIB)
    assert memory.gerekli_gb([a], mtp=True) == pytest.approx(boy * 1.2 / GIB)


@pytest.mark.parametrize("mtp,blocks", [(0, 3), (3, 3)])  # MTP yok; bütün dosya taslak model
def test_mtp_yoksa_ya_da_hepsi_mtp_ise_dosya_tam_sayilir(tmp_path, mtp, blocks):
    assert gguf_metadata.mtp_bytes([_gguf(tmp_path / "m.gguf", [("blk.2.a.weight", 64)], blocks, mtp)]) == 0


def test_bozuk_dosyada_mtp_sifir(tmp_path):
    (tmp_path / "m.gguf").write_bytes(b"x" * 100)
    assert gguf_metadata.mtp_bytes([str(tmp_path / "m.gguf")]) == 0


def test_yarim_dosyada_mtp_sifir(tmp_path):
    f = tmp_path / "m.gguf"
    _gguf(f, [("blk.2.a.weight", 6400), ("blk.0.a.weight", 6400)])
    f.write_bytes(f.read_bytes()[:-10000])
    assert gguf_metadata.mtp_bytes([str(f)]) == 0


@pytest.mark.parametrize("ek,makro,sayilir", [
    ("", "", False),
    ("\n      # --spec-type draft-mtp", "# --spec-type draft-mtp", False),
    (" --spec-type draft-mtp", "", True),
    ("\n      --spec-type ngram-mod\n      --spec-type\n      draft-mtp", "", True),
    ("\n    env:\n      - LLAMA_ARG_SPEC_TYPE=draft-mtp", "", True),
    ("", "--spec-type draft-mtp", True),
])
def test_farm_mtp_yalnizca_aciksa_sayar(tmp_path, monkeypatch, ek, makro, sayilir):
    m = _gguf(tmp_path / "m.gguf", [("blk.0.a.weight", 320), ("blk.2.a.weight", 640)])
    c = tmp_path / "config.yaml"
    c.write_text(f"macros:\n  ls: |\n    llama-server\n    {makro}\nmodels:\n  baska:\n    cmd: x --spec-type draft-mtp\n"
                 f"  standart:\n    cmd: |\n      ${{ls}}\n      -c 8\n      -m {m}{ek}\n")
    monkeypatch.setattr(farm, "FARM_CONFIG", str(c))
    assert farm._slot_baglam("standart")[4] is sayilir
    boy = os.path.getsize(m) - (0 if sayilir else 640)
    assert farm._dosya_gb([m], *farm._slot_baglam("standart")) == pytest.approx(boy * 1.2 / GIB)
