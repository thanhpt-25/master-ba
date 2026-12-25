"""Missing unit tests of a system fix are owed, they do not hide its result (spec 47 6.9)."""

from dataclasses import replace

import pytest

from implhelpers import IT_IDS, OK, ST_IDS, demo_architecture, e2e_tests, green, run, system_green
from masterba.impl.agents import CodeChanges, FileChanges, FileWrite
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.team import impl_system
from masterba.team.impl_loop import _Stop
from masterba.trace_store import ProjectStore
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_system import IT, SLICE_CODE, SLICE_TESTS, ST, slices_green

NEW = "backend/src/access/domain/pending-change.ts"
TEST = "backend/test/unit/access/pending-change.spec.ts"
REF = "DOC-DETAIL_DESIGN-0001#item.1"


@pytest.fixture(autouse=True)
def _no_e2e_review(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(impl_system, "_review_e2e", lambda *_: "")


def models(*answers: FileChanges) -> Models:
    code = f"// @trace {REF}\nexport class PendingChange {{}}\n"
    return Models(
        strong=[demo_architecture(), *[OK] * 6],
        std=[*SLICE_CODE, CodeChanges(files=[FileWrite(path=NEW, content=code)])],
        light=[*SLICE_TESTS, e2e_tests(), *answers],
    )


def covered(percent: float) -> SandboxResult:
    return replace(run(SandboxStep.COVERAGE), coverage={NEW: percent})


def fixed_but_uncovered() -> FakeSandbox:
    """The fix makes IT pass, and its new domain file has no unit test."""
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3)[:3], covered(0), *system_green())
    return sandbox


def owed(percent: float) -> list[SandboxResult]:
    return [run(SandboxStep.TYPECHECK), run(SandboxStep.LINT), covered(percent)]


def unit_test(n: int) -> FileChanges:
    body = f"it('TC-UT-0001 pending change {n}', () => {{ expect({n}).toBe({n}); }});\n"
    return FileChanges(files=[FileWrite(path=TEST, content=body)], note="Added.")


def test_it_and_st_run_and_the_unit_tests_follow(chain: ProjectStore) -> None:
    team, sandbox = models(unit_test(1)), fixed_but_uncovered()
    sandbox.add(*owed(0), *owed(100))
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.system["uncovered"] == []
    asked = team.fakes["light"].calls[4].user
    assert NEW in asked and "too few unit tests" in asked
    assert (chain.path / "code" / "workspace" / TEST).is_file()


def test_the_step_does_not_end_while_unit_tests_are_missing(chain: ProjectStore) -> None:
    team, sandbox = models(unit_test(1), unit_test(2)), fixed_but_uncovered()
    sandbox.add(*owed(0), *owed(40), *owed(60))
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert "unit tests are missing for " + NEW in result.escalations[0]
    assert result.system["uncovered"] == [NEW]
    workspace = chain.path / "code" / "workspace"
    assert (workspace / NEW).is_file()  # the fix that IT and ST proved stays
    assert (workspace / TEST).is_file()  # and so do the unit tests that pass


def test_a_stop_half_way_keeps_the_unit_tests_that_pass(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = chain.path / "code" / "workspace" / TEST

    def half(*_: object, **__: object) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(unit_test(1).files[0].content, encoding="utf-8")
        raise _Stop("token budget would be exceeded")

    monkeypatch.setattr(impl_system, "_slice_answer", half)
    sandbox = fixed_but_uncovered()
    sandbox.add(*owed(0), *owed(40))
    result = run_impl(chain, models().picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert path.is_file()
    assert result.system["uncovered"] == [NEW]


def test_a_stop_half_way_drops_unit_tests_that_fail(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = chain.path / "code" / "workspace" / TEST

    def half(*_: object, **__: object) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("it('TC-UT-0001 broken', () => {});\n", encoding="utf-8")
        raise _Stop("token budget would be exceeded")

    monkeypatch.setattr(impl_system, "_slice_answer", half)
    sandbox = fixed_but_uncovered()
    red = run(SandboxStep.COVERAGE, exit_code=1)
    sandbox.add(*owed(0), run(SandboxStep.TYPECHECK), run(SandboxStep.LINT), red)
    result = run_impl(chain, models().picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert not path.exists()
    assert result.system["uncovered"] == [NEW]
