"""
Starts the functions that have a schedule. What is in service is read again every minute, so activating a version or
stopping a function needs nothing else. What was due while the service was off does not start: it is only written in the
log, as soon as the service is back.
"""

import asyncio
import json
import sys
import time
import traceback
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from litefunc.deployments import Release, _replace, active_release, deployment_names, paused, scheduled
from litefunc.functions import EngineError, explained
from litefunc.i18n import language, t
from litefunc.schedules import Time, last_run
from litefunc.state import engine_folder

LATE = 120  # seconds: a turn can be this late; after a longer stop, what was missed is not made up for


@dataclass(frozen=True)
class Start:
    release: Release
    function: str
    number: int  # the place of the time in the settings, from 1
    time: Time
    timezone: str
    at: float  # the end of the turn it belongs to
    due: float = 0  # the planned moment, unknown for a run that was cut short
    previous: float = 0  # the planned start before it, of the same time


def due(data: Path, since: float, until: float, unread: dict[str, float] | None = None) -> list[Start]:
    """
    What starts after `since` and not later than `until`, once for each time.

    `unread` keeps, from one turn to the next, the deployments that the disk did not let read, each with the moment its
    next turn starts from. The first time the whole deployment waits for the next turn; if the error lasts, what can be
    read starts anyway.
    """
    unread = {} if unread is None else unread
    found = []
    for name in deployment_names(data):
        errors = []
        starts = _due_in(data, name, max(unread[name], until - LATE) if name in unread else since, until, errors)
        error = _disk_error(errors)
        if error and name not in unread:
            unread[name] = since
            print(t("schedule.unread", name=name, reason=error.strerror), file=sys.stderr)
            continue
        if error:
            unread[name] = until
        else:
            unread.pop(name, None)
        found += starts
    return found


def _due_in(data: Path, deployment: str, since: float, until: float, errors: list) -> list[Start]:
    """What cannot be read is left out, with the reason in `errors`: the console shows it too."""
    try:
        release = active_release(data, deployment)
    except EngineError as e:
        errors.append(e)
        return []
    stopped = paused(data, release, errors)
    return [
        # what a turn starts from is where the one before ended: their periods leave no hole. A late turn has one for all it has lost
        Start(release, name, number, item, schedule.timezone, until, planned, last_run(item.cron, schedule.timezone, since))
        for name, schedule in scheduled(data, release, errors).items()
        if name not in stopped
        for number, item in enumerate(schedule.times, 1)
        if (planned := last_run(item.cron, schedule.timezone, until)) > since
    ]


def _disk_error(errors: list) -> OSError | None:
    """An error that may be gone at the next turn, unlike a missing file or a wrong content."""
    for e in errors:
        while e and not isinstance(e, OSError):
            e = e.__cause__
        if e and not isinstance(e, FileNotFoundError):
            return e
    return None


async def next_minute() -> None:
    await asyncio.sleep(60 - time.time() % 60)


def _same(a: Start, b: Start) -> bool:
    """The same time of the same function, even if a new version has moved it to another place."""
    return (a.release.deployment, a.function, a.time) == (b.release.deployment, b.function, b.time)


def _moment(at: float, timezone: str) -> str:
    return datetime.fromtimestamp(at, ZoneInfo(timezone)).strftime("%Y-%m-%d %H:%M")


class Scheduler:
    def __init__(self, engine):
        self.engine = engine
        self.running: dict[asyncio.Task, Start] = {}
        self.unread: dict[str, float] = {}  # see due
        self.file = engine_folder(engine.data) / "schedules.json"
        self.checked = time.time()  # what was due until then has started, or is in the log, or waits for it
        self.saved = True  # false while the state cannot be written

    def recover(self) -> float:
        """
        Writes in the log the runs cut short when the process ended all of a sudden. Returns since when nobody has looked
        at the times: from now, if it is not known.
        """
        self.checked, cut = time.time(), []
        try:
            state = json.loads(self.file.read_bytes())
            known = 0 <= state["checked"] <= self.checked  # not if the clock was moved back
            for run in state["running"]:  # the deployment may no longer exist: what the log needs is all here
                names = [run[key] for key in ("project", "deployment", "deployment_version", "function", "version")]
                "".join(names).encode()  # what SQLite would never take fails here, and so does a number too large
                if not 0 < run["schedule"] < 2**63:
                    raise ValueError("schedule")
                release = Release(run["project"], {run["function"]: run["version"]}, deployment=run["deployment"], version=run["deployment_version"])
                start = Start(release, run["function"], run["schedule"], Time(""), run["timezone"], run["at"])
                cut.append((start, t("schedule.cut", time=_moment(start.at, start.timezone), timezone=start.timezone)))
            if known:
                self.checked = state["checked"]
        except FileNotFoundError:  # the first time
            pass
        except Exception as e:  # whatever it contains, the functions must start
            cut = []
            print(t("schedule.state_unreadable", reason=explained(e)), file=sys.stderr)
        for start, reason in cut:
            self.engine.not_run(start, 503, reason)
        self._save()
        return self.checked

    def _save(self) -> None:
        running = [
            {
                "project": start.release.project, "deployment": start.release.deployment, "deployment_version": start.release.version,
                "function": start.function, "version": start.release.functions[start.function],
                "schedule": start.number, "timezone": start.timezone, "at": start.at,
            }
            for start in self.running.values()
        ]  # fmt: skip
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            _replace(self.file, json.dumps({"checked": self.checked, "running": running}))
            self.saved = True
        except OSError as e:  # the functions start anyway
            if self.saved:  # not a line every minute
                print(t("schedule.state_not_saved", reason=e.strerror), file=sys.stderr)
            self.saved = False

    def _stopped(self) -> bool:
        return self.engine.options.schedules_stopped is not None

    def _speak(self) -> None:
        """Nobody asks for a language here: what goes in the log is in that of the server, if someone has chosen it."""
        if self.engine.options.language:
            language.set(self.engine.options.language)

    def _ended(self, task: asyncio.Task) -> None:
        del self.running[task]
        self._save()

    async def log_missed(self, since: float, until: float) -> None:
        """One row for each time that was due, however many starts it has lost. None if the user has stopped them all."""
        missed = [] if self._stopped() else await asyncio.to_thread(due, self.engine.data, since, until)
        for start in missed:
            zone = start.timezone
            self.engine.not_run(start, 503, t("schedule.missed", since=_moment(since, zone), until=_moment(until, zone), timezone=zone))
        self.checked = until
        self._save()

    async def start_due(self, since: float, until: float) -> None:
        if self._stopped():
            starts = []
            self.unread.clear()  # what they had left behind is not made up for
        else:
            starts = await asyncio.to_thread(due, self.engine.data, since, until, self.unread)
        for start in starts:
            if any(_same(start, other) for other in self.running.values()):
                self.engine.not_run(start, 409, t("schedule.still_running"))
                continue
            task = asyncio.create_task(self.engine.run_scheduled(start))
            self.running[task] = start
            task.add_done_callback(self._ended)
        self.checked = self.engine.schedules_checked = until
        self._save()  # nothing has begun yet: from here on, a sudden stop leaves a trace

    async def run(self) -> None:
        floor = time.time()  # what was missed before now is not made up for. First of all: a locked log takes seconds
        self._speak()
        last = self.recover()
        try:
            if last < floor:  # at once: at the first turn there could be schedules that were not in service then
                await self.log_missed(last, floor)
                last = floor
        except Exception:  # the first turn tries again
            traceback.print_exc()
        while True:
            await next_minute()
            self.engine.refresh()
            self._speak()
            now = time.time()
            if now <= max(last, floor):
                if max(last, floor) - now > LATE:  # someone has moved the clock back
                    last = floor = now
                continue
            try:
                self.engine.call_log.retry()
                since = max(last, floor, now - LATE)
                if last < since:
                    await self.log_missed(last, since)
                    last = since  # even if the rest fails: once is enough
                await self.start_due(since, now)
                last = now  # not after an error: the next turn tries these minutes again
            except Exception:
                traceback.print_exc()

    async def stop(self) -> None:
        """Interrupts what is running, which writes it in the log."""
        await asyncio.sleep(0)  # a task cancelled before its first step would write nothing
        for task in self.running:
            task.cancel()
        await asyncio.gather(*self.running, return_exceptions=True)
        self._save()
        self.engine.call_log.retry()  # the last chance. After the rest, which must not wait for it
