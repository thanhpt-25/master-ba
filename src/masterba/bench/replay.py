"""Replays a recorded benchmark run with no model call (spec 17 section 6).

A recording is a run folder written with `--transcripts`: `record.json` and
`transcripts/<stage>/`. Each stage's calls are answered by `ReplayLLM` (spec 53) from that
stage's transcripts; the first call that differs stops the stage, and the chain with it.
"""

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from masterba.bench.cases import find_case
from masterba.bench.record import RECORD, read_record, write_json
from masterba.bench.runner import BenchError, StageLLMs, prepare_work_tree, run_chain
from masterba.llm.replay import ReplayLLM, ReplayStop
from masterba.llm.replay import read_record as read_calls
from masterba.models.enums import ReviewStage

REPORT = "replay.json"
ACCEPT = "accept.json"


@dataclass
class ReplayResult:
    recording: str
    stages: list[dict[str, Any]] = field(default_factory=list)
    accepted: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return all(s["ok"] or s["stage"] in self.accepted for s in self.stages)

    def as_dict(self) -> dict[str, Any]:
        return {
            "recording": self.recording,
            "ok": self.ok,
            "accepted": self.accepted,
            "stages": self.stages,
        }


def _accepted(folder: Path) -> dict[str, str]:
    """Stages whose divergence a change meant, with the reason (`accept.json`)."""
    path = folder / ACCEPT
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    stages = data.get("stages") if isinstance(data, dict) else None
    if not isinstance(stages, dict) or not all(
        isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in stages.items()
    ):
        raise BenchError(f'{path}: give {{"stages": {{"<stage>": "<reason>"}}}}')
    return dict(stages)


def replay_recording(
    recording: Path, cases_root: Path, *, work: Path | None = None, report: Path | None = None
) -> ReplayResult:
    """Replay a recording; `report` is where `replay.json` goes (nowhere when None)."""
    record_path = recording / RECORD
    if not record_path.is_file():
        raise BenchError(f"{recording} has no {RECORD}; it is not a benchmark run folder")
    record = read_record(record_path)
    transcripts = recording / "transcripts"
    if not transcripts.is_dir():
        raise BenchError(f"{recording} has no transcripts; record the run with --transcripts")
    case = find_case(cases_root, record.case)
    if case.intake_sha256() != record.intake_sha256:
        raise BenchError(
            f"the intake of {case.id} changed since {recording} was recorded; record it again"
        )
    replays: dict[ReviewStage, ReplayLLM] = {}
    recorded = {s.stage: s for s in record.stages}

    def llms_for(stage: ReviewStage) -> StageLLMs:
        folder = transcripts / stage.value
        calls = read_calls(folder) if folder.is_dir() else []
        replay = ReplayLLM(calls, source=str(folder))
        replays[stage] = replay
        return StageLLMs(replay, replay, replay)

    scratch = work or Path(tempfile.mkdtemp(prefix="masterba-replay-"))
    root = scratch / f"{case.id}-replay"
    try:
        prepare_work_tree(root)
        outcome = run_chain(case, root, llms_for, interrupt=(ReplayStop,))
    finally:
        if work is None:
            shutil.rmtree(scratch, ignore_errors=True)
    result = ReplayResult(str(recording), accepted=_accepted(recording))
    for stage in outcome.stages:
        before = recorded.get(stage.stage)
        expected = before.status if before else "not run"
        replay = replays.get(ReviewStage(stage.stage))
        told = replay.report() if replay else None
        finished = told is None or (told["ended"] == "finished" and not told["records_left"])
        entry: dict[str, Any] = {
            "stage": stage.stage,
            "recorded": expected,
            "now": stage.status,
            "ok": finished and stage.status == expected,
        }
        if told is not None:
            entry.update(
                ended=told["ended"],
                answered=told["answered"],
                records_left=told["records_left"],
                difference=told["difference"],
                chars_recorded=told["chars_recorded"],
                chars_now=told["chars_now"],
            )
        if stage.error:
            entry["error"] = stage.error
        result.stages.append(entry)
    if report is not None:
        write_json(report, result.as_dict())
    return result


__all__ = ["ACCEPT", "REPORT", "ReplayResult", "replay_recording"]
