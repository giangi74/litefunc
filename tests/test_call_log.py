import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from litefunc import call_log
from litefunc.call_log import CallLog
from litefunc.executor import Outcome

DAY = 86400


@pytest.fixture
def log(tmp_path):
    """400 calls of about 10 KB, one a day: the first one just now."""
    log = CallLog(tmp_path / "calls.db", 1000)
    for i in range(400):
        log.add(f"{i}", "f", "0001", time.time() - i * DAY, Outcome(200, None, {}, b"", None, "x" * 10_000, 1))
    return log


def size(log) -> int:
    return log.db.execute("PRAGMA page_count").fetchone()[0] * log.db.execute("PRAGMA page_size").fetchone()[0]


def ids(log) -> list[str]:
    return [row["id"] for row in log.recent(limit=1000)]


def test_shorten_the_log(log):
    before = size(log)
    assert [log.older(days) for days in (30, 90, 365, 1000)] == [370, 310, 35, 0]
    log.keep(30)
    assert ids(log) == [f"{i}" for i in range(30)]
    assert size(log) < before / 5
    log.add("old", "f", "0001", time.time() - 31 * DAY, Outcome(200, None, {}, b"", None, "", 1))
    assert "old" not in ids(log)  # from now on, the new limit


def test_lengthen_the_log(log):
    log.keep(365)
    log.keep(1000)
    log.add("old", "f", "0001", time.time() - 500 * DAY, Outcome(200, None, {}, b"", None, "", 1))
    assert "old" in ids(log) and len(ids(log)) == 366


def test_shorten_while_someone_reads(log, monkeypatch, capsys):
    """The calls go anyway, and the file is made smaller as soon as the reading ends."""
    before, waits = size(log), []
    reading = log.db.execute("SELECT * FROM calls")
    next(reading)

    def sleep(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            reading.close()

    monkeypatch.setattr(call_log.time, "sleep", sleep)
    log.keep(30)
    assert len(waits) == 2 and len(ids(log)) == 30 and size(log) < before / 5 and capsys.readouterr().err == ""


def test_shorten_while_someone_never_stops_reading(log, monkeypatch, capsys):
    reading = log.db.execute("SELECT * FROM calls")
    next(reading)
    monkeypatch.setattr(call_log.time, "sleep", lambda seconds: None)
    log.keep(30)
    assert len(ids(log)) == 30 and "compattato" in capsys.readouterr().err


class OneAtATime:
    """A connection that notices two writings together: each one would read how many rows the other has changed."""

    def __init__(self, db):
        self.db, self.writing, self.together = db, 0, 0

    def execute(self, sql, *values):
        if sql.startswith(("SELECT", "PRAGMA")):
            return self.db.execute(sql, *values)
        self.writing += 1
        self.together += self.writing > 1
        time.sleep(0.002)  # time for the other thread to arrive
        try:
            return self.db.execute(sql, *values)
        finally:
            self.writing -= 1


def test_calls_that_arrive_meanwhile_are_not_lost(log):
    log.db = OneAtATime(log.db)
    stop, added = threading.Event(), []

    def calls():
        while not stop.is_set():
            added.append(f"new-{len(added)}")
            log.add(added[-1], "f", "0001", time.time(), Outcome(200, None, {}, b"", None, "", 1))

    writer = threading.Thread(target=calls)
    writer.start()
    try:
        while len(added) < 5:
            time.sleep(0.001)
        log.keep(30)
    finally:
        stop.set()
        writer.join()
    assert set(added) <= set(ids(log)) and log.refused_at == 0
    assert log.db.together == 0


def test_errors_are_found_without_reading_the_others(tmp_path):
    """The reading stops the service: with a million calls and few errors it must not go through all of them."""
    log = CallLog(tmp_path / "calls.db")
    asked = []
    log.db.set_trace_callback(asked.append)
    log.recent("alfa", project="p", errors=True)
    log.db.set_trace_callback(None)
    plan = [row["detail"] for row in log.db.execute(f"EXPLAIN QUERY PLAN {asked[0]}")]
    assert plan == ["SCAN calls USING INDEX calls_errors"]


def test_recent_errors(tmp_path):
    """Looks for them in the whole log, not among the latest calls."""
    log = CallLog(tmp_path / "calls.db")
    now = time.time()

    def add(id, status, ago, name="f", **extra):
        extra = {"project": "p", "deployment": "live", "deployment_version": "0001"} | extra
        log.add(id, name, "0001", now - ago, Outcome(status, None, {}, b"", None, "", 1), **extra)

    add("old", 400, 5000)
    for i in range(150):
        add(f"fine-{i}", 399 if i % 2 else 200, 1000 + i)
    add("trial", 500, 900, test=True)
    add("chain", 502, 800, "chains/f")
    add("elsewhere", 500, 700, project="q")

    def found(**where):
        return [call["id"] for call in log.recent(errors=True, **where)]

    assert found(function="f", project="p") == ["trial", "old"]
    assert found(function="chains/f", project="p") == ["chain"]
    assert found(project="p", deployment="live") == ["chain", "old"]
    assert found(limit=1) == ["elsewhere"] and found(function="g") == []
    assert len(log.recent("f", project="p")) == 100 and "old" not in [call["id"] for call in log.recent("f", project="p")]


def test_one_lock_kept_from_the_start(tmp_path):
    """Some NFS servers refuse to turn a lock for reading into one for writing, as SQLite does at every row."""
    file = tmp_path / "a folder?#%" / "calls.db"
    log = CallLog(file)
    other = "import sqlite3, sys; sqlite3.connect(sys.argv[1], timeout=0).execute('SELECT * FROM calls')"

    def read():
        return subprocess.run([sys.executable, "-c", other, str(file)], capture_output=True, text=True).stderr

    assert "database is locked" in read()
    log.db.close()
    assert read() == ""


class Lost:
    """The connection after the NFS server has forgotten its lock: every use is an error, until the file is opened again."""

    def __init__(self, db):
        self.close = db.close

    def execute(self, *_):
        error = sqlite3.OperationalError("disk I/O error")
        error.sqlite_errorname = "SQLITE_IOERR_READ"
        raise error


def test_the_log_opens_again_if_the_lock_is_lost(tmp_path):
    log, done = CallLog(tmp_path / "calls.db"), Outcome(200, None, {}, b"", None, "", 1)
    log.add("before", "f", "0001", time.time() - 9, done)
    log.db = Lost(log.db)
    assert ids(log) == ["before"]
    log.db = Lost(log.db)
    log.add("after", "f", "0001", time.time(), done)
    assert ids(log) == ["after", "before"] and log.refused_at == 0


def test_a_lock_taken_by_another_copy(tmp_path):
    """The calls must not wait for it, and the log starts again by itself when the other copy ends."""
    log, done = CallLog(tmp_path / "calls.db"), Outcome(200, None, {}, b"", None, "", 1)
    log.db.close()
    other = "import sys, pathlib, litefunc.call_log as c; log = c.CallLog(pathlib.Path(sys.argv[1])); print(flush=True); input()"
    with subprocess.Popen([sys.executable, "-c", other, str(tmp_path / "calls.db")], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as copy:
        copy.stdout.readline()
        log.db = Lost(log.db)
        begun = time.monotonic()
        log.add("lost", "f", "0001", time.time(), done)
        assert log.refused_at and time.monotonic() - begun < 1
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            log.recent()
        copy.communicate(b"\n")
    log.add("after", "f", "0001", time.time(), done)
    assert ids(log) == ["after"]
