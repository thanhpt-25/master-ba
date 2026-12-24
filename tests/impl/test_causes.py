"""Failing cases grouped by cause (spec 47 section 6.1)."""

import pytest

from masterba.impl.causes import failures_of, group_causes, normalised, signature
from masterba.impl.sandbox import CaseOutcome, SandboxResult, SandboxStep
from masterba.models.enums import TestResult


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("employee E0012 not found", "employee E0345 not found"),
        ("Unable to find role 'admin'", "Unable to find role 'hr'"),
        ("expected 2026-04-01T09:00:00Z to be null", "expected 2025-12-31 to be null"),
        (
            "id 3f2504e0-4f89-11d3-9a0c-0305e82c3301 is taken",
            "id 9b2504e0-4f89-11d3-9a0c-0305e82c33ff is taken",
        ),
        ("\x1b[31mTimeout 5000ms exceeded\x1b[39m", "Timeout 30000ms exceeded"),
        ("TC-ST-0001: page is blank", "TC-ST-0044: page is blank"),
    ],
)
def test_messages_that_differ_only_in_values_have_one_signature(one: str, other: str) -> None:
    assert normalised(one) == normalised(other)


def test_an_http_status_is_part_of_the_cause() -> None:
    assert normalised("expected 201, received 403") != normalised("expected 201, received 500")


def test_the_setup_and_the_case_are_different_steps() -> None:
    hook = signature("TC-ST-0001", '"beforeEach" hook: POST /departments returned 403')
    case = signature("TC-ST-0001", "POST /departments returned 403")
    assert (hook.level, hook.step, case.step) == ("ST", "setup", "case")


def test_the_cause_with_most_cases_comes_first() -> None:
    causes = group_causes(
        {
            "TC-IT-0001": "missing key MANAGER_1",
            "TC-ST-0003": "beforeAll: 403 for user 7",
            "TC-ST-0001": "beforeAll: 403 for user 12",
            "TC-ST-0002": "Target crashed",
        }
    )
    assert causes[0].cases == ("TC-ST-0001", "TC-ST-0003")
    assert len(causes) == 3
    assert causes[0].line().startswith("2 ST case(s), setup: beforeAll: 403 for user 7")


def test_failures_name_the_cases_that_failed_or_did_not_run() -> None:
    def case(tc: str, result: TestResult, message: str = "") -> CaseOutcome:
        return CaseOutcome(tc, "it", result, message=message, tc_ids=(tc,))

    result = SandboxResult(
        SandboxStep.TEST_IT,
        1,
        (
            case("TC-IT-0001", TestResult.PASSED),
            case("TC-IT-0002", TestResult.FAILED, "boom"),
            case("TC-IT-0003", TestResult.SKIPPED),
        ),
    )
    wanted = ["TC-IT-0001", "TC-IT-0002", "TC-IT-0003", "TC-IT-0004"]
    assert failures_of(result, wanted) == {"TC-IT-0002": "boom", "TC-IT-0004": "(did not run)"}
