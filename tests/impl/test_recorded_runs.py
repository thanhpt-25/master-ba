"""Every record of `tests/fixtures/recorded/` against its gate (spec 47 section 7.1)."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from masterba.impl import load_profile
from masterba.impl.design_scope import check_scope, design_scope
from masterba.impl.recorded import STREAM_LIMIT, as_data, from_data, keep
from masterba.impl.sandbox import CaseOutcome, SandboxResult, SandboxStep
from masterba.impl.stack import STACKS_DIR
from masterba.impl.test_accounts import setup_refusal
from masterba.models.enums import TestResult
from masterba.team.impl_loop import failure_text, red_problems

RECORDS = sorted((Path(__file__).parents[1] / "fixtures" / "recorded").glob("*.json"))
PROFILE = load_profile(STACKS_DIR, "nestjs-react")


def _red(record: dict[str, Any], _tmp: Path) -> list[str]:
    result = from_data(record["result"])
    text = failure_text(result)
    assert all(line in text for line in record["shown"])
    file, ids = record["test_file"], record["test_ids"]
    return red_problems(PROFILE, result, ids, [file], {file: ids})


def _refusal(record: dict[str, Any], _tmp: Path) -> list[str]:
    result = from_data(record["result"])
    failures = {tc: c.message for c in result.cases for tc in c.tc_ids if c.message}
    found = setup_refusal(failures, set(result.results_by_tc()))
    return [found] if found else []


def _scope(record: dict[str, Any], tmp: Path) -> list[str]:
    for path, text in record["files"].items():
        (tmp / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp / path).write_text(text, encoding="utf-8")
    scope = design_scope([*record["documents"], *record["apis"]], record["apis"])
    return check_scope(tmp, PROFILE, sorted(record["files"]), {}, scope).problems


GATES: dict[str, Callable[[dict[str, Any], Path], list[str]]] = {
    "red": _red,
    "refusal": _refusal,
    "scope": _scope,
}


@pytest.mark.parametrize("path", RECORDS, ids=lambda p: p.stem)
def test_a_recorded_finding_gets_the_right_answer(path: Path, tmp_path: Path) -> None:
    record = json.loads(path.read_text(encoding="utf-8"))
    problems = GATES[record["gate"]](record, tmp_path)
    assert len(problems) == len(record["problems"]), problems
    assert all(want in got for want, got in zip(record["problems"], problems, strict=True))


def test_a_result_is_kept_masked_and_reads_back(tmp_path: Path) -> None:
    case = CaseOutcome("TC-UT-0001 x", "unit", TestResult.FAILED, 0.5, "token abc", ("TC-UT-0001",))
    result = SandboxResult(
        SandboxStep.TEST_UNIT,
        1,
        (case,),
        stdout="x" * STREAM_LIMIT + "token abc",
        coverage={"a": 1.0},
    )
    path = keep(tmp_path, result, lambda t: t.replace("abc", "***"))
    assert path.name == "0001-test_unit.json"
    assert keep(tmp_path, result, str).name == "0002-test_unit.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    back = from_data(data)
    assert back.cases[0].message == "token ***" and back.cases[0].tc_ids == ("TC-UT-0001",)
    assert back.stdout.endswith("token ***") and len(back.stdout) == STREAM_LIMIT
    assert as_data(back) == data
