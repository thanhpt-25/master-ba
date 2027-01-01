"""An estimate of an implementation run from its test cases and earlier runs (spec 57).

No model is called. The measures are read from the reports of finished runs: what each slice
cost per UT case, what the system step cost per IT or ST case, and what the stages before the
slices cost.
"""

import statistics
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from masterba.models import CodeReport, SlicePlan
from masterba.models.enums import Level

BEFORE_STAGES = ("readiness", "plan")


@dataclass
class Measures:
    """Tokens per UT case of a slice, per IT or ST case of a system step, and per run before."""

    slice: list[float] = field(default_factory=list)
    system: list[float] = field(default_factory=list)
    before: list[float] = field(default_factory=list)
    runs: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.slice or self.system or self.before)


def _tokens(report: CodeReport, by: str, name: str) -> int:
    return sum(c.tokens_in + c.tokens_out for c in report.calls if c.by == by and c.name == name)


def measure(report: CodeReport, into: Measures, label: str) -> None:
    """Add what one finished run cost to the measures; a report with no call totals adds none."""
    if not report.calls:
        return
    ut: dict[str, int] = {}
    system_cases = 0
    for case in report.cases:
        if case.level == Level.UT.value and case.slice_id:
            ut[case.slice_id] = ut.get(case.slice_id, 0) + 1
        elif case.level in (Level.IT.value, Level.ST.value):
            system_cases += 1
    for s in report.slices:
        spent = _tokens(report, "slice", s.id)
        if spent:
            into.slice.append(spent / max(ut.get(s.id, 0), 1))
    system = _tokens(report, "stage", "system")
    if system and system_cases:
        into.system.append(system / system_cases)
    before = sum(_tokens(report, "stage", stage) for stage in BEFORE_STAGES)
    if before:
        into.before.append(float(before))
    into.runs.append(label)


def read_measures(projects: Path) -> Measures:
    """The measures of every finished run of the work tree's projects (`projects/`)."""
    out = Measures()
    for path in sorted(projects.glob("*/code/reports/RUN-*.json")):
        try:
            report = CodeReport.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        measure(report, out, f"{path.parents[2].name} {report.run_id}")
    return out


def _quartiles(values: Sequence[float]) -> tuple[float, float]:
    if not values:
        return 0.0, 0.0
    if len(values) == 1:
        return values[0], values[0]
    q = statistics.quantiles(values, n=4, method="inclusive")
    return q[0], q[2]


@dataclass(frozen=True)
class Part:
    name: str
    low: int
    high: int
    cases: int = 0

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "low": self.low, "high": self.high, "cases": self.cases}


def _part(name: str, rates: Sequence[float], cases: int) -> Part:
    low, high = _quartiles(rates)
    return Part(name, round(low * cases), round(high * cases), cases)


def estimate(
    measures: Measures,
    *,
    ut_by_slice: Mapping[str, int] | None,
    ut: int,
    system_cases: int,
    before: bool = True,
) -> dict[str, Any]:
    """Low and high tokens for the run, per part and per slice (section 3).

    `ut_by_slice` holds the UT cases of each slice of the plan, None without a plan; a slice
    with none counts as one case. `before` adds the stages before the slices.
    """
    if ut_by_slice is not None:
        slices = [_part(s, measures.slice, max(n, 1)) for s, n in ut_by_slice.items()]
    else:
        slices = [_part("slices", measures.slice, ut)]
    parts = [*slices, _part("system", measures.system, system_cases)]
    if before:
        low, high = _quartiles(measures.before)
        parts.insert(0, Part("before the slices", round(low), round(high), 0))
    return {
        "low": sum(p.low for p in parts),
        "high": sum(p.high for p in parts),
        "parts": [p.to_json() for p in parts],
    }


def ut_counts(plan: SlicePlan, ut_ids: Iterable[str]) -> dict[str, int]:
    """The UT cases of each slice of a plan, in plan order."""
    wanted = set(ut_ids)
    return {s.id: sum(1 for tc in s.test_ids if tc in wanted) for s in plan.slices}


def fits(low: int, high: int, budget: int | None) -> str:
    if budget is None or high <= budget:
        return "yes"
    return "maybe" if low <= budget else "no"


__all__ = [
    "Measures",
    "Part",
    "estimate",
    "fits",
    "measure",
    "read_measures",
    "ut_counts",
]
