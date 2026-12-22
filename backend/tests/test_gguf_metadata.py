from pathlib import Path

import pytest

from app.services.gguf_metadata import read_gguf_metadata

MODEL = Path(__file__).resolve().parents[2] / "models" / "PaddleOCR-VL-1.6-GGUF.gguf"


@pytest.mark.skipif(not MODEL.exists(), reason="model dosyası yok")
def test_read_real_file():
    m = read_gguf_metadata(str(MODEL))
    assert m["architecture"] not in ("", "unknown")
    assert m["block_count"] > 0
    assert m["context_length"] > 0
    assert m["tensor_count"] > 0
