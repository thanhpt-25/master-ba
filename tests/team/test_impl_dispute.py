from masterba.impl.sandbox import CaseOutcome, SandboxResult, SandboxStep
from masterba.models.enums import TestResult
from masterba.team.impl_loop import _dispute, _repeated_failures, _SliceState


def _failed(message: str, tc: str = "TC-UT-0105") -> SandboxResult:
    case = CaseOutcome(
        name="n", classname="c", result=TestResult.FAILED, message=message, tc_ids=(tc,)
    )
    return SandboxResult(step=SandboxStep.TEST_UNIT, exit_code=1, cases=(case,))


def test_the_same_failure_twice_is_asked_once() -> None:
    state = _SliceState(before={})
    assert _repeated_failures(state, _failed("expected primary")) == []
    assert _repeated_failures(state, _failed("expected primary")) == ["TC-UT-0105"]
    assert _repeated_failures(state, _failed("expected primary")) == []  # asked already


def test_a_different_message_is_not_a_repeat() -> None:
    state = _SliceState(before={})
    _repeated_failures(state, _failed("one"))
    assert _repeated_failures(state, _failed("two")) == []


def test_the_question_names_the_case_and_the_message() -> None:
    text = _dispute(["TC-UT-0105"], _failed("expected primary"))
    assert "TC-UT-0105: expected primary" in text and "metadata of the ORM" in text


def test_the_repeat_check_can_be_switched_off() -> None:
    from masterba.team import impl_loop

    assert impl_loop.DISPUTE_REPEATED is True
