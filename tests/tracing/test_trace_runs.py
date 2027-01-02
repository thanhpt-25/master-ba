"""Spec 64: runs with FakeLLM leave a trace that adds up to what they charged."""

import json
import subprocess
from pathlib import Path

from factories import (
    bad_draft,
    draft_for,
    intake_path,
    login_srs_draft,
    make_config,
    qa_block,
    qa_pass,
)
from masterba.impl.ledger import RunLedger, token_split
from masterba.llm import FakeLLM
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import SRS_DOC_ID, Resume, run_brd, run_impl, run_srs
from masterba.trace_store import ProjectStore, create_project
from masterba.tracing import read_trace, summarize, timeline
from pipeline.test_impl_pipeline import NEST, happy_models, happy_sandbox

TEMPLATES = Path(__file__).parents[2] / "templates"
LOGIN = "login_system.txt"


def _total(tokens: dict[str, int]) -> int:
    return tokens["input_new"] + tokens["input_cached"] + tokens["output"]


def test_a_brd_run_traces_every_call_gate_review_and_round(
    store: ProjectStore, git_repo: Path
) -> None:
    llm = FakeLLM([bad_draft(), draft_for(LOGIN), qa_block(), draft_for(LOGIN), qa_pass()])
    result = run_brd(store, TEMPLATES, llm, intake_path(LOGIN))
    assert result.status is TeamRunStatus.DONE
    run_dir = store.path / "runs" / result.run_id
    rows = read_trace(run_dir)
    summary = summarize(rows)
    assert summary["calls"] == len(llm.calls) == 5
    assert _total(summary["tokens"]) == result.tokens_used
    assert (summary["run"], summary["project"], summary["stage"]) == (
        result.run_id,
        "PRJ-001",
        "BRD",
    )
    assert summary["status"] == "done" and summary["rounds"] == result.rounds == 3
    assert set(summary["by_role"]) == {"writer", "qa"}
    kinds = [e["kind"] for e in rows]
    assert kinds[0] == "open" and kinds[-1] == "finish"
    assert {"round", "gate", "review", "call"} <= set(kinds)
    calls = [e for e in timeline(rows) if e["kind"] == "call"]
    assert [(c["role"], c["round"], c["result"]) for c in calls] == [
        ("writer", 1, "gate failed"),
        ("writer", 2, "accepted"),
        ("qa", 2, "accepted"),
        ("writer", 3, "accepted"),
        ("qa", 3, "accepted"),
    ]
    assert {c["tool"] for c in calls} == {"submit_brd", "submit_qa_report"}
    # numbers and names only: no text of the intake or of a draft
    text = (run_dir / "trace.jsonl").read_text(encoding="utf-8")
    assert "login" not in text.lower() and "portal" not in text.lower()
    # committed with the run record
    tracked = subprocess.run(
        ["git", "ls-files", str(run_dir / "trace.jsonl")],
        cwd=git_repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert tracked.strip().endswith("trace.jsonl")


def test_a_resumed_run_appends_to_its_trace(projects_root: Path) -> None:
    store = create_project(projects_root, make_config(max_rounds=1))
    run_brd(store, TEMPLATES, FakeLLM([draft_for(LOGIN), qa_pass()]), intake_path(LOGIN))
    blocked = qa_block("SRS-01", f"{SRS_DOC_ID}#item.1", "Two obligations.")
    first = run_srs(store, TEMPLATES, FakeLLM([login_srs_draft(), blocked]))
    assert first.status is TeamRunStatus.ESCALATED
    result = run_srs(
        store, TEMPLATES, FakeLLM([login_srs_draft(), qa_pass()]), resume=Resume(first.run_id)
    )
    rows = read_trace(store.path / "runs" / first.run_id)
    assert [e.get("resumed") for e in rows if e["kind"] == "open"] == [0, 1]
    assert [e["status"] for e in rows if e["kind"] == "finish"] == ["escalated", "done"]
    summary = summarize(rows)
    assert summary["calls"] == 4 and summary["resumed"] == 1
    assert _total(summary["tokens"]) == result.tokens_used


def test_an_implementation_run_traces_what_its_ledger_counts_once(chain: ProjectStore) -> None:
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    run_dir = chain.path / "runs" / result.run_id
    rows = read_trace(run_dir)
    ledger = RunLedger(run_dir).calls()
    summary = summarize(rows)
    assert summary["calls"] == len(ledger)
    split = token_split(ledger)
    assert summary["tokens"] == {k: split[k] for k in ("input_new", "input_cached", "output")}
    assert {m: v["calls"] for m, v in summary["by_model"].items()} == {
        m: v["calls"] for m, v in split["by_model"].items()
    }
    calls = [e for e in timeline(rows) if e["kind"] == "call"]
    assert [c["result"] for c in calls] == [r["result"] for r in ledger]
    assert {c["step"] for c in calls} == {r["stage"] for r in ledger}
    assert all("cause" not in c for c in calls)
    assert json.loads((run_dir / "team-summary.json").read_text("utf-8"))["status"] == "done"
