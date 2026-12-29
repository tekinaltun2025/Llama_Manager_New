"""1.0.30: güvenli niceleme/silme, eşzamanlı başlatma, bağlamlı bellek tahmini, isteğe bağlı geri kaldırma, kalıcı indirmeler."""
import asyncio
import json
import os
import struct
import subprocess
from types import SimpleNamespace as NS

import httpx
import pytest
from fastapi import HTTPException

from app.api import farm, studio
from app.config import settings
from app.models.schemas import ActiveModelProcess, LlamaServerParams, ModelStatus
from app.services import gguf_metadata, hf_downloader as hd, manual, memory, model_links, user_settings
from app.services.process_manager import process_manager
from app.services.studio_manager import StudioManager, studio_manager
from test_v110 import local_app
from test_v125 import d, kos, tur  # noqa: F401
from test_v126 import DATA, Server, _downloader, models  # noqa: F401
from starlette.testclient import TestClient

client = TestClient(local_app, base_url="http://localhost")
GIB = 1024**3
NPU_BEKLEYEN = farm._npu_bekleyen_gb  # conftest testlerde kapatır


def gguf(path, **fields):
    """Yalnızca başlığı olan küçük GGUF."""
    def text(s):
        return struct.pack("<Q", len(s)) + s.encode()

    def value(v):
        if isinstance(v, str):
            return struct.pack("<I", 8) + text(v)
        if isinstance(v, list):
            return struct.pack("<IIQ", 9, 7, len(v)) + struct.pack(f"<{len(v)}?", *v) if isinstance(v[0], bool) else \
                struct.pack("<IIQ", 9, 4, len(v)) + struct.pack(f"<{len(v)}I", *v)
        return struct.pack("<II", 4, v)

    arch = fields.pop("arch", "llama")
    kv = {"general.architecture": arch, **{f"{arch}.{k.replace('__', '.')}": v for k, v in fields.items()}}
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv)) + b"".join(text(k) + value(v) for k, v in kv.items()))
    return str(path)


ORTAK = dict(embedding_length=1024, attention__head_count=8, attention__head_count_kv=2)


# --- 4. bellek tahmini ---

def test_kv_cache_counts_layers_types_and_windows(tmp_path):
    f = gguf(tmp_path / "a.gguf", block_count=4, **ORTAK)
    taban = 4 * 1000 * 2 * (128 + 128)
    assert gguf_metadata.kv_cache_bytes(f, 1000) == taban * 2  # varsayılan f16
    assert gguf_metadata.kv_cache_bytes(f, 1000, "q8_0", "q8_0") == int(taban * 34 / 32)
    f = gguf(tmp_path / "r.gguf", block_count=4, attention__recurrent_layers=[True, True, False, True], **ORTAK)
    assert gguf_metadata.kv_cache_bytes(f, 1000) == taban * 2 / 4
    f = gguf(tmp_path / "s.gguf", block_count=2, attention__sliding_window=100,
             attention__sliding_window_pattern=[True, False], **ORTAK)
    assert gguf_metadata.kv_cache_bytes(f, 10000) == (612 + 10000) * 2 * 256 * 2
    assert gguf_metadata.kv_cache_bytes(f, 10000, n_parallel=0) == (4 * 612 + 10000) * 2 * 256 * 2  # yuva sayısı otomatik


def test_estimate_never_below_old_formula(tmp_path):
    f = gguf(tmp_path / "a.gguf", block_count=4, **ORTAK)
    eski = memory.gerekli_gb([f])
    assert eski == os.path.getsize(f) * 1.2 / GIB
    assert memory.gerekli_gb([f], 8) >= eski
    assert memory.gerekli_gb([f], 100000) == (os.path.getsize(f) + 4 * 100000 * 2 * 256 * 2) / GIB
    (tmp_path / "bozuk.gguf").write_bytes(b"x" * 1000)
    assert memory.gerekli_gb([str(tmp_path / "bozuk.gguf")], 100000) == 1200 / GIB


def test_header_is_reread_only_when_file_changes(tmp_path):
    f = gguf(tmp_path / "a.gguf", block_count=4, **ORTAK)
    gguf_metadata._read_header.cache_clear()
    for _ in range(3):
        assert gguf_metadata.read_gguf_metadata(f)["block_count"] == 4
    assert gguf_metadata._read_header.cache_info().misses == 1
    gguf(tmp_path / "a.gguf", block_count=5, arch="qwen", **ORTAK)
    assert gguf_metadata.read_gguf_metadata(f)["block_count"] == 5


def test_slot_context_is_read_from_command(tmp_path, monkeypatch):
    cfg = tmp_path / "config.yaml"
    cfg.write_text("models:\n  a:\n    cmd: |\n      x -m a.gguf -c 65536 -np 2\n      # -c 1\n"
                   "      -ctkd f32 -ctk q8_0 --cache-type-v q4_0\n  b:\n    cmd: x -m b.gguf\n")
    monkeypatch.setattr(farm, "FARM_CONFIG", str(cfg))
    assert farm._slot_baglam("a") == (65536, "q8_0", "q4_0", 2, False)
    assert farm._slot_baglam("b") == (0, "", "", 0, False)


def test_estimate_endpoint(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(memory, "bos_gb", lambda: 20.0)
    f = gguf(tmp_path / "a.gguf", block_count=4, **ORTAK)
    r = client.post("/api/runner/estimate", json={"model_path": f, "n_ctx": 1048576 * 2}).json()
    assert r == {"need_gb": 8.0, "free_gb": 20.0, "margin_gb": 8, "fits": True}
    assert not client.post("/api/runner/estimate", json={"model_path": "a.gguf", "n_ctx": 1048576 * 4}).json()["fits"]
    g = gguf(tmp_path / "s.gguf", block_count=4, attention__sliding_window=2**20, attention__sliding_window_pattern=2, **ORTAK)
    for ek in ({}, {"n_parallel": 2}, {"type_k": "q8_0", "type_v": "q4_0"}):  # yüklemedeki hesapla aynı
        r = client.post("/api/runner/estimate", json={"model_path": g, "n_ctx": 2**24, **ek}).json()
        assert r["need_gb"] == round(process_manager._need_gb(g, LlamaServerParams(n_ctx=2**24, **ek)), 1)
        sonuc = sonuc + [r["need_gb"]] if ek else [r["need_gb"]]
    assert len(set(sonuc)) == 3
    assert client.post("/api/runner/estimate", json={"model_path": "/etc/passwd", "n_ctx": 1}).status_code in (400, 404)
    assert client.post("/api/runner/estimate", json={"model_path": "yok.gguf", "n_ctx": 1}).status_code == 404


# --- 3. eşzamanlı başlatma ---

def test_second_start_counts_model_still_loading(monkeypatch):
    basla = []

    async def running():
        return {}

    async def start(id_):
        farm._loading.add(id_)
        basla.append(id_)

    async def durum(id_, running):
        return {"durum": "yukleniyor" if id_ in farm._loading else "kapali", "bellek_gb": 0}

    async def bos(*a):
        await asyncio.sleep(0)

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_start", start)
    monkeypatch.setattr(farm, "_item_status", durum)
    monkeypatch.setattr(farm, "yeni_secim", bos)
    monkeypatch.setattr(farm, "_gerekli_gb", lambda i: 30)
    monkeypatch.setattr(farm, "_slot_model", lambda i: None)
    monkeypatch.setattr(farm, "_bos_gb", lambda: 50)
    monkeypatch.setattr(process_manager, "active_processes", {})
    farm._loading.clear()

    async def ikisi():
        return await asyncio.gather(farm.start("standart"), farm.start("Fast"), return_exceptions=True)

    try:
        a, b = asyncio.run(ikisi())
        assert basla == ["standart"] and isinstance(b, HTTPException) and b.status_code == 409
        assert asyncio.run(farm._bekleyen_gb()) == 30 and asyncio.run(farm._bekleyen_gb({"standart"})) == 0
    finally:
        farm._loading.clear()


def test_loading_runner_counts_as_pending(monkeypatch):
    p = ActiveModelProcess(model_name="m", model_path="m", pid=0, port=9001, status=ModelStatus.LOADING,
                           started_at="2026-01-01T00:00:00", log_file="", params=LlamaServerParams())
    monkeypatch.setattr(process_manager, "active_processes", {"m": p})
    monkeypatch.setattr(process_manager, "_need_gb", lambda *a: 12)
    farm._loading.clear()
    assert asyncio.run(farm._bekleyen_gb()) == 12
    p.status = ModelStatus.RUNNING
    assert asyncio.run(farm._bekleyen_gb()) == 0


# --- 2. silme ---

@pytest.mark.parametrize("hata,kod", [(httpx.ConnectError("x"), 200), (httpx.ReadTimeout("x"), 409), (None, 409)])
def test_delete_needs_known_llama_swap_state(tmp_path, monkeypatch, hata, kod):
    monkeypatch.setattr(settings, "MODELS_DIR", str(tmp_path))
    monkeypatch.setattr(process_manager, "active_processes", {})
    (tmp_path / "m.gguf").write_bytes(b"x")

    async def swap(*a, **k):
        if hata:
            raise hata
        return httpx.Response(500, request=httpx.Request("GET", "http://x"))

    monkeypatch.setattr(farm, "_swap", swap)
    assert client.delete("/api/models/m.gguf").status_code == kod
    assert (tmp_path / "m.gguf").exists() == (kod == 409)


# --- 14. gizli modeller ---

def test_hidden_model_can_be_restored(tmp_path, monkeypatch):
    src, dst = tmp_path / "src", tmp_path / "models"
    src.mkdir(), dst.mkdir()
    (src / "m.gguf").write_bytes(b"x")
    monkeypatch.setattr(settings, "MODELS_DIR", str(dst))
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", str(src))
    model_links.hide("m.gguf")
    assert model_links.sync() == [] and client.get("/api/models/hidden").json() == {"hidden": ["m.gguf"]}
    assert client.post("/api/models/hidden/restore", json={"name": "m.gguf"}).status_code == 200
    assert (dst / "m.gguf").exists() and client.get("/api/models/hidden").json() == {"hidden": []}
    assert client.post("/api/models/hidden/restore", json={"name": "m.gguf"}).status_code == 404


# --- 9. isteğe bağlı geri kaldırma ---

def ayarla(*ids):
    user_settings.update({"auto_restart": list(ids)}, None)


def test_off_is_not_restarted_and_releases_lock(d):
    ayarla()
    d.calisan["standart"] = "ready"
    manual.add("standart")
    kos(tur(0))
    assert d.etkin == "only:standart"
    d.calisan.clear()
    kos(*[tur(t) for t in range(5, 200, 5)])
    assert d.basla == [] and manual.load() == [] and d.etkin is None


def test_on_restarts_card_that_was_only_seen_ready(d):
    ayarla("standart")
    kos(*[tur(t) for t in range(0, 100, 5)])
    assert d.basla == []  # hiç açık görülmedi: yüklenmez
    d.calisan["standart"] = "ready"
    kos(tur(100))
    d.calisan.clear()
    kos(tur(105), tur(116))
    assert [i for i, _ in d.basla] == ["standart"]


def test_on_does_not_undo_stop_or_switch(d):
    ayarla("standart", "Fast")
    d.calisan["standart"] = "ready"
    kos(tur(0), lambda: farm.stop("standart"), *[tur(t) for t in range(5, 60, 5)])
    assert d.basla == [] and manual.load() == []
    d.calisan["standart"] = "ready"
    kos(tur(100))
    d.calisan.clear()
    d.calisan["flash-next"] = "ready"  # yerine başkası açıldı
    kos(*[tur(t) for t in range(105, 160, 5)])
    assert d.basla == [] and manual.load() == []


def test_stopping_card_is_not_wanted_again(d):
    ayarla("standart")
    d.calisan["standart"] = "ready"
    farm._durduruluyor.add("standart")
    kos(tur(0))
    assert manual.load() == []


def test_request_right_after_stop_is_wanted_again(d):
    ayarla("standart")
    d.calisan["standart"] = "ready"

    async def istek():  # denetim turu gelmeden bir istek modeli yeniden açtı
        d.calisan["standart"] = "ready"
    kos(tur(0), lambda: farm.stop("standart"), istek, tur(5))
    assert manual.load() == ["standart"]


def test_auto_restart_endpoint(d):
    ayarla()
    manual.add("standart")  # önceden düşmüş
    r = client.post("/api/farm/standart/auto-restart", json={"on": True})
    assert r.status_code == 200 and user_settings.load()["auto_restart"] == ["standart"] and manual.load() == []
    kos(*[tur(t) for t in range(0, 60, 5)])
    assert d.basla == []
    client.post("/api/farm/standart/auto-restart", json={"on": False})
    assert user_settings.load()["auto_restart"] == []
    assert client.post("/api/farm/ocr/auto-restart", json={"on": True}).status_code == 404
    assert client.post("/api/farm/standart/auto-restart", json={"on": 1}).status_code == 400
    ayarla("standart")  # eski kalmış Ayarlar formu seçimi ezmez
    assert client.put("/api/settings", json={"auto_restart": [], "language": "en"}).status_code == 200
    assert user_settings.load()["auto_restart"] == ["standart"]


def test_no_switch_for_card_with_idle_timeout(tmp_path, monkeypatch):
    (tmp_path / "c.yaml").write_text('models:\n  "standart":\n    ttl: 0\n  "flash-next":\n    ttl: 900\n')
    monkeypatch.setattr(farm, "FARM_CONFIG", str(tmp_path / "c.yaml"))
    ayarla("standart", "flash-next")

    def secenek(id_):
        return asyncio.run(farm._item_status(id_, {}))["otomatik"]
    assert secenek("standart") is True and secenek("flash-next") is None
    assert client.post("/api/farm/flash-next/auto-restart", json={"on": True}).status_code == 400
    monkeypatch.setattr(farm, "FARM_CONFIG", str(tmp_path / "yok.yaml"))
    assert secenek("standart") is None


@pytest.mark.parametrize("birim", ["llama-runner-9001", None])
def test_adopted_process_with_unknown_params_is_not_relaunched(monkeypatch, tmp_path, birim):
    p = ActiveModelProcess(model_name="m", model_path="m", pid=2**22 + 5, port=9001, status=ModelStatus.RUNNING,
                           started_at="2026-01-01T00:00:00", log_file="", params=LlamaServerParams(), unit=birim)

    async def exec_(*a, **k):
        return 0, "inactive\n"

    monkeypatch.setattr("app.services.process_manager._exec", exec_)
    monkeypatch.setattr(process_manager, "_units_file", str(tmp_path / "u.json"))
    monkeypatch.setattr(process_manager, "active_processes", {"m": p})
    monkeypatch.setattr(process_manager, "dropped", {})
    monkeypatch.setattr(process_manager, "_guessed", {birim or p.pid})
    asyncio.run(asyncio.wait_for(process_manager._watch_unit("m"), 10))
    assert process_manager.active_processes == {} and process_manager.dropped == {}


def test_loading_npu_model_counts_as_pending(monkeypatch):
    birim, durum = ("active", 0), "yukleniyor"

    async def unit(ad):
        return birim

    async def info():
        return {"durum": durum, "footprint_gb": 6.0}

    monkeypatch.setattr(farm, "_npu_bekleyen_gb", NPU_BEKLEYEN)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_npu_info", info)
    monkeypatch.setattr(process_manager, "active_processes", {})
    farm._loading.clear()
    assert asyncio.run(farm._bekleyen_gb()) == 6
    durum = "acik"
    assert asyncio.run(farm._bekleyen_gb()) == 0
    birim, durum = ("deactivating", 0), "yukleniyor"  # kapanıyor: bellek boşalacak
    assert asyncio.run(farm._bekleyen_gb()) == 0


# --- 1. niceleme ---

@pytest.fixture
def nicele(tmp_path, monkeypatch):
    """Sahte llama-quantize: kaynağı hedefe kopyalar; `betik` ile davranışı değişir."""
    monkeypatch.setattr(settings, "MODELS_DIR", str(tmp_path))
    exe = tmp_path / "quant"
    monkeypatch.setattr(settings, "LLAMA_QUANTIZE_PATH", str(exe))
    (tmp_path / "src.gguf").write_bytes(b"kaynak")
    m = StudioManager()

    async def bitir(job, once=None):
        for _ in range(500):
            if once and job.output:
                once()
                once = None
            if job.finished_at:
                return job.status
            await asyncio.sleep(0.01)
        raise AssertionError("bitmedi")

    def betik(govde):
        exe.write_text("#!/bin/sh\n" + govde)
        exe.chmod(0o755)

    betik('for a; do case "$a" in *.part) echo yeni > "$a";; esac; done')
    return NS(m=m, betik=betik, bitir=bitir, dir=tmp_path)


def test_quantize_renames_when_done(nicele):
    async def run():
        job = nicele.m.start_quantize("src.gguf", "out", "Q4_0")
        assert not (nicele.dir / "out.gguf").exists()
        return await nicele.bitir(job)
    assert asyncio.run(run()) == "done"
    assert (nicele.dir / "out.gguf").read_text() == "yeni\n" and not (nicele.dir / "out.gguf.part").exists()


def test_quantize_failure_and_cancel_leave_nothing(nicele):
    async def run(once=None):
        job = nicele.m.start_quantize("src.gguf", "out", "Q4_0")
        return await nicele.bitir(job, once and (lambda: nicele.m.cancel_job(job.id)))
    nicele.betik("echo x > \"$3\"; exit 3")
    assert asyncio.run(run()) == "failed"
    nicele.betik("echo x > \"$3\"; echo basladi; exec sleep 30")
    assert asyncio.run(run(once=True)) == "cancelled"
    assert sorted(os.listdir(nicele.dir)) == ["quant", "src.gguf"]


def test_cancel_before_process_exists(nicele):
    async def run():
        job = nicele.m.start_quantize("src.gguf", "out", "Q4_0")
        assert nicele.m.cancel_job(job.id)
        return await nicele.bitir(job)
    assert asyncio.run(run()) == "cancelled" and not (nicele.dir / "out.gguf").exists()


def test_quantize_never_overwrites(nicele, monkeypatch):
    monkeypatch.setattr(studio, "studio_manager", nicele.m)
    os.symlink(nicele.dir / "yok", nicele.dir / "kirik.gguf")

    def kod(ad):
        return client.post("/api/studio/quantize", json={"model_path": "src.gguf", "output_name": ad, "method": "Q4_0"}).status_code
    assert kod("src.gguf") == 400 and kod("kirik.gguf") == 409
    assert [kod(ad) for ad in ("", " ", ".gguf", "a/")] == [400] * 4
    assert (nicele.dir / "src.gguf").read_bytes() == b"kaynak"


def test_memory_check_is_for_bench_not_quantize(nicele, monkeypatch):
    monkeypatch.setattr(studio, "studio_manager", nicele.m)
    monkeypatch.setattr(memory, "bos_gb", lambda: 0.0)
    for ad in ("start_quantize", "start_bench"):
        monkeypatch.setattr(nicele.m, ad, lambda *a, **k: NS(to_dict=lambda: {}))
    assert client.post("/api/studio/quantize", json={"model_path": "src.gguf", "output_name": "o", "method": "Q4_0"}).status_code == 200
    assert client.post("/api/studio/bench", json={"model_path": "src.gguf"}).status_code == 409


def test_leftovers_cleaned_and_other_part_files_kept(nicele):
    alt = nicele.dir / "alt"
    alt.mkdir()
    ad = "o.gguf.quantize-%d-0123456789ab.part"
    kalan = ["out.gguf.part", "m.gguf.0123456789ab.part", ad % os.getpid(), "x.gguf.quantize-notlar.part"]
    for n in [*kalan, ad % 2**30]:
        (alt / n).write_text("eski")
    nicele.m.clean_leftovers(str(nicele.dir))
    assert sorted(os.listdir(alt)) == sorted(kalan)
    (nicele.dir / "out.gguf.part").write_text("baskasinin")

    async def run():
        return await nicele.bitir(nicele.m.start_quantize("src.gguf", "out", "Q4_0"))
    assert asyncio.run(run()) == "done" and (nicele.dir / "out.gguf.part").read_text() == "baskasinin"


def test_leftover_still_being_written_is_kept(nicele):
    f = nicele.dir / ("o.gguf.quantize-%d-0123456789ab.part" % 2**30)
    f.write_text("x")
    p = subprocess.Popen(["tail", "-f", str(f)], stdout=subprocess.DEVNULL)
    try:
        nicele.m.clean_leftovers(str(nicele.dir))
        assert f.exists()
    finally:
        p.kill()
        p.wait()
    nicele.m.clean_leftovers(str(nicele.dir))
    assert not f.exists()


def test_two_quantize_jobs_cannot_share_output(nicele):
    async def run():
        job = nicele.m.start_quantize("src.gguf", "out", "Q4_0")
        with pytest.raises(FileExistsError):
            nicele.m.start_quantize("src.gguf", "out.gguf", "Q8_0")
        await nicele.bitir(job)
    asyncio.run(run())


# --- 10 ve 11. indirmeler ---

def test_download_refused_without_disk_space(models, monkeypatch):
    h = _downloader(Server(), "m.gguf")
    monkeypatch.setattr("app.api.gguf.hf_downloader", h)
    monkeypatch.setattr(hd.shutil, "disk_usage", lambda p: NS(free=len(DATA) - 1))
    r = client.post("/api/gguf/download", json={"model_id": "o/r", "filename": "m.gguf"})
    assert r.status_code == 507 and "disk space" in r.json()["detail"] and h.downloads == {}
    (models / "m.gguf.b1.part").write_bytes(DATA[:500])  # inen kısım düşülür
    asyncio.run(h.check_space("o/r", "m.gguf"))
    h.downloads["x"] = hd.DownloadProgress("o/z", "z.gguf", 1000, status="downloading", files=["z.gguf"])
    with pytest.raises(hd.DiskFull):
        asyncio.run(h.check_space("o/r", "m.gguf"))


def test_downloads_survive_restart_and_resume(models):
    server = Server()

    async def ilk():
        h = _downloader(server, "m.gguf")
        server.gate, server.hold = asyncio.Event(), "m.gguf"
        i = h.start_download("o/r", "m.gguf")
        while h.downloads[i].downloaded_bytes < 1000:
            await asyncio.sleep(0.01)
        return i  # panel kapanıyor: süren iş iptal edilir

    async def ikinci(i):
        h = _downloader(server, "m.gguf")
        h.load()
        d = h.downloads[i]
        assert (d.status, d.downloaded_bytes, d.total_bytes) == ("paused", 1000, len(DATA))
        server.hold = None
        assert h.start_download("o/r", "m.gguf") == i
        while h.downloads[i].status in hd.ACTIVE:
            await asyncio.sleep(0.01)
        return h.downloads[i].status

    i = asyncio.run(ilk())
    assert asyncio.run(ikinci(i)) == "completed" and (models / "m.gguf").read_bytes() == DATA
    assert json.loads(open(hd._file()).read())[i]["status"] == "completed"


def test_broken_download_list_is_ignored(models):
    os.makedirs(os.path.dirname(hd._file()), exist_ok=True)
    with open(hd._file(), "w") as f:
        f.write("[1")
    h = hd.HFDownloader()
    h.load()
    assert h.downloads == {}


def test_one_bad_download_entry_does_not_drop_others(models):
    os.makedirs(os.path.dirname(hd._file()), exist_ok=True)
    iyi = {"model_id": "o/r", "filename": "m.gguf", "total_bytes": 5, "status": "completed"}
    with open(hd._file(), "w") as f:
        json.dump({"a": {"yok": 1}, "b": None, "c": {**iyi, "start_time": "x"}, "d": iyi}, f)
    h = hd.HFDownloader()
    h.load()
    h._save()
    assert list(h.downloads) == ["d"] and list(json.load(open(hd._file()))) == ["d"]


# --- 7. sohbet hataları ---

def test_stream_error_is_valid_json(monkeypatch):
    from app.api import chat

    async def url(source, model):
        return "http://model/v1"

    monkeypatch.setattr(chat.farm, "chat_url", url)
    gercek = httpx.AsyncClient
    monkeypatch.setattr(chat.httpx, "AsyncClient", lambda **k: gercek(transport=httpx.MockTransport(
        lambda r: httpx.Response(400, text='{"error": "it\'s \\"bad\\""}\n'))))
    r = client.post("/api/chat", json={"model_name": "standart", "source": "farm", "prompt": "x"})
    assert json.loads(r.text.removeprefix("data: "))["error"].startswith('{"error": "it\'s')


def test_gerekli_gb_pay_buyuk_modelde_sinirli(monkeypatch):
    monkeypatch.setattr(memory, "dosya_bayt", lambda p: 80 * 1024**3)
    assert memory.gerekli_gb(["m"]) == 88
