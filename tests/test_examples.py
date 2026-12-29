import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import Caller
from starlette.testclient import TestClient

from litefunc import main, sandbox
from litefunc.projects import create_group, group_file
from litefunc.server import create_app

EXAMPLES = Path(__file__).parent.parent / "data/projects/examples/functions"


@pytest.fixture
def publish_example(data, project, deploy, environments, monkeypatch):
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    monkeypatch.setenv("LITEFUNC_ENVIRONMENTS", str(environments))

    def _publish(name):
        shutil.copytree(EXAMPLES / name / "draft", project / "functions" / name / "draft")
        main(["publish", f"p/{name}"])
        assert not (data / "deployments").exists()  # publishing puts nothing into service
        deploy()
        return Caller(create_app(data, environments), data, base_url="http://localhost:8080")

    return _publish


def test_hello(publish_example, capsys):
    client = publish_example("hello")
    assert capsys.readouterr().out == "p/hello 0001\n"
    assert client.get("/d/hello").json() == {"message": "Hello, world!"}
    assert TestClient(client.app).get("/d/hello").status_code == 200  # it is public
    assert client.get("/d/hello", params={"name": "Ada"}).json() == {"message": "Hello, Ada!"}
    assert client.post("/d/hello").status_code == 405


def test_hello_reads_its_variable(publish_example, project):
    create_group(project, "v")
    client = publish_example("hello")
    group_file(project, "v").write_text("GREETING=Welcome\n")
    assert client.get("/d/hello").json() == {"message": "Welcome, world!"}


def test_text_stats(publish_example):
    client = publish_example("text-stats")
    assert TestClient(client.app).post("/d/text-stats", json={"text": ""}).status_code == 401
    body = {"text": "Light as\na feather"}
    assert client.post("/d/text-stats", json=body).json() == {"lines": 2, "words": 4, "characters": 18}
    r = client.post("/d/text-stats", params={"format": "csv"}, json=body)
    assert (r.headers["content-type"], r.text) == ("text/csv; charset=utf-8", "lines,words,characters\n2,4,18\n")
    for data in ({}, [1], {"text": 5}):
        assert client.post("/d/text-stats", json=data).status_code == 422
    assert client.post("/d/text-stats", content=b"{").status_code == 422


def test_publish_broken_draft(make, data, environments, monkeypatch, capsys):
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    monkeypatch.setenv("LITEFUNC_ENVIRONMENTS", str(environments))
    make("f", yaml="timeout: 0")
    for name, reason in {
        "p/f": "timeout", "p/missing": "«missing» non esiste", "q/f": "«q» non esiste",
        "f": "<progetto>/<funzione>", "p/": "<progetto>/<funzione>", "/f": "<progetto>/<funzione>",
    }.items():  # fmt: skip
        with pytest.raises(SystemExit) as e:
            main(["publish", name])
        assert reason in str(e.value.code)


def test_serve_warns_about_the_folders_of_earlier_releases(data, monkeypatch, capsys):
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    monkeypatch.setattr("uvicorn.run", lambda *args, **options: None)
    monkeypatch.setattr(sandbox, "_check", lambda: sandbox.Isolation(True))  # or outside Docker there is another warning
    (data / "projects").mkdir(parents=True)
    main(["serve"])
    assert capsys.readouterr().err == ""
    for name in ("functions", "chains"):
        (data / name).mkdir()
        (data / name / "kept").touch()
    main(["serve"])
    warning = capsys.readouterr().err
    assert str(data / "functions") in warning and str(data / "chains") in warning
    assert (data / "functions/kept").exists() and (data / "chains/kept").exists()


def test_command_without_arguments():
    r = subprocess.run([sys.executable, "-c", "from litefunc import main; main()"], capture_output=True, text=True)
    assert r.returncode == 2 and "serve" in r.stderr and "Traceback" not in r.stderr


def test_messages_are_in_english():
    """Examples are read and copied by anyone: their texts do not follow the language of the console."""
    for name in ("hello", "text-stats"):
        code = (EXAMPLES / name / "draft/handler.py").read_text()
        assert not re.search(r"[àèéìòù«»]|\b(serve|servono|deve|non|errato|sito|da)\b", code), name
