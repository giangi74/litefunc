import http.server
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from openlambda import main
from openlambda.server import create_app

EXAMPLES = Path(__file__).parent.parent / "data/functions"


@pytest.fixture
def publish_example(data, environments, monkeypatch):
    monkeypatch.setenv("OPENLAMBDA_DATA", str(data))
    monkeypatch.setenv("OPENLAMBDA_ENVIRONMENTS", str(environments))

    def _publish(name):
        shutil.copytree(EXAMPLES / name / "draft", data / "functions" / name / "draft")
        main(["publish", name])
        return TestClient(create_app(data, environments), base_url="http://localhost:8080")

    return _publish


def test_sum(publish_example, capsys):
    client = publish_example("sum")
    assert capsys.readouterr().out == "sum 0001\n"
    assert client.post("/sum", json={"a": 2, "b": 3}).text == "5"
    for data in ({"a": 2}, [1], {"a": 2, "b": "x"}, {"a": "2", "b": "3"}):
        assert client.post("/sum", json=data).status_code == 422


# creates and measures images with the function's environment: Pillow is not an engine library
IMAGE = "import sys; from PIL import Image; Image.new('RGB', (1600, 800)).save(sys.argv[1])"
MEASURE = "import sys; from PIL import Image; i = Image.open(sys.argv[1]); print(i.format, *i.size)"


@pytest.mark.parametrize("extension, format, type", [("png", "PNG", "image/png"), ("jpg", "JPEG", "image/jpeg")])
def test_resize(publish_example, environments, tmp_path, extension, format, type):
    client = publish_example("resize")
    python = next(p.parents[3] / "bin/python" for p in environments.glob("*/lib/python*/site-packages/PIL"))
    photo, small = tmp_path / f"photo.{extension}", tmp_path / "small"
    subprocess.run([python, "-c", IMAGE, photo], check=True)

    r = client.post("/resize", files={"file": photo.read_bytes()}, data={"width": "800"})
    assert (r.status_code, r.headers.get("content-type")) == (200, type), r.text
    small.write_bytes(r.content)
    measure = subprocess.run([python, "-c", MEASURE, small], check=True, capture_output=True, text=True)
    assert measure.stdout.split() == [format, "800", "400"]

    for file, width in (({"file": b"text"}, "800"), ({"file": photo.read_bytes()}, "0"), ({}, "800")):
        r = client.post("/resize", files=file, data={"width": width})
        assert r.status_code == 422, r.text


def test_resize_mpo_photo(publish_example, environments, tmp_path):
    """Some phones save files named .jpg as MPO, a JPEG with several images."""
    client = publish_example("resize")
    python = next(p.parents[3] / "bin/python" for p in environments.glob("*/lib/python*/site-packages/PIL"))
    photo = tmp_path / "photo.jpg"
    code = "import sys; from PIL import Image as I; a, b = I.new('RGB', (80, 40)), I.new('RGB', (80, 40)); "
    code += "a.save(sys.argv[1], 'MPO', save_all=True, append_images=[b])"
    subprocess.run([python, "-c", code, photo], check=True)
    r = client.post("/resize", files={"file": photo.read_bytes()}, data={"width": "8"})
    assert (r.status_code, r.headers["content-type"]) == (200, "image/jpeg")


def test_page_title(publish_example):
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path in ("/", "/citt%C3%A0?q=%C3%A8%20b") else 404)
            self.end_headers()
            self.wfile.write("<html><head><title> Prova &egrave; </title></head></html>".encode())

        def log_message(self, *args):
            pass

    client = publish_example("page-title")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page) as site:
        threading.Thread(target=site.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{site.server_port}"
        assert client.get("/page-title", params={"url": base}).json() == {"title": "Prova è"}
        assert client.get("/page-title", params={"url": base + "/città?q=è%20b"}).json() == {"title": "Prova è"}
        r = client.get("/page-title", params={"url": base + "/missing"})
        assert r.status_code == 502, r.text
        site.shutdown()
    for url in ("file:///etc/passwd", "http://a b", "http://[", "http://localhost:x"):
        assert client.get("/page-title", params={"url": url}).status_code == 422, url
    assert client.get("/page-title").status_code == 422


def test_publish_broken_draft(make, data, environments, monkeypatch, capsys):
    monkeypatch.setenv("OPENLAMBDA_DATA", str(data))
    monkeypatch.setenv("OPENLAMBDA_ENVIRONMENTS", str(environments))
    make("f", yaml="timeout: 0")
    for name, reason in (("f", "timeout"), ("missing", "non esiste")):
        with pytest.raises(SystemExit) as e:
            main(["publish", name])
        assert reason in str(e.value.code)


def test_command_without_arguments():
    r = subprocess.run([sys.executable, "-c", "from openlambda import main; main()"], capture_output=True, text=True)
    assert r.returncode == 2 and "serve" in r.stderr and "Traceback" not in r.stderr


def test_messages_are_in_english():
    """Examples are read and copied by anyone: their texts do not follow the language of the console."""
    for name in ("sum", "resize", "page-title"):
        code = (EXAMPLES / name / "draft/handler.py").read_text()
        assert not re.search(r"[àèéìòù«»]|\b(serve|servono|deve|non|errato|sito|da)\b", code), name
