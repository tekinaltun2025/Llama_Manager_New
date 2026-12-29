import os
import re

import pytest
from fastapi.testclient import TestClient

from app.api import farm
from app.main import app

async def local_app(scope, receive, send):  # yerel istemci: giriş denetimi istemez
    await app(dict(scope, client=("127.0.0.1", 50000)), receive, send)


client = TestClient(local_app, base_url="http://localhost", headers={"X-Lang": "tr"})  # mevcut testler Türkçe metin denetler
client_en = TestClient(local_app, base_url="http://localhost")  # başlıksız: varsayılan İngilizce


@pytest.fixture(autouse=True)
def no_npu(monkeypatch):  # NPU kartı bu dosyada gerçek flm/systemctl çağırmasın
    async def info():
        return {"ad": "NPU model", "bellek_gb": None}

    async def stop():
        pass

    monkeypatch.setattr(farm, "_npu_info", info)
    monkeypatch.setattr(farm, "_npu_stop", stop)


@pytest.fixture
def calls(monkeypatch):
    log = []

    async def start(i):
        log.append(("start", i))

    async def stop(i):
        log.append(("stop", i))

    monkeypatch.setattr(farm, "_start", start)
    monkeypatch.setattr(farm, "_stop", stop)
    return log


def test_status_format(monkeypatch):
    async def running():
        return {"flash-next": "ready", "standart": "starting"}

    async def unit(name):
        return ("active" if name == "ema-tts.service" else "inactive", 0)

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *a: [])
    data = client.get("/api/farm/status").json()
    by_id = {o["id"]: o for o in data["ogeler"]}
    assert set(by_id) == {"standart", "Fast", "flash-next", "ocr", "stt", "tts", "tts-hizli", "comfyui"}
    assert by_id["flash-next"]["durum"] == "acik"
    assert by_id["standart"]["durum"] == "yukleniyor"
    assert by_id["comfyui"]["durum"] == "kapali"
    assert by_id["tts"]["durum"] == "acik"
    assert by_id["stt"]["durum"] == "kapali"
    assert set(data["bellek"]) == {"kullanilan_gb", "toplam_gb", "bos_gb", "dilimler"}


def test_unknown_id_404(calls):
    assert client.post("/api/farm/yok/start").status_code == 404
    assert client.post("/api/farm/yok/stop").status_code == 404
    assert client.post("/api/farm/preset/yok").status_code == 404
    assert calls == []


def test_medya_order(calls):
    assert client.post("/api/farm/preset/medya").status_code == 200
    assert calls == [("stop", "standart"), ("stop", "Fast"), ("stop", "flash-next"), ("start", "comfyui")]


def test_start_stop(calls):
    client.post("/api/farm/tts/start")
    client.post("/api/farm/tts/stop")
    assert calls == [("start", "tts"), ("stop", "tts")]


def _status(monkeypatch, running):
    async def run():
        return running

    async def unit(name):
        return ("inactive", 0)

    monkeypatch.setattr(farm, "_swap_running", run)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *a: [])
    return {o["id"]: o["durum"] for o in client.get("/api/farm/status").json()["ogeler"]}


def test_closing_states_are_kapali(monkeypatch):
    farm._loading.add("standart")
    try:
        got = _status(monkeypatch, {"standart": "stopping", "flash-next": "shutdown"})
    finally:
        farm._loading.discard("standart")
    assert got["standart"] == got["flash-next"] == "kapali"


def test_stop_model_clears_loading(monkeypatch):
    async def swap(*a, **k):
        pass

    monkeypatch.setattr(farm, "_swap", swap)
    async def running():
        return {}

    monkeypatch.setattr(farm, "_swap_running", running)
    farm._loading.add("standart")
    client.post("/api/farm/standart/stop")
    assert "standart" not in farm._loading


def test_stt_stop_race_is_silent(monkeypatch):
    async def ex(*a):
        return 0, ""

    def gone(pid):
        raise farm.psutil.NoSuchProcess(pid)

    monkeypatch.setattr(farm, "_exec", ex)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: 123)
    monkeypatch.setattr(farm.psutil, "Process", gone)
    assert client.post("/api/farm/stt/stop").status_code == 200


def test_exec_timeout_kills(monkeypatch):
    import asyncio

    killed = []

    class P:
        returncode = None

        async def communicate(self):
            await asyncio.sleep(10)

        def kill(self):
            killed.append(1)

    async def mk(*a, **k):
        return P()

    async def fast_wait(coro, t):
        coro.close()
        raise asyncio.TimeoutError

    monkeypatch.setattr(farm.asyncio, "create_subprocess_exec", mk)
    monkeypatch.setattr(farm.asyncio, "wait_for", fast_wait)
    assert asyncio.run(farm._exec("x")) == (1, "")
    assert killed == [1]


_YENI = os.path.expanduser("~") + "/Documents/Model_Farm/config.yaml.yeni"
REAL_CONFIG = _YENI if os.path.exists(_YENI) else os.path.expanduser("~") + "/Documents/Model_Farm/config.yaml"


@pytest.fixture
def cfg(monkeypatch, tmp_path):
    import shutil

    md = tmp_path / "models"
    md.mkdir()
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "plain.gguf").write_bytes(b"")
    (md / "plain.gguf").symlink_to(tmp_path / "other" / "plain.gguf")  # mmproj'suz klasör
    for f in ["vis.gguf", "mmproj-vis-F16.gguf", "mmproj-vis-Q8.gguf", "big-00002-of-00002.gguf"]:
        (md / f).write_bytes(b"")
    path = tmp_path / "config.yaml"
    shutil.copy(REAL_CONFIG, path)
    monkeypatch.setattr(farm, "FARM_CONFIG", str(path))
    monkeypatch.setattr(farm.settings, "MODELS_DIR", str(md))

    async def stop(i):
        pass

    monkeypatch.setattr(farm, "_stop", stop)
    return path, md


def _block(text, id_):
    lines = text.split("\n")
    a, b = farm._slot_span(lines, id_)
    return lines[a:b], lines[:a - 1] + lines[b:]


def test_set_model_only_touches_slot(cfg):
    import yaml

    path, md = cfg
    before = path.read_text()
    assert client.post("/api/farm/standart/model", json={"dosya": "plain.gguf"}).status_code == 200
    after = path.read_text()
    old_body, old_rest = _block(before, "standart")
    new_body, new_rest = _block(after, "standart")
    assert old_rest[:] == new_rest  # diğer yuvalar ve yorumlar aynı
    assert not any("--mmproj" in l for l in new_body)  # plain.gguf'un mmproj'u yok
    assert any(l.strip() == f"-m {md.parent / 'other' / 'plain.gguf'}" for l in new_body)
    cmd = yaml.safe_load(after)["models"]["standart"]["cmd"]
    assert "-c 131072" in cmd and "plain.gguf" in cmd


def test_set_model_mmproj_added_when_absent(cfg):
    path, md = cfg
    client.post("/api/farm/flash-next/model", json={"dosya": "plain.gguf"})
    assert "--mmproj" not in "".join(_block(path.read_text(), "flash-next")[0])
    assert client.post("/api/farm/flash-next/model", json={"dosya": "vis.gguf"}).status_code == 200
    body = _block(path.read_text(), "flash-next")[0]
    assert any(l.strip() == f"--mmproj {md / 'mmproj-vis-F16.gguf'}" for l in body)
    assert any("-c 65536" in l for l in body)


def test_set_model_errors(cfg):
    assert client.post("/api/farm/tts/model", json={"dosya": "plain.gguf"}).status_code == 404
    assert client.post("/api/farm/yok/model", json={"dosya": "plain.gguf"}).status_code == 404
    assert client.post("/api/farm/standart/model", json={"dosya": "yok.gguf"}).status_code == 400
    assert client.post("/api/farm/standart/model", json={"dosya": "../x.gguf"}).status_code == 400
    assert client.post("/api/farm/standart/model", json={"dosya": "big-00002-of-00002.gguf"}).status_code == 400


def test_status_has_model_fields(cfg, monkeypatch):
    got = _status(monkeypatch, {})
    data = client.get("/api/farm/status").json()
    by_id = {o["id"]: o for o in data["ogeler"]}
    assert by_id["standart"]["model"].endswith(".gguf") and "model" not in by_id["tts"]
    assert data["modeller"] == [{"dosya": "plain.gguf", "ad": "plain", "harici": False}, {"dosya": "vis.gguf", "ad": "vis", "harici": False}]


def test_ad_strips_ext_and_parts_sorted():
    assert farm._ad("Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf") == "Qwen4-35B-A3B-UD-Q4_K_XL"
    assert farm._ad("x-Q8_0.gguf") == "x-Q8_0"


def test_modeller_sorted_case_insensitive(cfg):
    path, md = cfg
    (md / "Zeta.gguf").write_bytes(b"")
    (md / "alfa-00001-of-00002.gguf").write_bytes(b"")
    assert [m["ad"] for m in farm._modeller()] == ["alfa", "plain", "vis", "Zeta"]


def test_mmproj_prefers_exact_f16_over_bf16(cfg):
    path, md = cfg
    (md / "mmproj-vis-BF16.gguf").write_bytes(b"")
    client.post("/api/farm/standart/model", json={"dosya": "vis.gguf"})
    body = _block(path.read_text(), "standart")[0]
    assert any(l.strip() == f"--mmproj {md / 'mmproj-vis-F16.gguf'}" for l in body)


def test_status_model_resolves_blob_to_listed_name(cfg):
    path, md = cfg
    blob = md.parent / "other" / "lfs-sha256-abc"
    (md / "plain.gguf").unlink()
    (md / "plain.gguf").symlink_to(blob)
    blob.write_bytes(b"")
    _point(path, "standart", blob)
    assert farm._slot_model("standart") == "plain.gguf"
    assert farm._slot_model("flash-next").endswith(".gguf")  # eşleşme yok: basename


def test_set_model_missing_file_400_without_stopping(cfg, monkeypatch):
    path, md = cfg
    stopped = []

    async def stop(i):
        stopped.append(i)

    monkeypatch.setattr(farm, "_stop", stop)
    monkeypatch.setattr(farm, "_listable", lambda: ["gone.gguf"])
    before = path.read_text()
    assert client.post("/api/farm/standart/model", json={"dosya": "gone.gguf"}).status_code == 400
    assert stopped == [] and path.read_text() == before


@pytest.fixture
def mem(monkeypatch, calls):
    """Taklit: boş bellek 20 GB, her model 10 GB gerekir (sığar: 10 <= 20-8 değil -> 12 payı)."""
    state = {"bos": 20.0, "gerekli": 10.0, "durum": {}, "bellek": {}}

    async def item(i, running):
        return {"durum": state["durum"].get(i, "kapali"), "bellek_gb": state["bellek"].get(i)}

    async def running():
        return {}

    monkeypatch.setattr(farm, "_item_status", item)
    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_bos_gb", lambda: state["bos"])
    monkeypatch.setattr(farm, "_gerekli_gb", lambda i: state["gerekli"])
    return state


def test_start_insufficient_memory_409(mem, calls):
    mem["gerekli"] = 13.0  # 13 > 20 - 8
    r = client.post("/api/farm/standart/start")
    assert r.status_code == 409 and "Yeterli bellek yok" in r.json()["detail"]
    assert calls == []


def test_start_sufficient_memory(mem, calls):
    assert client.post("/api/farm/standart/start").status_code == 200
    assert calls == [("start", "standart")]


def test_start_already_open_noop(mem, calls):
    mem["durum"]["standart"] = "acik"
    mem["gerekli"] = 999.0
    assert client.post("/api/farm/standart/start").status_code == 200
    mem["durum"]["standart"] = "yukleniyor"
    assert client.post("/api/farm/standart/start").status_code == 200
    assert calls == []


def test_swap_partner_memory_counted(mem, calls):
    mem["gerekli"] = 13.0
    mem["durum"]["flash-next"], mem["bellek"]["flash-next"] = "acik", 20.0
    assert client.post("/api/farm/standart/start").status_code == 200  # 13 <= 40 - 8
    assert calls == [("start", "standart")]


def test_preset_insufficient_memory_stops_nothing(mem, calls):
    mem["gerekli"] = 13.0
    r = client.post("/api/farm/preset/derin")
    assert r.status_code == 409 and calls == []


def test_status_has_bos_gb(monkeypatch):
    monkeypatch.setattr(farm, "_bos_gb", lambda: 12.34)
    assert client.get("/api/farm/status").json()["bellek"]["bos_gb"] == 12.3


def test_gerekli_gb_sums_parts_and_mmproj(cfg):
    path, md = cfg
    (md / "m-00001-of-00002.gguf").write_bytes(b"x" * 1000)
    (md / "m-00002-of-00002.gguf").write_bytes(b"x" * 500)
    (md / "mmproj-F16.gguf").write_bytes(b"x" * 100)
    _point(path, "standart", f"{md}/m-00001-of-00002.gguf\n      --mmproj {md}/mmproj-F16.gguf")
    assert farm._gerekli_gb("standart") == pytest.approx(1600 * 1.2 / 1024**3)


def _point(path, id_, target):
    lines = path.read_text().split("\n")
    a, b = farm._slot_span(lines, id_)
    for i in range(a, b):
        if re.match(r"^\s*--mmproj\s", lines[i]):
            lines[i] = ""
        if re.match(r"^\s*-m\s", lines[i]):
            lines[i] = f"      -m {target}"
    path.write_text("\n".join(lines))


@pytest.fixture
def kapali(monkeypatch):
    async def running():
        return {}

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_bos_gb", lambda: 100.0)


def test_gerekli_gb_missing_file_400(cfg, kapali):
    path, md = cfg
    _point(path, "flash-next", f"{md}/silinmis.gguf")
    r = client.post("/api/farm/flash-next/start")
    assert r.status_code == 400 and "Model dosyası bulunamadı: silinmis.gguf" in r.json()["detail"]
    r = client.post("/api/farm/preset/derin")
    assert r.status_code == 400 and "silinmis.gguf" in r.json()["detail"]


def test_gerekli_gb_unreadable_config_400(cfg, kapali):
    path, md = cfg
    path.unlink()
    r = client.post("/api/farm/standart/start")
    assert r.status_code == 400 and r.json()["detail"] == "Çiftlik ayar dosyası okunamadı."


def test_gerekli_gb_missing_part_400(cfg, kapali):
    path, md = cfg
    (md / "m-00001-of-00002.gguf").write_bytes(b"x")
    _point(path, "flash-next", f"{md}/m-00001-of-00002.gguf")
    r = client.post("/api/farm/flash-next/start")
    assert r.status_code == 400 and "m-00001-of-00002.gguf" in r.json()["detail"]


def test_status_bos_gb_error_keeps_other_fields(monkeypatch):
    def boom():
        raise OSError

    monkeypatch.setattr(farm, "_bos_gb", boom)
    b = client.get("/api/farm/status").json()["bellek"]
    assert b["bos_gb"] is None and b["toplam_gb"] is not None


def test_broken_symlinks_skipped(cfg):
    path, md = cfg
    (md / "kirik.gguf").symlink_to(md / "yok-hedef.gguf")
    assert "kirik.gguf" not in farm._listable() and "vis.gguf" in farm._listable()
    r = client.get("/api/models/")
    assert r.status_code == 200 and "kirik.gguf" not in [m["name"] for m in r.json()]
    r = client.get("/api/gguf/models")
    assert r.status_code == 200 and "kirik.gguf" not in [m["name"] for m in r.json()]


def test_kapat_preset(calls):
    assert client.post("/api/farm/preset/kapat").status_code == 200
    assert calls == [("stop", "standart"), ("stop", "Fast"), ("stop", "flash-next"), ("stop", "ocr"), ("stop", "comfyui"), ("stop", "tts-hizli")]
    assert client.post("/api/farm/lmstudio/start").status_code == 404


def test_ocr_mmproj_exact_match_and_hidden(cfg):
    path, md = cfg
    for f in ["doc.gguf", "doc-mmproj.gguf", "a-mmproj-F16.gguf"]:
        (md / f).write_bytes(b"")
    assert "doc-mmproj.gguf" not in farm._listable()
    assert client.post("/api/farm/ocr/model", json={"dosya": "doc.gguf"}).status_code == 200
    body = _block(path.read_text(), "ocr")[0]
    assert any(l.strip() == f"--mmproj {md / 'doc-mmproj.gguf'}" for l in body)
    assert any("-c 16384" in l for l in body)


@pytest.fixture
def stt(monkeypatch, tmp_path):
    d1, d2 = tmp_path / "w1", tmp_path / "w2"
    d1.mkdir(), d2.mkdir()
    (d1 / "buzz.ggml.bin").write_bytes(b"x" * 100)
    (d2 / "turbo.bin").write_bytes(b"x" * 50)
    (d2 / "kirik.bin").symlink_to(d2 / "yok")
    monkeypatch.setattr(farm, "STT_DIRS", [str(d1), str(d2)])
    monkeypatch.setattr(farm, "STT_ENV", str(tmp_path / "stt.env"))
    monkeypatch.setattr(farm, "STT_DEFAULT", str(d1 / "buzz.ggml.bin"))
    return tmp_path


def test_stt_model_select(stt, calls):
    assert farm._stt_yol().endswith("buzz.ggml.bin")
    assert client.post("/api/farm/stt/model", json={"dosya": "turbo.bin"}).status_code == 200
    assert calls == [("stop", "stt")]
    assert (stt / "stt.env").read_text() == f"STT_MODEL={stt / 'w2' / 'turbo.bin'}\n"
    assert client.post("/api/farm/stt/model", json={"dosya": "kirik.bin"}).status_code == 400
    assert client.post("/api/farm/stt/model", json={"dosya": "../x.bin"}).status_code == 400
    assert sorted(farm._stt_modeller()) == ["buzz.ggml.bin", "turbo.bin"]


def test_stt_memory_and_missing_file(stt, calls, monkeypatch):
    client.post("/api/farm/stt/model", json={"dosya": "turbo.bin"})
    assert farm._gerekli_gb("stt") == pytest.approx(50 * 1.2 / 1024**3)
    (stt / "w2" / "turbo.bin").unlink()
    with pytest.raises(farm.HTTPException):
        farm._gerekli_gb("stt")


def test_dilimler(monkeypatch):
    async def item(i, running):
        return {"id": i, "ad": i, "durum": "acik" if i == "standart" else "kapali",
                "bellek_gb": 40.0 if i == "standart" else None}

    class M:
        ram_used, ram_total = 60 * 1024, 100 * 1024

    async def metrics():
        return M()

    async def running():
        return {}

    monkeypatch.setattr(farm, "_item_status", item)
    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm.hardware_monitor, "get_all_metrics", metrics)
    monkeypatch.setattr(farm, "_bos_gb", lambda: 30.0)
    d = client.get("/api/farm/status").json()["bellek"]["dilimler"]
    assert d == [{"id": "system", "ad": "Sistem ve uygulamalar", "gb": 30.0}, {"id": "standart", "ad": "standart", "gb": 40.0},
                 {"id": "free", "ad": "Boş", "gb": 30.0}]


def test_gpu_kib_smoke():
    assert farm._gpu_kib(os.getpid(), set()) >= 0


def test_set_model_non_string_400(stt, calls):
    for yol in ("stt", "standart"):
        for v in (["a"], 5, None, {"x": 1}):
            assert client.post(f"/api/farm/{yol}/model", json={"dosya": v}).status_code == 400
    assert calls == []


def test_exec_adds_xdg_runtime_dir(monkeypatch):
    import asyncio

    seen = {}

    class P:
        returncode = 0

        async def communicate(self):
            return b"", b""

    async def mk(*a, **k):
        seen.update(k["env"])
        return P()

    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.setattr(farm.asyncio, "create_subprocess_exec", mk)
    asyncio.run(farm._exec("x"))
    assert seen["XDG_RUNTIME_DIR"] == f"/run/user/{os.getuid()}"
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/ozel")
    asyncio.run(farm._exec("x"))
    assert seen["XDG_RUNTIME_DIR"] == "/ozel"


def test_systemctl_failure_502(monkeypatch):
    async def ex(*a):
        return 5, ""

    monkeypatch.setattr(farm, "_exec", ex)
    r = client.post("/api/farm/tts-hizli/start")
    assert r.status_code == 502 and r.json()["detail"] == "Servis başlatılamadı: Hızlı ses (Supertonic)"
    r = client.post("/api/farm/tts/stop")
    assert r.status_code == 502 and r.json()["detail"] == "Servis durdurulamadı: Doğal ses"


def _runner_proc(monkeypatch, name="PaddleOCR-VL-1.6-GGUF.gguf", pid=4242, port=9001, status="running"):
    from types import SimpleNamespace as NS

    monkeypatch.setattr(farm.process_manager, "get_all_processes",
                        lambda: [NS(model_name=name, model_path=f"/m/{name}", pid=pid, port=port, status=NS(value=status))] if name else [])
    monkeypatch.setattr(farm, "_rss_gb", lambda pids: 2.5 * len(pids) if pids and set(pids) <= {pid, 7} else None)
    monkeypatch.setattr(farm.psutil, "pid_exists", lambda p: p == pid)


def test_runner_process_in_status(monkeypatch):
    class M:
        ram_used, ram_total = 60 * 1024, 100 * 1024

    async def metrics():
        return M()

    async def running():
        return {}

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm.hardware_monitor, "get_all_metrics", metrics)
    monkeypatch.setattr(farm, "_bos_gb", lambda: 30.0)
    monkeypatch.setattr(farm, "_slot_model", lambda i: "PaddleOCR-VL-1.6-GGUF.gguf" if i == "ocr" else "x.gguf")
    _runner_proc(monkeypatch)
    d = client.get("/api/farm/status").json()
    assert d["runner"] == []  # karta eşleşen süreç alt bölümde çıkmaz
    ocr = next(o for o in d["ogeler"] if o["id"] == "ocr")
    assert ocr["durum"] == "acik" and ocr["bellek_gb"] == 2.5 and ocr["runner_acik"] is True
    assert ocr["runner_id"] == "PaddleOCR-VL-1.6-GGUF.gguf" and ocr["runner_port"] == 9001
    dil = d["bellek"]["dilimler"]
    assert [x for x in dil if x["gb"] == 2.5] == [{"id": "runner:PaddleOCR-VL-1.6-GGUF.gguf", "ad": "Belge okuma", "gb": 2.5}]  # tek dilim, kart adıyla
    assert dil[0]["gb"] == 67.5  # 100 - 30 - 2.5

    _runner_proc(monkeypatch, name="baska-model.gguf")  # hiçbir kartla eşleşmeyen
    d = client.get("/api/farm/status").json()
    assert [r["ad"] for r in d["runner"]] == ["baska-model"]
    assert {"id": "runner:baska-model.gguf", "ad": "baska-model", "gb": 2.5} in d["bellek"]["dilimler"]


def test_runner_empty_and_stop(monkeypatch):
    _runner_proc(monkeypatch, name=None)
    assert client.get("/api/farm/status").json()["runner"] == []
    got = []

    async def unload(n):
        got.append(n)
        return n == "a.gguf"

    monkeypatch.setattr(farm.process_manager, "unload_model", unload)
    assert client.post("/api/farm/runner/a.gguf/stop").status_code == 200
    assert client.post("/api/farm/runner/b.gguf/stop").status_code == 404
    assert got == ["a.gguf", "b.gguf"]


def test_stop_card_stops_runner_process(monkeypatch):
    async def running():
        return {}

    got = []

    async def unload(n):
        got.append(n)
        return True

    swap_stops = []

    async def swap_stop(i):
        swap_stops.append(i)

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_slot_model", lambda i: "PaddleOCR-VL-1.6-GGUF.gguf")
    _runner_proc(monkeypatch)
    monkeypatch.setattr(farm.process_manager, "unload_model", unload)
    monkeypatch.setattr(farm, "_stop", swap_stop)
    assert client.post("/api/farm/ocr/stop").status_code == 200
    assert got == ["PaddleOCR-VL-1.6-GGUF.gguf"] and swap_stops == []


def test_kapat_stops_runner_processes(monkeypatch, calls):
    _runner_proc(monkeypatch)
    got = []

    async def unload(n):
        got.append(n)
        return True

    monkeypatch.setattr(farm.process_manager, "unload_model", unload)
    assert client.post("/api/farm/preset/kapat").status_code == 200
    assert got == ["PaddleOCR-VL-1.6-GGUF.gguf"]
    got.clear()
    client.post("/api/farm/preset/medya")
    assert got == []


def _item(monkeypatch, running, **kw):
    _runner_proc(monkeypatch, **kw)

    async def r():
        return running

    monkeypatch.setattr(farm, "_swap_running", r)
    monkeypatch.setattr(farm, "_slot_model", lambda i: "PaddleOCR-VL-1.6-GGUF.gguf" if i == "ocr" else "x.gguf")
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *a: [7])
    return client.get("/api/farm/status").json()


def test_failed_or_dead_runner_not_matched(monkeypatch):
    for kw in ({"status": "failed"}, {"pid": 0}):
        d = _item(monkeypatch, {}, **kw)
        ocr = next(o for o in d["ogeler"] if o["id"] == "ocr")
        assert ocr["durum"] == "kapali" and "runner_id" not in ocr and not ocr["runner_acik"]
        assert [r["id"] for r in d["runner"]] == ["PaddleOCR-VL-1.6-GGUF.gguf"]


def test_runner_and_swap_both_open(monkeypatch):
    d = _item(monkeypatch, {"ocr": "ready"})
    ocr = next(o for o in d["ogeler"] if o["id"] == "ocr")
    assert ocr["runner_id"] == "PaddleOCR-VL-1.6-GGUF.gguf" and ocr["bellek_gb"] == 5.0
    assert d["runner"] == []


def test_card_stop_both_and_failure(monkeypatch, calls):
    _item(monkeypatch, {"ocr": "ready"})
    got = []

    async def unload(n):
        got.append(n)
        return False

    monkeypatch.setattr(farm.process_manager, "unload_model", unload)
    r = client.post("/api/farm/ocr/stop")
    assert calls == [("stop", "ocr")] and got and r.status_code == 502 and "Durdurulamadı" in r.json()["detail"]
    monkeypatch.setattr(farm.process_manager, "get_all_processes", lambda: [])
    assert client.post("/api/farm/ocr/stop").status_code == 200


def test_kapat_continues_after_error(monkeypatch):
    _runner_proc(monkeypatch)
    got = []

    async def bad(id_):
        got.append(id_)
        if id_ == "standart":
            raise RuntimeError("x")

    async def unload(n):
        got.append(n)
        return True

    monkeypatch.setattr(farm, "_stop", bad)
    monkeypatch.setattr(farm.process_manager, "unload_model", unload)
    r = client.post("/api/farm/preset/kapat")
    assert got == ["standart", "Fast", "flash-next", "ocr", "comfyui", "tts-hizli", "PaddleOCR-VL-1.6-GGUF.gguf"]
    assert r.status_code == 502 and "Ana model" in r.json()["detail"]


@pytest.fixture
def _kartlar(monkeypatch):
    async def running():
        return {}

    async def unit(name):
        return ("inactive", 0)

    monkeypatch.setattr(farm, "_swap_running", running)
    monkeypatch.setattr(farm, "_unit", unit)
    monkeypatch.setattr(farm, "_listener_pid", lambda port: None)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *a: [])


def _names(c):
    return {o["id"]: o["ad"] for o in c.get("/api/farm/status").json()["ogeler"]}


def test_i18n_card_names_default_english(_kartlar):
    assert _names(client_en)["standart"] == "Main model"


def test_i18n_card_names_turkish_header(_kartlar):
    assert _names(client)["standart"] == "Ana model"


def test_i18n_error_detail_both_languages():
    assert client_en.post("/api/farm/yok/start").json()["detail"] == "Unknown item"
    r = client.post("/api/farm/yok/start")
    assert r.status_code == 404 and r.json()["detail"] == "Bilinmeyen öğe"
    assert client_en.post("/api/farm/yok/start", headers={"X-Lang": "de"}).json()["detail"] == "Unknown item"
