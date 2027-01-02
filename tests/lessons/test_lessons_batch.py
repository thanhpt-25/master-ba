"""Spec 70 section 4: lessons proposed from a benchmark batch, with a case held out."""

import json
from pathlib import Path

from masterba.bench.record import RunRecord, StageRecord
from masterba.lessons.batch import batch_rows
from masterba.lessons.store import propose

ENTRIES = {"SRS-02": "Every functional statement is verifiable."}


def write_batch(folder: Path, runs: dict[str, int]) -> Path:
    (folder).mkdir(parents=True)
    (folder / "batch.json").write_text(json.dumps({"cases": sorted(runs)}), "utf-8")
    for case, count in runs.items():
        for n in range(1, count + 1):
            record = RunRecord(
                case=case,
                run=n,
                intake_sha256="x",
                models={},
                started="2027-01-02T00:00:00+00:00",
                seconds=1.0,
                result="done",
                stages=[
                    StageRecord(
                        stage="srs",
                        status="done",
                        first_round={"writer": ["qa: SRS-02", "gate: item <value> has no trace"]},
                    )
                ],
            )
            run_dir = folder / case / f"run-{n}"
            run_dir.mkdir(parents=True)
            (run_dir / "record.json").write_text(record.model_dump_json(), "utf-8")
    return folder


def test_rows_of_a_batch_with_a_case_held_out(tmp_path: Path) -> None:
    batch = write_batch(tmp_path / "A", {"case-a": 2, "case-b": 1, "case-c": 1})
    rows = batch_rows(batch)
    assert len(rows) == 8
    assert {(r.project, r.run_id, r.stage, r.role) for r in rows} >= {
        ("case-a", "run-1", "SRS", "writer")
    }
    assert {r.source for r in rows} == {"qa", "gate"}
    assert {r.project for r in batch_rows(batch, ["case-c"])} == {"case-a", "case-b"}


def test_lessons_proposed_from_a_batch(tmp_path: Path) -> None:
    batch = write_batch(tmp_path / "A", {"case-a": 2, "case-b": 1, "case-c": 1})
    root = tmp_path / "tree"
    added = propose(root, rows=batch_rows(batch, ["case-c"]), entries=ENTRIES)
    assert [x.key for x in added] == ["gate: item <value> has no trace", "qa: SRS-02"]
    assert all(x.stage == "SRS" and x.role == "writer" for x in added)
    assert added[1].sources == ["case-a run-1", "case-a run-2", "case-b run-1"]
