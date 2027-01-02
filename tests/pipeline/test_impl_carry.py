"""Spec 67: what an earlier slice had to fix reaches the briefs of the later slices."""

from implhelpers import (
    OK,
    blocker,
    code_for,
    demo_architecture,
    e2e_tests,
    green,
    run,
    slice_tests,
    system_green,
    ut,
)
from masterba.impl.agents import CodeChanges, FileChanges, FileWrite
from masterba.impl.carry import HEADING
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_review_loop import SERVICE, passing

UNIT = SandboxStep.TEST_UNIT
TRACE = "no @trace header in the first 5 lines"


def without_trace(n: int = 1) -> CodeChanges:
    path = SERVICE if n == 1 else SERVICE.replace("slice1", f"slice{n}")
    return CodeChanges(files=[FileWrite(path=path, content=f"export class Slice{n} {{}}\n")])


def tail(slice2: list[SandboxResult] | None = None) -> list[SandboxResult]:
    """Slices 2 and 3 (slice 2 may fail a gate first) and the system step."""
    return [
        run(UNIT, passed=ut(1), failed=ut(2)),
        *(slice2 or []),
        *green(1, 2),
        run(UNIT, passed=ut(1, 2), failed=ut(3)),
        *green(1, 2, 3),
        *system_green(),
    ]


def briefs(models: Models, tier: str, slice_id: str) -> list[str]:
    return [c.user for c in models.fakes[tier].calls if f"## Slice {slice_id}:" in c.user]


def later_answers() -> tuple[list[CodeChanges], list[FileChanges]]:
    return (
        [code_for(2), code_for(3, "order-history")],
        [slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )


def test_a_gate_problem_an_earlier_slice_fixed_reaches_the_later_briefs(
    chain: ProjectStore,
) -> None:
    code, tests = later_answers()
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[without_trace(), code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), *green(1), *tail())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    for brief in briefs(models, "std", "SL-01") + briefs(models, "light", "SL-01"):
        assert HEADING not in brief
    for seen in (briefs(models, "std", "SL-02")[0], briefs(models, "light", "SL-02")[0]):
        assert HEADING in seen
        assert f"- (SL-01) {SERVICE}: {TRACE}" in seen
    assert result.stats["SL-02"]["carried"] == [
        "gate: no @trace header in the first <n> lines (name the design items it implements)"
    ]
    assert result.stats["SL-02"]["repeated"] == []
    assert result.stats["SL-01"]["carried"] == []
    assert result.stats["SL-01"]["fixed"] == result.stats["SL-02"]["carried"]  # spec 68
    review = [c.user for c in models.fakes["strong"].calls if "## Slice SL-02:" in c.user]
    assert review and HEADING not in review[0]


def test_a_review_blocker_an_earlier_slice_fixed_reaches_the_later_briefs(
    chain: ProjectStore,
) -> None:
    code, tests = later_answers()
    models = Models(
        strong=[demo_architecture(), blocker(SERVICE), OK, OK, OK, OK],
        std=[code_for(1), code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1), *green(1), *tail())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    line = f"- (SL-01) [DDD-03] {SERVICE}: reaches the ORM Fix: go through the repository interface"
    assert line in briefs(models, "std", "SL-02")[0]
    assert line in briefs(models, "std", "SL-03")[0]
    assert result.stats["SL-03"]["carried"] == ["review: DDD-03"]


def test_a_later_slice_stopped_for_the_same_gate_counts_a_repeat(chain: ProjectStore) -> None:
    code, tests = later_answers()
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[without_trace(), code_for(1), without_trace(2), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), *green(1), *tail(passing(1, 2)))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    key = "gate: no @trace header in the first <n> lines (name the design items it implements)"
    assert result.stats["SL-02"]["gate_failures"] == 1
    assert result.stats["SL-02"]["repeated"] == [key]
    assert "- (SL-01, SL-02) " in briefs(models, "std", "SL-03")[0]
    report = (chain.path / "code" / "reports").glob("RUN-*.json")
    text = next(report).read_text(encoding="utf-8")
    assert '"repeated": [' in text and key in text


def test_zero_lines_show_nothing(chain: ProjectStore) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_carry_notes": 0}))
    code, tests = later_answers()
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[without_trace(), code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), *green(1), *tail())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert all(HEADING not in c.user for c in models.fakes["std"].calls)
    assert result.stats["SL-02"]["carried"] == []


def test_a_slice_that_stops_adds_no_note(chain: ProjectStore) -> None:
    models = Models(
        strong=[demo_architecture(), blocker(SERVICE), blocker(SERVICE)],
        std=[code_for(1), code_for(1)],
        light=[slice_tests(1)],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1), *green(1))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    checkpoint = chain.path / "runs"
    texts = [p.read_text(encoding="utf-8") for p in checkpoint.rglob("*.json")]
    assert not any('"carried": [{' in t for t in texts)
