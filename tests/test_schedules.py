from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from litefunc.schedules import Retry, last_run, next_run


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


@pytest.mark.parametrize("cron, until, expected", [
    ("0 7 * * 1-5", "2026-12-28T06:59", "25-12-2026 07:00+0100"),  # a Monday: the last one was on Friday
    ("0 7 * * 1-5", "2026-12-28T07:00", "28-12-2026 07:00+0100"),  # the moment itself counts
    ("0 7,19 * * *", "2026-12-28T18:59", "28-12-2026 07:00+0100"),
    ("0 0 29 2 *", "2026-12-27T12:00", "29-02-2024 00:00+0100"),
    ("30 2 * * *", "2027-03-28T12:00", "28-03-2027 03:30+0200"),  # 02:30 does not exist
])  # fmt: skip
def test_last_runs(cron, until, expected):
    zone = ZoneInfo("Europe/Rome")
    found = last_run(cron, "Europe/Rome", datetime.fromisoformat(until).replace(tzinfo=zone).timestamp())
    assert datetime.fromtimestamp(found, zone).strftime("%d-%m-%Y %H:%M%z") == expected


# in Havana the clocks change at midnight, on Lord Howe by half an hour, in Nuuk they skip the last hour of a Saturday
@pytest.mark.parametrize("zone", ["Europe/Rome", "UTC", "America/Havana", "Australia/Lord_Howe", "America/Nuuk"])
@pytest.mark.parametrize("cron", ["*/15 * * * *", "30 2 * * *", "0 7,19 * * *", "30 23 * * *", "0 0 * * *", "0 9 1 * mon"])
def test_what_follows_the_last_run_is_the_next_one(cron, zone):
    """Between a period and the next there is no hole and no overlap, also when the clocks change."""
    place = ZoneInfo(zone)
    days = [datetime(2024, 1, 1, tzinfo=place) + timedelta(n) for n in range(365)]  # in the past: the rules of a zone can still change
    changes = [day for day in days if day.utcoffset() != (day + timedelta(1)).utcoffset()]
    assert len(changes) == (0 if zone == "UTC" else 2)
    for day in changes or days[:1]:
        before = next_run(cron, zone, (day - timedelta(1)).timestamp())
        for _ in range(300 if cron.startswith("*/15") else 4):
            after = next_run(cron, zone, before)
            assert last_run(cron, zone, after) == after
            assert last_run(cron, zone, after - 1) == before
            before = after


@pytest.mark.parametrize("cron", [
    "", "* * * *", "* * * * * *", "60 * * * *", "0 24 * * *", "0 0 0 * *", "0 0 * 13 *", "0 0 * * 8", "a * * * *",
    "*/0 * * * *", "5-1 * * * *", "-1 * * * *", "1,,2 * * * *", "٣ * * * *", "@daily", "0 0 30 2 *",
])  # fmt: skip
def test_wrong_crons(cron):
    with pytest.raises(ValueError):
        next_run(cron, "Europe/Rome", 0)
    with pytest.raises(ValueError):
        last_run(cron, "Europe/Rome", 0)


def test_a_time_that_does_not_exist_is_not_a_start():
    zone = ZoneInfo("America/Havana")  # on 10 March 2024 the clocks went from midnight to one o'clock
    start = next_run("0 * * * 0", "America/Havana", datetime(2024, 3, 9, 12, tzinfo=zone).timestamp())
    assert datetime.fromtimestamp(start, zone).strftime("%Y-%m-%d %H:%M") == "2024-03-10 01:00"  # and not Saturday at 23:00


@pytest.mark.parametrize("cron", ["0 0 */31 3 4", "0 0 */31 3 0"])
def test_a_rare_time_is_always_found(cron):
    """The first of March on a given day of the week: it can take more than ten years. An error would stop every schedule."""
    for year in range(2000, 2060):
        now = datetime(year, 6, 1, tzinfo=UTC).timestamp()
        assert last_run(cron, "UTC", now) < now < next_run(cron, "UTC", now)


def test_delays():
    assert [Retry(3, 10, "doubling").delay(n) for n in (1, 2, 3)] == [10, 20, 40]
    assert [Retry(3, 10).delay(n) for n in (1, 2)] == [10, 10]
    assert Retry(10, 3000, "doubling").delay(9) == 3600
