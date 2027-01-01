"""Spec 57: measures from finished runs and the estimate of a run."""

from pathlib import Path

import pytest

from masterba.impl.estimate import Measures, estimate, fits, measure, read_measures, ut_counts
from masterba.models import CallTotals, CaseReport, CodeReport, Slice, SlicePlan, SliceReport

D = "DOC-DETAIL_DESIGN-0001#item."


def case(tc: str, level: str, slice_id: str | None = None) -> CaseReport:
    return CaseReport(test_id=tc, level=level, result="passed", slice_id=slice_id)


def tokens(by: str, name: str, spent: int) -> CallTotals:
    return CallTotals(by=by, name=name, tokens_in=spent - 100, tokens_out=100)


def report(run_id: str = "RUN-0001") -> CodeReport:
    return CodeReport(
        run_id=run_id,
        profile="nestjs-react",
        run_at="2026-12-26T00:00:00+00:00",
        cases=[
            case("TC-UT-0001", "UT", "SL-01"),
            case("TC-UT-0002", "UT", "SL-01"),
            case("TC-UT-0003", "UT", "SL-02"),
            case("TC-IT-0001", "IT"),
            case("TC-ST-0001", "ST"),
        ],
        slices=[
            SliceReport(id="SL-01", title="a"),
            SliceReport(id="SL-02", title="b"),
            SliceReport(id="SL-03", title="no UT case"),
        ],
        calls=[
            tokens("stage", "readiness", 1000),
            tokens("stage", "plan", 3000),
            tokens("stage", "slices", 9000),
            tokens("stage", "system", 4000),
            tokens("slice", "SL-01", 4000),
            tokens("slice", "SL-02", 3000),
            tokens("slice", "SL-03", 2000),
        ],
    )


def test_a_finished_run_gives_its_measures() -> None:
    measures = Measures()
    measure(report(), measures, "PRJ-001 RUN-0001")
    assert measures.slice == [2000.0, 3000.0, 2000.0]  # per UT case; none counts as one
    assert measures.system == [2000.0]  # per IT or ST case
    assert measures.before == [4000.0]
    assert measures.runs == ["PRJ-001 RUN-0001"]
    old = report().model_copy(update={"calls": []})  # before spec 47: no call totals
    empty = Measures()
    measure(old, empty, "x")
    assert empty.empty and empty.runs == []


def test_the_estimate_prices_each_part_at_its_quartiles() -> None:
    measures = Measures(slice=[1000, 2000, 3000, 4000, 5000], system=[500], before=[6000])
    plan = SlicePlan(
        slices=[
            Slice(
                id="SL-01",
                title="a",
                design_refs=[D + "1"],
                test_ids=["TC-UT-0001", "TC-UT-0002", "TC-IT-0001"],
            ),
            Slice(id="SL-02", title="b", design_refs=[D + "2"], test_ids=[]),
        ]
    )
    by_slice = ut_counts(plan, ["TC-UT-0001", "TC-UT-0002"])
    assert by_slice == {"SL-01": 2, "SL-02": 0}
    found = estimate(measures, ut_by_slice=by_slice, ut=2, system_cases=10)
    parts = {p["name"]: (p["low"], p["high"]) for p in found["parts"]}
    assert parts == {
        "before the slices": (6000, 6000),
        "SL-01": (4000, 8000),  # quartiles 2000 and 4000, two UT cases
        "SL-02": (2000, 4000),  # no UT case: one
        "system": (5000, 5000),
    }
    assert (found["low"], found["high"]) == (17000, 23000)
    without = estimate(measures, ut_by_slice=None, ut=2, system_cases=10, before=False)
    assert [p["name"] for p in without["parts"]] == ["slices", "system"]
    assert (without["low"], without["high"]) == (9000, 13000)


@pytest.mark.parametrize(
    ("budget", "answer"), [(None, "yes"), (30_000, "yes"), (20_000, "maybe"), (10_000, "no")]
)
def test_the_estimate_says_whether_it_fits_the_budget(budget: int | None, answer: str) -> None:
    assert fits(17_000, 23_000, budget) == answer


def test_the_measures_are_read_from_every_project_of_the_work_tree(tmp_path: Path) -> None:
    for project, run_id in (("PRJ-001", "RUN-0003"), ("PRJ-002", "RUN-0001")):
        folder = tmp_path / project / "code" / "reports"
        folder.mkdir(parents=True)
        (folder / f"{run_id}.json").write_text(report(run_id).model_dump_json())
    (tmp_path / "PRJ-002" / "code" / "reports" / "RUN-0002.json").write_text("{not json")
    measures = read_measures(tmp_path)
    assert measures.runs == ["PRJ-001 RUN-0003", "PRJ-002 RUN-0001"]
    assert len(measures.slice) == 6
    assert read_measures(tmp_path / "nothing").empty
