import pytest

from factories import qa_pass
from masterba.accounts.prices import PriceTable
from masterba.agents import QaReport
from masterba.bench.tally import Tally, TallyLLM, cost, since, tokens_total
from masterba.llm import FakeLLM, LLMOutputError, LLMResult
from masterba.llm.base import T


class Cached:
    def generate(self, *, system: str, user: str, output: type[T], tool_name: str) -> LLMResult[T]:
        return LLMResult(output.model_validate(qa_pass().model_dump()), 1000, 200, 800)


def test_tokens_are_counted_per_model_and_kind() -> None:
    tally = Tally()
    TallyLLM(Cached(), "a", tally).generate(system="s", user="u", output=QaReport, tool_name="t")
    TallyLLM(FakeLLM([qa_pass()]), "b", tally).generate(
        system="s", user="u", output=QaReport, tool_name="t"
    )
    assert tally.snapshot() == {
        "a": {
            "calls": 1,
            "input_new": 200,
            "input_cached": 800,
            "output": 200,
            "unusable": 0,
            "estimated": 0,
        },
        "b": {
            "calls": 1,
            "input_new": 100,
            "input_cached": 0,
            "output": 50,
            "unusable": 0,
            "estimated": 0,
        },
    }
    assert tokens_total(tally.snapshot()) == 1350


def test_an_unusable_answer_is_charged() -> None:
    tally = Tally()
    llm = TallyLLM(FakeLLM([LLMOutputError("bad", 300, 40)]), "a", tally)
    with pytest.raises(LLMOutputError):
        llm.generate(system="s", user="u", output=QaReport, tool_name="t")
    assert tally.snapshot()["a"] == {
        "calls": 1,
        "input_new": 300,
        "input_cached": 0,
        "output": 40,
        "unusable": 1,
        "estimated": 0,
    }


def test_since_keeps_what_was_counted_between_two_snapshots() -> None:
    tally = Tally()
    tally.add("a", 10, 1, 0, unusable=False)
    before = tally.snapshot()
    tally.add("b", 20, 2, 5, unusable=False)
    assert since(tally.snapshot(), before) == {
        "b": {
            "calls": 1,
            "input_new": 15,
            "input_cached": 5,
            "output": 2,
            "unusable": 0,
            "estimated": 0,
        }
    }


def test_the_cost_per_model_with_a_price_table() -> None:
    prices = PriceTable.from_json(
        {"currency": "USD", "models": {"a": {"input": 3, "output": 15, "cache_read": 0.3}}}
    )
    rows = {
        "a": {
            "calls": 1,
            "input_new": 1_000_000,
            "input_cached": 1_000_000,
            "output": 100_000,
            "unusable": 0,
            "estimated": 0,
        },
        "b": {
            "calls": 1,
            "input_new": 5,
            "input_cached": 0,
            "output": 5,
            "unusable": 0,
            "estimated": 0,
        },
    }
    assert cost(rows, prices) == {"a": 4.8}  # b has no price
    assert cost(rows, None) is None
    assert cost(rows, PriceTable.from_json({})) is None


def test_calls_with_estimated_tokens_are_counted() -> None:
    """Spec 73 section 5: a count the endpoint did not report is marked in the record."""
    tally = Tally()
    tally.add("a", 100, 40, 0, unusable=False, estimated=True)
    tally.add("a", 100, 40, 0, unusable=True, estimated=True)
    tally.add("a", 100, 40, 0, unusable=False)
    assert tally.snapshot()["a"]["estimated"] == 2
    assert since(tally.snapshot(), {"a": {"calls": 1}})["a"]["estimated"] == 2
