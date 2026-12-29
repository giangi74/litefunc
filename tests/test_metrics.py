import json
import re
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import ANY

import pytest
import yaml
from conftest import Caller, tick
from starlette.testclient import TestClient
from test_monitor import MB, cgroup, leave  # noqa: F401  (cgroup is a fixture)

from litefunc import metrics, monitor
from litefunc.call_log import CallLog
from litefunc.deployments import activate, create_deployment, delete_deployment, pause
from litefunc.executor import Outcome
from litefunc.functions import publish
from litefunc.projects import create_group
from litefunc.server import create_app
from litefunc.tokens import TOKEN_HEADER, Tokens

BASE = "http://localhost:8080"


@pytest.fixture
def client(data, environments, tmp_path, monkeypatch):
    exchanges = tmp_path / "exchanges"
    exchanges.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(exchanges))
    with Caller(create_app(data, environments), data, base_url=BASE) as c:
        yield c


def outcome(status=200, ms=5):
    return Outcome(status, None, {}, b"", None, "", ms)


def test_what_counts_as_finished(tmp_path):
    log, now = CallLog(tmp_path / "r.db"), time.time()
    d = {"project": "p", "deployment": "d"}
    log.add("long", "f", "0001", now - 900, outcome(504, 900_000), **d)  # began long ago, has just ended
    log.add("first", "f", "0001", now - 20, outcome(500, 10), **d, final=False)
    log.add("second", "f", "0001", now - 10, outcome(200, 20), **d, attempt=2)
    log.add("bad", "f", "0001", now, outcome(422, 30), **d)
    log.add("chain", "chains/c", "0001", now, outcome(), **d)
    log.add("trial", "f", "0001", now, outcome(500), **d, test=True)
    log.add("scheduled", "f", "0001", now, outcome(500), **d, schedule=1)
    log.db.execute("INSERT INTO calls (id, function, start, duration_ms, status, deployment) VALUES ('old', 'f', ?, 1, 500, 'd')", (now,))
    assert log.finished(now - 300) == {
        ("d", "f"): {"calls": 3, "failed": 1, "rejected": 1, "slow_ms": 900_000},
        ("d", "chains/c"): {"calls": 1, "failed": 0, "rejected": 0, "slow_ms": 5},
    }
    assert log.finished(time.time() + 1) == {}


def test_last_start_of_a_schedule(tmp_path):
    log, now = CallLog(tmp_path / "r.db"), time.time()
    d = {"project": "p", "deployment": "d", "schedule": 1}
    assert log.last_start("p", "d", "f", 1) is None
    log.add("skipped", "f", "0001", now - 60, outcome(409), **d)
    log.add("long", "f", "0001", now - 120, outcome(200), **d)  # ends after the one that was skipped because of it
    assert log.last_start("p", "d", "f", 1) == (now - 60, 409)
    log.add("attempt", "f", "0001", now - 5, outcome(500), **d, final=False)
    log.add("trial", "f", "0001", now, outcome(500), **d, test=True)
    assert log.last_start("p", "d", "f", 1) == (now - 60, 409)
    log.add("retried", "f", "0001", now - 3, outcome(200), **d, attempt=2)
    assert log.last_start("p", "d", "f", 1) == (now - 3, 200)
    assert log.last_start("p", "d", "f", 2) is None and log.last_start("p", "other", "f", 1) is None
    assert log.last_start("other", "d", "f", 1) is None  # a deleted project may have used the same names


def asked_at_once(*questions) -> list:
    """The wrong answers when each question, given with its right answer, is asked again and again in its own thread."""
    end, wrong = time.monotonic() + 1, []

    def ask(question, right):
        while time.monotonic() < end and not wrong:
            try:
                answer = question()
            except Exception as e:
                answer = repr(e)
            if answer != right:
                wrong.append(answer)

    with ThreadPoolExecutor(len(questions)) as pool:
        for asking in [pool.submit(ask, *question) for question in questions]:
            asking.result()
    return wrong


def test_two_readings_at_once(tmp_path):
    log, now = CallLog(tmp_path / "r.db"), time.time()
    log.add("a", "f", "0001", now, outcome(200), project="p", deployment="d", schedule=1)
    log.add("b", "g", "0001", now, outcome(500), project="p", deployment="d", schedule=1)
    assert not asked_at_once((lambda: log.last_start("p", "d", "f", 1), (now, 200)), (lambda: log.last_start("p", "d", "g", 1), (now, 500)))


def test_two_dashboards_at_once(tmp_path):
    log, now = CallLog(tmp_path / "r.db"), time.time()
    for n in range(20):
        log.add(f"p{n}", "f", "0001", now, outcome(200), project="p", deployment="d")
        log.add(f"q{n}", "f", "0001", now, outcome(500), project="q", deployment="d")

    def stats(project):
        return log.stats(project, {"d"}, set(), [now - 60], tests=False)["totals"]

    assert not asked_at_once(
        (lambda: stats("p"), {"calls": 20, "errors": 0, "typical": 5}), (lambda: stats("q"), {"calls": 20, "errors": 20, "typical": 5})
    )


def test_the_new_questions_use_the_indexes(tmp_path):
    log, asked = CallLog(tmp_path / "r.db"), []
    log.db.set_trace_callback(asked.append)
    log.finished(0), log.last_start("p", "d", "f", 1)
    log.db.set_trace_callback(None)
    plans = [" ".join(row["detail"] for row in log.db.execute(f"EXPLAIN QUERY PLAN {question}")) for question in asked]
    assert "calls_ended" in plans[0] and "calls_schedule (project=? AND deployment=? AND function=? AND schedule=?)" in plans[1]


def test_a_retried_call_counts_once(client, deploy, flaky, data):
    deploy("f", flaky(1), "retry: {attempts: 1, wait: 0}")
    r = client.get("/d/f")
    assert r.status_code == 200, r.text
    found = CallLog(data / "calls.db").finished(time.time() - 300)[("d", "f")]
    assert (found["calls"], found["failed"]) == (1, 0)
    assert "ended" not in client.get(f"/api/calls/{r.headers['x-call-id']}").json()  # a guaranteed operation: as it was


# ---------- GET /api/metrics ----------

OUTSIDE = "https://litefunc.example.com"
PARTS = {"token_expires", "cpu", "memory", "memory_limit", "queue", "disks", "deployments", "functions", "schedules_checked", "schedules"}
DAILY = 'schedule: {timezone: Europe/Rome, times: [{cron: "0 6 * * *"}]}'


def reader(app, data, permissions={"*": ["monitor"]}, expires="2030-12-31"):
    tick(app)
    secret = Tokens(data).create("zabbix", "client", permissions, expires)[1]
    return TestClient(app, base_url=OUTSIDE, headers={TOKEN_HEADER: secret})


def metrics_of(app, data) -> dict:
    r = reader(app, data).get("/api/metrics")
    assert r.status_code == 200, r.text
    return r.json()


def service(project, make, write_chain, deploy) -> str:
    """The function f, the chain c and report, which has a schedule."""
    create_group(project, "v")
    make("f")
    publish(project, "f")
    write_chain("c", "f")
    deploy("report", yaml=DAILY)
    return deploy("f")


def by_name(found, part="functions") -> dict:
    return {(row["deployment"], row["name"]) if part != "deployments" else row["name"]: row for row in found[part]}


def test_a_healthy_service(client, data, project, make, write_chain, deploy):
    number = service(project, make, write_chain, deploy)
    assert client.get("/d/f").status_code == 200
    found = metrics_of(client.app, data)
    assert set(found) == PARTS
    assert found["queue"] == {"running": 0, "waiting": 0, "refused": 0}
    assert found["deployments"] == [{"name": "d", "project": "p", "version": number, "ready": True}]
    assert found["functions"] == [
        {"deployment": "d", "name": "c", "kind": "chain", "ready": True, "calls": 0, "failed": 0, "rejected": 0, "slow_ms": None},
        {"deployment": "d", "name": "f", "kind": "function", "ready": True, "calls": 1, "failed": 0, "rejected": 0, "slow_ms": ANY},
        {"deployment": "d", "name": "report", "kind": "function", "ready": True, "calls": 0, "failed": 0, "rejected": 0, "slow_ms": None},
    ]
    assert found["schedules"] == [{"deployment": "d", "name": "report", "number": 1, "paused": False, "last": None, "status": None}]
    assert all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", found[key]) for key in ("token_expires", "schedules_checked"))

    log = client.app.routes[-1].endpoint.history
    log.add("s", "report", "0001", 1_800_000_000, outcome(500), project="p", deployment="d", schedule=1)
    [row] = metrics_of(client.app, data)["schedules"]
    assert (row["last"], row["status"]) == ("2027-01-15T08:00:00Z", 500)


def test_only_with_the_permission(client, data, deploy):
    deploy("f")
    r = reader(client.app, data).get("/d/f")
    assert r.status_code == 403, r.text
    r = reader(client.app, data, {"*": ["call"]}).get("/api/metrics")
    assert r.status_code == 403 and "permesso monitor " in r.json()["error"]["message"]
    assert reader(client.app, data, expires=None).get("/api/metrics").json()["token_expires"] is None
    client.log_in()
    assert client.get("/api/metrics").json()["token_expires"] is None


def test_cpu_and_memory(cgroup, data, environments, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(monitor.time, "monotonic", lambda: clock[0])
    app = create_app(data, environments)
    cgroup(memory_max=512 * MB)
    for used in (0, 5, 8):
        cgroup(seconds=used, memory=used * 10, cpu_max="200000 100000", memory_max=512 * MB)
        found = metrics_of(app, data)  # each state is a sample
        clock[0] += 10
    assert (found["cpu"], found["memory"], found["memory_limit"]) == (15, 80 * MB, 512 * MB)


def test_without_cgroup(data, environments, monkeypatch, tmp_path):
    monkeypatch.setattr(monitor, "CGROUP", tmp_path / "missing")
    found = metrics_of(create_app(data, environments), data)
    assert (found["cpu"], found["memory"], found["memory_limit"]) == (None, None, None)


def test_disks(client, data, environments, monkeypatch):
    monkeypatch.setattr(monitor, "_size", lambda *paths: pytest.fail("it goes through the files"))
    [disk] = metrics_of(client.app, data)["disks"]
    assert disk == {"name": "data", "free": ANY, "total": ANY} and 0 < disk["free"] <= disk["total"]
    monkeypatch.setattr(monitor, "_device", str)  # every folder on its own disk
    assert [d["name"] for d in metrics_of(client.app, data)["disks"]] == ["data", "libraries"]


def test_queue(data, environments, make, deploy, outside, monkeypatch):
    outside.open.clear()
    deploy("f", f"""
def handler(event, context):
    {outside.ask("'waiting'")}
    return 1
""")
    app = create_app(data, environments, concurrent=1, waiting=1)
    with Caller(app, data, base_url=BASE) as client, ThreadPoolExecutor(2) as pool:
        first = pool.submit(client.get, "/d/f")
        second = pool.submit(client.get, "/d/f")
        for _ in range(500):
            if metrics_of(app, data)["queue"] == {"running": 1, "waiting": 1, "refused": 0}:
                break
            time.sleep(0.02)
        assert client.get("/d/f").status_code == 503
        assert metrics_of(app, data)["queue"] == {"running": 1, "waiting": 1, "refused": 1}
        outside.open.set()
        assert {first.result().status_code, second.result().status_code} == {200}
        assert metrics_of(app, data)["queue"] == {"running": 0, "waiting": 0, "refused": 1}
        later = time.time() + metrics.WINDOW + 1
        monkeypatch.setattr(time, "time", lambda: later)
        assert metrics_of(app, data)["queue"]["refused"] == 0


def test_missing_group(client, data, project, make, write_chain, deploy):
    service(project, make, write_chain, deploy)
    (project / "variables/v.env").unlink()
    found = metrics_of(client.app, data)
    assert [d["ready"] for d in found["deployments"]] == [False]
    assert [f["ready"] for f in found["functions"]] == [True, True, True]


def test_missing_project(client, data, project, make, write_chain, deploy):
    service(project, make, write_chain, deploy)
    shutil.rmtree(project)
    found = metrics_of(client.app, data)
    assert found["deployments"][0]["ready"] is False
    assert [f["ready"] for f in found["functions"]] == [True, True, True]  # one alert, not thirty


def test_missing_version(client, data, project, make, write_chain, deploy):
    service(project, make, write_chain, deploy)
    shutil.rmtree(project / "functions/f/versions/0002")  # the one in the deployment
    found = metrics_of(client.app, data)
    assert found["deployments"][0]["ready"] is True
    assert {f["name"]: f["ready"] for f in found["functions"]} == {"c": False, "f": False, "report": True}


def two_deployments(data, deploy) -> None:
    deploy("f")
    shutil.copytree(data / "deployments/d", data / "deployments/other")


@pytest.mark.parametrize("damage, owner, version", [
    ("version", "p", "0001"), ("every version", None, "0001"), ("missing", "p", "0009"), ("junk", "p", None), ("unreadable", "p", None),
])  # fmt: skip
def test_damaged_deployment(client, data, deploy, damage, owner, version):
    two_deployments(data, deploy)
    folder = data / "deployments/d"
    if damage in ("version", "every version"):
        if damage == "version":
            shutil.copy(folder / "versions/0001.yaml", folder / "versions/0002.yaml")
        file = folder / "versions/0001.yaml"
        file.chmod(0o644)
        file.write_text("{")
    elif damage == "missing":
        (folder / "active").write_text("0009")
    elif damage == "junk":
        (folder / "active").write_text("\udcff /secret/path", errors="surrogateescape")
    else:
        (folder / "active").unlink()
        (folder / "active").mkdir()
    (data / "deployments/Not a deployment").mkdir()
    (data / "deployments/file").write_text("x")
    found = metrics_of(client.app, data)
    assert found["deployments"] == [
        {"name": "d", "project": owner, "version": version, "ready": False},
        {"name": "other", "project": "p", "version": "0001", "ready": True},
    ]
    assert [(f["deployment"], f["ready"]) for f in found["functions"]] == [("other", True)]


def test_damaged_pauses(client, data, project, make, write_chain, deploy):
    service(project, make, write_chain, deploy)
    (data / "deployments/d/paused.json").write_text("{")
    found = metrics_of(client.app, data)
    assert found["deployments"][0]["ready"] is False and found["schedules"][0]["paused"] is True


def test_paused(client, data, project, make, write_chain, deploy):
    service(project, make, write_chain, deploy)
    pause(data, "d", "report")
    found = metrics_of(client.app, data)
    assert found["deployments"][0]["ready"] is True and found["schedules"][0]["paused"] is True


def test_every_schedule_stopped(client, data, project, make, write_chain, deploy):
    """Nobody is warned: it is what the user wants."""
    service(project, make, write_chain, deploy)
    engine = client.app.routes[-1].endpoint
    engine.set_options(replace(engine.options, schedules_stopped="2026-12-27T10:00:00Z"))
    found = metrics_of(client.app, data)
    assert [s["paused"] for s in found["schedules"]] == [True] * len(found["schedules"]) != []
    assert [d["ready"] for d in found["deployments"]] == [True]


def test_damaged_options(data, environments, deploy, project):
    """No schedule starts, and it is not what the user wants: who has some must be warned."""
    deploy("f")
    create_deployment(data, "p", "plain", {"functions": {"f": "0001"}, "chains": {}, "variables": None})
    activate(data, "plain", "0001")
    deploy("report", yaml="schedule: {timezone: Europe/Rome, times: [{cron: '0 7 * * *'}]}")
    (data / "settings.json").write_text("{")
    found = metrics_of(create_app(data, environments), data)
    assert {d["name"]: d["ready"] for d in found["deployments"]} == {"d": False, "plain": True}


def test_deployment_without_active_version(client, data, deploy):
    deploy("f")
    (data / "deployments/d/active").unlink()
    found = metrics_of(client.app, data)
    assert (found["deployments"], found["functions"], found["schedules"]) == ([], [], [])


def test_unreadable_log(client, data, deploy):
    deploy("f")
    client.app.routes[-1].endpoint.history.db.execute("DROP TABLE calls")
    r = reader(client.app, data).get("/api/metrics")
    assert r.status_code == 500
    assert r.json() == {"error": {"code": 500, "message": "Il registro delle chiamate non si legge."}}


def test_a_refused_row_is_seen(client, data, deploy, monkeypatch, log_takes):
    """The counts would miss it, and look like good news."""
    deploy("f")

    def answer():
        return reader(client.app, data).get("/api/metrics")

    log_takes(0)
    assert client.get("/d/f").status_code == 200
    log_takes(None)
    r = answer()
    assert r.status_code == 500 and r.json()["error"]["message"] == "Il registro delle chiamate non si legge."
    assert client.get("/d/f").status_code == 200  # written: the other one is still missing
    assert answer().status_code == 500
    later = time.time() + metrics.WINDOW + 1
    monkeypatch.setattr(time, "time", lambda: later)
    assert answer().status_code == 200  # by now it would not be counted anyway


def test_a_refused_outcome_of_a_schedule_is_seen(client, data, deploy, monkeypatch, log_takes):
    """Until it is written, the last one in the log is a false good news."""
    deploy("f", yaml=DAILY)
    log = client.app.routes[-1].endpoint.call_log
    launch = {"project": "p", "deployment": "d", "schedule": 1}
    log.add("yesterday", "f", "0001", time.time() - 86400, outcome(200), **launch)
    log_takes(0)
    log.add("today", "f", "0001", time.time(), outcome(500), **launch)
    log_takes(None)
    later = time.time() + 8 * 3600  # for example, the computer has slept
    monkeypatch.setattr(time, "time", lambda: later)
    assert reader(client.app, data).get("/api/metrics").status_code == 500
    log.retry()
    assert metrics_of(client.app, data)["schedules"][0]["status"] == 500


def test_a_log_that_cannot_grow(client, data, deploy):
    """Small writes still work, the rows do not fit."""
    deploy("f")
    engine = client.app.routes[-1].endpoint
    pages = engine.history.db.execute("PRAGMA page_count").fetchone()[0]
    engine.history.db.execute(f"PRAGMA max_page_count = {pages}")
    big = Outcome(200, None, {}, b"", None, "x" * 100_000, 5)
    engine.call_log.add("big", "f", "0001", time.time(), big, project="p", deployment="d")
    assert reader(client.app, data).get("/api/metrics").status_code == 500


def test_metrics_of_a_silent_engine(client, data):
    """The console answers, but what it knows is old."""
    monitoring = reader(client.app, data)
    leave(data, time=time.time() - 29)
    assert monitoring.get("/api/metrics").status_code == 200
    leave(data, time=time.time() - 31)
    r = monitoring.get("/api/metrics")
    assert r.status_code == 500 and r.json()["error"]["message"] == "Il motore non dà segni di vita."
    (data / "engines/main/state.json").unlink()
    assert monitoring.get("/api/metrics").status_code == 500


def test_the_engine_says_whether_schedules_start(client, data, deploy):
    """It could be the only one that cannot read the options."""
    deploy("report", yaml=DAILY)
    monitoring = reader(client.app, data)
    leave(data, settings_error="Permission denied", schedules_stopped="")
    found = monitoring.get("/api/metrics").json()
    assert found["deployments"][0]["ready"] is False and found["schedules"][0]["paused"] is True


def test_deleted_while_reading(client, data, deploy, monkeypatch):
    deploy("f")
    read = metrics.active_release

    def delete_first(folder, name):
        delete_deployment(folder, name)
        return read(folder, name)

    monkeypatch.setattr(metrics, "active_release", delete_first)
    assert metrics_of(client.app, data)["deployments"] == []


def test_an_old_sample_is_not_repeated(cgroup, data, environments):
    app = create_app(data, environments)
    samples = app.routes[-1].endpoint.monitor.samples
    samples.append({"time": time.time() - 61, "cpu": 3.0, "memory": 5})
    found = metrics_of(app, data)
    assert (found["cpu"], found["memory"]) == (None, None)


@pytest.mark.parametrize("part, key", [("functions", 'API_KEY = "SECRET-code"'), ("chains", "return SECRET /Users/x/path")])
def test_nothing_private_comes_out_of_a_damaged_key(client, data, deploy, part, key):
    deploy("f", yaml=DAILY)
    version = data / "deployments/d/versions/0001.yaml"
    content = yaml.safe_load(version.read_text())
    content[part][key] = "0001" if part == "functions" else "steps: [{function: f}]"
    version.chmod(0o644)
    version.write_text(yaml.safe_dump(content))
    found = metrics_of(client.app, data)
    assert "SECRET" not in json.dumps(found)
    assert [d["ready"] for d in found["deployments"]] == [False]
    assert (found["functions"], found["schedules"]) == ([], [])


@pytest.mark.parametrize("column, schedule", [("status", None), ("duration_ms", None), ("status", 1), ("start", 1)])
def test_nothing_private_comes_out_of_the_log(client, data, deploy, column, schedule):
    deploy("f", yaml=DAILY)
    log = client.app.routes[-1].endpoint.history
    log.add("x", "f", "0001", time.time(), outcome(), project="p", deployment="d", schedule=schedule)
    log.db.execute(f"UPDATE calls SET {column} = 'SECRET-log'")
    r = reader(client.app, data).get("/api/metrics")
    assert r.status_code == 500 and "SECRET" not in r.text, r.text
    assert r.json()["error"]["message"] == "Il registro delle chiamate non si legge."


def test_nothing_private_comes_out(client, data, project, write_chain, deploy):
    create_group(project, "v")
    (project / "variables/v.env").write_text("KEY=SECRET-variable\n")
    write_chain("c", "f")
    deploy("f", "def handler(event, context):\n    print('SECRET-log')\n    raise RuntimeError('SECRET-error')  # SECRET-code\n")
    assert client.get("/d/f").status_code == 500

    def clean():
        r = reader(client.app, data).get("/api/metrics")
        assert r.status_code == 200, r.text
        assert "SECRET" not in r.text and str(data) not in r.text and str(data.resolve()) not in r.text, r.text

    clean()
    version = data / "deployments/d/versions/0001.yaml"
    content = yaml.safe_load(version.read_text())
    content["chains"]["broken"] = "steps: SECRET-chain"
    version.chmod(0o644)
    version.write_text(yaml.safe_dump(content))
    clean()
    file = project / "functions/f/versions/0001/function.yaml"
    file.chmod(0o644)
    file.write_text("SECRET-settings: [")
    clean()
    (project / "variables/v.env").write_text("SECRET-line")
    (data / "deployments/d/paused.json").write_text("SECRET-pauses")
    clean()
    (data / "deployments/d/active").write_text("SECRET-active")
    clean()
    (data / "deployments/d/active").write_text("0001")
    version.write_text("project: /SECRET/project\nfunctions: {}\nchains: {}\n")
    clean()
    version.write_text("SECRET-version: [")
    clean()
