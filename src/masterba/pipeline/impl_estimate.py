"""`masterba impl-estimate`: what an implementation run of a project may cost (spec 57)."""

from typing import Any

from masterba.impl.changes import read_slice_plan
from masterba.impl.estimate import estimate, fits, read_measures, ut_counts
from masterba.models.enums import Level
from masterba.pipeline.impl import load_inputs, stopped_run
from masterba.trace_store import ProjectStore, get_config


def estimate_run(store: ProjectStore) -> dict[str, Any] | None:
    """The estimate of the project's next run; None when the work tree has no measure."""
    measures = read_measures(store.root)
    if measures.empty:
        return None
    cases = load_inputs(store).cases
    ut = [c.test_id for c in cases if c.level is Level.UT]
    system_cases = sum(1 for c in cases if c.level in (Level.IT, Level.ST))
    plan = read_slice_plan(store)
    if plan is None:
        stopped = stopped_run(store)
        plan = stopped.plan if stopped is not None else None
    by_slice = ut_counts(plan, ut) if plan is not None else None
    result = estimate(measures, ut_by_slice=by_slice, ut=len(ut), system_cases=system_cases)
    budget = get_config(store).impl_token_budget
    return {
        "project": store.project_id,
        "low": result["low"],
        "high": result["high"],
        "budget": budget,
        "fits": fits(result["low"], result["high"], budget),
        "parts": result["parts"],
        "counts": {
            "ut": len(ut),
            "it_st": system_cases,
            "slices": len(by_slice) if by_slice is not None else None,
        },
        "measures": {"runs": measures.runs, "slices": len(measures.slice)},
    }


__all__ = ["estimate_run"]
