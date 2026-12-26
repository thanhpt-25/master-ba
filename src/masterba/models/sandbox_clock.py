"""The clock of the IT and ST steps (spec 45 section 6).

A generated system often has rules that depend on the time: sign-in only on working days, a
deadline at the end of the month, a closing time. A test of such a system must not fail because
of the hour at which MasterBA happens to run it. So the sandbox runs the system under test with
a clock moved into the working hours of the project's time zone, when the real time is outside
them. The policy is a setting of the project (`ProjectConfig.sandbox_clock` and `time_zone`),
the same for every project and every stack; the time used is recorded in the run's report.

Only the sandbox reads this. The app's own configuration never sees it: the clock is moved under
the process (libfaketime in the stack image), not through a variable the app could read.
"""

import datetime as dt
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

AUTO = "auto"
REAL = "real"
DEFAULT_TIME_ZONE = "Asia/Tokyo"
# The real time is kept when it lies in [WORK_START, WORK_END) on a weekday; otherwise the
# clock starts at MOVED_TO on the latest weekday before. The window ends early so a long ST run
# that starts inside it does not leave the working hours of a typical rule (8:00 to 18:00 or
# later).
WORK_START = 9
WORK_END = 16
MOVED_TO = dt.time(10, 0)
# Where the stack images install libfaketime (see each stack's Dockerfile).
FAKETIME_LIBRARY = "/usr/local/lib/faketime/libfaketime.so.1"
# Fixed offsets for the zones a Japanese SIer project uses, when the host has no tz database.
_KNOWN_OFFSETS = {"Asia/Tokyo": 9, "UTC": 0, "Etc/UTC": 0}


def check_policy(value: str) -> str:
    """`auto`, `real` or an ISO 8601 time with its offset (for example 2026-12-21T10:00+09:00)."""
    if value in (AUTO, REAL):
        return value
    try:
        moment = dt.datetime.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"sandbox clock must be auto, real or an ISO time: {value!r}") from error
    if moment.tzinfo is None:
        raise ValueError(f"sandbox clock time needs an offset such as +09:00: {value!r}")
    return value


def zone(name: str) -> dt.tzinfo:
    """The time zone, or a fixed offset for a known zone when the tz database is missing."""
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as error:
        if name in _KNOWN_OFFSETS:
            return dt.timezone(dt.timedelta(hours=_KNOWN_OFFSETS[name]), name)
        raise ValueError(f"unknown time zone {name!r}") from error


def check_time_zone(name: str) -> str:
    zone(name)
    return name


@dataclass(frozen=True)
class SandboxClock:
    """How the system steps set their clock: `real` (default), `auto` or a fixed ISO time."""

    policy: str = REAL
    time_zone: str = DEFAULT_TIME_ZONE

    def __post_init__(self) -> None:
        check_policy(self.policy)
        check_time_zone(self.time_zone)

    def resolve(self, now: dt.datetime) -> dt.datetime | None:
        """The time the system under test starts at (UTC), or None to keep the real clock."""
        if self.policy == REAL:
            return None
        if self.policy != AUTO:
            return dt.datetime.fromisoformat(self.policy).astimezone(dt.UTC)
        tz = zone(self.time_zone)
        local = now.astimezone(tz)
        if local.weekday() < 5 and WORK_START <= local.hour < WORK_END:
            return None
        day = local.date()
        if local.hour < WORK_START or local.weekday() >= 5:
            day -= dt.timedelta(days=1)
        while day.weekday() >= 5:
            day -= dt.timedelta(days=1)
        return dt.datetime.combine(day, MOVED_TO, tzinfo=tz).astimezone(dt.UTC)


def faketime_env(start: dt.datetime, now: dt.datetime) -> dict[str, str]:
    """The variables that move the clock of a step from `now`, the real time, to `start`.

    The distance is given, not the start (`@...`): a start begins again in every process, and a
    test worker started after a failed case would be behind the system. Monotonic clocks stay
    real, so timers, timeouts and the runners' durations are unchanged. TZ=UTC: the images have
    no other local zone.
    """
    return {
        "FAKETIME": f"{round((start - now).total_seconds()):+d}",
        "FAKETIME_DONT_FAKE_MONOTONIC": "1",
        "LD_PRELOAD": FAKETIME_LIBRARY,
        "TZ": "UTC",
    }


__all__ = [
    "AUTO",
    "DEFAULT_TIME_ZONE",
    "FAKETIME_LIBRARY",
    "REAL",
    "SandboxClock",
    "check_policy",
    "check_time_zone",
    "faketime_env",
    "zone",
]
