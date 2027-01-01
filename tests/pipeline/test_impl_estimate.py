"""Spec 57: `masterba impl-estimate` and the estimate of the rest while a run runs."""

import json
from typing import Any

from masterba.cli_sandbox import impl_estimate_cli
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.pipeline.impl_estimate import estimate_run
from masterba.team.workspace import PROGRESS
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import NEST, happy_models, happy_sandbox


def test_with_no_finished_run_there_is_no_estimate(chain: ProjectStore, capsys: Any) -> None:
    assert estimate_run(chain) is None
    assert impl_estimate_cli(chain) == 3
    assert json.loads(capsys.readouterr().out)["status"] == "no_measures"


def test_a_finished_run_gives_the_next_one_its_estimate(chain: ProjectStore, capsys: Any) -> None:
    lines: list[str] = []
    token = PROGRESS.set(lines.append)
    try:
        result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    finally:
        PROGRESS.reset(token)
    assert result.status is TeamRunStatus.DONE, result.escalations
    # while it ran: after each green slice but the last, what is left (this run's slices)
    rest = [line for line in lines if " estimate of the rest: " in line]
    assert len(rest) == 3 and rest[0].endswith(" tokens")
    assert rest[0].startswith(f"{result.run_id} estimate of the rest: ")

    assert impl_estimate_cli(chain) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["measures"] == {"runs": [f"PRJ-001 {result.run_id}"], "slices": 3}
    assert found["counts"] == {"ut": 5, "it_st": 9, "slices": 3}
    names = [p["name"] for p in found["parts"]]
    assert names == ["before the slices", "SL-01", "SL-02", "SL-03", "system"]
    assert 0 < found["low"] <= found["high"]
    assert found["budget"] == 3_000_000 and found["fits"] == "yes"
