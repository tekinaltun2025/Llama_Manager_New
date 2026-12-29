"""1.0.44: model listelerinde yerel / harici disk ayrımı."""
import os

from app.services import model_links


def test_external_follows_link(tmp_path, monkeypatch):
    asil = os.path.realpath
    monkeypatch.setattr(os.path, "realpath", lambda p: "/run/media/u/Disk/a.gguf" if p == "/m/a.gguf" else asil(p))
    assert model_links.is_external("/m/a.gguf")
    assert not model_links.is_external(str(tmp_path / "b.gguf"))
    assert not model_links.is_external("/run/mediax/b.gguf")
