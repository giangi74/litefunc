import csv
import io
import json
import stat
import time
import tracemalloc
import zipfile

import pytest
from starlette.testclient import TestClient

from litefunc import drafts, packages
from litefunc.call_log import CallLog
from litefunc.deployments import activate, create_deployment
from litefunc.executor import Outcome
from litefunc.functions import is_valid_name, publish
from litefunc.i18n import LANGUAGES, language
from litefunc.projects import create_group, group_file
from litefunc.server import GROUP_HEADER, create_app

BASE = "http://localhost:8080"
HANDLER = "def handler(event, context):\n    print('=riga')\n    return context.env.get('KEY', 'none')\n"


def pack(files):
    """A zip with the given files: {path: content}. Content can be a (ZipInfo, bytes) pair."""
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as z:
        for path, content in files.items():
            if isinstance(content, tuple):
                z.writestr(*content)
            else:
                z.writestr(path, content)
    file.seek(0)
    return file


def tree(folder):
    return {str(f.relative_to(folder)): f.read_bytes() for f in folder.rglob("*") if f.is_file()}


@pytest.fixture
def client(data, project, environments):
    c = TestClient(create_app(data, environments), base_url=BASE)
    c.post("/api/password", json={"password": "una password lunga"})
    return c


@pytest.fixture
def function(client, make, data, project):
    """Three versions, the second one in use, a draft that differs, a test, variables and calls."""
    for text in ("1", "2", "3"):
        draft = make("f", HANDLER + f"# {text}\n")
        publish(project, "f")
    drafts.restore(project, "f", "0002")
    make("f", HANDLER + "# draft\n")
    (draft / "rules").mkdir()
    (draft / "rules/logo.bin").write_bytes(bytes(range(256)))
    (draft / "__pycache__").mkdir()
    (draft / "__pycache__/x.pyc").write_bytes(b"x")
    folder = project / "functions/f"
    (folder / "tests").mkdir()
    (folder / "tests/uno.json").write_text("{}")
    (folder / "variables.env").write_text("# old key: segreto-1\nKEY=segreto-2\nURL='http://x'\n")
    create_group(project, "v")
    group_file(project, "v").write_text("KEY=segreto-2")
    create_deployment(data, "p", "d", {"functions": {"f": "0002"}, "chains": {}, "variables": "v"})
    activate(data, "d", "0001")
    assert client.get("/d/f").text == "segreto-2"
    drafts.stash_draft(project, "f")  # never in a zip
    return folder


def download(client, query=""):
    r = client.get(f"/api/projects/p/functions/f/package{query}")
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"] == 'attachment; filename="f.zip"'
    return zipfile.ZipFile(io.BytesIO(r.content))


ALWAYS = {"f/draft/handler.py", "f/draft/function.yaml", "f/draft/requirements.txt", "f/draft/rules/logo.bin",
          "f/tests/uno.json", "f/active", "f/variables.env",
          "f/versions/0002/handler.py", "f/versions/0002/function.yaml", "f/versions/0002/requirements.txt"}  # fmt: skip


def test_export_without_options(client, function):
    z = download(client)
    assert set(z.namelist()) == ALWAYS
    assert z.read("f/variables.env").decode() == "KEY=\nURL=\n"
    assert b"segreto" not in b"".join(z.read(n) for n in z.namelist())


def test_export_options(client, function):
    z = download(client, "?history=1&values=1")
    assert {n.split("/")[2] for n in z.namelist() if n.startswith("f/versions/")} == {"0001", "0002", "0003"}
    assert z.read("f/variables.env") == (function / "variables.env").read_bytes()


@pytest.mark.parametrize("code, delimiter", [("it", ";"), ("en", ",")])
def test_export_logs(client, function, code, delimiter):
    client.headers["accept-language"] = code
    client.post("/api/projects/p/functions/f/run", headers={GROUP_HEADER: "v"})
    text = download(client, "?logs=1").read("f/logs/calls.csv").decode("utf-8-sig")
    rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
    assert list(rows[0]) == ["id", "date_utc", "version", "status", "duration_ms", "cpu_ms", "memory_bytes", "error", "log"]
    assert [(r["version"], r["status"]) for r in rows] == [("0002", "200"), ("draft", "200")]
    assert rows[0]["log"] == "'=riga\n"  # a spreadsheet would run it as a formula
    assert len(rows[0]["date_utc"]) == len("2026-12-24 10:00:00")


def test_export_of_a_draft_never_published(client, make, project):
    make("f")
    assert set(download(client).namelist()) == {f"f/draft/{n}" for n in ("handler.py", "function.yaml", "requirements.txt")}
    assert client.get("/api/projects/p/functions/x/package").status_code == 404


def test_round_trip_on_another_instance(client, function, tmp_path, environments):
    content = client.get("/api/projects/p/functions/f/package?logs=1&history=1&values=1").content
    elsewhere = tmp_path / "other"
    c = TestClient(create_app(elsewhere, environments), base_url=BASE)
    other = elsewhere / "projects/p"
    other.mkdir(parents=True)
    c.post("/api/password", json={"password": "una password lunga"})
    assert c.post("/api/projects/p/packages/inspect", content=content).json() == [
        {"name": "f", "state": "new", "files": 4, "version": "0002", "variables": [], "extra": True}
    ]
    assert not (other / "functions").exists()
    assert c.post("/api/projects/p/packages", content=content).json() == ["f"]
    copy = other / "functions/f"
    expected = {k: v for k, v in tree(function).items() if "__pycache__" not in k and not k.startswith(("versions/0001", "versions/0003", "stash/"))}
    assert tree(copy) == expected
    assert not (copy / "versions/0002/handler.py").stat().st_mode & 0o222
    assert publish(other, "f") == "0003"
    assert list((other / "functions").iterdir()) == [copy]


def test_variables_to_fill_in(client, function, tmp_path):
    file = io.BytesIO(client.get("/api/projects/p/functions/f/package").content)
    [found] = packages.inspect_package(tmp_path, file)
    assert (found["variables"], found["extra"]) == (["KEY", "URL"], False)
    packages.import_package(tmp_path, file)
    assert (tmp_path / "functions/f/variables.env").read_text() == "KEY=\nURL=\n"


def test_existing_function_is_never_touched(client, function, project):
    before = tree(function)
    content = pack({"f/draft/handler.py": "x", "f/tests/due.json": "{}", "f/variables.env": "A=1", "g/draft/handler.py": "y"}).read()
    assert [(p["name"], p["state"]) for p in client.post("/api/projects/p/packages/inspect", content=content).json()] == [("f", "exists"), ("g", "new")]
    assert client.post("/api/projects/p/packages", content=content).json() == ["g"]
    assert tree(function) == before


def test_states(project):
    file = pack({
        "README.txt": "ignored", "a/draft/handler.py": "1", "a/draft/deep/x.txt": "2", "a/notes.txt": "ignored",
        "Wrong!/draft/handler.py": "", "Chains/draft/handler.py": "", "handler-only/handler.py": "",
        "__MACOSX/a/draft/._handler.py": "", "a/draft/.DS_Store": "", "a/draft/__pycache__/x.pyc": "",
        "b\\draft\\handler.py": "3",  # old Windows tools
        "c/draft/handler.py": "", "c/active": "0009", "d/draft/handler.py": "", "d/active": "../../x", "d/versions/0001/handler.py": "",
    })  # fmt: skip
    assert {p["name"]: (p["state"], p["files"], p["version"]) for p in packages.inspect_package(project, file)} == {
        "Wrong!": ("invalid", 0, None), "Chains": ("invalid", 0, None), "handler-only": ("empty", 0, None),
        "a": ("new", 2, None), "b": ("new", 1, None), "c": ("new", 1, None), "d": ("new", 1, None),
    }  # fmt: skip
    assert packages.import_package(project, file) == ["a", "b", "c", "d"]
    assert tree(project / "functions") == {
        "a/draft/handler.py": b"1", "a/draft/deep/x.txt": b"2", "b/draft/handler.py": b"3", "c/draft/handler.py": b"", "d/draft/handler.py": b"",
    }  # fmt: skip


def link():
    info = zipfile.ZipInfo("a/draft/link")
    info.external_attr = (stat.S_IFLNK | 0o777) << 16
    return info, "/etc/passwd"


@pytest.mark.parametrize("files", [
    {"a/draft/handler.py": "", "a/draft/../../../x": ""}, {"/a/draft/handler.py": ""}, {"a/draft//x": ""}, {"a\\..\\..\\x": ""},
    {"a/draft/handler.py": "", "link": link()}, {},
])  # fmt: skip
def test_refused(project, files):
    with pytest.raises(ValueError):
        packages.inspect_package(project, pack(files))
    with pytest.raises(ValueError):
        packages.import_package(project, pack(files))
    assert not (project / "functions").exists()


def test_refused_files(client, project, monkeypatch):
    def refused(content, code, word):
        for url in ("/api/projects/p/packages/inspect", "/api/projects/p/packages"):
            r = client.post(url, content=content)
            assert r.status_code == code and word in r.json()["error"]["message"], r.text
        assert not (project / "functions").exists()

    good = pack({"a/draft/handler.py": "x" * 1000}).read()
    refused(b"not a zip", 422, "zip")
    refused(good[:-30], 422, "zip")
    encrypted = bytearray(good)
    for signature, offset in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        encrypted[encrypted.index(signature) + offset] |= 1
    refused(bytes(encrypted), 422, "password")
    monkeypatch.setattr(packages, "MAX_UNPACKED", 999)
    refused(good, 422, "MB")
    monkeypatch.setattr(packages, "MAX_ZIP_MB", 0)
    refused(good, 413, "MB")


def test_damaged_file_leaves_nothing(project):
    content = bytearray(pack({"a/draft/handler.py": "content-1", "a/draft/other.py": "content-2"}).read())
    at = content.index(b"content-2")
    content[at : at + 9] = b"damaged!!"
    with pytest.raises(ValueError):
        packages.import_package(project, io.BytesIO(content))
    assert list((project / "functions").iterdir()) == []


@pytest.mark.parametrize("code", LANGUAGES)
def test_template_can_be_loaded_back(client, project, code):
    client.headers["accept-language"] = code
    r = client.get("/api/packages/template")
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    language.set(code)
    [name] = {n.split("/")[0] for n in names if "/" in n}
    assert is_valid_name(name) and any(n.endswith(".txt") and "/" not in n for n in names)
    assert client.post("/api/projects/p/packages", content=r.content).json() == [name]
    test = json.loads(client.get(f"/api/projects/p/functions/{name}").json()["tests"][0]["text"])
    r = client.post(f"/api/projects/p/functions/{name}/run", content=test["body"], headers={"content-type": test["type"]})
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("files", [
    {"a/draft/x": "", "a/draft/x/y": ""}, {"a/draft/x/y": "", "a/draft/x": ""}, {f"a/draft/{'x' * 300}": ""},
    {"a/draft/x": "", "a/active": "0001", "a/versions/0001/handler.py": "1", "a/versions/0001/HANDLER.PY": "2", "a/versions/0001/handler.py/x": ""},
])  # fmt: skip
def test_impossible_names_leave_nothing(client, project, files):
    r = client.post("/api/projects/p/packages", content=pack(files).read())
    assert r.status_code == 422, r.text
    assert list((project / "functions").iterdir()) == []


def test_accented_names_zipped_by_macos(project):
    """macOS writes the names in UTF-8 without saying so."""
    content = pack({"a/draft/perch\u00e9.txt": "1", "a/draft/handler.py": "2"}).read()
    name = "a/draft/perch\u00e9.txt".encode()
    content = bytearray(content)
    for signature, offset, header in ((b"PK\x03\x04", 6, 30), (b"PK\x01\x02", 8, 46)):
        at = content.index(signature)
        assert content[at + header : at + header + len(name)] == name
        content[at + offset + 1] &= ~0x08  # the flag that declares UTF-8
    packages.import_package(project, io.BytesIO(content))
    assert set(tree(project / "functions")) == {"a/draft/perch\u00e9.txt", "a/draft/handler.py"}


def test_names_that_are_not_utf8(project):
    file = pack({"a/draft/handler.py": "", "a/draft/perchX.txt": "1"})
    packages.import_package(project, io.BytesIO(file.read().replace(b"perchX", b"perch\x82")))  # é in cp437
    assert "a/draft/perch\u00e9.txt" in tree(project / "functions")


def test_what_stays_in_the_zip_does_not_count_in_the_limits(project, monkeypatch):
    monkeypatch.setattr(packages, "MAX_UNPACKED", 100)
    monkeypatch.setattr(packages, "MAX_FILES", 3)
    old = {f"a/versions/000{n}/handler.py": "x" * 90 for n in range(1, 6)}
    file = pack({"a/draft/handler.py": "1", "a/logs/calls.csv": "x" * 500, "a/active": "0005", **old})
    assert packages.import_package(project, file) == ["a"]
    with pytest.raises(ValueError):
        packages.import_package(project, pack({f"b/draft/{n}": "" for n in range(4)}))


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_damaged_file_with_other_compressions(client, project, compression):
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w", compression) as z:
        z.writestr("a/draft/handler.py", bytes(range(256)) * 40)
    content = bytearray(file.getvalue())
    content[60:200] = b"\xff" * 140
    r = client.post("/api/projects/p/packages", content=bytes(content))
    assert r.status_code == 422 and "zip" in r.json()["error"]["message"], r.text


def test_large_logs_are_exported_a_little_at_a_time(project, make):
    make("f")
    log = CallLog(project / "calls.db")
    for number in range(300):
        log.add(str(number), "f", "0001", time.time(), Outcome(200, None, {}, b"", None, "x" * 100_000, 1))
    file = io.BytesIO()
    tracemalloc.start()
    try:
        packages.export_function(project, "f", file, log.all("f"), history=False, values=False)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert zipfile.ZipFile(file).getinfo("f/logs/calls.csv").file_size > 30_000_000
    assert peak < 5_000_000
