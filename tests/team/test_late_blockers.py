"""Spec 39: late blockers on changed items or from coverage/contradiction checks stay blocking."""

import pytest

from masterba.agents import QaIssue, checklist_path, load_checklist
from masterba.models.enums import DocType
from masterba.pipeline.stage import keeps_blocking
from masterba.team import Team
from masterba.trace_store import ProjectStore

REF = "DOC-BASIC_DESIGN-0001#item.{}"


def issue(check: str, n: int) -> QaIssue:
    return QaIssue(checklist_id=check, severity="blocking", ref=REF.format(n), message="Fix.")


@pytest.fixture
def team(store: ProjectStore) -> Team:
    team = Team.open(store, DocType.BASIC_DESIGN, max_rounds=3, token_budget=None)
    team.keeps_blocking = {"BD-05"}
    team.settle("design", [issue("BD-02", 1)])  # the first review
    return team


def severities(team: Team, issues: list[QaIssue], changed: set[str]) -> list[str]:
    settled, _ = team.settle("design", issues, changed)
    return [i.severity for i in settled]


def test_a_late_blocker_on_a_changed_item_stays_blocking(team: Team) -> None:
    assert severities(team, [issue("BD-02", 2), issue("BD-02", 3)], {REF.format(2)}) == [
        "blocking",
        "advisory",
    ]


def test_a_late_blocker_of_a_keeps_blocking_check_stays_blocking(team: Team) -> None:
    assert severities(team, [issue("BD-05", 3)], set()) == ["blocking"]


def test_at_most_five_late_blockers_are_kept(team: Team) -> None:
    issues = [issue("BD-05", n) for n in range(2, 9)]
    settled, notes = team.settle("design", issues, set())
    assert [i.severity for i in settled] == ["blocking"] * 5 + ["advisory"] * 2
    assert notes[-1] == f"[BD-05] {REF.format(8)}: downgraded (new after the first review)"


def test_the_shipped_checklists_mark_coverage_and_contradiction_checks() -> None:
    design = load_checklist(checklist_path(DocType.BASIC_DESIGN))
    tests = load_checklist(checklist_path("tests"))
    assert keeps_blocking(design, tests) == {"BD-01", "BD-05", "BD-KB", "TS-03", "TS-KB"}


def test_review_view_records_the_changed_refs(team: Team) -> None:
    first = f"{REF.format(1)} a\n{REF.format(2)} b"
    team.review_view("design", first)
    assert team.changed_refs["design"] == {REF.format(1), REF.format(2)}
    team.review_view("design", f"{REF.format(1)} a\n{REF.format(2)} B\n{REF.format(3)} c")
    assert team.changed_refs["design"] == {REF.format(2), REF.format(3)}
