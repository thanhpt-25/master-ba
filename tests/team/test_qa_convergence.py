"""Spec 35: question budget, one record per question key, and delta review."""

from masterba.agents import QaIssue, QaReport, QaReview
from masterba.agents.delta import delta_view, item_lines
from masterba.agents.qa_reviewer import Check, Checklist, drop_forbidden_questions
from masterba.agents.test_writer import empty_result
from masterba.models import QuestionDraft
from masterba.models.enums import DocType, QuestionOrigin
from masterba.team import Team
from masterba.trace_store import ProjectStore

DOC = "DOC-BASIC_DESIGN-0001"


def blocking_review(count: int, *, start: int = 1) -> QaReview:
    drafts, keys = [], []
    for n in range(start, start + count):
        ref = f"{DOC}#item.{n}"
        drafts.append(
            QuestionDraft(
                origin=QuestionOrigin.QA_BLOCKER, refs=[ref], text=f"BD-02: limit of item {n}?"
            )
        )
        keys.append(("BD-02", ref))
    return QaReview(
        QaReport(issues=[]),
        8,
        2,
        1,
        question_drafts=tuple(drafts),
        blocking_questions=tuple(drafts),
        question_keys=tuple(keys),
        blocking_keys=tuple(keys),
    )


def open_team(store: ProjectStore, budget: int) -> Team:
    team = Team.open(store, DocType.BASIC_DESIGN, max_rounds=3, token_budget=None)
    team.question_budget = budget
    return team


def test_questions_over_the_budget_are_deferred_but_stay_in_the_ledger(
    store: ProjectStore,
) -> None:
    team = open_team(store, 5)
    outcome = team.limit_questions(blocking_review(8))
    assert len(outcome.blocking_questions) == 5
    assert len(team.deferred) == 3
    assert len(outcome.question_drafts) == 8
    origins = [q.origin for q in outcome.question_drafts]
    assert origins.count(QuestionOrigin.QA_BLOCKER) == 5
    assert origins.count(QuestionOrigin.AGENT) == 3
    assert any("deferred" in note for note in outcome.notes)


def test_the_same_question_in_a_later_round_is_one_record_and_costs_no_budget(
    store: ProjectStore,
) -> None:
    team = open_team(store, 5)
    team.limit_questions(blocking_review(5))
    again = team.limit_questions(blocking_review(5))
    assert len(again.blocking_questions) == 5  # asked before, still asked
    assert len(again.question_drafts) == 5  # one record per (check, ref)
    assert not team.deferred


def test_the_budget_counts_across_rounds_and_resumes(store: ProjectStore) -> None:
    team = open_team(store, 5)
    team.limit_questions(blocking_review(4))
    later = team.limit_questions(blocking_review(3, start=5))  # items 5, 6, 7 are new
    assert len(later.blocking_questions) == 1
    assert len(team.qa_asked) == 5
    assert len(team.deferred) == 2


def test_a_check_that_may_not_ask_turns_its_question_into_an_issue() -> None:
    checklist = Checklist(
        stage="TESTS",
        checks=[
            Check(id="TS-01", severity="blocking", text="steps", may_ask_customer=False),
            Check(id="TS-05", severity="blocking", text="exclusion"),
        ],
    )
    report = QaReport(
        issues=[
            QaIssue(checklist_id="TS-01", severity="blocking", message="m", customer_question=True),
            QaIssue(checklist_id="TS-05", severity="blocking", message="m", customer_question=True),
        ]
    )
    cleaned, notes = drop_forbidden_questions(report, checklist)
    assert [i.customer_question for i in cleaned.issues] == [False, True]
    assert len(notes) == 1 and "TS-01" in notes[0]


def test_vague_expected_results_are_found() -> None:
    assert empty_result("正常に動作すること")
    assert empty_result("Works correctly.")
    assert not empty_result("画面に「登録しました」と表示され、一覧に1件増える")
    assert not empty_result("The order total shows 1,080 yen and works correctly with tax")


def view(*bodies: str) -> str:
    return "\n".join(f"{DOC}#item.{n} [screen] Name{n}: {b}" for n, b in enumerate(bodies, 1))


def test_the_first_review_sees_everything() -> None:
    shown = delta_view(view("a", "b"), None)
    assert shown.text == view("a", "b") and shown.note == ""


def test_a_later_review_sees_only_changed_items_in_full() -> None:
    before = item_lines(view("a", "b", "c", "d"))
    shown = delta_view(view("a", "B", "c", "d"), before)
    assert "item.2 [screen] Name2: B" in shown.text
    assert "item.1 (unchanged)" in shown.text
    assert "Name1: a" not in shown.text.replace("(unchanged) [screen] Name1: a", "")
    assert shown.note == "delta review: 1 of 4 items shown in full"


def test_an_item_with_an_open_blocking_issue_stays_in_full() -> None:
    before = item_lines(view("a", "b", "c"))
    shown = delta_view(view("a", "b", "c"), before, {f"{DOC}#item.3"})
    assert "Name3: c" in shown.text and "item.1 (unchanged)" in shown.text


def test_a_review_is_full_when_most_items_changed() -> None:
    before = item_lines(view("a", "b", "c"))
    shown = delta_view(view("A", "B", "c"), before)
    assert shown.text == view("A", "B", "c")
    assert "3" in shown.note and "2 of 3" in shown.note


def test_the_team_keeps_the_reviewed_lines_for_the_next_review(store: ProjectStore) -> None:
    team = open_team(store, 8)
    team.qa_scope = "delta"
    first = team.review_view("design", view("a", "b", "c", "d"), "designer")
    second = team.review_view("design", view("a", "B", "c", "d"), "designer")
    assert first == view("a", "b", "c", "d")
    assert "(unchanged)" in second


def test_full_scope_always_shows_everything(store: ProjectStore) -> None:
    team = open_team(store, 8)
    team.qa_scope = "full"
    team.review_view("design", view("a", "b", "c", "d"), "designer")
    assert team.review_view("design", view("a", "B", "c", "d"), "designer") == view(
        "a", "B", "c", "d"
    )
