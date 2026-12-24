"""What a Decision Record of the team costs a run, and one that did not finish (spec 47 s. 4)."""

import json
from collections.abc import Iterator
from contextlib import contextmanager

from masterba.impl.decision import DECISION_AGENT
from masterba.impl.ledger import RunLedger
from masterba.models import DecisionRecord, TeamRun
from masterba.models.enums import DrStatus, TeamRunStatus
from masterba.trace_store import ProjectStore, get_decision_record, list_decision_records
from masterba.trace_store.git import commit_paths

SUMMARY = "team-summary.json"


def decision_ledger(store: ProjectStore, run_id: str) -> RunLedger:
    return RunLedger(store.path / "runs" / run_id, "decision")


def source_run(store: ProjectStore, dr: DecisionRecord) -> str | None:
    """The run whose stop led to a DR of the decision agent."""
    run_id = (dr.source or "").partition(":")[0]
    known = bool(run_id) and (store.path / "runs" / run_id / SUMMARY).is_file()
    return run_id if known and dr.approver == DECISION_AGENT else None


def run_tokens(store: ProjectStore, run_id: str) -> int:
    path = store.path / "runs" / run_id / SUMMARY
    return TeamRun.model_validate_json(path.read_text(encoding="utf-8")).tokens_used or 0


@contextmanager
def charged(store: ProjectStore, run_id: str) -> Iterator[None]:
    """Add the calls made to settle a stop of a run to the tokens of that run."""
    ledger = decision_ledger(store, run_id)
    before = len(ledger.calls())
    try:
        yield
    finally:
        spent = sum(
            int(row.get(name) or 0)
            for row in ledger.calls()[before:]
            for name in ("tokens_in", "tokens_out")
        )
        if spent:
            path = store.path / "runs" / run_id / SUMMARY
            data = json.loads(path.read_text(encoding="utf-8"))
            data["tokens_used"] = (data.get("tokens_used") or 0) + spent
            text = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
            path.write_text(text, encoding="utf-8")
            commit_paths(
                store.root, [path], f"code({store.project_id}): count the decision of {run_id}"
            )


def unfinished_dr(store: ProjectStore, run_id: str) -> str | None:
    """The oldest DR made for this run whose propagation stopped half way."""
    for dr in sorted(list_decision_records(store), key=lambda d: d.id):
        if dr.status is DrStatus.APPROVED and source_run(store, dr) == run_id:
            return dr.id
    return None


def not_propagated(store: ProjectStore, dr_id: str) -> str:
    """Why the propagation of a DR stopped, for the known gap of the run."""
    from masterba.change.propagate import order_problem  # change.propagate imports pipeline

    head = f"{dr_id} was made but its propagation did not finish"
    waits = order_problem(store, get_decision_record(store, dr_id))
    if waits:
        return f"{head}: {waits}"
    for path in sorted((store.path / "runs").glob(f"RUN-????/{SUMMARY}"), reverse=True):
        run = TeamRun.model_validate_json(path.read_text(encoding="utf-8"))
        if run.trigger == dr_id and run.status is not TeamRunStatus.DONE:
            why = "; ".join(run.escalations)[:500]
            return f"{head}: {run.run_id} ({run.stage.value}) stopped: {why}"
    return head


__all__ = [
    "charged",
    "decision_ledger",
    "not_propagated",
    "run_tokens",
    "source_run",
    "unfinished_dr",
]
