import tempfile
import time

import pytest
from conftest import Caller

from litefunc.call_log import CallLog
from litefunc.executor import Outcome
from litefunc.server import create_app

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
    assert log.last_start("d", "f", 1) is None
    log.add("skipped", "f", "0001", now - 60, outcome(409), **d)
    log.add("long", "f", "0001", now - 120, outcome(200), **d)  # ends after the one that was skipped because of it
    assert log.last_start("d", "f", 1) == (now - 60, 409)
    log.add("attempt", "f", "0001", now - 5, outcome(500), **d, final=False)
    log.add("trial", "f", "0001", now, outcome(500), **d, test=True)
    assert log.last_start("d", "f", 1) == (now - 60, 409)
    log.add("retried", "f", "0001", now - 3, outcome(200), **d, attempt=2)
    assert log.last_start("d", "f", 1) == (now - 3, 200)
    assert log.last_start("d", "f", 2) is None and log.last_start("other", "f", 1) is None


def test_the_new_questions_use_the_indexes(tmp_path):
    log, asked = CallLog(tmp_path / "r.db"), []
    log.db.set_trace_callback(asked.append)
    log.finished(0), log.last_start("d", "f", 1)
    log.db.set_trace_callback(None)
    plans = [" ".join(row["detail"] for row in log.db.execute(f"EXPLAIN QUERY PLAN {question}")) for question in asked]
    assert "calls_ended" in plans[0] and "calls_schedule" in plans[1]


def test_a_retried_call_counts_once(client, deploy, flaky, data):
    deploy("f", flaky(1), "retry: {attempts: 1, wait: 0}")
    r = client.get("/d/f")
    assert r.status_code == 200, r.text
    found = CallLog(data / "calls.db").finished(time.time() - 300)[("d", "f")]
    assert (found["calls"], found["failed"]) == (1, 0)
    assert "ended" not in client.get(f"/api/calls/{r.headers['x-call-id']}").json()  # a guaranteed operation: as it was
