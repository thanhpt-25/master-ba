"""The ledger of what the agents were stopped for, across runs and projects (spec 68).

Rebuilt from the runs of the work tree each time, with no model call. No document text is
kept: a row is a key (a checklist id, a normalised gate message, a fix note's key) and where
it was raised.
"""

import json
import re
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from masterba.guard.mask import Masker
from masterba.impl.causes import normalised
from masterba.models.base import FrozenModel
from masterba.models.code import CodeReport

LEDGER = Path("lessons") / "ledger.jsonl"
KEY_CHARS = 120
UNUSABLE = "the last answer could not be used"
DOWNGRADED = ": downgraded ("
_ISSUE = re.compile(r"^\[([^\]]+)\] ")
_RUN = re.compile(r"^RUN-\d{4,}$")

Source = Literal["qa", "gate", "code-gate", "review"]


class LedgerRow(FrozenModel):
    project: str
    run_id: str
    stage: str
    role: str
    source: Source
    key: str
    first_round: int = Field(ge=1)
    rounds: int = Field(ge=1)
    fixed: bool
    run_status: str
    models: list[str] = Field(default_factory=list)


def _cut(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= KEY_CHARS else line[: KEY_CHARS - 3].rstrip() + "..."


def gate_message_key(body: str) -> str | None:
    """The key of a draft gate message; None for an answer the model could not make usable."""
    if body.startswith(UNUSABLE):
        return None
    return _cut(f"gate: {normalised(body)}")


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def document_rows(project: str, run_dir: Path) -> list[LedgerRow]:
    """Rows of one document stage run: its QA issues and its gate messages (section 2)."""
    summary = _load(run_dir / "team-summary.json")
    stage = str(summary.get("stage", ""))
    if stage == "CODE":
        return []
    status = str(summary.get("status", ""))
    seen: dict[tuple[Source, str, str], list[int]] = {}
    last = 0
    for message in _load(run_dir / "mailbox.json"):
        body = str(message.get("body", ""))
        sender = message.get("sender")
        key: str | None = None
        source: Source
        if sender == "qa" and (m := _ISSUE.match(body)) and DOWNGRADED not in body:
            key, source = f"qa: {m[1]}", "qa"
        elif sender == "gate":
            key, source = gate_message_key(body), "gate"
        if key is None:
            continue
        number = int(message.get("round") or 1)
        last = max(last, number)
        seen.setdefault((source, str(message.get("to", "")), key), []).append(number)
    rows = []
    for (source, role, key), numbers in seen.items():
        rows.append(
            LedgerRow(
                project=project,
                run_id=run_dir.name,
                stage=stage,
                role=role,
                source=source,
                key=key,
                first_round=min(numbers),
                rounds=len(set(numbers)),
                fixed=status == "done" or last not in numbers,
                run_status=status,
            )
        )
    return rows


def _code_rows(project: str, report: CodeReport) -> list[LedgerRow]:
    """Rows of one implementation run: the keys its finished slices fixed (spec 67)."""
    models = sorted({c.name for c in report.calls if c.by == "model"})
    rows = []
    for item in report.slices:
        for key in dict.fromkeys(item.fixed):
            rows.append(
                LedgerRow(
                    project=project,
                    run_id=report.run_id,
                    stage="CODE",
                    role="coder",
                    source="review" if key.startswith("review:") else "code-gate",
                    key=key,
                    first_round=1,
                    rounds=1,
                    fixed=True,
                    run_status="reported",
                    models=models,
                )
            )
    return rows


def masked(rows: Iterable[LedgerRow]) -> Iterator[LedgerRow]:
    masker = Masker()
    for row in rows:
        key = masker.redact(row.key)
        yield row if key == row.key else row.model_copy(update={"key": key})


def project_rows(project_dir: Path) -> list[LedgerRow]:
    """Every row of one project, runs in order; a file that cannot be read is skipped."""
    project = project_dir.name
    rows: list[LedgerRow] = []
    for run_dir in sorted(p for p in (project_dir / "runs").glob("RUN-*") if _RUN.match(p.name)):
        try:
            rows += document_rows(project, run_dir)
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    for path in sorted((project_dir / "code" / "reports").glob("RUN-*.json")):
        try:
            report = CodeReport.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rows += _code_rows(project, report)
    return list(masked(rows))


def stage_runs(root: Path) -> set[tuple[str, str, str]]:
    """(project, run, stage) of every run of the work tree, with or without rows (spec 69)."""
    out: set[tuple[str, str, str]] = set()
    for project_dir in sorted(p for p in (root / "projects").glob("*") if p.is_dir()):
        for run_dir in (project_dir / "runs").glob("RUN-*"):
            try:
                stage = str(_load(run_dir / "team-summary.json").get("stage", ""))
            except (OSError, ValueError, AttributeError):
                continue
            if stage and stage != "CODE":
                out.add((project_dir.name, run_dir.name, stage))
        for path in (project_dir / "code" / "reports").glob("RUN-*.json"):
            out.add((project_dir.name, path.stem, "CODE"))
    return out


def build_ledger(root: Path) -> list[LedgerRow]:
    rows: list[LedgerRow] = []
    for project_dir in sorted(p for p in (root / "projects").glob("*") if p.is_dir()):
        rows += project_rows(project_dir)
    return rows


def write_ledger(root: Path, rows: Sequence[LedgerRow]) -> Path:
    path = root / LEDGER
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(row.model_dump_json() + "\n" for row in rows)
    path.write_text(text, encoding="utf-8")
    return path


def read_ledger(root: Path) -> list[LedgerRow] | None:
    """The ledger as written last, or None when there is none."""
    path = root / LEDGER
    if not path.is_file():
        return None
    return [
        LedgerRow.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


__all__ = [
    "LEDGER",
    "LedgerRow",
    "build_ledger",
    "document_rows",
    "gate_message_key",
    "masked",
    "project_rows",
    "read_ledger",
    "stage_runs",
    "write_ledger",
]
