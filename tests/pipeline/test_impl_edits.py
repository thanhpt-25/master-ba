"""Spec 72: the coder's edits in a run, and the strong tier only when the failure changed."""

from implhelpers import (
    OK,
    code_for,
    demo_architecture,
    e2e_tests,
    green,
    run,
    slice_tests,
    system_green,
    ut,
)
from masterba.impl.agents import EDITS_RULE, CodeEdits, FileEdit
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_pipeline import NEST, UNIT, Models, happy_sandbox

SERVICE = "backend/src/access/application/slice1.service.ts"


def broken(message: str) -> SandboxResult:
    return SandboxResult(
        step=SandboxStep.TYPECHECK, exit_code=2, stdout=f"src/x.ts(1,1): error {message}"
    )


def edit(old: str, new: str) -> CodeEdits:
    return CodeEdits(edits=[FileEdit(path=SERVICE, old=old, new=new)])


def sandbox_with(*first: SandboxResult) -> FakeSandbox:
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *first, *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    return sandbox


def models(std: list[object], strong: list[object] | None = None) -> Models:
    return Models(
        strong=strong or [demo_architecture(), OK, OK, OK, OK],
        std=[*std, code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )


def test_the_coder_changes_part_of_a_file_with_an_edit(chain: ProjectStore) -> None:
    fakes = models([code_for(1), edit("export class Slice1 {}", "export class Slice1 { ok = 1; }")])
    result = run_impl(chain, fakes.picker(), sandbox_with(broken("TS2304: x")), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    text = (chain.path / "code/workspace" / SERVICE).read_text(encoding="utf-8")
    assert text.endswith("export class Slice1 { ok = 1; }\n") and text.startswith("// @trace")
    assert EDITS_RULE in fakes.fakes["std"].calls[0].system


def test_an_edit_that_does_not_apply_writes_nothing_and_asks_for_the_whole_file(
    chain: ProjectStore,
) -> None:
    fakes = models(
        [code_for(1), edit("class Nope", "x")],
        strong=[demo_architecture(), code_for(1), OK, OK, OK, OK],  # the failure changed
    )
    result = run_impl(chain, fakes.picker(), sandbox_with(broken("TS2304: x")), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    third = fakes.fakes["strong"].calls[1].user
    assert f"edit 1 of {SERVICE}: its old text is not in the file" in third
    assert f"send {SERVICE} whole in `files`" in third
    assert result.stats["SL-01"]["green_attempts"] == 3


def test_edits_off_asks_as_before(chain: ProjectStore) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_code_edits": False}))
    fakes = models([code_for(1)])
    sandbox = happy_sandbox()
    result = run_impl(chain, fakes.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert all(EDITS_RULE not in c.system for c in fakes.fakes["std"].calls)


def test_the_same_failure_twice_keeps_the_coder_on_its_tier(chain: ProjectStore) -> None:
    same = broken("TS2304: Cannot find name 'Account'.")
    fakes = models([code_for(1), code_for(1), code_for(1)])
    result = run_impl(chain, fakes.picker(), sandbox_with(same, same), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["green_attempts"] == 3
    assert result.stats["SL-01"]["upgraded"] == []
    assert [c.tool_name for c in fakes.fakes["strong"].calls][:2] == [
        "submit_architecture",
        "submit_code_review",
    ]


def test_a_failure_that_changed_moves_the_coder_up(chain: ProjectStore) -> None:
    first, then = broken("TS2304: Cannot find name 'Account'."), broken("TS2322: not assignable")
    fakes = models(
        [code_for(1), code_for(1)],
        strong=[demo_architecture(), code_for(1), OK, OK, OK, OK],
    )
    result = run_impl(chain, fakes.picker(), sandbox_with(first, then), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["upgraded"] == ["coder"]
    assert "TS2322" in fakes.fakes["strong"].calls[1].user


def test_the_system_step_names_what_the_coder_fixes() -> None:
    from masterba.team.impl_loop import _SliceState
    from masterba.team.impl_system import SystemStats, _failure_key

    stats = SystemStats(failures={"TC-IT-0001": "expected 200, got 500 for 'x'"})
    state = _SliceState(before={})
    key = _failure_key(stats, state, ["TC-IT-0001"], [])
    stats.failures["TC-IT-0001"] = "expected 200, got 500 for 'y'"
    assert _failure_key(stats, state, ["TC-IT-0001"], []) == key  # values do not count
    assert _failure_key(stats, state, ["TC-IT-0002"], []) != key
    assert _failure_key(stats, state, [], ["DDD-03 reaches the ORM"])[0] == "review"
    state.compiles = False
    assert _failure_key(stats, state, [], ["error TS2304"])[0] == "build"
