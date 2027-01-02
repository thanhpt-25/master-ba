"""Ledger rows from a benchmark batch, to propose lessons from it (spec 70 section 4)."""

from collections.abc import Collection
from pathlib import Path

from masterba.bench.lessons_compare import STAGES
from masterba.bench.report import load_batch
from masterba.lessons.ledger import LedgerRow


def batch_rows(folder: Path, hold_out: Collection[str] = ()) -> list[LedgerRow]:
    """One row per first-round key of each run; a run's case is its project."""
    batch = load_batch(folder)
    rows: list[LedgerRow] = []
    for case, runs in sorted(batch.cases.items()):
        if case in hold_out:
            continue
        for scored in runs:
            record = scored.record
            for stage in record.stages:
                for role, keys in sorted(stage.first_round.items()):
                    for key in keys:
                        rows.append(
                            LedgerRow(
                                project=case,
                                run_id=f"run-{record.run}",
                                stage=STAGES.get(stage.stage, stage.stage),
                                role=role,
                                source="qa" if key.startswith("qa: ") else "gate",
                                key=key,
                                first_round=1,
                                rounds=1,
                                fixed=stage.status == "done",
                                run_status=stage.status,
                            )
                        )
    return rows


__all__ = ["batch_rows"]
