"""A killed run loses nothing, and one failure is not paid for twice (spec 47 section 6.10)."""

from dataclasses import replace
from pathlib import Path

import pytest

from implhelpers import IT_IDS, OK, ST_IDS, demo_architecture, e2e_tests, green, run, system_green
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.impl.stack import STACKS_DIR
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.pipeline.impl import ImplResult
from masterba.team import impl_system
from masterba.team.workspace import LEFTOVER, SPENT
from masterba.trace_store import ProjectStore, get_config, set_config
from masterba.trace_store.git import commit_paths
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_system import FIX, IT, SLICE_CODE, SLICE_TESTS, ST, fix, slices_green

TEST = "backend/test/it/access/left.it-spec.ts"
CODE = fix("export class Left {}\n").files[0].content


@pytest.fixture(autouse=True)
def _no_e2e_review(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(impl_system, "_review_e2e", lambda *_: "")


def models(*fixes: object) -> Models:
    return Models(
        strong=[demo_architecture(), *[OK] * 6],
        std=[*SLICE_CODE, *fixes],
        light=[*SLICE_TESTS, e2e_tests()],
    )


def red_it() -> list[SandboxResult]:
    return [run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS)]


def killed(chain: ProjectStore) -> tuple[str, Path]:
    """A stopped run whose next process was killed: its files are there, not committed."""
    config = get_config(chain)
    set_config(chain, config.model_copy(update={"impl_max_attempts": 1}))
    sandbox = slices_green()
    sandbox.add(*red_it(), *green(1, 2, 3), *red_it())
    result = run_impl(chain, models(fix("export class Tried {}\n")).picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    workspace = chain.path / "code" / "workspace"
    for path, text in ((FIX, CODE), (TEST, f"it('{IT_IDS[0]} left', () => {{}});\n")):
        (workspace / path).parent.mkdir(parents=True, exist_ok=True)
        (workspace / path).write_text(text, encoding="utf-8")
    return result.run_id, workspace


def resumed(chain: ProjectStore, run_id: str, *last: SandboxResult) -> tuple[ImplResult, Models]:
    team, sandbox = models(), FakeSandbox()
    team.fakes["std"].responses = []
    team.fakes["strong"].responses = [OK] * 4
    sandbox.add(run(SandboxStep.TYPECHECK), *red_it(), *green(1, 2, 3), *last)
    return run_impl(chain, team.picker(), sandbox, resume=Resume(run_id)), team


def test_the_files_of_a_killed_run_are_tested_without_a_model(chain: ProjectStore) -> None:
    run_id, workspace = killed(chain)
    result, team = resumed(chain, run_id, *system_green())
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert not team.fakes["std"].calls
    assert (workspace / FIX).read_text() == CODE
    assert (workspace / TEST).is_file()


def test_a_review_fix_of_a_killed_run_is_tested_when_every_case_passes(
    chain: ProjectStore,
) -> None:
    run_id, workspace = killed(chain)
    team, sandbox = models(), FakeSandbox()
    team.fakes["std"].responses = []
    team.fakes["strong"].responses = [OK] * 4
    sandbox.add(run(SandboxStep.TYPECHECK), *system_green(), *green(1, 2, 3), *system_green())
    result = run_impl(chain, team.picker(), sandbox, resume=Resume(run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert (workspace / FIX).read_text() == CODE


def test_files_of_a_killed_run_that_break_a_case_are_undone(chain: ProjectStore) -> None:
    run_id, workspace = killed(chain)
    with pytest.raises(AssertionError, match="no more queued"):  # then the coder is asked
        resumed(chain, run_id, run(IT, passed=IT_IDS), run(ST, passed=ST_IDS[1:]))
    assert not (workspace / FIX).is_file() or (workspace / FIX).read_text() != CODE


def test_the_tokens_of_a_killed_run_count(chain: ProjectStore) -> None:
    run_id, _ = killed(chain)
    spent = chain.path / "runs" / run_id / SPENT
    before = int(spent.read_text())
    spent.write_text(f"{before + 5_000_000}\n")
    result, _ = resumed(chain, run_id, *system_green())
    assert result.tokens_used >= before + 5_000_000


def test_the_same_failure_of_a_test_file_is_sent_once(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def correct(*args: object) -> bool:
        asked.append("lint")
        return True

    monkeypatch.setattr(impl_system, "_fix_test_types", correct)
    monkeypatch.setattr(impl_system, "_only_in_tests", lambda *_: True)
    monkeypatch.setattr(impl_system, "_failing_files", lambda *_: {TEST})
    sandbox = slices_green()
    sandbox.add(*red_it())
    red = run(SandboxStep.LINT, exit_code=1)
    lint = [replace(red, stdout=f"{TEST}\n {n}:20 error") for n in (3, 3, 9)]
    sandbox.add(run(SandboxStep.TYPECHECK), *lint[:2], run(SandboxStep.TYPECHECK), lint[2])
    team = models(fix("export class A {}\n"), fix("export class B {}\n"))
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert asked == ["lint"]
    assert f"did not reach a passing lint of {TEST}" in result.escalations[0]


def test_irregular_space_is_allowed_only_in_text() -> None:
    configs = sorted(STACKS_DIR.glob("*/scaffold/*/eslint.config.mjs"))
    assert len(configs) == 3
    for path in configs:
        rule = "'no-irregular-whitespace': ['error', { skipTemplates: true, skipJSXText: true }]"
        assert rule in path.read_text(encoding="utf-8")


NEW_E2E = "e2e/tests/left.e2e.ts"


def test_a_second_stop_before_the_files_were_tried_does_not_lose_them(
    chain: ProjectStore,
) -> None:
    run_id, workspace = killed(chain)

    class Killed(FakeSandbox):
        def run(self, *_: object, **__: object) -> SandboxResult:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        run_impl(chain, models().picker(), Killed(), resume=Resume(run_id))
    assert not (workspace / TEST).exists()  # the workspace is at its last commit
    result, _ = resumed(chain, run_id, *system_green())
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert (workspace / FIX).read_text() == CODE
    assert (workspace / TEST).is_file()
    assert not (chain.path / "runs" / run_id / LEFTOVER).exists()


def test_the_cases_a_killed_run_wrote_are_not_written_again(chain: ProjectStore) -> None:
    run_id, workspace = killed(chain)
    suite = workspace / "e2e/tests/system.e2e.ts"
    suite.write_text(suite.read_text().replace(ST_IDS[0], "removed"), encoding="utf-8")
    commit_paths(chain.root, [suite], "code: a suite without the first case")
    text = f"test('{ST_IDS[0]} found', async () => {{}});\n"
    (workspace / NEW_E2E).write_text(text, encoding="utf-8")
    result, team = resumed(chain, run_id, *system_green())
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert not team.fakes["light"].calls  # nobody wrote the case a second time
    assert "found" in (workspace / NEW_E2E).read_text()
    assert (workspace / FIX).read_text() == CODE
