"""Every model answers before a run is opened (spec 47 section 3)."""

import threading

import pytest
from pydantic import BaseModel

from implhelpers import ENV
from masterba.impl.preflight import ModelsUnreachableError, check_models, tier_models
from masterba.impl.tiers import ModelPicker
from masterba.llm import LLM, FakeLLM, LLMError, LLMOutputError, LLMResult
from masterba.llm.base import T


def test_the_distinct_models_of_all_roles_are_asked_once() -> None:
    fakes: dict[str, FakeLLM] = {}

    def factory(name: str) -> LLM:
        assert name not in fakes, "a model is asked once"
        return fakes.setdefault(name, FakeLLM([]))

    picker = ModelPicker(factory, ENV)
    assert tier_models(picker) == ["strong", "light", "std", "reader", "scout"]
    check_models(picker)
    assert set(fakes) == {"strong", "std", "light", "reader", "scout"}


def test_a_model_that_does_not_answer_is_named_with_its_reason() -> None:
    dead = FakeLLM([], probe_error=LLMError("model request failed: 429 no credits"))
    picker = ModelPicker(lambda name: dead if name == "strong" else FakeLLM([]), ENV)
    with pytest.raises(ModelsUnreachableError, match="strong: model request failed") as caught:
        check_models(picker)
    assert list(caught.value.models) == ["strong"]


def test_a_model_that_cannot_call_a_tool_is_not_usable() -> None:
    mute = FakeLLM([], probe_error=LLMOutputError("no tool call"))
    with pytest.raises(ModelsUnreachableError, match="could not be read"):
        check_models(ModelPicker(lambda _: mute, ENV))


def test_a_client_that_cannot_be_made_is_reported() -> None:
    def factory(name: str) -> LLM:
        raise RuntimeError("no such backend")

    with pytest.raises(ModelsUnreachableError, match="RuntimeError: no such backend"):
        check_models(ModelPicker(factory, ENV))


def test_a_model_that_hangs_is_given_up_at_the_deadline() -> None:
    release = threading.Event()

    class Hangs:
        def generate(
            self, *, system: str, user: str, output: type[T], tool_name: str
        ) -> LLMResult[T]:
            release.wait(10)
            value: BaseModel = output.model_validate({"ready": True})
            return LLMResult(value, 0, 0)  # type: ignore[arg-type]

    try:
        with pytest.raises(ModelsUnreachableError, match="no answer within 0.05 seconds"):
            check_models(ModelPicker(lambda _: Hangs(), ENV), seconds=0.05)
    finally:
        release.set()
