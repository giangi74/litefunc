"""
Starts the functions that have a schedule. What is in service is read again every minute, so activating a version or
stopping a function needs nothing else.
"""

import asyncio
import time
import traceback
from dataclasses import dataclass
from pathlib import Path

from litefunc.deployments import Release, active_releases, paused, scheduled
from litefunc.i18n import t
from litefunc.schedules import Time, next_run

LATE = 120  # seconds: a turn can be this late; after a longer stop, what was missed is not made up for


@dataclass(frozen=True)
class Start:
    release: Release
    function: str
    number: int  # the place of the time in the settings, from 1
    time: Time


def due(data: Path, since: float, until: float) -> list[Start]:
    """What starts after `since` and not later than `until`, once for each time."""
    found = []
    for release in active_releases(data):
        stopped = paused(data, release)
        for name, schedule in scheduled(data, release).items():
            if name not in stopped:
                for number, item in enumerate(schedule.times, 1):
                    if next_run(item.cron, schedule.timezone, since) <= until:
                        found.append(Start(release, name, number, item))
    return found


async def next_minute() -> None:
    await asyncio.sleep(60 - time.time() % 60)


def _same(a: Start, b: Start) -> bool:
    """The same time of the same function, even if a new version has moved it to another place."""
    return (a.release.deployment, a.function, a.time) == (b.release.deployment, b.function, b.time)


class Scheduler:
    def __init__(self, engine):
        self.engine = engine
        self.running: dict[asyncio.Task, Start] = {}

    async def start_due(self, since: float, until: float) -> None:
        for start in await asyncio.to_thread(due, self.engine.data, since, until):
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
