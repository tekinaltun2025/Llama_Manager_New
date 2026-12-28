"""1.0.38: model klasörü ekleme, kırık kısayol temizliği, klasör seçici."""
import json
import os
import shutil
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.services import model_links, user_settings
from test_v110 import local_app

client = TestClient(local_app, base_url="http://localhost")


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    base, disk = tmp_path / "models", tmp_path / "disk"
    base.mkdir()
    disk.mkdir()
    monkeypatch.setattr(settings, "MODELS_DIR", str(base))
    monkeypatch.setattr(model_links, "_durum", {})
    return base, disk


def put(path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def add(folder):
    r = client.post("/api/models/folders", json={"path": str(folder)})
    assert r.status_code == 200, r.text
    return r.json()["folders"]


def info(folder):
    return next(f for f in client.get("/api/models/folders").json()["folders"] if f["path"] == str(folder))


def names(base):
    return sorted(os.listdir(base))


def test_nested_and_multipart(dirs):
    base, disk = dirs
    put(disk / "a" / "b" / "m.gguf")
    put(disk / "s-00001-of-00002.gguf")
    put(disk / "s-00002-of-00002.gguf")
    put(disk / "half-00001-of-00002.gguf")
    assert add(disk)[0]["scanning"] is True  # yanıt taramadan önce hazırlanır
    assert names(base) == ["m.gguf", "s-00001-of-00002.gguf", "s-00002-of-00002.gguf"]
    assert info(disk) == {"path": str(disk), "builtin": False, "exists": True, "models": 2, "scanning": False}


def test_skips_hidden_and_packages(dirs):
    base, disk = dirs
    for d in (".cache", "node_modules", "site-packages", "__pycache__", "lost+found"):
        put(disk / d / f"{d}.gguf")
    put(disk / "ok.gguf")
    add(disk)
    assert names(base) == ["ok.gguf"]
    put(disk / ".root" / "h.gguf")
    add(disk / ".root")
    assert names(base) == ["h.gguf", "ok.gguf"]


def test_models_dir_is_not_counted(dirs):
    base, disk = dirs
    put(disk / "m.gguf")
    add(disk.parent)
    client.post("/api/models/folders/rescan")
    assert names(base) == ["m.gguf"] and info(disk.parent)["models"] == 1


def test_disk_unplugged_and_back(dirs):
    base, disk = dirs
    put(disk / "m.gguf")
    add(disk)
    disk.rename(disk.parent / "gone")
    model_links.sync()
    assert names(base) == []
    assert info(disk) == {"path": str(disk), "builtin": False, "exists": False, "models": 1, "scanning": False}
    r = client.post("/api/models/folders/rescan").json()["folders"]
    assert r[0]["scanning"] is False and info(disk)["scanning"] is False
    (disk.parent / "gone").rename(disk)
    model_links._state(str(disk))["next"] = float("inf")  # seyreltme beklenmemeli
    assert info(disk)["scanning"] is True
    assert model_links.sync() == ["m.gguf"] and names(base) == ["m.gguf"]
    assert info(disk)["scanning"] is False


def test_deleted_file(dirs):
    base, disk = dirs
    put(disk / "a.gguf")
    put(disk / "b.gguf")
    add(disk)
    (disk / "a.gguf").unlink()
    model_links.sync()
    assert names(base) == ["b.gguf"]


def test_incomplete_multipart_leaves_and_returns(dirs):
    base, disk = dirs
    parts = [put(disk / f"s-0000{i}-of-00003.gguf") for i in (1, 2, 3)]
    tum = [p.name for p in parts]
    add(disk)
    model_links.sync()  # tam set olduğu gibi kalır
    assert names(base) == tum
    parts[1].unlink()
    model_links.sync()
    assert names(base) == [] and client.get("/api/models/").json() == []
    put(parts[1])
    model_links.sync()
    assert names(base) == tum


def test_multipart_regular_files_untouched(dirs):
    base, disk = dirs
    put(base / "r-00001-of-00003.gguf")
    put(base / "r-00002-of-00003.gguf")
    model_links.sync()
    assert names(base) == ["r-00001-of-00003.gguf", "r-00002-of-00003.gguf"]


def test_cleanup_only_removes_dangling_links(dirs):
    base, disk = dirs
    put(base / "regular.gguf", "mine")
    (base / "live.gguf").symlink_to(put(disk / "live.gguf"))
    (base / "dead.gguf").symlink_to(disk / "yok.gguf")
    model_links.sync()
    assert names(base) == ["live.gguf", "regular.gguf"] and (base / "regular.gguf").read_text() == "mine"


def test_remove_folder(dirs, monkeypatch):
    base, disk = dirs
    other = disk.parent / "disk2"  # ortak önekli kardeş klasör
    put(disk / "mine.gguf")
    put(disk / "shared" / "both.gguf")
    put(other / "other.gguf")
    put(base / "regular.gguf")
    add(disk)
    add(disk / "shared")
    add(other)
    assert names(base) == ["both.gguf", "mine.gguf", "other.gguf", "regular.gguf"]
    r = client.delete("/api/models/folders", params={"path": str(disk)})
    assert r.status_code == 200 and [f["path"] for f in r.json()["folders"]] == [str(disk / "shared"), str(other)]
    assert names(base) == ["both.gguf", "other.gguf", "regular.gguf"]
    assert (disk / "mine.gguf").exists() and (disk / "shared" / "both.gguf").exists()
    assert model_links._hidden() == set() and model_links.sync() == []
    # MODEL_SOURCE_DIRS içindeki model de kalır; varsayılan klasör kaldırılamaz
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", str(other))
    assert client.delete("/api/models/folders", params={"path": str(other)}).status_code == 400
    first = client.get("/api/models/folders").json()["folders"][0]
    assert first["builtin"] is True and first["path"] == str(other)


def test_remove_disconnected_folder(dirs):
    base, disk = dirs
    put(disk / "m.gguf")
    add(disk)
    shutil.rmtree(disk)
    assert client.delete("/api/models/folders", params={"path": str(disk)}).status_code == 200
    assert names(base) == []


def remove(folder):
    model_links.sync()
    assert client.delete("/api/models/folders", params={"path": str(folder)}).status_code == 200
    model_links.sync()


def test_remove_folder_with_symlinked_dir(dirs):
    base, disk = dirs
    put(disk / "other" / "m.gguf")
    (disk / "a").mkdir()
    (disk / "a" / "ext").symlink_to(disk / "other")
    add(disk / "a")
    assert names(base) == ["m.gguf"]
    remove(disk / "a")
    assert names(base) == []


def test_remove_folder_with_hf_layout(dirs):
    base, disk = dirs
    blob = put(disk / "hub" / "blobs" / "abc123")
    (disk / "hub" / "snapshots" / "r").mkdir(parents=True)
    (disk / "hub" / "snapshots" / "r" / "model.gguf").symlink_to(blob)
    add(disk / "hub" / "snapshots")
    assert names(base) == ["model.gguf"]
    remove(disk / "hub" / "snapshots")
    assert names(base) == [] and blob.exists()


def test_remove_keeps_model_another_folder_yields(dirs):
    base, disk = dirs
    put(disk / "b" / "m.gguf")
    (disk / "a").mkdir()
    (disk / "a" / "ln").symlink_to(disk / "b")
    add(disk / "b")
    add(disk / "a")
    assert client.delete("/api/models/folders", params={"path": str(disk / "b")}).status_code == 200
    assert names(base) == ["m.gguf"]  # hemen de, sonraki turda da
    model_links.sync()
    assert names(base) == ["m.gguf"]


def test_remove_before_first_scan(dirs):
    base, disk = dirs
    put(disk / "m.gguf")
    add(disk)
    model_links._durum.clear()  # panel yeni açılmış
    assert client.delete("/api/models/folders", params={"path": str(disk)}).status_code == 200
    assert names(base) == []


def test_escaping_links_are_not_followed(dirs):
    base, disk = dirs
    root = disk / "root"
    put(disk / "sibling" / "s.gguf")
    put(disk / "outside.gguf")
    put(root / "m.gguf")
    for name, target in (("up", disk), ("z", "/"), ("p", "/proc"), ("sib", disk / "sibling")):
        (root / name).symlink_to(target)
    walked = [p[0] for p in model_links._walk(str(root), user=True)]
    assert walked == [str(root / "m.gguf"), str(root / "sib" / "s.gguf")]


def test_list_skips_vanished_file(dirs, monkeypatch):
    base, disk = dirs
    put(base / "ok.gguf")
    (base / "gone.gguf").symlink_to(disk / "yok.gguf")
    real_exists = os.path.exists  # var denip stat sırasında kaybolan dosya
    monkeypatch.setattr(os.path, "exists", lambda p: str(p).endswith("gone.gguf") or real_exists(p))
    for url in ("/api/models/", "/api/gguf/models"):
        r = client.get(url)
        assert r.status_code == 200 and [m["name"] for m in r.json()] == ["ok.gguf"], url


def test_pacing(dirs, monkeypatch):
    base, disk = dirs
    saat, walks = [1000.0], []
    monkeypatch.setattr(model_links, "time", SimpleNamespace(monotonic=lambda: saat[0]))
    real_walk = model_links._walk

    def walk(root, user=False):
        walks.append(root)
        saat[0] += 5  # yürüyüş 5 sn sürmüş gibi
        yield from real_walk(root, user)

    monkeypatch.setattr(model_links, "_walk", walk)
    add(disk)
    assert len(walks) == 1
    put(disk / "new.gguf")
    saat[0] += 99
    assert model_links.sync() == [] and len(walks) == 1
    saat[0] += 1
    assert model_links.sync() == ["new.gguf"] and len(walks) == 2
    client.post("/api/models/folders/rescan")
    assert len(walks) == 3
    disk.rename(disk.parent / "gone")
    model_links.sync()
    (disk.parent / "gone").rename(disk)
    model_links.sync()
    assert len(walks) == 4
    client.delete("/api/models/folders", params={"path": str(disk)})
    add(disk)
    assert len(walks) == 5


def test_restore_from_paced_folder(dirs):
    base, disk = dirs
    put(disk / "m.gguf")
    add(disk)
    model_links._state(str(disk))["next"] = float("inf")
    assert client.delete("/api/models/m.gguf").status_code == 200 and names(base) == []
    assert client.post("/api/models/hidden/restore", json={"name": "m.gguf"}).json()["listed"] is True


def test_validation(dirs):
    base, disk = dirs
    put(disk / "file.txt")
    (base / "sub").mkdir()
    add(disk)
    for bad in ("disk", "", str(disk / "yok"), str(disk / "file.txt"), "/", "/proc", "/sys", "/dev",
                str(base), str(base / "sub"), str(disk), str(disk) + "/"):
        assert client.post("/api/models/folders", json={"path": bad}).status_code == 400, bad
    assert client.delete("/api/models/folders", params={"path": "/yok"}).status_code == 400
    assert model_links.folders() == [str(disk)]


def test_browse(dirs):
    base, disk = dirs
    for d in ("b", "A", ".gizli"):
        (disk / d).mkdir()
    put(disk / "m.gguf")
    r = client.get("/api/models/folders/browse", params={"path": str(disk)}).json()
    assert [d["name"] for d in r["dirs"]] == ["A", "b"] and r["parent"] == str(disk.parent) and r["places"]
    assert client.get("/api/models/folders/browse", params={"path": "/"}).json()["parent"] is None
    assert client.get("/api/models/folders/browse").json()["path"] == os.path.expanduser("~")
    for bad in (str(disk / "yok"), str(disk / "m.gguf"), "disk"):
        assert client.get("/api/models/folders/browse", params={"path": bad}).status_code == 400


def test_corrupt_list(dirs):
    path = os.path.join(os.path.dirname(user_settings.FILE), "model_folders.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for text in ("{bozuk", json.dumps({"a": 1}), "5", json.dumps("/abc"), json.dumps(["/a\0b", 3, "rel"])):
        with open(path, "w") as f:
            f.write(text)
        assert model_links.folders() == [] and model_links.sync() == []
        assert client.get("/api/models/folders").json() == {"folders": []}
