"""The design is read before the architect; its gaps and manual cases (spec 47 section 4)."""

import json
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from implhelpers import (
    IT_IDS,
    OK,
    ST_IDS,
    Reader,
    code_for,
    d,
    demo_architecture,
    e2e_tests,
    green,
    run,
    slice_tests,
    ut,
)
from masterba.change.lifecycle import approve_dr, mark_propagated, new_dr
from masterba.impl.decision import GapDecisions, NumberedDecision
from masterba.impl.ledger import RunLedger
from masterba.impl.readiness import ManualCase, ReadinessGap, ReadinessReview
from masterba.impl.report import get_report
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.llm import LLM, FakeLLM, LLMOutputError
from masterba.models import TestSpecContent
from masterba.models.enums import DocType, DrTrigger, TeamRunStatus, TestResult
from masterba.pipeline import Resume, run_impl
from masterba.pipeline.impl import ImplResult, impl_summary, propagator, run_impl_autonomously
from masterba.pipeline.impl_check import check_code
from masterba.rendering.code_report import code_report_workbook
from masterba.team import Team
from masterba.trace_store import (
    ProjectStore,
    get_config,
    get_decision_record,
    get_document,
    list_decision_records,
    set_config,
)
from pipeline.test_impl_change import _stuck_on_slice_two, change_password_reset, new_version
from pipeline.test_impl_pipeline import NEST, UNIT, Models, happy_models, happy_sandbox

IT, ST = SandboxStep.TEST_IT, SandboxStep.TEST_ST
CIRCLE = ReadinessGap(
    check="first_account",
    text="Creating a manager needs an employee, and only a manager may create one.",
    items=[d(1)],
)
NO_NAME = ReadinessGap(check="environment", text="The mail key has no name.", items=[d(3)])
GAPS = ReadinessReview(gaps=[CIRCLE, NO_NAME])
MANUAL_ST = "TC-ST-0004"
REASON = "30日間の稼働が必要なため"


def answer(number: int, **update: object) -> NumberedDecision:
    return NumberedDecision(
        number=number,
        gap=True,
        description=f"Gap {number}.",
        decision=f"Decision {number}.",
        rationale="The usual way.",
        items=[d(1) if number == 1 else d(3)],
    ).model_copy(update=update)


def with_reader(models: Models, *reviews: ReadinessReview | Exception) -> Models:
    models.fakes["reader"] = Reader(*reviews)
    return models


def readings(models: Models) -> int:
    return len(models.fakes["reader"].calls)


class Propagation:
    def __init__(self, chain: ProjectStore) -> None:
        self.chain, self.made = chain, list[str]()

    def __call__(self, dr_id: str) -> bool:
        change_password_reset(self.chain)
        mark_propagated(self.chain, get_decision_record(self.chain, dr_id))
        self.made.append(dr_id)
        return True


def autonomous(
    chain: ProjectStore,
    models: Models,
    sandbox: FakeSandbox,
    propagate: Callable[[str], bool],
    **more: Any,
) -> ImplResult:
    return run_impl_autonomously(chain, models.picker(), sandbox, propagate, stack=NEST, **more)


def settling(*answers: NumberedDecision) -> Models:
    """The happy run, with the decision agent asked first."""
    return Models(
        strong=[GapDecisions(decisions=list(answers)), demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )


def test_a_gap_stops_the_run_before_the_architect_and_a_resume_does_not_read_again(
    chain: ProjectStore,
) -> None:
    models = with_reader(Models([], [], []), GAPS)
    first = run_impl(chain, models.picker(), FakeSandbox(), stack=NEST)
    assert first.status is TeamRunStatus.ESCALATED and first.gaps == (CIRCLE, NO_NAME)
    assert [e.split(": ")[2] for e in first.escalations] == [
        "first account of a role",
        "environment value",
    ]
    assert models.fakes["strong"].calls == [] and first.tokens_by_model == {"reader": 150}
    assert not (chain.path / "code" / "domain-model.json").exists()
    stops = (chain.path / "runs" / first.run_id / "stops.jsonl").read_text().splitlines()
    assert {json.loads(s)["class"] for s in stops} == {"design"}

    again = run_impl(chain, models.picker(), FakeSandbox(), resume=Resume(first.run_id))
    assert again.gaps == first.gaps and readings(models) == 1


def test_all_gaps_become_one_dr_and_the_same_run_goes_on(chain: ProjectStore) -> None:
    models = with_reader(settling(answer(1), answer(2)), GAPS)
    propagate = Propagation(chain)
    result = autonomous(chain, models, happy_sandbox(), propagate)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.decisions == ("DR-0001",) and propagate.made == ["DR-0001"]
    dr = get_decision_record(chain, "DR-0001")
    assert dr.decision == "1. Decision 1.\n2. Decision 2."
    assert dr.source and dr.source.startswith(result.run_id)
    asked, architect = models.fakes["strong"].calls[:2]
    assert CIRCLE.text in asked.user and NO_NAME.text in asked.user
    # the architect builds on the documents the DR changed
    assert "reset link expires after 5 minutes" in architect.user
    assert readings(models) == 1
    # a decision of the agent is one of a run's few: two gaps count once
    assert len(list_decision_records(chain)) == 1


def test_gaps_the_agent_does_not_see_make_no_dr(chain: ProjectStore) -> None:
    models = with_reader(settling(answer(1, gap=False), answer(2, gap=False)), GAPS)
    propagate = Propagation(chain)
    result = autonomous(chain, models, happy_sandbox(), propagate)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.decisions == () and propagate.made == []


@pytest.mark.parametrize(
    ("answers", "limit", "why"),
    [
        ([answer(1), answer(2, decision="Every role may do it.", effect="looser")], 10, "loosen"),
        ([answer(1)], 10, "no decision on"),
        ([answer(1), answer(2)], 0, "limit of 0"),
    ],
)
def test_one_answer_that_may_not_stand_stops_the_run_with_no_dr(
    chain: ProjectStore, answers: list[NumberedDecision], limit: int, why: str
) -> None:
    set_config(chain, get_config(chain).model_copy(update={"autonomous_dr_limit": limit}))
    models = with_reader(settling(*answers), GAPS)
    result = autonomous(chain, models, FakeSandbox(), Propagation(chain))
    assert result.status is TeamRunStatus.ESCALATED and result.decisions == ()
    assert result.known_gap is not None and why in result.known_gap
    assert list_decision_records(chain) == []
    assert impl_summary(result)["stop_reason"] == "safety_limit"
    assert len(models.fakes["strong"].calls) == (1 if limit else 0)


def test_an_answer_with_unknown_ids_goes_back(chain: ProjectStore) -> None:
    wrong = CIRCLE.model_copy(update={"items": ["DOC-NONE-0001#item.1"]})
    models = with_reader(happy_models(), ReadinessReview(gaps=[wrong]))
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE and readings(models) == 2
    assert "DOC-NONE-0001#item.1" in models.fakes["reader"].calls[1].user


def test_a_review_that_cannot_be_read_stops_the_run(chain: ProjectStore) -> None:
    unread = [LLMOutputError("no tool call", input_tokens=1, output_tokens=1) for _ in range(3)]
    models = with_reader(Models([], [], []), *unread)
    result = run_impl(chain, models.picker(), FakeSandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED and result.tokens_used == 6
    assert impl_summary(result)["stop_reason"] == "unreachable"


def availability(chain: ProjectStore) -> None:
    """TC-ST-0004 now asks for a month of uptime."""

    def edit(content: TestSpecContent) -> TestSpecContent:
        items = [
            c.model_copy(update={"expected": "30日間の稼働率が99.9%以上であること"})
            if c.test_id == MANUAL_ST
            else c
            for c in content.items
        ]
        return content.model_copy(update={"items": items})

    new_version(chain, "DOC-TEST_ST-0001", edit)


MANUAL = ReadinessReview(
    gaps=[], manual=[ManualCase(test_id=MANUAL_ST, kind="long_period", reason=REASON)]
)


def manual_run(chain: ProjectStore) -> tuple[Models, ImplResult]:
    availability(chain)
    models = Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(2), code_for(3, "order-history")],
        light=[
            slice_tests(1),
            slice_tests(2),
            slice_tests(3, "order-history"),
            e2e_tests(ST_IDS[:3]),
        ],
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS[:3]))
    with_reader(models, MANUAL)
    return models, run_impl(chain, models.picker(), sandbox, stack=NEST)


def test_a_manual_case_is_given_to_no_agent_and_reported_with_its_reason(
    chain: ProjectStore,
) -> None:
    models, result = manual_run(chain)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert MANUAL_ST in models.fakes["reader"].calls[0].user
    for name in ("strong", "std", "light"):
        assert all(MANUAL_ST not in c.user for c in models.fakes[name].calls), name
    report = get_report(chain)
    assert report.totals["ST"]["manual"] == 1 and report.totals["ST"]["not_run"] == 0
    row = next(c for c in report.cases if c.test_id == MANUAL_ST)
    assert (row.result, row.reason) == ("manual", REASON)
    cells = [
        c.value
        for sheet in code_report_workbook(chain, report).worksheets
        for line in sheet.iter_rows()
        for c in line
    ]
    assert "手動" in cells and REASON in cells
    content = get_document(chain, "DOC-TEST_ST-0001")[1]
    assert isinstance(content, TestSpecContent)
    kept = next(c for c in content.items if c.test_id == MANUAL_ST)
    assert (kept.last_result, kept.manual_reason) == (TestResult.MANUAL, REASON)
    other = next(c for c in content.items if c.test_id == "TC-ST-0001")
    assert (other.last_result, other.manual_reason) == (TestResult.PASSED, None)


def test_the_check_leaves_an_old_test_of_a_manual_case_out(chain: ProjectStore) -> None:
    manual_run(chain)
    path = chain.path / "code" / "workspace" / "e2e/tests/old.e2e.ts"
    path.write_text(f"test('{MANUAL_ST} works', async () => {{}});\n")
    sandbox = FakeSandbox()
    sandbox.add(run(SandboxStep.TYPECHECK), run(SandboxStep.LINT))
    sandbox.add(run(UNIT, passed=ut(1, 2, 3)), run(SandboxStep.COVERAGE))
    sandbox.add_probe(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS[:3]))
    report = check_code(chain, sandbox)
    levels = {x.name: x for x in report.levels}
    assert levels["ST"].passed and levels["ST"].total == 3
    assert (ST, tuple(ST_IDS[:3])) in sandbox.probes


def test_a_dr_on_finished_code_takes_the_manual_cases_and_reads_nothing(
    chain: ProjectStore,
) -> None:
    manual_run(chain)
    from pipeline.test_impl_change import propagated_dr

    change_password_reset(chain)
    propagated_dr(chain)
    models = Models(strong=[OK, OK], std=[code_for(2)], light=[slice_tests(2)])
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1, 3), failed=ut(2)), *green(1, 2, 3))
    sandbox.add(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS[:3]))
    result = run_impl(chain, models.picker(), sandbox, from_dr="DR-0001")
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert readings(models) == 0
    assert get_report(chain).totals["ST"]["manual"] == 1


def forget_the_review(chain: ProjectStore, run_id: str) -> None:
    """The checkpoint as a harness before spec 47.2 wrote it."""
    path = chain.path / "runs" / run_id / "checkpoint.json"
    data = json.loads(path.read_text())
    del data["drafts"]["progress"]["readiness"]
    path.write_text(json.dumps(data))


@pytest.mark.usefixtures("count_upgrades")
def test_a_run_from_before_the_review_is_read_on_its_first_resume(chain: ProjectStore) -> None:
    models, sandbox = _stuck_on_slice_two(strong=[], std=[], light=[])
    stopped = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert stopped.status is TeamRunStatus.ESCALATED and stopped.done == ("SL-01",)
    forget_the_review(chain, stopped.run_id)

    seen = with_reader(
        Models(
            strong=[GapDecisions(decisions=[answer(1), answer(2)]), OK, OK, OK],
            std=[code_for(2), code_for(3, "order-history")],
            light=[slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
        ),
        GAPS,
    )
    again = FakeSandbox()
    again.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    again.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    again.add(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS))
    result = autonomous(chain, seen, again, Propagation(chain), resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.run_id == stopped.run_id and result.decisions == ("DR-0001",)
    assert sorted(result.done) == ["SL-01", "SL-02", "SL-03"] and readings(seen) == 1


def stopped_after_the_build(chain: ProjectStore) -> ImplResult:
    models, sandbox = happy_models(), FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(run(IT, passed=IT_IDS), replace(run(ST), exit_code=1, timed_out=True))
    stopped = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert stopped.status is TeamRunStatus.ESCALATED and len(stopped.done) == 3
    return stopped


def test_gaps_found_when_every_slice_is_built_make_no_dr(chain: ProjectStore) -> None:
    """RUN-0025: 12 gaps read after the build became one DR that redid 20 of 21 slices."""
    stopped = stopped_after_the_build(chain)
    forget_the_review(chain, stopped.run_id)

    seen = with_reader(Models([OK], [], []), GAPS)
    again = FakeSandbox()
    again.add(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS))
    result = autonomous(chain, seen, again, Propagation(chain), resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.decisions == () and list_decision_records(chain) == []
    assert readings(seen) == 1  # still read, for its manual cases


def test_a_dr_taken_back_with_the_tree_is_dropped_from_the_checkpoint(
    chain: ProjectStore,
) -> None:
    """The checkpoint is not in git: it still applies a DR the project no longer has."""
    stopped = stopped_after_the_build(chain)
    path = chain.path / "runs" / stopped.run_id / "checkpoint.json"
    data = json.loads(path.read_text())
    data["upstream"] = {doc: version + 1 for doc, version in data["upstream"].items()}
    data["drafts"]["slice_plan"]["slices"][0]["test_ids"].append("TC-UT-0999")
    progress = data["drafts"]["progress"]
    progress["done"], progress["change"] = [], {"dr_id": "DR-0009", "redo": list(stopped.done)}
    progress["readiness"] = {"gaps": [CIRCLE.model_dump()], "settled": True}
    path.write_text(json.dumps(data))

    models = with_reader(Models([OK], [], []))
    again = FakeSandbox()
    again.add(run(IT, passed=IT_IDS), run(ST, passed=ST_IDS))
    result = autonomous(chain, models, again, Propagation(chain), resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert sorted(result.done) == ["SL-01", "SL-02", "SL-03"] and result.decisions == ()
    assert "TC-UT-0999" not in {c.test_id for c in get_report(chain).cases}


def test_a_half_way_propagation_is_named_paid_for_and_finished_by_a_resume(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    models = with_reader(settling(answer(1), answer(2)), GAPS)
    picker = models.picker()
    tried: list[str] = []

    def fake(store: ProjectStore, _templates: Path, dr_id: str, llm: LLM, *, qa_llm: LLM) -> None:
        tried.append(dr_id)
        if len(tried) == 1:
            for role in (llm, qa_llm):
                role.generate(system="s", user="u", output=GapDecisions, tool_name="t")
            team = Team.open(store, DocType.TEST_IT, 3, 100, trigger=dr_id)
            team.escalate(["token budget would be exceeded (79 + ~40 > 100)"])
            team.finish(TeamRunStatus.ESCALATED)
        else:
            Propagation(store)(dr_id)

    monkeypatch.setattr("masterba.change.propagate.propagate_dr", fake)
    asked = GapDecisions(decisions=[])
    propagate = propagator(
        chain, chain.root / "templates", replace(picker, factory=lambda _name: FakeLLM([asked]))
    )
    first = run_impl_autonomously(chain, picker, happy_sandbox(), propagate, stack=NEST)
    assert first.status is TeamRunStatus.ESCALATED and first.known_gap
    assert "DR-0001 was made but" in first.known_gap
    assert "(TEST_IT) stopped: token budget would be exceeded" in first.known_gap
    assert impl_summary(first)["stop_reason"] == "safety_limit"
    # the reader, the decision and both calls of the propagation
    rows = RunLedger(chain.path / "runs" / first.run_id).calls()
    assert [r["role"] for r in rows] == [
        "design-reader",
        "decision-agent",
        "document-reviser",
        "qa-reviewer",
    ]
    assert first.tokens_used == sum(r["tokens_in"] + r["tokens_out"] for r in rows)

    again = run_impl_autonomously(
        chain, picker, happy_sandbox(), propagate, stack=NEST, resume=Resume(first.run_id)
    )
    assert again.status is TeamRunStatus.DONE, again.known_gap or again.escalations
    assert tried == ["DR-0001", "DR-0001"] and again.decisions == ("DR-0001",)
    assert len(list_decision_records(chain)) == 1 and again.tokens_used > first.tokens_used


def test_the_reader_knows_what_the_stack_fixes(chain: ProjectStore) -> None:
    models = with_reader(Models([], [], []), GAPS)
    run_impl(chain, models.picker(), FakeSandbox(), stack=NEST)
    asked = models.fakes["reader"].calls[0].user
    assert "`DATABASE_URL`" in asked and "`JWT_SECRET`" in asked


FULL = "Search by number, name and department only. " + "Other keys are errors. " * 12 + "END"
AGAINST = ReadinessGap(
    check="contradiction", text="The item still asks for more.", items=[d(1)], decision="DR-0001"
)


def _unreached(store: ProjectStore, trigger: DrTrigger = DrTrigger.CLARIFICATION) -> None:
    """A decision in force; as an answer to a question without items it reached no document."""
    items = [] if trigger is DrTrigger.CLARIFICATION else [d(1)]
    dr = new_dr(store, trigger, "Q-0001: which keys?", items)
    mark_propagated(store, approve_dr(store, dr.id, "admin", FULL)[0])


def test_a_decision_no_document_follows_is_carried_out_word_for_word(chain: ProjectStore) -> None:
    _unreached(chain)
    reviews = ReadinessReview(gaps=[AGAINST, NO_NAME])
    models = with_reader(settling(answer(1, effect="looser", removes=True), answer(2)), reviews)
    propagate = Propagation(chain)
    result = autonomous(chain, models, happy_sandbox(), propagate)
    assert result.status is TeamRunStatus.DONE, result.escalations
    # the decision made before goes first and may correct a requirement; the gap is its own DR
    assert result.decisions == ("DR-0002", "DR-0003")
    carried, own = (get_decision_record(chain, i) for i in result.decisions)
    assert carried.trigger is DrTrigger.CLARIFICATION and carried.impacted_items == [d(1)]
    assert carried.decision == f"DR-0001: {FULL}"
    assert own.trigger is DrTrigger.DESIGN_GAP and own.decision == "Decision 2."
    # both readers get the whole decision and what it was asked about
    for call in (models.fakes["reader"].calls[0], models.fakes["strong"].calls[0]):
        assert "Q-0001: which keys?" in call.user and "END" in call.user
    stated = models.fakes["strong"].calls[0].user.split("<statements>")[1]
    assert '"statement"' in stated and '"steps"' in stated  # the SRS and the cases in full


def test_the_agents_own_decision_stays_its_own_when_carried_out(chain: ProjectStore) -> None:
    _unreached(chain, DrTrigger.DESIGN_GAP)
    models = with_reader(settling(answer(1)), ReadinessReview(gaps=[AGAINST]))
    result = autonomous(chain, models, happy_sandbox(), Propagation(chain))
    assert result.decisions == ("DR-0002",)
    assert get_decision_record(chain, "DR-0002").trigger is DrTrigger.DESIGN_GAP


def test_a_contradiction_the_agent_does_not_see_changes_nothing(chain: ProjectStore) -> None:
    _unreached(chain)
    models = with_reader(settling(answer(1, gap=False)), ReadinessReview(gaps=[AGAINST]))
    result = autonomous(chain, models, happy_sandbox(), Propagation(chain))
    assert result.status is TeamRunStatus.DONE and result.decisions == ()


def test_a_second_dr_left_after_a_stop_is_finished_by_the_resume(chain: ProjectStore) -> None:
    _unreached(chain)
    reviews = ReadinessReview(gaps=[AGAINST, NO_NAME])
    models = with_reader(settling(answer(1), answer(2)), reviews)
    stopped = autonomous(chain, models, FakeSandbox(), lambda _: False)
    assert stopped.known_gap and stopped.decisions == ("DR-0002",)
    propagate = Propagation(chain)
    result = autonomous(chain, models, happy_sandbox(), propagate, resume=Resume(stopped.run_id))
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert propagate.made == ["DR-0002", "DR-0003"]
