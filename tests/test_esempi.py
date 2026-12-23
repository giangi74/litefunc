import http.server
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from openlambda import main
from openlambda.server import crea_app

ESEMPI = Path(__file__).parent.parent / "dati/funzioni"


@pytest.fixture
def pubblica_esempio(dati, ambienti, monkeypatch):
    monkeypatch.setenv("OPENLAMBDA_DATI", str(dati))
    monkeypatch.setenv("OPENLAMBDA_AMBIENTI", str(ambienti))

    def _pubblica(nome):
        shutil.copytree(ESEMPI / nome / "bozza", dati / "funzioni" / nome / "bozza")
        main(["pubblica", nome])
        return TestClient(crea_app(dati, ambienti), base_url="http://localhost:8080")

    return _pubblica


def test_somma(pubblica_esempio, capsys):
    client = pubblica_esempio("somma")
    assert capsys.readouterr().out == "somma 0001\n"
    assert client.post("/somma", json={"a": 2, "b": 3}).text == "5"
    for dati in ({"a": 2}, [1], {"a": 2, "b": "x"}, {"a": "2", "b": "3"}):
        assert client.post("/somma", json=dati).status_code == 422


# crea e misura le immagini con l'ambiente della funzione: Pillow non è una libreria del motore
IMMAGINE = "import sys; from PIL import Image; Image.new('RGB', (1600, 800)).save(sys.argv[1])"
MISURA = "import sys; from PIL import Image; i = Image.open(sys.argv[1]); print(i.format, *i.size)"


@pytest.mark.parametrize("estensione, formato, tipo", [("png", "PNG", "image/png"), ("jpg", "JPEG", "image/jpeg")])
def test_ridimensiona(pubblica_esempio, ambienti, tmp_path, estensione, formato, tipo):
    client = pubblica_esempio("ridimensiona")
    python = next(p.parents[3] / "bin/python" for p in ambienti.glob("*/lib/python*/site-packages/PIL"))
    foto, piccola = tmp_path / f"foto.{estensione}", tmp_path / "piccola"
    subprocess.run([python, "-c", IMMAGINE, foto], check=True)

    r = client.post("/ridimensiona", files={"file": foto.read_bytes()}, data={"larghezza": "800"})
    assert (r.status_code, r.headers.get("content-type")) == (200, tipo), r.text
    piccola.write_bytes(r.content)
    misura = subprocess.run([python, "-c", MISURA, piccola], check=True, capture_output=True, text=True)
    assert misura.stdout.split() == [formato, "800", "400"]

    for file, larghezza in (({"file": b"testo"}, "800"), ({"file": foto.read_bytes()}, "0"), ({}, "800")):
        r = client.post("/ridimensiona", files=file, data={"larghezza": larghezza})
        assert r.status_code == 422, r.text


def test_ridimensiona_foto_mpo(pubblica_esempio, ambienti, tmp_path):
    """Alcuni telefoni salvano in MPO, un JPEG con più immagini, file che si chiamano .jpg."""
    client = pubblica_esempio("ridimensiona")
    python = next(p.parents[3] / "bin/python" for p in ambienti.glob("*/lib/python*/site-packages/PIL"))
    foto = tmp_path / "foto.jpg"
    codice = "import sys; from PIL import Image as I; a, b = I.new('RGB', (80, 40)), I.new('RGB', (80, 40)); "
    codice += "a.save(sys.argv[1], 'MPO', save_all=True, append_images=[b])"
    subprocess.run([python, "-c", codice, foto], check=True)
    r = client.post("/ridimensiona", files={"file": foto.read_bytes()}, data={"larghezza": "8"})
    assert (r.status_code, r.headers["content-type"]) == (200, "image/jpeg")


def test_titolo_pagina(pubblica_esempio):
    class Pagina(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path in ("/", "/citt%C3%A0?q=%C3%A8%20b") else 404)
            self.end_headers()
            self.wfile.write("<html><head><title> Prova &egrave; </title></head></html>".encode())

        def log_message(self, *args):
            pass

    client = pubblica_esempio("titolo-pagina")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pagina) as sito:
        threading.Thread(target=sito.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{sito.server_port}"
        assert client.get("/titolo-pagina", params={"url": base}).json() == {"titolo": "Prova è"}
        assert client.get("/titolo-pagina", params={"url": base + "/città?q=è%20b"}).json() == {"titolo": "Prova è"}
        r = client.get("/titolo-pagina", params={"url": base + "/manca"})
        assert r.status_code == 502, r.text
        sito.shutdown()
    for url in ("file:///etc/passwd", "http://a b", "http://[", "http://localhost:x"):
        assert client.get("/titolo-pagina", params={"url": url}).status_code == 422, url
    assert client.get("/titolo-pagina").status_code == 422


def test_pubblica_bozza_rotta(crea, dati, ambienti, monkeypatch, capsys):
    monkeypatch.setenv("OPENLAMBDA_DATI", str(dati))
    monkeypatch.setenv("OPENLAMBDA_AMBIENTI", str(ambienti))
    crea("f", yaml="timeout: 0")
    for nome, motivo in (("f", "timeout"), ("manca", "non esiste")):
        with pytest.raises(SystemExit) as e:
            main(["pubblica", nome])
        assert motivo in str(e.value.code)


def test_comando_senza_argomenti():
    r = subprocess.run([sys.executable, "-c", "from openlambda import main; main()"], capture_output=True, text=True)
    assert r.returncode == 2 and "avvia" in r.stderr and "Traceback" not in r.stderr
