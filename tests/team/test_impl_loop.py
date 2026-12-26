from dataclasses import replace

from implhelpers import run
from masterba.impl.sandbox import CaseOutcome, SandboxResult, SandboxStep
from masterba.impl.stack import STACKS_DIR, load_profile
from masterba.impl.tiers import UPGRADE_AFTER
from masterba.models.enums import TestResult
from masterba.team.impl_loop import (
    SliceStats,
    failure_text,
    progress_of,
    red_problems,
    stats_from,
)

NEST = load_profile(STACKS_DIR, "nestjs-react")
FASTAPI = load_profile(STACKS_DIR, "fastapi-react")
UNIT = SandboxStep.TEST_UNIT
FILES = ["backend/test/unit/orders/order.spec.ts"]


def test_a_failing_or_uncompiled_test_is_a_valid_red() -> None:
    assert red_problems(NEST, run(UNIT, failed=["TC-UT-0001"]), ["TC-UT-0001"], FILES) == []
    missing_module = SandboxResult(
        step=UNIT,
        exit_code=1,
        stdout="order.spec.ts:1:23 - error TS2307: Cannot find module '../src/orders/domain/order'",
    )
    assert red_problems(NEST, missing_module, ["TC-UT-0001"], FILES) == []


def test_invalid_reds_are_named() -> None:
    assert red_problems(NEST, run(UNIT, passed=["TC-UT-0001"]), ["TC-UT-0001"], FILES) == [
        "TC-UT-0001 already passes; a test must fail before the code exists"
    ]
    syntax = SandboxResult(
        step=UNIT,
        exit_code=1,
        stderr="test/unit/orders/order.spec.ts(3,1): error TS1005: ';' expected.",
    )
    assert red_problems(NEST, syntax, ["TC-UT-0001"], FILES)[0].startswith(
        "a test file does not parse: test/unit/orders/order.spec.ts(3,1): error TS1005"
    )
    python = SandboxResult(
        step=UNIT,
        exit_code=2,
        stdout=(
            '  File "tests/unit/o/test_order.py", line 3\n'
            "SyntaxError: invalid syntax in test_order.py"
        ),
    )
    assert (
        "does not parse"
        in red_problems(FASTAPI, python, ["TC-UT-0001"], ["backend/tests/unit/o/test_order.py"])[0]
    )
    timed_out = SandboxResult(step=UNIT, exit_code=137, timed_out=True)
    assert "timed out" in red_problems(NEST, timed_out, ["TC-UT-0001"], FILES)[0]
    nothing = run(UNIT, passed=["TC-UT-0009"])
    assert red_problems(NEST, nothing, ["TC-UT-0001"], FILES) == [
        "TC-UT-0001: no test with this id was run"
    ]


def test_failure_text_shows_failing_cases_and_the_output_tail() -> None:
    result = SandboxResult(
        step=UNIT,
        exit_code=1,
        cases=(
            CaseOutcome("TC-UT-0001 a", "c", TestResult.PASSED, tc_ids=("TC-UT-0001",)),
            CaseOutcome("TC-UT-0002 b", "c", TestResult.FAILED, message="x" * 9000),
        ),
        result_error="backend/reports/junit/backend-unit.xml is missing",
        timed_out=True,
        stdout="ok\n" + "y" * 20_000,
    )
    text = failure_text(result)
    assert text.startswith("Step test_unit failed (exit code 1).\nIt timed out.")
    assert "backend-unit.xml is missing" in text
    assert "FAILED c TC-UT-0002 b: ..." in text and "TC-UT-0001 a" not in text
    assert len(text) < 14_000


def test_progress_round_trips() -> None:
    stats = {"SL-01": SliceStats(1, 3, ["coder"])}
    data = progress_of(["SL-01"], stats).model_dump(mode="json")
    assert stats_from(data) == (["SL-01"], stats)
    assert stats_from(None) == ([], {})
    assert UPGRADE_AFTER == 2


def test_a_new_file_that_fails_to_load_is_a_red_even_if_an_older_test_has_the_id() -> None:
    """Spec 44 section 10.22: an older file passes TC-UT-0001; the new one does not compile."""
    broken = SandboxResult(
        step=UNIT,
        exit_code=1,
        cases=run(UNIT, passed=["TC-UT-0001"]).cases,
        stdout="order.spec.ts:1:23 - error TS2307: Cannot find module '../src/orders/domain/order'",
    )
    ids = {FILES[0]: {"TC-UT-0001"}}
    assert red_problems(NEST, broken, ["TC-UT-0001"], FILES, ids) == []
    # Without a load failure naming the new file, the pass still counts.
    passing = run(UNIT, passed=["TC-UT-0001"])
    assert red_problems(NEST, passing, ["TC-UT-0001"], FILES, ids) == [
        "TC-UT-0001 already passes; a test must fail before the code exists"
    ]


def test_ansi_codes_do_not_hide_a_load_failure() -> None:
    from masterba.team.impl_loop import plain

    coloured = (
        "order.spec.ts:3:1 - \x1b[91merror\x1b[0m\x1b[90m TS2554: \x1b[0mExpected 1 arguments, "
        "but got 2."
    )
    assert plain(coloured).count("error TS2554") == 1
    broken = SandboxResult(
        step=UNIT,
        exit_code=1,
        cases=run(UNIT, passed=["TC-UT-0001"]).cases,
        stdout=coloured,
    )
    ids = {FILES[0]: {"TC-UT-0001"}}
    assert red_problems(NEST, broken, ["TC-UT-0001"], FILES, ids) == []
    assert "error TS2554" in failure_text(broken) and "\x1b" not in failure_text(broken)


def test_a_repeated_message_does_not_hide_why_a_run_failed_with_every_test_passed() -> None:
    cause = "torn down. From test/it/clock.it-spec.ts."
    retry = "[Nest] 34 ERROR Unable to connect to the database. Retrying ({n})... reading 'Pool'"
    stdout = "\n".join(
        [cause, *(retry.format(n=n) + "\n" + "    at frame" * 60 for n in range(24))]
    )
    case = CaseOutcome(name="TC-IT-0001 works", classname="it", result=TestResult.PASSED)
    result = SandboxResult(SandboxStep.TEST_IT, 1, (case,), stdout=stdout)
    text = failure_text(result)
    assert cause in text and text.count("Retrying") == 1
    assert "Every test that ran passed" in text
    red = replace(result, cases=(replace(case, result=TestResult.FAILED),))
    assert failure_text(red).count("Retrying") > 1  # the output of a failed case stays as it is
