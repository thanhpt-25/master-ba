"""IT and ST as soon as their slices are done, and the first path (spec 47 section 5)."""

import json
from collections.abc import Sequence

import pytest

from implhelpers import (
    BASIC,
    IT_IDS,
    OK,
    SLICE_TESTS,
    ST_IDS,
    Scout,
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
    ArchitectDraft,
    CodeChanges,
    CoderQuestion,
    FileChanges,
    FilePicks,
    FileWrite,
)
from masterba.impl.architecture import (
    Architecture,
    apply_split,
    assign_architecture,
    path_first,
    with_first_path,
)
from masterba.impl.changes import read_slice_plan
from masterba.impl.report import get_report
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.impl.stops import reason_of, stop_class
from masterba.llm import LLMError
from masterba.models import TestSpecContent
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.pipeline.impl import ImplResult
from masterba.team import impl_early
from masterba.team.impl_briefs import SMOKE_ID
from masterba.team.impl_context import ImplContext
from masterba.team.impl_loop import _Stop
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_change import change_password_reset, new_version, propagated_dr
from pipeline.test_impl_pipeline import NEST, UNIT, Models, happy_models
from pipeline.test_impl_system import causes

IT, ST = SandboxStep.TEST_IT, SandboxStep.TEST_ST
SCREEN = f"{BASIC}#item.1"
READY_IT = ("TC-IT-0001", "TC-IT-0002", "TC-IT-0004")  # what SL-01 makes ready


def with_screen(position: int = 1, first_path: list[int] | None = None) -> ArchitectDraft:
    """The demo plan with the login screen in the slice at `position`."""
    draft = demo_architecture()
    slices = list(draft.slices)
    refs = [*slices[position - 1].design_refs, SCREEN]
    slices[position - 1] = slices[position - 1].model_copy(update={"design_refs": refs})
    return draft.model_copy(
        update={
            "slices": slices,
            "left_out": [x for x in draft.left_out if x.ref != SCREEN],
            "first_path": first_path or [],
        }
    )


def ordered(draft: ArchitectDraft, screens: list[str]) -> Architecture:
    architecture, errors = assign_architecture(draft)
    assert architecture is not None, errors
    return path_first(architecture, draft.first_path, screens)


# --- the plan (section 5.1)


def test_the_path_and_what_it_depends_on_come_first() -> None:
    plan = ordered(with_screen(3, [3]), [SCREEN]).plan
    assert [s.title for s in plan.slices] == ["Order history", "Sign in", "Password reset"]
    assert [s.id for s in plan.slices] == ["SL-01", "SL-02", "SL-03"]
    assert plan.slices[2].depends_on == ["SL-02"] and plan.first_path == ["SL-01"]


def test_a_path_without_a_screen_gets_the_first_slice_that_has_one() -> None:
    plan = ordered(with_screen(3, [2, 9]), [SCREEN]).plan  # position 9 does not exist
    assert plan.first_path == ["SL-01", "SL-02", "SL-03"]
    assert ordered(with_screen(1), [SCREEN]).plan.first_path == ["SL-01"]


def test_a_plan_without_a_screen_stays_as_it_is() -> None:
    plan = ordered(demo_architecture().model_copy(update={"first_path": [3]}), [SCREEN]).plan
    assert plan.first_path == [] and [s.title for s in plan.slices][0] == "Sign in"


def test_a_plan_from_before_the_first_path_gets_one() -> None:
    """RUN-0025: its plan was older than section 5, so no smoke case ever ran."""
    plan = ordered(with_screen(2), []).plan
    assert plan.first_path == []
    opened = with_first_path(plan, [SCREEN])
    assert opened.first_path == ["SL-01", "SL-02"] and opened.slices == plan.slices
    assert with_first_path(opened, []) == opened and with_first_path(plan, []) == plan


def test_a_split_slice_stays_on_the_path() -> None:
    from masterba.impl.agents import SlicePart, SliceSplit

    plan = ordered(with_screen(1), [SCREEN]).plan
    refs, tests = plan.slices[0].design_refs, SLICE_TESTS[1]
    parts = [
        SlicePart(title="A", design_refs=refs, test_ids=tests[:3]),
        SlicePart(title="B", design_refs=refs, test_ids=tests[3:]),
    ]
    split, errors = apply_split(plan, "SL-01", SliceSplit(parts=parts, rationale="Smaller."))
    assert split is not None, errors
    assert split.first_path == ["SL-04", "SL-05"]


# --- IT cases with their slice (section 5.2)


def failing_it(*ids: str) -> SandboxResult:
    return run(IT, passed=[tc for tc in READY_IT if tc not in ids], failed=ids)


def early_it(chain: ProjectStore, *probes: SandboxResult, fixes: int) -> tuple[Models, ImplResult]:
    """The demo run; the first slice needs `fixes` more turns of the coder."""
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[*[code_for(1)] * (1 + fixes), code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1) * (1 + fixes))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    sandbox.add_probe(*probes)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert sandbox.probes[0] == (IT, READY_IT)
    assert (IT, ("TC-IT-0005",)) in sandbox.probes  # each case once its own slice is done
    return models, result


def test_a_failing_it_case_is_fixed_with_the_brief_of_its_slice(chain: ProjectStore) -> None:
    models, result = early_it(chain, failing_it("TC-IT-0002"), run(IT, passed=READY_IT), fixes=1)
    fix = models.fakes["std"].calls[1].user
    assert "TC-IT-0002" in fix and "do not pass in the test_it step" in fix
    assert "SL-01" in fix and result.stats["SL-01"]["advisories"] == []
    rows = [
        json.loads(line)
        for line in (chain.path / "runs" / result.run_id / "calls.jsonl").read_text().splitlines()
    ]
    assert [r["role"] for r in rows if r["stage"] == "early"] == ["file-scout", "coder"]
    assert {(c.by, c.name) for c in get_report(chain).calls} >= {("stage", "early")}


def test_a_case_that_still_fails_is_left_to_the_system_step(chain: ProjectStore) -> None:
    """Spec 54: a turn of the coder that leaves the same cause ends the fixes."""
    _, result = early_it(chain, *[failing_it("TC-IT-0002")] * 2, fixes=1)
    assert result.stats["SL-01"]["advisories"] == ["left to the system step: TC-IT-0002"]
    log = sorted((chain.path / "runs" / result.run_id / "transcripts").glob("*early-no-gain*"))
    assert len(log) == 1 and "SL-01" in log[0].read_text()


def it_failing(message: str) -> SandboxResult:
    passed = [tc for tc in READY_IT if tc != "TC-IT-0002"]
    return causes(IT, {"TC-IT-0002": message}, passed=passed)


def test_a_fix_that_changes_the_cause_gets_the_next_turn(chain: ProjectStore) -> None:
    """Spec 54: another message after a turn is progress, so the next turn is paid as before."""
    first, second = it_failing("expected 200, got 500"), it_failing("expected 200, got 403")
    _, result = early_it(chain, first, second, second, fixes=2)
    assert result.stats["SL-01"]["advisories"] == ["left to the system step: TC-IT-0002"]


def test_a_fix_that_changes_the_cause_and_then_passes(chain: ProjectStore) -> None:
    first, second = it_failing("expected 200, got 500"), it_failing("expected 200, got 403")
    _, result = early_it(chain, first, second, run(IT, passed=READY_IT), fixes=2)
    assert result.stats["SL-01"]["advisories"] == []


@pytest.mark.usefixtures("count_upgrades")
def test_a_fix_that_breaks_the_slice_is_undone(chain: ProjectStore) -> None:
    broken = CodeChanges(
        files=[
            FileWrite(
                path="backend/src/access/application/slice1.service.ts",
                content="// @trace DOC-DETAIL_DESIGN-0001#item.1\nexport class Broken {}\n",
            )
        ]
    )
    models = happy_models()
    models.fakes["std"].responses = [
        code_for(1),
        *[broken] * 2,
        code_for(2),
        code_for(3, "order-history"),
    ]
    models.fakes["strong"].responses = [
        demo_architecture(),
        *[broken] * 2,
        OK,
        OK,
        OK,
        OK,
    ]
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    for _ in range(4):
        sandbox.add(run(SandboxStep.TYPECHECK), run(SandboxStep.LINT), run(UNIT, failed=ut(1)))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    sandbox.add_probe(failing_it("TC-IT-0002"))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    service = chain.path / "code/workspace/backend/src/access/application/slice1.service.ts"
    assert "Broken" not in service.read_text()


def test_a_review_that_changes_the_code_runs_the_cases_again(chain: ProjectStore) -> None:
    changed = code_for(1)
    changed = changed.model_copy(
        update={
            "files": [
                f.model_copy(update={"content": f.content + "// reviewed\n"}) for f in changed.files
            ]
        }
    )
    models = happy_models()
    path = changed.files[0].path
    models.fakes["strong"].responses = [demo_architecture(), blocker(path), OK, OK, OK, OK]
    models.fakes["std"].responses = [
        code_for(1),
        changed,
        code_for(2),
        code_for(3, "order-history"),
    ]
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1) * 2)
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    sandbox.add_probe(run(IT, passed=READY_IT), failing_it("TC-IT-0001"))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert sandbox.probes[:2] == [(IT, READY_IT)] * 2
    assert (
        "left to the system step after the review: TC-IT-0001"  # type: ignore[operator]
        in (result.stats["SL-01"]["advisories"])
    )


def test_the_scout_picks_the_files_of_a_failing_it_case(chain: ProjectStore) -> None:
    """Spec 47 section 6.5: the coder gets them before its first call, and need not ask."""
    models, sandbox = happy_models(), FakeSandbox()
    main = "backend/src/main.ts"
    models.fakes["scout"] = Scout(FilePicks(files=["backend/src/nowhere.ts", main]))
    models.fakes["std"].responses = [code_for(1), *models.fakes["std"].responses]
    sandbox.add_probe(failing_it("TC-IT-0002"), run(IT, passed=READY_IT))
    sandbox.add(run(UNIT, failed=ut(1)), *green(1), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = models.fakes["scout"].calls[0].user
    assert "TC-IT-0002" in asked and "main.ts" in asked and "<file path" not in asked
    first, fix = (c.user for c in models.fakes["std"].calls[:2])
    assert f'<file path="{main}">' not in first and f'<file path="{main}">' in fix
    assert "nowhere.ts" not in fix


def test_the_scout_of_the_test_writer_picks_tests_with_their_helpers(chain: ProjectStore) -> None:
    """RUN-0005 SL-16 to SL-18: it picked production files, and the test writer asked again."""
    models, sandbox = happy_models(), FakeSandbox()
    first = slice_tests(1)
    helper = "backend/test/unit/access/in-memory.ts"
    spec = first.files[0]
    text = 'import { users } from "./in-memory";\n' + spec.content
    files = [spec.model_copy(update={"content": text}), first.files[1]]
    files.append(FileWrite(path=helper, content="export const users = [];\n"))
    light = models.fakes["light"]
    light.responses = [first.model_copy(update={"files": files}), *light.responses[1:]]
    models.fakes["scout"] = Scout(FilePicks(files=[spec.path]))
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    briefs = [c.user for c in models.fakes["scout"].calls]
    assert "The developer writes the **tests**" in briefs[0]
    assert "The developer writes the **tests**" not in briefs[1]  # the coder's
    asked = models.fakes["light"].calls[1].user
    assert f'<file path="{spec.path}">' in asked and f'<file path="{helper}">' in asked


@pytest.mark.usefixtures("count_upgrades")
def test_the_early_cases_have_questions_of_their_own(chain: ProjectStore) -> None:
    """RUN-0005 SL-14: the test signed in with the wrong account and nobody was told."""

    def asks(text: str) -> CodeChanges:
        question = CoderQuestion(test_id="TC-IT-0002", question=text)
        return code_for(1).model_copy(update={"questions": [question]})

    fixed = slice_tests(1)
    fixed = fixed.model_copy(
        update={
            "files": [
                f.model_copy(update={"content": f.content + "\n// the first administrator\n"})
                for f in fixed.files
            ]
        }
    )
    models = Models(
        strong=[demo_architecture(), code_for(1), OK, OK, OK, OK],
        std=[
            asks("One?"),
            asks("Two?"),
            asks("Wrong account."),
            code_for(2),
            code_for(3, "order-history"),
        ],
        light=[
            slice_tests(1),
            KEEP,
            KEEP,
            fixed,
            slice_tests(2),
            slice_tests(3, "order-history"),
            e2e_tests(),
        ],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)))
    sandbox.add(*[*green(1)[:2], run(UNIT, failed=ut(1))] * 2, *green(1) * 2)
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    sandbox.add_probe(failing_it("TC-IT-0002"), run(IT, passed=READY_IT))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "Wrong account." in models.fakes["light"].calls[3].user
    assert result.stats["SL-01"]["questions"] == 3
    assert result.stats["SL-01"]["advisories"] == []


def test_a_stop_in_the_review_keeps_the_correction(chain: ProjectStore) -> None:
    """RUN-0005 SL-14: what the review had repaired was thrown away by the stop."""
    better = code_for(1)
    better = better.model_copy(
        update={
            "files": [
                f.model_copy(update={"content": f.content + "// outside the transaction\n"})
                for f in better.files
            ]
        }
    )
    path = better.files[0].path
    models = Models(
        strong=[demo_architecture(), blocker(path), LLMError("unreachable")],
        std=[code_for(1), better],
        light=[slice_tests(1)],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1) * 2)
    with pytest.raises(LLMError):
        run_impl(chain, models.picker(), sandbox, stack=NEST)
    code = next(chain.path.rglob("slice1.service.ts"))
    assert "outside the transaction" in code.read_text(encoding="utf-8")


def test_a_green_slice_survives_a_stop_for_the_budget(chain: ProjectStore) -> None:
    """RUN-0025: a slice that was green when the budget ran out was paid for twice."""
    config = get_config(chain)
    set_config(chain, config.model_copy(update={"impl_token_budget": 550}))
    models, sandbox = happy_models(), FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    stopped = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert stopped.status is TeamRunStatus.ESCALATED and stopped.done == ()
    assert "token budget" in stopped.escalations[0]
    assert len(models.fakes["std"].calls) == 1

    set_config(chain, config)
    rest = Models(
        strong=[OK, OK, OK, OK],
        std=[code_for(2), code_for(3, "order-history")],
        light=[slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    again = FakeSandbox()
    again.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    again.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, rest.picker(), again, resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert sorted(result.done) == ["SL-01", "SL-02", "SL-03"]
    # the reviewer still sees what the slice changed
    assert "slice1.service.ts" in rest.fakes["strong"].calls[0].user


# --- the smoke case and the ST cases (sections 5.3 and 5.4)


def smoke(mark: str = "") -> FileChanges:
    return FileChanges(
        files=[
            FileWrite(
                path="e2e/tests/smoke.e2e.ts",
                content=f"test('{SMOKE_ID} signs in', async () => {{}});{mark}\n",
            )
        ]
    )


def st_file(name: str, *ids: str) -> FileChanges:
    body = "\n".join(f"test('{tc} works', async () => {{}});" for tc in ids)
    return FileChanges(files=[FileWrite(path=f"e2e/tests/{name}.e2e.ts", content=body)])


def screen_sandbox(first: int = 1) -> FakeSandbox:
    """Green from slice `first` on; the last ST run holds the smoke case too."""
    sandbox = FakeSandbox()
    for n in range(first, 4):
        before = range(1, n)
        sandbox.add(run(UNIT, passed=ut(*before), failed=ut(n)), *green(*before, n))
    sandbox.add(*[run(SandboxStep.TYPECHECK)] * 5)
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=[*ST_IDS, SMOKE_ID]))
    return sandbox


KEEP = FileChanges(files=[], note="KEEP: the login route answers 500; fix auth.controller.ts")


def test_the_smoke_case_runs_before_the_next_slice_and_st_cases_with_theirs(
    chain: ProjectStore,
) -> None:
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        st_file("signin", "TC-ST-0001"),
        slice_tests(2),
        st_file("reset", "TC-ST-0002"),
        slice_tests(3, "order-history"),
        st_file("orders", "TC-ST-0004"),
        st_file("rest", "TC-ST-0003"),
    ]
    sandbox = screen_sandbox()
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = [ids for step, ids in sandbox.probes if step is ST]
    assert asked == [(SMOKE_ID,), ("TC-ST-0001",), ("TC-ST-0002",), ("TC-ST-0004",)]
    briefs = [c.user for c in models.fakes["light"].calls]
    assert "## Smoke case" in briefs[1] and "## Smoke case" not in briefs[2]
    assert "TC-ST-0002" not in briefs[2].split("</test_cases>")[0]
    first, second = (c.user for c in models.fakes["std"].calls[:2])
    assert "## Screens to build" in first and "## Screens to build" not in second
    plan = read_slice_plan(chain)
    assert plan is not None and plan.first_path == ["SL-01"]
    report = get_report(chain)
    assert all(c.test_id != SMOKE_ID for c in report.cases)
    assert SMOKE_ID not in str(result.system["results"])
    assert report.totals["ST"]["passed"] == len(ST_IDS)


def later(*ids: str, slice_id: str = "SL-03") -> FileChanges:
    return FileChanges(files=[], note="needs an order", later=dict.fromkeys(ids, slice_id))


def test_a_case_waits_for_the_slice_that_builds_its_data(chain: ProjectStore) -> None:
    """Spec 47 5.6: no test, no run and no fix before SL-03; then it runs with the case of SL-03."""
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        st_file("signin", "TC-ST-0001"),
        slice_tests(2),
        later("TC-ST-0002", slice_id="SL-01"),  # it is built already: sent back
        later("TC-ST-0002"),
        slice_tests(3, "order-history"),
        st_file("orders", "TC-ST-0002", "TC-ST-0004"),
        st_file("rest", "TC-ST-0003"),
    ]
    sandbox = screen_sandbox()
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = [ids for step, ids in sandbox.probes if step is ST]
    assert asked == [(SMOKE_ID,), ("TC-ST-0001",), ("TC-ST-0002", "TC-ST-0004")]
    briefs = [c.user for c in models.fakes["light"].calls]
    assert "not built yet" not in briefs[1]  # the smoke case cannot wait
    open_slices = briefs[4].split("## Slices that are not built yet")[1].split("##")[0]
    assert "- SL-03 " in open_slices and "- SL-02 " not in open_slices
    assert "TC-ST-0002 waits for SL-01" in briefs[5]
    assert "TC-ST-0002 waits for SL-03" in str(result.stats["SL-02"]["advisories"])
    assert "not built yet" not in briefs[8]  # the system step


def test_a_manual_case_leaves_the_early_step_and_the_system_step(chain: ProjectStore) -> None:
    """Spec 47 section 4: TC-ST-0036 of RUN-0034, found by the writer while a slice is done."""

    def edit(content: TestSpecContent) -> TestSpecContent:
        old = {"precondition": "導入前に登録済みの利用者がある。"}
        items = [
            c.model_copy(update=old) if c.test_id == "TC-ST-0002" else c for c in content.items
        ]
        return content.model_copy(update={"items": items})

    new_version(chain, "DOC-TEST_ST-0001", edit)
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        st_file("signin", "TC-ST-0001"),
        slice_tests(2),
        FileChanges(manual={"TC-ST-0002": "画面から作成できない"}),
        slice_tests(3, "order-history"),
        st_file("orders", "TC-ST-0004"),
        st_file("rest", "TC-ST-0003"),
    ]
    sandbox = screen_sandbox()
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = [ids for step, ids in sandbox.probes if step is ST]
    assert asked == [(SMOKE_ID,), ("TC-ST-0001",), ("TC-ST-0004",)]
    assert "TC-ST-0002" not in str(result.stats["SL-02"]["advisories"])
    row = next(c for c in get_report(chain).cases if c.test_id == "TC-ST-0002")
    assert row.result == "manual"


def test_a_waiting_case_survives_a_stop_in_the_early_step(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RUN-0005 SL-15: the resume went straight to the review and forgot TC-ST-0028."""
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        st_file("signin", "TC-ST-0001"),
        slice_tests(2),
        later("TC-ST-0002"),
        slice_tests(3, "order-history"),
    ]
    write = impl_early._write

    def stops(ctx: ImplContext, work: impl_early._Work, ids: Sequence[str]) -> None:
        if work.item.id == "SL-03":
            raise _Stop("token budget exhausted")
        write(ctx, work, ids)

    with monkeypatch.context() as patch:
        patch.setattr(impl_early, "_write", stops)
        stopped = run_impl(chain, models.picker(), screen_sandbox(), stack=NEST)
    assert stopped.status is TeamRunStatus.ESCALATED and len(stopped.done) == 2
    rest = Models(
        strong=[OK] * 3,
        std=[],
        light=[st_file("orders", "TC-ST-0002", "TC-ST-0004"), st_file("rest", "TC-ST-0003")],
    )
    sandbox = FakeSandbox()
    sandbox.add(*[run(SandboxStep.TYPECHECK)] * 5)
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=[*ST_IDS, SMOKE_ID]))
    result = run_impl(chain, rest.picker(), sandbox, resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = [ids for step, ids in sandbox.probes if step is ST]
    assert asked == [("TC-ST-0002", "TC-ST-0004")]


def test_a_question_of_the_coder_on_an_st_case_goes_to_the_e2e_writer(chain: ProjectStore) -> None:
    """Spec 47 5.6: the test writer may not change an end-to-end test."""
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    question = CoderQuestion(test_id="TC-ST-0002", question="Can it wait for the orders?")
    models.fakes["std"].responses = [
        code_for(1),
        code_for(2),
        code_for(2).model_copy(update={"questions": [question]}),
        code_for(3, "order-history"),
    ]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        st_file("signin", "TC-ST-0001"),
        slice_tests(2),
        st_file("reset", "TC-ST-0002"),
        KEEP,
        later("TC-ST-0002"),
        slice_tests(3, "order-history"),
        st_file("orders", "TC-ST-0002", "TC-ST-0004"),
        st_file("rest", "TC-ST-0003"),
    ]
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(*[run(SandboxStep.TYPECHECK)] * 5)
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=[*ST_IDS, SMOKE_ID]))
    sandbox.add_probe(
        run(IT, passed=READY_IT),
        run(ST, passed=[SMOKE_ID]),
        run(ST, passed=["TC-ST-0001"]),
        run(IT, passed=["TC-IT-0003"]),
        causes(ST, {"TC-ST-0002": "it needs an order"}),
    )
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    answer = models.fakes["light"].calls[6]
    assert "Can it wait for the orders?" in answer.user and "end-to-end" in answer.system
    asked = [ids for step, ids in sandbox.probes if step is ST]
    assert asked[2:] == [("TC-ST-0002",), ("TC-ST-0002", "TC-ST-0004")]


def path_run(chain: ProjectStore, light: list[object], *probes: SandboxResult) -> ImplResult:
    """A run whose first path has a sign-in fault."""
    models = Models(
        strong=[with_screen(), OK, code_for(1), code_for(1)],
        std=[code_for(1)] * 4,
        light=[slice_tests(1), smoke(), *light],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1) * 4)
    sandbox.add(*[run(SandboxStep.TYPECHECK)] * 2)
    sandbox.add_probe(*probes)
    return run_impl(chain, models.picker(), sandbox, stack=NEST)


@pytest.mark.parametrize(
    ("message", "reason", "kind"),
    [
        ("Internal server error on POST /auth/login", "no_progress", "code"),
        ("Invalid credentials", "no_progress", "code"),
        ("この操作を行う権限がありません", "no_progress", "design"),
    ],
)
def test_a_sign_in_fault_stops_the_run_at_the_first_path(
    chain: ProjectStore, message: str, reason: str, kind: str
) -> None:
    broken = causes(ST, {SMOKE_ID: message})
    result = path_run(chain, [KEEP] * 6, *[broken] * 4)
    assert result.status is TeamRunStatus.ESCALATED and result.done == ("SL-01",)
    [stop] = result.escalations
    assert stop.startswith("first path: ") and message in stop
    assert (reason_of(stop), stop_class(stop)) == (reason, kind)
    workspace = chain.path / "code/workspace"
    assert (workspace / "e2e/tests/smoke.e2e.ts").is_file()  # the tests stay for the resume


def test_a_setting_without_a_value_ends_the_fixes_after_one(chain: ProjectStore) -> None:
    """Spec 47 6.15: no turn of the e2e writer, one of the coder, and the stop names it."""
    code = code_for(1)
    needs = [
        f.model_copy(
            update={"content": f.content + "\nexport const mode = process.env.APP_MODE;\n"}
        )
        if "/infrastructure/" in f.path or n == 0
        else f
        for n, f in enumerate(code.files)
    ]
    models = Models(
        strong=[with_screen(), *[OK] * 3],
        std=[code.model_copy(update={"files": needs})] * 4,
        light=[slice_tests(1), smoke()],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1) * 4)
    sandbox.add(*[run(SandboxStep.TYPECHECK)] * 2)
    sandbox.add_probe(*[causes(ST, {SMOKE_ID: "missing setting: APP_MODE"})] * 4)
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    [stop] = result.escalations
    assert stop.startswith("first path: ") and "without a value for APP_MODE" in stop
    assert len([1 for step, _ in sandbox.probes if step is ST]) == 2
    assert len(models.fakes["light"].calls) == 2 and len(models.fakes["std"].calls) == 2
    assert ".env.example" in models.fakes["std"].calls[1].user


def test_a_resume_runs_the_smoke_case_before_any_other_slice(chain: ProjectStore) -> None:
    broken = causes(ST, {SMOKE_ID: "Internal server error"})
    stopped = path_run(chain, [KEEP] * 6, *[broken] * 4)
    models = Models(
        strong=[OK, OK, OK],
        std=[code_for(2), code_for(3, "order-history")],
        light=[
            st_file("signin", "TC-ST-0001"),
            slice_tests(2),
            st_file("reset", "TC-ST-0002"),
            slice_tests(3, "order-history"),
            st_file("orders", "TC-ST-0004"),
            st_file("rest", "TC-ST-0003"),
        ],
    )
    sandbox = screen_sandbox(first=2)
    result = run_impl(chain, models.picker(), sandbox, resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert sandbox.probes[0] == (ST, (SMOKE_ID,))


def test_the_e2e_writer_corrects_its_own_test_without_the_coder(chain: ProjectStore) -> None:
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        smoke("// the title is メニュー"),
        st_file("signin", "TC-ST-0001"),
        slice_tests(2),
        st_file("reset", "TC-ST-0002"),
        slice_tests(3, "order-history"),
        st_file("orders", "TC-ST-0004"),
        st_file("rest", "TC-ST-0003"),
    ]
    sandbox = screen_sandbox()
    sandbox.add_probe(causes(ST, {SMOKE_ID: "strict mode violation"}), run(ST, passed=[SMOKE_ID]))
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert len(models.fakes["std"].calls) == 3
    assert [i for s, i in sandbox.probes if s is ST][:2] == [(SMOKE_ID,)] * 2


def test_when_all_is_built_only_the_smoke_case_runs_early_and_a_dr_runs_it_again(
    chain: ProjectStore,
) -> None:
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(1, [1, 2, 3]), *[OK] * 4]
    models.fakes["light"].responses = [
        slice_tests(1),
        slice_tests(2),
        slice_tests(3, "order-history"),
        smoke(),
        st_file("rest", *ST_IDS),
    ]
    sandbox = screen_sandbox()
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert [ids for step, ids in sandbox.probes if step is ST] == [(SMOKE_ID,)]
    brief = models.fakes["light"].calls[3].user
    seeder = "backend/src/identity/interface/admin-seeder.ts"
    assert "correct\nit there" in brief and f'<file path="{seeder}">' in brief

    change_password_reset(chain)
    propagated_dr(chain)
    again = Models(strong=[OK, OK], std=[code_for(2)], light=[slice_tests(2)])
    rerun = FakeSandbox()
    rerun.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3))
    rerun.add(run(IT, passed=IT_IDS), run(ST, passed=[*ST_IDS, SMOKE_ID]))
    result = run_impl(chain, again.picker(), rerun, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert (ST, (SMOKE_ID,)) in rerun.probes


def test_an_it_case_named_only_in_a_unit_test_is_sent_back(chain: ProjectStore) -> None:
    """RUN-0025: a screen's unit test carried the id, and no integration test ever ran."""
    unit, it = slice_tests(1).files
    moved = FileWrite(path=unit.path.replace("slice1", "screen1"), content=it.content)
    models = happy_models()
    light = models.fakes["light"].responses
    models.fakes["light"].responses = [FileChanges(files=[unit, moved]), *light]
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    back = models.fakes["light"].calls[1].user
    assert "TC-IT-0002 is an integration case" in back


# --- the end-to-end writer reads before it writes (section 6.18)

MAIN = "backend/src/main.ts"


def needs(*paths: str) -> FileChanges:
    return FileChanges(files=[], needs=list(paths), note="I need to see the format.")


def with_format() -> FileChanges:
    file = st_file("signin", "TC-ST-0001").files[0]
    text = file.content + "\n// YYYY/MM/DD\n"
    return FileChanges(files=[file.model_copy(update={"content": text})])


def test_the_e2e_writer_gets_the_files_it_asks_for(chain: ProjectStore) -> None:
    """RUN-0005 SL-15: it asked for the screens, nobody read it, and it guessed a date format."""
    models = happy_models()
    models.fakes["scout"] = Scout(FilePicks(files=["compose.yaml"]))
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        needs(MAIN),
        st_file("signin", "TC-ST-0001"),
        needs("backend/package.json"),
        with_format(),
        slice_tests(2),
        st_file("reset", "TC-ST-0002"),
        slice_tests(3, "order-history"),
        st_file("orders", "TC-ST-0004"),
        st_file("rest", "TC-ST-0003"),
    ]
    sandbox = screen_sandbox()
    sandbox.add_probe(
        run(IT, passed=READY_IT),
        run(ST, passed=[SMOKE_ID]),
        causes(ST, {"TC-ST-0001": "wrong format"}),
        run(ST, passed=["TC-ST-0001"]),
    )
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    briefs = [c.user for c in models.fakes["light"].calls]
    scouted = models.fakes["scout"].calls[0].user
    assert "TC-ST-0001" in scouted and "end-to-end tests of SL-01" in scouted
    assert '<file path="compose.yaml">' in briefs[2] and '<file path="compose.yaml">' in briefs[3]
    assert f'<file path="{MAIN}">' not in briefs[2] and f'<file path="{MAIN}">' in briefs[3]
    assert "was sent back" not in briefs[3] and "were sent back" not in briefs[3]
    # what it asked for stays; the judging call may ask too
    assert f'<file path="{MAIN}">' in briefs[4] and "Their tests are in e2e/tests/" in briefs[4]
    assert '<file path="backend/package.json">' in briefs[5]
    assert len(models.fakes["std"].calls) == 3  # the coder paid for none of it


def test_a_second_fault_of_a_test_is_read_by_its_writer_first(chain: ProjectStore) -> None:
    models = happy_models()
    models.fakes["strong"].responses = [with_screen(), *[OK] * 4]
    models.fakes["std"].responses = [
        code_for(1),
        code_for(1),
        code_for(2),
        code_for(3, "order-history"),
    ]
    models.fakes["light"].responses = [
        slice_tests(1),
        smoke(),
        st_file("signin", "TC-ST-0001"),
        KEEP,
        with_format(),
        slice_tests(2),
        st_file("reset", "TC-ST-0002"),
        slice_tests(3, "order-history"),
        st_file("orders", "TC-ST-0004"),
        st_file("rest", "TC-ST-0003"),
    ]
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(*[run(SandboxStep.TYPECHECK)] * 5)
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=[*ST_IDS, SMOKE_ID]))
    sandbox.add_probe(
        run(IT, passed=READY_IT),
        run(ST, passed=[SMOKE_ID]),
        causes(ST, {"TC-ST-0001": "Expected: 200, Received: 500"}),
        causes(ST, {"TC-ST-0001": "expected 1 row, got 0"}),
        run(ST, passed=["TC-ST-0001"]),
    )
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "got 0" in models.fakes["light"].calls[4].user
    assert len(models.fakes["std"].calls) == 4  # one fix for the first failure only
    assert '<file path="e2e/tests/signin.e2e.ts">' in models.fakes["std"].calls[1].user
