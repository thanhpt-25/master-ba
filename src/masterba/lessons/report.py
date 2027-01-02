"""The ledger per key: how often, where, and whether it is a lesson candidate (spec 68)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from masterba.lessons.ledger import LedgerRow

MIN_RUNS = 3
MIN_PROJECTS = 2


@dataclass
class KeyCount:
    key: str
    source: str
    runs: set[tuple[str, str]] = field(default_factory=set)
    first_round: set[tuple[str, str]] = field(default_factory=set)
    fixed: set[tuple[str, str]] = field(default_factory=set)
    stages: set[str] = field(default_factory=set)
    roles: set[str] = field(default_factory=set)
    models: set[str] = field(default_factory=set)

    @property
    def projects(self) -> set[str]:
        return {p for p, _ in self.runs}

    def candidate(self, min_runs: int, min_projects: int) -> bool:
        return (
            len(self.first_round) >= min_runs
            and len({p for p, _ in self.first_round}) >= min_projects
        )

    def to_json(self, min_runs: int, min_projects: int) -> dict[str, Any]:
        return {
            "key": self.key,
            "source": self.source,
            "runs": len(self.runs),
            "projects": len(self.projects),
            "first_round_runs": len(self.first_round),
            "fixed_runs": len(self.fixed),
            "stages": sorted(self.stages),
            "roles": sorted(self.roles),
            "models": sorted(self.models),
            "candidate": self.candidate(min_runs, min_projects),
        }


def count_keys(rows: Sequence[LedgerRow]) -> list[KeyCount]:
    """One count per key (a key and its source), most runs first, then most first rounds."""
    counts: dict[tuple[str, str], KeyCount] = {}
    for row in rows:
        count = counts.setdefault((row.source, row.key), KeyCount(row.key, row.source))
        run = (row.project, row.run_id)
        count.runs.add(run)
        if row.first_round == 1:
            count.first_round.add(run)
        if row.fixed:
            count.fixed.add(run)
        count.stages.add(row.stage)
        count.roles.add(row.role)
        count.models.update(row.models)
    return sorted(
        counts.values(), key=lambda c: (-len(c.runs), -len(c.first_round), c.source, c.key)
    )


def lessons_report(
    rows: Sequence[LedgerRow],
    *,
    stage: str | None = None,
    source: str | None = None,
    top: int | None = None,
    min_runs: int = MIN_RUNS,
    min_projects: int = MIN_PROJECTS,
) -> dict[str, Any]:
    picked = [
        r
        for r in rows
        if (stage is None or r.stage == stage) and (source is None or r.source == source)
    ]
    counts = count_keys(picked)
    shown = counts if top is None else counts[:top]
    return {
        "runs": len({(r.project, r.run_id) for r in picked}),
        "projects": len({r.project for r in picked}),
        "rows": len(picked),
        "keys": len(counts),
        "min_runs": min_runs,
        "min_projects": min_projects,
        "candidates": sum(1 for c in counts if c.candidate(min_runs, min_projects)),
        "by_key": [c.to_json(min_runs, min_projects) for c in shown],
    }


__all__ = ["MIN_PROJECTS", "MIN_RUNS", "KeyCount", "count_keys", "lessons_report"]
