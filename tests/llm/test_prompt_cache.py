"""Spec 47 section 6.4: the stable part of a prompt is marked for the cache."""

from types import SimpleNamespace
from typing import Any, cast

import pytest

from masterba.impl.agents import FileChanges
from masterba.llm import AnthropicLLM, LLMResult
from masterba.llm.base import STABLE_END, mark_stable

MARK = {"type": "ephemeral"}


class Messages:
    def __init__(self, **usage: int) -> None:
        self.usage = usage
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        block = SimpleNamespace(type="tool_use", name="submit", input={"files": []})
        usage = SimpleNamespace(**{"input_tokens": 10, "output_tokens": 5, **self.usage})
        return SimpleNamespace(content=[block], usage=usage)


def ask(messages: Messages, user: str) -> LLMResult[FileChanges]:
    client = cast(Any, SimpleNamespace(messages=messages))
    llm = AnthropicLLM("m", max_tokens=100, client=client)
    return llm.generate(system="rules", user=user, output=FileChanges, tool_name="submit")


def test_both_ends_of_the_stable_part_are_marked() -> None:
    messages = Messages(cache_read_input_tokens=70, cache_creation_input_tokens=20)
    result = ask(messages, f"the slice\n{STABLE_END}\nthe files")
    assert messages.kwargs["system"] == [{"type": "text", "text": "rules", "cache_control": MARK}]
    first, second = messages.kwargs["messages"][0]["content"]
    assert first == {"type": "text", "text": "the slice\n", "cache_control": MARK}
    assert second == {"type": "text", "text": "the files"}
    # the budget counts what came from the cache too
    assert (result.input_tokens, result.cached_tokens) == (100, 70)


def test_a_prompt_that_starts_with_the_line_marks_the_system_prompt_only() -> None:
    messages = Messages()
    ask(messages, f"{STABLE_END}\nthe files")
    assert "cache_control" in messages.kwargs["system"][0]
    assert messages.kwargs["messages"][0]["content"] == [{"type": "text", "text": "the files"}]


def test_no_mark_without_the_line_or_when_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    messages = Messages()
    assert ask(messages, "plain").cached_tokens == 0
    assert messages.kwargs["system"] == "rules"
    monkeypatch.setenv("MASTERBA_PROMPT_CACHE", "off")
    ask(messages, f"a\n{STABLE_END}\nb")
    assert messages.kwargs["system"] == "rules"
    assert messages.kwargs["messages"][0]["content"] == f"a\n{STABLE_END}\nb"


def test_a_prompt_that_ends_with_the_line_sends_its_stable_part_only() -> None:
    # spec 71: the first draft of a writer has nothing after the line; the part it caches is
    # the same text as the head of the revisions that follow it
    first, later = Messages(), Messages()
    ask(first, mark_stable("the intake"))
    ask(later, mark_stable("the intake", "the previous draft"))
    assert first.kwargs["messages"][0]["content"] == [
        {"type": "text", "text": "the intake\n\n", "cache_control": MARK}
    ]
    assert later.kwargs["messages"][0]["content"][0] == first.kwargs["messages"][0]["content"][0]
    assert later.kwargs["messages"][0]["content"][1] == {
        "type": "text",
        "text": "the previous draft",
    }


def test_a_prompt_that_is_only_the_line_still_sends_some_text() -> None:
    messages = Messages()
    ask(messages, STABLE_END)
    assert messages.kwargs["messages"][0]["content"] == [{"type": "text", "text": "(nothing more)"}]
