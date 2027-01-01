"""Token limits an implementation run keeps itself, and a stop on request (spec 55).

The limits are read from `project.json` again at every check, so a raised limit reaches a run
that is running. What a part of the run cost is summed from its ledger (spec 47 section 3).
"""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from masterba.impl.ledger import ALL_SLICES
from masterba.models import ProjectConfig
from masterba.trace_store import ProjectStore, get_config

SYSTEM = "system"
REDO = "/redo"  # a slice built again by a Decision Record is a part of its own
STOPPED_ON_REQUEST = "stopped on request"
_SLICE_STAGES = ("slices", "early")

_NAMES = {
    "run": "impl_token_budget",
    "slice": "impl_slice_token_limit",
    "average": "impl_slice_average_limit",
    "window": "impl_slice_average_window",
    "system": "impl_system_token_limit",
}


@dataclass(frozen=True)
class TokenLimits:
    run: int | None = None
    slice: int | None = None
    average: int | None = None
    window: int = 3
    system: int | None = None

    @classmethod
    def of(cls, config: ProjectConfig) -> "TokenLimits":
        return cls(
            config.impl_token_budget,
            config.impl_slice_token_limit,
            config.impl_slice_average_limit,
            config.impl_slice_average_window,
            config.impl_system_token_limit,
        )

    def changes(self, before: "TokenLimits") -> list[str]:
        """`setting old -> new` for every limit that is not what it was."""
        out = []
        for field, name in _NAMES.items():
            old, new = getattr(before, field), getattr(self, field)
            if old != new:
                out.append(f"{name} {_shown(old)} -> {_shown(new)}")
        return out


def _shown(value: int | None) -> str:
    return "none" if value is None else str(value)


def read_limits(store: ProjectStore) -> TokenLimits:
    """The limits as `project.json` holds them now."""
    return TokenLimits.of(get_config(store))


def part_of(stage: str, slice_id: str) -> str | None:
    """The part of the run a call belongs to, or None when it counts only for the run.

    A slice that a Decision Record builds again (stage `redo`) is a part of its own
    (`SL-03/redo`).
    """
    if stage == "system":
        return SYSTEM
    if slice_id == ALL_SLICES:
        return None
    if stage == "redo":
        return slice_id + REDO
    if stage in _SLICE_STAGES:
        return slice_id
    return None


def spent_by_part(rows: Iterable[dict[str, Any]], redo: Collection[str] = ()) -> dict[str, int]:
    """The tokens of each part, from the lines of a ledger in their order.

    An early line of a slice that is built again counts for the redo once the redo has begun.
    """
    out: dict[str, int] = {}
    begun: set[str] = set()
    for row in rows:
        stage, slice_id = str(row.get("stage")), str(row.get("slice", ALL_SLICES))
        if stage == "redo":
            begun.add(slice_id)
        part = part_of(stage, slice_id)
        if part is None:
            continue
        if stage == "early" and slice_id in redo and slice_id in begun:
            part = slice_id + REDO
        tokens = int(row.get("tokens_in") or 0) + int(row.get("tokens_out") or 0)
        out[part] = out.get(part, 0) + tokens
    return out


def part_stop(part: str, spent: int, estimate: int, limits: TokenLimits) -> str | None:
    """Why the next call may not be made in this part, or None when it may (section 3)."""
    system = part == SYSTEM
    limit = limits.system if system else limits.slice
    if limit is None or (spent < limit and spent + estimate <= limit):
        return None
    name = _NAMES["system" if system else "slice"]
    what = "the system step" if system else "the slice"
    label = SYSTEM if system else part.removesuffix(REDO)
    return (
        f"{label}: token budget of {what} would be exceeded "
        f"({spent} + ~{estimate} > {limit}, {name})"
    )


def average_stop(costs: Sequence[tuple[str, int]], limits: TokenLimits) -> str | None:
    """Why no further slice may start: the last slices built cost too much on average."""
    if limits.average is None:
        return None
    recent = [(s, c) for s, c in costs if c > 0][-limits.window :]
    if len(recent) < limits.window:
        return None
    average = sum(c for _, c in recent) // len(recent)
    if average <= limits.average:
        return None
    names = ", ".join(s.removesuffix(REDO) for s, _ in recent)
    return (
        f"token budget: the last {len(recent)} slices ({names}) cost {average} tokens on "
        f"average, over {_NAMES['average']} ({limits.average})"
    )


def _request(store: ProjectStore) -> Path:
    # `.masterba/` is gitignored in every work tree (doctor): the request stays local
    return store.path / ".masterba" / "stop"


def request_stop(store: ProjectStore) -> Path:
    """Ask the running implementation run of the project to stop at its next safe point."""
    path = _request(store)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("stop\n", encoding="utf-8")
    return path


def cancel_stop(store: ProjectStore) -> bool:
    """Withdraw a request; True when there was one."""
    path = _request(store)
    if not path.is_file():
        return False
    path.unlink()
    return True


def stop_requested(store: ProjectStore) -> bool:
    return _request(store).is_file()


def take_stop(store: ProjectStore, where: str) -> str | None:
    """The stop text when a request waits, which is removed; None when there is none."""
    if not cancel_stop(store):
        return None
    return f"{STOPPED_ON_REQUEST} {where}"


__all__ = [
    "REDO",
    "STOPPED_ON_REQUEST",
    "SYSTEM",
    "TokenLimits",
    "average_stop",
    "cancel_stop",
    "part_of",
    "part_stop",
    "read_limits",
    "request_stop",
    "spent_by_part",
    "stop_requested",
    "take_stop",
]
