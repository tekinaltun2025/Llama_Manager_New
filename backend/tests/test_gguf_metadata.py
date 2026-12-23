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


def _tiny_gguf(path, file_type):
    import struct
    key = b"general.file_type"
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", len(key)) + key
                     + struct.pack("<II", 4, file_type))
    return str(path)


def test_unknown_file_type_falls_back_to_name(tmp_path):
    assert read_gguf_metadata(_tiny_gguf(tmp_path / "x-IQ4_XS-00001-of-00002.gguf", 119))["file_type"] == "IQ4_XS"
    assert read_gguf_metadata(_tiny_gguf(tmp_path / "model.gguf", 119))["file_type"] == "unknown"
    assert read_gguf_metadata(_tiny_gguf(tmp_path / "Qwen3-bf16.gguf", 119))["file_type"] == "BF16"


def test_mxfp4_and_ternary_labels(tmp_path):
    assert read_gguf_metadata(_tiny_gguf(tmp_path / "gpt-oss-20b-mxfp4.gguf", 119))["file_type"] == "MXFP4"
    assert read_gguf_metadata(_tiny_gguf(tmp_path / "model-TQ1_0.gguf", 119))["file_type"] == "TQ1_0"
    assert read_gguf_metadata(_tiny_gguf(tmp_path / "model-tq2_0.gguf", 119))["file_type"] == "TQ2_0"
