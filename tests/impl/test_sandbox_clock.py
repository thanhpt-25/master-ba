"""The clock policy of the IT and ST steps (spec 45 section 6)."""

import datetime as dt
from zoneinfo import ZoneInfoNotFoundError

import pytest

from masterba.models import ProjectConfig
from masterba.models.sandbox_clock import SandboxClock, faketime_env, zone

JST = dt.timezone(dt.timedelta(hours=9))


def _jst(day: int, hour: int, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=JST)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (_jst(21, 11), None),  # Monday 11:00: inside the window, the real clock
        (_jst(21, 15, 59), None),
        (_jst(21, 16), _jst(21, 10)),  # Monday 16:00: same day 10:00
        (_jst(21, 23), _jst(21, 10)),
        (_jst(21, 7), _jst(18, 10)),  # Monday 7:00: the Friday before
        (_jst(19, 22), _jst(18, 10)),  # Saturday night: Friday
        (_jst(20, 12), _jst(18, 10)),  # Sunday noon: Friday
        (_jst(23, 3), _jst(22, 10)),  # Wednesday 3:00: Tuesday
    ],
)
def test_auto_moves_the_clock_into_the_working_hours(
    now: dt.datetime, expected: dt.datetime | None
) -> None:
    got = SandboxClock("auto", "Asia/Tokyo").resolve(now.astimezone(dt.UTC))
    assert got == (None if expected is None else expected.astimezone(dt.UTC))


def test_the_time_zone_of_the_project_decides_the_working_hours() -> None:
    monday_noon_utc = dt.datetime(2026, 12, 21, 12, 0, tzinfo=dt.UTC)  # 21:00 JST, 12:00 London
    assert SandboxClock("auto", "Europe/London").resolve(monday_noon_utc) is None
    assert SandboxClock("auto", "Asia/Tokyo").resolve(monday_noon_utc) is not None


def test_real_and_fixed_policies() -> None:
    now = _jst(19, 22)
    assert SandboxClock().resolve(now) is None
    fixed = SandboxClock("2026-12-21T09:30:00+09:00").resolve(now)
    assert fixed == dt.datetime(2026, 12, 21, 0, 30, tzinfo=dt.UTC)
    # the distance, the same in every process: a start (`@...`) begins again in each one
    assert faketime_env(fixed, now)["FAKETIME"] == f"{round((fixed - now).total_seconds()):+d}"
    assert faketime_env(now + dt.timedelta(hours=1), now)["FAKETIME"] == "+3600"


@pytest.mark.parametrize("bad", ["sometimes", "2026-12-21T09:30:00", "not-a-time"])
def test_a_bad_policy_is_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        SandboxClock(bad)


def test_project_config_holds_the_policy_and_checks_it() -> None:
    config = ProjectConfig(project_id="PRJ-001", company_id="acme")
    assert (config.sandbox_clock, config.time_zone) == ("auto", "Asia/Tokyo")
    with pytest.raises(ValueError):
        ProjectConfig(project_id="PRJ-001", company_id="acme", time_zone="Mars/Olympus")
    with pytest.raises(ValueError):
        ProjectConfig(project_id="PRJ-001", company_id="acme", sandbox_clock="never")


def test_a_known_zone_works_without_the_tz_database(monkeypatch: pytest.MonkeyPatch) -> None:
    import masterba.models.sandbox_clock as module

    def missing(name: str) -> dt.tzinfo:
        raise ZoneInfoNotFoundError(name)

    monkeypatch.setattr(module, "ZoneInfo", missing)
    assert zone("Asia/Tokyo").utcoffset(None) == dt.timedelta(hours=9)
    with pytest.raises(ValueError):
        zone("Europe/London")
