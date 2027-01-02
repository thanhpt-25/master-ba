"""A work tree with document stage runs and implementation reports, written as files."""

import json
from pathlib import Path
from typing import Any

from masterba.models.code import CallTotals, CodeReport, SliceReport


def message(sender: str, to: str, body: str, round_no: int = 1) -> dict[str, Any]:
    return {"sender": sender, "to": to, "type": "feedback", "ref": None, "round": round_no,
            "body": body}  # fmt: skip


def doc_run(
    root: Path,
    project: str,
    run_id: str,
    messages: list[dict[str, Any]],
    *,
    stage: str = "SRS",
    status: str = "done",
) -> Path:
    run_dir = root / "projects" / project / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    summary = {"run_id": run_id, "stage": stage, "status": status, "rounds": 2}
    (run_dir / "team-summary.json").write_text(json.dumps(summary), encoding="utf-8")
    (run_dir / "mailbox.json").write_text(json.dumps(messages), encoding="utf-8")
    return run_dir


def code_report(root: Path, project: str, run_id: str, fixed: dict[str, list[str]]) -> Path:
    report = CodeReport(
        run_id=run_id,
        profile="nestjs-react",
        run_at="2027-01-02T10:00:00+07:00",
        slices=[SliceReport(id=s, title=s, fixed=keys) for s, keys in fixed.items()],
        calls=[CallTotals(by="model", name="claude-test", calls=3)],
    )
    folder = root / "projects" / project / "code" / "reports"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{run_id}.json"
    path.write_text(report.model_dump_json(), encoding="utf-8")
    return path
