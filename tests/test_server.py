import asyncio
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

import httpx2
import pytest
from starlette.testclient import TestClient

from litefunc import drafts
from litefunc.deployments import activate, active_release, create_deployment, problems
from litefunc.executor import Outcome
from litefunc.functions import EngineError, publish
from litefunc.call_log import CallLog
from litefunc.projects import create_group, group_file
from litefunc.server import create_app

BASE = "http://localhost:8080"
SUM = "def handler(event, context):\n    d = event.json()\n    return d['a'] + d['b']\n"
ECHO = """
def handler(event, context):
    return {"method": event.method, "path": event.path, "params": event.params,
            "file": {k: [f.name, f.path, open(f.path).read()] for k, f in event.files.items()}}
"""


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
    assert set(content) - {"deployment", "function"} == {"code", "message", "call"}
    return content


def test_health(client):
    r = client.get("/health")
    assert (r.status_code, r.json()) == (200, {"ok": True})


def test_sum_and_call_log(client, deploy, data):
    deploy("sum", SUM)
    r = client.post("/d/sum", json={"a": 2, "b": 3})
    assert (r.status_code, r.text, r.headers["x-version"]) == (200, "5", "0001")
    row = CallLog(data / "calls.db").recent()[0]
    assert (row["id"], row["function"], row["version"], row["status"], row["error"]) == (
        r.headers["x-call-id"], "sum", "0001", 200, None,
    )  # fmt: skip


def test_new_version_applies_at_once(client, deploy):
    deploy("f", "def handler(event, context): return 1")
    assert client.get("/d/f").text == "1"
    deploy("f", "def handler(event, context): return 2")
    r = client.get("/d/f")
    assert (r.text, r.headers["x-version"]) == ("2", "0002")


@pytest.mark.parametrize("url, path", [("/d/f", ""), ("/d/f/", "/"), ("/d/f/a/b", "/a/b"), ("/d/f/citt%C3%A0", "/città")])
def test_path(client, deploy, url, path):
    deploy("f", ECHO)
    assert client.get(url).json()["path"] == path


def test_params(client, deploy):
    deploy("f", ECHO)
    assert client.get("/d/f?name=Nicol%C3%B2&empty=").json()["params"] == {"name": "Nicolò", "empty": ""}
    assert client.get("/d/f?a=1&a=2&a=3").json()["params"] == {"a": ["1", "2", "3"]}
    assert client.post("/d/f?a=1", data={"a": "2", "b": "è"}).json()["params"] == {"a": ["1", "2"], "b": "è"}


def test_json_sent_by_curl_without_type(client, deploy):
    deploy("sum", SUM)
    r = client.post("/d/sum", content=b'{"a": 2, "b": 3}', headers={"content-type": "application/x-www-form-urlencoded"})
    assert r.text == "5"


def test_form_with_file(client, deploy):
    deploy("f", ECHO)
    r = client.post("/d/f", data={"field": "x" * 2_000_000}, files={"doc": ("../../x", b"content")}).json()
    name, path, content = r["file"]["doc"]
    assert (name, content, len(r["params"]["field"])) == ("../../x", "content", 2_000_000)
    assert path.startswith(str(client.exchanges.resolve())) and ".." not in path


def test_malformed_form(client, deploy):
    deploy("f", ECHO)
    error(client.post("/d/f", content=b"x", headers={"content-type": "multipart/form-data"}), 400)
    error(client.post("/d/f", content=b"x", headers={"content-type": "multipart/form-data; boundary=a"}), 400)


def test_not_found_says_why(client, deploy, data, make):
    deploy("f", "def handler(e, c): return 1")
    make("never-published")
    create_deployment(data, "p", "idle", {"functions": {"f": "0001"}, "chains": {}, "variables": None})
    for url, word in {
        "/f": "deployment «f» non esiste", "/idle/f": "nessuna versione attiva", "/d/g": "«g»", "/d/never-published": "«never-published»",
        "/d": "indirizzo", "/d/": "indirizzo", "/chains/c": "«chains»", "/api": "«api»", "/..%2F..%2Fx": "«..»",
    }.items():  # fmt: skip
        assert word in error(client.get(url), 404)["message"], url


def test_publishing_and_saving_change_no_deployment(client, deploy, make, project, write_chain):
    write_chain("c", "f")
    deploy("f", "def handler(e, c): return 'old'")
    make("f", "def handler(e, c): return 'new'")
    publish(project, "f")
    write_chain("c", "f", "f")
    r = client.post("/d/c")
    assert (client.get("/d/f").text, r.text, r.headers["x-version"], r.headers["x-deployment"]) == ("old", "old", "0001", "d/0001")


def test_same_function_in_two_projects(client, make, project, data):
    make("f", "def handler(e, c): return c.env['WHO']")
    publish(project, "f")
    shutil.copytree(project, data / "projects/q")
    for name in ("p", "q"):
        create_group(data / "projects" / name, "v")
        group_file(data / "projects" / name, "v").write_text(f"WHO={name}")
        create_deployment(data, name, f"in-{name}", {"functions": {"f": "0001"}, "chains": {}, "variables": "v"})
        activate(data, f"in-{name}", "0001")
    assert (client.get("/in-p/f").text, client.get("/in-q/f").text) == ("p", "q")
    log = CallLog(data / "calls.db")
    assert [(r["project"], r["deployment"], r["deployment_version"], r["test"]) for r in log.recent("f")] == [
        ("q", "in-q", "0001", 0), ("p", "in-p", "0001", 0),
    ]  # fmt: skip
    assert [len(log.recent("f", project=p)) for p in ("p", "q", "r")] == [1, 1, 0]


@pytest.mark.parametrize("missing", ["functions/f/versions/0001", "variables/v.env"])
def test_missing_piece_of_a_deployment(client, deploy, project, missing):
    create_group(project, "v")
    deploy("f", "def handler(e, c): return 1")
    (project / missing).rename(project / "gone")  # by hand
    e = error(client.get("/d/f"), 500)
    assert (e["deployment"], e["function"]) == ("d", "f")


def test_method_not_allowed(client, deploy):
    deploy("f", ECHO)
    r = client.delete("/d/f")
    assert error(r, 405)["function"] == "f"
    assert (r.headers["allow"], r.headers["x-version"]) == ("GET, POST", "0001")


def test_methods_chosen_by_the_function(client, deploy):
    deploy("f", ECHO, "methods: [PATCH]")
    assert client.patch("/d/f").json()["method"] == "PATCH"
    error(client.get("/d/f"), 405)


def test_request_too_large(client, deploy):
    deploy("f", ECHO, "max_request: 1")
    error(client.post("/d/f", content=b"x" * (2 << 20)), 413)
    # a generator is sent without Content-Length
    error(client.post("/d/f", content=(b"x" * 10_240 for _ in range(200))), 413)
    assert client.post("/d/f", content=b"x" * (1 << 20)).status_code == 200


def test_function_errors(client, deploy, data):
    deploy("f", "def handler(event, context):\n    print('clue')\n    return 1 / 0\n")
    e = error(client.get("/d/f"), 500)
    assert e["message"] == "ZeroDivisionError: division by zero (handler.py, riga 3)" and e["function"] == "f"
    row = CallLog(data / "calls.db").recent("f")[0]
    assert (row["id"], row["status"], row["error"]) == (e["call"], 500, e["message"])
    assert "log" not in row and "clue" in CallLog(data / "calls.db").get(row["id"])["log"]
    deploy("g", SUM)
    error(client.post("/d/g", content=b"{"), 422)


def test_variables_of_the_group(client, deploy, project):
    create_group(project, "v")
    deploy("f", "def handler(event, context): return context.env['KEY']")
    file = group_file(project, "v")
    file.write_text("KEY=value")
    assert client.get("/d/f").text == "value"
    file.write_text("broken")
    assert "riga 1" in error(client.get("/d/f"), 500)["message"]


def test_response_and_headers(client, deploy):
    deploy("f", """
        from litefunc import Response
        def handler(event, context):
            return Response("<a/>", "application/xml", 201, {"X-Test": "1", "Content-Length": "99"})
    """)
    r = client.get("/d/f")
    assert (r.status_code, r.text, r.headers["content-type"], r.headers["x-test"]) == (201, "<a/>", "application/xml", "1")
    assert r.headers["content-length"] == "4"


def test_content_type_in_headers_is_not_duplicated(client, deploy):
    deploy("f", """
        from litefunc import Response
        def handler(event, context): return Response("a", headers={"Content-Type": "text/csv"})
    """)
    assert client.get("/d/f").headers.get_list("content-type") == ["text/csv"]


@pytest.mark.parametrize("value", ["a\\r\\nX-Altro: b", "€"])
def test_invalid_header(client, deploy, value):
    deploy("f", f"""
        from litefunc import Response
        def handler(event, context): return Response("a", headers={{"X-A": "{value}"}})
    """)
    assert "X-A".lower() in error(client.get("/d/f"), 500)["message"].lower()


def test_spaces_around_a_header(client, deploy):
    # a real server would close the connection without responding
    deploy("f", """
        from litefunc import Response
        def handler(event, context): return Response("a", headers={"X-A": " b "})
    """)
    assert client.get("/d/f").headers.raw.count((b"x-a", b"b")) == 1


def test_204_has_no_body(client, deploy):
    deploy("f", "from litefunc import Response\ndef handler(event, context): return Response('x', status=204)")
    r = client.get("/d/f")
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
    r = client.get("/d/f", headers=headers)
    assert r.status_code == status
    if status == 403:
        error(r, 403)


def test_content_stays_out_of_the_log_and_folders_are_deleted(client, deploy, data):
    deploy("ok", "def handler(event, context): return event.text")
    deploy("broken", "def handler(event, context): raise ValueError('no')")
    deploy("slow", "import time\ndef handler(event, context): time.sleep(60)", "timeout: 1")
    statuses = [client.post(f"/d/{f}?q=topsecret", content="topsecret").status_code for f in ("ok", "broken", "slow")]
    assert statuses == [200, 500, 504]
    assert list(client.exchanges.iterdir()) == []
    assert len(CallLog(data / "calls.db").recent()) == 3
    assert b"topsecret" not in (data / "calls.db").read_bytes()


ABOUT = """
def handler(event, context):
    return [context.call, context.function, context.version, context.deployment, context.test, context.attempt, context.schedule]
"""
RETRY = "retry: {attempts: 2, wait: 0}"


def test_a_function_knows_its_call(client, deploy):
    deploy("f", ABOUT)
    r = client.get("/d/f")
    assert r.json() == [r.headers["x-call-id"], "f", "0001", "d", False, 1, None]


def test_retry_until_it_works(client, deploy, data, flaky):
    deploy("f", flaky(2), RETRY)
    r = client.get("/d/f")
    assert (r.status_code, r.text) == (200, "3")
    rows = CallLog(data / "calls.db").recent()
    assert [(row["attempt"], row["status"]) for row in rows] == [(3, 200), (2, 500), (1, 500)]
    assert rows[0]["id"] == r.headers["x-call-id"] and len({row["id"] for row in rows}) == 3


@pytest.mark.parametrize("failure, status, runs", [
    ("raise RuntimeError('no')", 500, 3), ("import time; time.sleep(9)", 504, 3), ("import os; os._exit(1)", 500, 3),
    ("raise InvalidData('no')", 422, 1), ("return Response('no', status=500)", 500, 1), ("event.param('missing')", 422, 1),
    ("from litefunc import Failure; raise Failure('no', 502)", 502, 3),
    ("from litefunc import Failure; raise Failure('no', 404)", 404, 1),
])  # fmt: skip
def test_what_is_retried(client, deploy, data, flaky, failure, status, runs):
    deploy("f", flaky(9, failure), RETRY + "\ntimeout: 1")
    r = client.get("/d/f")
    assert r.status_code == status and flaky.count() == runs
    assert CallLog(data / "calls.db").recent()[0]["id"] == r.headers["x-call-id"]  # the caller gets the one of the last attempt


BLANK_FORM = (
    b'--X\r\nContent-Disposition: form-data; name="n"\r\n\r\n\r\n'
    b'--X\r\nContent-Disposition: form-data; name="doc"; filename=""\r\nContent-Type: application/octet-stream\r\n\r\n\r\n--X--\r\n'
)


def test_form_left_blank(client, deploy):
    deploy("n", "def handler(event, context): return event.param('n', int, 1)")
    deploy("doc", "def handler(event, context): return event.file('doc').name")
    send = {"content": BLANK_FORM, "headers": {"content-type": "multipart/form-data; boundary=X"}}
    assert client.post("/d/n", **send).text == "1"
    assert "manca il file" in error(client.post("/d/doc", **send), 422)["message"]


def test_templates_check_what_they_receive(client, project, deploy):
    for name in ("json", "file"):
        drafts.create(project, name, name)
        publish(project, name)
    deploy()
    assert client.post("/d/json", json={"name": "Anna"}).json() == {"message": "Ciao Anna!"}
    assert "«name»" in error(client.post("/d/json", json={"name": 5}), 422)["message"]
    assert client.post("/d/file", files={"file": ("a.txt", b"abc")}).json()["bytes"] == 3
    assert "«file»" in error(client.post("/d/file"), 422)["message"]


def test_site_template_is_retried(client, project, deploy, data):
    drafts.create(project, "site", "site")
    draft = project / "functions/site/draft"
    code = (draft / "handler.py").read_text()
    (draft / "handler.py").write_text(code.replace("https://pypi.org/pypi/pip/json", "http://127.0.0.1:1/"))
    (draft / "function.yaml").write_text(RETRY)
    publish(project, "site")
    deploy()
    assert "il sito non risponde" in error(client.get("/d/site"), 502)["message"]
    assert [row["attempt"] for row in CallLog(data / "calls.db").recent()] == [3, 2, 1]


def test_every_attempt_gets_the_original_request(client, deploy, tmp_path):
    seen = tmp_path / "seen"
    deploy("f", f"""
import os, tempfile
def handler(event, context):
    f = event.files["doc"]
    with open({str(seen)!r}, "a") as log:
        log.write(open(f.path).read() + event.params["a"] + str(len(event.body)) + str(os.listdir(tempfile.gettempdir())) + ";")
    open(os.path.join(tempfile.gettempdir(), "left"), "w").close()
    os.remove(f.path)
    1 / 0
""", RETRY)  # fmt: skip
    r = client.post("/d/f", data={"a": "1"}, files={"doc": ("x", b"content")})
    assert "ZeroDivisionError" in error(r, 500)["message"]
    first, *others = seen.read_text().split(";")[:-1]
    assert first.startswith("content1") and first.endswith("[]") and others == [first, first]
    assert list(client.exchanges.iterdir()) == []


def test_attempts_share_the_call(client, deploy, tmp_path):
    seen = tmp_path / "seen"
    deploy("f", f"""
def handler(event, context):
    with open({str(seen)!r}, "a") as f:
        print(context.attempt, context.call, file=f)
    if context.attempt < 3:
        1 / 0
""", RETRY)  # fmt: skip
    call = client.get("/d/f").headers["x-call-id"]
    assert seen.read_text() == f"1 {call}\n2 {call}\n3 {call}\n"


def test_scheduled_function_has_no_address(client, deploy, write_chain, data):
    write_chain("c", "report")
    deploy("report", ECHO, "methods: [GET]\nschedule: { timezone: UTC, times: [{ cron: '0 7 * * *', params: { a: 1 } }] }")
    for r in (client.get("/d/report"), client.post("/d/report")):
        assert "orario" in error(r, 404)["message"]
    assert client.post("/d/c").status_code == 200
    assert CallLog(data / "calls.db").recent()[0]["schedule"] is None


def test_library_that_cannot_be_installed_is_not_retried(client, deploy, make, project, data):
    deploy("f", yaml=RETRY)
    version = project / "functions/f/versions/0001"
    version.chmod(0o755)
    (version / "requirements.txt").chmod(0o644)
    (version / "requirements.txt").write_text("--no-index\nmissing==1.0\n")
    error(client.get("/d/f"), 500)
    assert len(CallLog(data / "calls.db").recent()) == 1


def test_waiting_does_not_take_a_place(deploy, data, environments, flaky):
    deploy("retried", flaky(1), "retry: {attempts: 1, wait: 1}")
    deploy("f")
    app = create_app(data, environments, concurrent=1)
    together(app, "/d/f")  # the environment is ready: only the wait counts
    assert together(app, "/d/retried", "/d/f") == [("/d/f", 200), ("/d/retried", 200)]
    assert flaky.count() == 2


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
    assert sorted(s for _, s in together(app, "/d/f", "/d/f", "/d/f")) == [204, 204, 503]
    assert together(app, "/d/f") == [("/d/f", 204)]  # the slots are free again


def test_waiting_for_a_new_attempt_keeps_no_place(deploy, data, environments, flaky):
    deploy("broken", flaky(1), "retry: {attempts: 1, wait: 1.5}")
    deploy("f", "def handler(event, context): return 1")
    app = create_app(data, environments, concurrent=1, waiting=0)

    async def run_all():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE) as c:
            broken = asyncio.create_task(c.get("/d/broken"))
            while not CallLog(data / "calls.db").recent():  # the first attempt
                await asyncio.sleep(0.05)
            other = await c.get("/d/f")
            return other.status_code, broken.done(), (await broken).status_code

    assert asyncio.run(run_all()) == (200, False, 200)
    assert sorted(s for _, s in together(app, "/d/f", "/d/f")) == [200, 503]  # as many places as before


def test_a_waiting_caller_does_not_hold_up_the_stop(deploy, data, environments):
    """After ten seconds Docker kills the service: before then, the schedules must write that they were interrupted."""
    deploy("f", "def handler(event, context): 1 / 0", "retry: {attempts: 1, wait: 60}")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = os.environ | {"LITEFUNC_DATA": str(data), "LITEFUNC_ENVIRONMENTS": str(environments), "LITEFUNC_PORT": str(port)}
    service = subprocess.Popen([sys.executable, "-c", "from litefunc import main; main(['serve'])"], env=env, stderr=subprocess.DEVNULL)
    try:
        caller = None
        while not caller:
            assert service.poll() is None
            try:
                caller = socket.create_connection(("127.0.0.1", port))
            except OSError:
                time.sleep(0.05)
        with caller:
            caller.sendall(f"GET /d/f HTTP/1.1\r\nhost: localhost:{port}\r\n\r\n".encode())
            while not CallLog(data / "calls.db").recent():
                time.sleep(0.05)
            service.terminate()
            service.wait(8)
    finally:
        service.kill()
        service.wait()


def test_a_stuck_function_does_not_stop_the_others(deploy, data, environments):
    deploy("stuck", "def handler(event, context):\n    while True: pass", "timeout: 1")
    deploy("f", "def handler(event, context): return 1")
    assert together(create_app(data, environments), "/d/stuck", "/d/f") == [("/d/f", 200), ("/d/stuck", 504)]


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
    assert client.get("/d/f").text == "1"
    assert "registro" in capsys.readouterr().err


def test_older_call_log_gets_the_new_columns(tmp_path):
    with sqlite3.connect(tmp_path / "r.db") as db:
        db.execute("""CREATE TABLE calls (id TEXT PRIMARY KEY, function TEXT, version TEXT, start REAL,
                      duration_ms INTEGER, status INTEGER, error TEXT, log TEXT)""")
        db.execute("INSERT INTO calls VALUES ('old', 'f', '0001', ?, 5, 200, NULL, 'kept')", (time.time() - 60,))
    for id in ("a", "b"):  # the second time there is nothing left to add
        extra = {"schedule": 2, "attempt": 3} if id == "b" else {}
        CallLog(tmp_path / "r.db").add(
            id, "f", "0002", time.time(), Outcome(200, None, {}, b"", None, "", 7, 3, 4096), project="p", deployment="d", deployment_version="0001",
            test=id == "b", **extra,
        )  # fmt: skip
    call_log = CallLog(tmp_path / "r.db")
    assert [(r["id"], r["cpu_ms"], r["memory"]) for r in call_log.recent()] == [("b", 3, 4096), ("a", 3, 4096), ("old", None, None)]
    assert call_log.get("old")["log"] == "kept" and call_log.get("a")["duration_ms"] == 7
    assert [(r["project"], r["deployment"], r["deployment_version"], r["test"]) for r in call_log.recent()] == [
        ("p", "d", "0001", 1), ("p", "d", "0001", 0), (None, None, None, 0),
    ]  # fmt: skip
    assert [(r["schedule"], r["attempt"]) for r in call_log.recent()] == [(2, 3), (None, 1), (None, 1)]
    assert [r["id"] for r in call_log.recent(project="p")] == ["b", "a"]  # the older calls belong to no project
    assert [r["id"] for r in call_log.recent(project="p", deployment="d")] == ["a"]  # only the real ones
    assert [r["id"] for r in call_log.all("f", project="p")] == ["a", "b"]


def written(path, content):
    """Damages a file by hand, even a read-only one."""

    def damage(project):
        (project / path).chmod(0o644)
        (project / path).write_bytes(content)

    return damage


@pytest.mark.parametrize("damage, where", [
    (lambda project: shutil.rmtree(project / "functions/f"), "names"),
    (lambda project: shutil.rmtree(project / "functions/f/versions/0001"), "names"),
    (written("functions/f/versions/0001/function.yaml", b"timeout: ["), "names"),
    (lambda project: (project / "variables/v.env").unlink(), "variables"),
    (written("variables/v.env", b"secret-without-equals"), "variables"),
    (written("variables/v.env", b"A=secret\xff"), "variables"),
    (lambda project: (project / "variables/v.env").chmod(0), "variables"),
    (lambda project: (project / "functions/f/versions/0001/function.yaml").chmod(0), "names"),
])  # fmt: skip
def test_problems_are_those_of_a_real_call(client, data, project, deploy, write_chain, damage, where):
    create_group(project, "v")
    deploy("g")
    write_chain("c", "g", "f")  # it needs both
    deploy("f")
    release = active_release(data, "d")
    assert problems(data, release) == {"variables": None, "names": {}} and client.get("/d/f").status_code == 200
    damage(project)
    found = problems(data, release)
    assert client.get("/d/f").status_code == client.post("/d/c").status_code == 500
    assert found[where] and "secret" not in str(found) and str(project) not in str(found)
    if where == "names":
        assert set(found["names"]) == {"f", "c"} and client.get("/d/g").status_code == 200
    with pytest.raises(EngineError) as e:
        activate(data, "d", release.version)
    assert e.value.code == 422
