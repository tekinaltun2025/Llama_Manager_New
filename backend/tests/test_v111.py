import os

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from test_v110 import local_app
from app.services import model_links


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    base, src = tmp_path / "models", tmp_path / "src"
    base.mkdir()
    (src / "pub" / "repo").mkdir(parents=True)
    monkeypatch.setattr(settings, "MODELS_DIR", str(base))
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", str(src))
    return base, src / "pub" / "repo"


def test_links_new_models_only(dirs):
    base, repo = dirs
    for f in ("a.gguf", "mmproj-a.gguf", "dflash-a.gguf", "s-00001-of-00002.gguf", "s-00002-of-00002.gguf",
              "half-00001-of-00002.gguf", "same.gguf"):
        (repo / f).write_text("x")
    (base / "same.gguf").write_text("mine")
    (repo / "dongu").symlink_to(repo.parent)
    assert sorted(model_links.sync()) == ["a.gguf", "s-00001-of-00002.gguf"]
    assert sorted(os.listdir(base)) == ["a.gguf", "s-00001-of-00002.gguf", "s-00002-of-00002.gguf", "same.gguf"]
    assert (base / "same.gguf").read_text() == "mine"
    assert model_links.sync() == []


def test_moved_model_replaces_broken_link(dirs):
    base, repo = dirs
    (base / "a.gguf").symlink_to(repo / "eski" / "a.gguf")
    (repo / "a.gguf").write_text("x")
    assert model_links.sync() == ["a.gguf"] and (base / "a.gguf").read_text() == "x"


def test_deleted_link_stays_hidden(dirs):
    base, repo = dirs
    (repo / "a.gguf").write_text("x")
    (repo.parent / "kopya").mkdir()
    (repo.parent / "kopya" / "a.gguf").write_text("y")
    model_links.sync()
    assert TestClient(local_app, base_url="http://localhost").delete("/api/models/a.gguf").status_code == 200
    assert model_links.sync() == [] and os.listdir(base) == [] and (repo / "a.gguf").exists()


def test_empty_source_or_missing_dir(dirs, monkeypatch):
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", "")
    assert model_links.sync() == []
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", "/yok/boyle")
    assert model_links.sync() == []


def test_odd_names_do_not_stop_scan(dirs):
    base, repo = dirs
    (repo / "0-00001-of-00000.gguf").write_text("x")
    open(os.fsencode(repo) + b"/bad\xff.gguf", "w").close()
    (repo / "z.gguf").write_text("x")
    assert model_links.sync() == ["z.gguf"]


def test_relative_source(dirs, monkeypatch):
    base, repo = dirs
    (repo / "a.gguf").write_text("x")
    monkeypatch.chdir(repo.parent)
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", "repo")
    assert model_links.sync() == ["a.gguf"] and (base / "a.gguf").exists() and model_links.sync() == []
