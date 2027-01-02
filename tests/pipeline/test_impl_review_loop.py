"""Code gates, review rounds, coder questions and early stops of the implementation loop."""

import json
from collections.abc import Callable

import pytest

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
from masterba.impl.agents import (
    CodeChanges,
    CodeReview,
    CoderQuestion,
    FileChanges,
    FileWrite,
)
from masterba.impl.docker_sandbox import SandboxUnavailableError
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_pipeline import NEST, Models

UNIT = SandboxStep.TEST_UNIT
SERVICE = "backend/src/access/application/slice1.service.ts"


def rest() -> tuple[list[CodeChanges], list[FileChanges]]:
    """The coder's and the test writer's answers for slices 2 and 3."""
    return (
        [code_for(2), code_for(3, "order-history")],
        [slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )


def later_slices(sandbox: FakeSandbox) -> None:
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())


def passing(*slices: int) -> list[SandboxResult]:
    """Typecheck, lint and unit tests pass; no coverage run (a static gate fails first)."""
    return green(*slices)[:3]


def without_trace() -> CodeChanges:
    return CodeChanges(files=[FileWrite(path=SERVICE, content="export class Slice1 {}\n")])


def test_review_blockers_go_back_to_the_coder_until_a_review_has_none(
    chain: ProjectStore,
) -> None:
    code, tests = rest()
    models = Models(
        strong=[demo_architecture(), blocker(SERVICE), OK, OK, OK, OK],
        std=[code_for(1), code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1), *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["review_rounds"] == 2
    assert result.stats["SL-01"]["green_attempts"] == 2
    assert result.stats["SL-02"]["review_rounds"] == 1
    std, strong = models.fakes["std"], models.fakes["strong"]
    assert (
        f"[DDD-03] {SERVICE}: reaches the ORM Fix: go through the repository interface"
        in std.calls[1].user
    )
    review = strong.calls[1]
    assert review.tool_name == "submit_code_review"
    assert "## Checklist IMPL_SECURITY" in review.system
    assert f"+++ b/{SERVICE}" in review.user and "+++ b/backend/test/unit/access" in review.user
    assert '<file path="' not in review.user


def test_the_same_blockers_twice_stop_the_run(chain: ProjectStore) -> None:
    models = Models(
        strong=[demo_architecture(), blocker(SERVICE), blocker(SERVICE)],
        std=[code_for(1), code_for(1)],
        light=[slice_tests(1)],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1), *green(1))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.escalations[0].startswith(
        "SL-01: no progress: the reviewer raised the same blockers again: [DDD-03]"
    )
    assert result.done == ()


def test_a_gate_failure_goes_back_to_the_coder(chain: ProjectStore) -> None:
    code, tests = rest()
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[without_trace(), code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["gate_failures"] == 1
    feedback = models.fakes["std"].calls[1].user
    assert "The tests pass, but the code gates failed:" in feedback
    assert f"{SERVICE}: no @trace header in the first 5 lines" in feedback


def test_coverage_the_test_writer_repairs_needs_no_call_of_the_coder(
    chain: ProjectStore,
) -> None:
    code, tests = rest()
    note = "Added unit tests for the uncovered branches."
    first = slice_tests(1)
    more = [f.model_copy(update={"content": f.content + "// more\n"}) for f in first.files]
    added = first.model_copy(update={"note": note, "files": more})
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), *code],
        light=[slice_tests(1), added, *tests],
    )
    low = SandboxResult(step=SandboxStep.COVERAGE, exit_code=0, coverage={SERVICE: 50.0})
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), low, *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["green_attempts"] == 1
    assert result.stats["SL-01"]["gate_failures"] == 1
    asked = models.fakes["light"].calls[1].user
    assert "The coverage gate fails" in asked and "line coverage 50%" in asked


def test_coverage_the_test_writer_leaves_goes_to_the_coder(chain: ProjectStore) -> None:
    code, tests = rest()
    keep = FileChanges(note="KEEP: the branch cannot be reached from a test.")
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(1), *code],
        light=[slice_tests(1), keep, *tests],
    )
    low = SandboxResult(step=SandboxStep.COVERAGE, exit_code=0, coverage={SERVICE: 50.0})
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), low, *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    told = models.fakes["std"].calls[1].user
    assert f"{SERVICE}: line coverage 50% is under 80%" in told
    assert "KEEP: the branch cannot be reached from a test." in told


def test_coverage_that_tests_did_not_raise_goes_to_the_coder(chain: ProjectStore) -> None:
    """RUN-0005 SL-15: a wrapper no test reaches; the test writer was asked three times."""
    code, tests = rest()
    first = slice_tests(1)
    more = [f.model_copy(update={"content": f.content + "// more\n"}) for f in first.files]
    added = first.model_copy(update={"note": "Added.", "files": more})
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(1), *code],
        light=[slice_tests(1), added, *tests],
    )
    low = SandboxResult(step=SandboxStep.COVERAGE, exit_code=0, coverage={SERVICE: 77.8})
    lower = SandboxResult(step=SandboxStep.COVERAGE, exit_code=0, coverage={SERVICE: 66.7})
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), low, *passing(1), lower, *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    told = models.fakes["std"].calls[1].user
    assert "line coverage 66.7% is under 80%" in told and "the coverage did not rise" in told


def waits(check: str, later: str) -> CodeReview:
    issue = blocker(None, check, "nothing calls the recorder").issues[0]
    return CodeReview(issues=[issue.model_copy(update={"later": later})])


def test_a_finding_only_a_later_slice_can_settle_is_handed_to_it(chain: ProjectStore) -> None:
    """SL-13 of RUN-0005: the operations that must write the history come later."""
    code, tests = rest()
    models = Models(
        strong=[demo_architecture(), waits("DDD-04", "SL-02"), OK, OK, OK],
        std=[code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["review_rounds"] == 1
    std, strong, light = (models.fakes[k] for k in ("std", "strong", "light"))
    assert "## Slices that are not built yet" in strong.calls[1].user
    assert "- SL-02 " in strong.calls[1].user and "- SL-01 " not in strong.calls[1].user
    line = "- [DDD-04] slice: nothing calls the recorder Fix:"
    for seen in (std.calls[1].user, light.calls[1].user, strong.calls[2].user):
        assert "## Left for this slice by earlier reviews" in seen and line in seen
    assert line not in std.calls[2].user and line not in strong.calls[3].user


@pytest.mark.parametrize(
    ("check", "later"), [("SEC-01", "SL-02"), ("DDD-04", "SL-01"), ("DDD-04", "SL-99")]
)
def test_what_may_not_wait_still_blocks(chain: ProjectStore, check: str, later: str) -> None:
    models = Models(
        strong=[demo_architecture(), waits(check, later), waits(check, later)],
        std=[code_for(1), code_for(1)],
        light=[slice_tests(1)],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1), *green(1))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert f"[{check}] slice" in result.escalations[0]


@pytest.mark.usefixtures("count_upgrades")
def test_three_gate_failures_without_progress_stop_the_run(chain: ProjectStore) -> None:
    models = Models(
        strong=[demo_architecture(), without_trace()],
        std=[without_trace(), without_trace()],
        light=[slice_tests(1)],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), *passing(1), *passing(1))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.escalations[0].startswith(
        "SL-01: no progress: the code gates failed 3 times without fewer problems: "
    )


def mailbox(chain: ProjectStore, run_id: str) -> list[dict[str, str]]:
    data: list[dict[str, str]] = json.loads(
        (chain.path / "runs" / run_id / "mailbox.json").read_text()
    )
    return data


def asking(question: str) -> CodeChanges:
    return code_for(1).model_copy(
        update={"questions": [CoderQuestion(test_id="TC-UT-0001", question=question)]}
    )


@pytest.mark.usefixtures("count_upgrades")
def test_the_coder_asks_the_test_writer_through_the_mailbox(chain: ProjectStore) -> None:
    code, tests = rest()
    answer = FileChanges(note="KEEP: the test is right: a locked account must be refused.")
    dropped = FileChanges(
        files=[FileWrite(path="backend/test/unit/access/slice1.spec.ts", content="it('x');")],
        note="Rewrote it.",
    )
    models = Models(
        strong=[demo_architecture(), asking("Third?"), OK, OK, OK, OK],
        std=[asking("Why locked?"), asking("Again?"), *code],
        light=[slice_tests(1), answer, dropped, *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(
        run(UNIT, failed=ut(1)),
        *passing(1)[:2],
        run(UNIT, failed=ut(1)),
        *passing(1)[:2],
        run(UNIT, failed=ut(1)),
        *green(1),
    )
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["questions"] == 2
    light, std = models.fakes["light"], models.fakes["std"]
    assert light.calls[1].tool_name == "submit_answer"
    assert "- TC-UT-0001: Why locked?" in light.calls[1].user
    assert "Answer of the test writer: KEEP: the test is right" in std.calls[1].user
    assert "would have no test" in models.fakes["strong"].calls[1].user
    assert "the tests stay as they are" in models.fakes["strong"].calls[1].user
    spec = chain.path / "code/workspace/backend/test/unit/access/slice1.spec.ts"
    assert "TC-UT-0001" in spec.read_text()
    types = [m["type"] for m in mailbox(chain, result.run_id)]
    assert types.count("question") == 2 and types.count("answer") == 1


def test_a_type_error_in_a_test_file_goes_to_the_test_writer(chain: ProjectStore) -> None:
    """Spec 44 section 10.4: the coder keeps its attempt; the test writer fixes its own file."""
    code, tests = rest()
    first = slice_tests(1)
    fixed = FileChanges(
        files=[
            first.files[0].model_copy(update={"content": first.files[0].content + "\n// typed\n"}),
            first.files[1],
        ],
        note="Used the real signature.",
    )
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), *code],
        light=[first, fixed, *tests],
    )
    broken = SandboxResult(
        step=SandboxStep.TYPECHECK,
        exit_code=2,
        stdout="test/unit/access/slice1.spec.ts(3,5): error TS2339: Property 'x' does not exist",
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), broken, *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["green_attempts"] == 1  # the fix did not use a coder attempt
    asked = models.fakes["light"].calls[1]
    assert asked.tool_name == "submit_answer" and "fails inside the test files" in asked.user
    spec = chain.path / "code/workspace/backend/test/unit/access/slice1.spec.ts"
    assert "// typed" in spec.read_text()


def test_an_error_in_the_code_still_goes_to_the_coder(chain: ProjectStore) -> None:
    code, tests = rest()
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    broken = SandboxResult(
        step=SandboxStep.TYPECHECK,
        exit_code=2,
        stdout="src/access/application/slice1.service.ts(3,5): error TS2339: nope",
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), broken, *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["green_attempts"] == 2
    assert len(models.fakes["light"].calls) == 4  # no answer asked of the test writer


def test_an_answer_does_not_repeat_the_files_asked_for_before(chain: ProjectStore) -> None:
    """SL-14 of RUN-0005: 60,000 characters came back for one `override` (section 6.17)."""
    code, tests = rest()
    app = "backend/src/app.module.ts"
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[asking("Is the date right?"), code_for(1), *code],
        light=[FileChanges(needs=[app]), slice_tests(1), FileChanges(note="KEEP Right."), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)))
    sandbox.add(*passing(1)[:2], run(UNIT, failed=ut(1)))
    sandbox.add(*green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    wrote, answered = (c.user for c in models.fakes["light"].calls[1:3])
    assert f'<file path="{app}">' in wrote and f'<file path="{app}">' not in answered
    assert '<file path="backend/test/unit/access/slice1.spec.ts">' in answered


def test_only_the_form_of_new_tests_is_sent_back_with_those_tests(chain: ProjectStore) -> None:
    code, tests = rest()
    app = "backend/src/app.module.ts"
    whole = slice_tests(1)
    half = whole.model_copy(update={"files": whole.files[:1]})
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), *code],
        light=[FileChanges(needs=[app]), half, whole, *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    wrote, again = (c.user for c in models.fakes["light"].calls[1:3])
    assert f'<file path="{app}">' in wrote and f'<file path="{app}">' not in again
    assert "has no test named after it" in again
    assert '<file path="backend/test/unit/access/slice1.spec.ts">' in again


def test_a_slice_may_change_a_test_file_of_an_earlier_one(chain: ProjectStore) -> None:
    code, tests = rest()
    first = slice_tests(1).files[0]
    changed = first.model_copy(update={"content": first.content + "\n// a new argument\n"})
    both = tests[0].model_copy(update={"files": [*tests[0].files, changed]})
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), *code],
        light=[slice_tests(1), FileChanges(needs=[first.path]), both, *tests[1:]],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-02"]["red_attempts"] == 1


@pytest.mark.usefixtures("count_upgrades")
def test_a_third_question_is_refused(chain: ProjectStore) -> None:
    code, tests = rest()
    models = Models(
        strong=[demo_architecture(), asking("Three?"), OK, OK, OK, OK],
        std=[asking("One?"), asking("Two?"), *code],
        light=[
            slice_tests(1),
            FileChanges(note="KEEP Right."),
            FileChanges(note="KEEP Right."),
            *tests,
        ],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)))
    sandbox.add(*passing(1)[:2], run(UNIT, failed=ut(1)))
    sandbox.add(*passing(1)[:2], run(UNIT, failed=ut(1)))
    sandbox.add(*green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["questions"] == 2
    assert len(models.fakes["light"].calls) == 6  # with the e2e writer
    types = [m["type"] for m in mailbox(chain, result.run_id)]
    assert types.count("answer") == 2


@pytest.mark.usefixtures("count_upgrades")
def test_an_answer_with_only_words_is_asked_again(chain: ProjectStore) -> None:
    code, tests = rest()
    words = FileChanges(note="Use `as unknown as X` in the test.")
    models = Models(
        strong=[demo_architecture(), asking("Three?"), OK, OK, OK, OK],
        std=[asking("One?"), asking("Two?"), *code],
        light=[slice_tests(1), words, FileChanges(note="KEEP"), FileChanges(note="KEEP"), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)))
    sandbox.add(*passing(1)[:2], run(UNIT, failed=ut(1)))
    sandbox.add(*passing(1)[:2], run(UNIT, failed=ut(1)))
    sandbox.add(*green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    light = models.fakes["light"]
    assert "Your last answer had no files" in light.calls[2].user
    assert len(light.calls) == 7  # one more call than without the second ask


def test_a_call_that_would_exceed_the_budget_is_not_made(chain: ProjectStore) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_token_budget": 1000}))
    code, tests = rest()
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.escalations == ("token budget would be exceeded (900 + ~150 > 1000)",)
    assert result.done == ("SL-01",)
    assert len(models.fakes["light"].calls) == 1


def test_a_slice_sees_the_code_of_the_slice_it_builds_on_in_another_context(
    chain: ProjectStore,
) -> None:
    draft = demo_architecture()
    slices = list(draft.slices)
    slices[2] = slices[2].model_copy(update={"depends_on": [1]})
    models = Models(
        strong=[draft.model_copy(update={"slices": slices}), OK, OK, OK, OK],
        std=[code_for(1), code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(*system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    dependency = '<surface path="backend/src/access/application/slice1.service.ts">'
    briefs = [c.user for c in models.fakes["std"].calls]
    assert dependency not in briefs[0]
    assert dependency in briefs[2]  # slice 3: another context, but it builds on slice 1
    assert "do not invent another signature" in briefs[2]


def test_the_coder_sees_the_blocking_review_rules_up_front(chain: ProjectStore) -> None:
    models, sandbox = happy_models_and_sandbox()
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    system = models.fakes["std"].calls[0].system
    assert "What the reviewer will check" in system
    assert "- DDD-01:" in system and "- DDD-04:" in system
    assert "- DDD-07:" not in system  # advisory checks are not listed


def test_the_reviewer_is_told_to_sweep_every_file(chain: ProjectStore) -> None:
    models, sandbox = happy_models_and_sandbox()
    run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert "Sweep before you answer" in models.fakes["strong"].calls[1].system


def happy_models_and_sandbox() -> tuple[Models, FakeSandbox]:
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(*system_green())
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    return models, sandbox


class LostDocker(FakeSandbox):
    """A sandbox whose Docker goes away when the integration tests start."""

    def run(self, workspace, step, limits, cases=()):  # type: ignore[no-untyped-def]
        if step is SandboxStep.TEST_IT:
            raise SandboxUnavailableError("Docker is not reachable: peer closed connection")
        return super().run(workspace, step, limits)


def test_a_lost_docker_in_the_system_step_escalates_and_keeps_the_files(
    chain: ProjectStore, chain_commits: Callable[[], list[str]]
) -> None:
    models, _ = happy_models_and_sandbox()
    sandbox = LostDocker()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert any("sandbox was lost" in e for e in result.escalations)
    assert f"code(PRJ-001): system fixes in progress {result.run_id}" in chain_commits()


def test_a_basic_design_screen_must_belong_to_a_slice_or_be_left_out(chain: ProjectStore) -> None:
    from implhelpers import BASIC

    draft = demo_architecture()
    without = draft.model_copy(
        update={"left_out": [x for x in draft.left_out if x.ref != f"{BASIC}#item.1"]}
    )
    models = Models(strong=[without] * 3, std=[], light=[])
    result = run_impl(chain, models.picker(), FakeSandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert any(f"{BASIC}#item.1" in e and "in no slice" in e for e in result.escalations)


def test_the_app_and_the_api_client_come_before_the_files_of_the_contexts(
    chain: ProjectStore,
) -> None:
    models, sandbox = happy_models_and_sandbox()
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    app = '<surface path="frontend/src/App.tsx">'
    service = '<surface path="backend/src/access/'
    both = [c.user for c in models.fakes["std"].calls if app in c.user and service in c.user]
    assert both, "no brief shows both the app and a service"
    assert all(c.index(app) < c.index(service) for c in both)


def test_a_route_the_documents_do_not_name_goes_back_to_the_coder(chain: ProjectStore) -> None:
    """Spec 45 section 5: the scope gate refuses an extra route; the coder knows the rule first."""
    import datetime as dt

    from masterba.models import DecisionRecord
    from masterba.models.enums import DrStatus, DrTrigger
    from masterba.trace_store import add_decision_record

    add_decision_record(
        chain,
        DecisionRecord(
            id="DR-0056",
            date=dt.date(2026, 12, 19),
            trigger=DrTrigger.DESIGN_CHANGE,
            description="The account API.",
            decision="Accounts are read with GET /api/accounts/{id}.",
            impacted_items=[],
            affected_documents=[],
            status=DrStatus.PROPAGATED,
            approver="Neo",
        ),
    )
    controller = "backend/src/access/interface/accounts.controller.ts"
    body = (
        "// @trace DOC-DETAIL_DESIGN-0001#item.1\n@Controller('accounts')\n"
        "export class AccountsController {\n  @Get(':id')\n  one() {}\n"
    )
    extra = code_for(1).model_copy(
        update={
            "files": [
                *code_for(1).files,
                FileWrite(path=controller, content=body + "  @Delete(':id')\n  drop() {}\n}\n"),
            ]
        }
    )
    fixed = code_for(1).model_copy(
        update={"files": [*code_for(1).files, FileWrite(path=controller, content=body + "}\n")]}
    )
    code, tests = rest()
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[extra, fixed, *code],
        light=[slice_tests(1), *tests],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *passing(1), *green(1))
    later_slices(sandbox)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["gate_failures"] == 1
    assert "SCOPE (gate): add no HTTP route" in models.fakes["std"].calls[0].system
    feedback = models.fakes["std"].calls[1].user
    assert f"{controller}: the route DELETE /accounts/{{}} is not named" in feedback
