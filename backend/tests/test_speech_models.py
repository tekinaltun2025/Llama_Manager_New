"""Ses modelleri listesi: sahte kaynak kendi boş portunda; gerçek uygulamaya istek atılmaz."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace as NS

import pytest

from app.config import settings
from app.services import speech_models
from test_farm import client_en as client

MODEL = {"id": "stt-1", "kind": "stt", "name": "Test STT", "role": "main", "location": "local",
         "device": "gpu", "running": True, "detail": "ok"}


@pytest.fixture
def kaynak(monkeypatch):
    s = NS(govde={"app": "Test app", "version": "1.0", "models": [MODEL]}, kod=200, gecikme=0, istek=[], baslik=[], hedef="/baska")

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            s.istek.append(self.path)
            s.baslik.append(self.headers)
            time.sleep(s.gecikme)
            ham = s.govde if isinstance(s.govde, bytes) else json.dumps(s.govde).encode()
            self.send_response(s.kod)
            self.send_header("Location", s.hedef)
            self.end_headers()
            self.wfile.write(ham)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.handle_error = lambda *a: None  # istemci erken kapatınca gürültü olmasın
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "SPEECH_STATUS_URL", f"http://127.0.0.1:{srv.server_port}/speech-models")

    def kapat():
        srv.shutdown()
        srv.server_close()

    s.kapat = kapat
    yield s
    kapat()


def al(**kw):
    r = client.get("/api/speech-models", **kw)
    assert r.status_code == 200
    return r.json()


def test_online(kaynak):
    assert al() == {"app": "Test app", "version": "1.0", "models": [MODEL], "source_online": True}


def test_offline_shows_last_list_all_off(kaynak):
    al()
    kaynak.kapat()
    d = al()
    assert not d["source_online"] and d["app"] == "Test app"
    assert d["models"] == [{**MODEL, "running": False}]


def test_offline_without_cache(kaynak):
    kaynak.kapat()
    assert al() == {"app": "", "version": "", "models": [], "source_online": False}


@pytest.mark.parametrize("govde", [b"{broken", [], {"models": "x"}, b" " * (speech_models.EN_BUYUK + 1)])
def test_bad_body_counts_as_offline(kaynak, govde):
    al()
    kaynak.govde = govde
    d = al()
    assert not d["source_online"] and [m["running"] for m in d["models"]] == [False]


def test_fields_are_filtered_and_truncated(kaynak):
    uzun = "x" * 5000
    kaynak.govde = {"app": uzun, "version": uzun, "extra": 1, "models": [
        "junk", {"id": "", "name": "no id"}, {"id": "a"},
        {**MODEL, "name": uzun, "detail": uzun, "secret": "s", "kind": "llm", "device": ["gpu"], "running": "yes"},
        MODEL,  # aynı kimlik ikinci kez
    ]}
    d = al()
    assert (len(d["app"]), len(d["version"])) == (40, 20)
    [m] = d["models"]
    assert set(m) == set(MODEL) and (len(m["name"]), len(m["detail"])) == (80, 160)
    assert m["kind"] is None and m["device"] is None and m["running"] is False


def test_redirect_not_followed(kaynak):
    kaynak.kod = 302
    assert not al()["source_online"]
    assert kaynak.istek == ["/speech-models"]


def test_slow_source_times_out(kaynak, monkeypatch):
    monkeypatch.setattr(speech_models, "ZAMAN_ASIMI", 0.2)
    kaynak.gecikme = 0.6
    assert not al()["source_online"]


def test_url_comes_only_from_setting(kaynak):
    al(params={"url": "http://127.0.0.1:9/x"})
    assert kaynak.istek == ["/speech-models"]


@pytest.mark.parametrize("url", ["http://example.com/x", "http://8.8.8.8/x", "file:///etc/hostname"])
def test_non_private_url_is_not_requested(monkeypatch, url):
    cagri = []

    async def kaydet(u):
        cagri.append(u)
        return {"app": "", "version": "", "models": []}

    monkeypatch.setattr(speech_models, "_iste", kaydet)
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN", "sample-secret")
    monkeypatch.setattr(settings, "SPEECH_STATUS_URL", url)
    assert not al()["source_online"] and cagri == []


def test_empty_url_turns_feature_off(kaynak, monkeypatch):
    al()
    monkeypatch.setattr(settings, "SPEECH_STATUS_URL", "")
    assert al()["models"] == []


def test_corrupt_cache_is_ignored(kaynak):
    al()
    with open(speech_models.FILE, "w") as f:
        f.write("{nope")
    kaynak.kapat()
    assert al()["models"] == []


def test_token_from_file_is_sent_and_reread(kaynak, monkeypatch, tmp_path):
    dosya = tmp_path / "control.token"
    dosya.write_text("  sample-secret-1\n")
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN_FILE", str(dosya))
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN", "unused-value")  # dosya önceliklidir
    r = client.get("/api/speech-models")
    dosya.write_text("sample-secret-2")
    al()
    ilk, ikinci = kaynak.baslik
    assert (ilk["Authorization"], ikinci["Authorization"]) == ("Bearer sample-secret-1", "Bearer sample-secret-2")
    assert ilk["Origin"] is None and ilk["Referer"] is None and ilk["Host"].startswith("127.0.0.1:")
    assert "secret" not in r.text
    with open(speech_models.FILE) as f:
        assert "secret" not in f.read()


def test_token_value_without_file(kaynak, monkeypatch):
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN", "sample-secret")
    al()
    assert kaynak.baslik[0]["Authorization"] == "Bearer sample-secret"


@pytest.mark.parametrize("icerik", [None, b"x" * 513, b"a\nb", "ş".encode()])
def test_unusable_token_file_sends_no_token(kaynak, monkeypatch, tmp_path, icerik):
    dosya = tmp_path / "control.token"
    if icerik is not None:
        dosya.write_bytes(icerik)
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN_FILE", str(dosya))
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN", "unused-value")
    assert al()["source_online"] and kaynak.baslik[0]["Authorization"] is None


@pytest.mark.parametrize("kod", [401, 403])
def test_auth_error_is_reported(kaynak, monkeypatch, kod, capsys):
    al()
    monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN", "sample-secret")
    kaynak.kod = kod
    r = client.get("/api/speech-models")
    d = r.json()
    assert d["source_error"] == "auth" and not d["source_online"]
    assert [m["running"] for m in d["models"]] == [False]
    cikti = capsys.readouterr()
    assert "sample-secret" not in r.text + cikti.out + cikti.err


def test_token_does_not_follow_redirect(kaynak, monkeypatch):
    gelen = []

    class Diger(BaseHTTPRequestHandler):
        def do_GET(self):
            gelen.append(self.headers["Authorization"])
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass

    diger = ThreadingHTTPServer(("127.0.0.1", 0), Diger)
    threading.Thread(target=diger.serve_forever, daemon=True).start()
    try:
        monkeypatch.setattr(settings, "SPEECH_STATUS_TOKEN", "sample-secret")
        kaynak.kod, kaynak.hedef = 302, f"http://127.0.0.1:{diger.server_port}/x"
        assert not al()["source_online"]
        assert gelen == [] and len(kaynak.baslik) == 1
    finally:
        diger.shutdown()
        diger.server_close()
