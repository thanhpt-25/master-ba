import datetime as dt
import json
from pathlib import Path

import pytest

from benchhelpers import CASE, ByTool, chain_answers, factory_of, write_case
from masterba.accounts.prices import PriceTable
from masterba.bench import BenchError, Models, find_case, read_record, run_batch
from masterba.bench.runner import mailbox_counts
from masterba.llm import LLMError, LLMOutputError

PRICES = PriceTable.from_json(
    {"currency": "USD", "models": {"m1": {"input": 3.0, "output": 15.0, "cache_read": 0.3}}}
)


def clock() -> dt.datetime:
    return dt.datetime(2027, 1, 1, 9, 0, tzinfo=dt.UTC)


def ticks() -> "callable[[], float]":  # type: ignore[valid-type]
    state = {"t": 0.0}

    def timer() -> float:
        state["t"] += 1.5
        return state["t"]

    return timer


def test_a_scripted_chain_writes_the_batch(cases: Path, tmp_path: Path) -> None:
    model = ByTool(chain_answers())
    factory = factory_of(model)
    out = tmp_path / "batch"
    logged: list[dict[str, object]] = []
    records = run_batch(
        [find_case(cases, CASE)],
        factory,
        Models("m1"),
        out,
        prices=PRICES,
        clock=clock,
        timer=ticks(),
        log=logged.append,
    )

    [record] = records
    assert record.result == "done"
    assert [s.stage for s in record.stages] == ["brd", "srs", "basic", "detail"]
    assert all(s.status == "done" for s in record.stages)
    assert record.models == {"writer": "m1", "qa": "m1", "tester": "m1"}
    assert record.started == "2027-01-01T09:00:00+00:00"
    brd = record.stages[0]
    # BRD: the writer and QA, 100 input (20 cached) and 50 output each
    assert brd.tokens == {
        "m1": {
            "calls": 2,
            "input_new": 160,
            "input_cached": 40,
            "output": 100,
            "unusable": 0,
            "estimated": 0,
        }
    }
    assert brd.cost == {"m1": round((160 * 3 + 40 * 0.3 + 100 * 15) / 1e6, 6)}
    assert brd.run_id == "RUN-0001" and brd.rounds == 1
    assert record.tokens_by_model()["m1"]["calls"] == 12  # 2 + 2 + 4 + 4
    assert {d.doc_id for d in record.documents} >= {"DOC-BRD-0001", "DOC-SRS-0001"}
    assert all(d.status == "approved" for d in record.documents)

    folder = out / CASE / "run-1"
    assert read_record(folder / "record.json") == record
    scores = json.loads((folder / "scores.json").read_text("utf-8"))
    assert set(scores["documents"]) == {d.doc_id for d in record.documents}
    assert scores["documents"]["DOC-BRD-0001"]["completeness"] is None
    assert (
        sorted(p.name for p in (folder / "documents").iterdir())[0] == "DOC-BASIC_DESIGN-0001.v1.md"
    )
    assert not (folder / "transcripts").exists()
    batch = json.loads((out / "batch.json").read_text("utf-8"))
    assert batch["cases"] == [CASE] and batch["repeat"] == 1 and batch["currency"] == "USD"
    assert batch["created"] == "2027-01-01T09:00:00+00:00"
    assert logged[0]["result"] == "done"
    assert factory.made == ["m1"]  # type: ignore[attr-defined]


def test_each_role_gets_its_own_model_and_repeats_count(cases: Path, tmp_path: Path) -> None:
    model = ByTool(chain_answers(runs=2))
    factory = factory_of(model)
    records = run_batch(
        [find_case(cases, CASE)], factory, Models("w", "q", "t"), tmp_path / "b", repeat=2
    )
    assert [r.run for r in records] == [1, 2]
    # one client per model and run
    assert sorted(factory.made) == ["q", "q", "t", "t", "w", "w"]  # type: ignore[attr-defined]
    basic = records[0].stages[2]
    assert set(basic.tokens) == {"w", "q", "t"}
    assert (tmp_path / "b" / CASE / "run-2" / "record.json").is_file()


def test_a_stage_that_escalates_ends_the_chain(tmp_path: Path) -> None:
    root = tmp_path / "cases"
    write_case(root, config={"team_max_rounds": 1})
    answers = chain_answers()
    # BRD: an unusable answer uses the only round; it is charged and the run escalates
    answers["submit_brd"] = [LLMOutputError("no tool call", 70, 7)]
    records = run_batch(
        [find_case(root, CASE)], factory_of(ByTool(answers)), Models("m1"), tmp_path / "b"
    )
    [record] = records
    assert record.result == "brd escalated"
    assert [s.status for s in record.stages] == ["escalated", "not run", "not run", "not run"]
    brd = record.stages[0]
    assert brd.tokens["m1"]["unusable"] == 1
    assert brd.tokens["m1"]["input_new"] == 70 and brd.tokens["m1"]["output"] == 7
    assert brd.gate_errors == 1
    assert record.documents == []


def test_a_stage_that_raises_is_recorded_as_failed(cases: Path, tmp_path: Path) -> None:
    answers = chain_answers()
    answers["submit_srs"] = [LLMError("gateway down")]
    [record] = run_batch(
        [find_case(cases, CASE)], factory_of(ByTool(answers)), Models("m1"), tmp_path / "b"
    )
    srs = record.stages[1]
    assert record.stages[0].status == "done"
    assert srs.status in {"escalated", "failed"}
    assert record.result.startswith("srs ")
    assert [s.status for s in record.stages[2:]] == ["not run", "not run"]


def test_a_folder_that_holds_a_batch_is_refused(cases: Path, tmp_path: Path) -> None:
    out = tmp_path / "b"
    out.mkdir()
    (out / "batch.json").write_text("{}", "utf-8")
    with pytest.raises(BenchError, match="holds a batch"):
        run_batch([find_case(cases, CASE)], factory_of(ByTool({})), Models("m1"), out)
    with pytest.raises(BenchError, match="at least one case"):
        run_batch([], factory_of(ByTool({})), Models("m1"), tmp_path / "c")
    with pytest.raises(BenchError, match="at least 1"):
        run_batch(
            [find_case(cases, CASE)], factory_of(ByTool({})), Models("m1"), tmp_path / "d", repeat=0
        )


def test_work_trees_are_kept_when_asked(cases: Path, tmp_path: Path) -> None:
    work = tmp_path / "work"
    run_batch(
        [find_case(cases, CASE)],
        factory_of(ByTool(chain_answers())),
        Models("m1"),
        tmp_path / "b",
        work=work,
        keep_work=True,
    )
    assert (work / f"{CASE}-run-1" / "projects" / "PRJ-001" / "project.json").is_file()


def test_mailbox_counts_gate_messages_and_qa_rules(tmp_path: Path) -> None:
    messages = [
        {"sender": "qa", "body": "[BRD-01] ref: Split it."},
        {"sender": "qa", "body": "[BRD-01] ref: downgraded (new after the first review)"},
        {"sender": "qa", "body": "[BRD-03] ref: Vague."},
        {"sender": "gate", "body": "line 3 is not covered"},
        {"sender": "writer", "body": "[BRD-09] not QA"},
    ]
    (tmp_path / "mailbox.json").write_text(json.dumps(messages), "utf-8")
    assert mailbox_counts(tmp_path) == (1, {"BRD-01": 1, "BRD-03": 1})
    assert mailbox_counts(tmp_path / "none") == (0, {})
