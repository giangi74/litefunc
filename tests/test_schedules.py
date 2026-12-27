from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from litefunc.schedules import Retry, next_run


def runs(cron, start, count, zone="Europe/Rome"):
    after, found = datetime.fromisoformat(start).replace(tzinfo=ZoneInfo(zone)).timestamp(), []
    for _ in range(count):
        after = next_run(cron, zone, after)
        found.append(datetime.fromtimestamp(after, ZoneInfo(zone)).strftime("%d-%m-%Y %H:%M%z"))
    return found


@pytest.mark.parametrize("cron, start, expected", [
    ("0 7 * * 1-5", "2027-01-01T08:00", ["04-01-2027 07:00+0100", "05-01-2027 07:00+0100"]),
    ("30 6 1 * *", "2026-12-27T12:00", ["01-01-2027 06:30+0100", "01-02-2027 06:30+0100"]),
    ("0 0 31 * *", "2027-01-31T00:00", ["31-03-2027 00:00+0200", "31-05-2027 00:00+0200"]),
    ("0 0 29 2 *", "2026-12-27T12:00", ["29-02-2028 00:00+0100", "29-02-2032 00:00+0100"]),
    ("0 9 1 * mon", "2026-12-27T12:00", ["28-12-2026 09:00+0100", "01-01-2027 09:00+0100", "04-01-2027 09:00+0100"]),  # one of the two is enough
    ("0 9 * * SAT-SUN", "2026-12-27T12:00", ["02-01-2027 09:00+0100", "03-01-2027 09:00+0100"]),
    ("30 2 * * *", "2027-03-27T12:00", ["28-03-2027 03:30+0200", "29-03-2027 02:30+0200"]),  # 02:30 does not exist
    ("30 2 * * *", "2027-10-30T12:00", ["31-10-2027 02:30+0200", "01-11-2027 02:30+0100"]),  # 02:30 comes twice
    ("*/30 * * * *", "2027-10-31T01:30", ["31-10-2027 02:00+0200", "31-10-2027 02:30+0200", "31-10-2027 02:00+0100", "31-10-2027 02:30+0100"]),
])  # fmt: skip
def test_next_runs(cron, start, expected):
    assert runs(cron, start, len(expected)) == expected


@pytest.mark.parametrize("cron", [
    "", "* * * *", "* * * * * *", "60 * * * *", "0 24 * * *", "0 0 0 * *", "0 0 * 13 *", "0 0 * * 8", "a * * * *",
    "*/0 * * * *", "5-1 * * * *", "-1 * * * *", "1,,2 * * * *", "٣ * * * *", "@daily", "0 0 30 2 *",
])  # fmt: skip
def test_wrong_crons(cron):
    with pytest.raises(ValueError):
        next_run(cron, "Europe/Rome", 0)


def test_delays():
    assert [Retry(3, 10, "doubling").delay(n) for n in (1, 2, 3)] == [10, 20, 40]
    assert [Retry(3, 10).delay(n) for n in (1, 2)] == [10, 10]
    assert Retry(10, 3000, "doubling").delay(9) == 3600
