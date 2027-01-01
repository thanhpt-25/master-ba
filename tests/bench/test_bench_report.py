import json
from pathlib import Path

import pytest

from masterba.bench import BenchError, Thresholds, compare_markdown, load_batch, to_markdown
from masterba.bench.record import (
    CRITERIA,
    DocumentFigures,
    RunRecord,
    StageRecord,
    read_scores,
    score_form,
    write_json,
)
from masterba.bench.report import summarize_batch


def stage(name: str, status: str = "done", **fields: object) -> StageRecord:
    return StageRecord.model_validate({"stage": name, "status": status, **fields})


def doc(doc_id: str, items: int = 10, missing: tuple[str, ...] = ()) -> DocumentFigures:
    return DocumentFigures(
        doc_id=doc_id,
        version=1,
        status="approved",
        items=items,
        traced_upstream=items,
        traced_downstream=items // 2,
        missing_sections=list(missing),
        style_findings={"STY-01": 2},
    )


def record(
    case: str, run: int, *, done: bool = True, tokens: int = 1000, cost: float = 0.5
) -> RunRecord:
    used = {
        "m": {
            "calls": 2,
            "input_new": tokens - 100,
            "input_cached": 0,
            "output": 100,
            "unusable": 0,
        }
    }
    brd = stage(
        "brd",
        rounds=2,
        gate_errors=1,
        qa_rules={"BRD-01": 2, "BRD-03": 1},
        tokens_used=tokens,
        tokens=used,
        cost={"m": cost},
        customer_questions=3,
    )
    srs = stage("srs") if done else stage("srs", "escalated", rounds=3, gate_errors=4)
    return RunRecord(
        case=case,
        run=run,
        intake_sha256="0" * 64,
        models={"writer": "m", "qa": "m", "tester": "m"},
        started="2027-01-01T00:00:00+00:00",
        seconds=120,
        result="done" if done else "srs escalated",
        stages=[brd, srs],
        documents=[doc("DOC-BRD-0001"), doc("DOC-SRS-0001")] if done else [doc("DOC-BRD-0001")],
        currency="USD",
    )


def write_batch(folder: Path, records: list[RunRecord], scores: dict[int, int | None]) -> Path:
    write_json(folder / "batch.json", {"created": "2027-01-01T00:00:00+00:00", "masterba": "v1",
               "models": {"writer": "m", "qa": "m", "tester": "m"}, "repeat": 2,
               "currency": "USD"})  # fmt: skip
    for r in records:
        run_folder = folder / r.case / f"run-{r.run}"
        write_json(run_folder / "record.json", r.model_dump(mode="json"))
        form = score_form(r.documents)
        value = scores.get(r.run)
        if value is not None:
            for row in form["documents"].values():
                row.update(dict.fromkeys(CRITERIA, value))
        write_json(run_folder / "scores.json", form)
    return folder


def test_a_scored_batch_passes(tmp_path: Path) -> None:
    batch = load_batch(write_batch(tmp_path / "b", [record("c", 1), record("c", 2)], {1: 4, 2: 5}))
    [s] = summarize_batch(batch, Thresholds())
    assert (s.runs, s.chain_done, s.scored_runs) == (2, 2, 2)
    assert s.verdict == "pass" and s.reasons == []
    assert s.score_avg == 4.5 and s.score_min == 4
    assert s.stages["brd"] == {"ran": 2, "done": 2, "rounds": 2, "gate_errors": 1,
                               "qa_issues": 3, "questions": 3}  # fmt: skip
    assert s.top_rules == [("BRD-01", 4), ("BRD-03", 2)]
    assert s.tokens == 1000 and s.cost == 0.5
    assert s.tokens_by_model["m"]["calls"] == 2
    assert s.documents["DOC-SRS-0001"]["upstream"] == 100
    assert s.documents["DOC-SRS-0001"]["downstream"] == 50
    text = to_markdown(batch, Thresholds())
    assert "| c | 2/2 | 1,000 | 0.50 USD | 2 | 4.50 | pass |" in text
    assert "Most frequent QA rules: BRD-01 (4), BRD-03 (2)." in text
    assert "| brd | 2/2 | 2 | 1 | 3 | 3 |" in text


def test_a_batch_without_scores_is_not_scored(tmp_path: Path) -> None:
    batch = load_batch(write_batch(tmp_path / "b", [record("c", 1), record("c", 2)], {1: 4}))
    [s] = summarize_batch(batch, Thresholds())
    assert s.verdict == "not scored" and s.scored_runs == 1


def test_low_scores_and_escalations_fail(tmp_path: Path) -> None:
    records = [record("c", 1), record("c", 2, done=False)]
    batch = load_batch(write_batch(tmp_path / "b", records, {1: 2, 2: 2}))
    [s] = summarize_batch(batch, Thresholds())
    assert s.verdict == "fail"
    assert s.reasons == [
        "chain done in 1/2 runs, below 80%",
        "lowest score 2, below 3",
        "average score 2.00, below 3.5",
    ]
    assert s.stages["srs"]["done"] == 1
    # the escalated chain fails also before anyone scores it
    batch = load_batch(write_batch(tmp_path / "u", records, {}))
    assert summarize_batch(batch, Thresholds())[0].verdict == "fail"


def test_missing_sections_fail_and_thresholds_are_read(tmp_path: Path) -> None:
    r = record("c", 1).model_copy(
        update={"documents": [doc("DOC-BRD-0001", missing=("background",))]}
    )
    batch = load_batch(write_batch(tmp_path / "b", [r], {1: 5}))
    [s] = summarize_batch(batch, Thresholds())
    assert s.reasons == ["missing sections in DOC-BRD-0001"]
    path = tmp_path / "t.json"
    path.write_text(json.dumps({"missing_sections": 1}), "utf-8")
    assert summarize_batch(batch, Thresholds.read(path))[0].verdict == "pass"
    assert Thresholds.read(tmp_path / "none.json") == Thresholds()
    path.write_text(json.dumps({"other": 1}), "utf-8")
    with pytest.raises(BenchError, match="unknown thresholds other"):
        Thresholds.read(path)


def test_a_score_outside_one_to_five_is_refused(tmp_path: Path) -> None:
    folder = write_batch(tmp_path / "b", [record("c", 1)], {1: 6})
    with pytest.raises(BenchError, match="not 1 to 5"):
        load_batch(folder)
    assert read_scores(tmp_path / "none.json") == {}


def test_not_a_batch(tmp_path: Path) -> None:
    with pytest.raises(BenchError, match="not a benchmark batch"):
        load_batch(tmp_path)
    write_json(tmp_path / "batch.json", {})
    assert "No runs yet." in to_markdown(load_batch(tmp_path), Thresholds())


def test_two_batches_are_compared(tmp_path: Path) -> None:
    before = load_batch(write_batch(tmp_path / "a", [record("c", 1, tokens=2000, cost=1.0),
                                                      record("gone", 1)], {1: 3}))  # fmt: skip
    after = load_batch(
        write_batch(tmp_path / "b", [record("c", 1, tokens=1500, cost=0.75)], {1: 4})
    )
    text = compare_markdown(after, before, Thresholds())
    assert "# a → b" in text
    assert "| c | tokens per run | 2,000 | 1,500 | -500 |" in text
    assert "| c | cost per run | 1 | 0.75 | -0.25 |" in text
    assert "| c | reviewer average | 3 | 4 | +1 |" in text
    assert "| c | chain done % | 100 | 100 | 0 |" in text
    assert "| gone | runs | 1 | - | - |" in text
