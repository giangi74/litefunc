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
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from litefunc.deployments import Release, _replace, active_release, deployment_names, paused, scheduled
from litefunc.functions import EngineError
from litefunc.i18n import t
from litefunc.schedules import Time, next_run

LATE = 120  # seconds: a turn can be this late; after a longer stop, what was missed is not made up for


@dataclass(frozen=True)
class Start:
    release: Release
    function: str
    number: int  # the place of the time in the settings, from 1
    time: Time
    timezone: str
    at: float  # the end of the turn it belongs to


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
        Start(release, name, number, item, schedule.timezone, until)
        for name, schedule in scheduled(data, release, errors).items()
        if name not in stopped
        for number, item in enumerate(schedule.times, 1)
        if next_run(item.cron, schedule.timezone, since) <= until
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
        self.file = engine.data / "schedules.json"
        self.checked = time.time()  # what was due until then has started, or is in the log, or in `lost`
        self.saved = True  # false while the state cannot be written
        # the rows that the log has not taken yet, each with the reason and the moment of the first attempt
        # shortcut: in memory, so they end with the process; save them in the state if that ever happens
        self.lost: list[tuple[Start, str, float]] = []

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
            print(t("schedule.state_unreadable", reason=getattr(e, "strerror", None) or repr(e)), file=sys.stderr)
        self._log_lost(cut)
        self._save()
        return self.checked

    def _log_lost(self, found: Iterable[tuple[Start, str]] = ()) -> None:
        """
        One row for each start that was lost, and for those that the log has refused until now. Even if written later, a
        row has the time of its first attempt: with a later one, it would hide a good run that began in the meantime.
        """
        now = time.time()
        self.lost += [(start, reason, now) for start, reason in found]
        while self.lost:
            start, reason, moment = self.lost[0]
            if not self.engine.not_run(start, 503, reason, moment):
                return  # all of them at the next turn: with a locked file, each attempt stops the service for seconds
            del self.lost[0]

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
            _replace(self.file, json.dumps({"checked": self.checked, "running": running}))
            self.saved = True
        except OSError as e:  # the functions start anyway
            if self.saved:  # not a line every minute
                print(t("schedule.state_not_saved", reason=e.strerror), file=sys.stderr)
            self.saved = False

    def _ended(self, task: asyncio.Task) -> None:
        del self.running[task]
        self._save()

    async def log_missed(self, since: float, until: float) -> None:
        """One row for each time that was due, however many starts it has lost."""
        missed = await asyncio.to_thread(due, self.engine.data, since, until)
        self._log_lost([
            (start, t("schedule.missed", since=_moment(since, start.timezone), until=_moment(until, start.timezone), timezone=start.timezone))
            for start in missed
        ])  # fmt: skip
        self.checked = until
        self._save()

    async def start_due(self, since: float, until: float) -> None:
        for start in await asyncio.to_thread(due, self.engine.data, since, until, self.unread):
            if any(_same(start, other) for other in self.running.values()):
                self.engine.not_run(start, 409, t("schedule.still_running"))
                continue
            task = asyncio.create_task(self.engine.run_scheduled(start))
            self.running[task] = start
            task.add_done_callback(self._ended)
        self.checked = self.engine.schedules_checked = until
        self._save()  # nothing has begun yet: from here on, a sudden stop leaves a trace

    async def run(self) -> None:
        last, floor = self.recover(), time.time()  # what was missed before now is not made up for
        try:
            if last < floor:  # at once: at the first turn there could be schedules that were not in service then
                await self.log_missed(last, floor)
                last = floor
        except Exception:  # the first turn tries again
            traceback.print_exc()
        while True:
            await next_minute()
            now = time.time()
            if now <= max(last, floor):
                if max(last, floor) - now > LATE:  # someone has moved the clock back
                    last = floor = now
                continue
            try:
                since = max(last, floor, now - LATE)
                if last < since:
                    await self.log_missed(last, since)
                    last = since  # even if the rest fails: once is enough
                else:
                    self._log_lost()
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
        self._log_lost()  # the last chance. After the rest, which must not wait for it
