import pytest

from masterba.impl.tiers import ModelPicker, Role, Tier, pin_variable, role_model, tier_model
from masterba.llm import DEFAULT_MODEL, LLM, FakeLLM

FULL = {
    "MASTERBA_MODEL": "std",
    "MASTERBA_STRONG_MODEL": "strong",
    "MASTERBA_LIGHT_MODEL": "light",
}


def test_tiers_read_their_variables() -> None:
    assert [tier_model(t, FULL) for t in Tier] == ["strong", "std", "light"]


@pytest.mark.parametrize(
    ("env", "strong", "light"),
    [
        ({}, DEFAULT_MODEL, DEFAULT_MODEL),
        ({"MASTERBA_MODEL": "std"}, "std", "std"),
        (
            {"MASTERBA_MODEL": "std", "MASTERBA_QA_MODEL": "qa", "MASTERBA_TEST_MODEL": "t"},
            "qa",
            "t",
        ),
        ({"MASTERBA_STRONG_MODEL": " ", "MASTERBA_QA_MODEL": "qa"}, "qa", DEFAULT_MODEL),
    ],
)
def test_tiers_fall_back_as_the_spec_says(env: dict[str, str], strong: str, light: str) -> None:
    assert tier_model(Tier.STRONG, env) == strong
    assert tier_model(Tier.LIGHT, env) == light


def test_roles_map_to_tiers_and_can_be_pinned() -> None:
    assert role_model(Role.ARCHITECT, FULL) == "strong"
    assert role_model(Role.TEST_WRITER, FULL) == "std"  # spec 44 section 10.4
    assert role_model(Role.E2E_WRITER, FULL) == "std"  # spec 44 section 10.8
    assert role_model(Role.CODER, FULL) == "std"
    assert pin_variable(Role.TEST_WRITER) == "MASTERBA_IMPL_TEST_WRITER_MODEL"
    pinned = {**FULL, "MASTERBA_IMPL_CODER_MODEL": "claude-code:sonnet"}
    assert role_model(Role.CODER, pinned) == "claude-code:sonnet"
    assert role_model(Role.CODER, pinned, upgraded=True) == "strong"


def test_picker_makes_one_client_per_model() -> None:
    made: list[str] = []

    def factory(name: str) -> LLM:
        made.append(name)
        return FakeLLM([])

    picker = ModelPicker(factory, FULL)
    first = picker.llm(Role.ARCHITECT)
    assert picker.llm(Role.REVIEWER) == first
    assert picker.llm(Role.CODER, upgraded=True)[1] is first[1]
    picker.llm(Role.CODER)
    assert made == ["strong", "std"]


def test_without_on_change_a_role_moves_after_two_failed_attempts() -> None:
    from masterba.impl.tiers import upgrade_due

    same = ["a", "a"]
    assert [upgrade_due(n, same[: n - 1], on_change=False) for n in (1, 2, 3, 4)] == [
        False,
        False,
        True,
        True,
    ]


def test_with_on_change_a_role_moves_only_when_its_failure_changed() -> None:
    from masterba.impl.tiers import upgrade_due

    assert not upgrade_due(2, ["a"], on_change=True)
    assert not upgrade_due(3, ["a", "a"], on_change=True)
    assert upgrade_due(3, ["a", "b"], on_change=True)
    assert upgrade_due(3, ["a"], on_change=True)  # too little known: as before
    assert not upgrade_due(4, ["a", "b", "b"], on_change=True)
    assert upgrade_due(4, ["a", "b", "b"], on_change=True, upgraded=True)  # it stays up
