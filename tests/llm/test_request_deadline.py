"""Spec 44 section 10.49: a model call that never answers is cut and tried once more."""

import threading
from types import SimpleNamespace
from typing import Any

import pytest

from factories import draft_for
from masterba.agents import BrdDraft
from masterba.llm import AnthropicLLM, LLMError

DRAFT = draft_for("login_system.txt")
FOREVER = threading.Event()


def ok_response() -> Any:
    block = SimpleNamespace(type="tool_use", name="submit_brd", input=DRAFT.model_dump(mode="json"))
    return SimpleNamespace(content=[block], usage=SimpleNamespace(input_tokens=1, output_tokens=1))


class Hangs:
    def __init__(self, hangs: int) -> None:
        self.hangs = hangs
        self.calls = 0

    def create(self, **kwargs: Any) -> Any:
        self.calls += 1
        if self.calls <= self.hangs:
            FOREVER.wait(30)
            raise AssertionError("an abandoned call must not be waited for")
        return ok_response()


def llm(messages: Hangs) -> AnthropicLLM:
    return AnthropicLLM(client=SimpleNamespace(messages=messages), sleep=lambda s: None)


def run(model: AnthropicLLM) -> Any:
    return model.generate(system="s", user="u", output=BrdDraft, tool_name="submit_brd")


def test_one_hang_is_tried_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTERBA_REQUEST_DEADLINE", "0.2")
    messages = Hangs(1)
    assert run(llm(messages)).value == DRAFT
    assert messages.calls == 2


def test_two_hangs_raise_a_model_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTERBA_REQUEST_DEADLINE", "0.2")
    messages = Hangs(5)
    with pytest.raises(LLMError, match="no answer within"):
        run(llm(messages))
    assert messages.calls == 2


def test_a_normal_call_is_unchanged() -> None:
    messages = Hangs(0)
    assert run(llm(messages)).value == DRAFT
    assert messages.calls == 1
