import asyncio
import errno
import json
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import Caller, create_app, tick
from test_scheduler import SEVEN, T
from test_server import BASE, RETRY, client, together  # noqa: F401  (client is a fixture)

from litefunc import recordings
from litefunc.call_log import CallLog
from litefunc.deployments import Release, activate, create_deployment, delete_deployment
from litefunc.executor import FunctionRequest, Outcome
from litefunc.functions import EngineError
from litefunc.recordings import KEPT, LIMIT, Recorder, clean, debugging, delete, find, ids, recorded, start, stop
from litefunc.scheduler import due
from litefunc.server import Engine
from litefunc.state import engine_folder
from litefunc.tokens import TOKEN_HEADER

ONE = "def handler(event, context): return 1"
GOOD = {"id": "0" * 32, "until": time.time() + 3600, "calls": 5}
PNG = b"\x89PNG\r\n\x1a\n" + bytes(100)


def folder(data):
    return engine_folder(data) / "debug"


def files(data):
    """Everything that is there, also what was left halfway."""
    return [file for file in folder(data).rglob("*") if not file.is_dir()]


def last(data, function="f"):
    """The recording of the last call in the log."""
    return find(data, "d", function, CallLog(data / "calls.db").recent(function)[0]["id"])


def change(data, **values):
    """Writes by hand in debug.json, for the function f."""
    file = data / "deployments/d/debug.json"
    found = json.loads(file.read_text())
    file.write_text(json.dumps(found | {"f": found["f"] | values}))


def age(data, seconds):
    for file in files(data):
        os.utime(file, (time.time() - seconds,) * 2)


def test_a_call_is_recorded_whole(client, deploy, data):  # noqa: F811
    deploy("f", """
        from litefunc import Response
        def handler(event, context): return Response("è", "text/plain", 201, {"X-Test": "1"})
    """)
    debug = start(data, "d", "f", 60, 100)
    assert 3590 < debug.until - time.time() <= 3600 and debug.calls == 100
    r = client.post("/d/f/a/b?n=1&n=2&city=Forl%C3%AC", json={"name": "Zoë"}, headers={"x-mine": "yes"})
    found = find(data, "d", "f", r.headers["x-call-id"])
    headers = dict(found["request"].pop("headers"))
    assert (headers["content-type"], headers["x-mine"]) == ("application/json", "yes") and TOKEN_HEADER not in headers
    assert found == {
        "version": "0001",
        "request": {
            "method": "POST", "path": "/a/b", "params": [["n", "1"], ["n", "2"], ["city", "Forlì"]], "files": [],
            "body": '{"name":"Zoë"}', "size": 15, "cut": False,
        },
        "response": {"status": 201, "type": "text/plain; charset=utf-8", "headers": [["X-Test", "1"]], "body": "è", "size": 2, "cut": False},
    }  # fmt: skip
    assert ids(data, "d") == {CallLog(data / "calls.db").recent()[0]["id"]} and recorded(data, "d", "f", debug) == 1
    assert {file.stat().st_mode & 0o777 for file in files(data)} == {0o600}
    assert {place.stat().st_mode & 0o777 for place in (folder(data), *folder(data).rglob("*")) if place.is_dir()} == {0o700}


def test_a_failure_is_recorded_with_what_it_received(client, deploy, data):  # noqa: F811
    deploy("f", "def handler(event, context): return 1 / 0")
    start(data, "d", "f", 60, 100)
    client.post("/d/f", content="clue")
    found = last(data)
    assert found["request"]["body"] == "clue"
    assert found["response"] == {"status": 500, "type": None, "headers": [], "body": "", "size": 0, "cut": False}


def test_secrets_are_not_in_the_files(client, deploy, data):  # noqa: F811
    deploy("f", """
        from litefunc import Response
        def handler(event, context): return Response("ok", headers={"SET-Cookie": "s=topsecret", "Cookie": "topsecret"})
    """)
    start(data, "d", "f", 60, 100)
    sent = {"Authorization": "Bearer topsecret", "COOKIE": "s=topsecret", "Proxy-Authorization": "Basic topsecret"}
    assert "topsecret" in client.post("/d/f", headers=sent).headers["set-cookie"]
    found = last(data)
    assert [name for name, value in found["request"]["headers"] if value is None] == ["authorization", "cookie", "proxy-authorization"]
    assert found["response"]["headers"] == [["SET-Cookie", None], ["Cookie", None]]
    content = b"".join(file.read_bytes() for file in files(data))
    assert content and b"topsecret" not in content and client.secret.encode() not in content and TOKEN_HEADER.encode() not in content.lower()


def test_it_goes_off_at_the_first_limit(client, deploy, data, environments):  # noqa: F811
    deploy("f")
    first = start(data, "d", "f", 60, 3)
    client.get("/d/f")
    with Caller(create_app(data, environments), data, base_url=BASE) as restarted:
        for _ in range(4):
            restarted.get("/d/f")
    assert recorded(data, "d", "f", first) == len(ids(data, "d")) == 3
    second = start(data, "d", "f", 60, 3)
    change(data, until=time.time() - 1)
    client.get("/d/f")
    assert recorded(data, "d", "f", second) == 0 and debugging(data, "d") == {}


def test_calls_together_do_not_exceed_the_limit(deploy, data, environments):
    deploy("f")
    debug = start(data, "d", "f", 60, 3)
    app = create_app(data, environments)
    together(app, data, "/d/f", "/d/f")
    together(app, data, *["/d/f"] * 10)
    assert recorded(data, "d", "f", debug) == 3


ANSWER = """
from litefunc import Response
def handler(event, context): return Response(event.body + b"\\xff", "image/png", 203, {"X-Test": "1", "Set-Cookie": "a=b"})
"""


def answer(client):
    """All of it, except the number of the call."""
    r = client.post("/d/f?a=1", content=b"\x00body", headers={"cookie": "c"})
    return r.status_code, [h for h in r.headers.raw if h[0] != b"x-call-id"], r.content


@pytest.mark.parametrize("content", [
    "{", "[]", "", "\0", "[" * 100_000, '{"f": 3}', '{"f": {"id": "../x", "until": 1e999, "calls": -1}}',
    *(json.dumps({"f": GOOD | wrong}) for wrong in (
        {"id": 1}, {"id": "../../../../x"}, {"id": "0" * 31 + "\n"}, {"id": "A" * 32}, {"until": "x"}, {"until": True}, {"until": float("nan")},
        {"until": float("inf")}, {"until": time.time() + 721 * 60 + 3600}, {"calls": 0}, {"calls": 501}, {"calls": 2.0}, {"calls": True},
        {"calls": None}, {"more": 1},
    )),
    json.dumps({"f": {"id": "0" * 32}}), json.dumps({"f": GOOD})[:-1] + ', "g": %s}' % ("1" * 5000),  # more digits than int() takes
], ids=range(24))  # fmt: skip
def test_a_damaged_file_turns_it_off(client, deploy, data, content, capsys):  # noqa: F811
    deploy("f", ANSWER)
    off = answer(client)
    (data / "deployments/d/debug.json").write_text(content)
    assert answer(client) == off and off[0] == 203
    assert files(data) == [] and debugging(data, "d") == {}
    assert capsys.readouterr().err == ""
    start(data, "d", "f", 60, 1)
    assert answer(client) == off and len(files(data)) == 1


def test_a_wrong_entry_does_not_turn_the_others_off(data, deploy):
    deploy("f")
    (data / "deployments/d/debug.json").write_text(json.dumps({"f": GOOD, "g": {"id": 1}, "h": 3, "../x": GOOD}))
    assert list(debugging(data, "d")) == ["f"]


def test_a_clock_that_steps_back(data, deploy):
    deploy("f")
    start(data, "d", "f", 720, 100)
    for later, on in ((30, ["f"]), (90, [])):  # seconds: a minute, not more
        change(data, until=time.time() + 720 * 60 + later)
        assert list(debugging(data, "d")) == on


def test_the_answers_are_always_the_same(client, deploy, data, capsys):  # noqa: F811
    deploy("f", ANSWER)
    off = answer(client)
    assert off[0] == 203 and capsys.readouterr().err == ""
    start(data, "d", "f", 60, 1)
    assert answer(client) == off and len(files(data)) == 1  # recorded
    assert answer(client) == off and len(files(data)) == 1  # over
    shutil.rmtree(folder(data))
    folder(data).write_text("a file")
    assert answer(client) == off
    assert "«f»" in capsys.readouterr().err
    folder(data).unlink()
    folder(data).mkdir(0o500)
    if os.geteuid():  # root writes anyway
        assert answer(client) == off
        assert "Permission denied" in capsys.readouterr().err
    folder(data).chmod(0o700)
    (data / "deployments/d/debug.json").unlink()
    (data / "deployments/d/debug.json").mkdir()
    assert answer(client) == off
    assert "Is a directory" in capsys.readouterr().err
    assert files(data) == [] and debugging(data, "d") == {}


def test_the_request_is_the_one_that_arrived(client, deploy, data):  # noqa: F811
    deploy("f", """
        import os, sys
        def handler(event, context):
            with open(os.path.join(sys.argv[1], "body"), "w") as f:
                f.write("changed")
    """)
    start(data, "d", "f", 60, 100)
    client.post("/d/f", content="original")
    assert last(data)["request"]["body"] == "original"


def test_every_attempt_has_its_recording(client, deploy, data, flaky):  # noqa: F811
    deploy("f", flaky(2), RETRY)
    start(data, "d", "f", 60, 2)
    client.post("/d/f", content="same")
    log = CallLog(data / "calls.db").recent()
    assert [(row["attempt"], row["status"]) for row in log] == [(3, 200), (2, 500), (1, 500)]
    found = [find(data, "d", "f", row["id"]) for row in log]
    assert found[0] is None  # the third is beyond the limit
    assert [(r["request"]["body"], r["response"]["status"]) for r in found[1:]] == [("same", 500)] * 2


def test_the_steps_of_a_chain(client, deploy, data, write_chain):  # noqa: F811
    deploy("a", "def handler(event, context): return {'from': 'a'}")
    write_chain("c", "a", {"function": "f", "params": {"x": ["1", "2"]}})
    deploy("f", "def handler(event, context): return event.json()['from']")
    start(data, "d", "f", 60, 100)
    assert client.post("/d/c", content="start").text == "a"
    assert len(files(data)) == 1  # not the first step, nor the chain
    found = last(data)
    assert (found["request"]["body"], found["request"]["params"]) == ('{"from": "a"}', [["x", "1"], ["x", "2"]])
    assert found["request"]["headers"] == [["content-type", "application/json"]] and found["response"]["body"] == "a"


def test_a_scheduled_start(deploy, data, environments):
    deploy("f", ONE, SEVEN)
    start(data, "d", "f", 60, 100)
    [begun] = due(data, T - 60, T)
    asyncio.run(Engine(data, environments, 4, 20).run_scheduled(begun))
    assert last(data)["request"] == {"method": "POST", "path": "", "params": [], "headers": [], "files": [], "body": "", "size": 0, "cut": False}


def test_what_is_not_recorded(client, deploy, data):  # noqa: F811
    deploy("f")
    deploy("other")
    start(data, "d", "f", 60, 100)
    client.log_in()
    for path in ("/api/projects/p/functions/f/run", "/api/deployments/d/versions/0001/run/f", "/api/deployments/d/versions/0002/run/f"):
        assert client.post(path).text == "1"  # trials
    assert client.get("/d/f", headers={TOKEN_HEADER: "wrong"}).status_code == 401
    assert client.delete("/d/f").status_code == 405
    assert client.get("/d/other").text == "1"
    assert files(data) == []
    client.get("/d/f")
    assert len(files(data)) == 1


@pytest.mark.parametrize("body, kept, cut", [
    (b"", "", False),
    (PNG, None, False),
    (b"a\0b", None, False),
    ("è".encode("latin-1"), None, False),
    ("è".encode()[:1], None, False),  # half a character, but not because of a cut
    (b"x" * LIMIT, "x" * LIMIT, False),
    (b"x" * (LIMIT + 1), "x" * LIMIT, True),
    (b"x" * (LIMIT - 1) + "è".encode(), "x" * (LIMIT - 1), True),
    (b"x" * (LIMIT - 2) + "è".encode() + b"x", "x" * (LIMIT - 2) + "è", True),
    (PNG * 4000, None, False),
], ids=range(10))  # fmt: skip
def test_bodies(tmp_path, data, body, kept, cut):
    """The same for a request and for a response."""
    found = record(data, tmp_path, FunctionRequest("POST", "", {}, {}, {}), body, Outcome(200, None, {}, body, None, "", 1))
    for part in ("request", "response"):
        assert (found[part]["body"], found[part]["size"], found[part]["cut"]) == (kept, len(body), cut)


def record(data, tmp_path, request, body, outcome):
    """Records a call without running anything: here every request and response is possible."""
    (data / "deployments/d").mkdir(parents=True)
    (data / "deployments/d/debug.json").write_text(json.dumps({"f": GOOD}))
    (tmp_path / "body").write_bytes(body)
    with Recorder(data).recording(Release("p", {"f": "0001"}, deployment="d"), "f", request, tmp_path) as write:
        write("a" * 32, "0001", outcome)
    [file] = files(data)
    assert file.stat().st_size < 1_000_000
    return find(data, "d", "f", "a" * 32)


def test_large_requests(client, deploy, data):  # noqa: F811
    deploy("f", "def handler(event, context): return event.body")
    start(data, "d", "f", 60, 100)
    size = 20 * 1024 * 1024
    client.post("/d/f", content=b"x" * size, headers={"x-mine": "1"})
    found = last(data)
    assert (found["request"]["size"], found["request"]["cut"]) == (found["response"]["size"], found["response"]["cut"]) == (size, True)
    for part in ("request", "response"):  # the headers and the type are in the count
        assert LIMIT - 1000 < len(found[part]["body"]) < LIMIT
    field = {"small": "1", "large": "x" * (size - 100), "after": "2"}
    client.post("/d/f?q=1", data=field)
    found = last(data)["request"]
    [q, small, large] = found["params"]
    assert (q, small, large[0]) == (["q", "1"], ["small", "1"], "large") and LIMIT - 1000 < len(large[1]) < LIMIT
    assert (found["body"], found["cut"]) == ("", True) and found["size"] > size - 100
    assert all(file.stat().st_size < 1_000_000 for file in files(data))


def test_the_attachments_stay_out(client, deploy, data):  # noqa: F811
    deploy("f", "def handler(event, context): return len(event.files)")
    start(data, "d", "f", 60, 100)
    attached = [("doc", ("a.txt", b"topsecret", "text/plain")), ("doc", ("è" * 500, b"", "x/y")), ("scan", ("b.pdf", PNG, "application/pdf"))]
    client.post("/d/f", data={"note": "seen"}, files=attached)
    found = last(data)["request"]
    assert found["files"] == [
        {"field": "doc", "name": "a.txt", "type": "text/plain", "size": 9},
        {"field": "doc", "name": "è" * 300, "type": "x/y", "size": 0},
        {"field": "scan", "name": "b.pdf", "type": "application/pdf", "size": len(PNG)},
    ]
    assert (found["params"], found["body"], found["cut"]) == ([["note", "seen"]], None, True) and found["size"] > 600
    client.post("/d/f", files={"doc": ("a", b"topsecret")}, headers={"Content-Type": "Multipart/Form-Data; boundary=x"})
    client.post("/d/f", content=b"topsecret", headers={"content-type": " MULTIPART/mixed; boundary=x"})
    assert b"topsecret" not in b"".join(file.read_bytes() for file in files(data))


HALF = "\ud800"


@pytest.mark.parametrize("request_, outcome", [
    (FunctionRequest("POST", "x" * 10**6, {}, {}, {}), Outcome(200, "x" * 10**6, {}, b"", None, "", 1)),
    (FunctionRequest("POST", "", {str(n): "" for n in range(100_000)}, {}, {}), Outcome(200, None, {str(n): "" for n in range(500_000)}, b"", None, "", 1)),
    (FunctionRequest("POST", "", {"": [""] * 10**6}, {}, {}), Outcome(200, None, {"x" * 8_000_000: "y"}, b"", None, "", 1)),
    (FunctionRequest("POST", "", {"a": "€" * 10**6}, {"a": "è" * 10**6}, {}), Outcome(200, None, {"a": "€" * 2_000_000}, b"", None, "", 1)),
    (FunctionRequest("POST", "", {}, {"a": HALF}, {"x" * 9999: [{"path": "body", "name": "x" * 9999, "type": "x" * 9999}] * 1000}), Outcome(500, HALF, {HALF: HALF}, b"", "no", "", 1)),
], ids=range(5))  # fmt: skip
def test_hostile_calls_stay_small(tmp_path, data, request_, outcome):
    found = record(data, tmp_path, request_, b"rest", outcome)
    assert found["request"]["cut"] and found["response"]["cut"] == (outcome.status == 200)
    if outcome.status == 500:
        assert found["request"]["headers"] == [["a", "?"]] and found["response"]["headers"] == [["?", "?"]]
        assert found["request"]["files"][0] == {"field": "x" * 300, "name": "x" * 300, "type": "x" * 300, "size": 4}


def test_what_the_function_left_in_place_of_the_body(tmp_path, data, capsys):
    """A process of an earlier step could still be running: no link is followed, and a pipe does not stop the engine."""
    (data / "deployments/d").mkdir(parents=True)
    (data / "deployments/d/debug.json").write_text(json.dumps({"f": GOOD}))
    (tmp_path / "secret").write_text("topsecret")
    recorder, release = Recorder(data), Release("p", {"f": "0001"}, deployment="d")

    def recorded_with(put):
        put(tmp_path / "body")
        with recorder.recording(release, "f", FunctionRequest("POST", "", {}, {}, {}), tmp_path) as write:
            write("a" * 32, "0001", Outcome(200, None, {}, b"", None, "", 1))
        (tmp_path / "body").unlink()
        assert recorder.running == []
        return find(data, "d", "f", "a" * 32), len(capsys.readouterr().err.splitlines())

    assert recorded_with(lambda path: path.symlink_to(tmp_path / "secret")) == (None, 1) and files(data) == []
    pipe, messages = recorded_with(os.mkfifo)
    assert (pipe["request"]["body"], pipe["request"]["size"], messages) == ("", 0, 0)


def test_recordings_last_a_day(client, deploy, data):  # noqa: F811
    deploy("f")
    start(data, "d", "f", 60, 100)
    call = client.get("/d/f").headers["x-call-id"]
    age(data, 23 * 3600)
    clean(data)
    assert find(data, "d", "f", call) and ids(data, "d") == {call}
    (files(data)[0].parent / ".tmp-left").touch()
    age(data, KEPT + 60)
    assert find(data, "d", "f", call) is None and ids(data, "d") == set()
    assert len(files(data)) == 2
    clean(data)
    assert list(folder(data).iterdir()) == []
    clean(data)
    folder(data).rmdir()
    clean(data)  # nothing to do
    client.get("/d/f")
    assert len(files(data)) == 1


def test_cleaning_stays_in_its_folder(data, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").touch()
    os.utime(outside / "kept", (0, 0))
    (folder(data) / "d/f").mkdir(parents=True)
    (folder(data) / "d/f/linked").symlink_to(outside)
    (folder(data) / "d/f/old").symlink_to(outside / "kept")
    os.utime(folder(data) / "d/f/old", (0, 0), follow_symlinks=False)
    clean(data)
    assert (outside / "kept").exists() and [file.name for file in (folder(data) / "d/f").iterdir()] == ["linked"]
    folder(data).rename(tmp_path / "elsewhere")  # on another disk: a link leads there, and it is cleaned the same
    folder(data).symlink_to(tmp_path / "elsewhere")
    (folder(data) / "d/f/x").mkdir()
    (folder(data) / "d/f/x/old.json").touch()
    os.utime(folder(data) / "d/f/x/old.json", (0, 0))
    clean(data)
    assert (outside / "kept").exists() and [file.name for file in (tmp_path / "elsewhere/d/f").iterdir()] == ["linked"]


def test_a_file_that_cannot_be_read_is_said_once(client, deploy, data, capsys):  # noqa: F811
    deploy("f", ONE)
    activate(data, "e", create_deployment(data, "p", "e", {"functions": {"f": "0001"}, "chains": {}, "variables": None}))
    f, other = "/d/f", "/e/f"
    broken, others = (data / "deployments" / name / "debug.json" for name in "de")

    def said(*urls):
        for url in urls:
            assert client.get(url).text == "1"
        return capsys.readouterr().err.splitlines()

    broken.mkdir()
    [line] = said(f, f, f)  # nobody is debugging it
    assert "«d»" in line and "Is a directory" in line
    others.mkdir()
    [line] = said(other, f, other)  # one does not silence the other
    assert "«e»" in line
    broken.rmdir()
    start(data, "d", "f", 60, 100)
    assert said(f) == [] and len(files(data)) == 1
    broken.unlink()
    broken.mkdir()
    [line] = said(f, f, other)  # it is another time
    assert "«d»" in line


def test_the_engine_cleans_once_a_minute(data, environments, monkeypatch, capsys):
    app, clock = create_app(data, environments), [1000.0]
    monkeypatch.setattr("litefunc.server.time.monotonic", lambda: clock[0])
    runs = []
    monkeypatch.setattr(recordings, "clean", lambda data: runs.append(data))
    for clock[0] in (1000, 1010, 1059, 1060, 1070):
        tick(app)
    assert runs == [data, data]

    def broken(data):
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(recordings, "clean", broken)
    engine = app.routes[-1].endpoint
    for clock[0] in (2000, 3000):
        tick(app)
    assert engine.state_saved and len(capsys.readouterr().err.splitlines()) == 1  # not a line every minute


@pytest.mark.parametrize("mode", [0o500, 0])  # it can be read but not changed, or not even read
def test_one_folder_that_cannot_be_cleaned_does_not_keep_the_others(data, mode):
    if not os.geteuid():
        pytest.skip("root deletes everything")
    for name in "abc":
        (folder(data) / name).mkdir(parents=True)
        (folder(data) / name / "x.json").touch()
    age(data, KEPT + 60)
    (folder(data) / "b").chmod(mode)
    with pytest.raises(PermissionError):
        clean(data)
    (folder(data) / "b").chmod(0o700)
    assert [file.parent.name for file in files(data)] == ["b"]


@pytest.fixture
def during(client, deploy, data, outside):  # noqa: F811
    """Starts a call, does something while it runs, and returns its number."""

    def _during(action):
        outside.open.clear()
        outside.messages.clear()
        with ThreadPoolExecutor(1) as pool:
            call = pool.submit(client.get, "/d/f")
            while not outside.messages:
                time.sleep(0.01)
            action()
            outside.open.set()
            assert call.result().status_code == 200
        return call.result().headers["x-call-id"]

    deploy("f", f"def handler(event, context): return {outside.ask("'here'")}")
    return _during


def test_turned_off_while_a_call_is_running(during, data):
    for action in (stop, delete):
        start(data, "d", "f", 60, 100)
        during(lambda: action(data, "d", "f"))
        assert list(folder(data).rglob("*")) == []  # nothing has been written, not even for a moment
        start(data, "d", "f", 60, 100)

        def late():
            change(data, until=time.time() - 1)
            action(data, "d", "f")

        during(late)  # also if the time was over already
        assert list(folder(data).rglob("*")) == []
    start(data, "d", "f", 60, 100)
    during(lambda: start(data, "d", "f", 60, 100))
    assert list(folder(data).rglob("*")) == []


def test_the_time_ends_while_a_call_is_running(during, data):
    start(data, "d", "f", 60, 100)
    call = during(lambda: change(data, until=time.time() - 1))
    assert find(data, "d", "f", call)


def test_a_folder_that_disappears(client, deploy, data, monkeypatch, capsys):  # noqa: F811
    """The console deletes, and the engine cleans, while a recording is being written."""
    deploy("f")
    debug = start(data, "d", "f", 60, 100)
    actions = []

    def interrupted(file, *args, **options):
        if folder(data) in getattr(file, "parents", ()) and actions:
            actions.pop()()
        return open(file, *args, **options)

    monkeypatch.setattr(recordings, "open", interrupted, raising=False)
    age(data, KEPT + 60)
    actions.append(lambda: clean(data))
    client.get("/d/f")
    assert actions == [] and recorded(data, "d", "f", debug) == 1  # its folder was still empty
    for action in (stop, delete):
        delete(data, "d", "f")
        start(data, "d", "f", 60, 100)
        actions.append(lambda: action(data, "d", "f"))
        client.get("/d/f")
        assert actions == [] and files(data) == []
    assert capsys.readouterr().err == ""


def test_a_place_without_a_recording_is_free_again(client, deploy, data, monkeypatch, capsys):  # noqa: F811
    deploy("f")
    debug = start(data, "d", "f", 60, 1)

    def full(file, *args, **options):
        if folder(data) in getattr(file, "parents", ()):
            raise OSError(errno.ENOSPC, "No space left on device")
        return open(file, *args, **options)

    with monkeypatch.context() as patch:
        patch.setattr(recordings, "open", full, raising=False)
        assert client.get("/d/f").text == "1"
    assert "No space left on device" in capsys.readouterr().err and files(data) == []
    client.get("/d/f")
    assert recorded(data, "d", "f", debug) == 1


def test_an_interrupted_call_gives_its_place_back(deploy, data, environments, outside):
    deploy("f", f"def handler(event, context): return {outside.ask("'here'")}", SEVEN)
    debug = start(data, "d", "f", 60, 1)
    engine, [begun] = Engine(data, environments, 4, 20), due(data, T - 60, T)

    async def interrupt():
        outside.open.clear()
        running = asyncio.create_task(engine.run_scheduled(begun))
        while not outside.messages:
            await asyncio.sleep(0.01)
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        outside.open.set()
        assert files(data) == []
        await engine.run_scheduled(begun)

    asyncio.run(interrupt())
    assert recorded(data, "d", "f", debug) == 1 and engine.recorder.running == []


def test_an_unexpected_error_passes_through(deploy, data, environments, monkeypatch, client):  # noqa: F811
    deploy("f")
    start(data, "d", "f", 60, 100)

    async def broken(*args):
        raise ZeroDivisionError

    monkeypatch.setattr("litefunc.executor.Executor.run", broken)
    assert client.get("/d/f").status_code == 500
    assert files(data) == [] and client.app.routes[-1].endpoint.recorder.running == []


def test_on_and_off(client, deploy, data):  # noqa: F811
    deploy("f")
    deploy("g")
    first = start(data, "d", "f", 60, 1)
    start(data, "d", "g", 60, 1)
    assert client.get("/d/f") and client.get("/d/g")
    second = start(data, "d", "f", 10, 2)
    assert debugging(data, "d")["f"] == second != first and list(debugging(data, "d")) == ["g", "f"]
    client.get("/d/f")
    assert (recorded(data, "d", "f", first), recorded(data, "d", "f", second), len(ids(data, "d"))) == (1, 1, 3)
    assert stop(data, "d", "f") is True
    client.get("/d/f")
    assert len(ids(data, "d")) == 3 and list(debugging(data, "d")) == ["g"]
    assert stop(data, "d", "f") is False  # off already
    delete(data, "d", "f")
    assert len(ids(data, "d")) == 1 and last(data) is None and last(data, "g")
    delete(data, "d", "g")
    delete(data, "d", "g")  # nothing left
    assert files(data) == [] and not (data / "deployments/d/debug.json").exists()


def test_another_version_goes_on(client, deploy, data):  # noqa: F811
    deploy("f")
    start(data, "d", "f", 60, 100)
    client.get("/d/f")
    deploy("f", "def handler(event, context): return 2")
    client.get("/d/f")
    assert (last(data)["version"], last(data)["response"]["body"], len(ids(data, "d"))) == ("0002", "2", 2)


def test_a_deleted_deployment(client, deploy, data):  # noqa: F811
    deploy("f")
    start(data, "d", "f", 60, 100)
    client.get("/d/f")
    delete_deployment(data, "d")
    assert debugging(data, "d") == {} and last(data)
    deploy("f")
    client.get("/d/f")
    assert len(files(data)) == 1  # the new one with the same name is off


def test_what_cannot_be_turned_on(deploy, data, write_chain):
    write_chain("c", "f")
    deploy("f")

    def refused(*args):
        with pytest.raises(EngineError) as e:
            start(data, *args)
        assert not (data / "deployments/d/debug.json").exists()
        return e.value.code

    assert [refused("d", name, 60, 100) for name in ("missing", "c", "../f")] == [404] * 3
    assert [refused(name, "f", 60, 100) for name in ("missing", "..")] == [404] * 2
    assert [refused("d", "f", minutes, 100) for minutes in (0, 721, True, 1.5, "5", None)] == [422] * 6
    assert [refused("d", "f", 60, calls) for calls in (0, 501, True, 1.5, "5", None)] == [422] * 6
    for minutes, calls in ((1, 1), (720, 500)):
        start(data, "d", "f", minutes, calls)
        assert list(debugging(data, "d")) == ["f"]


def test_a_folder_that_cannot_be_read_does_not_hide_the_others(data):
    if not os.geteuid():
        pytest.skip("root reads everything")
    of_function = folder(data) / "d/f"
    for debug in "abcdef":  # os.listdir has no order: one at a time is the readable one
        (of_function / debug).mkdir(parents=True)
        (of_function / debug / f"{debug * 32}.json").write_text(f'"{debug}"')
    for debug in "abcdef":
        for other in of_function.iterdir():
            other.chmod(0o700 if other.name == debug else 0)
        assert find(data, "d", "f", debug * 32) == debug
        with pytest.raises(PermissionError):  # it can be in one of those
            find(data, "d", "f", "0" * 32)
    for other in of_function.iterdir():
        other.chmod(0o700)
    assert find(data, "d", "f", "0" * 32) is None


def test_names_never_lead_out_of_the_folder(deploy, data):
    deploy("f")
    calls = engine_folder(data) / "calls"
    calls.mkdir(parents=True, exist_ok=True)
    (calls / "x.json").write_text("{}")
    (folder(data) / "d/f/0").mkdir(parents=True)
    for call in ("../../../../calls/x", "*", "", "x", "A" * 32, "0" * 32 + "\n"):
        assert find(data, "d", "f", call) is None, call
    assert find(data, None, "f", "0" * 32) is None  # a trial, in the log
    (calls / f"{'0' * 32}.json").write_text("{}")
    assert find(data, "..", "calls", "0" * 32) is find(data, "d", "../../calls", "0" * 32) is find(data, "d", "chains/c", "0" * 32) is None
    for deployment, function in (("..", "calls"), ("d", "../../calls"), ("d", "..")):
        with pytest.raises(EngineError):
            delete(data, deployment, function)
    assert (calls / "x.json").exists() and (folder(data) / "d/f").exists()
    (folder(data) / f"d/f/0/{'0' * 32}.json").write_text('{"half')
    assert find(data, "d", "f", "0" * 32) is None
    (folder(data) / f"d/f/0/{'1' * 32}.json").write_text("{}")
    for n in range(20):  # files where there should be folders: one like .DS_Store does not hide the rest
        (folder(data) / f"d/f/stray{n}").touch()
    (folder(data) / "d/g").touch()
    assert find(data, "d", "f", "1" * 32) == {} and find(data, "d", "g", "1" * 32) is None
