"""The record of one benchmark run and the reviewer's score form (spec 17 sections 4 and 5)."""

import json
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from masterba.models.base import FrozenModel

RECORD = "record.json"
SCORES = "scores.json"
BATCH = "batch.json"
SCALE = "1 = unusable, 3 = usable after normal review edits, 5 = hand to the customer as is"
CRITERIA = ("completeness", "correctness", "testability", "wording", "structure")

StageStatus = Literal[
    "done", "escalated", "waiting_for_input", "running", "failed", "stopped", "not run"
]


class StageRecord(FrozenModel):
    stage: str
    status: StageStatus
    run_id: str | None = None
    error: str | None = None
    rounds: int = 0
    issues_raised: int = 0
    issues_resolved: int = 0
    escalations: list[str] = Field(default_factory=list)
    gate_errors: int = 0
    qa_rules: dict[str, int] = Field(default_factory=dict)
    # Spec 70 section 2: the ledger keys raised in the stage's first round, by role.
    first_round: dict[str, list[str]] = Field(default_factory=dict)
    customer_questions: int = 0
    tokens_used: int = 0
    tokens: dict[str, dict[str, int]] = Field(default_factory=dict)
    cost: dict[str, float] | None = None
    seconds: float = 0.0


class DocumentFigures(FrozenModel):
    doc_id: str
    version: int
    status: str
    items: int
    traced_upstream: int
    traced_downstream: int
    missing_sections: list[str] = Field(default_factory=list)
    style_findings: dict[str, int] = Field(default_factory=dict)
    open_questions: int = 0


class RunRecord(FrozenModel):
    case: str
    run: int
    intake_sha256: str
    models: dict[str, str]
    started: str
    seconds: float
    result: str
    stages: list[StageRecord]
    documents: list[DocumentFigures] = Field(default_factory=list)
    intake_lines_uncovered: list[int] = Field(default_factory=list)
    currency: str | None = None
    # Spec 70 section 2: the approved lessons the run's prompts had, `STAGE role key`.
    lessons: list[str] = Field(default_factory=list)

    @property
    def done(self) -> bool:
        return self.result == "done"

    def tokens_by_model(self) -> dict[str, dict[str, int]]:
        total: dict[str, dict[str, int]] = {}
        for stage in self.stages:
            for model, row in stage.tokens.items():
                into = total.setdefault(model, {})
                for key, value in row.items():
                    into[key] = into.get(key, 0) + value
        return total

    def cost_total(self) -> float | None:
        costs = [s.cost for s in self.stages if s.cost is not None]
        if not costs:
            return None
        return round(sum(sum(c.values()) for c in costs), 6)


def score_form(documents: list[DocumentFigures]) -> dict[str, Any]:
    """The empty form a reviewer fills in: 1 to 5 per criterion and document."""
    return {
        "reviewer": "",
        "date": "",
        "scale": SCALE,
        "documents": {
            d.doc_id: {"version": d.version, **dict.fromkeys(CRITERIA), "notes": ""}
            for d in documents
        },
    }


def read_scores(path: Path) -> dict[str, dict[str, int]]:
    """The scores written in a form, per document; a criterion still empty is left out.

    A value outside 1 to 5 is refused, so a typing slip does not count.
    """
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, int]] = {}
    for doc_id, row in (data.get("documents") or {}).items():
        scored: dict[str, int] = {}
        for criterion in CRITERIA:
            value = row.get(criterion) if isinstance(row, dict) else None
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 5:
                raise ValueError(f"{path}: {doc_id} {criterion} is {value!r}, not 1 to 5")
            scored[criterion] = value
        out[doc_id] = scored
    return out


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_record(path: Path) -> RunRecord:
    return RunRecord.model_validate_json(path.read_text(encoding="utf-8"))


__all__ = [
    "BATCH",
    "CRITERIA",
    "DocumentFigures",
    "RECORD",
    "RunRecord",
    "SCORES",
    "StageRecord",
    "read_record",
    "read_scores",
    "score_form",
    "write_json",
]
