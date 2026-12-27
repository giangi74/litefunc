"""
Starts the functions that have a schedule. What is in service is read again every minute, so activating a version or
stopping a function needs nothing else.
"""

import asyncio
import sys
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from litefunc.deployments import Release, active_release, deployment_names, paused, scheduled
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
        Start(release, name, number, item)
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


class Scheduler:
    def __init__(self, engine):
        self.engine = engine
        self.running: dict[asyncio.Task, Start] = {}
        self.unread: dict[str, float] = {}  # see due

    async def start_due(self, since: float, until: float) -> None:
        for start in await asyncio.to_thread(due, self.engine.data, since, until, self.unread):
            if any(_same(start, other) for other in self.running.values()):
                self.engine.not_run(start, 409, t("schedule.still_running"))
                continue
            task = asyncio.create_task(self.engine.run_scheduled(start))
            self.running[task] = start
            task.add_done_callback(self.running.pop)

    async def run(self) -> None:
        last = time.time()
        while True:
            await next_minute()
            now = time.time()
            if now <= last:
                if last - now > LATE:  # someone has moved the clock back
                    last = now
                continue
            try:
                await self.start_due(max(last, now - LATE), now)
                last = now  # not after an error: the next turn tries these minutes again
            except Exception:
                traceback.print_exc()

    async def stop(self) -> None:
        """Interrupts what is running, which writes it in the log."""
        for task in self.running:
            task.cancel()
        await asyncio.gather(*self.running, return_exceptions=True)
