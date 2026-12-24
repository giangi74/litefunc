import asyncio
import sqlite3
import tempfile
import time

import httpx2
import pytest
from starlette.testclient import TestClient

from openlambda.executor import Outcome
from openlambda.functions import publish
from openlambda.call_log import CallLog
from openlambda.server import create_app

BASE = "http://localhost:8080"
SUM = "def handler(event, context):\n    d = event.json()\n    return d['a'] + d['b']\n"
ECHO = """
def handler(event, context):
    return {"method": event.method, "path": event.path, "params": event.params,
            "file": {k: [f.name, f.path, open(f.path).read()] for k, f in event.files.items()}}
"""


@pytest.fixture
def deploy(make, data):
    """Creates and publishes a function."""

    def _deploy(name, code, yaml=""):
        make(name, code, yaml)
        publish(data, name)

    return _deploy


@pytest.fixture
def client(data, environments, tmp_path, monkeypatch):
    exchanges = tmp_path / "exchanges"
    exchanges.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(exchanges))
    with TestClient(create_app(data, environments), base_url=BASE) as c:
        c.exchanges = exchanges
        yield c


def error(response, code):
    """Checks the shape of the error and returns its content."""
    assert response.status_code == code, response.text
    content = response.json()["error"]
    assert content["code"] == code and content["message"]
    assert content["call"] == response.headers["x-call-id"]
    assert set(content) == {"code", "message", "function", "call"}
    return content


def test_health(client):
    r = client.get("/health")
    assert (r.status_code, r.json()) == (200, {"ok": True})


def test_sum_and_call_log(client, deploy, data):
    deploy("sum", SUM)
    r = client.post("/sum", json={"a": 2, "b": 3})
    assert (r.status_code, r.text, r.headers["x-version"]) == (200, "5", "0001")
    row = CallLog(data / "calls.db").recent()[0]
    assert (row["id"], row["function"], row["version"], row["status"], row["error"]) == (
        r.headers["x-call-id"], "sum", "0001", 200, None,
    )  # fmt: skip


def test_new_version_applies_at_once(client, deploy):
    deploy("f", "def handler(event, context): return 1")
    assert client.get("/f").text == "1"
    deploy("f", "def handler(event, context): return 2")
    r = client.get("/f")
    assert (r.text, r.headers["x-version"]) == ("2", "0002")


@pytest.mark.parametrize("url, path", [("/f", ""), ("/f/", "/"), ("/f/a/b", "/a/b"), ("/f/citt%C3%A0", "/città")])
def test_path(client, deploy, url, path):
    deploy("f", ECHO)
    assert client.get(url).json()["path"] == path


def test_params(client, deploy):
    deploy("f", ECHO)
    assert client.get("/f?name=Nicol%C3%B2&empty=").json()["params"] == {"name": "Nicolò", "empty": ""}
    assert client.get("/f?a=1&a=2&a=3").json()["params"] == {"a": ["1", "2", "3"]}
    assert client.post("/f?a=1", data={"a": "2", "b": "è"}).json()["params"] == {"a": ["1", "2"], "b": "è"}


def test_json_sent_by_curl_without_type(client, deploy):
    deploy("sum", SUM)
    r = client.post("/sum", content=b'{"a": 2, "b": 3}', headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.text == "5"


def test_form_with_file(client, deploy):
    deploy("f", ECHO)
    r = client.post("/f", data={"field": "x" * 2_000_000}, files={"doc": ("../../x", b"content")}).json()
    name, path, content = r["file"]["doc"]
    assert (name, content, len(r["params"]["field"])) == ("../../x", "content", 2_000_000)
    assert path.startswith(str(client.exchanges.resolve())) and ".." not in path


def test_malformed_form(client, deploy):
    deploy("f", ECHO)
    error(client.post("/f", content=b"x", headers={"content-type": "multipart/form-data"}), 400)
    error(client.post("/f", content=b"x", headers={"content-type": "multipart/form-data; boundary=a"}), 400)


def test_not_found(client, make):
    make("never-published")
    for url in ("/missing", "/never-published", "/api", "/..%2Fx"):
        error(client.get(url), 404)


def test_method_not_allowed(client, deploy):
    deploy("f", ECHO)
    r = client.delete("/f")
    assert error(r, 405)["function"] == "f"
    assert (r.headers["allow"], r.headers["x-version"]) == ("GET, POST", "0001")


def test_methods_chosen_by_the_function(client, deploy):
    deploy("f", ECHO, "methods: [PATCH]")
    assert client.patch("/f").json()["method"] == "PATCH"
    error(client.get("/f"), 405)


def test_request_too_large(client, deploy):
    deploy("f", ECHO, "max_request: 1")
    error(client.post("/f", content=b"x" * (2 << 20)), 413)
    # a generator is sent without Content-Length
    error(client.post("/f", content=(b"x" * 10_240 for _ in range(200))), 413)
    assert client.post("/f", content=b"x" * (1 << 20)).status_code == 200


def test_function_errors(client, deploy, data):
    deploy("f", "def handler(event, context):\n    print('clue')\n    return 1 / 0\n")
    e = error(client.get("/f"), 500)
    assert e["message"] == "ZeroDivisionError: division by zero (handler.py, riga 3)" and e["function"] == "f"
    row = CallLog(data / "calls.db").recent("f")[0]
    assert (row["id"], row["status"], row["error"]) == (e["call"], 500, e["message"])
    assert "log" not in row and "clue" in CallLog(data / "calls.db").get(row["id"])["log"]
    deploy("g", SUM)
    error(client.post("/g", content=b"{"), 422)


def test_variables_env(client, deploy, data):
    deploy("f", "def handler(event, context): return context.env['KEY']")
    file = data / "functions/f/variables.env"
    file.write_text("KEY=value")
    assert client.get("/f").text == "value"
    file.write_text("broken")
    assert "variables.env, riga 1" in error(client.get("/f"), 500)["message"]


def test_response_and_headers(client, deploy):
    deploy("f", """
        from openlambda import Response
        def handler(event, context):
            return Response("<a/>", "application/xml", 201, {"X-Test": "1", "Content-Length": "99"})
    """)
    r = client.get("/f")
    assert (r.status_code, r.text, r.headers["content-type"], r.headers["x-test"]) == (201, "<a/>", "application/xml", "1")
    assert r.headers["content-length"] == "4"


def test_content_type_in_headers_is_not_duplicated(client, deploy):
    deploy("f", """
        from openlambda import Response
        def handler(event, context): return Response("a", headers={"Content-Type": "text/csv"})
    """)
    assert client.get("/f").headers.get_list("content-type") == ["text/csv"]


@pytest.mark.parametrize("value", ["a\\r\\nX-Altro: b", "€"])
def test_invalid_header(client, deploy, value):
    deploy("f", f"""
        from openlambda import Response
        def handler(event, context): return Response("a", headers={{"X-A": "{value}"}})
    """)
    assert "X-A".lower() in error(client.get("/f"), 500)["message"].lower()


def test_spaces_around_a_header(client, deploy):
    # a real server would close the connection without responding
    deploy("f", """
        from openlambda import Response
        def handler(event, context): return Response("a", headers={"X-A": " b "})
    """)
    assert client.get("/f").headers.raw.count((b"x-a", b"b")) == 1


def test_204_has_no_body(client, deploy):
    deploy("f", "from openlambda import Response\ndef handler(event, context): return Response('x', status=204)")
    r = client.get("/f")
    assert (r.status_code, r.content) == (204, b"")


@pytest.mark.parametrize(
    "headers, status",
    [
        ({}, 200),
        ({"origin": BASE}, 200),
        ({"sec-fetch-site": "same-origin"}, 200),
        ({"sec-fetch-site": "none"}, 200),
        ({"host": "127.0.0.1:8080"}, 200),
        ({"host": "[::1]:8080"}, 200),
        ({"origin": "http://altro.it"}, 403),
        ({"origin": "null"}, 403),
        ({"origin": "http://localhost:3000"}, 403),
        ({"sec-fetch-site": "cross-site"}, 403),
        ({"sec-fetch-site": "same-site"}, 403),
        ({"host": "altro.it"}, 403),
        ({"host": "localhost.altro.it:8080"}, 403),
        ({"host": "["}, 403),
    ],
)
def test_external_sites(client, deploy, headers, status):
    deploy("f", "def handler(event, context): return 1")
    r = client.get("/f", headers=headers)
    assert r.status_code == status
    if status == 403:
        error(r, 403)


def test_content_stays_out_of_the_log_and_folders_are_deleted(client, deploy, data):
    deploy("ok", "def handler(event, context): return event.text")
    deploy("broken", "def handler(event, context): raise ValueError('no')")
    deploy("slow", "import time\ndef handler(event, context): time.sleep(60)", "timeout: 1")
    statuses = [client.post(f"/{f}?q=topsecret", content="topsecret").status_code for f in ("ok", "broken", "slow")]
    assert statuses == [200, 500, 504]
    assert list(client.exchanges.iterdir()) == []
    assert len(CallLog(data / "calls.db").recent()) == 3
    assert b"topsecret" not in (data / "calls.db").read_bytes()


def together(app, *paths):
    """Simultaneous calls: returns statuses in order of arrival."""

    async def run_all():
        arrivals = []
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE) as c:

            async def one(p):
                r = await c.get(p)
                arrivals.append((p, r.status_code))

            await asyncio.gather(*(one(p) for p in paths))
        return arrivals

    return asyncio.run(run_all())


def test_too_many_calls(deploy, data, environments):
    deploy("f", "import time\ndef handler(event, context): time.sleep(0.5)", "")
    app = create_app(data, environments, concurrent=1, waiting=1)
    assert sorted(s for _, s in together(app, "/f", "/f", "/f")) == [204, 204, 503]
    assert together(app, "/f") == [("/f", 204)]  # the slots are free again


def test_a_stuck_function_does_not_stop_the_others(deploy, data, environments):
    deploy("stuck", "def handler(event, context):\n    while True: pass", "timeout: 1")
    deploy("f", "def handler(event, context): return 1")
    assert together(create_app(data, environments), "/stuck", "/f") == [("/f", 200), ("/stuck", 504)]


def test_call_log_keeps_thirty_days(tmp_path):
    call_log = CallLog(tmp_path / "r.db")
    outcome = Outcome(200, None, {}, b"", None, "log", 5)
    call_log.add("old", "f", "0001", time.time() - 31 * 86400, outcome)
    call_log.add("newer", "f", "0001", time.time(), outcome)
    call_log.add("other", "g", "0001", time.time() + 1, outcome)
    assert [r["id"] for r in call_log.recent()] == ["other", "newer"]
    assert [r["id"] for r in call_log.recent("f")] == ["newer"]
    assert len(call_log.recent(limit=1)) == 1


def test_broken_call_log_does_not_change_the_response(client, deploy, data, capsys):
    deploy("f", "def handler(event, context): return 1")
    with sqlite3.connect(data / "calls.db") as db:
        db.execute("DROP TABLE calls")
    assert client.get("/f").text == "1"
    assert "registro" in capsys.readouterr().err


def test_older_call_log_gets_the_new_columns(tmp_path):
    with sqlite3.connect(tmp_path / "r.db") as db:
        db.execute("""CREATE TABLE calls (id TEXT PRIMARY KEY, function TEXT, version TEXT, start REAL,
                      duration_ms INTEGER, status INTEGER, error TEXT, log TEXT)""")
        db.execute("INSERT INTO calls VALUES ('old', 'f', '0001', ?, 5, 200, NULL, 'kept')", (time.time() - 60,))
    for id in ("a", "b"):  # the second time there is nothing left to add
        CallLog(tmp_path / "r.db").add(id, "f", "0002", time.time(), Outcome(200, None, {}, b"", None, "", 7, 3, 4096))
    call_log = CallLog(tmp_path / "r.db")
    assert [(r["id"], r["cpu_ms"], r["memory"]) for r in call_log.recent()] == [("b", 3, 4096), ("a", 3, 4096), ("old", None, None)]
    assert call_log.get("old")["log"] == "kept" and call_log.get("a")["duration_ms"] == 7
