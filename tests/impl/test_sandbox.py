from pathlib import Path

import pytest

from masterba.impl import (
    CaseOutcome,
    FakeSandbox,
    JUnitError,
    Limits,
    SandboxResult,
    SandboxStep,
    parse_junit,
    read_junit_files,
    tc_ids_in,
)
from masterba.impl.sandbox import cut, selected_command
from masterba.models.enums import TestResult

JUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<testsuites>
  <testsuite name="Order">
    <testcase classname="Order" name="TC-UT-0001 rejects a negative total" time="0.01"/>
    <testcase classname="tests.test_order" name="test_TC_UT_0002_adds_a_line" time="0.2">
      <failure message="expected 2, got 1">stack</failure>
    </testcase>
    <testcase classname="Order" name="TC-IT-0003 saves" time="x"><error>boom</error></testcase>
    <testcase classname="Order" name="pending"><skipped/>
      <properties><property name="tc" value="TC-UT-0004"/></properties>
    </testcase>
  </testsuite>
</testsuites>
"""


def test_junit_cases_carry_results_and_test_case_ids() -> None:
    cases = parse_junit(JUNIT)
    assert [(c.tc_ids, c.result) for c in cases] == [
        (("TC-UT-0001",), TestResult.PASSED),
        (("TC-UT-0002",), TestResult.FAILED),
        (("TC-IT-0003",), TestResult.ERROR),
        (("TC-UT-0004",), TestResult.SKIPPED),
    ]
    assert cases[1].message == "expected 2, got 1"
    assert cases[2].seconds == 0.0


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('<!DOCTYPE x [<!ENTITY a "b">]><testsuites/>', "DOCTYPE"),
        ("<testsuites>", "not XML"),
        ("<html/>", "not a JUnit report"),
        ("<testsuites>" + "x" * 5_000_001 + "</testsuites>", "too large"),
    ],
)
def test_unsafe_or_foreign_junit_is_refused(text: str, message: str) -> None:
    with pytest.raises(JUnitError, match=message):
        parse_junit(text)


def test_reading_report_files(tmp_path: Path) -> None:
    assert read_junit_files([]) == ([], "no JUnit report was written")
    good = tmp_path / "a.xml"
    good.write_text(JUNIT, encoding="utf-8")
    cases, error = read_junit_files([good])
    assert len(cases) == 4 and error is None
    bad = tmp_path / "b.xml"
    bad.write_text("<html/>", encoding="utf-8")
    _, error = read_junit_files([good, bad])
    assert error is not None and error.startswith("b.xml")


def _case(result: TestResult, *tcs: str) -> CaseOutcome:
    return CaseOutcome(name="t", classname="c", result=result, tc_ids=tcs)


def test_a_result_passes_only_when_clean() -> None:
    ok = SandboxResult(SandboxStep.TEST_UNIT, 0, (_case(TestResult.PASSED, "TC-UT-0001"),))
    assert ok.passed
    assert not SandboxResult(SandboxStep.TEST_UNIT, 1).passed
    assert not SandboxResult(SandboxStep.TEST_UNIT, 0, timed_out=True).passed
    assert not SandboxResult(SandboxStep.TEST_UNIT, 0, result_error="missing").passed
    failing = SandboxResult(SandboxStep.TEST_UNIT, 0, (_case(TestResult.FAILED),))
    assert not failing.passed


def test_results_by_test_case_keep_the_worst_and_a_timeout_is_error() -> None:
    cases = (
        _case(TestResult.PASSED, "TC-UT-0001"),
        _case(TestResult.FAILED, "TC-UT-0001"),
        _case(TestResult.SKIPPED, "TC-UT-0002"),
        _case(TestResult.PASSED, "TC-UT-0002"),
    )
    result = SandboxResult(SandboxStep.TEST_UNIT, 1, cases)
    assert result.results_by_tc() == {
        "TC-UT-0001": TestResult.FAILED,
        "TC-UT-0002": TestResult.PASSED,
    }
    timed_out = SandboxResult(SandboxStep.TEST_UNIT, 0, cases, timed_out=True)
    assert set(timed_out.results_by_tc().values()) == {TestResult.ERROR}


def test_fake_sandbox_plays_its_script_and_fails_when_it_runs_out(tmp_path: Path) -> None:
    red = SandboxResult(SandboxStep.TEST_UNIT, 1, (_case(TestResult.FAILED, "TC-UT-0001"),))
    green = SandboxResult(SandboxStep.TEST_UNIT, 0, (_case(TestResult.PASSED, "TC-UT-0001"),))
    sandbox = FakeSandbox({SandboxStep.TEST_UNIT: [red]})
    sandbox.add(green)
    limits = Limits()
    assert sandbox.run(tmp_path, SandboxStep.TEST_UNIT, limits) is red
    assert sandbox.run(tmp_path, SandboxStep.TEST_UNIT, limits) is green
    unscripted = sandbox.run(tmp_path, SandboxStep.TEST_UNIT, limits)
    assert not unscripted.passed and unscripted.result_error == "no scripted result"
    assert [c[1] for c in sandbox.calls] == [SandboxStep.TEST_UNIT] * 3


def test_limits_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        Limits(wall_seconds=0)


def test_helpers() -> None:
    assert tc_ids_in("TC_ST_0009 and TC-UT-0001", "TC-UT-0001") == ("TC-ST-0009", "TC-UT-0001")
    assert cut("abc", 10) == "abc"
    assert cut("abcdef", 3) == "...\ndef"


def test_a_step_for_some_cases_names_them_in_the_runner_s_own_filter() -> None:
    cases = ["TC-IT-0001", "TC-IT-0012"]
    assert selected_command("jest -t '{pattern}'", cases) == (
        "jest -t 'TC[-_]IT[-_]0001|TC[-_]IT[-_]0012'"
    )
    assert selected_command("pytest -k '{names}'", cases) == (
        "pytest -k 'TC_IT_0001 or TC_IT_0012'"
    )


@pytest.mark.parametrize("cases", [[], ["TC-IT-0001'; rm -rf /"], ["TC-IT-0001", "x"]])
def test_only_case_ids_reach_the_command(cases: list[str]) -> None:
    with pytest.raises(ValueError, match="not test case ids"):
        selected_command("jest -t '{pattern}'", cases)


@pytest.mark.parametrize("profile_id", ["nestjs-react", "fastapi-react"])
def test_each_stack_can_run_single_it_and_st_cases(profile_id: str) -> None:
    from masterba.impl.stack import STACKS_DIR, load_profile

    assert set(load_profile(STACKS_DIR, profile_id).select) == {"test_it", "test_st"}
