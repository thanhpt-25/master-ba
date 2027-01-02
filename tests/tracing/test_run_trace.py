"""Spec 64: the lines of a run's trace and how they are read."""

import json
from pathlib import Path
from typing import Any

from masterba.llm import FakeLLM, MeteredLLM
from masterba.llm.naming import model_name
from masterba.tracing import RunTrace, read_trace, render_text, summarize, timeline
from masterba.tracing.trace import now

AT = "2027-01-02T01:00:00.000Z"


def _at(seconds: float) -> str:
    return f"2027-01-02T01:00:{seconds:06.3f}Z"


def _call(trace: RunTrace, second: float, role: str, **extra: Any) -> None:
    fields: dict[str, Any] = {"tool": f"submit_{role}", "round": 1, **extra}
    trace.call(
        role=role,
        model=str(fields.pop("model", "m1")),
        at=_at(second),
        seconds=float(fields.pop("seconds", 1.0)),
        tokens=fields.pop("tokens", (100, 50)),
        cached=int(fields.pop("cached", 0)),
        chars=10,
        result=str(fields.pop("result", "accepted")),
        **fields,
    )


def test_a_call_line_holds_numbers_and_names_only(tmp_path: Path) -> None:
    trace = RunTrace(tmp_path)
    trace.call(
        role="writer",
        model="claude-x",
        at=AT,
        seconds=1.23456,
        tokens=(1000, 200),
        cached=400,
        chars=5000,
        result="accepted",
        tool="submit_brd",
        round=2,
        slice="",
    )
    (row,) = read_trace(tmp_path)
    assert row == {
        "kind": "call",
        "at": AT,
        "role": "writer",
        "model": "claude-x",
        "chars": 5000,
        "input_new": 600,
        "input_cached": 400,
        "output": 200,
        "seconds": 1.235,
        "result": "accepted",
        "tool": "submit_brd",
        "round": 2,
    }


def test_no_line_without_the_run_folder(tmp_path: Path) -> None:
    RunTrace(tmp_path / "missing").add("round", {"round": 1})
    assert not (tmp_path / "missing").exists()


def test_the_time_is_utc_with_milliseconds() -> None:
    stamp = now()
    assert stamp.endswith("Z") and len(stamp) == len("2027-01-02T01:00:00.000Z")


def test_a_cut_line_is_skipped(tmp_path: Path) -> None:
    RunTrace(tmp_path).add("round", {"round": 1}, at=AT)
    with (tmp_path / "trace.jsonl").open("a", encoding="utf-8") as out:
        out.write('{"kind": "call", "at"\n[1, 2]\n')
    assert [r["kind"] for r in read_trace(tmp_path)] == ["round"]
    assert read_trace(tmp_path / "none") == []


def _document_run(tmp_path: Path) -> list[dict[str, Any]]:
    trace = RunTrace(tmp_path)
    trace.add(
        "open",
        {
            "run": "RUN-0001",
            "project": "PRJ-001",
            "stage": "BRD",
            "trigger": "initial",
            "resumed": 0,
        },
        at=_at(0),
    )
    trace.add("round", {"round": 1}, at=_at(0.5))
    _call(trace, 1, "writer", model="big")
    trace.add("gate", {"role": "writer", "errors": 2}, at=_at(3))
    _call(trace, 4, "writer", model="big", cached=30)
    trace.add("gate", {"role": "writer", "errors": 0}, at=_at(6))
    _call(trace, 7, "qa", seconds=2.0)
    trace.add("review", {"artifact": "draft", "blocking": 1}, at=_at(9))
    trace.add("round", {"round": 2}, at=_at(10))
    _call(trace, 11, "writer", model="big", round=2, result="unreadable", tokens=(80, 20))
    trace.add("finish", {"status": "escalated", "rounds": 2, "tokens": 700}, at=_at(12))
    return read_trace(tmp_path)


def test_a_gate_error_turns_the_last_accepted_call_of_the_role_into_gate_failed(
    tmp_path: Path,
) -> None:
    calls = [e for e in timeline(_document_run(tmp_path)) if e["kind"] == "call"]
    assert [c["result"] for c in calls] == ["gate failed", "accepted", "accepted", "unreadable"]
    assert [c["offset"] for c in calls] == [1.0, 4.0, 7.0, 11.0]


def test_the_summary_sums_by_part_role_and_model(tmp_path: Path) -> None:
    summary = summarize(_document_run(tmp_path))
    assert {k: summary[k] for k in ("run", "project", "stage", "status", "rounds", "resumed")} == {
        "run": "RUN-0001",
        "project": "PRJ-001",
        "stage": "BRD",
        "status": "escalated",
        "rounds": 2,
        "resumed": 0,
    }
    assert (summary["calls"], summary["refused"]) == (4, 2)
    assert summary["tokens"] == {"input_new": 350, "input_cached": 30, "output": 170}
    assert summary["seconds_in_calls"] == 5.0
    assert summary["seconds"] == 12.0
    assert set(summary["by_part"]) == {"round 1", "round 2"}
    assert summary["by_part"]["round 1"]["calls"] == 3
    assert summary["by_role"]["writer"] == {
        "calls": 3,
        "refused": 2,
        "input_new": 250,
        "input_cached": 30,
        "output": 120,
        "seconds": 3.0,
    }
    assert set(summary["by_model"]) == {"big", "m1"}


def test_an_implementation_call_keeps_its_step_slice_and_attempt(tmp_path: Path) -> None:
    trace = RunTrace(tmp_path)
    trace.add("round", {"round": 1}, at=_at(0))
    for second, step in ((1, "plan"), (2, "slices"), (3, "slices")):
        trace.call(
            role="coder",
            model="std",
            at=_at(second),
            seconds=1,
            tokens=(10, 5),
            cached=0,
            chars=1,
            result="accepted",
            step=step,
            slice="SL-01",
            attempt=second,
        )
    trace.add("refused", {"role": "coder", "result": "gate failed"}, at=_at(4))
    rows = read_trace(tmp_path)
    entries = [e for e in timeline(rows) if e["kind"] == "call"]
    assert [e["result"] for e in entries] == ["accepted", "accepted", "gate failed"]
    assert all("round" not in e for e in entries)
    summary = summarize(rows)
    assert {k: v["calls"] for k, v in summary["by_part"].items()} == {"plan": 1, "slices": 2}
    text = render_text(summary, timeline(rows))
    assert "a3   coder  slices SL-01  std  15 tokens: 10 new, 0 cached, 5 out" in text
    assert "coder: gate failed" in text


def test_the_text_names_each_line(tmp_path: Path) -> None:
    rows = _document_run(tmp_path)
    text = render_text(summarize(rows), timeline(rows))
    assert text.startswith("RUN-0001 PRJ-001 BRD: escalated\n")
    assert "4 call(s), 2 not accepted, 550 tokens: 350 new, 30 cached, 170 out" in text
    for part in (
        "opened",
        "round 2",
        "gate writer: 2 error(s)",
        "gate writer: passed",
        "QA draft: 1 blocking",
        "escalated after 2 round(s)",
        "r2   writer  submit_writer  big",
    ):
        assert part in text


def test_a_resumed_run_says_so(tmp_path: Path) -> None:
    trace = RunTrace(tmp_path)
    for resumed in (0, 1):
        trace.add("open", {"run": "RUN-0002", "project": "P", "stage": "SRS", "resumed": resumed})
    summary = summarize(read_trace(tmp_path))
    assert summary["resumed"] == 1 and summary["status"] is None
    assert "open, resumed 1 time(s)" in render_text(summary, [])
    assert "opened (resume 1)" in render_text(summary, timeline(read_trace(tmp_path)))


def test_the_lines_are_json_one_per_line(tmp_path: Path) -> None:
    _document_run(tmp_path)
    lines = (tmp_path / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 11 and all(json.loads(line)["at"] for line in lines)


class _Named:
    def __init__(self, inner: object, model: str = "") -> None:
        self.inner = inner
        self._model = model


def test_model_name_looks_through_the_wrappers() -> None:
    fake = FakeLLM([])
    assert model_name(fake) == ""
    assert model_name(_Named(_Named(fake, "deep"))) == "deep"
    assert model_name(MeteredLLM(fake, meter=None, model="metered")) == "metered"  # type: ignore[arg-type]
    loop = _Named(None)
    loop.inner = loop
    assert model_name(loop) == ""
