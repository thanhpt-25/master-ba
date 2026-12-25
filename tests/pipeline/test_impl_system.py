"""The system step after the last slice: e2e writer, IT and ST, fixes by the coder (spec 44 4.6)."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from implhelpers import (
    IT_IDS,
    OK,
    ST_IDS,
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
from masterba.impl.agents import CodeChanges, CoderQuestion, FileChanges, FileWrite
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.llm import FakeLLM
from masterba.models import StackChoice
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.team.impl_loop import _SliceState
from masterba.team.impl_system import _restored
from masterba.team.workspace import ResumeError
from masterba.trace_store import ProjectStore, get_config, set_config
from masterba.trace_store.git import commit_paths
from pipeline.test_impl_pipeline import NEST, Models

UNIT, IT, ST = SandboxStep.TEST_UNIT, SandboxStep.TEST_IT, SandboxStep.TEST_ST
SLICE_CODE: list[object] = [code_for(1), code_for(2), code_for(3, "order-history")]
SLICE_TESTS: list[object] = [slice_tests(1), slice_tests(2), slice_tests(3, "order-history")]
FIX = "backend/src/access/interface/accounts.controller.ts"


def slices_green() -> FakeSandbox:
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(run(SandboxStep.TYPECHECK))  # the start check of the system step (10.26)
    return sandbox


def causes(step: SandboxStep, messages: dict[str, str], passed: list[str] = []) -> SandboxResult:  # noqa: B006
    """A run whose cases fail with these messages."""
    result = run(step, passed=passed, failed=messages)
    cases = tuple(
        replace(c, message=messages[c.tc_ids[0]]) if c.tc_ids[0] in messages else c
        for c in result.cases
    )
    return replace(result, cases=cases)


def shown_cases(brief: str) -> str:
    return brief.split("<test_cases>")[1].split("</test_cases>")[0]


def fix(content: str = "export class AccountsController {}\n") -> CodeChanges:
    ref = "DOC-DETAIL_DESIGN-0001#item.1"
    return CodeChanges(files=[FileWrite(path=FIX, content=f"// @trace {ref}\n{content}")])


def test_a_failing_it_case_goes_to_the_coder_until_it_and_st_pass(chain: ProjectStore) -> None:
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.system["fix_attempts"] == 1
    assert result.system["results"]["TC-IT-0001"] == "passed"
    steps = [step for _, step, _ in sandbox.calls][15:]
    assert steps == [
        SandboxStep.TYPECHECK,
        IT,
        ST,
        *[c.step for c in green(1, 2, 3)],
        IT,
        ST,
        SandboxStep.MIGRATION,
    ]
    brief = models.fakes["std"].calls[3].user
    assert "## System step" in brief and "TC-IT-0001 [IT]" in brief
    assert "Cases failed: TC-IT-0001 (failed)" in brief
    assert 'file path="backend/test/it/slice1.it-spec.ts"' in brief
    # the frontend says nothing about an IT case (spec 47 section 6.4)
    assert 'path="frontend/src/api/client.ts"' not in brief
    # spec 46 section 11: the signatures of the kit parts are in a slice brief, not tests or CSS
    first = models.fakes["std"].calls[0].user.split("## File contents")[-1]
    assert '<surface path="frontend/src/ui/EmptyState.tsx"' in first
    assert '<surface path="frontend/src/ui/Field.tsx"' in first
    assert 'path="frontend/src/ui/ui.test.tsx"' not in first
    assert 'path="frontend/src/ui/base.css"' not in first
    e2e = models.fakes["light"].calls[3]
    assert e2e.system.startswith("You are the end-to-end test writer")
    assert "TC-ST-0001 [ST]" in e2e.user and 'file path="frontend/src/App.tsx"' in e2e.user


def test_without_a_frontend_there_is_no_st_step(chain: ProjectStore) -> None:
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK], std=SLICE_CODE, light=SLICE_TESTS
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS))
    choice = StackChoice(profile="nestjs-react", options={"frontend": "none"})
    result = run_impl(chain, models.picker(), sandbox, stack=choice)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert [step for _, step, _ in sandbox.calls][-2:] == [IT, SandboxStep.MIGRATION]
    assert ST not in [step for _, step, _ in sandbox.calls]
    assert "frontend/src/App.tsx" not in models.fakes["light"].calls[0].user.split("## File")[-1]
    assert "frontend/src/ui/Field.tsx" not in models.fakes["std"].calls[0].user.split("## File")[-1]


def test_the_e2e_writer_must_cover_every_st_case_in_its_folder(chain: ProjectStore) -> None:
    outside = FileChanges(files=[FileWrite(path="e2e/system.e2e.ts", content="TC-ST-0001")])
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, e2e_tests(), OK],
        std=SLICE_CODE,
        light=[*SLICE_TESTS, e2e_tests(ST_IDS[:2]), outside],
    )
    sandbox = slices_green()
    sandbox.add(*system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.system["e2e_attempts"] == 3
    assert result.system["upgraded"] == ["e2e-writer"]
    assert "TC-ST-0003 has no test named after it" in models.fakes["light"].calls[4].user
    third = models.fakes["strong"].calls[4].user
    assert "e2e/system.e2e.ts: write only e2e/tests/*.ts files" in third


def test_coder_questions_on_st_tests_go_to_the_e2e_writer(chain: ProjectStore) -> None:
    asking = fix().model_copy(
        update={
            "questions": [
                CoderQuestion(test_id="TC-ST-0002", question="The screen says 送信, not 登録?"),
                CoderQuestion(test_id="TC-IT-0001", question="Wrong status?"),
            ]
        }
    )
    corrected = e2e_tests().model_copy(update={"note": "Fixed the button label."})
    keep = FileChanges(note="KEEP: the status is right")
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, asking],
        light=[*SLICE_TESTS, e2e_tests(), keep, keep, corrected],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS[:1], failed=ST_IDS[1:2]))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.system["questions"] == 2
    # the e2e writer saw the app's code before the coder (spec 44 10.19)
    review = models.fakes["light"].calls[4]
    assert "the app is right" in review.user and 'path="backend/src/' in review.user
    calls = models.fakes["light"].calls
    # an IT question goes to the test writer with the brief of the slice that owns it (10.8)
    it_answer = calls[5]
    assert it_answer.tool_name == "submit_answer" and "TC-IT-0001: Wrong status?" in it_answer.user
    assert "## Slice SL-01" in it_answer.user
    answer = calls[6]
    assert answer.tool_name == "submit_answer" and "TC-ST-0002: The screen says" in answer.user
    assert "TC-IT-0001" not in answer.user.split("## Questions of the coder")[1]


def test_the_coder_may_not_change_an_e2e_test(chain: ProjectStore) -> None:
    sneaky = CodeChanges(files=[FileWrite(path="e2e/tests/system.e2e.ts", content="TC-ST-0001")])
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, sneaky, fix()],
        light=[
            *SLICE_TESTS,
            e2e_tests(),
            FileChanges(note="KEEP: right"),
            FileChanges(note="KEEP"),
        ],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS[1:], failed=ST_IDS[:1]))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.system["fix_attempts"] == 2
    assert "the coder may not change tests" in models.fakes["std"].calls[4].user


def test_a_system_step_that_stays_red_escalates_and_resumes_without_the_slices(
    chain: ProjectStore,
) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_max_attempts": 1}))
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    failing = run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1])
    sandbox.add(failing, run(ST, passed=ST_IDS), *green(1, 2, 3), failing, run(ST, passed=ST_IDS))
    first = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert first.status is TeamRunStatus.ESCALATED
    assert first.escalations == ("system: TC-IT-0001 still fail after 1 attempts of the coder",)
    assert first.done == ("SL-01", "SL-02", "SL-03")
    models.fakes["light"] = FakeLLM([e2e_tests()])
    again = FakeSandbox()
    again.add(*system_green())
    second = run_impl(chain, models.picker(), again, resume=Resume(first.run_id))
    assert second.status is TeamRunStatus.DONE, second.escalations
    assert [step for _, step, _ in again.calls] == [
        SandboxStep.TYPECHECK,
        IT,
        ST,
        SandboxStep.MIGRATION,
    ]
    assert models.fakes["light"].calls == []  # the valid ST suite is not rewritten (10.13)
    summary = json.loads((chain.path / "runs" / first.run_id / "team-summary.json").read_text())
    assert summary["status"] == "done"


def test_the_e2e_writer_may_write_a_shared_helper_that_is_not_a_test_file(
    chain: ProjectStore,
) -> None:
    tests = e2e_tests()
    helper = FileWrite(path="e2e/tests/support.ts", content="export const login = () => 1;\n")
    with_helper = tests.model_copy(update={"files": [*tests.files, helper]})
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=SLICE_CODE,
        light=[*SLICE_TESTS, with_helper],
    )
    sandbox = slices_green()
    sandbox.add(*system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.system["e2e_attempts"] == 1
    assert (chain.path / "code" / "workspace" / "e2e" / "tests" / "support.ts").is_file()


def test_a_fix_that_breaks_a_unit_test_is_undone(chain: ProjectStore) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_max_attempts": 1}))
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix("export class Broken {}\n")],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    failing = run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1])
    broken = run(UNIT, passed=ut(1, 2), failed=ut(3))
    sandbox.add(failing, run(ST, passed=ST_IDS), run(SandboxStep.TYPECHECK), run(SandboxStep.LINT))
    sandbox.add(broken)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert not (chain.path / "code" / "workspace" / FIX).exists()


def test_the_reviewer_checks_what_the_system_step_changed(chain: ProjectStore) -> None:
    """Spec 44 10.26: blockers on the system step's diff go back to the coder."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, blocker(FIX, "SEC-07", "widens a guard"), OK, OK],
        std=[*SLICE_CODE, fix(), fix("export class AccountsController { guarded = true }\n")],
        light=[*SLICE_TESTS, e2e_tests(), FileChanges(note="KEEP: the tests are right")],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green(), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    coder = models.fakes["std"].calls[-1]
    assert "The reviewer found these blocking issues" in coder.user
    assert "widens a guard" in coder.user
    assert (
        "export class AccountsController { guarded = true }"
        in (chain.path / "code" / "workspace" / FIX).read_text()
    )


def test_code_that_does_not_compile_at_the_start_goes_to_the_coder_first(
    chain: ProjectStore,
) -> None:
    """Spec 44 10.26: no undo for the type check until the code has compiled once."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox._script[SandboxStep.TYPECHECK].pop()  # the start check fails instead
    named = "backend/src/access/application/slice1.service.ts"
    sandbox.add(
        SandboxResult(
            step=SandboxStep.TYPECHECK,
            exit_code=1,
            stdout=f"{named.removeprefix('backend/')}(3,1): error TS2305: no exported member",
        )
    )
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    brief = models.fakes["std"].calls[3].user
    assert "Step typecheck failed" in brief
    assert "the code does not compile" in brief and f'<file path="{named}"' in brief
    assert "<test_cases>" not in brief  # spec 44 10.27: no failing cases while it does not build
    assert (chain.path / "code" / "workspace" / FIX).exists()


def test_a_fix_that_does_not_compile_is_undone(chain: ProjectStore) -> None:
    """Spec 44 10.26: the workspace stays compilable between attempts."""
    set_config(chain, get_config(chain).model_copy(update={"impl_max_attempts": 1}))
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix("export class Broken {}\n")],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    failing = run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1])
    sandbox.add(failing, run(ST, passed=ST_IDS), run(SandboxStep.TYPECHECK, exit_code=1))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert not (chain.path / "code" / "workspace" / FIX).exists()


def test_the_fix_brief_shows_the_production_code_and_a_small_group(
    chain: ProjectStore,
) -> None:
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, failed=IT_IDS), run(ST, passed=ST_IDS), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    brief = models.fakes["std"].calls[3].user
    assert 'file path="backend/src/' in brief and 'file path="backend/test/it/' in brief
    cases = brief.split("<test_cases>")[1].split("</test_cases>")[0]
    # one test file's cases per attempt (spec 44 10.19), not every failing case
    named = {tc for tc in IT_IDS if tc in cases}
    assert named and named != set(IT_IDS)


def test_the_decisions_in_force_reach_the_fix_brief_and_every_context_is_shown(
    chain: ProjectStore,
) -> None:
    import datetime as dt

    from masterba.models import DecisionRecord
    from masterba.models.enums import DrStatus, DrTrigger
    from masterba.trace_store import add_decision_record

    add_decision_record(
        chain,
        DecisionRecord(
            id="DR-0055",
            date=dt.date(2026, 12, 12),
            trigger=DrTrigger.DESIGN_CHANGE,
            description="Names must be unique.",
            decision="A department name is unique; reject a duplicate.",
            impacted_items=[],
            affected_documents=[],
            status=DrStatus.PROPAGATED,
            approver="Neo",
        ),
    )
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, failed=IT_IDS[:1], passed=IT_IDS[1:]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    brief = models.fakes["std"].calls[3].user
    assert "## Decisions in force" in brief
    assert "DR-0055: A department name is unique" in brief
    # a context that owns no failing case is still shown (spec 44 10.16)
    assert '<surface path="backend/src/order-history/' in brief
    assert "DR-0055: A department name is unique" in models.fakes["std"].calls[0].user


def test_a_failing_st_case_takes_the_slices_reached_through_the_trace_links() -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from masterba.team.impl_system import _owners

    mine = SimpleNamespace(test_ids=["TC-IT-0001"], design_refs=["DOC-DETAIL-1.1"])
    other = SimpleNamespace(test_ids=[], design_refs=["DOC-DETAIL-2.1"])
    ctx = SimpleNamespace(
        architecture=SimpleNamespace(plan=SimpleNamespace(slices=[mine, other])),
        cases={"TC-ST-0001": SimpleNamespace(verifies=["DOC-SRS-1#item.17"])},
        design_lines={},
        # SRS item <- Basic item (realizes) <- Detail item (refines)
        links={"DOC-BASIC-9": ("DOC-SRS-1#item.17",), "DOC-DETAIL-2.1": ("DOC-BASIC-9",)},
    )
    assert _owners(cast(Any, ctx), ["TC-ST-0001"]) == [other]
    assert _owners(cast(Any, ctx), ["TC-IT-0001"]) == [mine]


def test_the_counts_of_the_step_survive_a_resume() -> None:
    from masterba.team.impl_system import SystemStats, system_stats_from

    stats = SystemStats(tried={"IT case: boom": 2}, best=7, no_gain=1, basis="abc")
    again = system_stats_from(stats.as_dict())
    assert (again.tried, again.best, again.no_gain, again.basis) == (stats.tried, 7, 1, "abc")
    # a checkpoint of an older harness holds a field that is gone
    assert system_stats_from({"fix_attempts": 2, "rotation": 7}).fix_attempts == 2


def test_the_unit_cases_not_passing_in_the_latest_results_are_named_first() -> None:
    from types import SimpleNamespace
    from typing import Any, cast

    from masterba.team.impl_system import _unit_red

    ctx = SimpleNamespace(
        results={"TC-UT-0001": {"result": "passed"}, "TC-UT-0002": {"result": "failed"}}
    )
    ids = ["TC-UT-0001", "TC-UT-0002", "TC-UT-0003"]
    assert _unit_red(cast(Any, ctx), ids) == ["TC-UT-0002", "TC-UT-0003"]


def test_the_second_attempt_sees_what_the_first_one_changed(chain: ProjectStore) -> None:
    """Spec 44 10.28: the history of the step is shown to the coder."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix(), fix("export class Second {}\n")],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    red = run(IT, failed=IT_IDS)
    sandbox.add(red, run(ST, passed=ST_IDS), *green(1, 2, 3), red, run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    first, second = (c.user for c in models.fakes["std"].calls[3:5])
    assert "What this step has changed so far" not in first
    assert "What this step has changed so far" in second
    assert "AccountsController" in second.split("What this step has changed so far")[1]


def test_a_fix_that_breaks_a_passing_it_case_is_undone_and_remembered(
    chain: ProjectStore,
) -> None:
    """Spec 44 10.29: no regression of IT or ST, and the next attempt sees the undone change."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix("export class Broke {}\n"), fix("export class Better {}\n")],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3))
    worse = run(IT, passed=IT_IDS[2:], failed=IT_IDS[:2])
    sandbox.add(worse, run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), run(IT, passed=IT_IDS), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    second = models.fakes["std"].calls[4]
    text = second.user + str(second)
    assert IT_IDS[1] in text and "was undone" in text and "Broke" in text


def test_a_finished_run_reopens_its_system_step_and_sweeps_the_access_code(
    chain: ProjectStore,
) -> None:
    """Spec 44 10.32: new review rules reach the code of a run that ended done."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=SLICE_CODE,
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(*system_green())
    first = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert first.status is TeamRunStatus.DONE, first.escalations
    plain = FakeSandbox()
    with pytest.raises(ResumeError, match="only stopped runs resume"):
        run_impl(chain, models.picker(), plain, resume=Resume(first.run_id))
    again = FakeSandbox()
    again.add(run(SandboxStep.TYPECHECK), *system_green())
    second = run_impl(
        chain, models.picker(), again, resume=Resume(first.run_id, reopen_system=True)
    )
    assert second.status is TeamRunStatus.DONE, second.escalations
    assert [step for _, step, _ in again.calls] == [
        SandboxStep.TYPECHECK,
        IT,
        ST,
        SandboxStep.MIGRATION,
    ]
    assert "Access sweep" in models.fakes["strong"].calls[-1].user
    stopped = FakeSandbox()
    with pytest.raises(ResumeError, match="does not exist"):
        run_impl(chain, models.picker(), stopped, resume=Resume("RUN-9999", reopen_system=True))


def test_an_st_suite_with_a_masked_secret_is_written_again(chain: ProjectStore) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_max_attempts": 1}))
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    failing = run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1])
    sandbox.add(failing, run(ST, passed=ST_IDS), *green(1, 2, 3), failing, run(ST, passed=ST_IDS))
    first = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert first.status is TeamRunStatus.ESCALATED
    support = chain.path / "code" / "workspace" / "e2e" / "tests" / "support.ts"
    support.write_text("export const PASSWORD = '⟦SECRET-1⟧';\n", encoding="utf-8")
    commit_paths(chain.root, [support], "code(PRJ-001): a placeholder in a helper")
    models.fakes["light"] = FakeLLM([e2e_tests()])
    again = FakeSandbox()
    again.add(*system_green())
    second = run_impl(chain, models.picker(), again, resume=Resume(first.run_id))
    assert second.status is TeamRunStatus.DONE, second.escalations
    assert len(models.fakes["light"].calls) == 1


def test_the_next_fix_attempt_takes_the_next_cause(chain: ProjectStore) -> None:
    """Spec 47 section 6.1: one cause per attempt, the one tried the fewest times first."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix(), fix("export class Second {}\n")],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    red = causes(IT, {tc: "role missing" if tc > IT_IDS[1] else "date is wrong" for tc in IT_IDS})
    sandbox.add(red, run(ST, passed=ST_IDS), *green(1, 2, 3), red, run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    first, second = (c.user for c in models.fakes["std"].calls[3:5])
    assert "One cause explains 3 failing case(s): role missing" in first
    assert "One cause explains 2 failing case(s): date is wrong" in second
    assert [tc for tc in IT_IDS if tc in shown_cases(first)] == IT_IDS[2:]
    assert [tc for tc in IT_IDS if tc in shown_cases(second)] == IT_IDS[:2]


def test_a_type_error_inside_a_test_file_goes_back_to_the_test_writer(
    chain: ProjectStore,
) -> None:
    base = slice_tests(1)
    changed = [f.model_copy(update={"content": f.content + "\n// typed"}) for f in base.files]
    corrected = base.model_copy(update={"files": changed, "note": "Fixed the type of the helper."})
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests(), corrected],
    )
    sandbox = slices_green()
    failing = run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1])
    typed = SandboxResult(
        step=SandboxStep.TYPECHECK,
        exit_code=1,
        stdout="backend/test/it/slice1.it-spec.ts(3,1): error TS2339: no property 'body'",
    )
    sandbox.add(failing, run(ST, passed=ST_IDS), typed, *green(1, 2, 3)[:1])
    sandbox.add(*green(1, 2, 3)[1:], *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert len(models.fakes["light"].calls) == 5
    assert "fails inside the test files" in models.fakes["light"].calls[4].user


def test_the_moved_clock_reaches_the_coder_and_the_report(chain: ProjectStore) -> None:
    """Spec 45 section 6: the project's clock policy goes to the sandbox, its time to the report."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    moved = "2026-12-18T01:00:00+00:00"
    failing = replace(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), clock=moved)
    sandbox.add(failing, replace(run(ST, passed=ST_IDS), clock=moved))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert {limits.clock.policy for _, _, limits in sandbox.calls} == {"auto"}
    assert {limits.clock.time_zone for _, _, limits in sandbox.calls} == {"Asia/Tokyo"}
    assert result.system["clock"] == moved
    brief = models.fakes["std"].calls[3].user
    assert f"clock started at {moved} (UTC)" in brief


def test_a_skipped_case_is_reported_and_not_given_to_the_coder(chain: ProjectStore) -> None:
    """Spec 45 section 6: a case skipped for a missing key is not a failure to fix."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=SLICE_CODE,
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(
        run(IT, passed=IT_IDS),
        run(ST, passed=ST_IDS[1:], skipped=ST_IDS[:1]),
    )
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.system["fix_attempts"] == 0
    assert result.system["results"][ST_IDS[0]] == "skipped"


def test_a_step_that_runs_out_of_time_is_a_sandbox_problem(chain: ProjectStore) -> None:
    """Spec 45 section 6: no coder and no e2e writer is asked after a timeout."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=SLICE_CODE,
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    sandbox.add(
        run(IT, passed=IT_IDS),
        SandboxResult(step=ST, exit_code=1, timed_out=True, seconds=600.0),
    )
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert any("sandbox was lost" in e and "ran out of time" in e for e in result.escalations)
    assert len(models.fakes["std"].calls) == 3  # the three slices, no fix attempt
    assert len(models.fakes["light"].calls) == 4  # three slices and the e2e writer once


def test_tests_take_test_from_support_base_by_a_rewrite_in_code(chain: ProjectStore) -> None:
    """Spec 45 section 6: no model call is spent on the import of `test`."""
    raw = FileChanges(
        files=[
            FileWrite(
                path="e2e/tests/system.e2e.ts",
                content="import { expect, test, type Page } from '@playwright/test';\n"
                + "\n".join(f"test('{tc} works', async () => {{}});" for tc in ST_IDS),
            )
        ]
    )
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=SLICE_CODE,
        light=[*SLICE_TESTS, raw],
    )
    sandbox = slices_green()
    sandbox.add(*system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    root = chain.path / "code" / "workspace"
    assert (root / "e2e" / "support" / "base.ts").is_file(), list((root / "e2e").iterdir())
    text = (root / "e2e" / "tests" / "system.e2e.ts").read_text()
    assert "import { expect, test } from '../support/base';" in text
    assert "import { type Page } from '@playwright/test';" in text
    assert len(models.fakes["light"].calls) == 4  # three slices and one e2e writer call


def test_the_access_sweep_reads_the_access_code_and_its_blocker_goes_to_the_coder(
    chain: ProjectStore,
) -> None:
    """Spec 44 10.31: a hole in code the system step did not touch is still found."""
    models = Models(
        strong=[
            demo_architecture(),
            OK,
            OK,
            OK,
            blocker("backend/src/access/interface/guard.ts", "SEC-07", "admits a role"),
            OK,
            OK,
        ],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests(), FileChanges(note="KEEP: the tests are right")],
    )
    sandbox = slices_green()
    sandbox.add(*system_green(), *green(1, 2, 3), *system_green())
    run_impl(chain, models.picker(), sandbox, stack=NEST)
    calls = [c.user for c in models.fakes["strong"].calls]
    assert any("Access sweep" in c for c in calls)
    assert "admits a role" in models.fakes["std"].calls[-1].user


def test_a_fix_that_ended_early_is_asked_again_and_proven_by_it_and_st(chain: ProjectStore) -> None:
    """Spec 44 10.33: the step is not done until IT and ST ran on the last fix."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, blocker(FIX, "SEC-07", "widens a guard"), OK, OK],
        std=[*SLICE_CODE, fix("export class Broken {}\n"), fix("export class Guarded {}\n")],
        light=[*SLICE_TESTS, e2e_tests(), FileChanges(note="KEEP: the tests are right")],
    )
    sandbox = slices_green()
    broken = run(UNIT, passed=ut(1, 2), failed=ut(3))
    sandbox.add(*system_green())
    sandbox.add(run(SandboxStep.TYPECHECK), run(SandboxStep.LINT), broken)  # the first fix: undone
    sandbox.add(*green(1, 2, 3), *system_green(), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "Guarded" in (chain.path / "code" / "workspace" / FIX).read_text()
    assert len(models.fakes["std"].calls) == 5


def test_the_sweep_keeps_a_blocker_about_access_whatever_its_checklist() -> None:
    """Spec 44 10.33: a grant rule that lives in the controller is a security matter."""
    from masterba.impl.agents import CodeIssue
    from masterba.team.impl_system import _security

    def issue(checklist: str, message: str, severity: str = "blocking") -> CodeIssue:
        return CodeIssue(checklist_id=checklist, severity=severity, message=message)  # type: ignore[arg-type]

    assert _security(issue("SEC-07", "anything"))
    assert _security(issue("DDD-01", "the role grant rule lives in the controller"))
    assert not _security(issue("DDD-01", "naming of the entity"))
    assert not _security(issue("DDD-01", "the role grant rule", "advisory"))


def test_a_step_that_did_not_pass_and_names_no_case_still_fails(chain: ProjectStore) -> None:
    """Spec 44 10.34: a suite that failed to load must not end the step green."""
    set_config(chain, get_config(chain).model_copy(update={"impl_max_attempts": 1}))
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    broken = run(IT, passed=IT_IDS, exit_code=1)  # every case passed, but the step failed
    sandbox.add(broken, run(ST, passed=ST_IDS), *green(1, 2, 3), broken, run(ST, passed=ST_IDS))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.escalations[0].startswith("system: test_it step still fail after 1 attempts")


def test_a_stop_puts_back_the_last_green_copy_when_the_code_does_not_compile(
    tmp_path: Path,
) -> None:
    """Spec 44 10.34: the checkpoint of a stopped run compiles."""
    (tmp_path / "a.ts").write_text("broken", encoding="utf-8")
    (tmp_path / "new.ts").write_text("new", encoding="utf-8")
    sandbox = FakeSandbox()
    sandbox.add(run(SandboxStep.TYPECHECK, exit_code=2))
    ctx = SimpleNamespace(
        workspace=tmp_path,
        sandbox=sandbox,
        limits=None,
        results={},
        team=SimpleNamespace(
            log=lambda *args: None, run_dir=tmp_path, masker=SimpleNamespace(redact=str)
        ),
    )
    state = _SliceState(before={}, good={"a.ts": "good"})
    note = _restored(ctx, state)  # type: ignore[arg-type]
    assert "last green copy" in note
    assert (tmp_path / "a.ts").read_text(encoding="utf-8") == "good"
    assert not (tmp_path / "new.ts").exists()
    state.good = None
    assert _restored(ctx, state) == ""  # type: ignore[arg-type]


def test_new_versions_of_the_test_specs_do_not_block_a_resume() -> None:
    """Spec 44 10.34: a run writes the test specs itself; the design still counts."""
    from masterba.pipeline.impl import _drifted

    then = {"DOC-DETAIL_DESIGN-0001": 2, "DOC-TEST_IT-0001": 2}
    assert not _drifted(then, {"DOC-DETAIL_DESIGN-0001": 2, "DOC-TEST_IT-0001": 4})
    assert _drifted(then, {"DOC-DETAIL_DESIGN-0001": 3, "DOC-TEST_IT-0001": 2})


def test_a_stopped_run_can_also_reopen_its_system_step(chain: ProjectStore) -> None:
    """Spec 44 10.35: --reopen-system takes a run that ended escalated too."""
    set_config(chain, get_config(chain).model_copy(update={"impl_max_attempts": 1}))
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK, OK, OK],
        std=[*SLICE_CODE, fix()],
        light=[*SLICE_TESTS, e2e_tests()],
    )
    sandbox = slices_green()
    failing = run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1])
    sandbox.add(failing, run(ST, passed=ST_IDS), *green(1, 2, 3), failing, run(ST, passed=ST_IDS))
    first = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert first.status is TeamRunStatus.ESCALATED
    models.fakes["light"] = FakeLLM([e2e_tests()])
    again = FakeSandbox()
    again.add(*system_green())
    second = run_impl(
        chain, models.picker(), again, resume=Resume(first.run_id, reopen_system=True)
    )
    assert second.status is TeamRunStatus.DONE, second.escalations


def test_a_fixed_access_blocker_comes_with_an_it_test_that_must_pass(chain: ProjectStore) -> None:
    """Spec 44 10.36: the test writer adds IT tests; one that fails goes to the coder."""
    new_test = FileChanges(
        files=[
            FileWrite(
                path="backend/test/it/access-rights.it-spec.ts",
                content=f"it('{IT_IDS[0]} a forbidden role gets 403', () => expect(1).toBe(2));\n",
            )
        ]
    )
    models = Models(
        strong=[
            demo_architecture(),
            OK,
            OK,
            OK,
            blocker(FIX, "SEC-07", "widens a guard"),
            OK,
            OK,
            OK,
            OK,
        ],
        std=[*SLICE_CODE, fix(), fix("export class Guarded {}\n"), fix("export class Closed {}\n")],
        light=[*SLICE_TESTS, e2e_tests(), new_test],
    )
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green(), *green(1, 2, 3), *system_green())
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    sandbox.add(*green(1, 2, 3), *system_green(), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert (
        chain.path / "code" / "workspace" / "backend/test/it/access-rights.it-spec.ts"
    ).is_file()
    question = models.fakes["light"].calls[-1].user
    assert "widens a guard" in question and "forbidden role gets 403" in question
    assert "Closed" in (chain.path / "code" / "workspace" / FIX).read_text()


def test_the_digest_holds_the_head_of_each_failed_case_message() -> None:
    from masterba.impl.sandbox import CaseOutcome
    from masterba.models.enums import TestResult
    from masterba.team.impl_system import CASE_DIGEST_CHARS, SystemStats, _case_messages

    def case(name: str, result: TestResult, message: str) -> CaseOutcome:
        return CaseOutcome(
            name=name, classname="st", result=result, message=message, tc_ids=(name[:10],)
        )

    outcome = SandboxResult(
        step=ST,
        exit_code=1,
        cases=(
            case("TC-ST-0001 a", TestResult.FAILED, "strict mode violation:\n  getByLabel('氏名')"),
            case("TC-ST-0002 b", TestResult.PASSED, ""),
            case("TC-ST-0003 c", TestResult.ERROR, "x" * 5000),
            case("TC-ST-0004 d", TestResult.FAILED, ""),
            case("TC-ST-0009 z", TestResult.FAILED, "not wanted"),
        ),
    )
    ids = ["TC-ST-0001", "TC-ST-0002", "TC-ST-0003", "TC-ST-0004"]
    found = _case_messages(outcome, ids)
    assert found["TC-ST-0001"] == "strict mode violation: getByLabel('氏名')"
    assert "TC-ST-0002" not in found and "TC-ST-0009" not in found
    assert len(found["TC-ST-0003"]) == CASE_DIGEST_CHARS
    assert found["TC-ST-0004"] == "(no message in the report)"
    stats = SystemStats(failures=found)
    assert stats.digest(["TC-ST-0004", "TC-ST-0002", "TC-ST-0001"]) == [
        "TC-ST-0004: (no message in the report)",
        "TC-ST-0001: strict mode violation: getByLabel('氏名')",
    ]


def test_an_e2e_test_may_read_only_the_variables_the_stack_names() -> None:
    from masterba.impl.stack import STACKS_DIR, load_profile
    from masterba.team.impl_system import _e2e_problems

    ctx = SimpleNamespace(
        profile=load_profile(STACKS_DIR, "nestjs-react"), workspace=Path("/nonexistent-workspace")
    )
    path = "e2e/tests/staff.e2e.ts"

    def refused(text: str) -> list[str]:
        return _e2e_problems(ctx, FileChanges(files=[FileWrite(path=path, content=text)]))  # type: ignore[arg-type]

    ok = "const id = process.env.ADMIN_LOGIN_ID ?? 'admin'; process.env['APP_URL']"
    assert refused(ok) == []
    problems = refused("signIn(process.env.EMPLOYEE_LOGIN_ID, process.env['HR_PASSWORD'])")
    assert len(problems) == 1
    assert "EMPLOYEE_LOGIN_ID, HR_PASSWORD" in problems[0]
    assert "ADMIN_LOGIN_ID" in problems[0]


def test_a_text_upload_buffer_is_rewritten_and_a_uint8array_is_refused(tmp_path: Path) -> None:
    from masterba.impl.stack import STACKS_DIR, load_profile
    from masterba.team.impl_system import _e2e_problems, use_buffer_uploads

    profile = load_profile(STACKS_DIR, "nestjs-react")
    root = tmp_path / profile.workspace.e2e_root
    root.mkdir(parents=True)
    file = root / "csv.e2e.ts"
    file.write_text(
        "await page.setInputFiles('x', { name: 'a.csv', mimeType: 'text/csv', "
        "buffer: new TextEncoder().encode(content) });\n",
        encoding="utf-8",
    )
    ctx = SimpleNamespace(profile=profile, workspace=tmp_path)
    assert use_buffer_uploads(ctx) == [f"{profile.workspace.e2e_root}/csv.e2e.ts"]  # type: ignore[arg-type]
    assert "buffer: Buffer.from(content, 'utf8')" in file.read_text(encoding="utf-8")
    bad = FileChanges(
        files=[
            FileWrite(
                path=f"{profile.workspace.e2e_root}/x.e2e.ts",
                content="setInputFiles({ buffer: new Uint8Array([1]) })",
            )
        ]
    )
    problems = _e2e_problems(ctx, bad)  # type: ignore[arg-type]
    assert any("Buffer.from" in p for p in problems)


def test_the_contract_gate_sweeps_files_nobody_touched(tmp_path: Path) -> None:
    from masterba.impl.stack import STACKS_DIR, load_profile
    from masterba.team.impl_system import _contract_problems

    profile = load_profile(STACKS_DIR, "nestjs-react")
    controller = tmp_path / "backend/src/staff/interface/staff.controller.ts"
    controller.parent.mkdir(parents=True)
    controller.write_text("interface R { user?: { userId?: unknown } }\n", encoding="utf-8")
    ctx = SimpleNamespace(profile=profile, workspace=tmp_path)
    assert _contract_problems(ctx)  # type: ignore[arg-type]


def test_the_e2e_writer_prompt_asks_for_data_that_meets_the_input_rules() -> None:
    from masterba.impl.agents import PROMPTS

    text = (PROMPTS / "impl-e2e-writer.md").read_text(encoding="utf-8")
    assert "satisfy the" in text and "input rules of the design" in text


def test_a_secret_already_in_the_file_comes_back_when_the_file_is_written(tmp_path: Path) -> None:
    from masterba.guard import Masker

    masker = Masker()
    shown = masker.mask(
        "const PASSWORD = 'Sup3rS3cretPassw0rd!xyz'; password: 'Sup3rS3cretPassw0rd!xyz'"
    )
    token = next(t for t in shown.split("'") if t.startswith("⟦SECRET"))
    source = "const PASSWORD = 'Sup3rS3cretPassw0rd!xyz';"
    back = masker.restore_secrets(f"const PASSWORD = '{token}';", source)
    assert back == source
    # a file that does not hold the value keeps the token (10.14 then refuses it)
    assert masker.restore_secrets(f"x = '{token}'", "const OTHER = 1;") == f"x = '{token}'"


def test_the_written_answer_gets_its_own_secret_back_and_no_other_file_does(tmp_path: Path) -> None:
    from masterba.guard import Masker
    from masterba.team.impl_loop import _restore_written_secrets

    masker = Masker()
    text = "const PASSWORD = 'Sup3rS3cretPassw0rd!xyz';\n"
    token = next(t for t in masker.mask(text).split("'") if t.startswith("⟦SECRET"))
    (tmp_path / "support.ts").write_text(text, encoding="utf-8")
    ctx = SimpleNamespace(team=SimpleNamespace(masker=masker), workspace=tmp_path)
    answer = FileChanges(
        files=[
            FileWrite(path="support.ts", content=f"const PASSWORD = '{token}';\n// kept\n"),
            FileWrite(path="other.ts", content=f"const P = '{token}';\n"),
        ]
    )
    out = _restore_written_secrets(ctx, answer)  # type: ignore[arg-type]
    assert "Sup3rS3cretPassw0rd!xyz" in out.files[0].content and "⟦" not in out.files[0].content
    assert token in out.files[1].content


def test_an_e2e_test_may_read_a_login_key_the_application_reads(tmp_path: Path) -> None:
    from masterba.impl.stack import STACKS_DIR, load_profile
    from masterba.team.impl_system import _e2e_problems

    (tmp_path / "backend").mkdir()
    (tmp_path / "backend/seed.ts").write_text("process.env.EMPLOYEE_LOGIN_ID")
    ctx = SimpleNamespace(profile=load_profile(STACKS_DIR, "nestjs-react"), workspace=tmp_path)
    changes = FileChanges(
        files=[FileWrite(path="e2e/tests/a.e2e.ts", content="process.env.EMPLOYEE_LOGIN_ID")]
    )
    assert _e2e_problems(ctx, changes) == []  # type: ignore[arg-type]


def test_a_suite_with_a_call_to_a_missing_route_is_found_in_the_workspace(tmp_path: Path) -> None:
    from masterba.impl.stack import STACKS_DIR, load_profile
    from masterba.team.impl_system import _existing_route_problems

    profile = load_profile(STACKS_DIR, "nestjs-react")
    controller = tmp_path / "backend/src/x/interface/c.controller.ts"
    controller.parent.mkdir(parents=True)
    controller.write_text("@Controller('employees')\nclass C {\n @Get()\n list() {}\n}\n")
    spec = tmp_path / profile.workspace.e2e_root / "support.ts"
    spec.parent.mkdir(parents=True)
    spec.write_text("await api(t, 'POST', '/auth/users', {});")
    ctx = SimpleNamespace(profile=profile, workspace=tmp_path)
    problems = _existing_route_problems(ctx)  # type: ignore[arg-type]
    assert len(problems) == 1 and "/auth/users" in problems[0]
