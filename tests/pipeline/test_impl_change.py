"""A Decision Record re-runs only the slices it affects (spec 44 section 10.1)."""

import datetime as dt
import io

import pytest

from implhelpers import (
    OK,
    Scout,
    code_for,
    d,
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
    FileChanges,
    FilePicks,
    FileWrite,
    SlicePart,
    SliceSplit,
)
from masterba.impl.changes import read_baseline, read_slice_plan
from masterba.impl.report import get_report
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.llm import LLMOutputError
from masterba.models import DecisionRecord, DetailDesignContent, TestSpecContent
from masterba.models.enums import DrStatus, DrTrigger, TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.pipeline.impl import NothingToRerunError, plan_dr
from masterba.pipeline.impl_readiness import manual_cases
from masterba.trace_store import (
    ProjectStore,
    add_decision_record,
    add_document,
    get_code_index,
    get_document,
    query_impact,
)
from masterba.trace_store.git import commit_paths
from pipeline.test_impl_pipeline import NEST, Models, happy_models, happy_sandbox

UNIT = SandboxStep.TEST_UNIT
DETAIL, UT_DOC = "DOC-DETAIL_DESIGN-0001", "DOC-TEST_UT-0001"


def first_run(chain: ProjectStore) -> str:
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    return result.run_id


def new_version(store: ProjectStore, doc_id: str, edit: object) -> int:
    doc, content = get_document(store, doc_id)
    version = doc.version + 1
    revised = doc.model_copy(
        update={
            "version": version,
            "content_ref": f"json/{doc.type.value.lower()}/{doc_id}.v{version}.json",
            "render_ref": None,
        }
    )
    assert callable(edit)
    add_document(store, revised, edit(content))
    return version


def change_password_reset(store: ProjectStore) -> None:
    """The reset link now lives 5 minutes (a number: a structural change) in item 3 and UT-0003."""

    def detail(content: DetailDesignContent) -> DetailDesignContent:
        items = [
            i.model_copy(update={"spec": i.spec + " The reset link expires after 5 minutes."})
            if i.item_id == d(3)
            else i
            for i in content.items
        ]
        return content.model_copy(update={"items": items})

    def tests(content: TestSpecContent) -> TestSpecContent:
        items = [
            c.model_copy(update={"expected": c.expected + " The link is dead after 5 minutes."})
            if c.test_id == "TC-UT-0003"
            else c
            for c in content.items
        ]
        return content.model_copy(update={"items": items})

    new_version(store, DETAIL, detail)
    new_version(store, UT_DOC, tests)


def propagated_dr(store: ProjectStore, dr_id: str = "DR-0001") -> None:
    add_decision_record(
        store,
        DecisionRecord(
            id=dr_id,
            date=dt.date(2026, 12, 12),
            trigger=DrTrigger.DESIGN_CHANGE,
            description="The reset link expires after 5 minutes.",
            decision="Approved.",
            impacted_items=[d(3)],
            affected_documents=[DETAIL, UT_DOC],
            status=DrStatus.PROPAGATED,
            approver="Neo",
        ),
    )


def test_the_impact_of_a_design_item_reaches_its_code_units(chain: ProjectStore) -> None:
    first_run(chain)
    reached = {n.node_id: n.link_type for n in query_impact(chain, d(1))}
    code = {k: v for k, v in reached.items() if k.startswith("CODE-")}
    assert set(code.values()) == {"implements", "tests"}
    units = {u.id: u for u in get_code_index(chain).units}
    assert all(d(1) in units[c].design_refs for c, kind in code.items() if kind == "implements")
    tests = {
        n.node_id: n.link_type
        for n in query_impact(chain, get_document(chain, UT_DOC)[1].items[0].item_id)
        if n.node_id.startswith("CODE-")
    }
    assert "tests" in tests.values()


def test_a_dr_re_runs_only_the_slices_it_affects(chain: ProjectStore) -> None:
    first = first_run(chain)
    baseline = read_baseline(chain)
    assert baseline is not None and baseline.run_id == first
    assert read_slice_plan(chain) is not None
    change_password_reset(chain)
    propagated_dr(chain)
    plan = plan_dr(chain, "DR-0001")
    assert plan.affected == ("SL-02",) and plan.uncovered == ()
    assert plan.changed_tests == {"TC-UT-0003"}

    models = Models(
        strong=[OK, OK],
        std=[
            CodeChanges(
                files=[
                    FileWrite(
                        path="backend/src/access/application/slice2.service.ts",
                        content=f"// @trace {d(3)}\nexport class Slice2 {{ ttl = 300; }}\n",
                    )
                ]
            )
        ],
        light=[slice_tests(2), e2e_tests()],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.run_id != first
    assert list(result.stats) == ["SL-02"]
    assert sorted(result.done) == ["SL-01", "SL-02", "SL-03"]
    assert "reset link expires after 5 minutes" in models.fakes["std"].calls[0].user
    assert "What changed" in models.fakes["light"].calls[0].user
    after = read_baseline(chain)
    assert after is not None and after.run_id == result.run_id
    assert after.upstream[DETAIL] == 2
    with pytest.raises(NothingToRerunError):
        run_impl(chain, models.picker(), FakeSandbox(), from_dr="DR-0001")


def test_a_changed_case_is_corrected_in_the_file_that_holds_it(chain: ProjectStore) -> None:
    """RUN-0025: a second file for the changed case left the old test, which then failed."""
    first_run(chain)
    change_password_reset(chain)
    propagated_dr(chain)
    old = slice_tests(2).files[0]
    beside = FileChanges(
        files=[FileWrite(path=old.path.replace(".spec.ts", ".new.spec.ts"), content=old.content)]
    )
    models = Models(strong=[OK, OK], std=[code_for(2)], light=[beside, slice_tests(2), e2e_tests()])
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked, back = (c.user for c in models.fakes["light"].calls[:2])
    assert f"do not write a second test of the same case: {old.path}" in asked
    assert f"{old.path} already tests TC-UT-0003" in back


def test_a_file_with_a_changed_case_is_in_full_whatever_the_budget(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RUN-0025: shown as a surface, the file to correct cost a call only to ask for it."""
    first_run(chain)
    change_password_reset(chain)
    propagated_dr(chain)
    monkeypatch.setattr("masterba.team.impl_briefs.FULL_BUDGET", 0)
    unit, it = slice_tests(2).files
    again: list[object] = [
        code_for(2),
        code_for(2),
    ]  # with no budget the coder has to ask for its own file
    light: list[object] = [FileChanges(files=[unit]), e2e_tests()]
    models = Models(strong=[OK, OK], std=again, light=light)
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    asked = models.fakes["light"].calls[0].user
    assert f'<file path="{unit.path}">' in asked
    assert f'<file path="{it.path}">' not in asked


def test_a_redo_has_its_files_picked_and_a_scout_that_fails_changes_nothing(
    chain: ProjectStore,
) -> None:
    """Spec 47 section 6.5: the test writer and the coder of a slice done again."""
    first_run(chain)
    change_password_reset(chain)
    propagated_dr(chain)
    models = Models(strong=[OK, OK], std=[code_for(2)], light=[slice_tests(2), e2e_tests()])
    main = "backend/src/main.ts"
    models.fakes["scout"] = Scout(LLMOutputError("not a list"), FilePicks(files=[main]))
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "## What changed" in models.fakes["scout"].calls[0].user
    assert f'<file path="{main}">' not in models.fakes["light"].calls[0].user
    assert f'<file path="{main}">' in models.fakes["std"].calls[0].user


def test_an_it_case_without_a_test_goes_to_the_test_writer_not_to_the_coder(
    chain: ProjectStore,
) -> None:
    """RUN-0025: the coder was asked twice to pass a case that no test names."""
    first_run(chain)
    lost = slice_tests(3, "order-history").files[1]
    path = chain.path / "code/workspace" / lost.path
    path.unlink()
    commit_paths(chain.root, [path], "lose a test")
    change_password_reset(chain)
    propagated_dr(chain)
    light: list[object] = [slice_tests(2), FileChanges(files=[lost])]
    models = Models(strong=[OK, OK], std=[code_for(2)], light=light)
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "No integration test is named after this case" in models.fakes["light"].calls[1].user
    assert path.is_file() and len(models.fakes["std"].calls) == 1


def test_a_dr_that_changes_nothing_the_code_uses_re_runs_nothing(chain: ProjectStore) -> None:
    first_run(chain)
    propagated_dr(chain)
    before = sorted(p.name for p in (chain.path / "runs").glob("RUN-*"))
    with pytest.raises(NothingToRerunError):
        run_impl(chain, happy_models().picker(), FakeSandbox(), from_dr="DR-0001")
    assert sorted(p.name for p in (chain.path / "runs").glob("RUN-*")) == before


def test_only_a_propagated_dr_applies_and_code_must_exist(chain: ProjectStore) -> None:
    from masterba.trace_store import InvalidDocumentError

    propagated_dr(chain)
    with pytest.raises(InvalidDocumentError, match="no finished code run"):
        plan_dr(chain, "DR-0001")
    first_run(chain)
    add_decision_record(
        chain,
        DecisionRecord(
            id="DR-0002",
            date=dt.date(2026, 12, 12),
            trigger=DrTrigger.DESIGN_CHANGE,
            description="Pending.",
            impacted_items=[d(3)],
            affected_documents=[DETAIL],
            status=DrStatus.PROPOSED,
        ),
    )
    with pytest.raises(InvalidDocumentError, match="only a propagated DR"):
        plan_dr(chain, "DR-0002")


@pytest.mark.usefixtures("count_upgrades")
def test_a_dr_run_that_escalates_resumes_as_a_dr_run(chain: ProjectStore) -> None:
    first_run(chain)
    change_password_reset(chain)
    propagated_dr(chain)
    from masterba.llm import LLMOutputError

    unusable: list[object] = [LLMOutputError("x", 1, 1)] * 2
    stuck = Models(strong=list(unusable), std=list(unusable), light=[slice_tests(2)])
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)))
    for _ in range(4):
        sandbox.add(run(SandboxStep.TYPECHECK), run(SandboxStep.LINT), run(UNIT, failed=ut(2)))
    first = run_impl(chain, stuck.picker(), sandbox, from_dr="DR-0001")
    assert first.status is TeamRunStatus.ESCALATED
    assert sorted(first.done) == ["SL-01", "SL-03"]
    ok = Models(
        strong=[OK, OK],
        std=[
            CodeChanges(
                files=[
                    FileWrite(
                        path="backend/src/access/application/slice2.service.ts",
                        content=f"// @trace {d(3)}\nexport class Slice2 {{ ttl = 300; }}\n",
                    )
                ]
            )
        ],
        light=[slice_tests(2), e2e_tests()],
    )
    again = FakeSandbox()
    again.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    second = run_impl(chain, ok.picker(), again, resume=Resume(first.run_id))
    assert second.status is TeamRunStatus.DONE, second.escalations
    assert second.run_id == first.run_id


@pytest.mark.usefixtures("count_upgrades")
def test_a_dr_continues_a_run_that_escalated(chain: ProjectStore) -> None:
    """Spec 44 section 10.3: the DR that fills the gap a run stopped on resumes that run."""
    from masterba.pipeline.impl import stopped_run

    models = Models(
        strong=[demo_architecture(), OK, code_for(2), code_for(2)],
        std=[code_for(1), code_for(2), code_for(2)],
        light=[slice_tests(1), slice_tests(2)],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)))
    for _ in range(4):
        sandbox.add(
            run(SandboxStep.TYPECHECK), run(SandboxStep.LINT), run(UNIT, passed=ut(1), failed=ut(2))
        )
    first = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert first.status is TeamRunStatus.ESCALATED and first.done == ("SL-01",)
    change_password_reset(chain)
    propagated_dr(chain)
    stopped = stopped_run(chain)
    assert stopped is not None and stopped.run_id == first.run_id and stopped.done == ("SL-01",)
    with pytest.raises(Exception, match="inputs of .* changed"):
        run_impl(chain, happy_models().picker(), FakeSandbox(), resume=Resume(first.run_id))
    plan = plan_dr(chain, "DR-0001")
    assert plan.affected == ("SL-02",)

    after = Models(
        strong=[OK, OK, OK],
        std=[code_for(2), code_for(3, "order-history")],
        light=[slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    again = FakeSandbox()
    again.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    again.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, after.picker(), again, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.run_id == first.run_id
    assert sorted(result.done) == ["SL-01", "SL-02", "SL-03"]
    first_brief = after.fakes["light"].calls[0].user
    assert first_brief.startswith("## Slice SL-02")  # SL-01 stayed done
    assert "What changed" not in first_brief  # SL-02 never finished: a full red, as in a new run
    baseline = read_baseline(chain)
    assert baseline is not None and baseline.upstream[DETAIL] == 2


def _stuck_on_slice_two(
    strong: list[object], std: list[object], light: list[object]
) -> tuple[Models, FakeSandbox]:
    """SL-01 green, then SL-02 stays red for every attempt of the coder."""
    models = Models(
        strong=[demo_architecture(), OK, code_for(2), code_for(2), *strong],
        std=[code_for(1), code_for(2), code_for(2), *std],
        light=[slice_tests(1), slice_tests(2), *light],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)))
    for _ in range(4):
        sandbox.add(
            run(SandboxStep.TYPECHECK), run(SandboxStep.LINT), run(UNIT, passed=ut(1), failed=ut(2))
        )
    return models, sandbox


def _gap(**update: object) -> object:
    from masterba.impl.decision import GapDecision

    return GapDecision(
        gap=True,
        description="The design does not say how long the reset link lives.",
        decision="The reset link expires after 5 minutes.",
        rationale="The SRS asks for a short-lived link; 5 minutes is the usual value.",
        items=[d(3)],
    ).model_copy(update=update)


@pytest.mark.usefixtures("count_upgrades")
def test_the_decision_agent_settles_a_gap_and_the_run_goes_on(chain: ProjectStore) -> None:
    """Spec 45 section 2.1: escalation, DR by the agent, propagation, re-run, done."""
    from masterba.change.lifecycle import mark_propagated
    from masterba.pipeline.impl import run_impl_autonomously
    from masterba.trace_store import get_decision_record

    models, sandbox = _stuck_on_slice_two(
        strong=[_gap(), OK, OK, OK],
        std=[code_for(2), code_for(3, "order-history")],
        light=[slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    propagated: list[str] = []

    def propagate(dr_id: str) -> bool:
        change_password_reset(chain)  # what the document writers would revise
        mark_propagated(chain, get_decision_record(chain, dr_id))
        propagated.append(dr_id)
        return True

    result = run_impl_autonomously(chain, models.picker(), sandbox, propagate, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.decisions == ("DR-0001",) and propagated == ["DR-0001"]
    assert sorted(result.done) == ["SL-01", "SL-02", "SL-03"]
    dr = get_decision_record(chain, "DR-0001")
    assert dr.trigger is DrTrigger.DESIGN_GAP and dr.approver == "masterba:decision-agent"
    assert dr.decision == "The reset link expires after 5 minutes."
    assert dr.rationale and dr.source and dr.source.startswith(result.run_id)
    asked = [c for c in models.fakes["strong"].calls if "## Why the run stopped" in c.user]
    assert len(asked) == 1 and "still not green" in asked[0].user
    # spec 45 section 2.2: the report and its workbook list the decision with its rationale
    from openpyxl import load_workbook

    from masterba.impl.report import get_report
    from masterba.rendering.code_report import code_report_bytes

    report = get_report(chain, result.run_id)
    assert report is not None
    [made] = report.decisions
    assert made.dr_id == "DR-0001" and made.rationale == dr.rationale
    book = load_workbook(io.BytesIO(code_report_bytes(chain, result.run_id)))
    sheet = book["MasterBAの判断"]
    assert "DR-0001" in [c.value for row in sheet.iter_rows() for c in row]


@pytest.mark.parametrize(
    ("answer", "limit", "gap"),
    [
        (_gap(decision="Every role may reset any password.", effect="looser"), 10, "loosen"),
        (_gap(), 0, "limit of 0"),
    ],
)
@pytest.mark.usefixtures("count_upgrades")
def test_a_refused_decision_stops_the_run_with_the_gap_listed(
    chain: ProjectStore, answer: object, limit: int, gap: str
) -> None:
    from masterba.pipeline.impl import run_impl_autonomously
    from masterba.trace_store import get_config, list_decision_records, set_config

    set_config(chain, get_config(chain).model_copy(update={"autonomous_dr_limit": limit}))
    models, sandbox = _stuck_on_slice_two(strong=[answer], std=[], light=[])

    def propagate(dr_id: str) -> bool:
        raise AssertionError("nothing may be propagated")

    result = run_impl_autonomously(chain, models.picker(), sandbox, propagate, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.decisions == () and result.known_gap is not None and gap in result.known_gap
    assert list_decision_records(chain) == []
    from masterba.pipeline.impl import impl_summary

    assert impl_summary(result)["stop_reason"] == "safety_limit"


def _parts(*ids: str) -> FileChanges:
    """The tests of one part of the split SL-02: a unit file or an IT file."""
    unit = "\n".join(f"it('{tc} works', () => expect(1).toBe(2));" for tc in ids if "UT" in tc)
    it = "\n".join(f"it('{tc} works', () => expect(1).toBe(2));" for tc in ids if "IT" in tc)
    files = []
    if unit:
        files.append(FileWrite(path="backend/test/unit/access/reset.spec.ts", content=unit))
    if it:
        files.append(FileWrite(path="backend/test/it/reset.it-spec.ts", content=it))
    return FileChanges(files=files)


def _split() -> SliceSplit:
    return SliceSplit(
        parts=[
            SlicePart(title="Reset token", design_refs=[d(3)], test_ids=["TC-UT-0003"]),
            SlicePart(
                title="Reset API", design_refs=[d(3)], test_ids=["TC-IT-0003"], depends_on=[1]
            ),
        ],
        rationale="The domain rule first, then the API.",
    )


@pytest.mark.usefixtures("count_upgrades")
def test_a_stalled_slice_with_no_gap_is_split_once_and_the_run_goes_on(
    chain: ProjectStore,
) -> None:
    """Spec 45 section 4.1: no gap, so the architect splits SL-02; the parts go green."""
    from masterba.pipeline.impl import impl_summary, load_inputs, run_impl_autonomously
    from masterba.team.impl_briefs import case_line

    no_gap = _gap(gap=False, rationale="The code is wrong, not the design.")
    models, sandbox = _stuck_on_slice_two(
        strong=[no_gap, _split(), OK, OK, OK, OK],
        std=[code_for(2), code_for(2), code_for(3, "order-history")],
        light=[
            _parts("TC-UT-0003"),
            _parts("TC-IT-0003"),
            slice_tests(3, "order-history"),
            e2e_tests(),
        ],
    )
    sandbox.add(run(UNIT, passed=ut(1), failed=["TC-UT-0003"]), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())

    def propagate(dr_id: str) -> bool:
        raise AssertionError("no DR is made")

    result = run_impl_autonomously(chain, models.picker(), sandbox, propagate, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.replanned == ("SL-02",) and result.decisions == ()
    assert result.slices == ("SL-01", "SL-04", "SL-05", "SL-03")
    assert sorted(result.done) == ["SL-01", "SL-03", "SL-04", "SL-05"]
    plan = read_slice_plan(chain)
    assert plan is not None
    assert [s.depends_on for s in plan.slices if s.id == "SL-05"] == [["SL-01", "SL-04"]]
    asked = [c for c in models.fakes["strong"].calls if c.tool_name == "submit_slice_split"]
    assert len(asked) == 1 and "still not green" in asked[0].user
    for case in load_inputs(chain).cases:  # spec 47 section 6.14: the cases in full, not only ids
        if case.test_id in ("TC-UT-0003", "TC-IT-0003"):
            assert case_line(case) in asked[0].user
    assert "stop_reason" not in impl_summary(result)
    from masterba.impl.report import get_report

    report = get_report(chain, result.run_id)
    assert report is not None and report.replanned == ["SL-02"] and report.decisions == []


@pytest.mark.usefixtures("count_upgrades")
def test_a_second_stall_after_the_re_plan_stops_with_no_progress(chain: ProjectStore) -> None:
    from masterba.pipeline.impl import impl_summary, run_impl_autonomously

    no_gap = _gap(gap=False, rationale="The code is wrong, not the design.")
    models, sandbox = _stuck_on_slice_two(
        strong=[no_gap, _split(), code_for(2), code_for(2), no_gap],
        std=[code_for(2), code_for(2), code_for(2)],
        light=[_parts("TC-UT-0003")],
    )
    sandbox.add(run(UNIT, passed=ut(1), failed=["TC-UT-0003"]))
    for _ in range(4):
        sandbox.add(
            run(SandboxStep.TYPECHECK),
            run(SandboxStep.LINT),
            run(UNIT, passed=ut(1), failed=["TC-UT-0003"]),
        )

    def propagate(dr_id: str) -> bool:
        raise AssertionError("no DR is made")

    result = run_impl_autonomously(chain, models.picker(), sandbox, propagate, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.replanned == ("SL-02",)
    assert result.escalations[-1].startswith("SL-04: still not green")
    summary = impl_summary(result)
    assert summary["stop_reason"] == "no_progress" and "re-plan" in summary["advice"]


BASIC, SRS = "DOC-BASIC_DESIGN-0001", "DOC-SRS-0001"


def add_case(store: ProjectStore, level: str, verifies: str) -> str:
    """A new version of the specification of `level` with one more case, copied from the first."""
    doc_id = f"DOC-TEST_{level}-0001"
    number = len(get_document(store, doc_id)[1].items) + 1
    test_id = f"TC-{level}-{number:04d}"

    def edit(content: TestSpecContent) -> TestSpecContent:
        new = content.items[0].model_copy(
            update={
                "item_id": f"{doc_id}#item.{number}",
                "test_id": test_id,
                "verifies": [verifies],
            }
        )
        return content.model_copy(update={"items": [*content.items, new]})

    new_version(store, doc_id, edit)
    return test_id


def test_an_added_it_case_joins_the_slice_that_builds_what_it_verifies(
    chain: ProjectStore,
) -> None:
    """Car booking: a case on an entity of the Basic Design, which no slice names itself."""
    first_run(chain)
    case = add_case(chain, "IT", f"{BASIC}#item.3")  # built by detail item 3, in SL-02
    propagated_dr(chain)
    plan = plan_dr(chain, "DR-0001")
    assert plan.affected == ("SL-02",) and plan.uncovered == ()
    assert case in plan.changed_tests
    assert next(s for s in plan.plan.slices if s.id == "SL-02").test_ids[-1] == case


def test_an_added_case_nothing_builds_is_still_uncovered(chain: ProjectStore) -> None:
    first_run(chain)
    case = add_case(chain, "IT", f"{BASIC}#item.4")  # its only detail item was left out
    propagated_dr(chain)
    plan = plan_dr(chain, "DR-0001")
    assert plan.affected == () and plan.uncovered == (case,)


def test_added_design_items_join_the_slice_of_the_same_function(chain: ProjectStore) -> None:
    first_run(chain)

    def detail(content: DetailDesignContent) -> DetailDesignContent:
        new = content.items[2].model_copy(update={"item_id": d(6)})  # refines basic item 3
        return content.model_copy(update={"items": [*content.items, new]})

    new_version(chain, DETAIL, detail)
    propagated_dr(chain)
    plan = plan_dr(chain, "DR-0001")
    assert plan.affected == ("SL-02",) and plan.uncovered == ()
    assert next(s for s in plan.plan.slices if s.id == "SL-02").design_refs == [d(3), d(6)]


def test_an_added_st_case_belongs_to_no_slice_and_runs_end_to_end(chain: ProjectStore) -> None:
    """A DR that only adds an ST case runs the system step alone."""
    first_run(chain)
    case = add_case(chain, "ST", f"{SRS}#item.2")
    propagated_dr(chain)
    plan = plan_dr(chain, "DR-0001")
    assert plan.affected == () and plan.uncovered == () and plan.added_system == {case}
    assert not any(case in s.test_ids for s in plan.plan.slices)

    ids = [f"TC-ST-000{n}" for n in range(1, 6)]
    wrote = FileChanges(
        files=[
            FileWrite(path="e2e/tests/added.e2e.ts", content=f"test('{case} works', () => {{}});")
        ]
    )
    models = Models(strong=[OK, OK], std=[], light=[wrote])
    sandbox = FakeSandbox()
    sandbox.add(*green(1, 2, 3), *green(1, 2, 3))
    sandbox.add(
        run(SandboxStep.TEST_IT, passed=[f"TC-IT-000{n}" for n in range(1, 6)]),
        run(SandboxStep.TEST_ST, passed=ids),
    )
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert case in models.fakes["light"].calls[0].user
    with pytest.raises(NothingToRerunError):
        run_impl(chain, models.picker(), FakeSandbox(), from_dr="DR-0001")


def reword_it_case(store: ProjectStore, test_id: str) -> None:
    def edit(content: TestSpecContent) -> TestSpecContent:
        items = [
            c.model_copy(update={"expected": c.expected + " It takes at most 7 seconds."})
            if c.test_id == test_id
            else c
            for c in content.items
        ]
        return content.model_copy(update={"items": items})

    new_version(store, "DOC-TEST_IT-0001", edit)


def _it_only(coder: list[CodeChanges], unit: list[SandboxResult]) -> tuple[Models, FakeSandbox]:
    models = Models(strong=[OK, OK], std=list(coder), light=[slice_tests(2), e2e_tests()])
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 2, 3)), *unit, *system_green())
    return models, sandbox


def test_a_slice_whose_design_did_not_change_needs_no_coder_and_no_review(
    chain: ProjectStore,
) -> None:
    """Spec 47 section 6.22: SL-15 of RUN-0034, one reworded step of an IT case."""
    first_run(chain)
    reword_it_case(chain, "TC-IT-0003")
    propagated_dr(chain)
    assert plan_dr(chain, "DR-0001").affected == ("SL-02",)
    models, sandbox = _it_only([], green(1, 2, 3))
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert models.fakes["std"].calls == []
    assert not any("Password reset" in c.user for c in models.fakes["strong"].calls)
    assert result.stats["SL-02"]["review_rounds"] == 0


def test_such_a_slice_gets_the_coder_with_the_failure_when_a_step_fails(
    chain: ProjectStore,
) -> None:
    first_run(chain)
    reword_it_case(chain, "TC-IT-0003")
    propagated_dr(chain)
    failed = green(1, 2, 3)[:2] + [run(UNIT, passed=ut(1, 3), failed=ut(2))]
    changed = CodeChanges(
        files=[
            FileWrite(
                path="backend/src/access/application/slice2.service.ts",
                content=f"// @trace {d(3)}\nexport class Slice2 {{ ttl = 7; }}\n",
            )
        ]
    )
    models, sandbox = _it_only([changed], [*failed, *green(1, 2, 3)])
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "expected 2" in models.fakes["std"].calls[0].user
    assert result.stats["SL-02"]["review_rounds"] == 1


def test_an_added_design_item_is_a_change_of_the_design(chain: ProjectStore) -> None:
    first_run(chain)

    def detail(content: DetailDesignContent) -> DetailDesignContent:
        new = content.items[2].model_copy(update={"item_id": d(6)})
        return content.model_copy(update={"items": [*content.items, new]})

    new_version(chain, DETAIL, detail)
    propagated_dr(chain)
    assert plan_dr(chain, "DR-0001").notes[d(6)] == ["added"]


def test_the_coder_of_a_redo_sees_what_stores_the_record_it_is_shown(chain: ProjectStore) -> None:
    """Spec 47 section 6.22: the scout names the record and not its repository."""
    first_run(chain)
    folder = "backend/src/access/infrastructure"
    root = chain.path / "code" / "workspace"
    record, store = f"{folder}/link.orm-entity.ts", f"{folder}/typeorm-link.repository.ts"
    (root / folder).mkdir(parents=True, exist_ok=True)
    (root / record).write_text("export class LinkEntity {}\n", encoding="utf-8")
    (root / store).write_text("import { LinkEntity } from './link.orm-entity';\n", encoding="utf-8")
    commit_paths(chain.root, [root], "add a record and its repository")
    change_password_reset(chain)
    propagated_dr(chain)
    models = Models(strong=[OK, OK], std=[code_for(2)], light=[slice_tests(2), e2e_tests()])
    models.fakes["scout"] = Scout(FilePicks(), FilePicks(files=[record]))
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert f'<file path="{store}">' in models.fakes["std"].calls[0].user


EARLIER = "導入前に登録済みの予約の乗車人数が未入力である。"


def _with_earlier_case(store: ProjectStore, precondition: str) -> str:
    case = add_case(store, "ST", f"{SRS}#item.2")

    def edit(content: TestSpecContent) -> TestSpecContent:
        items = [
            c.model_copy(update={"precondition": precondition}) if c.test_id == case else c
            for c in content.items
        ]
        return content.model_copy(update={"items": items})

    new_version(store, "DOC-TEST_ST-0001", edit)
    propagated_dr(store)
    return case


def test_a_system_case_about_earlier_data_is_manual_when_its_text_says_so(
    chain: ProjectStore,
) -> None:
    """Spec 47 section 4: TC-ST-0036 of RUN-0034."""
    first_run(chain)
    case = _with_earlier_case(chain, EARLIER)
    says = FileChanges(manual={case: "導入前のデータは画面から作成できない"})
    models = Models(strong=[OK, OK], std=[], light=[says])
    sandbox = FakeSandbox()
    sandbox.add(*green(1, 2, 3), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    row = next(c for c in get_report(chain).cases if c.test_id == case)
    assert row.result == "manual" and row.reason == "導入前のデータは画面から作成できない"
    assert [m.test_id for m in manual_cases(chain)] == [case]


def test_another_case_is_not_manual_because_the_writer_says_so(chain: ProjectStore) -> None:
    first_run(chain)
    case = _with_earlier_case(chain, "予約が1件ある。")
    says = FileChanges(manual={case: "難しい"})
    test = f"test('{case} works', () => {{}});"
    wrote = FileChanges(files=[FileWrite(path="e2e/tests/added.e2e.ts", content=test)])
    models = Models(strong=[OK, OK], std=[], light=[says, wrote])
    sandbox = FakeSandbox()
    sandbox.add(*green(1, 2, 3), *green(1, 2, 3))
    sandbox.add(
        run(SandboxStep.TEST_IT, passed=[f"TC-IT-000{n}" for n in range(1, 6)]),
        run(SandboxStep.TEST_ST, passed=[f"TC-ST-000{n}" for n in range(1, 6)]),
    )
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert "says nothing of earlier_data" in models.fakes["light"].calls[1].user
    assert manual_cases(chain) == []
