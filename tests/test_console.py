import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import time
import tomllib
import zipfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from conftest import Caller, create_app, management_token
from starlette.routing import Route
from starlette.testclient import TestClient

from litefunc import actions, console, drafts, main, overview, packages, recordings, sandbox
from litefunc.call_log import CallLog
from litefunc.deployments import activate, active_version, create_deployment, create_version, delete_deployment, describe
from litefunc.executor import Outcome
from litefunc.functions import publish
from litefunc.projects import create_group, create_variables, delete_project, variables_file
from litefunc.sandbox import Isolation
from litefunc.server import VARIABLES_HEADER, VERSIONS_HEADER
from litefunc.state import engine_folder
from litefunc.tokens import ON_PROJECTS, PERMISSIONS, TOKEN_HEADER, Tokens

VERSION = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())["project"]["version"]
BASE = "http://localhost:8080"
OUTSIDE = "https://litefunc.example.com"
P = "/api/projects/p"
UNKNOWN = "/api/{path:path}"  # not an operation: it answers for the addresses that do not exist
ECHO = """
def handler(event, context):
    print("riga di log")
    return {"method": event.method, "path": event.path, "params": event.params, "cookie": event.headers.get("cookie"),
            "files": {k: [f.name, open(f.path).read()] for k, f in event.files.items()}}
"""

ABOUT = """
def handler(event, context):
    return [context.call, context.function, context.version, context.deployment, context.test, context.attempt, context.schedule]
"""

@pytest.fixture
def app(data, project, environments):
    return create_app(data, environments)


@pytest.fixture
def anonymous(app):
    return TestClient(app, base_url=BASE)


@pytest.fixture
def client(app, data):
    c = Caller(app, data, base_url=BASE)
    c.log_in()
    return c


def error(response, code):
    assert response.status_code == code, response.text
    return response.json()["error"]


def save(client, function, path, text):
    """Saves a draft file like the console does: read the fingerprint, then write."""
    url = f"/api/projects/p/functions/{function}/files/{path}"
    current = client.get(url)
    fingerprint = current.json()["fingerprint"] if current.status_code == 200 else None
    r = client.put(url, json={"text": text, "fingerprint": fingerprint})
    assert r.status_code == 200, r.text
    return r.json()


def test_everything_requires_login(app, anonymous, make):
    make("f")
    checked = 0
    for route in app.routes:
        if not isinstance(route, Route) or not route.path.startswith("/api/") or route.path == UNKNOWN:
            continue
        if route.path == "/api/languages":
            continue
        url = re.sub(r"\{.*?\}", "f", route.path)
        for method in route.methods or {"GET", "POST"}:
            assert anonymous.request(method, url).status_code == 401, (method, url)
            checked += 1
    assert checked >= 40


@pytest.mark.parametrize("headers", [
    {}, {"host": "localhost"}, {"host": "127.0.0.1:8080"}, {"origin": BASE, "sec-fetch-site": "same-origin"}, {"cookie": "litefunc_session=x"},
])  # fmt: skip
def test_nothing_opens_the_api_but_a_token(app, data, headers):
    """Not even to who says to be on the server: anyone who reaches the port can write that."""
    someone = TestClient(app, base_url=OUTSIDE, headers=headers)
    for url in ("/api/status", f"{P}/functions"):
        assert "X-LiteFunc-Token" in error(someone.get(url), 401)["message"], url
    for url in ("/api/password", "/api/login"):
        assert someone.post(url, json={"password": "una password lunga"}).status_code == 404
    assert not (data / "console.json").exists()


def test_status_with_a_token(app, data):
    def status(secret):
        return TestClient(app, base_url=OUTSIDE).get("/api/status", headers={TOKEN_HEADER: secret})

    management = Tokens(data).create("casa", "management", {}, None)[1]
    client_token = Tokens(data).create("caller", "client", {"*": list(PERMISSIONS)}, None)[1]
    assert status(management).json()["logged_in"] is True
    assert status(client_token).json()["logged_in"] is False
    error(status("inventato"), 401)


@pytest.mark.parametrize("value, shown", [("https://functions.example.com", "https://functions.example.com"), ("", None), (None, None)])
def test_functions_url_from_the_environment(data, monkeypatch, value, shown):
    apps = []
    monkeypatch.setattr("uvicorn.run", lambda app, **options: apps.append(app))
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    if value is None:
        monkeypatch.delenv("LITEFUNC_FUNCTIONS_URL", raising=False)
    else:
        monkeypatch.setenv("LITEFUNC_FUNCTIONS_URL", value)
    main(["console"])
    assert TestClient(apps[0], base_url=BASE, headers={TOKEN_HEADER: management_token(data)}).get("/api/status").json()["functions_url"] == shown


@pytest.mark.parametrize("found, line", [
    (Isolation(True), ""),
    (Isolation(False, "outside"), "Attenzione: le funzioni non sono isolate. LiteFunc gira fuori da Docker.\n"),
    (Isolation(False, "refused", "bwrap: no\nsecond line\n"), "Attenzione: le funzioni non sono isolate. "
     "Docker non permette i container annidati: controlla security_opt in compose.yaml o nel job di Nomad. (bwrap: no second line)\n"),
])  # fmt: skip
@pytest.mark.parametrize("command", ["serve", "console"])
def test_both_say_that_the_functions_are_not_isolated(data, monkeypatch, capsys, command, found, line):
    checked = []
    monkeypatch.setattr(sandbox, "check", lambda: checked.append(True) or found)
    monkeypatch.setattr("uvicorn.run", lambda app, **options: checked.append("server"))
    monkeypatch.setenv("LITEFUNC_DATA", str(data))
    main([command])
    assert checked == [True, "server"] and capsys.readouterr().err == line  # the check is not left to the first call


def test_function_pages_are_sandboxed(client, make, deploy):
    deploy("f", "from litefunc import Response\ndef handler(event, context): return Response('<b>x</b>', 'text/html')")
    for url in ("/d/f", "/api/projects/p/functions/f/run"):
        policy = client.get(url).headers["content-security-policy"]
        assert policy.startswith("sandbox ") and "allow-same-origin" not in policy
    make("g", """
        from litefunc import Response
        def handler(event, context):
            return Response('x', 'text/html', headers={"Content-Security-Policy": "default-src 'self'"})
    """)
    assert client.get("/api/projects/p/functions/g/run").headers["content-security-policy"] == "default-src 'self'"


def test_a_function_knows_it_is_a_trial(client, deploy):
    deploy("f", ABOUT)
    trials = {
        f"{P}/functions/f/run": ["f", "draft", None, True, 1, None],
        "/api/deployments/d/versions/1/run/f": ["f", "1", "d", True, 1, None],
    }
    for url, expected in trials.items():
        r = client.get(url)
        assert r.json() == [r.headers["x-call-id"], *expected]


def test_full_cycle(client, deploy):
    assert client.post("/api/projects/p/functions", json={"name": "saluta", "template": "json"}).status_code == 201
    assert client.get("/api/projects/p/functions").json() == [{"name": "saluta", "latest": None, "tags": [], "scheduled": False, "public": False}]
    body = {"name": "Anna"}
    r = client.post("/api/projects/p/functions/saluta/run", json=body)
    assert (r.json(), r.headers["x-version"]) == ({"message": "Ciao Anna!"}, "draft")
    assert client.post("/api/projects/p/functions/saluta/publish").json() == {"version": "1", "created": True}
    error(client.post("/saluta", json=body), 404)  # published, but in no deployment
    deploy()
    assert client.post("/d/saluta", json=body).json() == {"message": "Ciao Anna!"}

    save(client, "saluta", "handler.py", "def handler(event, context): return 'nuova'")
    assert client.post("/api/projects/p/functions/saluta/run", json=body).text == "nuova"
    assert client.post("/d/saluta", json=body).json() == {"message": "Ciao Anna!"}
    diff = client.get("/api/projects/p/functions/saluta/diff/1/draft").json()
    assert [(d["path"], d["state"], d["after"]) for d in diff] == [
        ("handler.py", "changed", "def handler(event, context): return 'nuova'")
    ]
    assert client.post("/api/projects/p/functions/saluta/publish").json() == {"version": "2", "created": True}
    assert client.post("/d/saluta", json=body).json() == {"message": "Ciao Anna!"}
    deploy()
    assert client.post("/d/saluta", json=body).text == "nuova"
    assert client.get("/api/projects/p/functions/saluta/diff/1/2").json() == diff
    assert client.get("/api/projects/p/functions/saluta/diff/2/draft").json() == []
    id = client.post("/api/projects/p/functions/saluta/stash", json={"label": "prova"}).json()["id"]
    assert client.get(f"/api/projects/p/functions/saluta/diff/1/{id}").json() == diff
    assert client.post("/api/projects/p/functions/saluta/load", json={"side": "1"}).json() == {"changed": True, "stashed": False}
    assert client.post("/api/projects/p/functions/saluta/run", json=body).json() == {"message": "Ciao Anna!"}
    assert client.post("/d/saluta", json=body).text == "nuova"  # still the published version
    assert [s["name"] for s in client.get("/api/projects/p/functions/saluta").json()["stash"]] == ["prova"]
    assert client.delete(f"/api/projects/p/functions/saluta/stash/{id}").status_code == 204
    error(client.delete(f"/api/projects/p/functions/saluta/stash/{id}"), 404)
    error(client.get("/api/projects/p/functions/saluta/diff/1/9"), 404)
    detail = client.get("/api/projects/p/functions/saluta").json()
    assert (detail["latest"], [v["version"] for v in detail["versions"]]) == ("2", ["2", "1"])


def test_run_behaves_like_a_real_call(client, deploy):
    deploy("f", ECHO)
    request = {"params": {"a": ["1", "2"]}, "data": {"b": "è"}, "files": {"doc": ("x.txt", b"ciao")}}
    draft = client.post("/api/projects/p/functions/f/run/a/b", **request)
    real = client.post("/d/f/a/b", **request)
    assert draft.json() == real.json() == {
        "method": "POST", "path": "/a/b", "params": {"a": ["1", "2"], "b": "è"},
        "cookie": None, "files": {"doc": ["x.txt", "ciao"]},
    }  # fmt: skip
    error(client.delete("/api/projects/p/functions/f/run"), 405)


def test_scheduled_function_can_be_tried(client, make):
    """Its methods are not shown in the settings: they must not stop the trial."""
    yaml = "methods: [GET]\nschedule: { timezone: UTC, times: [{ cron: '0 7 * * *' }] }"
    make("f", "def handler(event, context): return event.params", yaml)
    assert client.post("/api/projects/p/functions/f/run?a=1").json() == {"a": "1"}


@pytest.mark.parametrize("url", ["/api/projects/p/functions/f/run", "/api/deployments/d/versions/1/run/f"])
def test_the_trial_of_a_scheduled_function_has_a_period(client, deploy, url):
    """As if it started now: otherwise it would fail just when someone tries it."""
    code = """
def handler(event, context):
    return [context.due.timestamp(), context.due.tzinfo.key, context.previous.isoformat(), context.last_attempt, context.schedule]
"""
    times = "[{ cron: '0 0 1 1 *' }, { cron: '* * * * *' }]"
    deploy("f", code, f"schedule: {{ timezone: Europe/Rome, times: {times} }}\nretry: {{attempts: 3}}")
    before = time.time()
    due, zone, previous, *others = client.post(url).json()
    assert before // 60 * 60 <= due <= time.time() and due % 60 == 0
    new_year = datetime.fromtimestamp(due - 60, ZoneInfo("Europe/Rome")).year  # that of the first time
    assert (zone, previous, others) == ("Europe/Rome", f"{new_year}-01-01T00:00:00+01:00", [True, None])


def test_a_trial_is_not_retried(client, make, flaky):
    make("f", flaky(1), "retry: {attempts: 3, wait: 0}")
    error(client.get("/api/projects/p/functions/f/run"), 500)
    assert flaky.count() == 1


def test_a_trial_never_shows_the_cookies(client, make):
    """Those of the address of the console: on localhost, also those of every other port."""
    make("f", ECHO)
    assert client.get("/api/projects/p/functions/f/run", headers={"cookie": "a=1"}).json()["cookie"] is None


def test_broken_draft_can_still_be_fixed(client, make):
    make("f", yaml="timeout: [")
    assert "YAML" in error(client.get("/api/projects/p/functions/f/run"), 500)["message"]
    detail = client.get("/api/projects/p/functions/f").json()
    assert "YAML" in detail["settings"]["error"] and detail["settings"]["values"]["timeout"] == 30
    assert detail["settings"]["line"] == 1
    assert "YAML" in error(client.post("/api/projects/p/functions/f/publish"), 422)["message"]
    r = client.put(
        "/api/projects/p/functions/f/settings", json={"values": {"timeout": 5}, "fingerprint": detail["settings"]["fingerprint"]}
    )
    assert r.status_code == 200
    settings = client.get("/api/projects/p/functions/f").json()["settings"]
    assert settings["error"] is settings["line"] is None and settings["values"]["timeout"] == 5


def test_function_detail(client, make):
    make("f")
    detail = client.get("/api/projects/p/functions/f").json()
    assert detail["name"] == "f" and detail["latest"] is None and detail["versions"] == [] and detail["tests"] == []
    assert [f["path"] for f in detail["files"]] == ["function.yaml", "handler.py", "requirements.txt"]
    assert "variables" not in detail and "active" not in detail  # they belong to the project, and to the deployments
    error(client.get("/api/projects/p/functions/missing"), 404)


def test_file_conflict(client, make):
    draft = make("f", "originale")
    url = "/api/projects/p/functions/f/files/handler.py"
    fingerprint = client.get(url).json()["fingerprint"]
    (draft / "handler.py").write_text("da VS Code")
    r = client.put(url, json={"text": "dalla console", "fingerprint": fingerprint})
    assert error(r, 409)["current"]["text"] == "da VS Code"
    error(client.request("DELETE", url, json={"fingerprint": fingerprint}), 409)
    assert (draft / "handler.py").read_text() == "da VS Code"
    r = client.put(url, json={"text": "dalla console", "fingerprint": r.json()["error"]["current"]["fingerprint"]})
    assert r.status_code == 200 and (draft / "handler.py").read_text() == "dalla console"


def test_new_file_and_delete(client, make):
    draft = make("f")
    saved = save(client, "f", "rules/città.txt", "è")
    assert (draft / "rules/città.txt").read_text() == "è"
    r = client.request("DELETE", "/api/projects/p/functions/f/files/rules/città.txt", json={"fingerprint": saved["fingerprint"]})
    assert r.status_code == 204 and not (draft / "rules/città.txt").exists()
    error(client.get("/api/projects/p/functions/f/files/..%2Ftests%2Fa.json"), 422)


CONTENT, FILES = f"{P}/functions/f/content", f"{P}/functions/f"


def tree(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def upload(client, path, content, fingerprint=None, function="f"):
    params = {"path": path} | ({"fingerprint": fingerprint} if fingerprint else {})
    return client.put(f"{P}/functions/{function}/content", params=params, content=content)


def listed(client):
    """The fingerprint of each file, as the page reads them."""
    return {f["path"]: f["fingerprint"] for f in client.get(FILES).json()["files"]}


@pytest.mark.parametrize("path", ["dati/listino 50% & più#1.xlsx", "a+b?.txt", "pagina.html", "vuoto", ".gitkeep"])
def test_upload_and_download_a_file(client, make, path):
    make("f")
    content = b"" if path in ("vuoto", ".gitkeep") else bytes(range(256))
    r = upload(client, path, content)
    assert r.status_code == 200 and r.json() in client.get(FILES).json()["files"]
    r = client.get(CONTENT, params={"path": path})
    assert r.status_code == 200 and r.content == content
    assert r.headers["content-type"] == "application/octet-stream" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"].startswith("attachment")  # never a page at the address of the console


def test_download_several(client, make):
    make("f", "x = 1\n")
    for path in ("rules/a.txt", "rules/sub/b.txt", "other.txt"):
        assert upload(client, path, path.encode()).status_code == 200

    def names(*paths):
        r = client.get(CONTENT, params={"path": list(paths)})
        assert r.status_code == 200 and r.headers["content-disposition"] == 'attachment; filename="f-files.zip"', r.text
        return zipfile.ZipFile(io.BytesIO(r.content)).namelist()

    assert names("rules/sub/b.txt", "handler.py") == ["handler.py", "rules/sub/b.txt"]
    assert names("rules") == ["rules/a.txt", "rules/sub/b.txt"]
    error(client.get(CONTENT), 400)
    for path in ("missing", "../draft/handler.py", ""):
        error(client.get(CONTENT, params={"path": path}), 404)
        error(client.get(CONTENT, params={"path": ["handler.py", path]}), 404)


def test_upload_rejects(client, make):
    draft = make("f")
    first = upload(client, "a.bin", b"\xff").json()["fingerprint"]
    before = tree(draft)
    error(upload(client, "big.bin", b"x" * (drafts.MAX_FILE_MB * 1024 * 1024 + 1)), 413)
    error(upload(client, "a.bin", b"new"), 409)
    (draft / "a.bin").write_bytes(b"from outside")
    assert error(upload(client, "a.bin", b"new", first), 409)["current"]["text"] == "from outside"
    (draft / "a.bin").write_bytes(b"\xff")
    error(upload(client, "../x", b"new"), 422)
    error(client.put(CONTENT, content=b"new"), 400)
    assert tree(draft) == before and [p.name for p in draft.parent.iterdir()] == ["draft"]


def test_move_and_delete(client, make):
    draft = make("f")
    for path in ("rules/a.txt", "rules/b & c.txt"):
        assert upload(client, path, path.encode()).status_code == 200
    found = listed(client)
    items = [{"from": path, "to": f"img/{path}", "fingerprint": found[path]} for path in ("rules/a.txt", "rules/b & c.txt")]
    assert client.post(f"{FILES}/files-move", json={"items": items}).status_code == 204
    assert not (draft / "rules").exists() and (draft / "img/rules/b & c.txt").read_text() == "rules/b & c.txt"
    error(client.post(f"{FILES}/files-move", json={"items": items}), 409)  # they are no longer there

    found = listed(client)
    items = [{"path": path, "fingerprint": found[path]} for path in ("img/rules/a.txt", "img/rules/b & c.txt")]
    error(client.post(f"{FILES}/files-delete", json={"items": [*items, {"path": "handler.py", "fingerprint": found["handler.py"]}]}), 422)
    assert client.post(f"{FILES}/files-delete", json={"items": items}).status_code == 204
    assert list(listed(client)) == ["function.yaml", "handler.py", "requirements.txt"] and not (draft / "img").exists()


@pytest.mark.parametrize("operation", ["files-move", "files-delete"])
@pytest.mark.parametrize("body", [{}, {"items": "x"}, {"items": ["x"]}, {"items": [{"fingerprint": "x"}]},
                                  {"items": [{"path": "x", "from": "x", "to": 1, "fingerprint": None}]}])  # fmt: skip
def test_malformed_items(client, make, operation, body):
    make("f")
    error(client.post(f"{FILES}/{operation}", json=body), 400)


def test_a_file_follows_the_versions(client, make):
    make("f", "def handler(event, context):\n    return (context.folder / 'listino.xlsx').read_bytes().hex()\n")
    first, second = bytes(range(256)), b"\xff\x00second"
    fingerprint = upload(client, "listino.xlsx", first).json()["fingerprint"]
    assert client.post(f"{FILES}/publish").json() == {"version": "1", "created": True}
    assert upload(client, "listino.xlsx", second, fingerprint).status_code == 200
    assert client.post(f"{FILES}/publish").json() == {"version": "2", "created": True}
    assert client.post(f"{FILES}/run").text == second.hex()
    assert client.post(f"{FILES}/load", json={"side": "1"}).status_code == 200
    assert client.post(f"{FILES}/run").text == first.hex()


def test_an_uploaded_library_is_installed(client, make, add_wheel):
    add_wheel(make("other"), "listini", code="price = 42\n")
    name = "listini-1.0-py3-none-any.whl"
    wheel = client.get(f"{P}/functions/other/content", params={"path": f"wheels/{name}"}).content
    make("f", "import listini\ndef handler(event, context):\n    return listini.price\n",
         requirements="--no-index\n--find-links wheels\nlistini==1.0\n")  # fmt: skip
    assert upload(client, f"wheels/{name}", wheel).status_code == 200
    r = client.post(f"{FILES}/run")
    assert (r.status_code, r.text) == (200, "42")


def test_a_trial_says_which_variables_are_missing(client, deploy, project, write_chain):
    """It runs all the same, strict or not. A real call says nothing."""
    header = "x-missing-variables"
    create_variables(project, "v")
    variables_file(project, "v").write_text("A=1\nCITTÀ=1\nB=1")
    deploy("f", yaml="variables: { names: [A, CITTÀ], strict: true }")
    deploy("g", yaml="variables: { names: [CITTÀ, B] }")
    write_chain("c", "f", "g", "f")
    deploy()
    variables_file(project, "v").write_text("A=secret-1")
    r = client.post(f"{P}/functions/f/run", headers={VARIABLES_HEADER: "v"})
    assert (r.status_code, json.loads(r.headers[header])) == (200, ["CITTÀ"])
    assert json.loads(client.post(f"{P}/functions/f/run").headers[header]) == ["A", "CITTÀ"]
    r = client.post("/api/deployments/d/versions/3/run/c")
    assert (r.status_code, json.loads(r.headers[header])) == (200, ["CITTÀ", "B"])
    for path in ("/d/f", "/d/c"):
        r = client.post(path)
        assert r.status_code == 200 and header not in r.headers
    variables_file(project, "v").write_text("A=1\nCITTÀ=1\nB=1")
    assert header not in client.post("/api/deployments/d/versions/3/run/c").headers


def test_run_with_the_chosen_variables(client, make, project):
    make("f", "def handler(event, context): return [context.env.get('A'), [h for h in event.headers if 'litefunc' in h]]")
    create_variables(project, "test")
    variables_file(project, "test").write_text("A=uno")
    url = "/api/projects/p/functions/f/run"
    assert client.get(url).json() == [None, []]
    r = client.get(url, headers={VARIABLES_HEADER: "test"})
    assert r.json() == ["uno", []] and "x-deployment" not in r.headers
    assert "«altro»" in error(client.get(url, headers={VARIABLES_HEADER: "altro"}), 404)["message"]
    assert [(c["project"], c["deployment"], c["test"]) for c in client.get("/api/projects/p/functions/f/calls").json()] == [("p", None, 1)] * 2


def test_saved_tests(client, make, project):
    make("f")
    url = "/api/projects/p/functions/f/tests/due numeri"
    text = json.dumps({"method": "POST", "body": "{}"})
    saved = client.put(url, json={"text": text, "fingerprint": None}).json()
    assert (project / "functions/f/tests/due numeri.json").read_text() == text
    tests = client.get("/api/projects/p/functions/f").json()["tests"]
    assert tests == [{"name": "due numeri", "text": text, "fingerprint": saved["fingerprint"]}]
    error(client.put(url, json={"text": "{", "fingerprint": saved["fingerprint"]}), 422)
    assert client.request("DELETE", url, json={"fingerprint": saved["fingerprint"]}).status_code == 204
    assert client.get("/api/projects/p/functions/f").json()["tests"] == []


def test_publishing_needs_exact_library_versions(client, make, project):
    make("f", "import six\ndef handler(event, context): return 'ok'", requirements="six")
    assert client.get("/api/projects/p/functions/f/run").text == "ok"
    assert "six==" in error(client.post("/api/projects/p/functions/f/publish"), 422)["message"]
    assert not (project / "functions/f/versions").exists()


def test_calls(client, make):
    make("f", ECHO)
    id = client.get("/api/projects/p/functions/f/run").headers["x-call-id"]
    calls = client.get("/api/projects/p/functions/f/calls").json()
    assert [(c["id"], c["version"], c["status"]) for c in calls] == [(id, "draft", 200)] and "log" not in calls[0]
    assert "riga di log" in client.get(f"/api/calls/{id}").json()["log"]
    error(client.get("/api/calls/missing"), 404)


def test_calls_with_errors_only(client, deploy, write_chain, data):
    write_chain("c", "f")
    deploy("f")
    (data / "projects/q").mkdir()
    log = CallLog(data / "calls.db")
    for i in range(110):
        for name in ("f", "chains/c"):
            outcome = Outcome(200 if i else 500, None, {}, b"", None, "", 1)
            log.add(f"{name}-{i}", name, "1", time.time() - 200 + i, outcome, project="p", deployment="d", deployment_version="1")
    reader = {TOKEN_HEADER: Tokens(data).create("reader", "client", {"p": ["read"]}, None)[1]}
    stranger = {TOKEN_HEADER: Tokens(data).create("stranger", "client", {"q": ["read"]}, None)[1]}
    for url, failed in {f"{P}/functions/f/calls": ["f-0"], f"{P}/chains/c/calls": ["chains/c-0"], "/api/deployments/d/calls": ["chains/c-0", "f-0"]}.items():
        latest = client.get(url).json()
        assert len(latest) == 100 and {call["status"] for call in latest} == {200}
        found = client.get(f"{url}?errors=1", headers=reader).json()
        assert sorted(call["id"] for call in found) == failed and found[0].keys() == latest[0].keys()
        error(client.get(f"{url}?errors=1", headers=stranger), 403)


@pytest.mark.parametrize("body", [b"{", b"[]", b"{}", b'{"name": 1, "template": "json"}', b"\xff"])
def test_malformed_requests(client, body):
    error(client.post("/api/projects/p/functions", content=body), 400)


def test_text_that_cannot_be_saved(client, make):
    make("f")
    url = "/api/projects/p/functions/f/files/x.txt"
    error(client.put(url, content=b'{"text": "\\ud83d", "fingerprint": null}'), 422)


def test_syntax(client):
    def check(text):
        return client.post("/api/syntax", json={"text": text}).json()["error"]

    assert check("def f(): return 1") is None
    found = check("a = 1\nx = (\n")
    assert found["line"] == 2 and found["column"] == 5 and found["message"]
    assert check("a\0b")["line"] == 1


def test_unknown_api_address(client):
    error(client.get("/api/missing"), 404)


def test_nothing_can_be_called_below_api(anonymous, client, data, deploy, using):
    deploy("f", yaml="public: true")
    shutil.copytree(data / "deployments/d", data / "deployments/api")  # by hand: the console refuses the name
    for caller in (anonymous, client, using(), using({"*": ["call"]}), using({"p": ["read"]})):
        for method in ("GET", "POST", "DELETE", "OPTIONS", "PROPFIND"):
            r = caller.request(method, "/api/f", headers={"accept-language": "en"})
            assert error(r, 404) == {"code": 404, "message": "this address does not exist"}, method


def test_console_page(anonymous):
    r = anonymous.get("/console")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    policy = r.headers["content-security-policy"]
    assert "default-src 'self'" in policy and "frame-ancestors 'none'" in policy
    for asset in re.findall(r'(?:src|href)="(/console/[^"]+)"', r.text):
        if "/monaco/" not in asset:  # downloaded when the image is built
            assert anonymous.get(asset).status_code == 200, asset
    assert not re.search(r'(?:src|href)="(?:https?:)?//', r.text)


def test_console_addresses(anonymous):
    for url in ("/", "/console/"):
        assert anonymous.get(url).url.path == "/console", url
    assert anonymous.get("/console/index.html").headers["content-security-policy"] == (
        anonymous.get("/console").headers["content-security-policy"]
    )


# ---------- chains ----------


@pytest.fixture
def chain(client, make, project):
    """A chain called c, made of one published function."""
    make("upper", "def handler(event, context):\n    print('riga')\n    return event.text.upper()")
    publish(project, "upper")
    assert client.post("/api/projects/p/chains", json={"name": "c"}).status_code == 201
    return "/api/projects/p/chains/c"


def test_chain_detail_and_file(client, chain, project):
    assert client.get("/api/projects/p/chains").json() == [{"name": "c"}]
    error(client.post("/api/projects/p/chains", json={"name": "c"}), 409)
    detail = client.get(chain).json()
    [file] = detail["files"]
    assert file["path"] == "c.yaml" and detail["tests"] == [] and "upper" in client.get(f"{chain}/files/c.yaml").json()["text"]
    for wrong in ("/api/projects/p/chains/x", f"{chain}/files/other.yaml", f"{chain}/files/tests/c/a.json"):
        error(client.get(wrong), 404)
    (project / "chains/other.yaml").write_text("steps: []")
    error(client.put(f"{chain}/files/other.yaml", json={"text": "steps: [{function: upper}]", "fingerprint": None}), 404)


def test_saving_a_chain_checks_it(client, chain, data):
    url = f"{chain}/files/c.yaml"
    before = client.get(url).json()
    for wrong, expected in (("steps: [", "YAML"), ("steps: [{function: upper}, {function: x}]", "passo 2")):
        assert expected in error(client.put(url, json={"text": wrong, "fingerprint": before["fingerprint"]}), 422)["message"]
    assert client.get(url).json() == before
    text = "steps: [{function: upper}, {function: upper}]"
    assert client.put(url, json={"text": text, "fingerprint": before["fingerprint"]}).json()["text"] == text
    assert error(client.put(url, json={"text": text, "fingerprint": before["fingerprint"]}), 409)["current"]["text"] == text


def test_broken_chain_can_be_opened(client, chain, project):
    (project / "chains/c.yaml").write_text("steps: [")
    assert client.get(chain).status_code == 200
    assert client.get(f"{chain}/files/c.yaml").json()["text"] == "steps: ["


def test_chain_run_tests_and_calls(client, chain, make, project):
    r = client.post(f"{chain}/run", content="ciao")
    assert (r.status_code, r.text) == (200, "CIAO")
    [call] = client.get(f"{chain}/calls").json()
    assert call["id"] == r.headers["x-call-id"] and "riga" in client.get(f"/api/calls/{call['id']}").json()["log"]
    error(client.get("/api/projects/p/chains/x/calls"), 404)
    (project / "chains/c-b.yaml").write_text("steps: [{function: upper}]")
    error(client.post(f"{chain}/run-b"), 404)

    make("cookie", "def handler(event, context): return event.headers.get('cookie', 'none')")
    publish(project, "cookie")
    (project / "chains/c.yaml").write_text("steps: [{function: cookie}]")
    assert client.post(f"{chain}/run").text == "none"

    r = client.put(f"{chain}/tests/uno", json={"text": "{}", "fingerprint": None})
    assert (project / "chains/tests/c/uno.json").read_text() == "{}"
    assert [t["name"] for t in client.get(chain).json()["tests"]] == ["uno"]
    error(client.put("/api/projects/p/chains/x/tests/uno", json={"text": "{}", "fingerprint": None}), 404)
    assert client.request("DELETE", f"{chain}/tests/uno", json={"fingerprint": r.json()["fingerprint"]}).status_code == 204


def test_run_a_chain_with_the_chosen_versions(client, chain, make, project):
    make("upper", "def handler(event, context): return event.text.upper() + context.env.get('END', '')")
    make("last", "def handler(event, context): return event.text + '.'")
    (project / "chains/c.yaml").write_text("steps: [{function: upper}, {function: last}, {function: upper}]")
    create_variables(project, "test")
    variables_file(project, "test").write_text("END=!")

    def run(**headers):
        r = client.post(f"{chain}/run", content="ciao", headers=headers)
        return r.text, r.headers["x-version"]

    assert run() == ("CIAO.", "draft, draft, draft")
    assert run(**{VARIABLES_HEADER: "test"}) == ("CIAO!.!", "draft, draft, draft")
    assert run(**{VARIABLES_HEADER: "test", VERSIONS_HEADER: "upper=1"}) == ("CIAO.", "1, draft, 1")
    e = error(client.post(f"{chain}/run", headers={VERSIONS_HEADER: "last=9"}), 404)
    assert (e["chain"], e["function"], e["step"]) == ("c", "last", 2)
    assert {c["test"] for c in client.get(f"{chain}/calls").json()} == {1}


def test_projects_do_not_mix(client, make, data, project):
    make("f", ECHO)
    (data / "projects/q").mkdir()
    client.get("/api/projects/p/functions/f/run")
    assert client.get("/api/projects/q/functions").json() == []
    for url in ("/api/projects/q/functions/f", "/api/projects/q/functions/f/calls", "/api/projects/x/functions", "/api/projects/..%2Fp/functions"):
        error(client.get(url), 404)


def test_delete_function_and_chain(client, chain, data, project, deploy):
    deploy()
    assert client.post("/d/c", content="x").text == "X"
    (project / "chains/broken.yaml").write_text("steps: [")  # it must not get in the way
    (project / "chains/b.yaml").write_text("steps: [{function: upper}]")
    assert client.put(f"{chain}/tests/uno", json={"text": "{}", "fingerprint": None}).status_code == 200
    assert "b, c" in error(client.delete("/api/projects/p/functions/upper"), 409)["message"]

    for name in ("b", "c"):
        assert client.delete(f"/api/projects/p/chains/{name}").status_code == 204
    assert not (project / "chains/tests/c").exists()
    assert client.get("/api/projects/p/chains").json() == [{"name": "broken"}]
    error(client.delete(chain), 404)

    assert client.post("/d/c", content="x").text == "X"  # the deployment has its own copy of the chain
    assert "d v1" in error(client.delete("/api/projects/p/functions/upper"), 409)["message"]
    assert client.delete("/api/deployments/d").status_code == 204
    assert client.delete("/api/projects/p/functions/upper").status_code == 204
    assert client.get("/api/projects/p/functions").json() == []
    error(client.get("/api/projects/p/functions/upper"), 404)
    error(client.delete("/api/projects/p/functions/upper"), 404)
    assert CallLog(data / "calls.db").recent("upper")  # the log keeps its 30 days


def test_duplicate_function_and_chain(client, chain, data):
    assert client.post("/api/projects/p/functions/upper/duplicate", json={"name": "copy"}).status_code == 201
    assert client.post("/api/projects/p/functions/copy/run", content="ciao").text == "CIAO"
    assert client.get("/api/projects/p/functions/copy").json()["versions"] == []
    error(client.post("/api/projects/p/functions/upper/duplicate", json={"name": "copy"}), 409)

    assert client.put(f"{chain}/tests/uno", json={"text": "{}", "fingerprint": None}).status_code == 200
    assert client.post(f"{chain}/duplicate", json={"name": "d"}).status_code == 201
    assert client.post("/api/projects/p/chains/d/run", content="ciao").text == "CIAO"
    assert [t["name"] for t in client.get("/api/projects/p/chains/d").json()["tests"]] == ["uno"]
    for source, name, code in (("c", "d", 409), ("c", "A", 422), ("x", "e", 404)):
        error(client.post(f"/api/projects/p/chains/{source}/duplicate", json={"name": name}), code)


def test_dashboard(client, make, data, project, write_chain):
    base = int(time.time()) - 10_000  # older calls are deleted
    make("f")
    make("g")
    publish(project, "g")
    write_chain("c", "f")
    for name in ("d", "e"):
        create_deployment(data, "p", name, {"functions": {"g": "1"}, "chains": {}, "variables": None})
    calls = [("f", "d", 100, 10, 200), ("f", "d", 150, 30, 500), ("f", "d", 250, 20, 404), ("f", "e", 260, 5, 200),
             ("f", None, 260, 9999, 500), ("f", "d test", 261, 9999, 500), ("g", "d", 299, 40, 200), ("g", "d", 5000, 40, 200), ("g", "d", 99, 7, 200),
             ("chains/c", "d", 120, 500, 200), ("chains/removed", "e", 120, 1, 200),  # not in the project any more, but still in service
             ("f", "deleted", 120, 1, 500), ("removed", None, 120, 1, 500), ("chains/removed", None, 120, 1, 500)]  # fmt: skip
    log = CallLog(data / "calls.db")
    for number, (name, deployment, start, duration, status) in enumerate(calls):
        used, _, test = (deployment or " test").partition(" ")
        outcome = Outcome(status, None, {}, b"", None, "", duration)
        log.add(str(number), name, "1", base + start, outcome, project="p", deployment=used or None, test=bool(test))
        log.add(f"other-{number}", name, "1", base + start, outcome, project="q", deployment=used or None, test=bool(test))
        log.add(f"old-{number}", name, "1", base + start, outcome)

    r = client.get(f"/api/dashboard?project=p&edge={base + 100}&edge={base + 200}&edge={base + 300}").json()
    assert r["functions"] == [
        {"project": "p", "name": "f", "deployment": "d", "calls": 3, "errors": 2, "typical": 20, "slow": 30, "last": base + 250},
        {"project": "p", "name": "g", "deployment": "d", "calls": 2, "errors": 0, "typical": 40, "slow": 40, "last": base + 5000},
        {"project": "p", "name": "f", "deployment": "e", "calls": 1, "errors": 0, "typical": 5, "slow": 5, "last": base + 260},
    ]
    assert r["chains"] == [
        {"project": "p", "name": "chains/c", "deployment": "d", "calls": 1, "errors": 0, "typical": 500, "slow": 500, "last": base + 120, "in_project": True},
        {"project": "p", "name": "chains/removed", "deployment": "e", "calls": 1, "errors": 0, "typical": 1, "slow": 1, "last": base + 120, "in_project": False},
    ]
    assert r["totals"] == {"calls": 6, "errors": 2, "typical": 20}
    assert r["timeline"] == [{"calls": 2, "errors": 1}, {"calls": 3, "errors": 1}, {"calls": 1, "errors": 0}]

    r = client.get(f"/api/dashboard?project=p&edge={base + 100}&edge={base + 200}&tests=1").json()
    assert r["totals"]["calls"] == 8
    assert [(f["name"], f["deployment"], f["calls"]) for f in r["functions"]] == [("f", "d", 3), ("f", None, 2), ("g", "d", 2), ("f", "e", 1)]
    assert client.get(f"/api/dashboard?project=p&edge={base + 9999}").json() == {
        "totals": {"calls": 0, "errors": 0, "typical": None}, "functions": [], "chains": [], "timeline": [{"calls": 0, "errors": 0}],
    }  # fmt: skip


def test_the_calls_before_and_after_a_time(client, deploy, data):
    deploy("f")
    log, now = CallLog(data / "calls.db"), time.time() - 1000
    for number in range(8):
        log.add(str(number), "f", "1", now + number, Outcome(500 if number % 2 else 200, None, {}, b"", None, "", 1), project="p", deployment="d")
    for url in (f"{P}/functions/f/calls", "/api/deployments/d/calls"):

        def ids(query):
            return "".join(call["id"] for call in client.get(f"{url}?{query}").json())

        assert ids("") == "76543210"
        assert ids("limit=3") == "765"
        assert ids(f"limit=3&before={now + 5}") == "432"  # the closest ones, always from the latest
        assert ids(f"limit=3&after={now + 2}") == "543"
        assert ids(f"after={now + 2}&before={now + 5}") == "43"
        assert ids(f"errors=1&limit=2&before={now + 7}") == "53"
        assert ids(f"before={now}") == ids(f"after={now + 7}") == ""
        for wrong in ("before=x", "before=nan", "after=", "after=inf", "limit=0", "limit=1001", "limit=x", "limit=-1", "limit="):
            assert wrong.split("=")[0] in error(client.get(f"{url}?{wrong}"), 400)["message"], wrong


@pytest.mark.parametrize("query", ["", "?edge=x", "?edge=2&edge=1", "?edge=nan", "?" + "&".join(f"edge={n}" for n in range(101))])
def test_dashboard_with_wrong_edges(client, query):
    assert "edge" in error(client.get(f"/api/dashboard{query}"), 400)["message"]


def test_dashboard_of_all_the_projects(client, using, data, make):
    """The same names in two projects stay apart, and nobody sees a project that the token cannot read."""
    client.post("/api/projects", json={"name": "q"})
    make("f")
    shutil.copytree(data / "projects/p/functions", data / "projects/q/functions")
    log = CallLog(data / "calls.db")
    for project, deployment, calls in (("p", "d", 2), ("q", "e", 1)):
        publish(data / "projects" / project, "f")
        create_deployment(data, project, deployment, {"functions": {"f": "1"}, "chains": {}, "variables": None})
        for number in range(calls):
            log.add(f"{project}{number}", "f", "1", time.time(), Outcome(200, None, {}, b"", None, "", 1), project=project, deployment=deployment)
        log.add(f"{project}t", "f", "1", time.time(), Outcome(200, None, {}, b"", None, "", 1), project=project, test=True)

    def found(client, query=""):
        answer = client.get(f"/api/dashboard?edge=1{query}").json()
        return answer["totals"]["calls"], [(f["project"], f["name"], f["deployment"], f["calls"]) for f in answer["functions"]]

    both = [("p", "f", "d", 2), ("q", "f", "e", 1)]
    assert found(client) == (3, both)
    assert found(client, "&project=q") == (1, both[1:])
    assert found(client, "&tests=1") == (5, [both[0], ("p", "f", None, 1), ("q", "f", None, 1), both[1]])
    error(client.get("/api/dashboard?edge=1&project=missing"), 404)

    reader = using({"q": ["read"]})
    assert found(reader) == (1, both[1:])
    for name in ("p", "missing"):  # without saying which of the two exists
        assert "read" in error(reader.get(f"/api/dashboard?edge=1&project={name}"), 403)["message"]
    assert found(using({"*": ["call"]})) == (0, [])


def test_slow_calls_ignore_the_rare_ones(client, deploy, data):
    deploy("f")
    log = CallLog(data / "calls.db")
    for number in range(100):
        log.add(str(number), "f", "1", time.time(), Outcome(200, None, {}, b"", None, "", number + 1), project="p", deployment="d")
    [f] = client.get(f"/api/dashboard?project=p&edge=1").json()["functions"]
    assert (f["typical"], f["slow"]) == (50, 95)


# ---------- projects, variables and deployments ----------


def test_projects(client, data):
    assert client.get("/api/projects").json() == ["p"]
    assert client.post("/api/projects", json={"name": "blog"}).status_code == 201
    error(client.post("/api/projects", json={"name": "blog"}), 409)
    error(client.post("/api/projects", json={"name": "../x"}), 422)
    assert client.get("/api/projects").json() == ["blog", "p"]
    assert client.delete("/api/projects/blog").status_code == 204 and client.get("/api/projects").json() == ["p"]
    error(client.delete("/api/projects/blog"), 404)


def test_publishing_the_same_draft_again_makes_no_other_version(client, data, project, make):
    make("f", yaml="tags: [a]")
    publish = lambda: client.post(f"{P}/functions/f/publish").json()
    assert publish() == {"version": "1", "created": True}
    assert publish() == publish() == {"version": "1", "created": False}
    assert [row["detail"] for row in actions.read(data)["actions"]] == ["v1"]  # nothing has been done
    (project / "functions/f/draft/extra").mkdir()
    (project / "functions/f/draft/extra/a.txt").write_text("a")
    assert publish() == {"version": "2", "created": True}
    lock = project / "functions/f/versions/2.lock"
    lock.chmod(0o644)
    lock.write_text("six==1.16.0\n")  # the same files, with other libraries
    assert publish() == {"version": "3", "created": True}
    (project / "functions/f/versions/3.lock").unlink()
    assert publish() == {"version": "4", "created": True}
    make("f", yaml="tags: [b]")
    assert publish() == {"version": "5", "created": True}


def test_deployment_cycle(client, make, project):
    make("f", "def handler(e, c): return 'one'")
    client.post(f"{P}/functions/f/publish")
    parts = {"functions": {"f": "1"}, "chains": {}, "variables": None}
    r = client.post(f"{P}/deployments", json={"name": "shop", **parts})
    assert (r.status_code, r.json()) == (201, {"version": "1"})
    assert client.post("/api/deployments/shop/activate", json={"version": "1", "active": None}).status_code == 204
    make("f", "def handler(e, c): return 'two'")
    client.post(f"{P}/functions/f/publish")
    r = client.post("/api/deployments/shop/versions", json=parts | {"functions": {"f": "2"}})
    assert (r.status_code, r.json()) == (201, {"version": "2"})

    trial = client.get("/api/deployments/shop/versions/2/run/f")
    assert (trial.text, trial.headers["x-deployment"], client.get("/shop/f").text) == ("two", "shop/2", "one")
    client.post("/api/deployments/shop/activate", json={"version": "2", "active": "1"})
    assert client.get("/shop/f").text == "two"
    client.post("/api/deployments/shop/activate", json={"version": "1", "active": "2"})
    assert client.get("/shop/f").text == "one"

    calls = client.get(f"{P}/functions/f/calls").json()
    assert [(c["test"], c["deployment"], c["deployment_version"]) for c in calls] == [
        (0, "shop", "1"), (0, "shop", "2"), (0, "shop", "1"), (1, "shop", "2"),
    ]  # fmt: skip
    assert len(client.get("/api/deployments/shop/calls").json()) == 3
    assert client.get(f"{P}/deployments").json() == [{"name": "shop", "active": "1", "paused": {}}]
    assert [v["version"] for v in client.get("/api/deployments/shop").json()["versions"]] == ["2", "1"]

    assert "shop v2, shop v1" in error(client.delete(f"{P}/functions/f"), 409)["message"]
    assert "shop" in error(client.delete(P), 409)["message"]
    error(client.delete("/api/deployments/shop/versions/1"), 409)
    assert client.delete("/api/deployments/shop/versions/2").status_code == 204
    assert client.delete("/api/deployments/shop").status_code == 204
    error(client.get("/shop/f"), 404)
    for method, url in (("GET", ""), ("GET", "/calls"), ("DELETE", ""), ("GET", "/versions/1/run/f")):
        error(client.request(method, f"/api/deployments/shop{url}"), 404)
    assert client.delete(f"{P}/functions/f").status_code == 204 and client.delete(P).status_code == 204


def test_wrong_deployments(client, deploy):
    deploy("f")
    good = {"name": "shop", "functions": {"f": "1"}, "chains": {}, "variables": None}
    for change, code in (({"name": "../api"}, 422), ({"name": "d"}, 409), ({"functions": {}}, 422), ({"functions": {"f": 1}}, 422), ({"functions": []}, 400),
                         ({"variables": "x"}, 422), ({"chains": {"c": "steps: [{function: g}]"}}, 422)):  # fmt: skip
        error(client.post(f"{P}/deployments", json=good | change), code)
    del good["variables"]
    assert "variables" in error(client.post(f"{P}/deployments", json=good), 400)["message"]
    assert client.get(f"{P}/deployments").json() == [{"name": "d", "active": "1", "paused": {}}]


def test_trial_of_a_deployment(client, deploy, make, project, write_chain):
    """It uses what the version says, whatever the project and the request say now."""
    create_variables(project, "v")
    create_variables(project, "other")
    variables_file(project, "v").write_text("A=uno")
    variables_file(project, "other").write_text("A=due")
    write_chain("c", "f")
    deploy("f", "def handler(e, c): return [c.env['A'], e.path, e.headers.get('cookie')]", "methods: [GET, POST, PATCH]")
    make("f", "broken")
    write_chain("c", text="steps: [")
    url = "/api/deployments/d/versions/1/run"
    headers = {VARIABLES_HEADER: "other", VERSIONS_HEADER: "f=draft"}
    assert client.patch(f"{url}/f/a/b", headers=headers).json() == ["uno", "/a/b", None]
    r = client.post(f"{url}/c", headers=headers)
    assert (r.json(), r.headers["x-version"]) == (["uno", "", None], "1")
    assert "«g»" in error(client.get(f"{url}/g"), 404)["message"]
    error(client.get("/api/deployments/d/versions/9/run/f"), 404)
    assert [c["test"] for c in client.get(f"{P}/chains/c/calls").json()] == [1]
    assert client.get("/api/deployments/d/calls").json() == []


def test_a_trial_has_the_token_of_the_console(client, deploy, data, write_chain):
    write_chain("c", "f")
    deploy("f")
    for url in (f"{P}/functions/f/run", f"{P}/chains/c/run", "/api/deployments/d/versions/1/run/f"):
        assert client.post(url).status_code == 200
    token = Tokens(data).check(client.management)
    rows = CallLog(data / "calls.db").recent()
    assert {(row["token"], row["token_name"]) for row in rows} == {(token.id, token.name)}
    assert sorted(row["function"] for row in rows) == ["chains/c", "f", "f", "f"]  # one is the step of the chain


def test_parts_of_a_project(client, make, project, write_chain):
    assert client.get(f"{P}/parts").json() == {"functions": [], "chains": {}, "variables": []}
    make("f"), make("g")
    publish(project, "f"), publish(project, "f")
    create_variables(project, "v")
    text = write_chain("c", "g", "f", "g", "gone").read_text()
    assert client.get(f"{P}/parts").json() == {
        "functions": [{"name": "f", "versions": ["2", "1"]}, {"name": "g", "versions": []}], "chains": {"c": text}, "variables": ["v"],
    }  # fmt: skip
    used = client.get(f"{P}/chains/c").json()["functions"]
    assert used == [{"name": "g", "versions": []}, {"name": "f", "versions": ["2", "1"]}]
    write_chain("c", text="steps: [")
    assert client.get(f"{P}/chains/c").json()["functions"] == []
    write_chain("c").write_bytes(b"\xff")
    assert client.get(f"{P}/parts").json()["chains"] == {} and client.get(f"{P}/chains/c").json()["functions"] == []


def test_variables_in_use(client, deploy, project):
    assert client.post(f"{P}/variables", json={"name": "v"}).status_code == 201
    error(client.post(f"{P}/variables", json={"name": "v"}), 409)
    before = client.get(f"{P}/variables/v").json()
    assert (before["name"], before["text"], before["deployments"]) == ("v", "", [])
    saved = client.put(f"{P}/variables/v", json={"text": "A=secret-1", "fingerprint": before["fingerprint"]}).json()
    deploy("f", "def handler(e, c): return c.env['A']")
    deploy()
    changes = client.post(f"{P}/variables/v/changes", json={"text": "A=secret-2\nB=1"})
    assert changes.json() == {"added": ["B"], "changed": ["A"], "removed": [], "deployments": [{"name": "d", "version": "2"}], "groups": [], "required": []}  # only the active one
    assert "secret" not in changes.text
    e = error(client.put(f"{P}/variables/v", json={"text": "secret-3", "fingerprint": saved["fingerprint"]}), 422)
    assert "riga 1" in e["message"] and "secret" not in e["message"]
    assert client.put(f"{P}/variables/v", json={"text": "A=secret-2", "fingerprint": saved["fingerprint"]}).status_code == 200
    error(client.put(f"{P}/variables/v", json={"text": "A=mine", "fingerprint": saved["fingerprint"]}), 409)
    assert client.get("/d/f").text == "secret-2"
    assert [d["version"] for d in client.get(f"{P}/variables/v").json()["deployments"]] == ["2", "1"]
    assert "d v2, d v1" in error(client.delete(f"{P}/variables/v"), 409)["message"]

    client.post(f"{P}/variables", json={"name": "free"})
    assert client.get(f"{P}/variables").json() == ["free", "v"]
    assert client.delete(f"{P}/variables/free").status_code == 204
    for method, url in (("GET", ""), ("DELETE", ""), ("POST", "/changes"), ("PUT", "")):
        error(client.request(method, f"{P}/variables/free{url}", json={"text": "", "fingerprint": "x"}), 404)


def test_a_variable_that_is_needed_cannot_be_removed(client, data, deploy, project):
    """Only by a function in service, and only if it is strict. Its value can change."""
    create_variables(project, "v")
    file = variables_file(project, "v")
    file.write_text("A=secret-1\nB=secret-2\nC=secret-3\nOLD=secret-4")
    deploy("old", yaml="variables: { names: [OLD], strict: true }")
    shutil.rmtree(project / "functions/old")  # from here on, only in a version that is not active
    deploy("f", yaml="variables: { names: [A, B, LOST], strict: false }")
    deploy("f", yaml="variables: { names: [A, B], strict: true }")
    deploy("g", yaml="variables: { names: [C, LOST] }")

    def save(text):
        answers = [
            client.post(f"{P}/variables/v/changes", json={"text": text}),
            client.put(f"{P}/variables/v", json={"text": text, "fingerprint": client.get(f"{P}/variables/v").json()["fingerprint"]}),
        ]
        assert not any("secret" in r.text for r in answers if r.request.method == "POST" or r.is_error)
        return answers[0].json()["required"], answers[1]

    before = file.read_text()
    for text in ("B=secret-2\nC=3", "A=\nB=secret-2\nC=3", "RENAMED=secret-1\nB=secret-2\nC=3"):
        required, refused = save(text)
        assert required == [{"deployment": "d", "function": "f", "names": ["A"], "strict": True}]
        message = error(refused, 422)["message"]
        assert "«f»" in message and "«d»" in message and message.endswith(": A") and file.read_text() == before
    assert error(save("C=3")[1], 422)["message"].endswith(": A, B")

    required, saved = save("A=changed\nB=secret-2")  # C is needed by g, which only warns; LOST was already missing; OLD is not in service
    assert required == [{"deployment": "d", "function": "g", "names": ["C"], "strict": False}] and saved.status_code == 200
    file.write_text("B=secret-2")  # by hand
    assert client.post("/d/f").status_code == 200  # a call is never stopped
    required, saved = save("B=changed\nNEW=1")
    assert required == [] and saved.status_code == 200
    file.write_text("only-a-secret")  # nobody knows what was there
    assert save("NEW=1")[1].status_code == 200


GROUPS = f"{P}/groups"


@pytest.fixture
def groups(project):
    """Variables with two names, which share one, and the group `both`, where the second ones win."""
    for name, text in (("common", "HOST=secret-1\nLANG=it"), ("live", "HOST=secret-2 # [secret]")):
        create_variables(project, name)
        variables_file(project, name).write_text(text)
    create_group(project, "both", ["common", "live"])


def put_variables(client, name, text):
    return client.put(f"{P}/variables/{name}", json={"text": text, "fingerprint": client.get(f"{P}/variables/{name}").json()["fingerprint"]})


def put_group(client, *names):
    return client.put(f"{GROUPS}/both", json={"variables": names, "fingerprint": client.get(f"{GROUPS}/both").json()["fingerprint"]})


@pytest.fixture
def serve(make, data, project):
    """Puts f in service in the deployment d, with the group `both`."""

    def _serve(code="def handler(event, context): return 1", yaml=""):
        make("f", code, yaml)
        publish(project, "f")
        create_deployment(data, "p", "d", {"functions": {"f": "1"}, "chains": {}, "variables": "both"})
        activate(data, "d", "1")

    return _serve


def test_groups(client, project, groups):
    assert client.get(GROUPS).json() == ["both"] and client.get(f"{P}/variables").json() == ["common", "live"]
    assert client.get(f"{P}/parts").json()["variables"] == ["both", "common", "live"]
    found = client.get(f"{GROUPS}/both").json()
    assert (found["variables"], found["error"], found["deployments"], found["tests"]) == (["common", "live"], None, [], [])
    assert found["texts"] == {"common": "HOST=secret-1\nLANG=it", "live": "HOST=secret-2 # [secret]"}

    [listed] = client.get(f"{P}/overview").json()["groups"]
    assert (listed["members"], listed["count"]) == (["common", "live"], 2)  # HOST, which repeats, counts once

    assert client.post(GROUPS, json={"name": "other", "variables": ["live"]}).status_code == 201
    assert list(client.get(f"{GROUPS}/other").json()["texts"]) == ["live"]  # only of its variables
    for name, names, code in (("other", ["live"], 409), ("live", ["live"], 409), ("no", ["both"], 422), ("no", [], 422), ("no", [["live"]], 422), ("no", "live", 400)):
        error(client.post(GROUPS, json={"name": name, "variables": names}), code)
    error(client.post(f"{P}/variables", json={"name": "both"}), 409)

    assert put_group(client, "live", "common").status_code == 200
    assert client.get(f"{GROUPS}/both").json()["variables"] == ["live", "common"]
    error(client.put(f"{GROUPS}/both", json={"variables": ["live"], "fingerprint": found["fingerprint"]}), 409)
    for wrong in (["live", "live"], [], ["missing"], ["other"]):
        error(put_group(client, *wrong), 422)
        error(client.post(f"{GROUPS}/both/changes", json={"variables": wrong}), 422)
    for method, url in (("GET", ""), ("DELETE", ""), ("PUT", ""), ("POST", "/changes")):
        for name in ("missing", "live"):
            error(client.request(method, f"{GROUPS}/{name}{url}", json={"variables": ["live"], "fingerprint": "x"}), 404)
    assert client.delete(f"{GROUPS}/other").status_code == 204 and client.get(GROUPS).json() == ["both"]


def test_a_damaged_group_can_be_put_right(client, project, groups):
    (project / "variables/both.yaml").write_text("variables: [common, common]")
    found = client.get(f"{GROUPS}/both").json()
    assert found["variables"] == [] and "«both»" in found["error"]
    assert client.get(f"{P}/overview").status_code == 200
    assert put_group(client, "live").status_code == 200 and client.get(f"{GROUPS}/both").json()["error"] is None
    variables_file(project, "live").unlink()  # by hand
    found = client.get(f"{GROUPS}/both").json()
    assert found["variables"] == ["live"] and found["texts"] == {"live": None}
    assert put_group(client, "common").status_code == 200


def test_calls_and_trials_with_a_group(client, groups, serve):
    serve("def handler(event, context): return {name: context.env.get(name) for name in ('HOST', 'LANG')}")
    assert client.get("/d/f").json() == {"HOST": "secret-2", "LANG": "it"}
    assert client.get(f"{P}/functions/f/run", headers={VARIABLES_HEADER: "both"}).json() == {"HOST": "secret-2", "LANG": "it"}
    assert put_group(client, "live", "common").status_code == 200
    assert client.get("/d/f").json()["HOST"] == "secret-1"  # from the next call


def test_a_group_that_cannot_be_read_is_not_saved(client, project, groups, serve):
    """Also without the page, which asks for the changes first: the calls would stop."""
    serve(yaml="variables: { names: [HOST], strict: true }")
    create_variables(project, "hand")
    variables_file(project, "hand").write_text("only-a-secret")
    for r in (put_group(client, "hand"), client.post(f"{GROUPS}/both/changes", json={"variables": ["common", "hand"]})):
        assert "«hand»" in error(r, 422)["message"] and "secret" not in r.text
    assert client.get("/d/f").status_code == 200


@pytest.mark.parametrize("text", ["HOST=a\nFROM=Shop: secret-3", "variables: [common]\nPASSWORD=secret-3: x", "variables: [common\nPASSWORD: 'secret-3'"])
def test_a_damaged_group_does_not_show_its_content(client, project, groups, serve, text):
    """It can be variables with the wrong extension: the values would reach who can only call, and the log."""
    serve()
    (project / "variables/both.yaml").write_text(text)
    for r in (client.get("/d/f"), client.get(f"{P}/overview"), client.get(f"{GROUPS}/both")):
        assert "«both»" in r.text and "secret-3" not in r.text


def test_putting_variables_right_says_what_is_still_missing(client, project, groups, serve):
    """While it could not be read nobody could tell. It does not block: the calls are stopped, and would stay so."""
    serve(yaml="variables: { names: [LANG], strict: true }")
    variables_file(project, "live").write_text("by hand, and wrong")
    assert put_variables(client, "common", "HOST=1").status_code == 200
    lost = client.post(f"{P}/variables/live/changes", json={"text": "HOST=2"}).json()["required"]
    assert lost == [{"deployment": "d", "function": "f", "names": ["LANG"], "strict": False}]
    assert put_variables(client, "live", "HOST=2").status_code == 200


def test_who_uses_variables_through_a_group(client, project, groups, serve):
    serve()
    (project / "functions/f/tests").mkdir(exist_ok=True)
    (project / "functions/f/tests/uno.json").write_text('{"variables": "both"}')
    use = {"name": "d", "version": "1", "active": True}
    whole, part = client.get(f"{GROUPS}/both").json(), client.get(f"{P}/variables/common").json()
    assert whole["deployments"] == [use] and part["deployments"] == [use | {"through": "both"}]
    assert whole["tests"] == [{"id": "functions/f", "test": "uno"}] and part["tests"] == [{"id": "functions/f", "test": "uno", "through": "both"}]
    found = client.get(f"{P}/overview").json()
    assert [(g["name"], g["used"], len(g["deployments"])) for g in found["variables"]] == [("common", True, 1), ("live", True, 1)]
    assert [(g["name"], g["count"], g["used"], len(g["deployments"])) for g in found["groups"]] == [("both", 2, True, 1)]

    assert "gruppi: both" in error(client.delete(f"{P}/variables/common"), 409)["message"]
    assert "d v1" in error(client.delete(f"{GROUPS}/both"), 409)["message"]


def test_what_some_variables_change_in_their_groups(client, project, groups, serve):
    create_group(project, "idle", ["live", "common"])  # no deployment uses it
    serve()
    r = client.post(f"{P}/variables/common/changes", json={"text": "HOST=secret-3\nLANG=en\nNEW=1"})
    assert r.json() == {
        "added": ["NEW"], "changed": ["HOST", "LANG"], "removed": [], "required": [],
        "deployments": [{"name": "d", "version": "1", "through": "both"}],
        "groups": [{"name": "both", "added": ["NEW"], "changed": ["LANG"], "removed": [], "covered": {"HOST": "live"}}],
    }  # fmt: skip
    [both] = client.post(f"{P}/variables/live/changes", json={"text": ""}).json()["groups"]
    assert both == {"name": "both", "added": [], "changed": ["HOST"], "removed": [], "covered": {}}  # that of common is back
    r = client.post(f"{GROUPS}/both/changes", json={"variables": ["live"]})
    assert r.json() == {"added": [], "changed": [], "removed": ["LANG"], "deployments": [{"name": "d", "version": "1"}], "required": []}
    assert "secret" not in r.text


def test_a_needed_variable_cannot_be_lost_in_a_group(client, project, groups, serve):
    serve(yaml="variables: { names: [HOST, LANG], strict: true }")
    create_variables(project, "blank")
    variables_file(project, "blank").write_text("LANG=")
    assert put_variables(client, "live", "").status_code == 200  # the one of common is back
    for refused in (put_variables(client, "common", "LANG=it"), put_group(client, "live"), put_group(client, "common", "blank")):
        assert "«f»" in error(refused, 422)["message"]
    assert put_group(client, "blank", "common").status_code == 200  # an empty value that is covered
    [lost] = client.post(f"{GROUPS}/both/changes", json={"variables": ["common", "blank"]}).json()["required"]
    assert lost == {"deployment": "d", "function": "f", "names": ["LANG"], "strict": True}
    variables_file(project, "common").write_text("only-a-secret")  # its calls are already stopped
    assert put_variables(client, "common", "NEW=1").status_code == 200


def test_variables_linked_outside_cannot_be_edited(client, make, tmp_path, project):
    make("f", "def handler(event, context): return context.env['A']")
    create_variables(project, "v")
    (tmp_path / "shared.env").write_text("A=1")
    variables_file(project, "v").unlink()
    (project / "variables/v.env").symlink_to(tmp_path / "shared.env")
    found = client.get(f"{P}/variables/v").json()
    assert (found["text"], found["fingerprint"]) == (None, None)
    assert client.get(f"{P}/functions/f/run", headers={VARIABLES_HEADER: "v"}).text == "1"
    error(client.put(f"{P}/variables/v", json={"text": "A=2", "fingerprint": "x"}), 422)
    assert (tmp_path / "shared.env").read_text() == "A=1"


def test_overview(client, data, deploy, make, project, write_chain):
    create_variables(project, "v")
    variables_file(project, "v").write_text("KEY=secret-1\nOTHER=x")
    write_chain("c", "f")
    deploy("f")
    publish(project, "f")
    write_chain("c", "f", "f")
    make("draft-only", yaml="tags: [x]")
    create_deployment(data, "p", "idle", {"functions": {"f": "2"}, "chains": {}, "variables": None})
    client.get("/d/f")
    client.post("/d/c")
    client.get("/api/deployments/d/versions/1/run/f")  # a trial does not count
    r = client.get(f"{P}/overview")
    found = r.json()
    use = {"deployment": "d", "version": None, "changed": False, "problem": None, "paused": None, "public": False}
    assert found["deployments"] == [
        {"name": "d", "active": "1", "functions": 1, "chains": 1, "variables": "v", "problem": None, "paused": {}, "calls": 2, "errors": 0},
        {"name": "idle", "active": None, "functions": 0, "chains": 0, "variables": None, "problem": None, "paused": {}, "calls": 0, "errors": 0},
    ]
    assert found["functions"] == [
        {"name": "draft-only", "tags": ["x"], "latest": None, "scheduled": False, "public": False, "deployments": []},
        {"name": "f", "tags": [], "latest": "2", "scheduled": False, "public": False, "deployments": [use | {"version": "1"}]},
    ]
    assert found["chains"] == [{"name": "c", "steps": ["f", "f"], "error": None, "public": False, "deployments": [use | {"changed": True}]}]
    assert found["variables"] == [{"name": "v", "count": 2, "members": [], "error": None, "used": True, "deployments": [use]}]
    assert "secret" not in r.text and "KEY" not in r.text
    assert client.get(f"{P}/functions/f").json()["deployments"] == found["functions"][1]["deployments"]
    assert client.get(f"{P}/chains/c").json()["deployments"] == found["chains"][0]["deployments"]


def test_home(client, data, deploy, make, project, write_chain):
    create_variables(project, "v")
    variables_file(project, "v").write_text("KEY=secret-1")
    write_chain("c", "f")
    deploy("f")
    client.post("/d/c")
    client.get("/api/deployments/d/versions/1/run/f")  # a trial does not count
    for name in ("vuoto", "rotto"):
        (data / "projects" / name).mkdir()
    r = client.get("/api/home")
    nothing = {"functions": 0, "chains": 0, "variables": 0, "deployments": [], "calls": 0, "errors": 0}
    d = {"name": "d", "version": "1", "problem": None, "paused": {}, "debug": {}}
    p = {"name": "p", "functions": 1, "chains": 1, "variables": 1, "deployments": [d], "calls": 1, "errors": 0}
    assert r.json() == [p, {"name": "rotto"} | nothing, {"name": "vuoto"} | nothing]
    assert "secret" not in r.text and "KEY" not in r.text

    variables_file(project, "v").unlink()
    [first, *_] = client.get("/api/home").json()
    assert first["deployments"][0]["problem"] and first["variables"] == 0


def test_home_survives_a_project_that_cannot_be_read(client, data, project, monkeypatch):
    (data / "projects/rotto").mkdir()
    real = overview.list_functions

    def broken(folder):
        if folder.name == "rotto":
            raise PermissionError(13, "Permission denied", str(folder))
        return real(folder)

    monkeypatch.setattr(overview, "list_functions", broken)
    r = client.get("/api/home")
    assert [(row["name"], "error" in row) for row in r.json()] == [("p", False), ("rotto", True)]
    assert str(data) not in r.text  # never a path of the disk


def test_home_with_a_deployment_that_cannot_be_read(client, data, deploy):
    deploy("f")
    create_version(data, "d", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    file = data / "deployments/d/versions/1.yaml"
    file.chmod(0)
    r = client.get("/api/home")
    assert r.status_code == 200 and str(data) not in r.text
    [row] = r.json()
    assert "1" in row["deployments"][0]["problem"] and row["functions"] == 1


@pytest.mark.parametrize("content", [None, b"\xff\xfe"])
def test_unreadable_active_version_stops_only_its_deployment(client, data, deploy, content):
    deploy("f")
    shutil.copytree(data / "projects/p", data / "projects/q")
    create_deployment(data, "q", "other", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    activate(data, "other", "1")
    file = data / "deployments/d/active"
    file.write_bytes(content) if content else file.chmod(0)
    for path in ("deployments", "overview", "functions/f"):
        assert client.get(f"/api/projects/q/{path}").status_code == 200, path
    assert client.get(f"{P}/deployments").status_code == 200  # the menu opens
    r = client.get("/api/home")
    p, q = r.json()
    assert "«d»" in p["deployments"][0]["problem"] and q["deployments"] == [{"name": "other", "version": "1", "problem": None, "paused": {}, "debug": {}}]
    page = client.get("/api/deployments/d")
    assert page.status_code == 500 and "«d»" in page.json()["error"]["message"]
    assert str(data) not in r.text + page.text


def test_overview_survives_files_broken_by_hand(client, data, deploy, project, tmp_path, write_chain):
    create_variables(project, "good")
    create_variables(project, "v")
    deploy("f")
    variables_file(project, "v").write_text("only-a-secret")
    write_chain("bytes").write_bytes(b"\xff")
    write_chain("shape", text="steps: [")
    (tmp_path / "outside.yaml").write_text("steps: [{function: f}]")
    (project / "chains/link.yaml").symlink_to(tmp_path / "outside.yaml")
    (project / "chains/lost.yaml").symlink_to(tmp_path / "gone.yaml")
    r = client.get(f"{P}/overview")
    found = r.json()
    assert r.status_code == 200 and "only-a-secret" not in r.text
    assert [c["name"] for c in found["chains"] if c["error"] and c["steps"] is None] == ["bytes", "link", "lost", "shape"]
    assert [(g["name"], g["count"], g["used"], bool(g["error"])) for g in found["variables"]] == [("good", 0, False, False), ("v", None, True, True)]
    assert found["deployments"][0]["problem"] and found["functions"][0]["deployments"][0]["problem"]
    assert list(client.get(f"{P}/parts").json()["chains"]) == ["shape"]

    create_version(data, "d", {"functions": {"f": "1"}, "chains": {}, "variables": None})  # the project of d is still known
    file = data / "deployments/d/versions/1.yaml"
    file.chmod(0o644)
    file.write_text("project: [")
    found = client.get(f"{P}/overview").json()
    assert "1" in found["deployments"][0]["problem"] and found["functions"][0]["deployments"] == []


def test_files_without_read_permission(client, data, deploy, project, write_chain):
    """Each one spoils its own row, and another version can still be activated: it is the way out."""
    create_variables(project, "v")
    create_variables(project, "w")
    chain = write_chain("c", "f")
    deploy("f")
    create_version(data, "d", {"functions": {"f": "1"}, "chains": {}, "variables": "w"})
    variables_file(project, "v").chmod(0)
    chain.chmod(0)
    r = client.get(f"{P}/overview")
    assert r.status_code == 200 and str(project) not in r.text
    assert [(g["name"], bool(g["error"])) for g in r.json()["variables"]] == [("v", True), ("w", False)]
    assert r.json()["chains"][0]["error"] and "v" in r.json()["deployments"][0]["problem"]
    assert client.get(f"{P}/parts").json()["chains"] == {}
    found = client.get("/api/deployments/d/versions/2/activation")
    assert found.status_code == 200 and found.json()["missing"] == [] and not found.json()["problems"]["variables"]


def test_variables_name_the_tests_that_use_them(client, make, project, write_chain):
    create_variables(project, "v")
    make("f")
    write_chain("c", "f")
    for path, content in {
        "functions/f/tests/uno.json": '{"variables": "v", "body": "segreto"}', "functions/f/tests/altro.json": '{"variables": "w"}',
        "functions/f/tests/vecchio.json": "{}", "functions/f/tests/rotto.json": "{", "functions/f/tests/lista.json": "[]",
        "functions/f/tests/fondo.json": "[" * 200_000, "chains/tests/c/due.json": '{"variables": "v"}',
        "chains/tests/eliminata/tre.json": '{"variables": "v"}',
    }.items():  # fmt: skip
        (project / path).parent.mkdir(parents=True, exist_ok=True)
        (project / path).write_text(content)
    (project / "functions/f/tests/chiuso.json").write_text('{"variables": "v"}')
    (project / "functions/f/tests/chiuso.json").chmod(0)
    r = client.get(f"{P}/variables/v")
    assert r.json()["tests"] == [{"id": "functions/f", "test": "uno"}, {"id": "chains/c", "test": "due"}]
    assert "segreto" not in r.text


def test_what_an_activation_changes(client, data, deploy, project, write_chain):
    for name, text in (("v", "A=secret-1\nB=secret-2"), ("w", "A=secret-3")):
        create_variables(project, name)
        variables_file(project, name).write_text(text)
    write_chain("c", "f")
    deploy("f")
    text = "steps: [{function: f}, {function: f}]"
    create_version(data, "d", {"functions": {"f": "1"}, "chains": {"c": text}, "variables": "w"})
    CallLog(data / "calls.db").add(  # from a deployment called d and deleted an hour ago
        "old", "f", "1", time.time() - 3600, Outcome(200, None, {}, b"", None, "", 5), project="p", deployment="d", deployment_version="2", test=True,
    )  # fmt: skip
    url = "/api/deployments/d/versions/2"
    r = client.get(f"{url}/activation")
    found = r.json()
    assert (found["missing"], found["trials"], found["problems"]) == (["B"], {}, {"variables": None, "names": {}})
    assert (found["chains"]["c"]["path"], found["chains"]["c"]["after"]) == ("c.yaml", text) and found["chains"]["c"]["hunks"]
    assert found["steps"] == {"before": {"c": ["f"]}, "after": {"c": ["f", "f"]}}
    assert "secret" not in r.text
    client.post(f"{url}/run/c")
    trials = client.get(f"{url}/activation").json()["trials"]
    assert {name: trial["status"] for name, trial in trials.items()} == {"f": 200, "chains/c": 200}

    def activate(version, active):
        return client.post("/api/deployments/d/activate", json={"version": version, "active": active})

    error(activate("2", None), 409)
    error(activate("2", "2"), 409)
    assert activate("2", "1").status_code == 204
    variables_file(project, "w").write_text("only-a-secret")
    assert "only-a-secret" not in error(activate("2", "2"), 422)["message"]
    detail = client.get("/api/deployments/d").json()
    assert detail["problems"]["variables"] and detail["calls"] == {}  # only trials so far
    error(client.get("/api/deployments/d/versions/9/activation"), 404)


def test_activation_without_something_to_compare(client, data, deploy, project):
    """A first activation, and one that replaces a version that cannot be read."""
    create_variables(project, "v")
    variables_file(project, "v").write_text("A=1")
    deploy("f")
    client.get("/d/f")
    assert client.get("/api/deployments/d").json()["calls"] == {"f": {"calls": 1, "errors": 0}}
    create_deployment(data, "p", "new", {"functions": {"f": "1"}, "chains": {}, "variables": "v"})
    compared = {"steps": {"before": {}, "after": {}}, "schedules": {"before": {}, "after": {}}, "paused": {},
                "public": {"before": [], "after": []}}  # fmt: skip
    nothing = {"problems": {"variables": None, "names": {}}, "missing": [], "required": {}, "trials": {}, "chains": {}} | compared
    assert client.get("/api/deployments/new/versions/1/activation").json() == nothing
    assert client.get("/api/deployments/new").json()["problems"] is None
    create_version(data, "d", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    file = data / "deployments/d/versions/1.yaml"
    file.chmod(0o644)
    file.write_text("project: [")
    assert client.get("/api/deployments/d/versions/2/activation").json() == nothing
    assert client.get("/api/deployments/d").json()["problems"] is None


def test_activation_says_which_variables_are_missing(client, data, deploy, project):
    create_variables(project, "v")
    variables_file(project, "v").write_text("A=secret-1\nB=secret-2")
    deploy("f", yaml="variables: { names: [A, B], strict: true }")
    deploy("g", yaml="variables: { names: [A, C] }")
    create_version(data, "d", {"functions": {"f": "1", "g": "1"}, "chains": {}, "variables": "v"})
    url = "/api/deployments/d/versions/3/activation"
    assert client.get(url).json()["required"] == {"g": {"names": ["C"], "strict": False}}
    variables_file(project, "v").write_text("A=secret-1\nB=")
    r = client.get(url)
    assert r.json()["required"] == {"f": {"names": ["B"], "strict": True}, "g": {"names": ["C"], "strict": False}}
    refused = client.post("/api/deployments/d/activate", json={"version": "3", "active": "2"})
    assert "«f»" in error(refused, 422)["message"] and "secret" not in r.text + refused.text
    variables_file(project, "v").write_text("=")  # nobody knows which ones there are: `problems` says why
    assert client.get(url).json()["required"] == {} and client.get(url).json()["problems"]["variables"]


# ---------- functions that start by themselves ----------

EVERY_DAY = "schedule: { timezone: Europe/Rome, times: [{ cron: '0 7 * * *', params: { key: secret-1 } }, { cron: '30 6 1 * *' }] }"


def test_next_runs_of_a_schedule(client):
    def ask(**body):
        return client.post("/api/schedule/next", json=body)

    first, second, third = ask(cron="0 7 * * *", timezone="Europe/Rome").json()["next"]
    assert time.time() < first < second < third < time.time() + 4 * 86400
    assert "cinque campi" in error(ask(cron="0 7 * *", timezone="Europe/Rome"), 422)["message"]
    assert "Roma" in error(ask(cron="0 7 * * *", timezone="Europe/Roma"), 422)["message"]
    error(ask(cron="0 7 * * *"), 400)


def test_pause_from_the_console(client, deploy, make):
    make("web")
    deploy("report", yaml=EVERY_DAY)

    def seen():
        """What each page says of the pauses."""
        home, overview = client.get("/api/home").json()[0], client.get(f"{P}/overview").json()
        use = overview["functions"][0]["deployments"][0]
        assert client.get(f"{P}/functions/report").json()["deployments"] == [use]
        dates = [d["paused"].get("report") for d in (
            client.get(f"{P}/deployments").json()[0], client.get("/api/deployments/d").json(), home["deployments"][0], overview["deployments"][0],
        )]  # fmt: skip
        assert set(dates) == {use["paused"]}
        return use["paused"]

    assert [f["scheduled"] for f in client.get(f"{P}/functions").json()] == [True, False] and seen() is None
    schedule = client.get("/api/deployments/d").json()["schedules"]["report"]
    assert schedule["timezone"] == "Europe/Rome" and [t["cron"] for t in schedule["times"]] == ["0 7 * * *", "30 6 1 * *"]
    assert all(t["next"] > time.time() for t in schedule["times"])
    assert client.put("/api/deployments/d/paused/report").status_code == 204 and seen()
    assert client.delete("/api/deployments/d/paused/report").status_code == 204 and seen() is None
    deploy("web")
    assert "orario" in error(client.put("/api/deployments/d/paused/web"), 404)["message"]
    error(client.put("/api/deployments/missing/paused/report"), 404)


def test_activation_says_what_starts(client, data, deploy, project, make):
    deploy("f")
    make("g", yaml=EVERY_DAY)
    publish(project, "g")
    create_version(data, "d", {"functions": {"f": "1", "g": "1"}, "chains": {}, "variables": None})
    found = client.get("/api/deployments/d/versions/2/activation").json()
    assert found["schedules"]["before"] == {} and list(found["schedules"]["after"]) == ["g"] and found["paused"] == {}
    activate(data, "d", "2")
    client.put("/api/deployments/d/paused/g")
    back = client.get("/api/deployments/d/versions/1/activation").json()
    assert list(back["schedules"]["before"]) == ["g"] and back["schedules"]["after"] == {} and back["paused"] == {}
    assert list(client.get("/api/deployments/d/versions/2/activation").json()["paused"]) == ["g"]


def test_parameters_stay_out_of_the_summaries(client, deploy):
    deploy("f", yaml=EVERY_DAY)
    for url in ("/api/home", f"{P}/overview", f"{P}/deployments", f"{P}/functions", "/api/deployments/d", "/api/deployments/d/versions/1/activation"):
        r = client.get(url)
        assert r.status_code == 200 and "secret" not in r.text, url


@pytest.mark.parametrize("yaml", ["timeout: !!bool maybe", "timeout: !!timestamp x", "<<: {schedule: {timezone: UTC, times: []}}"])
def test_one_broken_draft_does_not_stop_the_lists(client, make, yaml):
    make("good")
    make("bad", yaml=yaml)
    for url in (f"{P}/functions", f"{P}/overview", f"{P}/parts"):
        r = client.get(url)
        assert r.status_code == 200 and "good" in r.text and "bad" in r.text, url
    assert client.get("/api/home").json()[0]["functions"] == 2
    assert "function.yaml non è YAML valido" in client.get(f"{P}/functions/bad").json()["settings"]["error"]


# ---------- access tokens ----------

NEEDS = {  # the table of the design, written out by hand and not taken from the code. ANY is every method
    "read": [
        "GET /projects/{project}/parts",
        "GET /projects/{project}/overview",
        "GET /projects/{project}/variables",
        "GET /projects/{project}/groups",
        "GET /projects/{project}/deployments",
        "GET /projects/{project}/functions",
        "GET /projects/{project}/chains",
        "GET /projects/{project}/functions/{name}",
        "GET /projects/{project}/functions/{name}/files/{path:path}",
        "GET /projects/{project}/functions/{name}/content",
        "GET /projects/{project}/functions/{name}/diff/{before}/{after}",
        "GET /projects/{project}/functions/{name}/calls",
        "GET /projects/{project}/functions/{name}/package",
        "GET /projects/{project}/chains/{name}",
        "GET /projects/{project}/chains/{name}/files/{path:path}",
        "GET /projects/{project}/chains/{name}/calls",
        "GET /deployments/{name}",
        "GET /deployments/{name}/versions/{version}/activation",
        "GET /deployments/{name}/calls",
        "GET /calls/{id}",
    ],
    "deploy": [
        "POST /projects/{project}/functions/{name}/publish",
        "POST /projects/{project}/deployments",
        "POST /deployments/{name}/versions",
        "ANY /deployments/{name}/versions/{version}/run/{target}{path:path}",
        "POST /deployments/{name}/activate",
        "PUT /deployments/{name}/paused/{function}",
        "DELETE /deployments/{name}/paused/{function}",
    ],
    "secrets": [
        "POST /projects/{project}/variables",
        "GET /projects/{project}/variables/{name}",
        "PUT /projects/{project}/variables/{name}",
        "DELETE /projects/{project}/variables/{name}",
        "POST /projects/{project}/variables/{name}/changes",
        "POST /projects/{project}/groups",
        "GET /projects/{project}/groups/{name}",
        "PUT /projects/{project}/groups/{name}",
        "DELETE /projects/{project}/groups/{name}",
        "POST /projects/{project}/groups/{name}/changes",
    ],
    "write": [
        "DELETE /projects/{project}",
        "POST /projects/{project}/functions",
        "DELETE /projects/{project}/functions/{name}",
        "POST /projects/{project}/functions/{name}/duplicate",
        "PUT /projects/{project}/functions/{name}/settings",
        "POST /projects/{project}/functions/{name}/load",
        "POST /projects/{project}/functions/{name}/stash",
        "DELETE /projects/{project}/functions/{name}/stash/{id}",
        "ANY /projects/{project}/functions/{name}/run{path:path}",
        "PUT /projects/{project}/functions/{name}/files/{path:path}",
        "DELETE /projects/{project}/functions/{name}/files/{path:path}",
        "PUT /projects/{project}/functions/{name}/content",
        "POST /projects/{project}/functions/{name}/files-move",
        "POST /projects/{project}/functions/{name}/files-delete",
        "PUT /projects/{project}/functions/{name}/tests/{test}",
        "DELETE /projects/{project}/functions/{name}/tests/{test}",
        "POST /projects/{project}/chains",
        "DELETE /projects/{project}/chains/{name}",
        "POST /projects/{project}/chains/{name}/duplicate",
        "ANY /projects/{project}/chains/{name}/run{path:path}",
        "PUT /projects/{project}/chains/{name}/files/{path:path}",
        "PUT /projects/{project}/chains/{name}/tests/{test}",
        "DELETE /projects/{project}/chains/{name}/tests/{test}",
        "POST /projects/{project}/packages",
        "POST /projects/{project}/packages/inspect",
        "DELETE /deployments/{name}",
        "DELETE /deployments/{name}/versions/{version}",
    ],
    "read *": ["GET /monitor", "GET /monitor/disk"],
    "write *": ["POST /projects"],
    "monitor *": ["GET /metrics"],
    "token": ["GET /status", "GET /projects", "GET /home", "GET /dashboard", "GET /templates", "GET /packages/template", "POST /syntax", "POST /schedule/next"],
    "anyone": ["GET /languages"],
    "management": [
        "GET /tokens", "POST /tokens", "DELETE /tokens/{id}", "POST /templates", "DELETE /templates/{name}", "GET /settings", "PUT /settings",
        "PUT /settings/schedules", "DELETE /settings/schedules", "GET /libraries/unused", "DELETE /libraries/unused", "GET /actions",
        "PUT /deployments/{name}/debug/{function}", "DELETE /deployments/{name}/debug/{function}",
        "DELETE /deployments/{name}/debug/{function}/recordings", "GET /calls/{id}/recording",
    ],  # fmt: skip
}
INCLUDED_IN = {"read": {"read", "deploy", "secrets", "write"}, "deploy": {"deploy"}, "secrets": {"secrets"}, "write": {"write"}}
INCLUDED_IN["monitor"] = {"monitor", *INCLUDED_IN["read"]}


@pytest.fixture
def using(app, data):
    """A client that arrives from outside with a new token: a management one without permissions."""

    def _using(permissions=None):
        secret = Tokens(data).create("t", "client" if permissions else "management", permissions or {}, None)[1]
        return TestClient(app, base_url=OUTSIDE, headers={TOKEN_HEADER: secret})

    return _using


def log_call(data, id, project, deployment=None):
    outcome = Outcome(500, None, {}, b"", "private", "private", 1)
    CallLog(data / "calls.db").add(id, "f", "1", time.time(), outcome, project=project, deployment=deployment)


def declared(app):
    """Each operation, written as in the table, and its endpoint."""
    return [
        (f"{method} {route.path.removeprefix('/api')}", route.endpoint)
        for route in app.routes if route.path.startswith("/api") and route.path != UNKNOWN
        for method in (route.methods or {"ANY"}) - {"HEAD"}
    ]  # fmt: skip


def test_the_table_has_every_operation(app):
    written = [operation for operations in NEEDS.values() for operation in operations]
    assert len(written) == 93 and sorted(operation for operation, _ in declared(app)) == sorted(written)


def test_an_operation_cannot_exist_without_a_permission(data, environments, monkeypatch):
    monkeypatch.setattr(console, "NEEDS", console.NEEDS - {"publish"})
    with pytest.raises(ValueError, match="publish"):
        create_app(data, environments)


@pytest.fixture
def ask(data, deploy, project, write_chain):
    """Asks for an operation of the table, without a body, on the project p: it has one thing of each kind."""
    create_variables(project, "v")
    write_chain("c", "f")
    deploy("f")
    log_call(data, "of-p", "p")

    def _ask(client, operation):
        if not (data / "deployments/d").exists():
            deploy()
        method, path = operation.split(" ")
        names = {"deployments": "d", "chains": "c", "variables": "v"}
        values = {
            "project": "p", "name": next((names[part] for part in path.split("/") if part in names), "f"), "version": "1",
            "function": "f", "target": "f", "path": "" if "/run" in path else "x", "test": "t", "id": "of-p" if "/calls/" in path else "x",
            "before": "1", "after": "draft",
        }  # fmt: skip
        url = "/api" + re.sub(r"\{(\w+)(:path)?\}", lambda place: values[place[1]], path)
        return client.request("POST" if method == "ANY" else method, url)

    return _ask


def test_who_can_use_each_operation(app, data, ask, using):
    (data / "projects/q").mkdir()
    clients = {(scope, x): using({scope: [x]}) for scope in ("p", "q", "*") for x in (PERMISSIONS if scope == "*" else ON_PROJECTS)}
    management, invented = using(), TestClient(app, base_url=BASE, headers={TOKEN_HEADER: "lf_invented"})
    for group, operations in NEEDS.items():
        permission, _, everywhere = group.partition(" ")
        for operation in operations:
            if permission in PERMISSIONS:
                for (scope, granted), client in clients.items():
                    r = ask(client, operation)
                    if granted in INCLUDED_IN[permission] and scope in ({"*"} if everywhere else {"*", "p"}):
                        assert r.status_code not in (401, 403), (operation, scope, granted, r.text)
                    else:
                        assert f"permesso {permission} " in error(r, 403)["message"], (operation, scope, granted)
            elif permission == "management":
                for client in clients.values():
                    assert "token di gestione" in error(ask(client, operation), 403)["message"], operation
            else:
                assert ask(clients["q", "call"], operation).status_code not in (401, 403), operation
            assert ask(management, operation).status_code not in (401, 403), operation
            assert ask(invented, operation).status_code == (200 if permission == "anyone" else 401), operation


def test_a_token_works_from_anywhere(app, deploy, using):
    deploy("f")
    urls = ("/api/projects", "/api/deployments/d/versions/1/run/f")
    for url in urls:
        assert using({"p": ["deploy"]}).get(url).status_code == 200, url
        assert using({"p": ["deploy"]}).get(url, headers={"origin": "http://altro.it", "sec-fetch-site": "cross-site"}).status_code == 200, url
        error(TestClient(app, base_url=OUTSIDE).get(url), 401)
        error(TestClient(app, base_url=BASE, headers={TOKEN_HEADER: "lf_invented"}).get(url), 401)


def test_a_wrong_token_is_refused(make, using):
    make("f")
    reader = using({"p": ["read"]})
    for wrong in ("", "lf_invented"):
        error(reader.get("/api/projects", headers={TOKEN_HEADER: wrong}), 401)
    error(reader.delete(f"{P}/functions/f"), 403)
    assert reader.get("/api/projects").json() == ["p"]


def test_lists_show_only_the_projects_of_the_token(data, project, using):
    (data / "projects/q").mkdir()

    def seen(permissions):
        client = using(permissions)
        return client.get("/api/projects").json(), [row["name"] for row in client.get("/api/home").json()]

    assert seen({"p": ["read"]}) == (["p"], ["p"])
    assert seen({"p": ["call"]}) == ([], [])
    assert seen({"*": ["read"]}) == seen(None) == (["p", "q"], ["p", "q"])


@pytest.fixture
def reserved(data, deploy, project):
    """Another project, called reserved, with the deployment other and a call."""
    deploy("f")
    shutil.copytree(project, data / "projects/reserved")
    create_deployment(data, "reserved", "other", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    log_call(data, "of-reserved", "reserved", "other")


def test_what_a_refusal_says(data, reserved, using):
    reader = using({"p": ["read"]})
    for name in ("reserved", "missing"):
        assert error(reader.get(f"/api/projects/{name}/functions"), 403)["message"] == f"serve il permesso read sul progetto «{name}»"
    r = reader.get("/api/deployments/other")
    assert error(r, 403)["message"] == "serve il permesso read su questo deployment o sul suo progetto"
    call = reader.get("/api/calls/of-reserved")
    assert error(call, 403)["message"] == "serve il permesso read sul progetto di questa chiamata"
    assert "reserved" not in r.text + call.text and "private" not in call.text
    for url in ("/api/deployments/missing", "/api/calls/missing"):
        error(reader.get(url), 404)
    log_call(data, "old", None)
    assert error(reader.get("/api/calls/old"), 403)["message"] == "serve il permesso read su tutti i progetti"
    assert using({"*": ["read"]}).get("/api/calls/old").json()["log"] == "private"
    assert reader.get("/api/deployments/d").json()["project"] == "p"


def test_a_deployment_that_belongs_to_nobody(data, client, reserved, using):
    """No version can be read: a token for some projects gets an error, without the content. The others can still delete it."""
    file = data / "deployments/other/versions/1.yaml"
    file.chmod(0o644)
    file.write_text("project: [reserved")
    limited = using({"p": list(ON_PROJECTS), "reserved": list(ON_PROJECTS)})
    for method, url in (("GET", ""), ("DELETE", ""), ("GET", "/versions/1/run/f"), ("POST", "/activate")):
        r = limited.request(method, f"/api/deployments/other{url}")
        error(r, 500)
        assert "reserved" not in r.text
    for whole in (client, using({"*": ["read"]})):
        assert "1" in error(whole.get("/api/deployments/other"), 500)["message"]
    assert using({"*": ["write"]}).delete("/api/deployments/other").status_code == 204


def test_calls_of_a_deleted_deployment_stay_private(client, data, reserved):
    parts = {"functions": {"f": "1"}, "chains": {}, "variables": None}
    create_deployment(data, "p", "live", parts)
    log_call(data, "of-live", "p", "live")
    assert [c["id"] for c in client.get("/api/deployments/live/calls").json()] == ["of-live"]
    delete_deployment(data, "live")
    create_deployment(data, "reserved", "live", parts)
    assert client.get("/api/deployments/live/calls").json() == []


def test_a_release_token_cannot_write_chains(client, data, deploy, using, write_chain):
    old = write_chain("c", "f").read_text()
    deploy("f")
    saved, other = write_chain("c", "f", "f").read_text(), "steps: [{function: f}, {function: f}, {function: f}]"

    def create(caller, chains, url="/api/deployments/d/versions", **more):
        return caller.post(url, json={"functions": {"f": "1"}, "chains": chains, "variables": None} | more)

    release = using({"p": ["deploy"]})
    for number, chains in enumerate(({"c": saved}, {"c": old}, {}), 1):
        assert create(release, chains).status_code == 201, chains
    for chains in ({"c": other}, {"x": saved}, {"x": old}, {"c": saved, "x": saved}, {"../chains/c": saved}):
        assert error(create(release, chains), 403)["message"] == "serve il permesso write sul progetto «p»", chains
    # a new deployment has no versions to take a text from
    assert create(release, {"c": saved}, f"{P}/deployments", name="new").status_code == 201
    error(create(release, {"c": old}, f"{P}/deployments", name="newer"), 403)
    for caller in (using({"p": ["deploy", "write"]}), using({"p/d": ["deploy"], "p": ["write"]}), client):
        assert create(caller, {"c": other, "x": saved}).status_code == 201


def test_releasing_with_a_token(client, data, make, project, using, write_chain):
    """The example of the design, with a chain and some variables."""
    make("orders", "def handler(event, context): return 'old'")
    publish(project, "orders")
    create_variables(project, "prod")
    text = write_chain("c", "orders").read_text()
    create_deployment(data, "p", "live", {"functions": {"orders": "1"}, "chains": {"c": text}, "variables": "prod"})
    activate(data, "live", "1")
    write_chain("c", "orders", "orders")  # the version in service keeps its own
    make("orders", "def handler(event, context): return 'new'")

    ci = using({"p/live": ["deploy"]})
    assert ci.post(f"{P}/functions/orders/publish").json() == {"version": "2", "created": True}
    found = ci.get("/api/deployments/live").json()
    active = next(v for v in found["versions"] if v["version"] == found["active"])
    parts = {key: active[key] for key in ("functions", "chains", "variables")}
    parts["functions"]["orders"] = "2"
    r = ci.post("/api/deployments/live/versions", json=parts)
    assert (r.status_code, r.json()) == (201, {"version": "2"})
    assert ci.get("/api/deployments/live/versions/2/run/orders").text == "new" and client.get("/live/orders").text == "old"
    error(ci.post("/api/deployments/live/activate", json={"version": "2", "active": None}), 409)
    assert ci.post("/api/deployments/live/activate", json={"version": "2", "active": "1"}).status_code == 204
    assert client.get("/live/orders").text == "new"


def test_a_token_for_one_deployment(data, make, project, using):
    make("f", yaml=EVERY_DAY)
    publish(project, "f")
    for name, variables in (("live", "prod"), ("trial", "test")):
        create_variables(project, variables)
        create_deployment(data, "p", name, {"functions": {"f": "1"}, "chains": {}, "variables": variables})
        activate(data, name, "1")
    limited, whole = using({"p/trial": ["deploy"]}), using({"p": ["deploy"]})

    def create(caller, name, variables):
        return caller.post(f"/api/deployments/{name}/versions", json={"functions": {"f": "1"}, "chains": {}, "variables": variables})

    assert limited.post(f"{P}/functions/f/publish").status_code == 200
    for variables in ("test", None):
        assert create(limited, "trial", variables).status_code == 201
    assert error(create(limited, "trial", "prod"), 403)["message"] == "serve il permesso deploy sul progetto «p»"
    error(create(limited, "trial", "missing"), 403)
    assert create(whole, "trial", "prod").status_code == 201
    for name, code in (("trial", 204), ("live", 403)):
        url = f"/api/deployments/{name}"
        assert limited.post(f"{url}/activate", json={"version": "1", "active": "1"}).status_code == code
        assert limited.put(f"{url}/paused/f").status_code == limited.delete(f"{url}/paused/f").status_code == code
        assert limited.get(url).status_code == 200
    for r in (
        create(limited, "live", "prod"), limited.get("/api/deployments/live/versions/1/run/f"),
        limited.post(f"{P}/deployments", json={"name": "new", "functions": {"f": "1"}, "chains": {}, "variables": None}),
        limited.delete("/api/deployments/trial"),
    ):  # fmt: skip
        error(r, 403)


def test_a_trial_does_not_pass_the_token(anonymous, deploy, using):
    deploy("f", "def handler(event, context): return event.headers")
    caller = using({"p": ["call", "deploy", "write"]})
    headers = {"authorization": "Bearer mine"}
    secret = {TOKEN_HEADER: caller.headers[TOKEN_HEADER]}
    for r in (
        caller.get(f"{P}/functions/f/run", headers=headers), caller.get("/api/deployments/d/versions/1/run/f", headers=headers),
        anonymous.get("/d/f", headers=headers | secret),
    ):  # fmt: skip
        assert r.json()["authorization"] == "Bearer mine" and TOKEN_HEADER not in r.json() and secret[TOKEN_HEADER] not in r.text


def test_a_damaged_token_file_is_not_shown(data, make, using):
    make("f")
    caller = using()
    (data / "tokens.json").write_text("{private")
    for url in ("/api/projects", "/api/status", f"{P}/functions/f/run"):
        r = caller.get(url)
        assert "token" in error(r, 500)["message"] and "private" not in r.text
    assert (data / "tokens.json").read_text() == "{private"


NEW_TOKEN = {"name": "ci", "type": "client", "permissions": {"p": ["read"]}, "expires": None}


def outside(app, secret):
    return TestClient(app, base_url=OUTSIDE, headers={TOKEN_HEADER: secret})


def other_tokens(client):
    """What the page of the tokens lists, without the one of the console itself."""
    return [token for token in client.get("/api/tokens").json() if token["name"] != "console"]


def test_tokens_from_the_console(app, client):
    r = client.post("/api/tokens", json=NEW_TOKEN)
    assert r.status_code == 201, r.text
    created = r.json()
    secret = created.pop("token")
    assert created.keys() == {"id", "name", "type", "permissions", "created", "expires", "expired"}
    assert {key: created[key] for key in NEW_TOKEN} == NEW_TOKEN and created["expired"] is False
    listed = client.get("/api/tokens")
    assert other_tokens(client) == [created]
    assert secret not in listed.text and hashlib.sha256(secret.encode()).hexdigest() not in listed.text
    assert outside(app, secret).get("/api/projects").json() == ["p"]
    assert client.delete(f"/api/tokens/{created['id']}").status_code == 204
    error(outside(app, secret).get("/api/projects"), 401)
    assert other_tokens(client) == []
    error(client.delete(f"/api/tokens/{created['id']}"), 404)


def test_only_management_handles_tokens(using):
    every, management = using({"*": list(PERMISSIONS)}), using()
    own = next(token["id"] for token in management.get("/api/tokens").json() if token["type"] == "management")
    for method, url in (("GET", "/api/tokens"), ("POST", "/api/tokens"), ("DELETE", f"/api/tokens/{own}")):
        error(every.request(method, url, json=NEW_TOKEN), 403)
    assert management.post("/api/tokens", json=NEW_TOKEN).status_code == 201
    assert management.delete(f"/api/tokens/{own}").status_code == 204
    error(management.get("/api/tokens"), 401)


def test_only_management_changes_the_templates(data, make, using):
    make("f")
    body = {"name": "mio", "description": "x", "project": "p", "function": "f"}
    every, management = using({"*": list(PERMISSIONS)}), using()
    error(every.post("/api/templates", json=body), 403)
    assert management.post("/api/templates", json=body).status_code == 201
    assert every.get("/api/templates").json()[-1]["name"] == "mio"
    error(every.delete("/api/templates/mio"), 403)
    assert every.post("/api/projects/p/functions", json={"name": "g", "template": "mio"}).status_code == 201
    assert management.delete("/api/templates/mio").status_code == 204


def test_a_token_revoked_while_its_request_arrives(data, using):
    management = using()
    own = Tokens(data).list()[0].id

    def slow():
        Tokens(data).revoke(own)
        yield json.dumps(NEW_TOKEN).encode()

    error(management.post("/api/tokens", content=slow()), 401)
    assert Tokens(data).list() == []
    assert [(row["token"], row["action"], row["status"]) for row in rows(data)] == [(own, "token.create", 401)]  # it is known whose it was


def test_a_token_survives_a_restart(client, data, environments):
    secret = client.post("/api/tokens", json=NEW_TOKEN).json()["token"]
    assert outside(create_app(data, environments), secret).get("/api/projects").json() == ["p"]


def test_a_token_of_something_deleted(client, data, deploy):
    deploy("f")
    (data / "projects/q").mkdir()
    create_deployment(data, "p", "live", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    created = [client.post("/api/tokens", json=NEW_TOKEN | {"permissions": p}).json() for p in ({"q": ["read"]}, {"p/live": ["call"]})]
    delete_project(data, "q")
    delete_deployment(data, "live")
    assert {token["id"] for token in other_tokens(client)} == {token["id"] for token in created}
    (data / "projects/q").mkdir()
    shutil.copytree(data / "projects/p", data / "projects/q", dirs_exist_ok=True)
    create_deployment(data, "q", "live", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    assert not Tokens(data).check(created[1]["token"]).allows("call", "q", "live")
    for token in created:
        assert client.delete(f"/api/tokens/{token['id']}").status_code == 204


@pytest.mark.parametrize(
    "change, code",
    [
        *(({field: ...}, 400) for field in NEW_TOKEN),
        ({"permissions": ["read"]}, 400),
        ({"expires": 1}, 400),
        ({"permissions": {"missing": ["read"]}}, 422),
        ({"permissions": {"p/missing": ["call"]}}, 422),
    ],
)
def test_wrong_requests(client, change, code):
    body = {key: value for key, value in (NEW_TOKEN | change).items() if value is not ...}
    error(client.post("/api/tokens", json=body), code)
    assert other_tokens(client) == []


@pytest.mark.parametrize(
    "operation, body",
    [("versions", {"functions": {"f": "1"}, "chains": {}, "variables": None}), ("activate", {"version": "1", "active": None})],
)
def test_a_deployment_that_changes_hands_while_the_body_arrives(data, reserved, using, operation, body):
    parts = {"functions": {"f": "1"}, "chains": {}, "variables": None}
    create_deployment(data, "p", "live", parts)
    limited = using({"p/live": ["deploy"]})

    def slow():  # read after the permission has been checked, when the client wants
        delete_deployment(data, "live")
        create_deployment(data, "reserved", "live", parts)
        yield json.dumps(body).encode()

    r = limited.post(f"/api/deployments/live/{operation}", content=slow())
    assert error(r, 403)["message"] == "serve il permesso deploy su questo deployment o sul suo progetto"
    assert [v["version"] for v in describe(data, "live")["versions"]] == ["1"] and active_version(data, "live") is None


def test_activation_says_what_opens_and_closes(client, data, make, deploy, project, write_chain):
    make("open", yaml="public: true")
    publish(project, "open")
    public = "steps: [{function: open}]\npublic: true"
    write_chain("c", text=public)
    create_deployment(data, "p", "d", {"functions": {"open": "1"}, "chains": {"c": public}, "variables": None})
    before_activating = "/api/deployments/d/versions/{}/activation"
    assert client.get("/api/deployments/d").json()["public"] == []  # nothing is active
    assert client.get(before_activating.format("1")).json()["public"] == {"before": [], "after": ["c", "open"]}
    activate(data, "d", "1")
    write_chain("c", "open")
    deploy("open")
    activate(data, "d", "1")
    assert client.get("/api/deployments/d").json()["public"] == ["c", "open"]
    assert client.get(before_activating.format("2")).json()["public"] == {"before": ["c", "open"], "after": []}
    write_chain("c", text=public)
    assert client.get(f"{P}/chains/c").json()["public"] is True
    assert client.get(f"{P}/overview").json()["chains"][0]["public"] is True
    write_chain("c", text="steps: [{function: open}]\npublic: yes")
    assert client.get(f"{P}/chains/c").json()["public"] is False
    assert client.get(f"{P}/overview").json()["chains"][0]["public"] is False


# ---------- options of the server and maintenance ----------

VALUES = {"name": "Produzione", "language": "en", "functions_url": "https://functions.example.com", "concurrent": 2, "waiting": 5, "log_days": 90}


def test_options_of_the_server(client, app, data):
    first = client.get("/api/settings").json()
    assert first["values"] == {"name": "", "language": "it", "functions_url": "", "concurrent": 4, "waiting": 20, "log_days": 30}
    assert (first["error"], first["initial_url"], first["older"], first["stopped"]) == (None, None, {}, None)
    assert first["schedules"] == {"functions": 0, "deployments": 0}

    assert client.put("/api/settings", json=VALUES | {"name": "  Produzione ", "functions_url": "https://functions.example.com/"}).status_code == 204
    assert client.get("/api/settings").json()["values"] == VALUES
    status = client.get("/api/status").json()
    assert (status["name"], status["functions_url"]) == ("Produzione", "https://functions.example.com")
    engine = app.routes[-1].endpoint
    engine.refresh()
    assert (engine.places.concurrent, engine.places.waiting, app.state.console.history.days) == (2, 5, 90)


@pytest.mark.parametrize("wrong, code", [
    ({"name": "x" * 41}, 422), ({"language": "xx"}, 422), ({"functions_url": "ftp://a"}, 422), ({"concurrent": 0}, 422), ({"waiting": 1001}, 422),
    ({"log_days": 7}, 422), ({"concurrent": "2"}, 400), ({"concurrent": True}, 422), ({"name": None}, 400),
])  # fmt: skip
def test_wrong_options_change_nothing(client, app, data, wrong, code):
    log_call(data, "old", "p")
    before = client.get("/api/settings").json()
    error(client.put("/api/settings", json=VALUES | wrong), code)
    assert client.get("/api/settings").json() == before and not (data / "settings.json").exists()


def test_the_address_given_at_the_start_is_used_until_there_is_another(data, environments):
    c = Caller(create_app(data, environments, functions_url="https://a.example.com"), data, base_url=BASE)
    c.log_in()
    found = c.get("/api/settings").json()
    assert (found["values"]["functions_url"], found["initial_url"], c.get("/api/status").json()["functions_url"]) == ("", *["https://a.example.com"] * 2)
    c.put("/api/settings", json=VALUES)
    assert c.get("/api/status").json()["functions_url"] == VALUES["functions_url"]
    c.put("/api/settings", json=VALUES | {"functions_url": ""})
    assert c.get("/api/status").json()["functions_url"] == "https://a.example.com"


def test_shorten_the_log(client, data):
    client.put("/api/settings", json=VALUES | {"log_days": 365})
    log = CallLog(data / "calls.db", 365)
    for days in (0, 40, 100, 200):
        log.add(f"{days}", "f", "1", time.time() - days * 86400, Outcome(200, None, {}, b"", None, "", 1), project="p")
    assert client.get("/api/settings").json()["older"] == {"30": 3, "90": 2}
    client.put("/api/settings", json=VALUES | {"log_days": 90})
    assert [row["id"] for row in log.recent()] == ["0", "40"]
    assert client.get("/api/settings").json()["older"] == {"30": 1}


def test_a_log_that_cannot_be_shortened(client, app, monkeypatch):
    client.put("/api/settings", json=VALUES | {"log_days": 365})

    def locked(days):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(app.state.console.history, "keep", locked)
    assert "database is locked" in error(client.put("/api/settings", json=VALUES | {"name": "x"}), 500)["message"]
    assert client.get("/api/settings").json()["values"] == VALUES | {"log_days": 365}


def test_a_shortened_log_goes_on_as_the_saved_options_say(client, app, monkeypatch):
    """If the disk refuses them after the calls have gone, the next ones must last as long as the page shows."""
    client.put("/api/settings", json=VALUES | {"log_days": 365})

    def full(*_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("litefunc.options._replace", full)
    error(client.put("/api/settings", json=VALUES | {"log_days": 30}), 500)
    assert client.get("/api/settings").json()["values"]["log_days"] == app.state.console.history.days == 365


def test_schedules_stopped_while_the_log_is_shortened_stay_so(client, app, monkeypatch):
    client.put("/api/settings", json=VALUES | {"log_days": 365})
    engine = app.state.console
    monkeypatch.setattr(engine.history, "keep", lambda days: engine.set_options(replace(engine.options, schedules_stopped="2026-12-27T10:00:00Z")))
    assert client.put("/api/settings", json=VALUES | {"log_days": 30}).status_code == 204
    found = client.get("/api/settings").json()
    assert (found["stopped"], found["values"]["log_days"]) == ("2026-12-27T10:00:00Z", 30)


def test_stop_every_schedule(client, data, deploy):
    schedule = "schedule: {timezone: Europe/Rome, times: [{cron: '0 7 * * *'}]}"
    deploy("report", yaml=schedule)
    deploy("other", yaml=schedule)
    deploy("f")
    assert client.get("/api/settings").json()["schedules"] == {"functions": 2, "deployments": 1}
    assert client.put("/api/settings/schedules").status_code == 204
    assert client.get("/api/settings").json()["stopped"].endswith("Z")
    engine, since = client.app.routes[-1].endpoint, "2026-12-27T10:00:00Z"
    engine.set_options(replace(engine.options, schedules_stopped=since))
    assert client.get("/api/status").json()["schedules_stopped"] == since
    assert client.put("/api/settings/schedules").status_code == 204
    client.put("/api/settings", json=VALUES)
    assert client.get("/api/settings").json()["stopped"] == since  # neither of the two starts them again
    assert client.delete("/api/settings/schedules").status_code == 204
    found = client.get("/api/settings").json()
    assert found["stopped"] is None and found["values"] == VALUES


def test_damaged_options_can_be_repaired(data, environments):
    data.mkdir()
    (data / "settings.json").write_text("{")
    c = Caller(create_app(data, environments), data, base_url=BASE)
    c.log_in()
    status, found = c.get("/api/status").json(), c.get("/api/settings").json()
    assert status["settings_error"] == found["error"] and "JSON" in found["error"]
    assert status["schedules_stopped"] == found["stopped"] == "" and found["values"]["log_days"] == 365
    # only who saves writes the file again: it may hold what the user wants to put right by hand
    assert "salva" in error(c.delete("/api/settings/schedules"), 409)["message"]
    c.put("/api/settings/schedules")
    assert (data / "settings.json").read_text() == "{"
    c.put("/api/settings", json=VALUES)
    found = c.get("/api/settings").json()
    assert (found["error"], found["stopped"], found["values"]) == (None, "", VALUES)
    assert c.delete("/api/settings/schedules").status_code == 204


def test_the_name_does_not_go_out_without_a_token(app, client):
    client.put("/api/settings", json=VALUES)
    assert client.get("/api/status").json()["name"] == "Produzione"
    assert "Produzione" not in TestClient(app, base_url=BASE).get("/api/status").text


def test_unused_libraries(client, data, tmp_path, monkeypatch):
    """What is removed is in test_libraries: here on folders of this test, never on the shared ones."""
    asked = []

    async def fake_clean(*folders):
        asked.append(folders)

    monkeypatch.setattr(console, "clean", fake_clean)
    monkeypatch.setattr(console, "unused", lambda *folders: asked.append(folders) or 12)
    assert client.get("/api/libraries/unused").json() == {"bytes": 12}
    assert client.delete("/api/libraries/unused").status_code == 204
    assert asked == [(data, client.app.routes[-1].endpoint.executor.environments)] * 2


def test_unused_libraries_of_a_project_that_cannot_be_reached(client, data, tmp_path):
    (data / "projects/q").symlink_to(tmp_path / "not mounted")
    answer = client.get("/api/libraries/unused")
    assert answer.status_code == 500 and "disco" in answer.json()["error"]["message"]


def test_the_console_goes_on_collecting_after_an_error(data, environments, monkeypatch, capsys):
    """Nobody looks at that task: if it ended, the files of the engine would pile up until someone opens the log."""
    turns = []

    def collect(log):
        turns.append(1)
        raise ZeroDivisionError

    monkeypatch.setattr(CallLog, "collect", collect)
    monkeypatch.setattr(console, "EVERY", 0.01)
    with TestClient(console.create_console(data, environments)):
        until = time.monotonic() + 5
        while len(turns) < 3 and time.monotonic() < until:
            time.sleep(0.01)
    assert len(turns) >= 3 and "ZeroDivisionError" in capsys.readouterr().err


def test_the_console_knows_the_limits():
    """The window skips and refuses by itself, before sending: it must agree with the service."""
    script = (console.STATIC / "files.js").read_text()
    assert int(re.search(r"const MAX_FILE_MB = (\d+);", script)[1]) == drafts.MAX_FILE_MB
    assert set(json.loads(re.search(r"const IGNORED = (\[.*?\]);", script)[1])) == packages.IGNORED


# ---------- the log of the actions ----------


def rows(data):
    """All that is in the log, the first row first."""
    return actions.read(data, minor=True)["actions"][::-1]


def test_what_changes_something_is_an_action(app):
    """Whoever adds an operation chooses: an action, or a place among those that change nothing."""
    nothing = {"POST /syntax", "POST /schedule/next", "POST /projects/{project}/packages/inspect", "POST /projects/{project}/variables/{name}/changes", "POST /projects/{project}/groups/{name}/changes"}
    found = {operation: endpoint.action for operation, endpoint in declared(app)}
    private = {"GET /projects/{project}/variables/{name}", "GET /projects/{project}/groups/{name}", "GET /calls/{id}/recording"}  # they show the values, and the requests
    expected = {operation for operation in found if not operation.startswith("GET ")} - nothing | private
    assert {operation for operation, action in found.items() if action} == expected and nothing < found.keys()
    assert len(expected) == 54 and actions.MINOR < set(found.values())


def test_each_action_leaves_one_row(app, data, ask, using):
    management = using()
    for operation, endpoint in declared(app):
        before = len(rows(data))
        r = ask(management, operation)
        found = [(row["name"], row["action"], row["project"], row["status"]) for row in rows(data)[before:]]
        project = "p" if operation.split()[1].startswith(("/projects/{project}", "/deployments/{name}", "/calls/{id}")) else None
        assert found == ([("t", endpoint.action, project, r.status_code)] if endpoint.action else []), operation


def test_details(app, client, data, monkeypatch):
    """Every action once, on a new project: what each one leaves."""

    async def nothing(*folders):
        pass

    monkeypatch.setattr(console, "clean", nothing)  # the libraries are shared with the other tests

    def do(method, url, body=None, **options):
        r = client.request(method, f"/api{url}", json=body, **options)
        assert r.is_success, r.text
        return r

    functions, chains, variables = (f"/projects/shop/{kind}" for kind in ("functions", "chains", "variables"))
    do("POST", "/projects", {"name": "shop"})
    do("POST", functions, {"name": "f", "template": "json"})
    do("POST", f"{functions}/f/duplicate", {"name": "g"})
    x = do("PUT", f"{functions}/f/files/rules/a.txt", {"text": "x", "fingerprint": None}).json()["fingerprint"]
    do("PUT", f"{functions}/f/content?path=b.bin", content=b"x")
    do("POST", f"{functions}/f/files-move", {"items": [{"from": "rules/a.txt", "to": "a.txt", "fingerprint": x}]})
    do("DELETE", f"{functions}/f/files/a.txt", {"fingerprint": x})
    for n in range(6):
        (data / f"projects/shop/functions/g/draft/{n}.txt").write_text("x")
    do("POST", f"{functions}/g/files-delete", {"items": [{"path": f"{n}.txt", "fingerprint": x} for n in range(6)]})
    do("POST", f"{functions}/g/files-delete", {"items": []})
    settings = client.get(f"/api{functions}/g").json()["settings"]["fingerprint"]
    every_day = {"timezone": "UTC", "times": [{"cron": "0 7 * * *"}]}
    do("PUT", f"{functions}/g/settings", {"values": {"timeout": 5, "schedule": every_day}, "fingerprint": settings})
    test = do("PUT", f"{functions}/f/tests/one", {"text": "{}", "fingerprint": None}).json()["fingerprint"]
    do("DELETE", f"{functions}/f/tests/one", {"fingerprint": test})
    stash = do("POST", f"{functions}/f/stash", {"label": "a note"}).json()["id"]
    tried = do("POST", f"{functions}/f/run", {"name": "Anna"}).headers["x-call-id"]
    for name in ("f", "g"):
        do("POST", f"{functions}/{name}/publish")
    do("POST", f"{functions}/f/load", {"side": "1"})
    do("DELETE", f"{functions}/f/stash/{stash}")

    do("POST", chains, {"name": "c"})
    do("POST", f"{chains}/c/duplicate", {"name": "d"})
    file = client.get(f"/api{chains}/c/files/c.yaml").json()
    do("PUT", f"{chains}/c/files/c.yaml", {"text": "steps: [{function: f}]", "fingerprint": file["fingerprint"]})
    do("PUT", f"{chains}/c/tests/two", {"text": "{}", "fingerprint": None})
    do("DELETE", f"{chains}/c/tests/two", {"fingerprint": test})
    chained = do("POST", f"{chains}/c/run", {"name": "Anna"}).headers["x-call-id"]
    do("DELETE", f"{chains}/d")

    do("POST", variables, {"name": "prod"})
    for text in ("KEY=1", "# only a note\nKEY=1", "KEY=2\nB=1", "B=2\nC=1\nA=1"):
        found = do("GET", f"{variables}/prod").json()
        do("PUT", f"{variables}/prod", {"text": text, "fingerprint": found["fingerprint"]})
    do("POST", "/projects/shop/groups", {"name": "all", "variables": ["prod"]})
    found = do("GET", "/projects/shop/groups/all").json()
    do("PUT", "/projects/shop/groups/all", {"variables": ["prod"], "fingerprint": found["fingerprint"]})
    do("DELETE", "/projects/shop/groups/all")
    do("DELETE", f"{variables}/prod")

    parts = {"functions": {"f": "1", "g": "1"}, "chains": {}, "variables": None}
    do("POST", "/projects/shop/deployments", {"name": "live"} | parts)
    do("POST", "/deployments/live/versions", parts)
    do("POST", "/deployments/live/activate", {"version": "1", "active": None})
    do("POST", "/deployments/live/activate", {"version": "2", "active": "1"})
    do("DELETE", "/deployments/live/versions/1")
    do("PUT", "/deployments/live/paused/g")
    for name in ("g", "g", "whatever"):  # only the first time there is something to resume
        do("DELETE", f"/deployments/live/paused/{name}")
    released = do("POST", "/deployments/live/versions/2/run/f", {"name": "Anna"}).headers["x-call-id"]
    do("PUT", "/deployments/live/debug/f", {"minutes": 60, "calls": 100})
    called = client.post("/live/f", json={"name": "Anna"}).headers["x-call-id"]
    do("GET", f"/calls/{called}/recording")
    for name in ("f", "f", "whatever"):  # only the first time there is something to turn off
        do("DELETE", f"/deployments/live/debug/{name}")
    do("DELETE", "/deployments/live/debug/f/recordings")
    do("DELETE", "/deployments/live")

    package = io.BytesIO()
    with zipfile.ZipFile(package, "w") as z:
        for name in ("two", "one"):
            z.writestr(f"{name}/draft/handler.py", "")
    for _ in range(2):  # the second time there is nothing new
        do("POST", "/projects/shop/packages", content=package.getvalue())
    do("POST", "/templates", {"name": "mine", "description": "a note", "project": "shop", "function": "f"})
    do("DELETE", "/templates/mine")
    token = do("POST", "/tokens", NEW_TOKEN | {"permissions": {"shop": ["read", "deploy"]}}).json()["id"]
    do("DELETE", f"/tokens/{token}")
    values = client.get("/api/settings").json()["values"]
    do("PUT", "/settings", values | {"log_days": 90})
    do("PUT", "/settings", values | {"name": " Prova ", "log_days": 90, "waiting": 5})
    do("PUT", "/settings/schedules")
    do("DELETE", "/settings/schedules")
    do("DELETE", "/libraries/unused")
    do("DELETE", f"{functions}/g")
    do("DELETE", "/projects/shop")

    assert [(row["action"], row["target"], row["detail"]) for row in rows(data)] == [
        ("project.create", None, "shop"),
        ("function.create", None, "f"),
        ("function.duplicate", "f", "g"),
        ("function.save", "f", "rules/a.txt"),
        ("function.upload", "f", "b.bin"),
        ("function.move_files", "f", "rules/a.txt → a.txt"),
        ("function.delete_files", "f", "a.txt"),
        ("function.delete_files", "g", "0.txt, 1.txt, 2.txt, 3.txt, 4.txt, +1"),
        ("function.delete_files", "g", None),
        ("function.settings", "g", "timeout, schedule"),
        ("function.save_test", "f", "one"),
        ("function.delete_test", "f", "one"),
        ("function.stash", "f", stash),
        ("function.run", "f", tried),
        ("function.publish", "f", "v1"),
        ("function.publish", "g", "v1"),
        ("function.load", "f", "v1"),
        ("function.delete_stash", "f", stash),
        ("chain.create", None, "c"),
        ("chain.duplicate", "c", "d"),
        ("chain.save", "c", None),
        ("chain.save_test", "c", "two"),
        ("chain.delete_test", "c", "two"),
        ("chain.run", "c", chained),
        ("chain.delete", "d", None),
        ("variables.create", None, "prod"),
        ("variables.read", "prod", None),
        ("variables.save", "prod", "+KEY"),
        ("variables.read", "prod", None),
        ("variables.save", "prod", None),
        ("variables.read", "prod", None),
        ("variables.save", "prod", "+B, ~KEY"),
        ("variables.read", "prod", None),
        ("variables.save", "prod", "+A, +C, ~B, -KEY"),
        ("variables.create_group", None, "all: prod"),
        ("variables.read_group", "all", "prod"),
        ("variables.save_group", "all", "prod"),
        ("variables.delete_group", "all", None),
        ("variables.delete", "prod", None),
        ("deployment.create", None, "live v1"),
        ("deployment.version", "live", "v2"),
        ("deployment.activate", "live", "– → v1"),
        ("deployment.activate", "live", "v1 → v2"),
        ("deployment.delete_version", "live", "v1"),
        ("deployment.pause", "live", "g"),
        ("deployment.resume", "live", "g"),
        ("deployment.resume", "live", None),
        ("deployment.resume", "live", None),
        ("deployment.run", "live", released),
        ("debug.start", "live", "f, 60 min, 100"),
        ("debug.read", called, "live/f"),
        ("debug.stop", "live", "f"),
        ("debug.stop", "live", None),
        ("debug.stop", "live", None),
        ("debug.delete", "live", "f"),
        ("deployment.delete", "live", None),
        ("function.import", None, "one, two"),
        ("function.import", None, None),
        ("server.save_template", None, "mine"),
        ("server.delete_template", "mine", None),
        ("token.create", None, f"ci ({token}): shop: read, deploy"),
        ("token.revoke", token, "ci"),
        ("server.settings", None, "log_days"),
        ("server.settings", None, "name, waiting"),
        ("server.stop_schedules", None, None),
        ("server.start_schedules", None, None),
        ("server.clean_libraries", None, None),
        ("function.delete", "g", None),
        ("project.delete", None, None),
    ]
    assert {row["action"] for row in rows(data)} == {endpoint.action for _, endpoint in declared(app)} - {None}


def test_nothing_secret_is_written(client, data, make, project, using):
    make("f", "def handler(event, context): raise ValueError(event.text)")
    create_variables(project, "v")
    hidden, url, code = "s3cr3t", f"{P}/variables/v", f"{P}/functions/f/files/handler.py"

    def fingerprint(url):
        return client.get(url).json()["fingerprint"]

    assert client.put(url, json={"text": f"KEY={hidden}", "fingerprint": fingerprint(url)}).status_code == 200
    error(client.put(url, json={"text": f"KEY=x\n{hidden}", "fingerprint": fingerprint(url)}), 422)
    error(client.put(url, json={"text": f"{hidden}=x", "fingerprint": "old"}), 409)
    text = (project / "functions/f/draft/handler.py").read_text()
    assert client.put(code, json={"text": f"# {hidden}\n{text}", "fingerprint": fingerprint(code)}).status_code == 200
    error(client.put(code, json={"text": hidden, "fingerprint": "old"}), 409)
    error(upload(client, hidden, hidden.encode(), "old"), 409)
    error(client.put(f"{P}/functions/f/tests/one", json={"text": hidden, "fingerprint": None}), 422)
    error(client.put(f"{P}/functions/f/settings", json={"values": {hidden: 1}, "fingerprint": fingerprint(f"{P}/functions/f/files/function.yaml")}), 422)
    error(client.post(f"{P}/functions/f/run", content=hidden), 500)
    secret = client.post("/api/tokens", json=NEW_TOKEN).json()["token"]
    error(client.post("/api/tokens", json=NEW_TOKEN | {"name": hidden, "type": hidden}), 422)
    assert len(rows(data)) == 13  # also the two readings of the variables
    half = secret[: len(secret) // 2]
    for caller in (client, using({"p": ["read"]})):
        for piece in (secret, half):  # by mistake, instead of the identifier or of a name
            for url in (f"/api/tokens/{piece}", f"/api/projects/{piece}", f"/api/deployments/{piece}"):
                assert caller.delete(url).status_code in (403, 404)
    assert {(row["project"], row["target"]) for row in rows(data)[13:]} == {(None, "?"), ("?", None)}
    written = b"".join(file.read_bytes() for file in (data / "actions").iterdir())
    assert not [word for word in (hidden, half, hashlib.sha256(secret.encode()).hexdigest()) if word.encode() in written]


def test_attempts(app, anonymous, client, data, make, monkeypatch, using):
    (data / "projects/q").mkdir()
    make("f", "from litefunc import Response\ndef handler(event, context): return Response('no', status=403)")
    other = using({"q": ["write"]})
    for caller in (anonymous, TestClient(app, base_url=BASE, headers={TOKEN_HEADER: "lf_invented"})):
        error(caller.post("/api/projects", json={"name": "x"}), 401)
    assert rows(data) == []
    error(other.put(f"{P}/functions/f/files/x.py", json={"text": "", "fingerprint": None}), 403)
    error(other.post("/api/projects", json={"name": "x"}), 403)
    error(client.post("/api/projects", json={"name": "p"}), 409)
    tried = client.get(f"{P}/functions/f/run")

    def broken(*_):
        raise RuntimeError

    monkeypatch.setattr(drafts, "create", broken)
    with pytest.raises(RuntimeError):
        client.post(f"{P}/functions", json={"name": "g", "template": "json"})
    assert [(row["name"], row["action"], row["project"], row["target"], row["detail"], row["status"]) for row in rows(data)] == [
        ("t", "function.save", "p", "f", None, 403),
        ("t", "project.create", None, None, None, 403),
        ("console", "project.create", None, None, None, 409),
        ("console", "function.run", "p", "f", tried.headers["x-call-id"], 403),  # the function said it: the trial was not refused
        ("console", "function.create", "p", None, None, 500),
    ]


def test_an_action_on_a_deployment_that_cannot_be_read(client, data, reserved, using, capsys):
    """Nobody knows its project. The answer is the one of before, and so is what is printed."""
    versions = data / "deployments/other/versions"
    (versions / "1.yaml").chmod(0o644)
    (versions / "1.yaml").write_text("project: [reserved")
    error(client.delete("/api/deployments/missing"), 404)
    error(using({"p": ["deploy"]}).post("/api/deployments/other/activate"), 500)
    assert capsys.readouterr().err.count("litefunc.functions.EngineError") == 1
    (versions / "².yaml").touch()  # a digit, but not a number: what goes wrong is not an error of the engine
    assert client.delete("/api/deployments/other").status_code == 204
    assert [(row["target"], row["project"], row["status"]) for row in rows(data)] == [("missing", None, 404), ("other", None, 500), ("other", None, 204)]
    assert capsys.readouterr().err == ""


def test_variables_that_could_not_be_read(client, data, project):
    """What a save has changed is not known: better to say so than wrong names, or nothing as if nothing had changed."""
    create_variables(project, "v")
    file, url = variables_file(project, "v"), f"{P}/variables/v"
    for before in (b"KEY=1\nwrong", b"KEY=\xff"):
        file.write_bytes(before)
        fingerprint = hashlib.sha256(before).hexdigest()[:16]
        assert client.put(url, json={"text": "KEY=1", "fingerprint": fingerprint}).status_code == 200

    def slow():
        file.unlink()
        yield json.dumps({"text": "KEY=1", "fingerprint": "x"}).encode()

    assert error(client.put(url, content=slow()), 409)["current"] is None  # and not an error of the disk
    assert [(row["action"], row["detail"], row["status"]) for row in rows(data)] == [
        ("variables.save", "?", 200), ("variables.save", "?", 200), ("variables.save", None, 409),
    ]  # fmt: skip


@pytest.fixture
def save_variables(client, data, project):
    """Saves each text in the same variables, one after the other, and returns what their rows say."""
    create_variables(project, "v")
    url = f"{P}/variables/v"

    def _save(*texts):
        for text in texts:
            r = client.put(url, json={"text": text, "fingerprint": client.get(url).json()["fingerprint"]})
            assert r.status_code == 200, r.text
        return [row["detail"] for row in rows(data) if row["action"] == "variables.save"]

    return _save


def test_a_secret_pasted_on_two_lines(data, save_variables):
    """The end of its second line looks like the "=" of a variable, and what comes before like a name."""
    first, ends = "KEY=c2VjcmV0", ("cGFydA==", "cGFydA=", "cGFydA==;", 'cGFydA=="', "MFRGGZDF=")
    texts = [text for end in ends for text in (f"{first}\n{end}", f"{first}\n{end}=", first)]
    assert save_variables(first, *texts) == ["+KEY", *["+?", "~?", "-?"] * len(ends)]
    written = b"".join(file.read_bytes() for file in (data / "actions").iterdir())
    assert not [piece for piece in (b"c2VjcmV0", b"cGFydA", b"MFRGGZDF") if piece in written]


def test_a_connection_string_pasted_on_two_lines(data, save_variables):
    """After the piece of the secret there is an "=" and then the rest of the string, with letters of its own."""
    first = "KEY=DefaultEndpointsProtocol=https;AccountKey=abc"
    for rest in ("==;EndpointSuffix=core", "=;EndpointSuffix=core", "=&expires=2027", '="=;EndpointSuffix=core"', "=,ssl=True,abortConnect=False", '=","type":"x"}'):
        assert save_variables(f"{first}\nSECRETTAIL0123456789abcdef{rest}", "")[-2:] == ["+KEY, +?", "-KEY, -?"]
    assert not [file for file in (data / "actions").iterdir() if b"SECRETTAIL" in file.read_bytes()]


def test_names_of_variables_in_the_log(save_variables):
    assert save_variables("API_KEY=\napi_key=1\n_b2=x=", "API_KEY=1\napi_key=\n_b2=x=", "") == [
        "+?, +_b2, +api_key", "~API_KEY, ~api_key", "-API_KEY, -_b2, -?",
    ]  # fmt: skip
    strange = "a;b=1\na&b=1\na b=1\n2a=1\ncittà=1\nMASK=***\nGOOD=1"
    assert save_variables(strange)[-1] == "+?, +GOOD, +?, +?, +?, +?, +?"


def test_the_row_comes_before_the_answer(app, data, using):
    found = []

    async def watched(scope, receive, send):
        async def seen(message):
            found.append(len(rows(data)))
            await send(message)

        await app(scope, receive, seen)

    caller = TestClient(watched, base_url=BASE, headers=using().headers)
    assert caller.put("/api/settings/schedules").status_code == 204 and found == [1, 1]


def test_a_full_disk_does_not_stop_the_actions(client, data, project, capsys):
    (data / "actions").touch()
    assert client.post(f"{P}/functions", json={"name": "f", "template": "json"}).status_code == 201
    assert client.post(f"{P}/functions/f/publish").json() == {"version": "1", "created": True}
    assert "function.publish" in capsys.readouterr().err
    assert "Not a directory" in error(client.get("/api/actions"), 500)["message"]


def test_read_the_actions(client, make, using):
    make("f")
    release, every = using({"p": ["deploy", "write"]}), using({"*": list(PERMISSIONS)})
    save(release, "f", "a.txt", "x")
    assert release.post(f"{P}/functions/f/publish").status_code == 200
    assert client.post("/api/projects", json={"name": "q"}).status_code == 201

    def codes(**filters):
        found = client.get("/api/actions", params=filters)
        assert found.status_code == 200, found.text
        return [row["action"] for row in found.json()["actions"]]

    found = client.get("/api/actions").json()
    assert found.keys() == {"actions", "more", "damaged", "projects", "tokens"} and found["projects"] == ["p", "q"]
    assert [row["action"] for row in found["actions"]] == ["project.create", "function.publish"]
    assert codes(minor="1") == ["project.create", "function.publish", "function.save"]
    assert codes(kind="project") == ["project.create"] and codes(project="p") == ["function.publish"]
    [id] = [token["id"] for token in found["tokens"] if token["name"] == "t"]
    assert codes(token=id, minor="1") == ["function.publish", "function.save"]
    assert codes(before=found["actions"][0]["time"]) == ["function.publish"]
    for wrong in ("x", "", "nan"):
        assert "before" in error(client.get("/api/actions", params={"before": wrong}), 400)["message"]
    error(every.get("/api/actions"), 403)


# ---------- debug of a function ----------

DEBUG = "/api/deployments/d/debug/f"
PICKY = """
def handler(event, context):
    if event.text == "topsecret":
        raise ValueError("no")
    return "fine"
"""


def test_debug_from_the_beginning_to_the_end(client, data, deploy, write_chain):
    write_chain("c", "f")
    deploy("f", PICKY)

    def call(name="f", content="hello"):
        return client.post(f"/d/{name}", content=content).headers["x-call-id"]

    def marked():
        return {row["id"]: row["recorded"] for row in client.get("/api/deployments/d/calls").json()}

    before = call()
    started = client.put(DEBUG, json={"minutes": 60, "calls": 100})
    until = started.json()["until"]
    assert started.status_code == 200 and started.json() == {"until": until, "calls": 100, "recorded": 0}
    assert 3590 < until - time.time() <= 3600
    failed, fine, chained = call(content="topsecret"), call(), call("c")
    assert client.get("/api/deployments/d").json()["debug"] == {"f": {"until": until, "calls": 100, "recorded": 3}}
    found = marked()
    assert (found[before], found[failed], found[fine], found[chained]) == (False, True, True, False)  # of a chain, only its steps
    assert sum(found.values()) == 3 and len(found) == 5

    recording = client.get(f"/api/calls/{failed}/recording").json()
    assert recording == recordings.find(data, "d", "f", failed) | {"error": "ValueError: no (handler.py, riga 4)"}
    assert (recording["version"], recording["request"]["body"], recording["response"]["status"]) == ("1", "topsecret", 500)
    assert client.get(f"/api/calls/{fine}/recording").json()["error"] is None
    missing = "la chiamata non ha dati di debug o sono scaduti"
    for id, reason in ((before, missing), (chained, missing), ("0" * 32, "la chiamata non è nel registro")):
        assert error(client.get(f"/api/calls/{id}/recording"), 404)["message"] == reason
    assert [(row["project"], row["target"], row["detail"], row["status"]) for row in rows(data)[1:]] == [
        ("p", failed, "d/f", 200), ("p", fine, "d/f", 200), ("p", before, None, 404), ("p", chained, None, 404), (None, "0" * 32, None, 404),
    ]  # fmt: skip

    for _ in range(2):
        r = client.delete(DEBUG)
        assert (r.status_code, r.content) == (204, b"")
    after = call()
    assert client.get("/api/deployments/d").json()["debug"] == {} and not marked()[after]
    assert client.get(f"/api/calls/{failed}/recording").status_code == 200  # turning it off keeps them
    client.put(DEBUG, json={"minutes": 60, "calls": 100})
    for _ in range(2):  # it is turned off too
        r = client.delete(f"{DEBUG}/recordings")
        assert (r.status_code, r.content) == (204, b"")
        assert client.get("/api/deployments/d").json()["debug"] == {} and not any(marked().values())
    error(client.get(f"/api/calls/{failed}/recording"), 404)
    assert not list((data / "engines").rglob(f"{failed}*"))
    assert not [file for file in (data / "actions").iterdir() if b"topsecret" in file.read_bytes()]


def test_only_management_debugs(client, data, deploy, using):
    deploy("f")
    client.put(DEBUG, json={"minutes": 60, "calls": 100})
    recording = f"/api/calls/{client.post('/d/f').headers['x-call-id']}/recording"
    every, before = using({"*": list(PERMISSIONS)}), client.get("/api/deployments/d").json()
    for method, url in (("PUT", DEBUG), ("DELETE", DEBUG), ("DELETE", f"{DEBUG}/recordings"), ("GET", recording)):
        r = every.request(method, url, json={"minutes": 1, "calls": 1})
        assert error(r, 403)["message"] == "serve un token di gestione" and "request" not in r.text
    assert client.get("/api/deployments/d").json() == before and before["debug"]["f"]["recorded"] == 1
    assert client.get(recording).status_code == 200
    refused = [(row["action"], row["project"], row["detail"], row["status"]) for row in rows(data) if row["name"] == "t"]
    assert refused == [(f"debug.{action}", "p", None, 403) for action in ("start", "stop", "delete", "read")]


@pytest.mark.parametrize("body, code", [
    *(({"minutes": minutes, "calls": 100}, 422) for minutes in (0, 721, True)), *(({"minutes": 60, "calls": calls}, 422) for calls in (0, 501, True)),
    *((body, 400) for body in ({"minutes": "5", "calls": 100}, {"minutes": 60, "calls": "5"}, {"minutes": 1.5, "calls": 100}, {"minutes": 60}, [])),
])  # fmt: skip
def test_wrong_limits_do_not_turn_the_debug_on(client, data, deploy, body, code):
    deploy("f")
    error(client.put(DEBUG, json=body), code)
    assert client.get("/api/deployments/d").json()["debug"] == {} and not (data / "deployments/d/debug.json").exists()
    assert [(row["action"], row["detail"], row["status"]) for row in rows(data)] == [("debug.start", None, code)]


def test_debug_of_something_that_does_not_exist(client, deploy, write_chain):
    write_chain("c", "f")
    deploy("f")
    for path, name in (("d/debug/missing", "missing"), ("d/debug/c", "c"), ("missing/debug/f", "missing")):
        assert f"«{name}»" in error(client.put(f"/api/deployments/{path}", json={"minutes": 60, "calls": 100}), 404)["message"]
    for path in ("missing/debug/f", "missing/debug/f/recordings"):
        assert "«missing»" in error(client.delete(f"/api/deployments/{path}"), 404)["message"]


def test_who_reads_knows_that_the_debug_is_on(client, data, deploy, using):
    deploy("g")
    deploy("f", PICKY)
    reader = using({"p": ["read"]})

    def state():
        page, home = reader.get("/api/deployments/d"), reader.get("/api/home")
        assert "topsecret" not in page.text + home.text and "request" not in page.json()["debug"].get("f", {})
        assert home.json()[0]["deployments"][0]["debug"] == page.json()["debug"]
        return page.json()["debug"]

    assert state() == {}
    until = client.put(DEBUG, json={"minutes": 60, "calls": 2}).json()["until"]
    client.put("/api/deployments/d/debug/g", json={"minutes": 720, "calls": 500})
    client.post("/d/f", content="topsecret")
    found = state()
    assert found["f"] == {"until": until, "calls": 2, "recorded": 1} and found["g"].keys() == found["f"].keys()
    client.post("/d/f", content="topsecret")
    assert list(state()) == ["g"]  # the calls are over
    file = data / "deployments/d/debug.json"
    written = json.loads(file.read_text())
    written["g"]["until"] = time.time() - 1
    file.write_text(json.dumps(written))
    assert state() == {}  # and so is the time


def test_an_expired_recording_is_not_shown(client, data, deploy):
    deploy("f")
    client.put(DEBUG, json={"minutes": 60, "calls": 100})
    id = client.post("/d/f").headers["x-call-id"]
    [file] = (data / "engines").rglob(f"{id}.json")
    for age, code in ((86340, 200), (86460, 404)):
        os.utime(file, (time.time() - age,) * 2)
        assert client.get(f"/api/calls/{id}/recording").status_code == code
        assert [row["recorded"] for row in client.get("/api/deployments/d/calls").json()] == [code == 200]
    assert file.exists()


def test_all_the_recorded_calls(client, data, deploy):
    """However many they are, and however many others have come after."""
    deploy("f")
    log, folder, now = client.app.state.console.history, engine_folder(data) / "debug/d/f" / ("0" * 32), time.time()
    folder.mkdir(parents=True)

    def add(id, ago, status=200, saved=True, **extra):
        where = {"project": "p", "deployment": "d", "deployment_version": "1"} | extra
        log.add(id, "f", "1", now - ago, Outcome(status, None, {}, b"", None, "", 1), **where)
        if saved:
            (folder / f"{id}.json").touch()

    def found(query):
        rows = client.get(f"/api/deployments/d/calls{query}").json()
        assert "recorded" not in query or all(row["recorded"] for row in rows)
        return [row["id"] for row in rows]

    assert found("?recorded=1") == []
    for i in range(150):
        add(f"saved-{i}", 1000 + i, status=200 if i % 60 else 500)
    for i in range(110):
        add(f"later-{i}", 100 + i, status=404, saved=False)
    for id, where in (("trial", {"test": True}), ("another", {"deployment": "e"}), ("before", {"project": "q"})):
        add(id, 10, **where)
    add("expired", 5000)
    os.utime(folder / "expired.json", (now - 86460,) * 2)
    assert found("?recorded=1") == [f"saved-{i}" for i in range(150)]
    assert found("?recorded=1&errors=1") == ["saved-0", "saved-60", "saved-120"]
    assert found("") == found("?errors=1") == [f"later-{i}" for i in range(100)]
    assert client.delete(f"{DEBUG}/recordings").status_code == 204
    assert found("?recorded=1") == found("?recorded=1&errors=1") == []


def test_recordings_on_a_disk_that_does_not_answer(client, data, deploy, capsys):
    deploy("f")
    client.put(DEBUG, json={"minutes": 60, "calls": 100})
    id = client.post("/d/f").headers["x-call-id"]
    [file] = (data / "engines").rglob(f"{id}.json")
    debug, function = file.parent, file.parent.parent
    for place in (file, debug, function, function.parent, function.parent.parent):
        place.chmod(0)
        r = client.get(f"/api/calls/{id}/recording")
        place.chmod(0o700)
        assert "Permission denied" in error(r, 500)["message"] and str(data) not in r.text, place
        assert capsys.readouterr().err.count("Traceback") == 1
    for place, mode, count in ((debug, 0o400, 1), (function, 0, 0)):  # its files can be counted but not looked at, and not even counted
        place.chmod(mode)
        page, home, calls = (client.get(f"/api/{path}").json() for path in ("deployments/d", "home", "deployments/d/calls"))
        stopped = client.delete(DEBUG) if mode == 0 else None
        place.chmod(0o700)
        assert page["debug"]["f"]["recorded"] == count and home[0]["deployments"][0]["debug"] == page["debug"]
        assert [(row["id"], row["recorded"]) for row in calls] == [(id, False)]
    assert stopped.status_code == 204 and client.get("/api/deployments/d").json()["debug"] == {} and capsys.readouterr().err == ""
