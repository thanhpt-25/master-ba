"""The fail-closed checks of the decision agent (spec 45 section 2)."""

import pytest

from masterba.impl.decision import GapDecision, refusal, settleable, touched_topics

KNOWN = {"DOC-DETAIL_DESIGN-0001#item.3", "REQ-0001"}


def gap(**update: object) -> GapDecision:
    base = GapDecision(
        gap=True,
        description="The reset link has no lifetime.",
        decision="The reset link expires after 5 minutes.",
        rationale="The SRS asks for a short-lived link.",
        items=["DOC-DETAIL_DESIGN-0001#item.3"],
    )
    return base.model_copy(update=update)


def test_a_complete_decision_on_known_items_stands() -> None:
    assert refusal(gap(), KNOWN) is None
    assert refusal(gap(topics=["access"], effect="stricter"), KNOWN) is None


@pytest.mark.parametrize(
    ("update", "reason"),
    [
        ({"gap": False}, "sees no design gap"),
        ({"decision": " "}, "no description or no decision"),
        ({"removes": True}, "remove a requirement"),
        ({"topics": ["access"], "effect": "looser"}, "loosen a guarded rule (access)"),
        ({"items": []}, "names no design item"),
        ({"items": ["DOC-DETAIL_DESIGN-0001#item.99"]}, "do not exist"),
    ],
)
def test_the_checks_refuse(update: dict[str, object], reason: str) -> None:
    problem = refusal(gap(**update), KNOWN)
    assert problem is not None and reason in problem


def test_the_text_decides_the_topics_whatever_the_agent_says() -> None:
    sly = gap(decision="Department heads also get the SYSTEM_ADMIN role.", effect="looser")
    assert "access" in touched_topics(sly)
    assert "loosen a guarded rule (access)" in (refusal(sly, KNOWN) or "")
    assert touched_topics(gap(decision="勤務時間外は打刻できない")) == {"working_hours"}


def test_only_stops_that_may_be_gaps_reach_the_agent() -> None:
    assert settleable(["SL-07: still not green after 4 attempts of the coder"])
    assert not settleable([])
    assert not settleable(["token budget exhausted (8000000/8000000)"])
    assert not settleable(["SL-02: ok", "the sandbox cannot be reached: Docker is not running"])
