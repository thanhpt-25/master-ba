"""Spec 73: answers of models other than Claude, repaired, asked again and counted."""

import json
from types import SimpleNamespace
from typing import Any, cast

import pytest

from factories import draft_for
from masterba.agents import BrdDraft
from masterba.llm import AnthropicLLM, LLMOutputError
from masterba.llm.anthropic_client import inline_refs
from masterba.llm.structured import parse_json_text, repair_input, text_answer
from masterba.llm.usage import checked, estimate_tokens

DRAFT = draft_for("login_system.txt")
SCHEMA = inline_refs(BrdDraft.model_json_schema())


class Queue:
    """A client that answers in turn and keeps every request."""

    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.requests.append(kwargs)
        return self.responses.pop(0)


def answer(payload: Any, *, out: int = 5000, name: str = "submit_brd") -> Any:
    block = SimpleNamespace(type="tool_use", id="toolu_1", name=name, input=payload)
    return SimpleNamespace(
        content=[block], usage=SimpleNamespace(input_tokens=900, output_tokens=out)
    )


def text(words: str, *, out: int = 5000) -> Any:
    block = SimpleNamespace(type="text", text=words)
    return SimpleNamespace(
        content=[block], usage=SimpleNamespace(input_tokens=900, output_tokens=out)
    )


def llm_for(queue: Queue) -> AnthropicLLM:
    return AnthropicLLM("m", max_tokens=1000, client=cast(Any, SimpleNamespace(messages=queue)))


def ask(llm: AnthropicLLM) -> Any:
    return llm.generate(system="s", user="u", output=BrdDraft, tool_name="submit_brd")


def whole() -> dict[str, Any]:
    return DRAFT.model_dump(mode="json")


def test_a_list_written_as_json_text_is_read_as_the_list() -> None:
    payload = {**whole(), "requirements": json.dumps(whole()["requirements"])}
    queue = Queue(answer(payload))
    assert ask(llm_for(queue)).value == DRAFT
    assert len(queue.requests) == 1  # repaired, not asked again


def test_a_fenced_text_and_trailing_commas_are_tolerated() -> None:
    assert parse_json_text('Here it is:\n```json\n[{"a": 1},]\n```') == [{"a": 1}]
    assert parse_json_text("no json here") is None
    assert parse_json_text('{"a": [1, 2,],}') == {"a": [1, 2]}


def test_one_object_where_a_list_is_asked_becomes_a_list_of_one() -> None:
    first = whole()["requirements"][0]
    payload, notes = repair_input({**whole(), "requirements": first}, SCHEMA)
    assert payload["requirements"] == [first]
    assert notes == ["input.requirements: one object taken as a list of one"]


def test_null_for_a_list_with_a_default_is_left_out() -> None:
    payload, notes = repair_input({**whole(), "open_questions": None}, SCHEMA)
    assert "open_questions" not in payload
    assert BrdDraft.model_validate(payload).open_questions == []
    assert notes


def test_a_wrapped_input_is_unwrapped() -> None:
    payload, _ = repair_input({"BrdDraft": whole()}, SCHEMA)
    assert BrdDraft.model_validate(payload) == DRAFT
    payload, _ = repair_input({"input": json.dumps(whole())}, SCHEMA)
    assert BrdDraft.model_validate(payload) == DRAFT
    untouched: dict[str, Any] = {"requirements": []}
    assert repair_input(untouched, SCHEMA)[0] == untouched


def test_an_answer_written_as_text_is_read() -> None:
    queue = Queue(text(f"Sure.\n```json\n{json.dumps(whole())}\n```"))
    assert ask(llm_for(queue)).value == DRAFT
    assert text_answer([SimpleNamespace(type="text", text="no")]) is None


def test_repair_never_fills_in_what_is_missing() -> None:
    payload, _ = repair_input({"requirements": "[]"}, SCHEMA)
    assert payload == {"requirements": []}  # still fails: a BRD needs a requirement


def test_an_answer_that_still_does_not_fit_is_asked_for_once_more() -> None:
    broken = {**whole(), "requirements": "a list of requirements"}
    queue = Queue(answer(broken), answer(whole()))
    result = ask(llm_for(queue))
    assert result.value == DRAFT
    assert (result.input_tokens, result.output_tokens) == (1800, 10000)  # both charged
    again = queue.requests[1]["messages"]
    assert again[0] == queue.requests[0]["messages"][0]  # the first request as it was
    assert again[1]["role"] == "assistant"
    assert again[1]["content"][0]["type"] == "tool_use"
    feedback = again[2]["content"][0]
    assert feedback["type"] == "tool_result" and feedback["is_error"]
    assert feedback["tool_use_id"] == "toolu_1"
    assert "requirements" in feedback["content"]


def test_a_second_unusable_answer_is_an_output_error(monkeypatch: pytest.MonkeyPatch) -> None:
    broken = {**whole(), "requirements": "a list"}
    queue = Queue(answer(broken), answer(broken))
    with pytest.raises(LLMOutputError, match="does not fit BrdDraft") as error:
        ask(llm_for(queue))
    assert error.value.output_tokens == 10000
    assert not error.value.cut

    monkeypatch.setenv("MASTERBA_SCHEMA_RETRIES", "0")
    queue = Queue(answer(broken))
    with pytest.raises(LLMOutputError):
        ask(llm_for(queue))
    assert len(queue.requests) == 1


def test_no_call_at_all_is_asked_for_by_name() -> None:
    queue = Queue(text("I think the requirements are fine."), answer(whole()))
    assert ask(llm_for(queue)).value == DRAFT
    assert "You did not call submit_brd" in queue.requests[1]["messages"][2]["content"]


def test_repair_can_be_turned_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTERBA_OUTPUT_REPAIR", "off")
    monkeypatch.setenv("MASTERBA_SCHEMA_RETRIES", "0")
    payload = {**whole(), "requirements": json.dumps(whole()["requirements"])}
    with pytest.raises(LLMOutputError, match="valid list"):
        ask(llm_for(Queue(answer(payload))))


def test_a_cut_answer_is_marked_cut() -> None:
    def cut() -> Any:
        response = answer({}, out=0)
        response.stop_reason = "max_tokens"
        return response

    llm = AnthropicLLM(
        "m", max_tokens=64000, client=cast(Any, SimpleNamespace(messages=Queue(cut())))
    )
    with pytest.raises(LLMOutputError) as error:
        ask(llm)
    assert error.value.cut
    assert error.value.output_tokens == 64000  # reported 0: a cut answer used all its room
    assert error.value.estimated


def test_output_reported_as_zero_is_estimated(monkeypatch: pytest.MonkeyPatch) -> None:
    result = ask(llm_for(Queue(answer(whole(), out=0))))
    written = json.dumps(whole(), ensure_ascii=False)
    assert result.output_tokens == estimate_tokens(written) > 0
    assert result.estimated

    honest = ask(llm_for(Queue(answer(whole(), out=5000))))
    assert (honest.output_tokens, honest.estimated) == (5000, False)

    monkeypatch.setenv("MASTERBA_TOKEN_ESTIMATE", "off")
    result = ask(llm_for(Queue(answer(whole(), out=0))))
    assert (result.output_tokens, result.estimated) == (0, False)


def test_the_estimate_counts_other_scripts_closer() -> None:
    assert estimate_tokens("abcd" * 10) == 10
    assert estimate_tokens("経費申請") == 3
    assert checked(3, 100) == (100, True)
    assert checked(30, 100) == (30, False)
    assert checked(0, 0) == (0, False)
