"""Spec 69 section 5: what happened after a lesson was approved."""

from masterba.lessons import LedgerRow
from masterba.lessons.store import Evidence, Lesson, after, sha

ENTRIES = {"SRS-02": "Every functional statement is verifiable."}


def lesson(runs: int = 4, first: int = 2, check_sha: str | None = None) -> Lesson:
    return Lesson(
        id="L-0001",
        key="qa: SRS-02",
        source="qa",
        stage="SRS",
        role="writer",
        text="Before you answer, check: Every functional statement is verifiable.",
        status="approved",
        evidence=Evidence(runs=runs, projects=2, first_round_runs=first),
        basis=["PRJ-001 RUN-0001"],
        check_sha=sha(ENTRIES["SRS-02"]) if check_sha is None else check_sha,
        created="2027-01-02",
    )


def failed(project: str, run: str) -> LedgerRow:
    return LedgerRow(
        project=project,
        run_id=run,
        stage="SRS",
        role="writer",
        source="qa",
        key="qa: SRS-02",
        first_round=1,
        rounds=1,
        fixed=True,
        run_status="done",
    )


def runs(n: int) -> set[str]:
    return {"PRJ-001 RUN-0001", *(f"PRJ-002 RUN-{i:04d}" for i in range(1, n + 1))}


def test_no_run_after_gives_no_hint() -> None:
    assert after(lesson(), [failed("PRJ-001", "RUN-0001")], runs(0), ENTRIES) == {
        "after_runs": 0,
        "after_first_round": 0,
        "hint": "",
    }


def test_ten_clean_runs_may_mean_it_is_learned() -> None:
    assert after(lesson(), [], runs(10), ENTRIES)["hint"] == "may_be_learned"
    assert after(lesson(), [], runs(9), ENTRIES)["hint"] == ""


def test_failing_as_often_as_before_is_not_helping() -> None:
    rows = [failed("PRJ-002", "RUN-0001"), failed("PRJ-002", "RUN-0002")]
    found = after(lesson(runs=4, first=2), rows, runs(4), ENTRIES)
    assert found == {"after_runs": 4, "after_first_round": 2, "hint": "not_helping"}
    assert after(lesson(runs=4, first=4), rows, runs(4), ENTRIES)["hint"] == ""


def test_a_changed_checklist_entry_makes_it_stale() -> None:
    assert after(lesson(check_sha="0" * 64), [], runs(10), ENTRIES)["hint"] == "stale"
