"""Spec 37: a run stops early when it is not getting closer."""

import pytest

from masterba.agents import QaIssue, QaReport
from masterba.models.enums import DocType
from masterba.team import Team
from masterba.team.workspace import Stall
from masterba.trace_store import ProjectStore
from team.test_loop import Draft, Script, run

REF = "DOC-BRD-0001#item.1"


def _blocking(*refs: str) -> QaReport:
    return QaReport(
        issues=[
            QaIssue(checklist_id="BRD-01", ref=r, severity="blocking", message="Fix.") for r in refs
        ]
    )


@pytest.mark.parametrize(
    ("counts", "stalls"),
    [([2, 2, 2], True), ([1, 2, 3], True), ([3, 2, 2], False), ([2, 1, 1], False)],
)
def test_the_gate_stalls_after_three_drafts_without_fewer_errors(
    counts: list[int], stalls: bool
) -> None:
    stall = Stall()
    reasons = [stall.gate("designer", n) for n in counts]
    assert reasons[:2] == [None, None]
    assert (reasons[2] is not None) is stalls


def test_a_passing_draft_resets_the_gate_count() -> None:
    stall = Stall()
    assert [stall.gate("tester", n) for n in (2, 2, 0, 2, 2)] == [None] * 5


@pytest.mark.parametrize(
    ("counts", "stalls"), [([2, 2, 2], True), ([3, 2, 2], False), ([0, 0, 0], False)]
)
def test_qa_stalls_when_blockers_of_one_artifact_do_not_go_down(
    counts: list[int], stalls: bool
) -> None:
    stall = Stall()
    reasons = [stall.reviewed("design", n) for n in counts]
    assert (reasons[-1] is not None) is stalls


def test_qa_counts_are_kept_per_artifact() -> None:
    stall = Stall()
    assert stall.reviewed("design", 2) is None
    assert stall.reviewed("tests", 2) is None
    assert stall.reviewed("design", 2) is None
    assert stall.reviewed("tests", 3) is None


def test_the_next_call_is_priced_as_the_last_one_of_its_role() -> None:
    stall = Stall()
    assert stall.would_exceed("designer", 90, 100) is None  # no estimate yet
    stall.spent("designer", 20)
    assert stall.would_exceed("designer", 80, 100) is None
    assert stall.would_exceed("designer", 81, 100) == (
        "token budget would be exceeded (81 + ~20 > 100)"
    )
    assert stall.would_exceed("designer", 81, None) is None


def test_swapping_blockers_ends_the_writer_loop(store: ProjectStore) -> None:
    team = Team.open(store, DocType.BRD, max_rounds=9, token_budget=None)
    a, b, c = (f"DOC-BRD-0001#item.{n}" for n in (1, 2, 3))
    script = Script([_blocking(a, b, c), _blocking(a, b), _blocking(b, c), _blocking(a, c)])
    assert run(team, script) is None
    assert script.reviews == 4
    assert (
        team.escalations[0] == "no progress: QA blockers of the draft did not go down in 2 reviews"
    )


def test_a_call_that_would_pass_the_budget_is_not_made(store: ProjectStore) -> None:
    # Writer 30 + QA 10 per round; after two rounds 80 are used and a third writer call
    # (~30) would pass 100, so it is not made.
    team = Team.open(store, DocType.BRD, max_rounds=9, token_budget=100)
    script = Script([_blocking(REF, "DOC-BRD-0001#item.2"), _blocking(REF)], qa_tokens=(8, 2))
    assert run(team, script) is None
    assert len(script.writes) == 2
    assert team.tokens_used == 80
    assert team.escalations[0] == "token budget would be exceeded (80 + ~30 > 100)"


def test_an_improving_run_is_not_stopped(store: ProjectStore) -> None:
    team = Team.open(store, DocType.BRD, max_rounds=9, token_budget=None)
    # Gate errors 3, 3, 2 go down within three drafts; draft 4 passes, QA accepts draft 5.
    gates = [["a", "b", "c"], ["a", "b", "c"], ["a", "b"]]
    script = Script([_blocking(REF), QaReport(issues=[])], gates=gates)
    assert run(team, script) == Draft(text="draft 5")
