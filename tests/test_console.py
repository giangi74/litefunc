import json
import re
import stat
import time
import tomllib
from pathlib import Path

import pytest
from starlette.routing import Route
from starlette.testclient import TestClient

from litefunc.call_log import CallLog
from litefunc.executor import Outcome
from litefunc.functions import publish
from litefunc.projects import create_group, group_file
from litefunc.server import GROUP_HEADER, VERSIONS_HEADER, create_app

VERSION = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())["project"]["version"]
BASE = "http://localhost:8080"
PASSWORD = "una password lunga"
ECHO = """
def handler(event, context):
    print("riga di log")
    return {"method": event.method, "path": event.path, "params": event.params, "cookie": event.headers.get("cookie"),
            "files": {k: [f.name, open(f.path).read()] for k, f in event.files.items()}}
"""


@pytest.fixture
def app(data, project, environments):
    return create_app(data, environments)


@pytest.fixture
def anonymous(app):
    return TestClient(app, base_url=BASE)


@pytest.fixture
def client(app):
    c = TestClient(app, base_url=BASE)
    assert c.post("/api/password", json={"password": PASSWORD}).status_code == 204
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
        if not isinstance(route, Route) or not route.path.startswith("/api/"):
            continue
        if route.path in ("/api/status", "/api/languages", "/api/password", "/api/login"):
            continue
        url = re.sub(r"\{.*?\}", "f", route.path)
        for method in route.methods or {"GET", "POST"}:
            assert anonymous.request(method, url).status_code == 401, (method, url)
            checked += 1
    assert checked >= 15
    assert anonymous.get("/api/status").json() == {"configured": False, "logged_in": False, "version": VERSION}


def test_password(app, anonymous, data):
    for wrong in ("corta77", 12345678, None):
        assert anonymous.post("/api/password", json={"password": wrong}).status_code in (400, 422)
    assert not (data / "console.json").exists()
    r = anonymous.post("/api/password", json={"password": PASSWORD})
    cookie = r.headers["set-cookie"].lower()
    assert r.status_code == 204 and "httponly" in cookie and "samesite=strict" in cookie and "path=/api;" in cookie + ";"
    assert anonymous.get("/api/status").json() == {"configured": True, "logged_in": True, "version": VERSION}
    file = data / "console.json"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600 and PASSWORD not in file.read_text()

    other = TestClient(app, base_url=BASE)
    error(other.post("/api/password", json={"password": "un'altra password"}), 409)
    error(other.post("/api/login", json={"password": "un'altra password"}), 401)
    error(other.get("/api/projects/p/functions"), 401)
    assert other.post("/api/login", json={"password": PASSWORD}).status_code == 204
    assert other.get("/api/projects/p/functions").status_code == 200
    assert other.post("/api/logout").status_code == 204
    error(other.get("/api/projects/p/functions"), 401)
    assert anonymous.get("/api/projects/p/functions").status_code == 200  # the other session is still open


def test_restart_keeps_password_but_not_sessions(client, data, environments):
    restarted = TestClient(create_app(data, environments), base_url=BASE, cookies=client.cookies)
    assert restarted.get("/api/status").json() == {"configured": True, "logged_in": False, "version": VERSION}
    assert restarted.post("/api/login", json={"password": PASSWORD}).status_code == 204


@pytest.mark.parametrize("headers", [{"origin": "http://altro.it"}, {"origin": "null"}, {"sec-fetch-site": "cross-site"}, {"host": "altro.it"}])  # fmt: skip
def test_external_pages_cannot_use_the_api(client, headers):
    error(client.get("/api/projects/p/functions", headers=headers), 403)
    error(client.post("/api/login", json={"password": PASSWORD}, headers=headers), 403)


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


def test_full_cycle(client, deploy):
    assert client.post("/api/projects/p/functions", json={"name": "saluta", "template": "json"}).status_code == 201
    assert client.get("/api/projects/p/functions").json() == [{"name": "saluta", "active": None, "tags": []}]
    body = {"name": "Anna"}
    r = client.post("/api/projects/p/functions/saluta/run", json=body)
    assert (r.json(), r.headers["x-version"]) == ({"message": "Ciao Anna!"}, "draft")
    assert client.post("/api/projects/p/functions/saluta/publish").json() == {"version": "0001"}
    error(client.post("/saluta", json=body), 404)  # published, but in no deployment
    deploy()
    assert client.post("/d/saluta", json=body).json() == {"message": "Ciao Anna!"}

    save(client, "saluta", "handler.py", "def handler(event, context): return 'nuova'")
    assert client.post("/api/projects/p/functions/saluta/run", json=body).text == "nuova"
    assert client.post("/d/saluta", json=body).json() == {"message": "Ciao Anna!"}
    diff = client.get("/api/projects/p/functions/saluta/diff/0001/draft").json()
    assert [(d["path"], d["state"], d["after"]) for d in diff] == [
        ("handler.py", "changed", "def handler(event, context): return 'nuova'")
    ]
    assert client.post("/api/projects/p/functions/saluta/publish").json() == {"version": "0002"}
    assert client.post("/d/saluta", json=body).json() == {"message": "Ciao Anna!"}
    deploy()
    assert client.post("/d/saluta", json=body).text == "nuova"
    assert client.get("/api/projects/p/functions/saluta/diff/0001/0002").json() == diff
    assert client.get("/api/projects/p/functions/saluta/diff/0002/draft").json() == []
    id = client.post("/api/projects/p/functions/saluta/stash", json={"label": "prova"}).json()["id"]
    assert client.get(f"/api/projects/p/functions/saluta/diff/0001/{id}").json() == diff
    assert client.post("/api/projects/p/functions/saluta/load", json={"side": "0001"}).json() == {"changed": True, "stashed": False}
    assert client.post("/api/projects/p/functions/saluta/run", json=body).json() == {"message": "Ciao Anna!"}
    assert client.post("/d/saluta", json=body).text == "nuova"  # still the published version
    assert [s["name"] for s in client.get("/api/projects/p/functions/saluta").json()["stash"]] == ["prova"]
    assert client.delete(f"/api/projects/p/functions/saluta/stash/{id}").status_code == 204
    error(client.delete(f"/api/projects/p/functions/saluta/stash/{id}"), 404)
    error(client.get("/api/projects/p/functions/saluta/diff/0001/0009"), 404)

    assert client.post("/api/projects/p/functions/saluta/restore", json={"version": "0001"}).status_code == 204
    versions = client.get("/api/projects/p/functions/saluta").json()["versions"]
    assert [(v["version"], v["active"]) for v in versions] == [("0002", False), ("0001", True)]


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


def test_run_never_shows_the_session_cookie(client, make):
    make("f", ECHO)
    assert client.cookies
    assert client.get("/api/projects/p/functions/f/run").json()["cookie"] is None


def test_broken_draft_can_still_be_fixed(client, make):
    make("f", yaml="timeout: [")
    assert "YAML" in error(client.get("/api/projects/p/functions/f/run"), 500)["message"]
    detail = client.get("/api/projects/p/functions/f").json()
    assert "YAML" in detail["settings"]["error"] and detail["settings"]["values"]["timeout"] == 30
    assert "YAML" in error(client.post("/api/projects/p/functions/f/publish"), 422)["message"]
    r = client.put(
        "/api/projects/p/functions/f/settings", json={"values": {"timeout": 5}, "fingerprint": detail["settings"]["fingerprint"]}
    )
    assert r.status_code == 200
    settings = client.get("/api/projects/p/functions/f").json()["settings"]
    assert settings["error"] is None and settings["values"]["timeout"] == 5


def test_function_detail(client, make, project):
    make("f")
    (project / "functions/f/variables.env").write_text("A=1")
    detail = client.get("/api/projects/p/functions/f").json()
    assert detail["name"] == "f" and detail["active"] is None and detail["versions"] == [] and detail["tests"] == []
    assert [f["path"] for f in detail["files"]] == ["function.yaml", "handler.py", "requirements.txt"]
    assert detail["variables"]["text"] == "A=1" and detail["variables"]["fingerprint"]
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
    error(client.get("/api/projects/p/functions/f/files/..%2Fvariables.env"), 422)


def test_variables(client, make):
    make("f", "def handler(event, context): return context.env['A']")
    url = "/api/projects/p/functions/f/variables"
    assert "riga 1" in error(client.put(url, json={"text": "rotto", "fingerprint": None}), 422)["message"]
    assert client.put(url, json={"text": "A=uno", "fingerprint": None}).status_code == 200


def test_run_with_the_chosen_group(client, make, project):
    make("f", "def handler(event, context): return [context.env.get('A'), [h for h in event.headers if 'litefunc' in h]]")
    create_group(project, "test")
    group_file(project, "test").write_text("A=uno")
    url = "/api/projects/p/functions/f/run"
    assert client.get(url).json() == [None, []]
    r = client.get(url, headers={GROUP_HEADER: "test"})
    assert r.json() == ["uno", []] and "x-deployment" not in r.headers
    assert "«altro»" in error(client.get(url, headers={GROUP_HEADER: "altro"}), 404)["message"]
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


def test_deleting_the_password_closes_the_sessions(client, data):
    (data / "console.json").unlink()
    assert client.get("/api/status").json() == {"configured": False, "logged_in": False, "version": VERSION}
    error(client.get("/api/projects/p/functions"), 401)
    assert TestClient(client.app, base_url=BASE).post("/api/password", json={"password": "nuova password"}).status_code == 204
    error(client.get("/api/projects/p/functions"), 401)


def test_variables_linked_outside_do_not_block_the_function(client, make, tmp_path, project):
    make("f")
    (tmp_path / "shared.env").write_text("A=1")
    (project / "functions/f/variables.env").symlink_to(tmp_path / "shared.env")
    assert client.get("/api/projects/p/functions/f").json()["variables"]["text"] is None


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
    create_group(project, "test")
    group_file(project, "test").write_text("END=!")

    def run(**headers):
        r = client.post(f"{chain}/run", content="ciao", headers=headers)
        return r.text, r.headers["x-version"]

    assert run() == ("CIAO.", "draft, draft, draft")
    assert run(**{GROUP_HEADER: "test"}) == ("CIAO!.!", "draft, draft, draft")
    assert run(**{GROUP_HEADER: "test", VERSIONS_HEADER: "upper=0001"}) == ("CIAO.", "0001, draft, 0001")
    e = error(client.post(f"{chain}/run", headers={VERSIONS_HEADER: "last=0009"}), 404)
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


def test_dashboard(client, make, data, project):
    base = int(time.time()) - 10_000  # older calls are deleted
    make("f")
    make("g")
    (project / "chains").mkdir()
    (project / "chains/c.yaml").write_text("steps: [{function: f}]")
    calls = [("f", "0001", 100, 10, 200), ("f", "0001", 150, 30, 500), ("f", "0002", 250, 20, 404), ("f", "draft", 260, 9999, 500),
             ("g", "0001", 299, 40, 200), ("g", "0001", 5000, 40, 200), ("g", "0001", 99, 7, 200),
             ("chains/c", "0001", 120, 500, 200), ("deleted", "0001", 120, 1, 500), ("chains/old", "0001", 120, 1, 500)]  # fmt: skip
    log = CallLog(data / "calls.db")
    for number, (name, version, start, duration, status) in enumerate(calls):
        log.add(str(number), name, version, base + start, Outcome(status, None, {}, b"", None, "", duration))

    r = client.get(f"/api/projects/p/dashboard?edge={base + 100}&edge={base + 200}&edge={base + 300}").json()
    assert r["functions"] == [
        {"name": "f", "calls": 3, "errors": 2, "typical": 20, "slow": 30, "last": base + 250},
        {"name": "g", "calls": 2, "errors": 0, "typical": 40, "slow": 40, "last": base + 5000},
    ]
    assert r["chains"] == [{"name": "chains/c", "calls": 1, "errors": 0, "typical": 500, "slow": 500, "last": base + 120}]
    assert r["totals"] == {"calls": 5, "errors": 2, "typical": 30}
    assert r["timeline"] == [{"calls": 2, "errors": 1}, {"calls": 2, "errors": 1}, {"calls": 1, "errors": 0}]

    r = client.get(f"/api/projects/p/dashboard?edge={base + 100}&edge={base + 200}&tests=1").json()
    assert (r["totals"]["calls"], r["functions"][0]["slow"]) == (6, 9999)
    assert client.get(f"/api/projects/p/dashboard?edge={base + 9999}").json() == {
        "totals": {"calls": 0, "errors": 0, "typical": None}, "functions": [], "chains": [], "timeline": [{"calls": 0, "errors": 0}],
    }  # fmt: skip


@pytest.mark.parametrize("query", ["", "?edge=x", "?edge=2&edge=1", "?edge=nan", "?" + "&".join(f"edge={n}" for n in range(101))])
def test_dashboard_with_wrong_edges(client, query):
    assert "edge" in error(client.get(f"/api/projects/p/dashboard{query}"), 400)["message"]


def test_slow_calls_ignore_the_rare_ones(client, make, data):
    make("f")
    log = CallLog(data / "calls.db")
    for number in range(100):
        log.add(str(number), "f", "0001", time.time(), Outcome(200, None, {}, b"", None, "", number + 1))
    [f] = client.get("/api/projects/p/dashboard?edge=1").json()["functions"]
    assert (f["typical"], f["slow"]) == (50, 95)
