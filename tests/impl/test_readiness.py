"""The gate of the design readiness review and the answers on its gaps (spec 47 section 4)."""

import pytest

from masterba.impl.decision import GapDecision, merged, settleable
from masterba.impl.readiness import (
    ManualCase,
    ManualKind,
    Readiness,
    ReadinessGap,
    ReadinessReview,
    checked,
    gap_escalations,
    with_manual,
)
from masterba.impl.stops import reason_of, stop_class
from masterba.models import TestCaseItem
from masterba.models.enums import Level

ITEM = "DOC-DETAIL_DESIGN-0001#item.1"


def case(test_id: str, expected: str, level: Level = Level.ST) -> TestCaseItem:
    return TestCaseItem(
        item_id="DOC-TEST_ST-0001#item.1",
        test_id=test_id,
        level=level,
        verifies=[ITEM],
        precondition="なし",
        input="なし",
        steps=["実行する"],
        expected=expected,
    )


def gap(text: str = "Nobody can create the first manager.", *items: str) -> ReadinessGap:
    return ReadinessGap(check="first_account", text=text, items=list(items) or [ITEM])


def test_a_gap_stands_only_on_design_items_that_exist() -> None:
    review = ReadinessReview(gaps=[gap("a", ITEM, "DOC-X#item.9"), gap("b", "DOC-X#item.9")])
    result, problems = checked(review, {ITEM}, [])
    assert [(g.text, g.items) for g in result.gaps] == [("a", [ITEM])]
    assert len(problems) == 2 and all("DOC-X#item.9" in p for p in problems)
    _, problems = checked(
        ReadinessReview(gaps=[ReadinessGap(check="start_data", text="no data")]), {ITEM}, []
    )
    assert problems == ["a gap names no design item: no data"]


@pytest.mark.parametrize(
    ("kind", "expected", "level", "stands"),
    [
        ("long_period", "月間の稼働率が99.9%以上であること", Level.ST, True),
        ("backup_restore", "バックアップから復旧できること", Level.ST, True),
        ("load", "50名の同時アクセスで3秒以内に応答すること", Level.ST, True),
        ("load", "ログインできること", Level.ST, False),
        ("backup_restore", "50名の同時アクセスに耐えること", Level.ST, False),
        ("load", "負荷に耐えること", Level.UT, False),
    ],
)
def test_a_case_is_manual_only_when_its_text_speaks_of_the_kind(
    kind: ManualKind, expected: str, level: Level, stands: bool
) -> None:
    tc = f"TC-{level.value}-0001"
    review = ReadinessReview(gaps=[], manual=[ManualCase(test_id=tc, kind=kind, reason="手動")])
    result, problems = checked(review, {ITEM}, [case(tc, expected, level)])
    assert (list(result.reasons()) == [tc]) is stands and bool(problems) is not stands


def test_an_unknown_case_is_not_manual() -> None:
    review = ReadinessReview(
        gaps=[], manual=[ManualCase(test_id="TC-ST-0099", kind="load", reason="x")]
    )
    result, problems = checked(review, {ITEM}, [])
    assert result.manual == [] and problems == ["TC-ST-0099 is not a test case"]


def test_a_gap_is_a_design_stop_whatever_words_it_uses() -> None:
    texts = ["The docker timeout and the api key have no name.", "The token budget screen."]
    lines = gap_escalations(Readiness(gaps=[gap(t) for t in texts]))
    assert settleable(lines)
    assert {stop_class(line) for line in lines} == {"design"}
    assert {reason_of(line) for line in lines} == {"safety_limit"}
    assert gap_escalations(Readiness(gaps=[gap()], settled=True)) == []


def test_several_decisions_become_one() -> None:
    def decision(text: str, item: str) -> GapDecision:
        return GapDecision(
            gap=True, description=text, decision=text, rationale=text, items=[ITEM, item]
        )

    one = decision("Seed the admin.", "A")
    assert merged([one]) is one
    both = merged([one, decision("Name the variable.", "B")])
    assert both.decision == "1. Seed the admin.\n2. Name the variable."
    assert both.items == [ITEM, "A", "B"]


def test_manual_cases_are_marked_in_the_results() -> None:
    results = {"TC-ST-0001": {"result": "passed"}, "TC-ST-0002": {"result": "failed"}}
    out = with_manual(results, {"TC-ST-0002": "30日間の稼働が必要"})
    assert out["TC-ST-0001"] == {"result": "passed"}
    assert out["TC-ST-0002"] == {"result": "manual", "reason": "30日間の稼働が必要"}
    assert results["TC-ST-0002"] == {"result": "failed"}


def test_a_contradiction_names_a_decision_in_force() -> None:
    against = ReadinessGap(check="contradiction", text="t", items=[ITEM], decision="DR-0001")
    other = against.model_copy(update={"decision": "DR-0009"})
    result, problems = checked(ReadinessReview(gaps=[against, other]), {ITEM}, [], {"DR-0001"})
    assert result.gaps == [against] and against.line().endswith(f"DR-0001: t ({ITEM})")
    assert problems == ["a contradiction names no decision in force: t"]
    # no other check speaks of a decision
    stray = gap("a").model_copy(update={"decision": "DR-0001"})
    assert checked(ReadinessReview(gaps=[stray]), {ITEM}, [], {"DR-0001"})[0].gaps == [gap("a")]
