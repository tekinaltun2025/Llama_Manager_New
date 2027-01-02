import asyncio

import pytest

from app.api import farm
from app.config import settings
from app.services import manual, speech_models, usage, user_settings, vllm


@pytest.fixture(autouse=True)
def _settings_file(tmp_path, monkeypatch):
    """Testler gerçek backend/data dosyalarını okumaz ve yazmaz."""
    monkeypatch.setattr(user_settings, "FILE", str(tmp_path / "data" / "settings.json"))
    monkeypatch.setattr(usage, "FILE", str(tmp_path / "data" / "usage.json"))
    usage.reset()
    monkeypatch.setattr(speech_models, "FILE", str(tmp_path / "data" / "speech_models.json"))
    monkeypatch.setattr(settings, "SPEECH_STATUS_URL", "")  # canlı ses uygulamasına istek atılmaz
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN_FILE", "")
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN", "")
    monkeypatch.setattr(manual, "FILE", str(tmp_path / "data" / "manual_models.json"))
    manual._durum.clear()
    monkeypatch.setattr(farm, "ACILIS_FILE", str(tmp_path / "data" / "startup_boot.json"))
    farm._acilis_hatalari.clear()
    monkeypatch.setattr(farm, "_acilis_iptal", False)
    monkeypatch.setattr(farm, "SWAP", "http://127.0.0.1:9")  # canlı llama-swap'a dokunulmaz
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", "")  # gerçek LM Studio klasörü taranmaz
    monkeypatch.setattr(farm, "_basla_kilidi", asyncio.Lock())  # her test kendi olay döngüsünde
    farm._durduruluyor.clear()
    monkeypatch.setattr(vllm, "CFG", None)  # gerçek vLLM kurulumu, birimi ve portu testlere karışmasın

    async def npu_yok():
        return 0.0
    monkeypatch.setattr(farm, "_npu_bekleyen_gb", npu_yok)  # canlı NPU birimine bakılmaz
