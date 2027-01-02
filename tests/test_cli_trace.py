"""`masterba run trace` (spec 64 section 5 and 6)."""

import json
from pathlib import Path

import pytest

from factories import draft_for, qa_pass
from masterba.llm import FakeLLM
from test_cli import BRD_ARGS, LOGIN, init, root, run_cli

__all__ = ["root"]  # the fixture, used by name


def _brd(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    init(root)
    assert run_cli(root, *BRD_ARGS, llm=FakeLLM([draft_for(LOGIN), qa_pass()])) == 0
    capsys.readouterr()


def test_the_text_of_a_run(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _brd(root, capsys)
    assert run_cli(root, "run", "trace", "RUN-0001", "--project", "PRJ-001") == 0
    text = capsys.readouterr().out
    assert text.startswith("RUN-0001 PRJ-001 BRD: done\n")
    assert "2 call(s), 0 not accepted, 300 tokens: 200 new, 0 cached, 100 out" in text
    assert "writer  submit_brd" in text and "qa  submit_qa_report" in text
    assert "done after 1 round(s)" in text


def test_json_and_otlp(root: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _brd(root, capsys)
    out = tmp_path / "run.otlp.json"
    args = ("run", "trace", "RUN-0001", "--project", "PRJ-001", "--json", "--otlp", str(out))
    assert run_cli(root, *args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["calls"] == 2 and data["otlp"] == str(out)
    assert [e["kind"] for e in data["timeline"]][0] == "open"
    spans = json.loads(out.read_text("utf-8"))["resourceSpans"][0]["scopeSpans"][0]["spans"]
    assert len(spans) == 3
    assert (
        run_cli(root, "run", "trace", "RUN-0001", "--project", "PRJ-001", "--otlp", str(out)) == 0
    )
    assert capsys.readouterr().out.endswith(f"OTLP written to {out}\n")


def test_a_run_without_a_trace_exits_3(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    init(root)
    assert run_cli(root, "run", "trace", "RUN-0009", "--project", "PRJ-001") == 3
    assert "RUN-0009 of PRJ-001 has no trace" in capsys.readouterr().err


def test_a_bad_run_id_is_refused(root: Path) -> None:
    with pytest.raises(SystemExit):
        run_cli(root, "run", "trace", "run-1", "--project", "PRJ-001")
