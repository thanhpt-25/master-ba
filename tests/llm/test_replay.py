import json
from pathlib import Path

import pytest
from pydantic import BaseModel

from masterba.llm import LLMError, LLMOutputError
from masterba.llm.probe import PROBE_TOOL, ProbeAnswer
from masterba.llm.replay import ReplayLLM, ReplayStop, read_record, shown_files


class Answer(BaseModel):
    text: str


def _write(folder: Path, number: int, name: str, text: str) -> None:
    (folder / f"{number:03d}-round-1-{name}.txt").write_text(text + "\n", encoding="utf-8")


def _request(system: str, user: str) -> str:
    return f"{system}\n\n--- user ---\n\n{user}"


@pytest.fixture
def record(tmp_path: Path) -> Path:
    folder = tmp_path / "transcripts"
    folder.mkdir()
    _write(folder, 1, "submit_plan-request", _request("sys", "old part"))
    _write(folder, 2, "submit_plan-response", json.dumps({"text": "plan"}))
    _write(folder, 3, "submit_code-request", _request("sys", '<file path="a.ts">\nx\n</file>'))
    _write(folder, 4, "submit_code-response", json.dumps({"text": "code"}))
    _write(folder, 5, "green-run", "TC-UT-0001 failed")
    _write(folder, 6, "submit_code-request", _request("sys", "again"))
    _write(folder, 7, "coder-unusable", "model output does not fit")
    _write(folder, 8, "submit_tests-request", _request("sys", "tests"))
    _write(folder, 1000, "submit_review-request", _request("sys", "late"))
    _write(folder, 1001, "submit_review-response", json.dumps({"text": "ok"}))
    (folder / "notes.txt").write_text("not a transcript\n", encoding="utf-8")
    return folder


def test_a_record_reads_the_calls_after_the_part_already_done(record: Path) -> None:
    calls = read_record(record, after=2)
    assert [(c.number, c.tool, c.answer) for c in calls] == [
        (3, "submit_code", "answer"),
        (6, "submit_code", "unreadable"),
        (8, "submit_tests", "no answer"),
        (1000, "submit_review", "answer"),  # numbered, not sorted as text
    ]
    assert json.loads(calls[0].text) == {"text": "code"}
    assert calls[1].text == "model output does not fit"
    assert len(read_record(record)) == 5


def test_calls_are_answered_in_order_and_measured(record: Path) -> None:
    replay = ReplayLLM(read_record(record), source=str(record))
    plan = replay.generate(system="sys", user="new part", output=Answer, tool_name="submit_plan")
    assert (plan.value.text, plan.input_tokens, plan.output_tokens) == ("plan", 0, 0)
    surface = '<surface path="b.ts">\ny\n</surface>'
    code = replay.generate(system="sys", user=surface, output=Answer, tool_name="submit_code")
    assert code.value.text == "code"
    with pytest.raises(LLMOutputError, match="does not fit"):
        replay.generate(system="sys", user="again", output=Answer, tool_name="submit_code")
    with pytest.raises(LLMError, match="no answer"):
        replay.generate(system="sys", user="tests", output=Answer, tool_name="submit_tests")
    first, second = replay.calls[0], replay.calls[1]
    assert (first["chars_recorded"], first["chars_now"]) == (len("sys") + len("old part"), 11)
    assert second["dropped"] == ["file:a.ts"]
    assert second["added"] == ["surface:b.ts"]
    report = replay.report()
    assert (report["ended"], report["answered"], report["records_left"]) == ("finished", 4, 1)


def test_the_first_difference_stops_every_later_call(record: Path, tmp_path: Path) -> None:
    replay = ReplayLLM(read_record(record))
    with pytest.raises(ReplayStop, match="asks submit_code, the record has submit_plan"):
        replay.generate(system="s", user="u", output=Answer, tool_name="submit_code")
    with pytest.raises(ReplayStop):  # a harness that catches the first one is stopped again
        replay.generate(system="s", user="u", output=Answer, tool_name="submit_plan")
    assert isinstance(ReplayStop(), KeyboardInterrupt)
    assert replay.difference == {
        "call": 1,
        "asked": "submit_code",
        "recorded": "submit_plan",
        "file": "001-round-1-submit_plan-request.txt",
    }
    path = replay.write_report(tmp_path / "run")
    assert json.loads(path.read_text())["ended"] == "diverged"


def test_a_used_up_record_stops_and_the_probe_needs_no_record(record: Path) -> None:
    replay = ReplayLLM(read_record(record, after=1000))
    ready = replay.generate(system="s", user="u", output=ProbeAnswer, tool_name=PROBE_TOOL)
    assert ready.value.ready
    with pytest.raises(ReplayStop, match="past the end of the record"):
        replay.generate(system="s", user="u", output=Answer, tool_name="submit_plan")
    assert replay.factory("claude-code:any") is replay


def test_shown_files_tell_full_files_from_surfaces() -> None:
    text = '<file path="a.ts">\n</file>\n<surface path="b.ts">\n</surface>'
    assert shown_files(text) == {"file:a.ts", "surface:b.ts"}
