import json
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from litefunc import call_log
from litefunc.call_log import CallLog, Spool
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

    @property
    def in_transaction(self):
        return self.db.in_transaction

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
    assert set(added) <= set(ids(log))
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


@pytest.mark.parametrize("errors", [False, True])
def test_chosen_calls_are_found_without_reading_the_others(tmp_path, errors):
    log = CallLog(tmp_path / "calls.db")
    for i in range(5):
        log.add(f"{i}", "f", "0001", time.time() - i, Outcome(500 if i % 2 else 200, None, {}, b"", None, "", 1), project="p", deployment="d")
    asked = []
    log.db.set_trace_callback(asked.append)
    found = log.recent(project="p", deployment="d", errors=errors, limit=1, among={"0", "3", "4", "gone"})
    log.db.set_trace_callback(None)
    assert [row["id"] for row in found] == (["3"] if errors else ["0", "3", "4"])  # all of them, whatever the limit
    plan = [row["detail"] for row in log.db.execute(f"EXPLAIN QUERY PLAN {asked[0]}")]
    assert "SEARCH calls USING INDEX sqlite_autoindex_calls_1 (id=?)" in plan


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
    assert log.add("after", "f", "0001", time.time(), done)
    assert ids(log) == ["after", "before"]


def test_a_lock_taken_by_another_copy(tmp_path):
    """The calls must not wait for it, and the log starts again by itself when the other copy ends."""
    log, done = CallLog(tmp_path / "calls.db"), Outcome(200, None, {}, b"", None, "", 1)
    log.db.close()
    other = "import sys, pathlib, litefunc.call_log as c; log = c.CallLog(pathlib.Path(sys.argv[1])); print(flush=True); input()"
    with subprocess.Popen([sys.executable, "-c", other, str(tmp_path / "calls.db")], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as copy:
        copy.stdout.readline()
        log.db = Lost(log.db)
        begun = time.monotonic()
        assert not log.add("lost", "f", "0001", time.time(), done)
        assert time.monotonic() - begun < 1
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            log.recent()
        copy.communicate(b"\n")
    log.add("after", "f", "0001", time.time(), done)
    assert ids(log) == ["after"]


# ---------- what the engine leaves for the console ----------


@pytest.fixture
def spool(tmp_path):
    return Spool(tmp_path / "engines/main/calls")


def one(spool, id, ago=0, **launch):
    spool.add(id, "f", "0001", time.time() - ago, Outcome(200, None, {}, b"", None, "", 1), **launch)


def test_what_the_engine_writes_is_in_the_log(spool, tmp_path):
    outcome = Outcome(500, None, {}, b"", "però\nno", "first\nsecond €\u2028\udc00", 7, 3, 4096)
    release = {"project": "p", "deployment": "d", "deployment_version": "0002"}
    spool.add("a", "f", "0001", time.time() - 9, outcome, **release, schedule=2, attempt=3)
    spool.add("b", "f", "0001", time.time() - 8, outcome, **release, final=False)
    spool.add("c", "f", "draft", time.time() - 7, outcome, project="p", test=True)
    log = CallLog(tmp_path / "calls.db")
    assert ids(log) == ["c", "b", "a"]
    a, b, c = (log.get(id) for id in "abc")
    assert a | release == a and (a["schedule"], a["attempt"], a["test"], a["status"], a["duration_ms"]) == (2, 3, 0, 500, 7)
    assert (a["error"], a["log"], a["cpu_ms"], a["memory"]) == ("però\nno", "first\nsecond €\u2028?", 3, 4096)
    assert abs(a["ended"] - time.time()) < 5 and b["ended"] is None
    assert (c["deployment"], c["schedule"], c["test"], c["version"]) == (None, None, 1, "draft")


def test_a_row_without_the_token_is_read(spool, tmp_path):
    """An engine of an earlier release, still in service while the console is already the new one."""
    one(spool, "a", token="0a1b2c3d", token_name="caller")
    [file] = spool.folder.iterdir()
    old = json.loads(file.read_text()) | {"id": "old"}
    assert (old.pop("token"), old.pop("token_name")) == ("0a1b2c3d", "caller")
    with file.open("a") as f:
        f.write(json.dumps(old) + "\n")
    log = CallLog(tmp_path / "calls.db")
    assert {row["id"]: (row["token"], row["token_name"]) for row in log.recent()} == {"a": ("0a1b2c3d", "caller"), "old": (None, None)}


def test_a_half_written_line_waits(spool, tmp_path):
    log = CallLog(tmp_path / "calls.db")
    one(spool, "a")
    one(spool, "b")
    [file] = spool.folder.iterdir()
    whole = file.read_bytes()
    file.write_bytes(whole[:-20])
    assert ids(log) == ["a"]
    file.write_bytes(whole)
    assert sorted(ids(log)) == ["a", "b"]


def test_collecting_twice_changes_nothing(spool, tmp_path):
    for id in "abc":
        one(spool, id)
    first = CallLog(tmp_path / "calls.db")
    assert sorted(ids(first)) == sorted(ids(first)) == ["a", "b", "c"]
    first.db.close()
    assert sorted(ids(CallLog(tmp_path / "calls.db"))) == ["a", "b", "c"]  # a console that starts again


def test_a_line_that_makes_no_sense_is_skipped(spool, tmp_path, capsys):
    one(spool, "a")
    [file] = spool.folder.iterdir()
    with file.open("ab") as f:  # the last one was cut: the engine ended while it wrote it
        f.write(b'{\n[]\n{"start": 1}\n{"id": "x", "start": []}\n{"id": "y", "start": ' + b"9" * 400 + b'}\n\xff\n{"id": "cut')
    one(spool, "b")
    log = CallLog(tmp_path / "calls.db")
    assert sorted(ids(log)) == ["a", "b"]
    assert len(capsys.readouterr().err.splitlines()) == 7


@pytest.mark.parametrize("damaged", ['{"id": "\\ud800", "start": NOW}', '{"id": "x", "start": NOW, "log": "\\ud800"}', "[" * 200_000, '{"id": "x", "start": NOW}'])
def test_a_damaged_line_does_not_stop_those_after_it(spool, tmp_path, damaged):
    """It would stop them for ever: the position goes on only when what comes before has been written."""
    one(spool, "a")
    [file] = spool.folder.iterdir()
    with file.open("a") as f:
        f.write(damaged.replace("NOW", str(time.time())) + "\n")
    one(spool, "b")
    log = CallLog(tmp_path / "calls.db")
    assert {"a", "b"} <= set(ids(log)) and not log.behind


def test_collected_files_go_away(spool, tmp_path, monkeypatch, capsys):
    log, now, true = CallLog(tmp_path / "calls.db"), time.time(), time.time
    for hours in (2, 1, 0):
        monkeypatch.setattr(time, "time", lambda hours=hours: now - hours * 3600)
        one(spool, f"{hours} hours ago")
    monkeypatch.setattr(time, "time", true)
    old, *others = sorted(spool.folder.iterdir())
    log.db.execute("PRAGMA query_only = ON")
    assert ids(log) == ids(log) == [] and log.behind and old.exists()
    assert len(capsys.readouterr().err.splitlines()) == 1  # not one at each reading
    log.db.execute("PRAGMA query_only = OFF")
    assert ids(log) == ["0 hours ago", "1 hours ago", "2 hours ago"] and not log.behind
    assert sorted(spool.folder.iterdir()) == others


def test_more_engines(tmp_path):
    for name in ("main", "other"):
        one(Spool(tmp_path / f"engines/{name}/calls"), name)
    assert sorted(ids(CallLog(tmp_path / "calls.db"))) == ["main", "other"]


def test_expired_rows_are_not_collected(spool, tmp_path):
    one(spool, "old", 31 * DAY)
    one(spool, "new")
    log = CallLog(tmp_path / "calls.db")
    assert ids(log) == ["new"] and not log.behind


def test_many_rows(spool, tmp_path):
    """A console that has been off for a while."""
    for n in range(20_000):
        one(spool, f"{n}")
    log, begun = CallLog(tmp_path / "calls.db"), time.monotonic()
    assert log._ask("SELECT count(*) FROM calls", ()).fetchone()[0] == 0
    assert len(log.recent(limit=100_000)) == 20_000
    assert time.monotonic() - begun < 10


def test_a_full_disk(spool, tmp_path, capsys):
    folder, aside = spool.folder, tmp_path / "aside"
    one(spool, "before")
    folder.rename(aside)
    folder.write_text("")  # nothing can be written there
    one(spool, "lost")
    assert time.time() - spool.refused_at < 5 and not spool.waiting
    one(spool, "kept", schedule=1)
    assert len(capsys.readouterr().err.splitlines()) == 2
    one(spool, "behind", schedule=1)
    assert len(spool.waiting) == 2 and capsys.readouterr().err == ""
    folder.unlink()
    aside.rename(folder)
    spool.retry()
    assert not spool.waiting and sorted(ids(CallLog(tmp_path / "calls.db"))) == ["before", "behind", "kept"]
