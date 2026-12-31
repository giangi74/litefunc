"""When a function starts by itself, and how it tries again after an error: two of its settings."""

import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from itertools import product
from zoneinfo import ZoneInfo

from litefunc.i18n import t

MAX_ATTEMPTS = 10
MAX_WAIT = 3600  # seconds
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
DAYS = ("sun", "mon", "tue", "wed", "thu", "fri", "sat")
FIELDS = ((0, 59, ()), (0, 23, ()), (1, 31, ()), (1, 12, MONTHS), (0, 7, DAYS))  # lowest, highest, names from the lowest


@dataclass(frozen=True)
class Time:
    cron: str
    params: dict[str, str | list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class Schedule:
    timezone: str
    times: tuple[Time, ...]


@dataclass(frozen=True)
class Retry:
    attempts: int  # after the first
    wait: float = 10  # seconds
    policy: str = "fixed"

    def __post_init__(self):
        numbers = (
            type(self.attempts) is int and 1 <= self.attempts <= MAX_ATTEMPTS
            and type(self.wait) in (int, float) and math.isfinite(self.wait) and 0 <= self.wait <= MAX_WAIT
        )  # fmt: skip
        if not numbers or self.policy not in ("fixed", "doubling"):
            raise ValueError(t("retry.shape", attempts=MAX_ATTEMPTS, wait=MAX_WAIT))

    def delay(self, number: int) -> float:
        """Seconds to wait after an attempt that failed. The first is number 1."""
        return self.wait if self.policy == "fixed" else min(self.wait * 2 ** (number - 1), MAX_WAIT)


def is_params(value: object) -> bool:
    """Like the parameters of an address: each value is a text or a list of texts."""
    return isinstance(value, dict) and all(
        isinstance(v, str) or (isinstance(v, list) and all(isinstance(text, str) for text in v)) for v in value.values()
    )


def parse_retry(data: object) -> Retry:
    if not isinstance(data, dict) or "attempts" not in data or data.keys() - {"attempts", "wait", "policy"}:
        raise ValueError(t("retry.shape", attempts=MAX_ATTEMPTS, wait=MAX_WAIT))
    return Retry(**data)


def parse_schedule(data: object) -> Schedule:
    """ValueError explains what is wrong, and in which of the times."""
    if not isinstance(data, dict) or data.keys() - {"timezone", "times"} or not isinstance(data.get("times"), list) or not data["times"]:
        raise ValueError(t("schedule.shape"))
    timezone, times = data.get("timezone"), []
    _zone(timezone)
    for number, item in enumerate(data["times"], 1):
        try:
            time = _parse_time(item)
            next_run(time.cron, timezone, 0)
            if time in times:
                raise ValueError(t("schedule.repeated"))
        except ValueError as e:
            raise ValueError(t("schedule.item", number=number, message=e)) from e
        times.append(time)
    return Schedule(timezone, tuple(times))


def _parse_time(item: object) -> Time:
    if not isinstance(item, dict) or not isinstance(item.get("cron"), str) or item.keys() - {"cron", "params"}:
        raise ValueError(t("schedule.shape"))
    params = item.get("params") or {}
    if not is_params(params):
        raise ValueError(t("chain.step_params"))
    return Time(item["cron"], params)


def _zone(name: object) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (TypeError, ValueError, KeyError, OSError):  # OSError: a folder, such as "Europe"
        raise ValueError(t("schedule.timezone", name=name or "")) from None


def _values(text: str, low: int, high: int, names: tuple[str, ...]) -> set[int]:
    """The numbers that a field of a cron expression stands for."""

    def number(word: str) -> int:
        value = names.index(word.lower()) + low if word.lower() in names else int(word) if re.fullmatch("[0-9]{1,2}", word) else -1
        if not low <= value <= high:
            raise ValueError(word)
        return value

    found = set()
    for item in text.split(","):
        span, slash, step = item.partition("/")
        if slash and not re.fullmatch("[1-9][0-9]?", step):
            raise ValueError(item)
        start, dash, end = span.partition("-")
        if span == "*":
            first, last = low, high
        else:
            first = number(start)
            last = number(end) if dash else high if slash else first
            if dash and names is DAYS and last == 0:  # Sunday also ends the week
                last = 7
        if last < first:
            raise ValueError(item)
        found.update(range(first, last + 1, int(step or 1)))
    return found


def next_run(cron: str, timezone: str, after: float) -> float:
    """The first start later than `after`, both in seconds from the epoch. ValueError if there is none."""
    return _run(cron, timezone, after, 1)


def last_run(cron: str, timezone: str, until: float) -> float:
    """The last start not later than `until`, both in seconds from the epoch. ValueError if there is none."""
    return _run(cron, timezone, until, -1)


def _run(cron: str, timezone: str, moment: float, step: int) -> float:
    """The closest start, looking a day at a time forwards (1) or backwards (-1)."""
    zone, parts = _zone(timezone), cron.split()
    try:
        minutes, hours, days, months, weekdays = (_values(part, *limits) for part, limits in zip(parts, FIELDS, strict=True))
    except ValueError:
        raise ValueError(t("schedule.cron", cron=cron)) from None
    weekdays = {day % 7 for day in weekdays}
    either = not parts[2].startswith("*") and not parts[4].startswith("*")  # with both days given, cron wants one of them
    day = datetime.fromtimestamp(moment, zone).date()
    for _ in range(366 * 40):  # 29 February on a given day of the week can be forty years away
        in_month, in_week = day.day in days, day.isoweekday() % 7 in weekdays
        if day.month in months and (in_month or in_week if either else in_month and in_week):
            starts = []
            for hour, minute in product(hours, minutes):
                # a time that does not exist when the clocks go forward becomes one hour later, and its second one is not after it
                first, second = (datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone, fold=fold).timestamp() for fold in (0, 1))
                # when they go back an hour comes twice: a fixed time runs once, one that holds at every hour keeps its pace
                starts += [first, second] if len(hours) == 24 and second > first else [first]
            if step > 0 and (later := [start for start in starts if start > moment]):
                return min(later)
            if step < 0 and (earlier := [start for start in starts if start <= moment]):
                return max(earlier)
        day += timedelta(step)
    raise ValueError(t("schedule.never", cron=cron))
