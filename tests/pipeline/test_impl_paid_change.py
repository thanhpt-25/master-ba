"""A change that was paid for is tested, also after a stop (spec 47 section 6.8)."""

import pytest

from implhelpers import IT_IDS, OK, ST_IDS, demo_architecture, e2e_tests, green, run, system_green
from masterba.impl.agents import CoderQuestion
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.llm import LLMError
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.team import impl_system
from masterba.team.impl_loop import _Stop
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_system import FIX, IT, SLICE_CODE, SLICE_TESTS, ST, fix, slices_green

GOOD = "export class Paid {}\n"


@pytest.fixture(autouse=True)
def _no_e2e_review(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(impl_system, "_review_e2e", lambda *_: "")


def models(*fixes: object) -> Models:
    return Models(
        strong=[demo_architecture(), *[OK] * 6],
        std=[*SLICE_CODE, *fixes],
        light=[*SLICE_TESTS, e2e_tests()],
    )


@pytest.mark.parametrize("error", [_Stop("token budget exhausted (2/1)"), LLMError("no quota")])
def test_a_question_that_cannot_be_asked_does_not_stop_the_tests(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    def refuse(*_: object, **__: object) -> str:
        raise error

    monkeypatch.setattr(impl_system, "_answer", refuse)
    asking = fix(GOOD).model_copy(
        update={"questions": [CoderQuestion(test_id=ST_IDS[0], question="Which label?")]}
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models(asking).picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations


def stopped(chain: ProjectStore) -> str:
    """A run whose fix never reached IT and ST, and the last attempt is used."""
    config = get_config(chain)
    set_config(chain, config.model_copy(update={"impl_max_attempts": 1}))
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(run(SandboxStep.TYPECHECK), run(SandboxStep.LINT, exit_code=1))
    result = run_impl(chain, models(fix(GOOD)).picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert not (chain.path / "code" / "workspace" / FIX).is_file()
    return result.run_id


def resumed(chain: ProjectStore, run_id: str, *last: object) -> tuple[object, Models]:
    team, sandbox = models(), FakeSandbox()
    team.fakes["std"].responses = []
    team.fakes["strong"].responses = [OK] * 4
    sandbox.add(run(SandboxStep.TYPECHECK))
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *last)  # type: ignore[arg-type]
    return run_impl(chain, team.picker(), sandbox, resume=Resume(run_id)), team


def test_a_resume_tests_the_change_of_the_stop_without_a_model(chain: ProjectStore) -> None:
    result, team = resumed(chain, stopped(chain), *system_green())
    assert result.status is TeamRunStatus.DONE, result.escalations  # type: ignore[attr-defined]
    assert not team.fakes["std"].calls  # the coder was not asked again
    assert "Paid" in (chain.path / "code" / "workspace" / FIX).read_text()


def test_a_change_of_the_stop_that_breaks_a_case_is_undone(chain: ProjectStore) -> None:
    run_id = stopped(chain)
    with pytest.raises(AssertionError, match="no more queued"):  # then the coder is asked
        resumed(chain, run_id, run(IT, passed=IT_IDS), run(ST, passed=ST_IDS[1:]))
    assert not (chain.path / "code" / "workspace" / FIX).is_file()
