"""1.0.14: Gufo kartında model seçimi. Gerçek model, gerçek gufo ve ağ kullanılmaz."""
import asyncio
import hashlib
import json
import os
import subprocess
import time

import httpx
import pytest

from app.api import farm
from app.config import settings
from app.services import gufo_models as g
from test_farm import calls, client, mem  # noqa: F401

PAKET = "loom-fun/Muse-loom"
S = "a" * 64
BETIK = os.path.join(os.path.dirname(__file__), "..", "..", "deploy", "gufo-serve.sh")


def _dosya(yol, boyut, bas=b"GGUF"):
    yol.parent.mkdir(parents=True, exist_ok=True)
    with open(yol, "wb") as f:
        f.write(bas + os.urandom(boyut - len(bas)))
        os.fsync(f.fileno())
    os.utime(yol, (1, 1))  # 30 saniyeden yeni dosya listelenmez
    return yol


def _kilit(*yollar):
    return [[y.name, y.stat().st_size, hashlib.sha256(y.read_bytes()).hexdigest()] for y in yollar]


def _katalog(yerlesik=(), loom=None):
    os.makedirs(os.path.dirname(g._katalog_dosyasi()), exist_ok=True)
    g._yaz(g._katalog_dosyasi(), json.dumps({"zaman": time.time(), "yerlesik": list(yerlesik), "loom": loom or {}}))


@pytest.fixture
def gufo(tmp_path, monkeypatch):
    """Sahte disk, depo ve gufo: `model install` paketi installed.json'a yazar, çağrıyı kaydeder."""
    monkeypatch.setenv("GUFO_MODELS_DIR", str(tmp_path / "depo"))
    monkeypatch.setattr(settings, "MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(settings, "MODEL_SOURCE_DIRS", str(tmp_path / "lm"))
    ikili = tmp_path / "gufo"
    kayit = json.dumps({"schema": 1, "models": [{"id": "muse", "source": PAKET, "components": [
        {"role": "checkpoint", "files": [{"path": "checkpoint/Muse.gguf"}, {"path": "checkpoint/dflash-Muse.gguf"}, {"path": "model.json"}]}]}]})
    ikili.write_text(f"""#!/bin/bash
cd "$GUFO_MODELS_DIR"
echo "$@" >> cagri; ls blobs >> cagri
mkdir -p muse/checkpoint; echo x > muse/model.json
for b in blobs/*; do [ $(stat -c %s $b) = 9000 ] && ln $b muse/checkpoint/Muse.gguf || ln $b muse/checkpoint/dflash-Muse.gguf; done
echo '{kayit}' > installed.json
""")
    ikili.chmod(0o755)
    cfg = {"bin": str(ikili), "state_file": str(tmp_path / "model.args"), "dirs": [str(tmp_path / "ek")], "loom_tag": "strix-halo"}
    monkeypatch.setattr(farm, "GUFO", cfg)
    monkeypatch.setattr(farm, "_gufo_hazirlik", {"ad": None, "hata": None})
    monkeypatch.setattr(g, "MODELLER", [])
    return cfg


def _loom(tmp_path, monkeypatch):
    """Diskte tam duran bir Loom paketi; kilit ağ yerine buradan okunur."""
    kilit = _kilit(_dosya(tmp_path / "lm/a/Muse.gguf", 9000), _dosya(tmp_path / "lm/a/dflash-Muse.gguf", 5000))

    async def oku(c, paket):
        return kilit

    monkeypatch.setattr(g, "_kilit", oku)
    _katalog(loom={PAKET: kilit})
    return kilit


def test_builtin_multipart_with_draft(tmp_path, gufo):
    p1 = _dosya(tmp_path / "lm/q/Q-00001-of-00002.gguf", 9000)
    p2 = _dosya(tmp_path / "lm/q/Q-00002-of-00002.gguf", 8000)
    (tmp_path / "models").mkdir()
    for p in (p1, p2):
        (tmp_path / "models" / p.name).symlink_to(p)
    _katalog([{"bayt": 17000, "taslak": 5000}, {"bayt": 17000, "taslak": None}, {"bayt": 1, "taslak": None}])
    [m] = g.listele(gufo)
    assert (m["ad"], m["dosya"], m["arg"]) == ("Q", p1.name, ["-m", str(p1)])
    t = _dosya(tmp_path / "ek/draft.gguf", 5000)
    assert g.listele(gufo)[0]["arg"] == ["-m", str(p1), "--speculative", "dflash2", "--dflash-model", str(t)]
    p2.unlink()
    assert g.listele(gufo) == []


def test_unusable_files_and_too_big_models_hidden(tmp_path, gufo, monkeypatch):
    _katalog([{"bayt": b, "taslak": None} for b in (1 << 20, 6000, 7000)])
    seyrek = tmp_path / "lm/seyrek.gguf"
    seyrek.parent.mkdir()
    with open(seyrek, "wb") as f:
        f.write(b"GGUF")
        f.truncate(1 << 20)
    _dosya(tmp_path / "lm/sifir.gguf", 6000, bas=b"\0\0\0\0")
    _dosya(tmp_path / "lm/x.gguf.part", 7000)
    os.utime(seyrek, (1, 1))
    os.utime(_dosya(tmp_path / "lm/yeni.gguf", 7000))
    with open(_dosya(tmp_path / "lm/sonu.gguf", 7000), "r+b") as f:
        f.seek(7000 - 4096)
        f.write(bytes(4096))
    os.utime(tmp_path / "lm/sonu.gguf", (1, 1))
    _dosya(tmp_path / "lm/a\nb/y.gguf", 7000)
    _dosya(tmp_path / os.fsdecode(b"lm/\xff") / "z.gguf", 7000)
    assert g.listele(gufo) == []
    _dosya(tmp_path / "lm/x.gguf", 7000)
    assert [m["ad"] for m in g.listele(gufo)] == ["x"]
    monkeypatch.setattr(g.psutil, "virtual_memory", lambda: type("M", (), {"total": 8 * 1024**3})())
    assert g.listele(gufo) == []


def test_loom_needs_every_file_and_builtin_wins(tmp_path, gufo, monkeypatch):
    _loom(tmp_path, monkeypatch)
    [m] = g.listele(gufo)
    assert (m["dosya"], m["ad"], m["arg"], m["loom"]) == (PAKET, "Muse (Loom)", ["--model", PAKET], True)
    d = g.katalog_oku()
    _katalog([{"bayt": 9000, "taslak": None}], d["loom"])
    assert [m["loom"] for m in g.listele(gufo)] == [False]
    _katalog(loom=d["loom"])
    (tmp_path / "lm/a/dflash-Muse.gguf").unlink()
    assert g.listele(gufo) == []


def test_catalog_refresh_filters_and_keeps_old_on_failure(gufo, monkeypatch):
    paketler = [{"id": "loom-fun/a", "tags": ["strix-halo"]}, {"id": "loom-fun/b", "tags": ["strix-halo"]},
                {"id": "loom-fun/yok", "tags": ["strix-halo"]}, {"id": "loom-fun/780m", "tags": []},
                {"id": "loom-fun/resim", "tags": ["strix-halo"], "pipeline_tag": "text-to-image"}]

    def yanit(istek):
        yol = istek.url.path
        if yol == "/api/models":
            return httpx.Response(200, json=paketler)
        if "/b/" in yol:
            return httpx.Response(500)
        if "/a/" in yol:
            return httpx.Response(200, json={"files": [{"origin": "@checkpoint/w.gguf", "size": 5, "sha256": S},
                                                       {"origin": "@checkpoint/x.json", "size": 1, "sha256": S}]})
        return httpx.Response(404)

    async def yerlesik(_):
        raise RuntimeError("yok")

    monkeypatch.setattr(g, "_istemci", lambda: httpx.AsyncClient(base_url=g.HF, transport=httpx.MockTransport(yanit)))
    monkeypatch.setattr(g, "_yerlesik", yerlesik)
    os.makedirs(os.path.dirname(g._katalog_dosyasi()))
    g._yaz(g._katalog_dosyasi(), json.dumps({"zaman": 1, "yerlesik": [{"bayt": 7, "taslak": None, "akis": False}],
                                             "loom": {"loom-fun/b": [["b.gguf", 1, S]], "loom-fun/silinen": [["c.gguf", 1, S]]}}))
    asyncio.run(g.katalog_yenile(gufo))
    assert g.katalog_oku() == {"zaman": 1, "yerlesik": [{"bayt": 7, "taslak": None, "akis": False}],
                               "loom": {"loom-fun/a": [["w.gguf", 5, S]], "loom-fun/b": [["b.gguf", 1, S]]}}


def test_pick_writes_state_and_restarts_only_gufo(tmp_path, gufo, calls, mem, monkeypatch):
    p = _dosya(tmp_path / "lm/Q.gguf", 9000)
    _katalog([{"bayt": 9000, "taslak": None}])
    g.MODELLER[:] = g.listele(gufo)
    assert client.post("/api/farm/qwen4-gufo/model", json={"dosya": "yok.gguf"}).status_code == 400
    assert client.post("/api/farm/qwen4-gufo/model", json={"dosya": "Q.gguf"}).status_code == 200
    assert calls == []  # kapalıyken yalnızca seçilir
    assert open(gufo["state_file"]).read() == f"-m\n{p}\n"
    assert (farm._slot_model("qwen4-gufo"), farm._slot_files("qwen4-gufo")) == ("Q.gguf", [str(p)])

    async def acik():
        return {"qwen4": "ready", "qwen4-gufo": "ready"}

    monkeypatch.setattr(farm, "_swap_running", acik)
    assert client.post("/api/farm/qwen4-gufo/model", json={"dosya": "Q.gguf"}).status_code == 200
    assert calls == [("stop", "qwen4-gufo"), ("start", "qwen4-gufo")]


def test_too_big_pick_changes_nothing_while_running(tmp_path, gufo, calls, monkeypatch):
    p = _dosya(tmp_path / "lm/Q.gguf", 9000)
    g.MODELLER[:] = [{"dosya": "Q.gguf", "ad": "Q", "arg": ["-m", str(p)], "dosyalar": [], "loom": False}]
    g.secim_yaz(gufo["state_file"], ["-m", "/eski.gguf"])

    async def acik():
        return {"qwen4-gufo": "ready"}

    monkeypatch.setattr(farm, "_swap_running", acik)
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *n: [7])
    monkeypatch.setattr(farm, "_rss_gb", lambda pids: 30.0)
    monkeypatch.setattr(farm, "_bos_gb", lambda: 10.0)
    monkeypatch.setattr(farm.memory, "dosya_bayt", lambda f: boyut * 1024**3)
    boyut = 30  # 36 GB gerekir, 10 + 30 - 8 = 32 var
    assert client.post("/api/farm/qwen4-gufo/model", json={"dosya": "Q.gguf"}).status_code == 409
    assert (calls, farm._slot_model("qwen4-gufo")) == ([], "eski.gguf")
    boyut = 25  # 30 GB: Gufo'nun kendi belleği sayılınca sığar
    assert client.post("/api/farm/qwen4-gufo/model", json={"dosya": "Q.gguf"}).status_code == 200
    assert calls == [("stop", "qwen4-gufo"), ("start", "qwen4-gufo")]


def test_same_file_name_listed_once(tmp_path, gufo):
    _dosya(tmp_path / "lm/a/Q.gguf", 9000)
    _dosya(tmp_path / "lm/b/Q.gguf", 8000)
    _katalog([{"bayt": 9000, "taslak": None}, {"bayt": 8000, "taslak": None}])
    assert [m["dosyalar"] for m in g.listele(gufo)] == [[str(tmp_path / "lm/a/Q.gguf")]]


@pytest.mark.parametrize("bas,gecerli", [((50).to_bytes(8, "little") + b"{", True), ((50).to_bytes(8, "little") + b"x", False),
                                         ((9000).to_bytes(8, "little") + b"{", False), (bytes(8) + b"{", False)])
def test_safetensors_header(tmp_path, bas, gecerli):
    assert (g._boyut(str(_dosya(tmp_path / "w.safetensors", 9000, bas))) == 9000) is gecerli


def test_multipart_loom_memory_counted_once(tmp_path, gufo):
    for i in (1, 2):
        _dosya(tmp_path / f"depo/m/UD/W-0000{i}-of-00002.gguf", 9000)
    _dosya(tmp_path / "depo/m/draft.gguf", 5000)
    (tmp_path / "depo/installed.json").write_text(json.dumps({"models": [{"id": "m", "source": PAKET, "components": [
        {"files": [{"path": "UD/W-00001-of-00002.gguf"}, {"path": "UD/W-00002-of-00002.gguf"}]}, {"files": [{"path": "draft.gguf"}]}]}]}))
    g.secim_yaz(gufo["state_file"], ["--model", PAKET])
    assert farm._gerekli_gb("qwen4-gufo") == pytest.approx(23000 * 1.2 / 1024**3)


def test_broken_state_and_cache_files_ignored(gufo):
    with open(gufo["state_file"], "wb") as f:
        f.write(b"-m\n/\xff.gguf\n")
    assert farm._slot_model("qwen4-gufo") is None
    saglam = {"zaman": 5, "yerlesik": [{"bayt": 7, "taslak": None, "akis": False}], "loom": {"p": [["a", 1, S]]}}
    _katalog()
    for d, bos in ((saglam, False), ({**saglam, "zaman": "x"}, True), ({**saglam, "yerlesik": [{"bayt": 7}]}, True),
                   ({**saglam, "loom": {"p": [["a", 1]]}}, True), ({**saglam, "loom": []}, True)):
        g._yaz(g._katalog_dosyasi(), json.dumps(d))
        assert g.katalog_oku() == ({"zaman": 0, "yerlesik": [], "loom": {}} if bos else saglam)


@pytest.mark.parametrize("govde", [[], {"files": None}, {"files": [{"origin": "@c/w.gguf", "size": 5, "sha256": None}]}])
def test_unexpected_lock_is_a_package_info_error(gufo, monkeypatch, govde):
    yanit = httpx.MockTransport(lambda _: httpx.Response(200, json=govde))
    monkeypatch.setattr(g, "_istemci", lambda: httpx.AsyncClient(base_url=g.HF, transport=yanit))
    with pytest.raises(farm.HTTPException) as e:
        asyncio.run(g.hazirla(PAKET, gufo))
    assert e.value.status_code == 502


def test_link_wrong_size_blob_repeated_sha_and_cancel(tmp_path, gufo):
    y = _dosya(tmp_path / "lm/w.gguf", 9000)
    sha = hashlib.sha256(y.read_bytes()).hexdigest()
    blob, dur = tmp_path / "depo/blobs" / sha, g.threading.Event()
    dur.set()
    g._bagla([(str(y), 9000, sha)], dur)  # iptal edildi: bağ kurulmaz
    assert not blob.exists()
    dur.clear()
    g._bagla([(str(y), 9000, sha)] * 2, dur)
    assert os.path.samefile(y, blob)
    blob.unlink()
    blob.write_bytes(b"x")
    with pytest.raises(farm.HTTPException) as e:
        g._bagla([(str(y), 9000, sha)], dur)
    assert e.value.status_code == 409 and "w.gguf" in e.value.detail and blob.read_bytes() == b"x"


def test_start_without_a_pick_is_refused(gufo):
    with pytest.raises(farm.HTTPException) as e:
        farm._gerekli_gb("qwen4-gufo")
    assert e.value.status_code == 400


def _sec_ve_bekle(cfg):
    async def calis():
        g.MODELLER[:] = g.listele(cfg)
        await farm.set_model("qwen4-gufo", {"dosya": PAKET})
        with pytest.raises(farm.HTTPException) as e:  # aynı anda tek hazırlık
            await farm.set_model("qwen4-gufo", {"dosya": PAKET})
        ara = await farm._item_status("qwen4-gufo", {})
        await asyncio.gather(*farm._tasks)
        return e.value.status_code, ara["hazirlanan"], await farm._item_status("qwen4-gufo", {})

    return asyncio.run(calis())


def test_loom_pick_links_verified_files_then_installs(tmp_path, gufo, calls, mem_yok, monkeypatch):
    kilit = _loom(tmp_path, monkeypatch)
    kod, ara, son = _sec_ve_bekle(gufo)
    assert (kod, ara, son["hazirlanan"], son["hata"], son["model"]) == (409, "Muse (Loom)", None, None, PAKET)
    assert open(gufo["state_file"]).read() == f"--model\n{PAKET}\n"
    cagri = open(tmp_path / "depo/cagri").read().split("\n")
    assert cagri[0] == f"model install {PAKET}"
    assert sorted(cagri[1:3]) == sorted(k[2] for k in kilit)  # kurulumdan önce bütün ağırlıklar bağlı
    assert os.path.samefile(tmp_path / "lm/a/Muse.gguf", tmp_path / "depo/blobs" / kilit[0][2])
    assert [os.path.basename(f) for f in farm._slot_files("qwen4-gufo")] == ["Muse.gguf", "dflash-Muse.gguf"]
    assert farm._gerekli_gb("qwen4-gufo") == pytest.approx(14000 * 1.2 / 1024**3)
    monkeypatch.setattr(g, "hazirla", None)  # kurulu paket yeniden hazırlanmaz
    assert client.post("/api/farm/qwen4-gufo/model", json={"dosya": PAKET}).status_code == 200


@pytest.mark.parametrize("bozuk", ["sha", "guncellendi"])
def test_loom_failure_keeps_old_pick(tmp_path, gufo, calls, mem_yok, monkeypatch, bozuk):
    kilit = _loom(tmp_path, monkeypatch)
    g.secim_yaz(gufo["state_file"], ["-m", "/eski.gguf"])
    asil = g.listele

    def listele(cfg):  # liste çıktıktan sonra paket değişir
        out = asil(cfg)
        kilit[0][1 if bozuk == "guncellendi" else 2] = 1 if bozuk == "guncellendi" else "0" * 64
        return out

    monkeypatch.setattr(g, "listele", listele)
    _, _, son = _sec_ve_bekle(gufo)
    assert ("corrupted" if bozuk == "sha" else "not on the disk") in son["hata"]
    assert (son["model"], son["hazirlanan"]) == ("eski.gguf", None)
    assert not os.path.exists(tmp_path / "depo/cagri")
    assert client.post("/api/farm/qwen4-gufo/start").status_code == 400  # eski.gguf yok; eski hazırlık hatası silinir
    assert farm._gufo_hazirlik["hata"] is None


@pytest.fixture
def mem_yok(monkeypatch):
    async def bos():
        return {}

    monkeypatch.setattr(farm, "_swap_running", bos)


def test_status_lists_models_without_network(gufo, mem_yok, monkeypatch):
    def yasak(*a, **k):
        raise AssertionError

    for ad in ("_istemci", "_gufo", "tara"):
        monkeypatch.setattr(g, ad, yasak)
    g.MODELLER[:] = [{"dosya": "x.gguf", "ad": "x", "arg": [], "dosyalar": [], "loom": False}]
    r = client.get("/api/farm/status").json()
    assert r["gufo_modeller"] == [{"dosya": "x.gguf", "ad": "x"}]
    assert next(o for o in r["ogeler"] if o["id"] == "qwen4-gufo")["model"] is None


def test_process_memory_not_mixed_with_main_model(gufo, monkeypatch):
    g.secim_yaz(gufo["state_file"], ["-m", "/m.gguf"])
    monkeypatch.setattr(farm, "_slot_model", lambda _: "m.gguf")  # iki kartta aynı dosya
    surecler = {7: "/x/gufo serve llm --served-model-name qwen4-gufo -m /m.gguf", 8: "/x/llama-server -m /m.gguf"}
    monkeypatch.setattr(farm, "_pids_by_cmd", lambda *n: [p for p, c in surecler.items() if all(x in c for x in n)])
    monkeypatch.setattr(farm, "_rss_gb", lambda pids: float(sum(pids)))
    for id_, pid in (("qwen4-gufo", 7.0), ("qwen4", 8.0)):
        assert asyncio.run(farm._item_status(id_, {id_: "ready"}))["bellek_gb"] == pid


def test_main_and_gufo_do_not_free_each_other(mem, calls):
    mem["gerekli"] = 13.0  # boş 20, pay 8: tek başına sığmaz
    mem["durum"], mem["bellek"] = {"qwen4": "acik"}, {"qwen4": 20.0}
    assert client.post("/api/farm/qwen4-gufo/start").status_code == 409
    mem["gerekli"] = 12.0
    assert client.post("/api/farm/qwen4-gufo/start").status_code == 200


def test_serve_script_passes_picked_arguments(tmp_path):
    ikili = tmp_path / "gufo"
    ikili.write_text('#!/bin/bash\nprintf "%s|" "$@" "${LD_LIBRARY_PATH-yok}"\n')
    ikili.chmod(0o755)
    durum = tmp_path / "model.args"
    ortam = {**os.environ, "LD_LIBRARY_PATH": "/x"}
    r = subprocess.run([BETIK, ikili, durum, "--port", "1"], capture_output=True, text=True, env=ortam)
    assert r.returncode == 1 and "Pick one" in r.stderr
    g.secim_yaz(str(durum), ["-m", "/a b/x.gguf"])
    r = subprocess.run([BETIK, ikili, durum, "--port", "1"], capture_output=True, text=True, env=ortam)
    assert r.stdout == "serve|llm|--port|1|-m|/a b/x.gguf|yok|"


def test_definitions_gufo_section_optional_and_checked(tmp_path):
    f = tmp_path / "d.json"

    def hata(degistir):
        d = json.load(open(farm.DEFAULTS_FILE, encoding="utf-8"))
        degistir(d)
        f.write_text(json.dumps(d))
        return farm.load_definitions(str(f))[1]

    def eski(d):  # 1.0.13 biçimi
        del d["gufo"]
        for i in d["items"]:
            i.pop("engine", None)

    assert hata(eski) is None
    assert hata(lambda d: d.pop("gufo")) is not None  # engine var, bölüm yok
    assert hata(lambda d: d["gufo"].update(dirs="x")) is not None
