"""The quality benchmark: fixed cases, unattended runs, records, scores and replay (spec 17)."""

from masterba.bench.cases import BenchCase, CaseError, find_case, list_cases, load_case
from masterba.bench.record import RunRecord, StageRecord, read_record, read_scores
from masterba.bench.replay import ReplayResult, replay_recording
from masterba.bench.report import Thresholds, compare_markdown, load_batch, to_markdown
from masterba.bench.runner import BenchError, Models, run_batch, run_chain
from masterba.bench.tally import Tally, TallyLLM

__all__ = [
    "BenchCase",
    "BenchError",
    "CaseError",
    "Models",
    "ReplayResult",
    "RunRecord",
    "StageRecord",
    "Tally",
    "TallyLLM",
    "Thresholds",
    "compare_markdown",
    "find_case",
    "list_cases",
    "load_batch",
    "load_case",
    "read_record",
    "read_scores",
    "replay_recording",
    "run_batch",
    "run_chain",
    "to_markdown",
]
