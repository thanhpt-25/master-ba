"""Every finding of the system review gets an answer (spec 47 section 6.12)."""

import pytest

from implhelpers import (
    IT_IDS,
    OK,
    ST_IDS,
    blocker,
    demo_architecture,
    e2e_tests,
    green,
    run,
    system_green,
)
from masterba.impl.agents import CodeChanges, CoderQuestion, Dispute, FileChanges, FileWrite
from masterba.impl.sandbox import FakeSandbox
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.pipeline.impl import ImplResult
from masterba.team import impl_system
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_system import FIX, IT, SLICE_CODE, SLICE_TESTS, ST, fix, slices_green

FINDING = blocker(FIX, "DDD-03", "reaches the ORM")
SILENT = CodeChanges(note="Nothing to change.")


@pytest.fixture(autouse=True)
def _no_e2e_review(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(impl_system, "_review_e2e", lambda *_: "")


def reviewed(
    chain: ProjectStore, strong: list[object], *answers: object
) -> tuple[Models, ImplResult]:
    """One fix makes IT pass, the reviewer answers `strong`, the coder answers `answers`."""
    team = Models(
        strong=[demo_architecture(), OK, OK, OK, *strong],
        std=[*SLICE_CODE, fix(), *answers],
        light=[*SLICE_TESTS, e2e_tests(), FileChanges(note="KEEP: covered")],
    )
    sandbox: FakeSandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    for _ in range(1 + len(answers)):
        sandbox.add(*green(1, 2, 3), *system_green())
    return team, run_impl(chain, team.picker(), sandbox, stack=NEST)


def test_a_finding_nobody_answered_goes_back_before_the_next_review(chain: ProjectStore) -> None:
    fixed = fix("export class AccountsController { done = true }\n")
    team, result = reviewed(chain, [FINDING, OK, OK], SILENT, fixed)
    assert result.status is TeamRunStatus.DONE, result.escalations
    reminded = team.fakes["std"].calls[-1].user
    assert "are still open" in reminded and "reaches the ORM" in reminded
    assert len(team.fakes["strong"].calls) == 4 + 3  # no review was paid for in between


def test_a_disputed_finding_is_read_by_the_next_review(chain: ProjectStore) -> None:
    dispute = Dispute(checklist_id="DDD-03", path=FIX, reason="no ORM import, see line 1")
    team, result = reviewed(
        chain, [FINDING, OK, OK], SILENT.model_copy(update={"disputes": [dispute]})
    )
    assert result.status is TeamRunStatus.DONE, result.escalations
    calls = [c.user for c in team.fakes["strong"].calls]
    assert "Findings the coder disputes" not in calls[4]
    assert f"[DDD-03] {FIX}: no ORM import, see line 1" in calls[5]
    assert "Findings the coder disputes" not in calls[6]


def test_a_later_review_reads_only_what_changed(chain: ProjectStore) -> None:
    other = "backend/src/access/interface/other.controller.ts"
    ref = "DOC-DETAIL_DESIGN-0001#item.1"
    first = FileWrite(path=other, content=f"// @trace {ref}\nexport class Other {{}}\n")
    both = fix("export class AccountsController { done = true }\n")
    team, result = reviewed(
        chain,
        [OK, blocker(FIX, "SEC-07", "widens a guard"), OK, OK],
        both.model_copy(update={"files": [*both.files, first]}),
    )
    assert result.status is TeamRunStatus.DONE, result.escalations
    calls = [c.user for c in team.fakes["strong"].calls]
    assert "Access sweep" in calls[5]
    assert "done = true" in calls[6] and "were reviewed before" in calls[6]
    assert len(calls) == 7  # the changed file was read there: no second sweep


def test_a_question_on_a_unit_case_reaches_the_test_writer(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def answer(
        ctx: object,
        item: object,
        stats: object,
        state: object,
        questions: list[CoderQuestion],
        **_: object,
    ) -> str:
        asked.extend(q.question for q in questions)
        return "Corrected."

    monkeypatch.setattr(impl_system, "_slice_answer", answer)
    question = CoderQuestion(test_id="TC-UT-0001", question="The test gives its times in UTC.")
    done = fix("export class AccountsController { done = true }\n")
    team, result = reviewed(
        chain, [FINDING, OK, OK], done.model_copy(update={"questions": [question]})
    )
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert question.question in asked
