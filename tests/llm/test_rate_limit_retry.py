"""Spec 40: wait and retry when the model endpoint is rate limited."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast

import anthropic
import pytest

from factories import draft_for
from masterba.agents import BrdDraft
from masterba.llm import AnthropicLLM, LLMConfigError, LLMError

DRAFT = draft_for("login_system.txt")
NOW = datetime(2026, 12, 5, 14, 42, 9, tzinfo=UTC)


def status_error(
    kind: type[anthropic.APIStatusError] = anthropic.RateLimitError,
    status: int = 429,
    body: object | None = None,
    headers: dict[str, str] | None = None,
) -> anthropic.APIStatusError:
    response = SimpleNamespace(request=None, status_code=status, headers=headers or {})
    return kind("cooling down", response=cast(Any, response), body=body)


def ok_response() -> Any:
    block = SimpleNamespace(type="tool_use", name="submit_brd", input=DRAFT.model_dump(mode="json"))
    return SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=11, output_tokens=7))


class Sequence:
    def __init__(self, *outcomes: Any) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    def create(self, **kwargs: Any) -> Any:
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make(*outcomes: Any) -> tuple[AnthropicLLM, Sequence, list[float]]:
    messages = Sequence(*outcomes)
    waits: list[float] = []
    llm = AnthropicLLM(
        client=SimpleNamespace(messages=messages), sleep=waits.append, now=lambda: NOW
    )
    return llm, messages, waits


def call(llm: AnthropicLLM) -> Any:
    return llm.generate(system="s", user="u", output=BrdDraft, tool_name="submit_brd")


def test_reset_seconds_in_the_body_sets_the_wait_and_the_next_attempt_wins() -> None:
    body = {"error": {"code": "model_cooldown", "reset_seconds": 60}}
    llm, messages, waits = make(status_error(body=body), ok_response())
    assert call(llm).value == DRAFT
    assert waits == [61.0]
    assert messages.calls == 2


def test_retry_after_time_in_the_body_sets_the_wait() -> None:
    body = {"error": {"retry_after": "2026-12-05T14:43:09.000Z"}}
    llm, _, waits = make(status_error(body=body), ok_response())
    call(llm)
    assert waits == [61.0]


def test_retry_after_headers_set_the_wait() -> None:
    llm, _, waits = make(
        status_error(headers={"retry-after": "20"}),
        status_error(headers={"retry-after-ms": "2500"}),
        ok_response(),
    )
    call(llm)
    assert waits == [21.0, 3.5]


def test_without_a_hint_the_waits_back_off_then_the_error_names_the_retries() -> None:
    errors = [status_error(kind=anthropic.OverloadedError, status=529) for _ in range(4)]
    llm, messages, waits = make(*errors)
    with pytest.raises(LLMError, match=r"OverloadedError.*\(after 3 retries\)$"):
        call(llm)
    assert waits == [15.0, 30.0, 60.0]
    assert messages.calls == 4


def test_zero_retries_raises_at_the_first_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTERBA_RATE_LIMIT_RETRIES", "0")
    llm, messages, waits = make(status_error(kind=anthropic.ServiceUnavailableError, status=503))
    with pytest.raises(LLMError, match="ServiceUnavailableError: cooling down$"):
        call(llm)
    assert (waits, messages.calls) == ([], 1)


def test_a_bad_retry_setting_is_a_configuration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTERBA_RATE_LIMIT_RETRIES", "-1")
    with pytest.raises(LLMConfigError, match="MASTERBA_RATE_LIMIT_RETRIES"):
        make()


def test_a_long_hint_raises_at_once_without_waiting() -> None:
    llm, messages, waits = make(status_error(body={"reset_seconds": 3600}))
    with pytest.raises(LLMError, match="too long to retry"):
        call(llm)
    assert (waits, messages.calls) == ([], 1)


def test_a_bad_request_is_not_retried() -> None:
    llm, messages, waits = make(status_error(kind=anthropic.BadRequestError, status=400))
    with pytest.raises(LLMError, match="BadRequestError"):
        call(llm)
    assert (waits, messages.calls) == ([], 1)


def test_unreadable_hints_fall_back_to_the_backoff() -> None:
    body = {"retry_after": "soon", "error": {"reset_seconds": "x"}}
    llm, _, waits = make(
        status_error(body=body, headers={"retry-after": "Fri, 05 Dec"}), ok_response()
    )
    call(llm)
    assert waits == [15.0]


def test_a_naive_retry_after_time_is_read_as_utc_and_never_waits_below_a_second() -> None:
    llm, _, waits = make(status_error(body={"retry_after": "2026-12-05T14:00:00"}), ok_response())
    call(llm)
    assert waits == [1.0]


@pytest.mark.parametrize(
    "failure",
    [
        status_error(kind=anthropic.InternalServerError, status=502),
        anthropic.APIConnectionError(request=cast(Any, None)),
    ],
)
def test_an_outage_is_waited_for(failure: Exception) -> None:
    """Spec 51 section 3."""
    llm, messages, waits = make(failure, failure, ok_response())
    assert call(llm).value == DRAFT
    assert (waits, messages.calls) == ([15.0, 30.0], 3)


def test_a_timeout_is_not_repeated() -> None:
    llm, messages, waits = make(anthropic.APITimeoutError(request=cast(Any, None)))
    with pytest.raises(LLMError, match="APITimeoutError"):
        call(llm)
    assert (waits, messages.calls) == ([], 1)
