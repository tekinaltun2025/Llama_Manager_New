import pytest

from app.services import user_settings


@pytest.fixture(autouse=True)
def _settings_file(tmp_path, monkeypatch):
    """Testler gerçek backend/data/settings.json dosyasını okumaz ve yazmaz."""
    monkeypatch.setattr(user_settings, "FILE", str(tmp_path / "data" / "settings.json"))
