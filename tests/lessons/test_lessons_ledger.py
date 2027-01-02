"""Spec 68 section 2: rows of the ledger, from document stages and implementation reports."""

from pathlib import Path

from lessonhelpers import code_report, doc_run, message
from masterba.lessons import (
    LEDGER,
    build_ledger,
    gate_message_key,
    project_rows,
    read_ledger,
    write_ledger,
)


def test_a_qa_issue_gives_a_row_and_a_downgrade_note_none(tmp_path: Path) -> None:
    doc_run(
        tmp_path,
        "PRJ-001",
        "RUN-0001",
        [
            message("qa", "writer", "[SRS-07] SRS#item.3: no acceptance criterion. Fix: add one"),
            message("qa", "writer", "[SRS-07] SRS#item.3: downgraded (advisory check)"),
            message("qa", "writer", "[SRS-07] SRS#item.5: again", 2),
            message("writer", "qa", "[SRS-07] not a QA message"),
        ],
    )
    [row] = project_rows(tmp_path / "projects" / "PRJ-001")
    assert (row.source, row.key, row.role, row.stage) == ("qa", "qa: SRS-07", "writer", "SRS")
    assert (row.first_round, row.rounds, row.fixed, row.run_status) == (1, 2, True, "done")


def test_a_gate_message_is_keyed_without_its_values(tmp_path: Path) -> None:
    doc_run(
        tmp_path,
        "PRJ-001",
        "RUN-0001",
        [
            message("gate", "designer", "item 'Order list' traces to 'SRS-0004', which is gone"),
            message("gate", "designer", "the last answer could not be used: bad JSON"),
        ],
        stage="BASIC_DESIGN",
        status="escalated",
    )
    [row] = project_rows(tmp_path / "projects" / "PRJ-001")
    assert row.key == "gate: item <value> traces to <value>, which is gone"
    assert row.source == "gate" and row.role == "designer"
    assert gate_message_key("the last answer could not be used: x") is None


def test_fixed_is_false_when_the_key_is_still_raised_in_the_last_round(tmp_path: Path) -> None:
    doc_run(
        tmp_path,
        "PRJ-001",
        "RUN-0001",
        [
            message("qa", "writer", "[SRS-01] a", 1),
            message("qa", "writer", "[SRS-02] b", 1),
            message("qa", "writer", "[SRS-02] b", 2),
            message("qa", "writer", "[SRS-03] c", 2),
        ],
        status="escalated",
    )
    rows = {r.key: r for r in project_rows(tmp_path / "projects" / "PRJ-001")}
    assert rows["qa: SRS-01"].fixed
    assert not rows["qa: SRS-02"].fixed
    assert not rows["qa: SRS-03"].fixed and rows["qa: SRS-03"].first_round == 2


def test_an_implementation_report_gives_the_keys_its_slices_fixed(tmp_path: Path) -> None:
    code_report(
        tmp_path,
        "PRJ-002",
        "RUN-0003",
        {"SL-01": ["gate: a raw <table>", "review: DDD-03"], "SL-02": ["review: DDD-03"]},
    )
    rows = project_rows(tmp_path / "projects" / "PRJ-002")
    assert [(r.source, r.key) for r in rows] == [
        ("code-gate", "gate: a raw <table>"),
        ("review", "review: DDD-03"),
        ("review", "review: DDD-03"),
    ]
    assert all(r.stage == "CODE" and r.role == "coder" and r.fixed for r in rows)
    assert rows[0].models == ["claude-test"]


def test_a_value_the_normalising_missed_is_masked(tmp_path: Path) -> None:
    doc_run(
        tmp_path,
        "PRJ-001",
        "RUN-0001",
        [message("gate", "writer", "contact taro.yamada@example.co.jp is not allowed")],
    )
    [row] = project_rows(tmp_path / "projects" / "PRJ-001")
    assert "taro.yamada@example.co.jp" not in row.key


def test_a_broken_file_is_skipped_and_the_ledger_is_written(tmp_path: Path) -> None:
    doc_run(tmp_path, "PRJ-001", "RUN-0001", [message("qa", "writer", "[SRS-07] a")])
    broken = tmp_path / "projects" / "PRJ-001" / "runs" / "RUN-0002"
    broken.mkdir()
    (broken / "team-summary.json").write_text("{", encoding="utf-8")
    (tmp_path / "projects" / "PRJ-001" / "code" / "reports").mkdir(parents=True)
    (tmp_path / "projects" / "PRJ-001" / "code" / "reports" / "RUN-0003.json").write_text("x")
    assert read_ledger(tmp_path) is None
    rows = build_ledger(tmp_path)
    path = write_ledger(tmp_path, rows)
    assert path == tmp_path / LEDGER
    assert read_ledger(tmp_path) == rows and len(rows) == 1
