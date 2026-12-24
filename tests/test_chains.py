import json
import time

import pytest
from starlette.testclient import TestClient

from openlambda.call_log import CallLog
from openlambda.chains import Step, check_chain, create_chain, list_chains, parse_chain, read_chain
from openlambda.executor import Executor
from openlambda.functions import EngineError, publish
from openlambda.server import create_app

BASE = "http://localhost:8080"


def write_chain(data, name, *steps, text=None):
    file = data / "chains" / f"{name}.yaml"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text or json.dumps({"steps": [s if isinstance(s, dict) else {"function": s} for s in steps]}))
    return file


def test_parse():
    assert parse_chain("""
steps:
  - { function: read-orders, params: { customer: 42, code: 007, all: true, tag: [a, 1] } }
  - function: send
""") == [Step("read-orders", {"customer": "42", "code": "007", "all": "true", "tag": ["a", "1"]}), Step("send", {})]


@pytest.mark.parametrize("text, expected", [
    ("steps: [", "YAML"),
    ("", "steps"),
    ("a: 1", "steps"),
    ("steps: []", "steps"),
    ("steps: sum", "steps"),
    ("steps: [{function: a}]\nother: 1", "other"),
    ("steps: [{function: a}, b]", "passo 2"),
    ("steps: [{params: {a: 1}}]", "passo 1"),
    ("steps: [{function: [a]}]", "passo 1"),
    ("steps: [{function: a, parms: {}}]", "parms"),
    ("steps: [{function: a}, {function: b, params: [1]}]", "passo 2"),
    ("steps: [{function: a, params: {x: {y: 1}}}]", "passo 1"),
    ("steps: [{function: a, params: {x: [[1]]}}]", "passo 1"),
    ("steps: [{function: a, params: {[1]: x}}]", "YAML"),
    ("[" * 3000, "YAML"),
])  # fmt: skip
def test_parse_errors(text, expected):
    with pytest.raises(ValueError, match=expected):
        parse_chain(text)


def test_check_requires_existing_functions(data, make):
    make("a")
    check_chain(data, "steps: [{function: a}]")
    with pytest.raises(ValueError, match="passo 2.*«b»"):
        check_chain(data, "steps: [{function: a}, {function: b}]")
    with pytest.raises(ValueError, match="passo 1"):
        check_chain(data, "steps: [{function: ../a}]")


def test_create_and_list(data, make):
    assert list_chains(data) == []
    with pytest.raises(EngineError) as e:
        create_chain(data, "first")  # nothing to put in it
    assert e.value.code == 422
    make("a")
    create_chain(data, "first")
    assert read_chain(data, "first") == [Step("a", {})]
    write_chain(data, "Wrong name", "a")
    (data / "chains/tests/first").mkdir(parents=True)
    assert list_chains(data) == [{"name": "first"}]
    for name, code in (("first", 409), ("chains", 422), ("../x", 422)):
        with pytest.raises(EngineError) as e:
            create_chain(data, name)
        assert e.value.code == code


def test_read_errors(data):
    write_chain(data, "broken", text="steps: [")
    for name, code in (("missing", 404), ("../calls", 404), ("broken", 500)):
        with pytest.raises(EngineError) as e:
            read_chain(data, name)
        assert e.value.code == code


# ---------- calls ----------


@pytest.fixture
def client(data, environments):
    with TestClient(create_app(data, environments), base_url=BASE) as c:
        yield c


@pytest.fixture
def deploy(make, data):
    def _deploy(name, code, yaml=""):
        make(name, code, yaml)
        publish(data, name)

    return _deploy


ECHO = """
from pathlib import Path
def handler(event, context):
    files = {k: [f.name, Path(f.path).read_text()] for k, f in event.files.items()}
    return {"method": event.method, "path": event.path, "params": event.params, "files": files,
            "text": event.text, "headers": event.headers}
"""
APPEND = "def handler(event, context):\n    print('log of', event.params['x'])\n    return event.text + event.params['x']\n"


def error(response, code, **expected):
    assert response.status_code == code, response.text
    content = response.json()["error"]
    assert content["code"] == code and content["message"] and content["call"] == response.headers["x-call-id"]
    assert {k: content.get(k) for k in expected} == expected
    return content


def test_three_functions_in_a_row(client, deploy, data):
    deploy("append", APPEND)
    deploy("upper", "def handler(event, context): return event.text.upper()")
    deploy("upper", "def handler(event, context): return event.text.upper()")
    write_chain(data, "c", {"function": "append", "params": {"x": "-b"}}, "upper", {"function": "append", "params": {"x": "-c"}})
    r = client.post("/chains/c", content="a")
    assert (r.status_code, r.text, r.headers["x-version"]) == (200, "A-B-c", "0001, 0002, 0001")
    assert r.headers["content-security-policy"].startswith("sandbox")

    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert (row["id"], row["status"], row["version"]) == (r.headers["x-call-id"], 200, "0001, 0002, 0001")
    log = CallLog(data / "calls.db").get(row["id"])["log"]
    assert log.index("append") < log.index("log of -b") < log.index("upper") < log.index("log of -c")
    assert len(CallLog(data / "calls.db").recent("append")) == 2


def test_binary_output_and_type_reach_the_next_step(client, deploy, data):
    content = bytes(range(256))
    deploy("make", f"from openlambda import Response\ndef handler(e, c): return Response({content!r}, 'image/x-test', headers={{'X-Own': '1'}})")
    deploy("check", f"def handler(e, c): return [e.body == {content!r}, e.headers, e.method, e.path, e.params]")
    write_chain(data, "c", "make", "check")
    same, headers, *rest = client.post("/chains/c?a=1", headers={"x-caller": "1"}).json()
    assert same and headers == {"content-type": "image/x-test"}
    assert rest == ["POST", "", {}]


def test_first_step_receives_the_whole_request(client, deploy, data):
    deploy("echo", ECHO)
    write_chain(data, "c", {"function": "echo", "params": {"size": "1"}})
    r = client.post("/chains/c?size=9&q=è", data={"field": "x"}, files={"doc": ("a.txt", "content")}, headers={"x-caller": "1"}).json()
    assert r["params"] == {"size": "1", "q": "è", "field": "x"}
    assert r["files"] == {"doc": ["a.txt", "content"]}
    assert (r["method"], r["path"], r["headers"]["x-caller"]) == ("POST", "", "1")


def test_a_step_without_output(client, deploy, data):
    deploy("nothing", "def handler(e, c): return None")
    deploy("size", "def handler(e, c): return len(e.body)")
    write_chain(data, "c", "nothing", "size")
    assert client.post("/chains/c", content="abc").text == "0"
    write_chain(data, "c", "size", "nothing")
    r = client.post("/chains/c", content="abc")
    assert (r.status_code, r.content) == (204, b"")


@pytest.mark.parametrize("code, yaml, status, message", [
    ("def handler(e, c): return 1 / 0", "", 500, "ZeroDivisionError"),
    ("from openlambda import InvalidData\ndef handler(e, c): raise InvalidData('no')", "", 422, "no"),
    ("from openlambda import Response\ndef handler(e, c): return Response('gone', status=404)", "", 404, "gone"),
    ("from openlambda import Response\ndef handler(e, c): return Response(b'\\xff', status=503)", "", 503, "503"),
    ("from openlambda import Response\ndef handler(e, c): return Response(status=302, headers={'Location': '/x'})", "", 500, "302"),
    ("import time\ndef handler(e, c): time.sleep(20)", "timeout: 0.5", 504, "tempo"),
])  # fmt: skip
@pytest.mark.parametrize("position", [1, 2])
def test_error_names_the_step(client, deploy, data, tmp_path, code, yaml, status, message, position):
    deploy("good", "def handler(e, c): return 'ok'")
    deploy("bad", code, yaml)
    deploy("last", f"def handler(e, c): open({str(tmp_path / 'ran')!r}, 'w')")
    write_chain(data, "c", *["good"] * (position - 1), "bad", "last")
    e = error(client.post("/chains/c"), status, chain="c", function="bad", step=position)
    assert message in e["message"]
    assert not (tmp_path / "ran").exists()
    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert (row["status"], row["id"]) == (status, e["call"]) and row["error"]
    assert "gone" not in row["error"]  # the log never holds the content of responses


@pytest.mark.parametrize("prepare, status", [("unpublished", 404), ("missing", 404), ("broken", 500)])
def test_nothing_runs_if_a_later_step_cannot(client, deploy, make, data, tmp_path, prepare, status):
    deploy("first", f"def handler(e, c): open({str(tmp_path / 'ran')!r}, 'w')")
    if prepare == "unpublished":
        make(prepare)
    if prepare == "broken":
        deploy(prepare, "def handler(e, c): return 1")
        file = data / "functions/broken/versions/0001/function.yaml"
        file.chmod(0o644)
        file.write_text("timeout: x")
    write_chain(data, "c", "first", prepare)
    r = client.post("/chains/c")
    error(r, status, function=prepare, step=2)
    assert not (tmp_path / "ran").exists() and "allow" not in r.headers


def test_functions_without_post(client, deploy, data):
    """The methods of a function filter HTTP calls: inside a chain it receives one that it allows."""
    code = "def handler(e, c): return e.text + e.method"
    deploy("get", code, "methods: [GET]")
    deploy("both", code)
    write_chain(data, "c", "get", "both", "get")
    assert client.post("/chains/c", content="-").text == "-GETPOSTGET"


def test_missing_version_stops_the_chain_before_it_starts(client, deploy, data, tmp_path):
    deploy("first", f"def handler(e, c): open({str(tmp_path / 'ran')!r}, 'w')")
    deploy("second", "def handler(e, c): return 1")
    (data / "functions/second/active").write_text("0009")
    write_chain(data, "c", "first", "second")
    error(client.post("/chains/c"), 404, function="second", step=2)
    assert not (tmp_path / "ran").exists()


def test_unexpected_error_halfway_is_logged(client, deploy, data, monkeypatch):
    deploy("first", "def handler(e, c): print('sent')")
    deploy("second", "def handler(e, c): return 1")
    write_chain(data, "c", "first", "second")
    run = Executor.run

    async def failing(self, folder, *others):
        if "second" in str(folder):
            raise OSError("disk full")
        return await run(self, folder, *others)

    monkeypatch.setattr(Executor, "run", failing)
    e = error(client.post("/chains/c"), 500, function="second", step=2)
    assert "disk full" not in e["message"]
    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert row["id"] == e["call"] and "sent" in CallLog(data / "calls.db").get(row["id"])["log"]


def test_size_limit_of_each_function(client, deploy, data):
    deploy("big", "def handler(e, c): return 'x' * 1_100_000")
    deploy("small", "def handler(e, c): return len(e.body)", "max_request: 1")
    write_chain(data, "c", "big", "small")
    error(client.post("/chains/c"), 413, function="small", step=2)
    write_chain(data, "c", "small")
    error(client.post("/chains/c", content=b"x" * 1_100_000), 413, function="small", step=1)


def test_errors_of_the_chain(client, deploy, data):
    deploy("f", "def handler(e, c): return 1")
    write_chain(data, "c", "f")
    write_chain(data, "broken", text="steps: [")
    for url in ("/chains", "/chains/", "/chains/missing", "/chains/c/x", "/chains/c/", "/chains/..%2Fcalls"):
        e = error(client.post(url), 404)
        assert "step" not in e and "function" not in e
    e = error(client.post("/chains/broken"), 500, chain="broken")
    assert "YAML" in e["message"]
    r = client.get("/chains/c")
    error(r, 405, chain="c")
    assert r.headers["allow"] == "POST"
    error(client.post("/chains/c", headers={"origin": "http://evil.example"}), 403)


def test_waiting_slots_are_released(data, environments, deploy):
    deploy("f", "def handler(e, c): return 1 / 0")
    write_chain(data, "c", "f")
    with TestClient(create_app(data, environments, concurrent=1, waiting=0), base_url=BASE) as client:
        for _ in range(3):
            error(client.post("/chains/c"), 500)


def test_new_version_published_while_running(data, client, deploy, make):
    """The first step publishes a new version of the second: this call keeps the old one."""
    deploy("second", "def handler(e, c): return 'old'")
    make("second", "def handler(e, c): return 'new'")
    deploy("first", f"""
import shutil
from pathlib import Path
def handler(e, c):
    f = Path({str(data / "functions/second")!r})
    shutil.copytree(f / "draft", f / "versions/0002")
    (f / "active").write_text("0002")
""")
    write_chain(data, "c", "first", "second")
    r = client.post("/chains/c")
    assert (r.text, r.headers["x-version"]) == ("old", "0001, 0001")
    assert client.get("/second").text == "new"


def test_duration_covers_all_steps(client, deploy, data):
    deploy("slow", "import time\ndef handler(e, c): time.sleep(0.3)")
    write_chain(data, "c", "slow", "slow")
    before = time.time()
    client.post("/chains/c")
    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert row["duration_ms"] >= 600 and row["start"] >= before - 1


def test_cpu_and_memory_of_a_chain(client, deploy, data):
    deploy("small", "def handler(e, c): return 1")
    deploy("big", "def handler(e, c):\n    data = b'x' * 100_000_000\n    return 1")
    write_chain(data, "c", "big", "small")
    assert client.post("/chains/c").status_code == 200
    log = CallLog(data / "calls.db")
    [chain], [big], [small] = (log.recent(name) for name in ("chains/c", "big", "small"))
    assert chain["cpu_ms"] == big["cpu_ms"] + small["cpu_ms"]  # one after the other
    assert chain["memory"] == big["memory"] > small["memory"]  # never together
