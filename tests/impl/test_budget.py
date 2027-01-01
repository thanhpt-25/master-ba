"""Spec 55: the limits, the parts of a run and the stop request."""

from pathlib import Path

from masterba.impl.budget import (
    TokenLimits,
    average_stop,
    cancel_stop,
    part_of,
    part_stop,
    request_stop,
    spent_by_part,
    stop_requested,
    take_stop,
)
from masterba.impl.stops import reason_of, stop_class
from masterba.models import ProjectConfig
from masterba.trace_store import ProjectStore


def row(stage: str, slice_id: str, tokens: int) -> dict[str, object]:
    return {"stage": stage, "slice": slice_id, "tokens_in": tokens, "tokens_out": 0}


def test_the_limits_come_from_the_project_settings() -> None:
    config = ProjectConfig(
        project_id="PRJ-001",
        company_id="acme",
        impl_token_budget=9_000_000,
        impl_slice_token_limit=700_000,
        impl_slice_average_limit=400_000,
        impl_system_token_limit=2_000_000,
    )
    limits = TokenLimits.of(config)
    assert limits == TokenLimits(9_000_000, 700_000, 400_000, 3, 2_000_000)
    defaults = TokenLimits.of(ProjectConfig(project_id="PRJ-001", company_id="acme"))
    assert (defaults.slice, defaults.average, defaults.system) == (None, None, None)
    assert limits.changes(defaults) == [
        "impl_token_budget 3000000 -> 9000000",
        "impl_slice_token_limit none -> 700000",
        "impl_slice_average_limit none -> 400000",
        "impl_system_token_limit none -> 2000000",
    ]


def test_each_call_belongs_to_its_slice_its_redo_or_the_system_step() -> None:
    assert part_of("slices", "SL-02") == "SL-02"
    assert part_of("early", "SL-02") == "SL-02"
    assert part_of("redo", "SL-02") == "SL-02/redo"
    assert part_of("system", "-") == "system"
    assert part_of("plan", "-") is None
    assert part_of("readiness", "-") is None
    assert part_of("decision", "-") is None
    rows = [
        row("plan", "-", 50),
        row("slices", "SL-01", 100),
        row("early", "SL-01", 20),  # the first build of SL-01
        row("slices", "SL-02", 300),
        row("redo", "SL-01", 40),  # a DR builds SL-01 again
        row("early", "SL-01", 5),  # early cases of the redo
        row("system", "-", 70),
        {"stage": "slices", "slice": "SL-02", "tokens_in": 1, "tokens_out": 2},
    ]
    assert spent_by_part(rows, redo={"SL-01"}) == {
        "SL-01": 120,
        "SL-01/redo": 45,
        "SL-02": 303,
        "system": 70,
    }


def test_a_part_stops_before_the_call_that_would_pass_its_limit() -> None:
    limits = TokenLimits(slice=700, system=1000)
    assert part_stop("SL-07", 600, 100, limits) is None
    stop = part_stop("SL-07", 650, 100, limits)
    assert stop == (
        "SL-07: token budget of the slice would be exceeded (650 + ~100 > 700, "
        "impl_slice_token_limit)"
    )
    assert part_stop("SL-07", 700, 0, limits) is not None  # at the limit, no estimate needed
    assert part_stop("SL-03/redo", 690, 20, limits) is not None
    assert "SL-03: token budget" in (part_stop("SL-03/redo", 690, 20, limits) or "")
    system = part_stop("system", 990, 20, limits)
    assert system is not None and system.startswith("system: token budget of the system step")
    assert system.endswith("impl_system_token_limit)")
    assert part_stop("SL-07", 10**9, 10**9, TokenLimits()) is None
    # a budget stop (spec 45 section 4), class harness limit, not a stall of the slice
    assert reason_of(stop) == "budget" == reason_of(system)
    assert stop_class(stop) == "harness limit"


def test_the_average_of_the_last_slices_stops_before_the_next() -> None:
    limits = TokenLimits(average=400, window=3)
    assert average_stop([("SL-01", 900), ("SL-02", 900)], limits) is None  # fewer than 3
    costs = [("SL-01", 100), ("SL-02", 0), ("SL-03", 500), ("SL-04", 400), ("SL-05", 450)]
    stop = average_stop(costs, limits)
    assert stop == (
        "token budget: the last 3 slices (SL-03, SL-04, SL-05) cost 450 tokens on average, "
        "over impl_slice_average_limit (400)"
    )
    assert reason_of(stop) == "budget"
    assert average_stop([("SL-01", 400), ("SL-02", 400), ("SL-03", 400)], limits) is None
    assert average_stop(costs, TokenLimits()) is None


def test_a_stop_request_is_taken_once(tmp_path: Path) -> None:
    store = ProjectStore(tmp_path, "PRJ-001")
    assert not stop_requested(store) and take_stop(store, "before SL-02") is None
    path = request_stop(store)
    assert path == tmp_path / "PRJ-001" / ".masterba" / "stop"
    assert stop_requested(store)
    stop = take_stop(store, "before SL-02")
    assert stop == "stopped on request before SL-02"
    assert not stop_requested(store) and take_stop(store, "before SL-03") is None
    assert reason_of(stop) == "requested" and stop_class(stop) == "request"
    request_stop(store)
    assert cancel_stop(store) and not cancel_stop(store)
