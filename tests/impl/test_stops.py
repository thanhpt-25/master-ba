"""Stop reasons and the split of a stalled slice (spec 45 sections 4 and 4.1)."""

import pytest

from masterba.impl.agents import SlicePart, SliceSplit
from masterba.impl.architecture import apply_split
from masterba.impl.stops import ADVICE, outside, reason_of, stalled_slice, stop_reason
from masterba.models import Slice, SlicePlan

D = "DOC-DETAIL_DESIGN-0001#item."


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("token budget exhausted (10/10)", "budget"),
        ("token budget would be exceeded (9 + ~5 > 10)", "budget"),
        ("system: the sandbox was lost: no Docker", "unreachable"),
        ("SL-02: the reviewer's answer could not be read twice", "unreachable"),
        ("system: TC-ST-0001 skipped: missing key EMPLOYEE_API_KEY", "credential"),
        ("the decision would loosen a guarded rule (access)", "safety_limit"),
        ("the limit of 10 decision(s) of the decision agent was reached", "safety_limit"),
        ("SL-02: still not green after 4 attempts of the coder", "no_progress"),
        ("stopped on request before SL-08", "requested"),
        ("stopped on request in the system step, before fix 2", "requested"),
        ("SL-07: token budget of the slice would be exceeded (9 + ~5 > 10, x)", "budget"),
    ],
)
def test_each_escalation_has_one_reason(text: str, reason: str) -> None:
    assert reason_of(text) == reason


def test_the_outside_reasons_win_and_every_reason_has_advice() -> None:
    stall = "SL-02: still not green after 4 attempts of the coder"
    assert stop_reason([stall, "token budget exhausted (1/1)"]) == "budget"
    assert stop_reason([stall], "the decision would remove a requirement") == "safety_limit"
    assert stop_reason([stall], "the decision agent sees no design gap: wrong code") == (
        "no_progress"
    )
    assert outside(["system: the sandbox was lost"]) and not outside([stall])
    # spec 55 section 5: a person asked; the decision agent does not act on it
    assert stop_reason([stall, "stopped on request before SL-03"]) == "requested"
    assert outside(["stopped on request before SL-03"])
    assert all(ADVICE.values()) and not any("?" in a for a in ADVICE.values())


def test_only_a_slice_stall_can_be_split() -> None:
    assert stalled_slice(["SL-07: no progress: the code gates failed 3 times"]) == "SL-07"
    assert stalled_slice(["SL-03: blockers remain after 3 reviews: x"]) == "SL-03"
    assert stalled_slice(["SL-03: the test writer did not reach a valid red in 4"]) == "SL-03"
    assert stalled_slice(["system: TC-IT-0001 still fail after 4 attempts"]) is None
    assert stalled_slice(["SL-02: token budget exhausted"]) is None


def plan() -> SlicePlan:
    return SlicePlan(
        slices=[
            Slice(id="SL-01", title="A", design_refs=[D + "1"], test_ids=["TC-UT-0001"]),
            Slice(
                id="SL-02",
                title="B",
                domain_refs=["BC-01#service.1", "BC-01#service.2"],
                design_refs=[D + "2", D + "3"],
                test_ids=["TC-UT-0002", "TC-UT-0003", "TC-IT-0001"],
                depends_on=["SL-01"],
            ),
            Slice(
                id="SL-03",
                title="C",
                design_refs=[D + "4"],
                test_ids=["TC-UT-0004"],
                depends_on=["SL-02"],
            ),
        ]
    )


def part(*tests: str, refs: tuple[str, ...] = (D + "2",), **extra: object) -> SlicePart:
    return SlicePart(title="P", design_refs=list(refs), test_ids=list(tests), **extra)  # type: ignore[arg-type]


def test_a_split_takes_the_place_of_its_slice() -> None:
    split = SliceSplit(
        parts=[
            part("TC-UT-0002", elements=["BC-01#service.1"]),
            part("TC-UT-0003", "TC-IT-0001", refs=(D + "2", D + "3"), depends_on=[1]),
        ],
        rationale="smaller",
    )
    new, errors = apply_split(plan(), "SL-02", split)
    assert errors == [] and new is not None
    assert [s.id for s in new.slices] == ["SL-01", "SL-04", "SL-05", "SL-03"]
    by_id = {s.id: s for s in new.slices}
    assert by_id["SL-04"].depends_on == ["SL-01"]
    assert by_id["SL-05"].depends_on == ["SL-01", "SL-04"]
    assert by_id["SL-03"].depends_on == ["SL-04", "SL-05"]


def test_a_split_that_loses_or_adds_anything_is_refused() -> None:
    split = SliceSplit(
        parts=[
            part("TC-UT-0002", "TC-UT-0009", elements=["BC-02#service.1"]),
            part("TC-UT-0002", refs=(D + "2", D + "8"), depends_on=[2]),
        ],
        rationale="bad",
    )
    new, errors = apply_split(plan(), "SL-02", split)
    assert new is None
    text = "\n".join(errors)
    for expected in [
        "TC-UT-0003 is in no part",
        "TC-UT-0002 is in 2 parts",
        "TC-UT-0009 is not a test case of SL-02",
        f"{D}3 is in no part",
        f"{D}8 is not a design item of SL-02",
        "BC-02#service.1 is not a domain element of SL-02",
        "part 2 depends on positions [2]",
    ]:
        assert expected in text
    assert apply_split(plan(), "SL-09", split)[1] == ["SL-09 is not in the slice plan"]


def test_the_web_app_knows_every_advice_text() -> None:
    """The frontend translates the advice through its server texts (spec 45 section 2.2)."""
    from pathlib import Path

    api = (Path(__file__).parents[2] / "frontend" / "api.js").read_text(encoding="utf-8")
    assert [a for a in ADVICE.values() if a not in api] == []
