"""Spec 68 section 3: the ledger per key, and the candidate threshold."""

from masterba.lessons import LedgerRow, lessons_report


def row(project: str, run: str, key: str, first: int = 1, stage: str = "SRS") -> LedgerRow:
    return LedgerRow(
        project=project,
        run_id=run,
        stage=stage,
        role="writer",
        source="qa",
        key=key,
        first_round=first,
        rounds=1,
        fixed=True,
        run_status="done",
    )


ROWS = [
    row("PRJ-001", "RUN-0001", "qa: SRS-07"),
    row("PRJ-001", "RUN-0002", "qa: SRS-07"),
    row("PRJ-002", "RUN-0001", "qa: SRS-07"),
    row("PRJ-001", "RUN-0001", "qa: SRS-02", first=2),
    row("PRJ-002", "RUN-0001", "qa: SRS-02"),
    row("PRJ-003", "RUN-0001", "qa: BD-01", stage="BASIC_DESIGN"),
]


def test_counts_per_key_most_runs_first() -> None:
    report = lessons_report(ROWS)
    assert (report["runs"], report["projects"], report["rows"], report["keys"]) == (4, 3, 6, 3)
    first = report["by_key"][0]
    assert first["key"] == "qa: SRS-07"
    assert (first["runs"], first["projects"], first["first_round_runs"]) == (3, 2, 3)
    assert first["candidate"] is True
    second = report["by_key"][1]
    assert second["key"] == "qa: SRS-02" and second["first_round_runs"] == 1
    assert second["candidate"] is False
    assert report["candidates"] == 1


def test_the_threshold_can_be_changed() -> None:
    report = lessons_report(ROWS, min_runs=1, min_projects=1)
    assert report["candidates"] == 3


def test_filters_and_top() -> None:
    report = lessons_report(ROWS, stage="BASIC_DESIGN")
    assert [k["key"] for k in report["by_key"]] == ["qa: BD-01"]
    assert lessons_report(ROWS, source="gate")["rows"] == 0
    assert len(lessons_report(ROWS, top=1)["by_key"]) == 1
