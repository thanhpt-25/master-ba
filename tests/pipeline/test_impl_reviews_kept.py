"""A review of the system step is paid for once (spec 47 section 6.13)."""

from typing import Any

import pytest

from implhelpers import OK, blocker, green, run, system_green
from masterba.impl.agents import Dispute, FileChanges
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.pipeline.impl import ImplResult
from masterba.team import impl_system
from masterba.team.impl_loop import _Stop
from masterba.team.impl_system import _Reviews, system_stats_from
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import Models
from pipeline.test_impl_review_answers import FINDING, SILENT, reviewed
from pipeline.test_impl_system import FIX, fix

FIXED = fix("export class AccountsController { done = true }\n")
KEEP = FileChanges(note="KEEP: covered")


@pytest.fixture(autouse=True)
def _no_e2e_review(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(impl_system, "_review_e2e", lambda *_: "")


def stopped(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch, *strong: object
) -> tuple[Models, ImplResult]:
    """A run that meets the token limit when the coder is asked about a finding."""
    real = impl_system._fix

    def limit(*args: Any) -> tuple[list[str], list[str]]:
        if args[4] and args[4][0].startswith("The reviewer found"):
            raise _Stop("token budget would be exceeded")
        return real(*args)

    with monkeypatch.context() as patch:
        patch.setattr(impl_system, "_fix", limit)
        team, result = reviewed(chain, list(strong))
    assert result.status is TeamRunStatus.ESCALATED
    return team, result


def resume(
    chain: ProjectStore, run_id: str, strong: list[object], *answers: object
) -> tuple[Models, ImplResult]:
    team, sandbox = Models(strong=strong, std=list(answers), light=[KEEP]), FakeSandbox()
    sandbox.add(run(SandboxStep.TYPECHECK), *system_green())
    for _ in answers:
        sandbox.add(*green(1, 2, 3), *system_green())
    return team, run_impl(chain, team.picker(), sandbox, resume=Resume(run_id))


def test_a_resume_starts_with_the_open_findings(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first = stopped(chain, monkeypatch, FINDING)
    team, result = resume(chain, first.run_id, [OK, OK], FIXED)
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = team.fakes["std"].calls[0].user
    assert "are still open" in asked and "reaches the ORM" in asked
    review = team.fakes["strong"].calls[0].user
    assert "done = true" in review and "were reviewed before" in review


def test_a_resume_does_not_read_again_what_was_clean(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The review of the step was clean, the sweep was not: one review of the fix is left."""
    _, first = stopped(chain, monkeypatch, OK, blocker(FIX, "SEC-07", "widens a guard"))
    team, result = resume(chain, first.run_id, [OK], FIXED)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert len(team.fakes["strong"].calls) == 1


def test_a_changed_design_is_read_in_full(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, first = stopped(chain, monkeypatch, FINDING)
    monkeypatch.setattr(impl_system, "_design", lambda _: ["another design"])
    team, result = resume(chain, first.run_id, [OK, OK])
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "were reviewed before" not in team.fakes["strong"].calls[0].user


def test_open_findings_are_answered_before_tests_are_written(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    real = impl_system._fix

    def fixing(*args: Any) -> tuple[list[str], list[str]]:
        order.append("reminder" if "are still open" in "".join(args[4]) else "fix")
        return real(*args)

    monkeypatch.setattr(impl_system, "_fix", fixing)
    monkeypatch.setattr(impl_system, "_access_tests", lambda *_: order.append("tests"))
    _, result = reviewed(
        chain, [OK, blocker(FIX, "SEC-07", "widens a guard"), OK, OK], SILENT, FIXED
    )
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert order == ["fix", "fix", "reminder", "tests"]


def test_the_reviews_survive_the_checkpoint() -> None:
    kept = _Reviews(key="k", disputes=[Dispute(checklist_id="DDD-03", reason="see line 1")])
    kept.step.seen = {"a.ts": "1"}
    kept.step.previous = frozenset({("DDD-03", None), ("DDD-03", "a.ts")})
    kept.step.open = [(("DDD-03", "a.ts"), "[DDD-03] a.ts: x")]
    kept.access = ["[SEC-07] a.ts: y"]
    stats = system_stats_from({"best": 3, "reviews": kept.as_dict()})
    assert (stats.reviews, stats.best) == (kept, 3)
    assert "reviews" not in stats.as_dict() and stats.progress()["reviews"] == kept.as_dict()
    assert system_stats_from({"best": 3}).reviews == _Reviews()


def test_the_first_sweep_keeps_every_blocker_a_later_one_what_is_security(
    chain: ProjectStore,
) -> None:
    found = blocker(FIX, "DDD-04", "shows the time in UTC")
    again = blocker(FIX, "DDD-04", "shows the date in UTC")
    guard = blocker(FIX, "SEC-07", "widens a guard")
    both = found.model_copy(update={"issues": [*found.issues, *guard.issues]})
    # the reminder is left unanswered too, so the file is swept again
    team, result = reviewed(chain, [OK, both, again], SILENT, SILENT)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "shows the time in UTC" in team.fakes["std"].calls[-2].user
    runs = chain.path / "runs" / result.run_id
    logs = [p.read_text(encoding="utf-8") for p in sorted(runs.rglob("*system-passed*"))]
    assert logs and "passed (" in logs[-1]


def test_a_finished_run_names_the_settings_of_the_code(chain: ProjectStore) -> None:
    """Spec 49 section 4: the system can be started from its own `.env.example`."""
    code = fix("export const password = process.env.HR_PASSWORD;\n")
    _, result = reviewed(chain, [FINDING, OK, OK], code)
    assert result.status is TeamRunStatus.DONE, result.escalations
    example = (chain.path / "code" / "workspace" / ".env.example").read_text(encoding="utf-8")
    assert "\nHR_PASSWORD=\n" in example and "JWT_SECRET=\n" in example
