import json
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import Caller, create_app
from starlette.testclient import TestClient

from litefunc.call_log import CallLog
from litefunc.chains import Step, check_chain, create_chain, list_chains, is_public, parse_chain, read_chain
from litefunc.deployments import activate
from litefunc.executor import Executor
from litefunc.functions import EngineError
from litefunc.projects import create_variables, variables_file
from litefunc.tokens import Tokens

BASE = "http://localhost:8080"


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


def test_public_chain():
    steps = "steps: [{function: a}]"
    public = f"{steps}\npublic: true"
    assert is_public(public) and not is_public(steps) and not is_public(f"{steps}\npublic: false")
    assert is_public(f'{steps}\npublic: "true"')  # every value is read as text
    assert parse_chain(public) == parse_chain(steps) == [Step("a", {})]
    for wrong in ("yes", "True", "1", "", "[true]", "{a: true}"):
        for read in (is_public, parse_chain):
            with pytest.raises(ValueError, match="public.*true.*false"):
                read(f"{steps}\npublic: {wrong}")
    with pytest.raises(ValueError, match="steps"):
        is_public("public: true")


def test_check_requires_existing_functions(project, make):
    make("a")
    check_chain(project, "steps: [{function: a}]")
    with pytest.raises(ValueError, match="passo 2.*«b»"):
        check_chain(project, "steps: [{function: a}, {function: b}]")
    with pytest.raises(ValueError, match="passo 1"):
        check_chain(project, "steps: [{function: ../a}]")


def test_create_and_list(project, make, write_chain):
    assert list_chains(project) == []
    with pytest.raises(EngineError) as e:
        create_chain(project, "first")  # nothing to put in it
    assert e.value.code == 422
    make("a")
    create_chain(project, "first")
    assert read_chain(project, "first") == [Step("a", {})]
    write_chain("Wrong name", "a")
    (project / "chains/tests/first").mkdir(parents=True)
    assert list_chains(project) == [{"name": "first"}]
    for name, code in (("first", 409), ("a", 409), ("A", 422), ("../x", 422)):
        with pytest.raises(EngineError) as e:
            create_chain(project, name)
        assert e.value.code == code


def test_read_errors(project, write_chain):
    write_chain("broken", text="steps: [")
    for name, code in (("missing", 404), ("../calls", 404), ("broken", 500)):
        with pytest.raises(EngineError) as e:
            read_chain(project, name)
        assert e.value.code == code


# ---------- calls ----------


def test_the_largest_usage_a_step_can_declare(client, deploy, data, write_chain):
    write_chain("c", "f", "f")
    deploy("f", """
import os, sys
def handler(event, context):
    os.chdir(sys.argv[1])
    open("result", "w").close()
    with open("result.json", "w") as f:
        f.write('{"status": 200, "type": null, "headers": {}, "stop": false}')
    with open("usage.json", "w") as f:
        f.write('{"cpu_ms": %d, "memory": %d}' % (2**40, 2**40))
    os._exit(0)
""")
    assert client.post("/d/c").status_code == 200
    [row] = [row for row in CallLog(data / "calls.db").recent() if row["function"] == "chains/c"]
    assert (row["status"], row["cpu_ms"]) == (200, 2**41)


@pytest.fixture
def client(data, environments):
    with Caller(create_app(data, environments), data, base_url=BASE) as c:
        yield c


ECHO = """
from pathlib import Path
def handler(event, context):
    files = {k: [f.name, Path(f.path).read_text()] for k, f in event.files.items()}
    return {"method": event.method, "path": event.path, "params": event.params, "files": files,
            "text": event.text, "headers": event.headers}
"""
ABOUT = """
def handler(event, context):
    return [context.call, context.function, context.version, context.deployment, context.test, context.attempt, context.schedule]
"""
APPEND = "def handler(event, context):\n    print('log of', event.params['x'])\n    return event.text + event.params['x']\n"


def error(response, code, **expected):
    assert response.status_code == code, response.text
    content = response.json()["error"]
    assert content["code"] == code and content["message"] and content["call"] == response.headers["x-call-id"]
    assert {k: content.get(k) for k in expected} == expected
    return content


def test_three_functions_in_a_row(client, deploy, data, write_chain):
    deploy("append", APPEND)
    deploy("upper", "def handler(event, context): return event.text.upper()")
    deploy("upper", "def handler(event, context): return event.text.upper()")
    write_chain("c", {"function": "append", "params": {"x": "-b"}}, "upper", {"function": "append", "params": {"x": "-c"}})
    deploy()
    r = client.post("/d/c", content="a")
    assert (r.status_code, r.text, r.headers["x-version"]) == (200, "A-B-c", "0001, 0002, 0001")
    assert r.headers["content-security-policy"].startswith("sandbox")

    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert (row["id"], row["status"], row["version"]) == (r.headers["x-call-id"], 200, "0001, 0002, 0001")
    log = CallLog(data / "calls.db").get(row["id"])["log"]
    assert log.index("append") < log.index("log of -b") < log.index("upper") < log.index("log of -c")
    assert len(CallLog(data / "calls.db").recent("append")) == 2


def test_binary_output_and_type_reach_the_next_step(client, deploy, data, write_chain):
    content = bytes(range(256))
    deploy("make", f"from litefunc import Response\ndef handler(e, c): return Response({content!r}, 'image/x-test', headers={{'X-Own': '1'}})")
    deploy("check", f"def handler(e, c): return [e.body == {content!r}, e.headers, e.method, e.path, e.params]")
    write_chain("c", "make", "check")
    deploy()
    same, headers, *rest = client.post("/d/c?a=1", headers={"x-caller": "1"}).json()
    assert same and headers == {"content-type": "image/x-test"}
    assert rest == ["POST", "", {}]


def test_first_step_receives_the_whole_request(client, deploy, data, write_chain):
    deploy("echo", ECHO)
    write_chain("c", {"function": "echo", "params": {"size": "1"}})
    deploy()
    r = client.post("/d/c?size=9&q=è", data={"field": "x"}, files={"doc": ("a.txt", "content")}, headers={"x-caller": "1"}).json()
    assert r["params"] == {"size": "1", "q": "è", "field": "x"}
    assert r["files"] == {"doc": ["a.txt", "content"]}
    assert (r["method"], r["path"], r["headers"]["x-caller"]) == ("POST", "", "1")


def test_a_step_knows_its_own_call(client, deploy, data, write_chain):
    deploy("f", ABOUT)
    write_chain("c", "f")
    deploy()
    r = client.post("/d/c")
    [row] = CallLog(data / "calls.db").recent("f")
    assert r.json() == [row["id"], "f", "0001", "d", False, 1, None] and row["id"] != r.headers["x-call-id"]


def test_a_step_has_no_period(client, deploy, write_chain):
    """Also if its function has a schedule: chains do not start by themselves."""
    when = "def handler(event, context): return [context.due, context.previous, context.last_attempt]"
    deploy("f", when, "schedule: { timezone: UTC, times: [{ cron: '0 7 * * *' }] }")
    write_chain("c", "f")
    deploy()
    assert client.post("/d/c").json() == [None, None, True]


def test_a_step_without_output(client, deploy, data, write_chain):
    deploy("nothing", "def handler(e, c): return None")
    deploy("size", "def handler(e, c): return len(e.body)")
    write_chain("c", "nothing", "size")
    deploy()
    assert client.post("/d/c", content="abc").text == "0"
    write_chain("c", "size", "nothing")
    deploy()
    r = client.post("/d/c", content="abc")
    assert (r.status_code, r.content) == (204, b"")


@pytest.mark.parametrize("code, yaml, status, message", [
    ("def handler(e, c): return 1 / 0", "", 500, "ZeroDivisionError"),
    ("from litefunc import InvalidData\ndef handler(e, c): raise InvalidData('no')", "", 422, "no"),
    ("from litefunc import Failure\ndef handler(e, c): raise Failure('no such order', 404)", "", 404, "no such order"),
    ("from litefunc import Response\ndef handler(e, c): return Response('gone', status=404)", "", 404, "gone"),
    ("from litefunc import Response\ndef handler(e, c): return Response(b'\\xff', status=503)", "", 503, "503"),
    ("from litefunc import Response\ndef handler(e, c): return Response(status=302, headers={'Location': '/x'})", "", 500, "302"),
    ("import time\ndef handler(e, c): time.sleep(20)", "timeout: 0.5", 504, "tempo"),
])  # fmt: skip
@pytest.mark.parametrize("position", [1, 2])
def test_error_names_the_step(client, deploy, data, outside, code, yaml, status, message, position, write_chain):
    deploy("good", "def handler(e, c): return 'ok'")
    deploy("bad", code, yaml)
    deploy("last", f"def handler(e, c): {outside.ask("'ran'")}")
    write_chain("c", *["good"] * (position - 1), "bad", "last")
    deploy()
    e = error(client.post("/d/c"), status, chain="c", function="bad", step=position)
    assert message in e["message"]
    assert outside.messages == []
    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert (row["status"], row["id"]) == (status, e["call"]) and row["error"]
    assert "gone" not in row["error"]  # the log never holds the content of responses


@pytest.mark.parametrize("damage", ["removed", "broken"])
def test_nothing_runs_if_a_later_step_cannot(client, deploy, project, tmp_path, outside, damage, write_chain):
    write_chain("c", "first", "second")
    make_second = project / "functions/second/versions/0001"
    deploy_first = f"def handler(e, c): {outside.ask("'ran'")}"
    write_chain("c", "first")
    deploy("first", deploy_first)
    write_chain("c", "first", "second")
    deploy("second", "def handler(e, c): return 1")
    if damage == "removed":  # both by hand
        make_second.rename(tmp_path / "aside")
    else:
        (make_second / "function.yaml").chmod(0o644)
        (make_second / "function.yaml").write_text("timeout: x")
    r = client.post("/d/c")
    error(r, 500, deployment="d", chain="c", function="second", step=2)
    assert outside.messages == [] and "allow" not in r.headers


def test_a_step_sees_only_its_own_folder(client, write_chain, deploy, sandboxed):
    deploy("first")
    deploy("second", "import os, sys\ndef handler(e, c): return os.path.exists(os.path.join(sys.argv[1], '../1/body'))")
    write_chain("c", "first", "second")
    deploy()
    r = client.post("/d/c", content=b"original")
    assert (r.status_code, r.json()) == (200, False), r.text


STOP = "from litefunc import Stop\ndef handler(e, c): return Stop({'orders': 0}"


def test_a_step_can_close_the_chain(client, deploy, data, outside, write_chain):
    deploy("check", STOP + ", headers={'X-Own': '1'})")
    deploy("last", f"def handler(e, c): {outside.ask("'ran'")}")
    write_chain("c", "check", "last", "last")
    deploy()
    r = client.post("/d/c")
    assert (r.status_code, r.json(), r.headers["x-own"]) == (200, {"orders": 0}, "1")
    assert r.headers["x-version"] == "0001, 0001, 0001" and outside.messages == []
    calls = CallLog(data / "calls.db")
    [row] = calls.recent("chains/c")
    assert (row["status"], row["error"]) == (200, None)
    assert "il passo 1 ha chiuso la catena" in calls.get(row["id"])["log"]


def test_closing_at_the_last_step_changes_nothing(client, deploy, data, write_chain):
    deploy("check", STOP + ")")
    write_chain("c", "check")
    deploy()
    assert client.post("/d/c").json() == client.post("/d/check").json() == {"orders": 0}
    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert "chiuso" not in CallLog(data / "calls.db").get(row["id"])["log"]


def test_closing_with_an_error_is_an_error(client, deploy, data, write_chain):
    deploy("check", STOP + ", status=404)")
    deploy("last")
    write_chain("c", "check", "last")
    deploy()
    error(client.post("/d/c"), 404, chain="c", function="check", step=1)
    assert CallLog(data / "calls.db").recent("chains/c")[0]["status"] == 404


def test_functions_without_post(client, deploy, data, write_chain):
    """The methods of a function filter HTTP calls: inside a chain it receives one that it allows."""
    code = "def handler(e, c): return e.text + e.method"
    deploy("get", code, "methods: [GET]")
    deploy("both", code)
    write_chain("c", "get", "both", "get")
    deploy()
    assert client.post("/d/c", content="-").text == "-GETPOSTGET"


def test_unexpected_error_halfway_is_logged(client, deploy, data, monkeypatch, write_chain):
    deploy("first", "def handler(e, c): print('sent')")
    deploy("second", "def handler(e, c): return 1")
    write_chain("c", "first", "second")
    deploy()
    run = Executor.run

    async def failing(self, folder, *others):
        if "second" in str(folder):
            raise OSError("disk full")
        return await run(self, folder, *others)

    monkeypatch.setattr(Executor, "run", failing)
    e = error(client.post("/d/c"), 500, function="second", step=2)
    assert "disk full" not in e["message"]
    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert row["id"] == e["call"] and "sent" in CallLog(data / "calls.db").get(row["id"])["log"]


def test_size_limit_of_each_function(client, deploy, data, write_chain):
    deploy("big", "def handler(e, c): return 'x' * 1_100_000")
    deploy("small", "def handler(e, c): return len(e.body)", "max_request: 1")
    write_chain("c", "big", "small")
    deploy()
    error(client.post("/d/c"), 413, function="small", step=2)
    write_chain("c", "small")
    deploy()
    error(client.post("/d/c", content=b"x" * 1_100_000), 413, function="small", step=1)


def test_errors_of_the_chain(client, deploy, data, write_chain):
    write_chain("c", "f")
    deploy("f", "def handler(e, c): return 1")
    for url in ("/d/missing", "/d/c/x", "/d/c/", "/chains/c"):
        e = error(client.post(url), 404)
        assert "step" not in e and "function" not in e
    r = client.get("/d/c")
    error(r, 405, chain="c", deployment="d")
    assert r.headers["allow"] == "POST"
    file = data / "deployments/d/versions/0001.yaml"
    file.chmod(0o644)
    file.write_text(json.dumps({"project": "p", "functions": {"f": "0001"}, "chains": {"c": "steps: [", "d": "steps: [{function: g}]"}}))  # by hand
    assert "YAML" in error(client.post("/d/c"), 500, chain="c")["message"]
    error(client.post("/d/d"), 500, chain="d", function="g", step=1)


def test_waiting_slots_are_released(data, environments, deploy, write_chain):
    deploy("f", "def handler(e, c): return 1 / 0")
    write_chain("c", "f")
    deploy()
    with Caller(create_app(data, environments, concurrent=1, waiting=0), data, base_url=BASE) as client:
        for _ in range(3):
            error(client.post("/d/c"), 500)


def test_version_activated_while_running(data, client, deploy, outside, write_chain):
    """The first step activates another version of the deployment: this call keeps the old one."""
    deploy("second", "def handler(e, c): return 'old'")
    write_chain("c", "first", "second")
    before = deploy("first", f"def handler(e, c): {outside.ask("'first'")}")
    assert deploy("second", "def handler(e, c): return 'new'") == "0003"
    activate(data, "d", before)
    outside.open.clear()
    with ThreadPoolExecutor(1) as pool:
        call = pool.submit(client.post, "/d/c")
        while not outside.messages and not call.done():
            time.sleep(0.01)
        activate(data, "d", "0003")
        outside.open.set()
        r = call.result()
    assert (r.text, r.headers["x-version"], r.headers["x-deployment"]) == ("old", "0001, 0001", "d/0002")
    assert client.get("/d/second").text == "new"


def test_duration_covers_all_steps(client, deploy, data, write_chain):
    deploy("slow", "import time\ndef handler(e, c): time.sleep(0.3)")
    write_chain("c", "slow", "slow")
    deploy()
    before = time.time()
    client.post("/d/c")
    [row] = CallLog(data / "calls.db").recent("chains/c")
    assert row["duration_ms"] >= 600 and row["start"] >= before - 1


def test_cpu_and_memory_of_a_chain(client, deploy, data, write_chain):
    deploy("small", "def handler(e, c): return 1")
    deploy("big", "def handler(e, c):\n    data = b'x' * 100_000_000\n    return 1")
    write_chain("c", "big", "small")
    deploy()
    assert client.post("/d/c").status_code == 200
    log = CallLog(data / "calls.db")
    [chain], [big], [small] = (log.recent(name) for name in ("chains/c", "big", "small"))
    assert chain["cpu_ms"] == big["cpu_ms"] + small["cpu_ms"]  # one after the other
    assert chain["memory"] == big["memory"] > small["memory"]  # never together


def test_step_of_a_chain_is_retried(data, environments, deploy, write_chain, flaky):
    deploy("f", flaky(2), "retry: {attempts: 2, wait: 0}")
    write_chain("c", "f", "g")
    deploy("g", "def handler(event, context): return event.json() + 1")
    r = Caller(create_app(data, environments), data, base_url=BASE).post("/d/c")
    assert (r.status_code, r.text) == (200, "4")
    rows = CallLog(data / "calls.db").recent()
    assert sorted((row["function"], row["attempt"], row["status"]) for row in rows) == [
        ("chains/c", 1, 200), ("f", 1, 500), ("f", 2, 500), ("f", 3, 200), ("g", 1, 200),
    ]  # fmt: skip
    [caller] = Tokens(data).list()
    assert {(row["token"], row["token_name"]) for row in rows} == {(caller.id, "caller")}


# ---------- who can call ----------


@pytest.fixture
def anonymous(client):
    return TestClient(client.app, base_url=BASE)


def public_chain(write_chain, *steps):
    return write_chain("c", text=json.dumps({"steps": [{"function": step} for step in steps], "public": True}))


def generic(response, code):
    """The error of a public chain without a token, when its message is not for the caller."""
    message = error(response, code)["message"]
    assert set(response.json()["error"]) == {"code", "message", "call"} and not {"x-version", "x-deployment"} & set(response.headers)
    assert message.startswith("la funzione non ha risposto per un errore")


def test_public_chain_with_protected_functions(anonymous, client, deploy, write_chain):
    deploy("one", "def handler(e, c): return e.text.upper()")
    deploy("two", "def handler(e, c): return e.text + '!'")
    public_chain(write_chain, "one", "two")
    deploy()
    r = anonymous.post("/d/c", content="a")
    assert (r.status_code, r.text) == (200, "A!") and not {"x-version", "x-deployment"} & set(r.headers)
    for step in ("one", "two"):
        error(anonymous.post(f"/d/{step}", content="a"), 401)
    assert client.post("/d/c", content="a").headers["x-version"] == "0001, 0001"
    error(anonymous.post("/d/c/x"), 404)
    r = anonymous.get("/d/c")
    assert "POST" in error(r, 405)["message"] and r.headers["allow"] == "POST"


@pytest.mark.parametrize("code, yaml, status, detail", [
    ("return Response('private', status=409)", "", 409, "private"),
    ("return Response('private', status=302)", "", 500, "private"),
    ("raise ValueError('private')", "", 500, "private"),
    ("return 1", "max_request: 1", 413, "1 MB"),  # the output of the step before it is too large
])  # fmt: skip
def test_a_public_chain_hides_its_steps(anonymous, client, deploy, data, write_chain, code, yaml, status, detail):
    deploy("first", "def handler(e, c): return 'x' * 1_100_000")
    deploy("second", f"from litefunc import Response\ndef handler(e, c):\n    {code}", yaml)
    public_chain(write_chain, "first", "second")
    deploy()
    r = anonymous.post("/d/c")
    generic(r, status)
    assert detail in error(client.post("/d/c"), status, chain="c", function="second", step=2, deployment="d")["message"]
    assert CallLog(data / "calls.db").get(r.headers["x-call-id"])["status"] == status


@pytest.mark.parametrize("failure, status", [("Failure('for everyone', 404)", 404), ("InvalidData('for everyone')", 422)])
def test_what_a_step_says_to_the_caller(anonymous, deploy, write_chain, failure, status):
    public_chain(write_chain, "f")
    deploy("f", f"from litefunc import Failure, InvalidData\ndef handler(e, c): raise {failure}")
    r = anonymous.post("/d/c")
    assert error(r, status)["message"] == "for everyone" and set(r.json()["error"]) == {"code", "message", "call"}


def test_a_public_chain_that_cannot_start(anonymous, client, deploy, data, project, write_chain):
    """Whoever calls without a token is told to look in the log: the reason must be there."""
    create_variables(project, "v")
    public_chain(write_chain, "f")
    deploy("f")
    variables_file(project, "v").unlink()  # by hand
    r = anonymous.post("/d/c")
    generic(r, 500)
    row = CallLog(data / "calls.db").get(r.headers["x-call-id"])
    assert (row["function"], row["status"], row["error"]) == ("chains/c", 500, error(client.post("/d/c"), 500, step=1)["message"])


def test_a_damaged_public_chain_is_closed(anonymous, deploy, data, write_chain):
    public_chain(write_chain, "f")
    deploy("f")
    file = data / "deployments/d/versions/0001.yaml"
    file.chmod(0o644)
    for text in ("steps: [", "steps: [{function: f}]\npublic: yes", "public: true"):
        file.write_text(json.dumps({"project": "p", "functions": {"f": "0001"}, "chains": {"c": text}}))
        assert "token" in error(anonymous.post("/d/c"), 401)["message"]
