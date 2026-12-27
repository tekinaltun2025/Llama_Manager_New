"""mmproj eşleştirme: indirme adı ve model başına projektör seçimi. Ağ yok."""
import asyncio
import os

import pytest

from app.api import farm
from app.config import settings
from app.services import hf_downloader as hd
from app.services.gguf_metadata import detect_mmproj, find_mmproj


@pytest.fixture
def md(tmp_path, monkeypatch):
    d = tmp_path / "models"
    d.mkdir()
    monkeypatch.setattr(settings, "MODELS_DIR", str(d))
    return d


def _touch(d, *names):
    d.mkdir(parents=True, exist_ok=True)
    for n in names:
        (d / n).write_bytes(b"")


def _found(d, model):
    p = find_mmproj(str(d / model))
    return p and os.path.basename(p)


@pytest.mark.parametrize("model_id, filename, saved", [
    ("u/Qwen4-35B-GGUF", "mmproj-F16.gguf", "Qwen4-35B-mmproj-F16.gguf"),
    ("u/Qwen4-35B-gguf", "sub/mmproj-F16.GGUF", "Qwen4-35B-mmproj-F16.gguf"),
    ("u/Qwen4-35B-GGUF", "qwen4-35b-mmproj-F16.gguf", "qwen4-35b-mmproj-F16.gguf"),
    ("u/Qwen4-35B-GGUF", "Qwen4-35B-Q4_K_M.gguf", "Qwen4-35B-Q4_K_M.gguf"),
    ("u/Foo-i1-GGUF", "Foo.mmproj-Q8_0.gguf", "Foo.mmproj-Q8_0.gguf"),
    ("u/Foo-Coder-GGUF", "Foo.mmproj-Q8_0.gguf", "Foo-Coder-Foo.mmproj-Q8_0.gguf"),
])
def test_dest_name(md, model_id, filename, saved):
    assert hd._dest(model_id, filename) == str(md / saved)


def test_downloads_of_generic_mmproj_do_not_collide(md):
    async def run():
        d = hd.HFDownloader()

        async def idle(progress, lock):
            pass

        d._download = idle
        d.start_download("u/A-GGUF", "mmproj-F16.gguf")
        d.start_download("u/B-GGUF", "mmproj-F16.gguf")
        _touch(md, "C-mmproj-F16.gguf")
        with pytest.raises(FileExistsError):
            d.start_download("u/C-GGUF", "mmproj-F16.gguf")

    asyncio.run(run())


@pytest.mark.parametrize("repo, filename, model", [
    ("u/Qwen4-35B-GGUF", "mmproj-F16.gguf", "Qwen4-35B-Q4_K_M.gguf"),
    ("u/Qwen3.5-9B-GGUF", "mmproj-Qwen3.5-9B-BF16.gguf", "Qwen3.5-9B-Q4_K_M.gguf"),
    ("u/Swift-Qwen3.8-GGUF", "mmproj-F16.gguf", "Swift-Qwen3.8-UD-IQ3_S-00001-of-00002.gguf"),
    ("u/Foo-i1-GGUF", "Foo.mmproj-Q8_0.gguf", "Foo.i1-Q4_K_M.gguf"),
])
def test_downloaded_mmproj_is_found_in_models_dir(md, repo, filename, model):
    saved = hd._dest(repo, filename)
    _touch(md, model, "other-Q8_0.gguf", os.path.basename(saved))
    assert find_mmproj(str(md / model)) == saved
    assert find_mmproj(str(md / "other-Q8_0.gguf")) is None


@pytest.mark.parametrize("mm, model", [
    ("mmproj-F16.gguf", "a.gguf"),
    ("mmproj.gguf", "a.gguf"),
    ("DeepSeek-V4-mmproj-F16.gguf", "DeepSeek-V4.1-Flash.gguf"),
    ("mmproj-Qwen3-BF16.gguf", "Qwen3.5-9B.gguf"),
    ("mmproj-Qwen-F16.gguf", "Qwen3.gguf"),
    ("Qwen4-35B-mmproj-F16.gguf", "Qwen4-35B-Coder-Q4_K_M.gguf"),
    ("mmproj-gemma-4-BF16.gguf", "gemma-4-E4B-it-Q4_K_M.gguf"),
    ("Model-mmproj-model-f16.gguf", "model-other-Q4_K_M.gguf"),
])
def test_foreign_mmproj_in_models_dir_is_ignored(md, mm, model):
    _touch(md, mm, model)
    assert find_mmproj(str(md / model)) is None
    assert detect_mmproj(str(md), model) is None


def test_exact_then_name_then_f16(md):
    _touch(md, "m-v-Q4_K_M.gguf", "mmproj-m-F16.gguf", "mmproj-m-v-BF16.gguf", "mmproj-m-v-F16.gguf")
    assert _found(md, "m-v-Q4_K_M.gguf") == "mmproj-m-v-F16.gguf"
    _touch(md, "m-v-Q4_K_M-mmproj.gguf")
    assert _found(md, "m-v-Q4_K_M.gguf") == "m-v-Q4_K_M-mmproj.gguf"
    _touch(md, "PaddleOCR-VL-1.6-GGUF.gguf", "PaddleOCR-VL-1.6-GGUF-mmproj.gguf")
    assert _found(md, "PaddleOCR-VL-1.6-GGUF.gguf") == "PaddleOCR-VL-1.6-GGUF-mmproj.gguf"


@pytest.mark.parametrize("files, model", [
    # kendi klasörü, parçalı model + yardımcı + genel ad
    (["m-00001-of-00002.gguf", "m-00002-of-00002.gguf", "dflash-m.gguf", "mtp-m.gguf", "mmproj-F16.gguf"],
     "m-00001-of-00002.gguf"),
    # ad tutmuyor ama klasörde tek model
    (["DeepSeek-V4-0731-MIX.gguf", "DeepSeek-V4-Vision-Exp-mmproj-BF16.gguf"], "DeepSeek-V4-0731-MIX.gguf"),
])
def test_own_folder_fallback(md, tmp_path, files, model):
    own = tmp_path / "X-GGUF"
    _touch(own, *files)
    _touch(own / "helpers", "other.gguf")
    (md / model).symlink_to(own / model)
    assert find_mmproj(str(md / model)) == str(own / files[-1])


def test_own_folder_with_two_models_gives_none(md, tmp_path):
    own = tmp_path / "X-GGUF"
    _touch(own, "a.gguf", "b.gguf", "mmproj-F16.gguf")
    assert find_mmproj(str(own / "a.gguf")) is None


def test_models_dir_behind_symlink(md, tmp_path, monkeypatch):
    _touch(md, "a.gguf", "mmproj-F16.gguf")
    (tmp_path / "link").symlink_to(md)
    monkeypatch.setattr(settings, "MODELS_DIR", str(tmp_path / "link"))
    assert find_mmproj(str(tmp_path / "link" / "a.gguf")) is None


def test_set_slot_model_drops_stale_mmproj(md, tmp_path, monkeypatch):
    _touch(md, "a.gguf", "mmproj-F16.gguf")
    path = tmp_path / "config.yaml"
    path.write_text('models:\n  "s":\n    cmd: |\n      srv\n      -m /old.gguf\n      --mmproj /old-mm.gguf\n')
    monkeypatch.setattr(farm, "FARM_CONFIG", str(path))
    farm._set_slot_model("s", "a.gguf")
    assert f"-m {md / 'a.gguf'}" in path.read_text() and "--mmproj" not in path.read_text()


@pytest.mark.parametrize("model, mm", [
    ("Foo.Q4_K_M.gguf", "Foo.mmproj-f16.gguf"),
    ("Model.i1-Q4_K_M.gguf", "Model.mmproj-f16.gguf"),
])
def test_dot_separated_names(md, model, mm):
    _touch(md, model, mm)
    assert _found(md, model) == mm


def test_projector_next_to_the_link(md, tmp_path, monkeypatch):
    own = tmp_path / "X-GGUF"
    _touch(own, "X-Q4_K_M.gguf", "mmproj-F16.gguf")
    (md / "X-Q4_K_M.gguf").symlink_to(own / "X-Q4_K_M.gguf")
    _touch(md, "X-mmproj-F16.gguf")
    path = tmp_path / "config.yaml"
    path.write_text('models:\n  "s":\n    cmd: |\n      srv\n      -m /old.gguf\n')
    monkeypatch.setattr(farm, "FARM_CONFIG", str(path))
    farm._set_slot_model("s", "X-Q4_K_M.gguf")  # ad eşleşmesi kendi klasöründeki genel addan önce
    assert f"--mmproj {md / 'X-mmproj-F16.gguf'}" in path.read_text()


def test_quants_of_one_model_count_once(md, tmp_path):
    own = tmp_path / "X-GGUF"
    _touch(own, "a-Q4_K_M.gguf", "a.i1-Q8_0.gguf", "a-UD-IQ2_XXS.gguf", "imatrix.gguf", "mmproj-F16.gguf")
    assert find_mmproj(str(own / "a-Q4_K_M.gguf")) == str(own / "mmproj-F16.gguf")


def test_foreign_link_does_not_override_own_projector(md, tmp_path):
    own, other = tmp_path / "X-GGUF", tmp_path / "Y-GGUF"
    _touch(own, "X-Q4_K_M.gguf", "mmproj-F16.gguf")
    _touch(other, "mmproj-X-BF16.gguf")
    (md / "X-Q4_K_M.gguf").symlink_to(own / "X-Q4_K_M.gguf")
    (md / "mmproj-X-BF16.gguf").symlink_to(other / "mmproj-X-BF16.gguf")
    assert find_mmproj(str(md / "X-Q4_K_M.gguf")) == str(own / "mmproj-F16.gguf")
    (own / "mmproj-F16.gguf").unlink()  # kendi projektörü yoksa kısayol kullanılır
    assert find_mmproj(str(md / "X-Q4_K_M.gguf")) == str(md / "mmproj-X-BF16.gguf")
