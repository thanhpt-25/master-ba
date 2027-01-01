import json
import shutil
from pathlib import Path

import pytest

from benchhelpers import CASE, ByTool, chain_answers, factory_of
from masterba.bench import BenchError, Models, find_case, replay_recording, run_batch
from masterba.llm import LLMOutputError


def drop_last_qa(folder: Path) -> None:
    """Cut the stage's record before its last QA request, as if QA had been asked once less."""
    files = sorted(folder.iterdir())
    last = max(i for i, p in enumerate(files) if p.name.endswith("submit_qa_report-request.txt"))
    for path in files[last:]:
        path.unlink()


def record_run(cases: Path, out: Path, answers: dict | None = None) -> tuple[Path, ByTool]:  # type: ignore[type-arg]
    model = ByTool(answers or chain_answers())
    run_batch([find_case(cases, CASE)], factory_of(model), Models("m1"), out, transcripts=True)
    return out / CASE / "run-1", model


def test_a_recorded_run_replays_with_no_model_call(cases: Path, tmp_path: Path) -> None:
    recording, model = record_run(cases, tmp_path / "b")
    assert sorted(p.name for p in (recording / "transcripts").iterdir()) == [
        "basic", "brd", "detail", "srs",
    ]  # fmt: skip
    asked = len(model.asked)
    report = tmp_path / "replay.json"
    result = replay_recording(recording, cases, report=report)
    assert len(model.asked) == asked  # the scripted model was not asked again
    assert result.ok
    assert [(s["stage"], s["now"], s["ended"], s["records_left"]) for s in result.stages] == [
        ("brd", "done", "finished", 0),
        ("srs", "done", "finished", 0),
        ("basic", "done", "finished", 0),
        ("detail", "done", "finished", 0),
    ]
    assert result.stages[0]["answered"] == 2
    brd = result.stages[0]
    assert brd["chars_now"] == brd["chars_recorded"]
    assert json.loads(report.read_text("utf-8"))["ok"] is True


def test_an_unusable_answer_replays_as_unusable(cases: Path, tmp_path: Path) -> None:
    answers = chain_answers(brd_first=[LLMOutputError("no tool call", 10, 1)])
    recording, _ = record_run(cases, tmp_path / "b", answers)
    assert any(
        p.name.endswith("submit_brd-unusable.txt")
        for p in (recording / "transcripts" / "brd").iterdir()
    )
    result = replay_recording(recording, cases)
    assert result.ok
    assert result.stages[0]["answered"] == 3


def test_a_harness_that_asks_more_calls_diverges(cases: Path, tmp_path: Path) -> None:
    recording, _ = record_run(cases, tmp_path / "b")
    drop_last_qa(recording / "transcripts" / "basic")
    result = replay_recording(recording, cases)
    assert not result.ok
    stage = result.stages[2]
    assert stage["stage"] == "basic" and stage["now"] == "stopped" and stage["ended"] == "diverged"
    assert stage["difference"]["asked"] == "submit_qa_report"
    assert stage["difference"]["recorded"] is None
    assert [s["now"] for s in result.stages[3:]] == ["not run"]
    assert result.stages[3]["ok"] is False  # recorded done, not run now


def test_accept_json_names_the_stages_a_change_may_alter(cases: Path, tmp_path: Path) -> None:
    recording, _ = record_run(cases, tmp_path / "b")
    drop_last_qa(recording / "transcripts" / "detail")
    (recording / "accept.json").write_text(
        json.dumps({"stages": {"detail": "spec 99 adds a second QA pass"}}), "utf-8"
    )
    result = replay_recording(recording, cases)
    assert result.ok
    assert result.accepted == {"detail": "spec 99 adds a second QA pass"}
    (recording / "accept.json").write_text(json.dumps({"stages": {"detail": ""}}), "utf-8")
    with pytest.raises(BenchError, match="stages"):
        replay_recording(recording, cases)


def test_a_recording_is_checked_before_it_replays(cases: Path, tmp_path: Path) -> None:
    with pytest.raises(BenchError, match="no record.json"):
        replay_recording(tmp_path, cases)
    recording, _ = record_run(cases, tmp_path / "b")
    copy = tmp_path / "copy"
    shutil.copytree(recording, copy)
    shutil.rmtree(copy / "transcripts")
    with pytest.raises(BenchError, match="--transcripts"):
        replay_recording(copy, cases)
    (cases / CASE / "intake.txt").write_text("changed\n", "utf-8")
    with pytest.raises(BenchError, match="intake of login-en changed"):
        replay_recording(recording, cases)
