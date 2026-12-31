import asyncio
import errno
import json
import sqlite3
import threading
import time
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from litefunc import scheduler
from litefunc.call_log import CallLog, Spool
from litefunc.deployments import activate, create_deployment, create_version, pause
from litefunc.executor import Outcome
from litefunc.options import Options
from litefunc.projects import create_variables, variables_file
from litefunc.scheduler import Scheduler, due
from litefunc.server import Engine
from litefunc.state import engine_folder

T = datetime(2026, 12, 28, 7, tzinfo=ZoneInfo("Europe/Rome")).timestamp()
OK = "def handler(event, context): return 1"
CLOCK = time.time  # the true one, which some tests replace


def at(*times, extra=""):
    """The settings of a function that starts at the given (cron, params)."""
    items = [{"cron": cron, "params": params} for cron, params in times]
    return f"schedule: {json.dumps({'timezone': 'Europe/Rome', 'times': items})}\n{extra}"


SEVEN = at(("0 7 * * *", {}))


@pytest.fixture
def play(data, environments):
    """Runs the turns, given as (since, until), one after the other. Then waits for what they started and returns the log, oldest first."""

    def _play(*turns, concurrent=4, waiting=20, before_waiting=None):
        async def run_all():
            engine = Scheduler(Engine(data, environments, concurrent, waiting))
            for turn in turns:
                await engine.start_due(*turn)
            if before_waiting:
                await before_waiting(engine)
            await asyncio.gather(*engine.running, return_exceptions=True)
            assert not engine.running

        asyncio.run(run_all())
        return list(reversed(CallLog(data / "calls.db").recent()))

    return _play


def test_what_is_due(data, deploy):
    deploy("report", OK, at(("0 7 * * *", {"a": "1"}), ("0 7 * * *", {"a": "2"}), ("0 8 * * *", {})))
    deploy("web")
    assert [(s.release.deployment, s.function, s.number, s.time.params) for s in due(data, T - 60, T)] == [
        ("d", "report", 1, {"a": "1"}), ("d", "report", 2, {"a": "2"}),
    ]  # fmt: skip
    assert due(data, T, T + 60) == [] and len(due(data, T - 60, T + 3600)) == 3
    pause(data, "d", "report")
    assert due(data, T - 60, T) == []


def test_a_late_turn_starts_each_time_once(data, deploy):
    deploy("report", OK, at(("* * * * *", {})))
    assert len(due(data, T - 120, T)) == 1


def test_params_and_variables_reach_the_function(play, deploy, project):
    create_variables(project, "v")
    variables_file(project, "v").write_text("KEY=secret")
    deploy("report", """
        def handler(event, context):
            assert (event.method, event.path, event.params, event.headers, event.body) == ("POST", "", {"a": "1", "b": ["x", "y"]}, {}, b"")
            assert event.files == {} and context.env["KEY"] == "secret"
    """, at(("0 7 * * *", {"a": "1", "b": ["x", "y"]})))  # fmt: skip
    [row] = play((T - 60, T))
    assert (row["function"], row["status"], row["error"]) == ("report", 204, None)
    assert (row["version"], row["schedule"], row["attempt"], row["test"]) == ("0001", 1, 1, 0)
    assert (row["project"], row["deployment"], row["deployment_version"]) == ("p", "d", "0001")
    assert (row["token"], row["token_name"]) == (None, None)  # nobody called it


def test_a_scheduled_function_knows_which_time_started_it(play, deploy, data):
    deploy("report", """
        def handler(event, context):
            print(context.call, context.function, context.deployment, context.test, context.attempt, context.schedule)
    """, at(("0 8 * * *", {}), ("0 7 * * *", {})))  # fmt: skip
    [row] = play((T - 60, T))
    assert CallLog(data / "calls.db").get(row["id"])["log"].split() == [row["id"], "report", "d", "False", "1", "2"]


WHEN = """
def handler(event, context):
    print(context.due.isoformat(), context.due.tzinfo.key, context.previous.isoformat(), context.last_attempt)
    {fail}
"""


@pytest.fixture
def said(play, data):
    """What WHEN has printed in each run, oldest first."""

    def _said(*turns):
        rows = sorted(play(*turns), key=lambda row: row["start"])
        return [CallLog(data / "calls.db").get(row["id"])["log"].splitlines()[0].split() for row in rows]

    return _said


@pytest.mark.parametrize("cron, previous", [
    ("0 7 * * *", "2026-12-27T07:00:00+01:00"),
    ("0 7 * * 1-5", "2026-12-25T07:00:00+01:00"),  # T is a Monday
    ("0 7,19 * * *", "2026-12-27T19:00:00+01:00"),
])  # fmt: skip
def test_a_scheduled_function_knows_its_period(said, deploy, cron, previous):
    deploy("report", WHEN.format(fail=""), at((cron, {})))
    assert said((T - 45, T + 15)) == [["2026-12-28T07:00:00+01:00", "Europe/Rome", previous, "True"]]


def test_each_time_has_its_own_period(said, deploy):
    deploy("report", WHEN.format(fail=""), at(("0 7 * * *", {}), ("0 19 * * *", {})))
    [run] = said((T + 12 * 3600 - 60, T + 12 * 3600))
    assert (run[0], run[2]) == ("2026-12-28T19:00:00+01:00", "2026-12-27T19:00:00+01:00")


def test_the_periods_of_two_turns_leave_no_hole(said, deploy):
    """The first turn is late: one run for two starts, whose period covers both."""
    deploy("report", WHEN.format(fail=""), at(("* * * * *", {})))
    [late] = said((T - 120, T))
    [_, after] = said((T, T + 60))
    assert (late[2], late[0]) == ("2026-12-28T06:58:00+01:00", "2026-12-28T07:00:00+01:00")
    assert (after[2], after[0]) == ("2026-12-28T07:00:00+01:00", "2026-12-28T07:01:00+01:00")


def test_a_start_moved_to_the_next_day_is_not_lost(data, deploy):
    """In Nuuk the clocks skip the last hour of that Saturday: 23:30 becomes 00:30 of Sunday."""
    deploy("report", OK, "schedule: { timezone: America/Nuuk, times: [{ cron: '30 23 * * *' }] }")
    moment = datetime(2024, 3, 31, 0, 30, tzinfo=ZoneInfo("America/Nuuk")).timestamp()
    assert len(due(data, moment - 60, moment)) == 1


def test_every_attempt_has_the_same_period(said, deploy):
    deploy("report", WHEN.format(fail="1 / 0"), at(("0 7 * * *", {}), extra="retry: {attempts: 2, wait: 0}"))
    period = ["2026-12-28T07:00:00+01:00", "Europe/Rome", "2026-12-27T07:00:00+01:00"]
    assert said((T - 60, T)) == [[*period, "False"], [*period, "False"], [*period, "True"]]


def test_same_schedule_never_overlaps(play, deploy, data):
    deploy("slow", "import time\ndef handler(event, context): time.sleep(1)", at(("* * * * *", {"a": "1"}), ("* * * * *", {"a": "2"})))
    rows = play((T - 60, T), (T, T + 60))
    assert sorted((row["schedule"], row["status"]) for row in rows) == [(1, 204), (1, 409), (2, 204), (2, 409)]
    assert all("ancora in corso" in row["error"] for row in rows if row["status"] == 409)
    assert {row["status"] for row in play((T + 60, T + 120))[4:]} == {204}  # it is free again


def test_a_new_version_does_not_overlap_the_old_one(play, deploy, data):
    slow = "import time\ndef handler(event, context): time.sleep(1)"
    deploy("slow", slow, at(("* * * * *", {"a": "1"})))

    async def new_version(engine):
        deploy("slow", slow, at(("0 9 * * *", {}), ("* * * * *", {"a": "1"})))
        await engine.start_due(T, T + 60)

    rows = play((T - 60, T), before_waiting=new_version)
    assert [(row["version"], row["schedule"], row["status"]) for row in sorted(rows, key=lambda row: row["status"])] == [("0001", 1, 204), ("0002", 2, 409)]


def test_every_schedule_runs_even_if_the_service_is_busy(play, deploy):
    deploy("report", OK, at(*(("0 7 * * *", {"n": str(n)}) for n in range(30))))
    rows = play((T - 60, T), concurrent=4, waiting=0)
    assert sorted((row["schedule"], row["status"]) for row in rows) == [(n, 200) for n in range(1, 31)]


def test_what_cannot_start_is_in_the_log(play, deploy, project):
    create_variables(project, "v")
    deploy("report", OK, SEVEN)
    variables_file(project, "v").unlink()
    [row] = play((T - 60, T))
    assert (row["function"], row["version"], row["schedule"], row["status"]) == ("report", "0001", 1, 500) and "«v»" in row["error"]


def test_a_broken_deployment_does_not_stop_the_others(data, deploy):
    deploy("report", OK, SEVEN)
    for name in ("a-broken", "idle", "no-version", "z-good"):
        create_deployment(data, "p", name, {"functions": {"report": "0001"}, "chains": {}, "variables": None})
        if name != "idle":
            activate(data, name, "0001")
    (data / "deployments/no-version/active").write_text("0009")
    (data / "deployments/notes.txt").write_text("")
    file = data / "deployments/a-broken/versions/0001.yaml"
    file.chmod(0o644)
    file.write_text("[")
    assert [s.release.deployment for s in due(data, T - 60, T)] == ["d", "z-good"]


@pytest.fixture
def two(data, deploy):
    """The deployments d, with report and other, and z-good, only with other. All start every minute."""
    for name in ("other", "report"):
        deploy(name, OK, at(("* * * * *", {})))
    create_deployment(data, "p", "z-good", {"functions": {"other": "0001"}, "chains": {}, "variables": None})
    activate(data, "z-good", "0001")


@pytest.fixture
def disk(monkeypatch):
    """Makes the files whose path ends in a given way unreadable. Without, they can be read again."""
    failing = []

    def check(read):
        def _read(self, *args, **more):
            if any(str(self).endswith(end) for end in failing):
                raise OSError(errno.EMFILE, "Too many open files", str(self))
            return read(self, *args, **more)

        return _read

    for name in ("read_text", "read_bytes"):
        monkeypatch.setattr(Path, name, check(getattr(Path, name)))

    def _disk(*ends):
        failing[:] = ends

    return _disk


FILES = ["/d/active", "/d/versions/0002.yaml", "/d/paused.json", "/report/versions/0001/function.yaml"]


def turns(data, count):
    """What starts in each turn, one a minute."""
    unread = {}
    for n in range(count):
        yield [(s.release.deployment, s.function) for s in due(data, T + n * 60, T + (n + 1) * 60, unread)]


@pytest.mark.parametrize("file", FILES)
def test_a_momentary_disk_error_delays_one_turn(data, two, disk, capsys, file):
    found = turns(data, 3)
    disk(file)
    assert next(found) == [("z-good", "other")]  # the others do not wait
    error = capsys.readouterr().err
    assert "«d»" in error and "Too many open files" in error and str(data) not in error
    disk()
    assert next(found) == next(found) == [("d", "other"), ("d", "report"), ("z-good", "other")]


def test_a_start_missed_for_the_disk_is_made_up_for_once(data, two, deploy, disk):
    deploy("report", OK, at(("1 7 * * *", {}), ("5 7 * * *", {})))
    found = turns(data, 4)
    disk("/d/active")
    assert ("d", "report") not in next(found)
    disk()
    assert [("d", "report") in turn for turn in found] == [True, False, False]


def test_a_lasting_disk_error_does_not_stop_the_rest(data, two, disk, capsys):
    disk(FILES[-1])
    assert list(turns(data, 4)) == [[("z-good", "other")]] + [[("d", "other"), ("z-good", "other")]] * 3
    assert len(capsys.readouterr().err.splitlines()) == 1  # not a line every minute


def test_if_no_deployment_can_be_read_the_turn_is_repeated(data, two, monkeypatch):
    def fail(folder):
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr("litefunc.deployments.os.listdir", fail)
    with pytest.raises(OSError):  # and Scheduler.run tries again: see test_turns
        due(data, T, T + 60)


def test_turns(monkeypatch, capsys, tmp_path):
    """A failed turn is tried again, a long stop is only written in the log, and a clock moved back does not stop the schedules."""
    now, asked = [T], []
    clock = iter([T + 60, T + 120, T + 180, T + 9000, T + 9060, T + 3600, T + 3660, None])

    async def next_minute():
        now[0] = next(clock)
        if now[0] is None:
            raise asyncio.CancelledError

    def fake_due(data, since, until, unread=None):
        asked.append((since - T, until - T))
        if len(asked) == 2:
            raise OSError("disk")
        return []

    monkeypatch.setattr(scheduler, "next_minute", next_minute)
    monkeypatch.setattr(scheduler, "due", fake_due)
    monkeypatch.setattr(scheduler.time, "time", lambda: now[0])

    class NoEngine:
        data = tmp_path
        options = Options()
        refresh = staticmethod(lambda: None)
        call_log = Spool(tmp_path / "calls")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(Scheduler(NoEngine()).run())
    assert asked == [(0, 60), (60, 120), (60, 180), (180, 8880), (8880, 9000), (9000, 9060), (3600, 3660)]  # the fourth is for the log
    assert "disk" in capsys.readouterr().err


def test_stop_is_in_the_log(play, deploy, data, outside):
    deploy("long", f"""
        import time
        def handler(event, context):
            for _ in range(300):
                {outside.ask("'alive'")}
                time.sleep(0.1)
    """, SEVEN)  # fmt: skip

    async def stop(engine):
        while not outside.messages:
            await asyncio.sleep(0.05)
        await engine.stop()

    [row] = play((T - 60, T), before_waiting=stop)
    assert row["status"] == 503 and "interrotta" in row["error"]
    assert saved(data)["running"] == []  # or there would be another row when it starts again
    time.sleep(0.2)  # what was said just before the end may still be on its way
    said = len(outside.messages)
    time.sleep(0.5)
    assert len(outside.messages) == said  # the function is not running any more


def test_stop_before_a_run_has_begun_is_in_the_log(play, deploy, data):
    """The turn has just created the tasks, and none has taken its first step."""
    deploy("report", OK, at(("0 7 * * *", {"n": "1"}), ("0 7 * * *", {"n": "2"})))
    rows = play((T - 60, T), before_waiting=lambda engine: engine.stop())
    assert sorted((row["schedule"], row["status"]) for row in rows) == [(1, 503), (2, 503)]
    assert all("interrotta" in row["error"] for row in rows) and saved(data)["running"] == []


def test_scheduled_run_is_retried(play, deploy, data, flaky):
    deploy("report", flaky(1), at(("0 7 * * *", {}), extra="retry: {attempts: 1, wait: 0.5}"))

    async def pause_it(engine):  # what has already started goes on to the end
        while not flaky.count():
            await asyncio.sleep(0.02)
        pause(data, "d", "report")

    rows = play((T - 60, T), before_waiting=pause_it)
    assert [(row["schedule"], row["attempt"], row["status"]) for row in rows] == [(1, 1, 500), (1, 2, 200)]


def test_an_unexpected_error_is_in_the_log(play, deploy, monkeypatch, capsys):
    deploy("report", OK, SEVEN)
    monkeypatch.setattr(Engine, "_run", lambda *args, **more: 1 / 0)
    [row] = play((T - 60, T))
    assert row["status"] == 500 and row["error"] and "ZeroDivisionError" in capsys.readouterr().err


def test_a_message_that_the_log_would_never_take(play, deploy):
    """While it waits for the log, it would stop every schedule."""
    deploy("report", "from litefunc import Response\ndef handler(event, context): return Response('', headers={'\\ud800': 'x'})", SEVEN)
    [row] = play((T - 60, T))
    assert row["status"] == 500 and row["error"] == "intestazione della risposta non valida: ?"


def test_time_zones_are_available():
    assert ZoneInfo("Europe/Rome") and ZoneInfo("America/New_York")


# ---------- what is lost while LiteFunc is off ----------


def state(data, checked, *running):
    """What the scheduler leaves on the disk when the process ends all of a sudden."""
    engine_folder(data).mkdir(parents=True, exist_ok=True)
    (engine_folder(data) / "schedules.json").write_text(json.dumps({"checked": checked, "running": running}))


def saved(data):
    file = engine_folder(data) / "schedules.json"
    return json.loads(file.read_text()) if file.exists() else {}


def last_status(data):
    """What GET /api/metrics says of the first time of report."""
    return CallLog(data / "calls.db").last_start("p", "d", "report", 1)[1]


def restarted(data, environments, now, monkeypatch, turns=1, until=None, meanwhile=None):
    """
    Starts the scheduler as the service does, for some turns, and gives back the log, oldest first. The clock starts at
    `now` and skips the wait for the next minute; for the last turn it goes to `until`, if given. In between it runs,
    or two rows could have the same time. What a turn starts ends before the next one. `meanwhile` is called before
    each turn and before the stop, with the number of turns already done.
    """
    ahead, done = now - CLOCK(), 0

    async def next_minute():
        nonlocal ahead, done
        await asyncio.gather(*engine.running)
        if meanwhile:
            meanwhile(done)
        if done == turns:
            raise asyncio.CancelledError
        done += 1
        ahead += until - time.time() if until and done == turns else 60 - time.time() % 60

    monkeypatch.setattr(scheduler, "next_minute", next_minute)
    monkeypatch.setattr(scheduler.time, "time", lambda: CLOCK() + ahead)
    engine = Scheduler(Engine(data, environments, 4, 20))

    async def service():
        with suppress(asyncio.CancelledError):
            await engine.run()
        await engine.stop()

    asyncio.run(service())
    return list(reversed(CallLog(data / "calls.db").recent()))


CUT = {
    "project": "p", "deployment": "d", "deployment_version": "0003", "function": "report", "version": "0001",
    "schedule": 2, "timezone": "Europe/Rome", "at": T - 1800,
}  # fmt: skip


def test_a_start_missed_while_off_is_in_the_log(data, environments, deploy, monkeypatch):
    deploy("report", OK, at(("0 7 * * *", {}), ("*/5 * * * *", {})))
    state(data, T - 3600)
    rows = restarted(data, environments, T + 600, monkeypatch)
    rows.sort(key=lambda r: r["schedule"])  # written in the same moment
    assert [(r["schedule"], r["status"], r["test"]) for r in rows] == [(1, 503, 0), (2, 503, 0)]  # once each, however many
    assert "2026-12-28 06:00" in rows[0]["error"] and "2026-12-28 07:10" in rows[0]["error"] and "Europe/Rome" in rows[0]["error"]
    assert (rows[0]["project"], rows[0]["deployment"], rows[0]["function"], rows[0]["version"]) == ("p", "d", "report", "0001")


@pytest.mark.parametrize("cron, checked", [
    ("0 7 * * *", T + 60),  # already looked at
    ("30 6 1 * *", T - 3600),  # monthly: nothing was due
    ("0 7 * * *", T + 9000),  # in the future: the clock was moved back
    ("0 7 * * *", -1e18),  # not a date: looking from there would fail at every turn
])  # fmt: skip
def test_nothing_is_missed(data, environments, deploy, monkeypatch, cron, checked):
    deploy("report", OK, at((cron, {})))
    state(data, checked)
    assert restarted(data, environments, T + 600, monkeypatch) == []
    assert T + 660 <= saved(data)["checked"] < T + 720  # and the turn has gone well


def test_a_paused_function_misses_nothing(data, environments, deploy, monkeypatch):
    deploy("report", OK, SEVEN)
    pause(data, "d", "report")
    state(data, T - 3600)
    assert restarted(data, environments, T + 600, monkeypatch) == []


def test_the_first_start_ever_misses_nothing(data, environments, deploy, monkeypatch, capsys):
    deploy("report", OK, SEVEN)
    assert restarted(data, environments, T + 600, monkeypatch) == []
    assert capsys.readouterr().err == ""


def test_what_was_missed_is_written_once(data, environments, deploy, monkeypatch):
    deploy("report", OK, SEVEN)
    state(data, T - 3600)
    for now, turns in ((T + 600, 0), (T + 620, 1), (T + 900, 2)):  # the first is stopped before its first turn
        [row] = restarted(data, environments, now, monkeypatch, turns)
        assert "2026-12-28 06:00" in row["error"] and "2026-12-28 07:10" in row["error"]


def test_a_schedule_activated_after_the_restart_misses_nothing(data, environments, deploy, monkeypatch):
    """Even before the first turn: when LiteFunc was off, it was not in service."""
    deploy("report", OK, SEVEN)
    state(data, T - 3600)
    before = []

    def activate_another(turns):
        if turns == 0:
            before.extend(CallLog(data / "calls.db").recent())
            deploy("other", OK, at(("*/5 * * * *", {})))

    rows = restarted(data, environments, T + 580, monkeypatch, meanwhile=activate_another)
    assert [(row["function"], row["status"]) for row in before] == [("report", 503)]
    assert [(row["function"], row["status"]) for row in rows] == [("report", 503), ("other", 200)]


def test_what_was_missed_is_written_later_if_the_disk_does_not_answer(data, environments, deploy, monkeypatch, capsys):
    deploy("report", OK, at(("0 7 * * *", {}), ("*/5 * * * *", {})))
    state(data, T - 3600)

    def restarted_badly(now, turns):
        failures = [OSError(errno.EMFILE, "Too many open files")]

        def fail_once(*args):
            if failures:
                raise failures.pop()
            return due(*args)

        monkeypatch.setattr(scheduler, "due", fail_once)
        rows = restarted(data, environments, now, monkeypatch, turns)
        assert "Too many open files" in capsys.readouterr().err
        return sorted((row["schedule"], row["status"]) for row in rows)

    assert restarted_badly(T + 600, turns=0) == []  # stopped before it could try again: not lost
    assert restarted_badly(T + 620, turns=2) == [(1, 503), (2, 503)]


def test_a_run_cut_by_a_crash_is_in_the_log(data, environments, deploy, monkeypatch):
    deploy("report", OK, SEVEN)
    state(data, T - 1800, CUT, CUT | {"schedule": 1, "at": T - 1200})
    rows = restarted(data, environments, T - 600, monkeypatch, turns=0)  # at once, before the first turn
    assert [(r["schedule"], r["status"], r["version"], r["deployment_version"]) for r in rows] == [(2, 503, "0001", "0003"), (1, 503, "0001", "0003")]
    assert "2026-12-28 06:30" in rows[0]["error"] and "2026-12-28 06:40" in rows[1]["error"] and "Europe/Rome" in rows[0]["error"]
    assert saved(data) == {"checked": pytest.approx(T - 600, abs=5), "running": []}


def test_a_run_of_a_deleted_deployment_is_in_the_log(data, environments, monkeypatch, capsys):
    state(data, T - 1800, CUT)
    [row] = restarted(data, environments, T + 600, monkeypatch)
    assert (row["project"], row["deployment"], row["function"], row["schedule"], row["status"]) == ("p", "d", "report", 2, 503)
    assert capsys.readouterr().err == ""


def test_missed_then_run(data, environments, deploy, monkeypatch):
    """An update of LiteFunc across a minute: the next start closes the alert."""
    deploy("report", OK, at(("* * * * *", {})))
    state(data, T - 60)
    assert [row["status"] for row in restarted(data, environments, T + 30, monkeypatch)] == [503, 200]
    assert last_status(data) == 200


def test_after_a_long_sleep(data, environments, deploy, monkeypatch):
    """The computer slept, and the process with it: it counts as off, except for the last LATE seconds."""
    deploy("report", OK, at(("0 9 * * *", {}), ("*/5 * * * *", {})))
    *missed, last = restarted(data, environments, T, monkeypatch, turns=2, until=T + 8 * 3600)
    assert sorted((row["schedule"], row["status"]) for row in missed) == [(1, 503), (2, 503)]
    assert all("2026-12-28 07:01" in row["error"] and "2026-12-28 14:58" in row["error"] for row in missed)
    assert (last["schedule"], last["status"]) == (2, 200)


@pytest.mark.parametrize("content", [
    "", "[]", "{", '{"checked": "x"}', '{"checked": 1, "running": [{}]}', "PRIVATE", "PRIVATE \udcff",  # the last one is not UTF-8
    *(json.dumps({"checked": 1, "running": [CUT, CUT | wrong]}) for wrong in (  # the log does not take these values
        {"schedule": 2**70}, {"schedule": []}, {"function": "\ud800"}, {"project": {}},
    )),
])  # fmt: skip
def test_a_damaged_state_starts_from_now(data, environments, deploy, monkeypatch, capsys, content):
    deploy("report", OK, SEVEN)
    engine_folder(data).mkdir(parents=True)
    (engine_folder(data) / "schedules.json").write_text(content, errors="surrogateescape")
    assert restarted(data, environments, T + 600, monkeypatch) == []
    [line] = capsys.readouterr().err.splitlines()
    assert "schedules.json" in line and "Error: " in line and "PRIVATE" not in line
    assert saved(data) == {"checked": pytest.approx(T + 660, abs=5), "running": []}


def test_a_row_refused_at_the_start_is_written_at_the_first_turn(data, environments, deploy, monkeypatch, log_takes):
    """A full disk can also be why the process ended."""
    deploy("report", OK, at(("0 7 * * *", {}), ("*/5 * * * *", {})))
    state(data, T - 1800, CUT)
    log_takes(0)
    found = []

    def free_the_disk(turns):
        found.append(len(CallLog(data / "calls.db").recent()))
        log_takes(None)

    rows = restarted(data, environments, T + 600, monkeypatch, turns=2, meanwhile=free_the_disk)
    assert found == [0, 3, 3]  # once each
    assert sorted((row["schedule"], row["status"], "Interrotta" in row["error"]) for row in rows) == [(1, 503, False), (2, 503, False), (2, 503, True)]


def test_a_row_written_late_does_not_hide_a_good_run(data, environments, deploy, monkeypatch, outside, log_takes):
    deploy("report", f"""
        def handler(event, context):  # the disk is freed while it runs: its own row could be written before the one that waits
            {outside.ask("'running'")}
            return 1
    """, at(("1 7 * * *", {})))  # fmt: skip
    state(data, T - 86400)
    log_takes(0)
    found = []
    outside.open.clear()

    def free_the_disk():
        while not outside.messages:
            time.sleep(0.01)
        log_takes(None)
        outside.open.set()

    threading.Thread(target=free_the_disk, daemon=True).start()

    def look(turns):
        found.append([row["status"] for row in CallLog(data / "calls.db").recent()])

    rows = restarted(data, environments, T + 30, monkeypatch, turns=2, meanwhile=look)
    assert found == [[], [], [200, 503]]
    assert T + 30 <= rows[0]["start"] < T + 60  # of the first attempt
    assert last_status(data) == 200


def test_a_refused_outcome_is_written_at_the_next_turn(data, environments, deploy, monkeypatch, log_takes):
    """Otherwise the last outcome known would be that of the day before."""
    deploy("report", "def handler(event, context): raise RuntimeError('no')", at(("1 7 * * *", {})))
    release = {"project": "p", "deployment": "d", "schedule": 1}
    CallLog(data / "calls.db").add("yesterday", "report", "0001", T - 86340, Outcome(200, None, {}, b"", None, "", 5), **release)
    log_takes(0)
    found = []

    def look(turns):
        found.append(last_status(data))
        if turns == 1:
            log_takes(None)

    rows = restarted(data, environments, T + 30, monkeypatch, turns=2, meanwhile=look)
    assert found == [200, 200, 500]
    assert [row["status"] for row in rows] == [200, 500] and T + 60 <= rows[1]["start"] < T + 90  # when it ran


def test_what_was_skipped_or_interrupted_waits_too(play, deploy, data, log_takes):
    deploy("report", "import time\ndef handler(event, context): time.sleep(30)", at(("* * * * *", {})))
    log_takes(0)

    async def stop(engine):
        await engine.stop()
        log_takes(None)
        engine.engine.call_log.retry()

    rows = play((T - 60, T), (T, T + 60), before_waiting=stop)
    assert [(row["status"], "ancora in corso" in row["error"], "interrotta" in row["error"]) for row in rows] == [(409, True, False), (503, False, True)]


def test_the_functions_are_stopped_before_waiting_for_the_log(play, deploy, data, monkeypatch, log_takes):
    deploy("report", "import time\ndef handler(event, context): time.sleep(30)", at(("* * * * *", {})))
    log_takes(0)
    found = []

    async def stop(engine):
        log = engine.engine.call_log
        retry = log.retry
        monkeypatch.setattr(log, "retry", lambda: (found.append((len(engine.running), saved(data)["running"])), retry()))
        await engine.stop()

    play((T - 60, T), (T, T + 60), before_waiting=stop)
    assert found == [(0, [])]


def test_only_some_rows_fit_in_the_log(data, environments, deploy, monkeypatch, log_takes):
    deploy("report", OK, at(("0 7 * * *", {}), ("*/5 * * * *", {})))
    state(data, T - 3600)
    log_takes(1)
    found = []

    def look(turns):
        found.append(sorted(row["schedule"] for row in CallLog(data / "calls.db").recent()))
        if turns == 1:
            log_takes(None)

    restarted(data, environments, T + 600, monkeypatch, turns=3, meanwhile=look)
    assert found == [[1], [1], [1, 2], [1, 2]]


def test_a_refused_row_is_tried_again_before_the_stop(data, environments, deploy, monkeypatch, log_takes):
    """Whoever frees the disk may then restart the service."""
    deploy("report", OK, SEVEN)
    state(data, T - 3600)
    log_takes(0)
    [row] = restarted(data, environments, T + 600, monkeypatch, turns=0, meanwhile=lambda turns: log_takes(None))
    assert row["status"] == 503


def test_the_functions_start_even_if_the_log_refuses_every_row(data, environments, deploy, monkeypatch, capsys, flaky, log_takes):
    deploy("report", flaky(0), at(("* * * * *", {}), *((f"{n} 6 * * *", {}) for n in range(1, 20))))
    state(data, T - 3600)
    log_takes(0)
    assert restarted(data, environments, T + 600, monkeypatch, turns=2) == []
    assert flaky.count() == 2
    assert len(capsys.readouterr().err.splitlines()) < 20  # not one for each row at every turn


def test_the_state_cannot_be_saved(play, deploy, data, capsys):
    deploy("report", OK, at(("* * * * *", {})))
    (engine_folder(data) / "schedules.json").mkdir(parents=True)
    assert [row["status"] for row in play((T - 60, T))] == [200]
    [line] = capsys.readouterr().err.splitlines()  # not one each time
    assert "schedules.json" in line and str(data) not in line


def test_the_state_on_disk(play, deploy, data):
    deploy("report", OK, at(("0 8 * * *", {}), ("0 7 * * *", {})))
    found = []

    async def look(engine):  # nothing has begun yet: what starts is on the disk first
        found.extend((saved(data), engine.engine))

    play((T - 60, T), before_waiting=look)
    assert found[0] == {"checked": T, "running": [CUT | {"deployment_version": "0001", "at": T}]}
    assert found[1].schedules_checked == T
    assert saved(data) == {"checked": T, "running": []}


def test_a_run_that_ends_during_a_turn(play, deploy, data, monkeypatch):
    """What it saves does not say that the turn is over: after a crash, the starts of that turn would be lost."""
    deploy("report", OK, at(("* * * * *", {})))
    found = []

    def slow_due(data, since, until, unread):
        if until > T:  # the second turn waits for the end of what the first has started
            for _ in range(500):
                if saved(data).get("running") == []:
                    found.append(saved(data)["checked"])
                    break
                time.sleep(0.02)
        return due(data, since, until, unread)

    monkeypatch.setattr(scheduler, "due", slow_due)
    assert [row["status"] for row in play((T - 60, T), (T, T + 60))] == [200, 200]
    assert found == [T]


# ---------- all the schedules stopped together ----------


def options(data, **chosen):
    data.mkdir(exist_ok=True)
    (data / "settings.json").write_text(json.dumps(chosen))


def test_the_schedules_stop_when_the_file_says_so(data, environments, deploy, monkeypatch):
    """The console writes it, and it is another program."""
    deploy("report", OK, at(("* * * * *", {})))
    state(data, T)
    rows = restarted(data, environments, T, monkeypatch, turns=3, meanwhile=lambda turns: turns == 1 and options(data, schedules_stopped="2026-12-27T10:00:00Z"))
    assert [row["status"] for row in rows] == [200]


def test_with_every_schedule_stopped_nothing_starts(data, environments, deploy, monkeypatch):
    """Also after a restart, and without rows about what is missed: it is what the user wants."""
    deploy("report", OK, at(("* * * * *", {})))
    state(data, T - 3600)
    options(data, schedules_stopped="2026-12-27T10:00:00Z")
    assert restarted(data, environments, T, monkeypatch, turns=3) == []
    assert saved(data)["checked"] >= T + 120


def test_a_run_cut_short_is_in_the_log_even_if_the_schedules_are_stopped(data, environments, monkeypatch):
    state(data, T - 1800, CUT)
    options(data, schedules_stopped="2026-12-27T10:00:00Z")
    [row] = restarted(data, environments, T, monkeypatch)
    assert row["status"] == 503 and "Interrotta" in row["error"]


def test_schedules_start_again_from_the_next_turn(data, environments, deploy, monkeypatch):
    """What was due meanwhile is not made up for, and a function stopped by itself stays so."""
    deploy("report", OK, at(("* * * * *", {})))
    deploy("other", OK, at(("* * * * *", {})))
    pause(data, "d", "other")
    options(data, schedules_stopped="2026-12-27T10:00:00Z")
    engines = []
    init = scheduler.Scheduler.__init__
    monkeypatch.setattr(scheduler.Scheduler, "__init__", lambda self, engine: engines.append(engine) or init(self, engine))

    def meanwhile(turns):
        if turns == 3:
            engines[0].set_options(replace(engines[0].options, schedules_stopped=None))

    rows = restarted(data, environments, T, monkeypatch, turns=5, meanwhile=meanwhile)
    assert [(row["function"], row["status"]) for row in rows] == [("report", 200)] * 2


def test_the_log_is_in_the_language_of_the_server(data, environments, deploy, monkeypatch):
    deploy("report", OK, at(("* * * * *", {})))
    state(data, T - 3600, CUT)
    options(data, language="en")
    rows = restarted(data, environments, T, monkeypatch)
    assert [row["error"].split(":")[0] for row in rows if row["error"]] == ["Interrupted", "It did not start"]


def test_the_language_can_change_while_it_runs(data, environments, deploy, monkeypatch):
    deploy("report", "def handler(event, context): raise ValueError", at(("* * * * *", {})))
    engines = []
    init = scheduler.Scheduler.__init__
    monkeypatch.setattr(scheduler.Scheduler, "__init__", lambda self, engine: engines.append(engine) or init(self, engine))

    def meanwhile(turns):
        if turns == 1:
            engines[0].set_options(Options(language="en"))

    rows = restarted(data, environments, T, monkeypatch, turns=2, meanwhile=meanwhile)
    assert ["riga" in row["error"] for row in rows] == [True, False] and "line 1" in rows[1]["error"]
