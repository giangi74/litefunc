import asyncio
import hmac
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx2
import pytest
from conftest import Caller, call_token, create_app
from starlette.testclient import TestClient

from litefunc import drafts
from litefunc.deployments import activate, active_release, create_deployment, delete_deployment, problems
from litefunc.executor import Executor, Outcome
from litefunc.functions import EngineError, publish, read_settings
from litefunc.call_log import CallLog, Spool
from litefunc.projects import create_variables, variables_file
from litefunc.schedules import Retry
from litefunc.tokens import PERMISSIONS, TOKEN_HEADER, Tokens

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
    with Caller(create_app(data, environments), data, base_url=BASE) as c:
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
    assert (r.status_code, r.text, r.headers["x-version"]) == (200, "5", "1")
    row = CallLog(data / "calls.db").recent()[0]
    assert (row["id"], row["function"], row["version"], row["status"], row["error"]) == (
        r.headers["x-call-id"], "sum", "1", 200, None,
    )  # fmt: skip


def test_new_version_applies_at_once(client, deploy):
    deploy("f", "def handler(event, context): return 1")
    assert client.get("/d/f").text == "1"
    deploy("f", "def handler(event, context): return 2")
    r = client.get("/d/f")
    assert (r.text, r.headers["x-version"]) == ("2", "2")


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
    create_deployment(data, "p", "idle", {"functions": {"f": "1"}, "chains": {}, "variables": None})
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
    assert (client.get("/d/f").text, r.text, r.headers["x-version"], r.headers["x-deployment"]) == ("old", "old", "1", "d/1")


def test_same_function_in_two_projects(client, make, project, data):
    make("f", "def handler(e, c): return c.env['WHO']")
    publish(project, "f")
    shutil.copytree(project, data / "projects/q")
    for name in ("p", "q"):
        create_variables(data / "projects" / name, "v")
        variables_file(data / "projects" / name, "v").write_text(f"WHO={name}")
        create_deployment(data, name, f"in-{name}", {"functions": {"f": "1"}, "chains": {}, "variables": "v"})
        activate(data, f"in-{name}", "1")
    assert (client.get("/in-p/f").text, client.get("/in-q/f").text) == ("p", "q")
    log = CallLog(data / "calls.db")
    assert [(r["project"], r["deployment"], r["deployment_version"], r["test"]) for r in log.recent("f")] == [
        ("q", "in-q", "1", 0), ("p", "in-p", "1", 0),
    ]  # fmt: skip
    assert [len(log.recent("f", project=p)) for p in ("p", "q", "r")] == [1, 1, 0]


@pytest.mark.parametrize("missing", ["functions/f/versions/1", "variables/v.env"])
def test_missing_piece_of_a_deployment(client, deploy, project, missing):
    create_variables(project, "v")
    deploy("f", "def handler(e, c): return 1")
    (project / missing).rename(project / "gone")  # by hand
    e = error(client.get("/d/f"), 500)
    assert (e["deployment"], e["function"]) == ("d", "f")


def test_method_not_allowed(client, deploy):
    deploy("f", ECHO)
    r = client.delete("/d/f")
    assert error(r, 405)["function"] == "f"
    assert (r.headers["allow"], r.headers["x-version"]) == ("GET, POST", "1")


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


def test_variables_of_the_deployment(client, deploy, project):
    create_variables(project, "v")
    deploy("f", "def handler(event, context): return context.env['KEY']")
    file = variables_file(project, "v")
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
    "headers",
    [
        {},
        {"origin": BASE},
        {"sec-fetch-site": "same-origin"},
        {"sec-fetch-site": "none"},
        {"host": "127.0.0.1:8080"},
        {"host": "[::1]:8080"},
        {"origin": "http://altro.it"},
        {"origin": "null"},
        {"origin": "http://localhost:3000"},
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
        {"host": "altro.it"},
        {"host": "localhost.altro.it:8080"},
        {"host": "["},
    ],
)
def test_external_sites(client, deploy, headers):
    """What counts is the token, not where the call comes from."""
    deploy("f", "def handler(event, context): return 1")
    assert client.get("/d/f", headers=headers).status_code == 200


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
    assert r.json() == [r.headers["x-call-id"], "f", "1", "d", False, 1, None]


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


def test_templates_check_what_they_receive(client, data, project, deploy):
    for name in ("json", "file"):
        drafts.create(data, project, name, name)
        publish(project, name)
    deploy()
    assert client.post("/d/json", json={"name": "Anna"}).json() == {"message": "Ciao Anna!"}
    assert "«name»" in error(client.post("/d/json", json={"name": 5}), 422)["message"]
    assert client.post("/d/file", files={"file": ("a.txt", b"abc")}).json()["bytes"] == 3
    assert "«file»" in error(client.post("/d/file"), 422)["message"]


def test_site_template_is_retried(client, project, deploy, data):
    drafts.create(data, project, "site", "site")
    draft = project / "functions/site/draft"
    code = (draft / "handler.py").read_text()
    (draft / "handler.py").write_text(code.replace("https://pypi.org/pypi/pip/json", "http://127.0.0.1:1/"))
    (draft / "function.yaml").write_text(RETRY)
    publish(project, "site")
    deploy()
    assert "il sito non risponde" in error(client.get("/d/site"), 502)["message"]
    assert [row["attempt"] for row in CallLog(data / "calls.db").recent()] == [3, 2, 1]


def template(data, project, name, variables=""):
    drafts.create(data, project, name, name)
    (project / "variables").mkdir(exist_ok=True)
    (project / "variables/v.env").write_text(variables)
    return project / "functions" / name / "draft"


FAKE_SMTP = """
class SMTP:
    def __init__(self, host, port, timeout): self.lines = [f"{type(self).__name__} {host} {port}"]
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def starttls(self, context): self.lines.append("tls")
    def login(self, user, password): self.lines.append(f"login {user} {password}")
    def send_message(self, message): say("\\n".join([*self.lines, str(message)]))
class SMTP_SSL(SMTP):
    def __init__(self, host, port, timeout, context): super().__init__(host, port, timeout)
class SMTPException(OSError): pass
"""  # in the folder of the function, it takes the place of the real one


@pytest.mark.parametrize("port, start", [("", "SMTP smtp.test 587\ntls\nlogin me pw"), ("SMTP_PORT=465\n", "SMTP_SSL smtp.test 465\nlogin me pw")])
def test_email_template(client, data, project, deploy, outside, port, start):
    draft = template(data, project, "email", f"SMTP_HOST=smtp.test\n{port}SMTP_USER=me\nSMTP_PASSWORD=pw\nMAIL_FROM=me@a.test\n")
    (draft / "smtplib.py").write_text(f"{FAKE_SMTP}def say(text): {outside.ask('text')}\n")
    publish(project, "email")
    deploy()
    mail = {"to": "anna@b.test", "subject": "Ciao", "text": "Testo"}
    breaks = ({"subject": "a\nBcc: x@c.test"}, {"to": "anna@b.test\nBcc: x@c.test"}, {"to": "anna@b.test\n"}, {"subject": "Ciao\r\n"})
    for wrong in (*breaks, {"to": ""}, {"to": "anna"}):
        error(client.post("/d/email", json=mail | wrong), 422)
    error(client.post("/d/email", content=json.dumps(mail | {"subject": "\ud800"})), 422)  # not a character of UTF-8
    assert outside.messages == []
    assert client.post("/d/email", json=mail).json() == {"sent": "anna@b.test"}
    [sent] = outside.messages
    assert sent.startswith(start) and "To: anna@b.test" in sent and "From: me@a.test" in sent and "Testo" in sent


@pytest.mark.parametrize("secret, signed_with, status", [("pw", "pw", 200), ("pw", "no", 401), ("pw", None, 401), ("", "", 500), (None, "", 500)])
def test_webhook_template(client, data, project, deploy, secret, signed_with, status):
    template(data, project, "webhook", "WEBHOOK_SECRET=pw\n")
    publish(project, "webhook")
    deploy()
    # it does not go into service without its variable, which can still disappear by hand
    variables_file(project, "v").write_text("" if secret is None else f"WEBHOOK_SECRET={secret}\n")
    body = b'{"zen": "x"}'
    signature = "è".encode() if signed_with is None else b"sha256=" + hmac.new(signed_with.encode(), body, "sha256").hexdigest().encode()
    r = client.post("/d/webhook", content=body, headers={"x-hub-signature-256": signature})
    assert r.status_code == status and (status != 200 or r.json() == {"received": True})


def test_uptime_template(client, data, project):
    settings = read_settings(template(data, project, "uptime"))
    assert [time.cron for time in settings.schedule.times] == ["*/15 * * * *"] and settings.retry == Retry(2, 30)
    client.log_in()
    url = "/api/projects/p/functions/uptime/run"
    with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as site:  # it has no pages: it answers 501 to everything
        threading.Thread(target=site.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{site.server_port}/"
        assert f"({address}): HTTP Error 501" in error(client.get(url, params={"url": address}), 502)["message"]
        site.RequestHandlerClass = type("Page", (BaseHTTPRequestHandler,), {"do_GET": lambda self: self.send_response(200) or self.end_headers()})
        answer = client.get(url, params={"url": address}).json()
        assert answer.pop("ms") >= 0 and answer == {"url": address, "status": 200}
        site.shutdown()
    assert "il sito non risponde" in error(client.get(url, params={"url": "http://127.0.0.1:1/"}), 502)["message"]
    error(client.get(url, params={"url": "file:///etc/hosts"}), 422)


@pytest.mark.parametrize("content, rows", [
    ("nome,città\nAnna,Forlì\n".encode(), [{"nome": "Anna", "città": "Forlì"}]),
    ("nome;prezzo\r\nCaffè;2,5\r\n".encode("utf-8-sig"), [{"nome": "Caffè", "prezzo": "2,5"}]),
    ("nome;prezzo\r\nCaffè;2,5\r\n".encode("cp1252"), [{"nome": "Caffè", "prezzo": "2,5"}]),
    (b'a\tb\n"x\ny"\t2\n', [{"a": "x\ny", "b": "2"}]),
    (b"a,b\n1\n", [{"a": "1", "b": None}]),
    (b"", []),
    (b"Importo, IVA inclusa;Data\n10,5;oggi\n", [{"Importo, IVA inclusa": "10,5", "Data": "oggi"}]),
])  # fmt: skip
def test_csv_template(client, data, project, deploy, content, rows):
    template(data, project, "csv")
    publish(project, "csv")
    deploy()
    assert client.post("/d/csv", files={"file": ("a.csv", content)}).json() == rows
    assert error(client.post("/d/csv", files={"file": ("a.csv", b"a,b\n1,2\n1,2,3\n")}), 422)["message"].endswith(": 3")
    for not_csv in (b"PK\x03\x04\x14\x00\x06\x00", "a;b\n1;2\n".encode("utf-16")):  # an .xlsx, and the "Unicode text" of Excel
        error(client.post("/d/csv", files={"file": ("a.csv", not_csv)}), 422)


def test_api_template(client, data, project, deploy):
    template(data, project, "api")
    publish(project, "api")
    deploy()
    products = client.get("/d/api").json()
    assert list(products) == ["1", "2"] and client.get("/d/api/").json() == products
    assert client.get("/d/api/2").json() == client.get("/d/api/2/").json() == products["2"]
    order = client.post("/d/api/2/order", json={"quantity": 3})
    assert order.json() == {"product": products["2"]["name"], "quantity": 3, "total": 4.8}
    for wrong in ({"quantity": 0}, {"quantity": "3"}, {}):
        error(client.post("/d/api/2/order", json=wrong), 422)
    for method, path in (("GET", "/3"), ("GET", "/2/order"), ("GET", "/2/x"), ("POST", ""), ("POST", "/2"), ("POST", "/3/order")):
        assert error(client.request(method, f"/d/api{path}", json={"quantity": 1}), 404)["message"].endswith(f": {method} {path or '/'}")
    error(client.delete("/d/api/2"), 405)
    tests = [json.loads(file.read_text()) for file in sorted((project / "functions/api/tests").iterdir())]  # they come with the template
    answers = [client.request(test["method"], f"/d/api{test['path']}", content=test.get("body")) for test in tests]
    assert [answer.json() for answer in answers] == [products, products["1"], {"product": products["1"]["name"], "quantity": 2, "total": 2.4}]
    assert sorted(file.name for file in (project / "functions/api/draft").iterdir()) == ["function.yaml", "handler.py", "requirements.txt"]


def test_form_template(client, data, project, deploy):
    template(data, project, "form")
    publish(project, "form")
    deploy()
    page = client.get("/d/form")
    assert page.headers["content-type"].startswith("text/html") and '<form method="post">' in page.text
    answer = client.post("/d/form", data={"name": "<script>x</script>", "message": "ciao"})
    assert answer.status_code == 200 and "<script>" not in answer.text and "&lt;script&gt;" in answer.text
    error(client.post("/d/form", data={"name": "Anna", "message": ""}), 422)


def test_every_attempt_gets_the_original_request(client, deploy, outside):
    said = 'open(f.path).read() + event.params["a"] + str(len(event.body)) + str("left" in os.listdir(tempfile.gettempdir()))'
    deploy("f", f"""
import os, tempfile
def handler(event, context):
    f = event.files["doc"]
    {outside.ask(said)}
    open(os.path.join(tempfile.gettempdir(), "left"), "w").close()
    os.remove(f.path)
    1 / 0
""", RETRY)  # fmt: skip
    r = client.post("/d/f", data={"a": "1"}, files={"doc": ("x", b"content")})
    assert "ZeroDivisionError" in error(r, 500)["message"]
    first, *others = outside.messages
    assert first.startswith("content1") and first.endswith("False") and others == [first, first]
    assert list(client.exchanges.iterdir()) == []


def test_what_an_attempt_leaves_running_cannot_touch_the_next(client, deploy, tmp_path):
    target = tmp_path / "secret.env"
    target.write_text("KEY=fake")
    # for 3 seconds puts a link in place of the body, wherever the first attempt found it
    left = f"""
import os, sys, time
end = time.time() + 3
while time.time() < end:
    try:
        if not os.path.islink(sys.argv[1]):
            os.remove(sys.argv[1])
            os.symlink({str(target)!r}, sys.argv[1])
    except OSError:
        pass
    time.sleep(0.01)
"""
    deploy("f", f"""
import os, subprocess, sys, time
def handler(event, context):
    body = os.path.join(sys.argv[1], "body")
    if context.attempt == 1:
        subprocess.Popen([sys.executable, "-c", {left!r}, body], start_new_session=True)
        while not os.path.islink(body):
            time.sleep(0.01)
        raise RuntimeError("no")
    time.sleep(0.3)
    return event.text
""", "retry: {attempts: 1, wait: 0.2}")
    r = client.post("/d/f", content=b"original")
    assert (r.status_code, r.text) == (200, "original")
    assert target.read_text() == "KEY=fake"


def test_attempts_share_the_call(client, deploy, outside):
    deploy("f", f"""
def handler(event, context):
    {outside.ask("f'{context.attempt} {context.call}'")}
    if context.attempt < 3:
        1 / 0
""", RETRY)  # fmt: skip
    call = client.get("/d/f").headers["x-call-id"]
    assert outside.messages == [f"1 {call}", f"2 {call}", f"3 {call}"]


def test_outside_the_schedules_there_is_no_period(client, deploy, outside):
    deploy("f", f"""
def handler(event, context):
    {outside.ask("f'{context.due} {context.previous} {context.last_attempt}'")}
    1 / 0
""", RETRY)  # fmt: skip
    client.get("/d/f")
    assert outside.messages == ["None None False", "None None False", "None None True"]


def test_scheduled_function_has_no_address(client, deploy, write_chain, data):
    write_chain("c", "report")
    deploy("report", ECHO, "methods: [GET]\nschedule: { timezone: UTC, times: [{ cron: '0 7 * * *', params: { a: 1 } }] }")
    for r in (client.get("/d/report"), client.post("/d/report")):
        assert "orario" in error(r, 404)["message"]
    assert client.post("/d/c").status_code == 200
    assert CallLog(data / "calls.db").recent()[0]["schedule"] is None


def test_library_that_cannot_be_installed_is_not_retried(client, deploy, make, project, data):
    deploy("f", yaml=RETRY)
    version = project / "functions/f/versions/1"
    version.chmod(0o755)
    (version / "requirements.txt").chmod(0o644)
    (version / "requirements.txt").write_text("--no-index\nmissing==1.0\n")
    error(client.get("/d/f"), 500)
    assert len(CallLog(data / "calls.db").recent()) == 1


def test_waiting_does_not_take_a_place(deploy, data, environments, flaky):
    deploy("retried", flaky(1), "retry: {attempts: 1, wait: 1}")
    deploy("f")
    app = create_app(data, environments, concurrent=1)
    together(app, data, "/d/f")  # the environment is ready: only the wait counts
    assert together(app, data, "/d/retried", "/d/f") == [("/d/f", 200), ("/d/retried", 200)]
    assert flaky.count() == 2


def together(app, data, *paths):
    """Simultaneous calls: returns statuses in order of arrival."""

    async def run_all():
        arrivals = []
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE, headers={TOKEN_HEADER: call_token(data)}) as c:

            async def one(p):
                r = await c.get(p)
                arrivals.append((p, r.status_code))

            await asyncio.gather(*(one(p) for p in paths))
        return arrivals

    return asyncio.run(run_all())


def test_too_many_calls(deploy, data, environments):
    deploy("f", "import time\ndef handler(event, context): time.sleep(0.5)", "")
    app = create_app(data, environments, concurrent=1, waiting=1)
    assert sorted(s for _, s in together(app, data, "/d/f", "/d/f", "/d/f")) == [204, 204, 503]
    assert together(app, data, "/d/f") == [("/d/f", 204)]  # the slots are free again


def test_a_busy_deployment_does_not_refuse_the_others(deploy, data, environments, outside):
    """Nor makes them wait: the last place is not for it."""
    outside.open.clear()
    deploy("slow", f"def handler(event, context):\n    {outside.ask("'here'")}")
    deploy("f", "def handler(event, context): return 1")
    create_deployment(data, "p", "other", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    activate(data, "other", "1")
    app = create_app(data, environments)

    async def scenario():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE, headers={TOKEN_HEADER: call_token(data)}) as c:
            await app.routes[-1].endpoint.tick()  # it counts the active deployments
            slow = [asyncio.create_task(c.get("/d/slow")) for _ in range(24)]
            while len(outside.messages) < 3 or not any(task.done() for task in slow):
                await asyncio.sleep(0.01)
            assert (await c.get("/other/f")).status_code == 200
            assert sum(task.done() for task in slow) == 1 and len(outside.messages) == 3
            outside.open.set()
            return sorted([(await task).status_code for task in slow])

    assert asyncio.run(asyncio.wait_for(scenario(), 20)) == [204] * 23 + [503]


def test_one_deployment_uses_every_place(deploy, data, environments, outside):
    outside.open.clear()
    deploy("slow", f"def handler(event, context):\n    {outside.ask("'here'")}")
    create_deployment(data, "p", "off", {"functions": {"slow": "1"}, "chains": {}, "variables": None})  # no version is active
    app = create_app(data, environments)

    async def scenario():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE, headers={TOKEN_HEADER: call_token(data)}) as c:
            await app.routes[-1].endpoint.tick()
            slow = [asyncio.create_task(c.get("/d/slow")) for _ in range(5)]
            while len(outside.messages) < 4:
                await asyncio.sleep(0.01)
            outside.open.set()
            return [(await task).status_code for task in slow]

    assert asyncio.run(asyncio.wait_for(scenario(), 20)) == [204] * 5


def test_a_disk_that_does_not_answer_leaves_the_places_as_they_are(deploy, data, environments, monkeypatch):
    deploy("f")
    create_deployment(data, "p", "other", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    activate(data, "other", "1")
    engine = create_app(data, environments).routes[-1].endpoint
    asyncio.run(engine.tick())
    assert engine.places.shared

    def broken(data):
        raise OSError(5, "Input/output error")

    with monkeypatch.context() as patch:
        patch.setattr("litefunc.deployments.deployment_names", broken)
        asyncio.run(engine.tick())
    assert engine.places.shared and engine.state_saved
    (data / "deployments/other/active").unlink()
    asyncio.run(engine.tick())
    assert not engine.places.shared


def test_waiting_for_a_new_attempt_keeps_no_place(deploy, data, environments, flaky):
    deploy("broken", flaky(1), "retry: {attempts: 1, wait: 1.5}")
    deploy("f", "def handler(event, context): return 1")
    app = create_app(data, environments, concurrent=1, waiting=0)

    async def run_all():
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app), base_url=BASE, headers={TOKEN_HEADER: call_token(data)}) as c:
            broken = asyncio.create_task(c.get("/d/broken"))
            while not CallLog(data / "calls.db").recent():  # the first attempt
                await asyncio.sleep(0.05)
            other = await c.get("/d/f")
            return other.status_code, broken.done(), (await broken).status_code

    assert asyncio.run(run_all()) == (200, False, 200)
    assert sorted(s for _, s in together(app, data, "/d/f", "/d/f")) == [200, 503]  # as many places as before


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
            caller.sendall(f"GET /d/f HTTP/1.1\r\nhost: localhost:{port}\r\n{TOKEN_HEADER}: {call_token(data)}\r\n\r\n".encode())
            while not list(data.glob("engines/main/calls/*")):  # the first attempt
                time.sleep(0.05)
            service.terminate()
            service.wait(8)
    finally:
        service.kill()
        service.wait()


def test_a_stuck_function_does_not_stop_the_others(deploy, data, environments):
    deploy("stuck", "def handler(event, context):\n    while True: pass", "timeout: 1")
    deploy("f", "def handler(event, context): return 1")
    assert together(create_app(data, environments), data, "/d/stuck", "/d/f") == [("/d/f", 200), ("/d/stuck", 504)]


def test_call_log_keeps_thirty_days(tmp_path):
    call_log = CallLog(tmp_path / "r.db")
    outcome = Outcome(200, None, {}, b"", None, "log", 5)
    call_log.add("old", "f", "1", time.time() - 31 * 86400, outcome)
    call_log.add("newer", "f", "1", time.time(), outcome)
    call_log.add("other", "g", "1", time.time() + 1, outcome)
    assert [r["id"] for r in call_log.recent()] == ["other", "newer"]
    assert [r["id"] for r in call_log.recent("f")] == ["newer"]
    assert len(call_log.recent(limit=1)) == 1


def test_the_rows_of_the_schedules_wait_for_the_disk(tmp_path, monkeypatch, capsys, log_takes):
    call_log, spool, clock = CallLog(tmp_path / "r.db"), Spool(tmp_path / "engines/main/calls"), [time.time()]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    begun = clock[0]

    def add(id, status, **launch):
        clock[0] += 60
        spool.add(id, "f", "1", clock[0] - 5, Outcome(status, None, {}, b"", None, "log of " + id, 5), **launch)

    def attempts():
        return len(capsys.readouterr().err.splitlines())

    log_takes(0)
    add("call", 200)
    add("failed", 500, schedule=1)
    assert attempts() == 2
    add("good", 200, schedule=1)
    assert attempts() == 0  # it goes behind
    spool.retry()
    assert attempts() == 1 and spool.refused_at == clock[0]
    log_takes(None)
    clock[0] += 600
    add("later", 200, schedule=1)
    assert call_log.recent() == []  # in their order
    spool.retry()
    spool.retry()  # once each
    assert attempts() == 0
    rows = [call_log.get(row["id"]) for row in call_log.recent()]
    assert [(row["id"], row["status"], row["log"]) for row in rows] == [("later", 200, "log of later"), ("good", 200, "log of good"), ("failed", 500, "log of failed")]
    assert [round(row["ended"] - begun) for row in rows] == [840, 180, 120] and [round(row["start"] - begun) for row in rows] == [835, 175, 115]


def test_not_too_many_rows_wait(tmp_path, log_takes):
    spool = Spool(tmp_path / "engines/main/calls")
    log_takes(0)
    for n in range(1002):
        spool.add(str(n), "f", "1", time.time(), Outcome(200, None, {}, b"", None, "", 5), schedule=1)
    log_takes(None)
    spool.retry()
    found = [row["id"] for row in CallLog(tmp_path / "r.db").recent(limit=2000)]
    assert len(found) == 1000 and {"0", "1"}.isdisjoint(found)  # the oldest are the ones to go


@pytest.mark.parametrize("lock", ["IMMEDIATE", "EXCLUSIVE"])  # with the first the others can still read
def test_a_refusal_is_seen_even_during_the_readings(tmp_path, lock):
    """They share the connection, where a thread can clear the error of another before Python has read it."""
    call_log = CallLog(tmp_path / "r.db")
    outcome = Outcome(500, None, {}, b"", None, "", 5)
    call_log.add("s", "f", "1", time.time(), outcome, project="p", deployment="d", schedule=1)
    call_log.add("c", "f", "1", time.time(), outcome, project="p", deployment="d")
    call_log.db.execute("PRAGMA busy_timeout = 2")
    other = sqlite3.connect(tmp_path / "r.db", autocommit=True)
    other.execute(f"BEGIN {lock}")
    end, missing = time.monotonic() + 1.5, []

    def read():
        while time.monotonic() < end:
            with suppress(sqlite3.Error):
                if not call_log.finished(0) or not call_log.last_start("p", "d", "f", 1):
                    missing.append("reading")

    with ThreadPoolExecutor(2) as pool:
        readings = [pool.submit(read) for _ in range(2)]
        while time.monotonic() < end:
            if call_log.add("x", "f", "1", time.time(), outcome):
                missing.append("writing")
        for reading in readings:
            reading.result()
    other.close()
    assert not missing, len(missing)


def test_broken_call_log_does_not_change_the_response(client, deploy, data, capsys):
    deploy("f", "def handler(event, context): return 1")
    with sqlite3.connect(data / "calls.db") as db:
        db.execute("DROP TABLE calls")
    assert client.get("/d/f").text == "1"
    assert capsys.readouterr().err == ""  # the engine does not even open it
    with pytest.raises(sqlite3.OperationalError):
        client.app.state.console.history.recent()
    assert "registro" in capsys.readouterr().err


def test_older_call_log_gets_the_new_columns(tmp_path):
    with sqlite3.connect(tmp_path / "r.db") as db:
        db.execute("""CREATE TABLE calls (id TEXT PRIMARY KEY, function TEXT, version TEXT, start REAL,
                      duration_ms INTEGER, status INTEGER, error TEXT, log TEXT)""")
        db.execute("INSERT INTO calls VALUES ('old', 'f', '1', ?, 5, 200, NULL, 'kept')", (time.time() - 60,))
    for id in ("a", "b"):  # the second time there is nothing left to add
        extra = {"schedule": 2, "attempt": 3, "token": "0a1b2c3d", "token_name": "caller"} if id == "b" else {}
        CallLog(tmp_path / "r.db").add(
            id, "f", "2", time.time(), Outcome(200, None, {}, b"", None, "", 7, 3, 4096), project="p", deployment="d", deployment_version="1",
            test=id == "b", **extra,
        )  # fmt: skip
    call_log = CallLog(tmp_path / "r.db")
    assert [(r["id"], r["cpu_ms"], r["memory"]) for r in call_log.recent()] == [("b", 3, 4096), ("a", 3, 4096), ("old", None, None)]
    assert call_log.get("old")["log"] == "kept" and call_log.get("a")["duration_ms"] == 7
    assert call_log.get("old")["ended"] is None and time.time() - 60 < call_log.get("a")["ended"] <= time.time()
    assert [(r["project"], r["deployment"], r["deployment_version"], r["test"]) for r in call_log.recent()] == [
        ("p", "d", "1", 1), ("p", "d", "1", 0), (None, None, None, 0),
    ]  # fmt: skip
    assert [(r["schedule"], r["attempt"]) for r in call_log.recent()] == [(2, 3), (None, 1), (None, 1)]
    assert [(r["token"], r["token_name"]) for r in call_log.recent()] == [("0a1b2c3d", "caller"), (None, None), (None, None)]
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
    (lambda project: shutil.rmtree(project / "functions/f/versions/1"), "names"),
    (written("functions/f/versions/1/function.yaml", b"timeout: ["), "names"),
    (lambda project: (project / "variables/v.env").unlink(), "variables"),
    (written("variables/v.env", b"secret-without-equals"), "variables"),
    (written("variables/v.env", b"A=secret\xff"), "variables"),
    (lambda project: (project / "variables/v.env").chmod(0), "variables"),
    (lambda project: (project / "functions/f/versions/1/function.yaml").chmod(0), "names"),
])  # fmt: skip
def test_problems_are_those_of_a_real_call(client, data, project, deploy, write_chain, damage, where):
    create_variables(project, "v")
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


# ---------- who can call ----------


@pytest.fixture
def anonymous(client):
    return TestClient(client.app, base_url=BASE)


def token(data, permissions=None):
    """The header with a new token: a management one without permissions."""
    return {TOKEN_HEADER: Tokens(data).create("t", "client" if permissions else "management", permissions or {}, None)[1]}


def expired_token(data):
    headers = token(data, {"*": ["call"]})
    file = data / "tokens.json"
    content = json.loads(file.read_text())
    content[Tokens(data).check(headers[TOKEN_HEADER]).id]["expires"] = "2020-01-01T00:00:00Z"
    file.write_text(json.dumps(content))
    return headers


def bare(response, code):
    """An error for somebody who must not see the details."""
    content = error(response, code)
    assert set(content) == {"code", "message", "call"} and not {"x-version", "x-deployment"} & set(response.headers)
    return content["message"]


def test_who_can_call(anonymous, deploy, data, write_chain):
    write_chain("c", "f")
    deploy("f")
    (data / "projects/q").mkdir()
    create_deployment(data, "p", "other", {"functions": {"f": "1"}, "chains": {}, "variables": None})
    everything_else = [permission for permission in PERMISSIONS if permission != "call"]
    for headers, status, reason in (
        ({}, 401, "serve un token con il permesso call"),
        ({"host": "localhost"}, 401, "serve un token con il permesso call"),
        ({TOKEN_HEADER: ""}, 401, "sconosciuto"),
        ({TOKEN_HEADER: "lf_invented"}, 401, "sconosciuto"),
        (expired_token(data), 401, "scaduto"),
        (token(data, {"p/d": ["call"]}), 200, None),
        (token(data, {"p": ["call"]}), 200, None),
        (token(data, {"*": ["call"]}), 200, None),
        (token(data), 200, None),
        (token(data, {"p/other": ["call"]}), 403, "permesso call su questo deployment"),
        (token(data, {"q": ["call"]}), 403, "permesso call su questo deployment"),
        (token(data, {"*": everything_else}), 403, "permesso call su questo deployment"),
    ):
        for name in ("f", "c"):
            r = anonymous.post(f"/d/{name}", headers=headers)
            assert r.status_code == status, (headers, name, r.text)
            if reason:
                assert reason in bare(r, status)
    assert len(CallLog(data / "calls.db").recent("f")) == 8  # the refused calls are not in the log


def test_a_token_does_not_follow_a_deployment_to_another_project(anonymous, deploy, data, project):
    deploy("f")
    shutil.copytree(project, data / "projects/q")
    parts = {"functions": {"f": "1"}, "chains": {}, "variables": None}
    create_deployment(data, "p", "live", parts)
    activate(data, "live", "1")
    headers = token(data, {"p/live": ["call"]})
    assert anonymous.get("/live/f", headers=headers).status_code == 200
    delete_deployment(data, "live")
    create_deployment(data, "q", "live", parts)
    activate(data, "live", "1")
    bare(anonymous.get("/live/f", headers=headers), 403)


def test_nothing_is_revealed_without_a_token(anonymous, deploy, data, project, write_chain):
    deploy("report", yaml="public: true\nschedule: { timezone: UTC, times: [{ cron: '0 7 * * *' }] }")
    deploy("open", yaml="public: true")
    write_chain("c", "f")
    deploy("f", yaml="max_request: 1\nmethods: [GET]")
    create_deployment(data, "p", "idle", {"functions": {"f": "1"}, "chains": {}, "variables": None})

    def answer(method, url, **request):
        r = anonymous.request(method, url, **request)
        content = r.json()
        assert content["error"].pop("call") == r.headers.pop("x-call-id")
        return r.status_code, content, r.headers.raw

    expected = answer("GET", "/missing/f")
    assert expected[:2] == (401, {"error": {"code": 401, "message": "serve un token con il permesso call"}})

    def check(*others):
        for url in ("/d/f", "/d/f/a/b", "/d/missing", "/d/c", "/d/c/x", "/d/report", "/d", "/d/", "/idle/f", "/..%2F..%2Fx", "/chains/c", *others):
            for method in ("GET", "POST", "DELETE", "OPTIONS"):
                assert answer(method, url) == expected, (method, url)
        assert answer("POST", "/d/f", content=b"x" * (2 << 20)) == expected
        assert answer("POST", "/d/f", content=b"x", headers={"content-type": "multipart/form-data"}) == expected

    check()
    settings, deployed = project / "functions/open/versions/1/function.yaml", data / "deployments/d"
    for file, text in (
        (settings, "public: true\ntimeout: ["), (settings, "public: true\nother: 1"), (settings, "public: !!bool x"), (settings, "public: 'true'"),
        (deployed / "versions/3.yaml", "project: [private"), (deployed / "active", "x"), (data / "tokens.json", "{"),
    ):  # fmt: skip
        if file.exists():
            file.chmod(0o644)
        file.write_text(text)
        check("/d/open", "/d/open/a")


def test_a_release_that_cannot_be_loaded_leaves_one_line(anonymous, deploy, data, capsys):
    """Whoever calls without a valid token is not told why: the output of the service is. Not for a 404, which anyone can cause."""
    deploy("f")
    callers = ({}, {TOKEN_HEADER: "lf_invented"}, expired_token(data))
    refused = [bare(anonymous.get("/missing/f", headers=headers), 401) for headers in callers]
    assert capsys.readouterr().err == ""
    file = data / "deployments/d/versions/1.yaml"
    file.chmod(0o644)
    file.write_text("project: [reserved")
    for headers, message in zip(callers, refused, strict=True):
        assert bare(anonymous.get("/d/f", headers=headers), 401) == message
        [line] = capsys.readouterr().err.splitlines()
        assert "la versione «1» del deployment «d» non è leggibile" in line and "[reserved" in line


def test_a_name_that_does_not_exist_with_a_token(anonymous, deploy, data):
    """The names of the deployments are not secret for whoever has a token. What is in their files is."""
    deploy("f")
    (data / "projects/q").mkdir()
    for headers in (token(data, {"q": ["read"]}), token(data, {"*": ["call"]})):
        assert "«missing» non esiste" in bare(anonymous.get("/missing/f", headers=headers), 404)
    callers = [(token(data, permissions), shown) for permissions, shown in (
        ({"q": ["read"]}, False), ({"p/d": ["call"]}, False), ({"*": ["call"]}, True), (None, True),
    )]  # fmt: skip
    file = data / "deployments/d/versions/1.yaml"
    file.chmod(0o644)
    file.write_text("project: [private")
    for headers, shown in callers:
        assert ("private" in bare(anonymous.get("/d/f", headers=headers), 500)) == shown


def test_public_function(anonymous, deploy, data):
    deploy("f", "def handler(event, context): return event.headers", "public: true")
    allowed = token(data, {"p": ["call"]})
    for headers in (
        {}, {TOKEN_HEADER: ""}, {TOKEN_HEADER: "lf_invented"}, expired_token(data), token(data, {"*": ["read"]}), {"host": "altro.it"},
        {"origin": "http://altro.it", "sec-fetch-site": "cross-site"}, allowed,
    ):  # fmt: skip
        r = anonymous.get("/d/f", headers=headers)
        assert r.status_code == 200 and TOKEN_HEADER not in r.json() and r.headers["x-call-id"], headers
        shown = {name: r.headers.get(name) for name in ("x-version", "x-deployment")}
        assert shown == ({"x-version": "1", "x-deployment": "d/1"} if headers is allowed else {"x-version": None, "x-deployment": None})
    (data / "tokens.json").write_text("{")
    r = anonymous.get("/d/f", headers=allowed)
    assert r.status_code == 200 and "x-version" not in r.headers


def test_the_log_says_which_token_called(anonymous, deploy, data, flaky):
    deploy("f", flaky(1), RETRY)
    deploy("open", "def handler(event, context): return [event.headers, str(vars(context))]", "public: true")
    allowed, secret = Tokens(data).create("release-script", "client", {"p/d": ["call"]}, None)
    known = {TOKEN_HEADER: secret}
    log = CallLog(data / "calls.db")

    r = anonymous.get("/d/f", headers=known)
    assert (r.status_code, r.text, log.get(r.headers["x-call-id"])["attempt"]) == (200, "2", 2)
    assert [(row["token"], row["token_name"]) for row in log.recent("f")] == [(allowed.id, "release-script")] * 2  # each attempt

    for headers in ({}, {TOKEN_HEADER: "lf_invented"}, expired_token(data), token(data, {"*": ["read"]}), known):
        r = anonymous.get("/d/open", headers=headers)
        row = log.get(r.headers["x-call-id"])
        assert (row["token"], row["token_name"]) == ((allowed.id, "release-script") if headers is known else (None, None)), headers
        told = {"x-version", "x-deployment"} if headers is known else set()
        assert r.status_code == 200 and set(r.headers) == {"content-security-policy", "content-type", "content-length", "x-call-id"} | told
        assert not any(word in f"{r.text} {r.headers}" for word in ("release-script", allowed.id, "caller"))  # neither who calls nor the function


@pytest.mark.parametrize("code, status, shown", [
    ("raise ValueError('private')", 500, False),
    ("import sys; sys.exit('private')", 500, False),
    ("raise Failure('private', 200)", 500, False),
    ("import time; time.sleep(9)", 504, False),
    ("return Response('x', headers={'private': '\\n'})", 500, False),
    ("raise Failure('for everyone', 502)", 502, True),
    ("raise Failure('for everyone', 404)", 404, True),
    ("raise InvalidData('for everyone')", 422, True),
])  # fmt: skip
def test_details_only_with_a_token(anonymous, deploy, data, code, status, shown):
    code = f"from litefunc import Failure, InvalidData, Response\ndef handler(event, context):\n    {code}"
    deploy("orders", code, "public: true\ntimeout: 1")
    r = anonymous.get("/d/orders")
    message = bare(r, status)
    assert ("for everyone" in message) == shown and not any(word in message for word in ("private", "handler.py", "orders", "tempo"))
    detailed = anonymous.get("/d/orders", headers=token(data, {"p/d": ["call"]}))
    e = error(detailed, status)
    assert (e["function"], e["deployment"], detailed.headers["x-version"]) == ("orders", "d", "1")
    assert shown or e["message"] != message
    log = CallLog(data / "calls.db")
    assert log.get(r.headers["x-call-id"])["error"] == log.get(e["call"])["error"] == e["message"]


def test_a_call_that_stops_before_running_is_found_in_the_log(anonymous, deploy, data, project, monkeypatch):
    """Whoever calls without a token is told to look there."""
    create_variables(project, "v")
    deploy("f", yaml="public: true")

    async def failing(*arguments):
        raise OSError("private")

    with monkeypatch.context() as patch:
        patch.setattr(Executor, "run", failing)
        broken = anonymous.get("/d/f")
    variables_file(project, "v").unlink()  # by hand
    log = CallLog(data / "calls.db")
    for r, reason in ((broken, "errore interno"), (anonymous.get("/d/f"), "variabili «v»")):
        assert reason not in bare(r, 500)
        row = log.get(r.headers["x-call-id"])
        assert reason in row["error"] and (row["function"], row["version"], row["status"], row["deployment"]) == ("f", "1", 500, "d")


def test_a_full_service_says_so_to_everyone(deploy, data, environments):
    deploy("f", yaml="public: true")
    app = create_app(data, environments)
    app.routes[-1].endpoint.places.limit(0, 0)
    r = TestClient(app, base_url=BASE).get("/d/f")
    assert "troppe chiamate" in bare(r, 503)


def test_methods_of_a_public_function(anonymous, deploy):
    deploy("f", yaml="public: true\nmethods: [GET]")
    r = anonymous.delete("/d/f")
    assert bare(r, 405) == "metodo DELETE non ammesso, usare GET" and r.headers["allow"] == "GET"


def test_what_is_wrong_with_the_request_is_for_everyone(anonymous, deploy):
    deploy("f", yaml="public: true\nmax_request: 1")
    assert "1 MB" in bare(anonymous.post("/d/f", content=b"x" * (2 << 20)), 413)
    assert "modulo malformato" in bare(anonymous.post("/d/f", content=b"x", headers={"content-type": "multipart/form-data"}), 400)
