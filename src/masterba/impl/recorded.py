"""Sandbox results kept on disk (spec 47 section 7.1).

A step that does not pass is kept in `runs/RUN-####/sandbox/`, so a finding can be replayed
against a gate later without a model and without the sandbox.
"""

import dataclasses
import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from masterba.impl.sandbox import CaseOutcome, SandboxResult, SandboxStep
from masterba.models.enums import TestResult

FOLDER = "sandbox"
STREAM_LIMIT = 200_000


def as_data(result: SandboxResult, mask: Callable[[str], str] = str) -> dict[str, Any]:
    """The result as JSON data, every text of the run passed through `mask`."""
    data = dataclasses.asdict(result)
    data["step"] = result.step.value
    data["coverage"] = dict(result.coverage)
    for stream in ("stdout", "stderr"):
        data[stream] = mask(str(data[stream])[-STREAM_LIMIT:])
    data["cases"] = [
        {
            **case,
            "result": TestResult(case["result"]).value,
            "message": mask(case["message"]),
            "detail": mask(case["detail"]),
            "page": mask(case["page"]),
            "attachments": list(case["attachments"]),
            "tc_ids": list(case["tc_ids"]),
        }
        for case in data["cases"]
    ]
    return data


def from_data(data: Mapping[str, Any]) -> SandboxResult:
    """The result a record holds; what it leaves out has the default of a run."""
    cases = tuple(
        CaseOutcome(
            **{
                **case,
                "result": TestResult(case["result"]),
                "tc_ids": tuple(case.get("tc_ids", ())),
                "attachments": tuple(case.get("attachments", ())),
            }
        )
        for case in data.get("cases", ())
    )
    return SandboxResult(**{**data, "step": SandboxStep(data["step"]), "cases": cases})


def keep(run_dir: Path, result: SandboxResult, mask: Callable[[str], str]) -> Path:
    """Write the result beside the earlier ones of the run."""
    folder = run_dir / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    number = 1 + max((int(p.name[:4]) for p in folder.glob("[0-9]*.json")), default=0)
    path = folder / f"{number:04d}-{result.step.value}.json"
    text = json.dumps(as_data(result, mask), ensure_ascii=False, indent=1)
    path.write_text(text + "\n", encoding="utf-8")
    return path


__all__ = ["FOLDER", "STREAM_LIMIT", "as_data", "from_data", "keep"]
