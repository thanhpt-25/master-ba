"""The system step spends by cause (spec 47 section 6)."""

import json

import pytest

from implhelpers import IT_IDS, OK, ST_IDS, demo_architecture, e2e_tests, green, run, system_green
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.pipeline.impl import ImplResult
from masterba.team import impl_system
from masterba.trace_store import ProjectStore, get_config, set_config
from pipeline.test_impl_pipeline import NEST, Models
from pipeline.test_impl_system import (
    FIX,
    IT,
    SLICE_CODE,
    SLICE_TESTS,
    ST,
    causes,
    fix,
    slices_green,
)

FORBIDDEN = dict.fromkeys(ST_IDS, "beforeEach hook: POST /departments received 403")


def models(*fixes: object) -> Models:
    return Models(
        strong=[demo_architecture(), OK, OK, OK, *fixes[2:], OK, OK, OK],
        std=[*SLICE_CODE, *fixes[:2]],
        light=[*SLICE_TESTS, e2e_tests()],
    )


def code(store: ProjectStore) -> str:
    path = store.path / "code" / "workspace" / FIX
    return path.read_text() if path.is_file() else ""


def named(n: int) -> object:
    return fix(f"export class Fix{n} {{}}\n")


def system_runs(sandbox: FakeSandbox) -> int:
    return [step for _, step, _ in sandbox.calls].count(ST)


@pytest.fixture(autouse=True)
def _no_e2e_review(monkeypatch: pytest.MonkeyPatch) -> None:
    """The e2e writer's look at a failing ST case (10.19) has its own tests."""
    monkeypatch.setattr(impl_system, "_review_e2e", lambda *_: "")


def test_one_cause_behind_many_cases_runs_the_few_first(chain: ProjectStore) -> None:
    team = models(named(1), named(2))
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), causes(ST, FORBIDDEN))
    first = {tc: FORBIDDEN[tc] for tc in ST_IDS[:2]}
    sandbox.add(*green(1, 2, 3))
    sandbox.add_probe(causes(ST, first), run(ST, passed=ST_IDS[:2]))
    sandbox.add(*green(1, 2, 3), *system_green())
    result = run_impl(chain, team.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert [p for p in sandbox.probes if p[0] is ST] == [(ST, tuple(ST_IDS[:2]))] * 2
    assert system_runs(sandbox) == 2  # at the start and once the first cases passed
    calls = [c.user for c in team.fakes["std"].calls[3:]]
    assert "One cause explains 4 failing case(s): beforeEach hook" in calls[0]
    assert "while the test prepares its data" in calls[0]
    assert f"not shown here: {ST_IDS[3]}" in calls[0]
    assert "still fail for the same reason" in calls[1]
    rows = (chain.path / "runs" / result.run_id / "calls.jsonl").read_text().splitlines()
    about = [json.loads(r).get("cause", "") for r in rows if json.loads(r)["role"] == "coder"]
    assert about[-1].startswith("ST setup: beforeEach hook") and about[0] == ""


def test_a_first_case_that_fails_for_another_reason_leads_to_the_full_run(
    chain: ProjectStore,
) -> None:
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), causes(ST, FORBIDDEN), *green(1, 2, 3))
    sandbox.add_probe(causes(ST, dict.fromkeys(ST_IDS[:2], "no employee to edit")))
    sandbox.add(*system_green())
    result = run_impl(chain, models(named(1)).picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert system_runs(sandbox) == 2


def no_gain(chain: ProjectStore) -> tuple[ImplResult, FakeSandbox]:
    """The first fix brings a case, the next two do not help."""
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), causes(ST, FORBIDDEN), *green(1, 2, 3))
    left = {tc: FORBIDDEN[tc] for tc in ST_IDS[1:]}
    sandbox.add_probe(run(ST, passed=ST_IDS[:1], failed=ST_IDS[1:2]))
    sandbox.add(run(IT, passed=IT_IDS), causes(ST, left, ST_IDS[:1]))
    for _ in range(2):
        sandbox.add(*green(1, 2, 3))
        sandbox.add_probe(causes(ST, {tc: left[tc] for tc in ST_IDS[1:3]}))
    team = models(named(1), named(2), named(3))
    return run_impl(chain, team.picker(), sandbox, stack=NEST), sandbox


@pytest.mark.usefixtures("count_upgrades")
def test_two_fixes_without_gain_end_the_step_with_the_best_state(chain: ProjectStore) -> None:
    result, sandbox = no_gain(chain)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.escalations[0].startswith("system: 2 fixes in a row without more passing cases")
    assert result.system["best"] == 11 and result.system["no_gain"] == 2
    assert "Fix1" in code(chain)  # not the changes that did not help
    assert system_runs(sandbox) == 2
    stops = (chain.path / "runs" / result.run_id / "stops.jsonl").read_text()
    assert "3 ST case(s), setup" in json.loads(stops)["evidence"]


@pytest.mark.usefixtures("count_upgrades")
def test_a_resume_does_not_start_the_count_again(
    chain: ProjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, _ = no_gain(chain)
    left = {tc: FORBIDDEN[tc] for tc in ST_IDS[1:]}

    def again(*fixes: object) -> tuple[ImplResult, Models]:
        team, sandbox = models(), FakeSandbox()
        team.fakes["std"].responses = list(fixes)  # type: ignore[arg-type]
        sandbox.add(run(SandboxStep.TYPECHECK), run(IT, passed=IT_IDS))
        sandbox.add(causes(ST, left, ST_IDS[:1]), *green(1, 2, 3), *system_green())
        team.fakes["strong"].responses = [OK] * 4
        resume = Resume(first.run_id)
        return run_impl(chain, team.picker(), sandbox, resume=resume), team

    second, team = again()
    assert second.escalations[-1].startswith("system: 2 fixes in a row without")
    assert all(not fake.calls for fake in team.fakes.values())  # no model was asked
    monkeypatch.setattr(impl_system, "harness_version", lambda: "a new harness")
    third, _ = again(named(4))
    assert third.status is TeamRunStatus.DONE, third.escalations


def test_a_change_no_test_ran_on_is_not_kept_by_a_stop(chain: ProjectStore) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_max_attempts": 1}))
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), causes(ST, FORBIDDEN))
    sandbox.add(run(SandboxStep.TYPECHECK), run(SandboxStep.LINT, exit_code=1))
    result = run_impl(chain, models(named(1)).picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.system["no_gain"] == 0  # a gate refused it: only the attempt counts
    assert "Fix1" not in code(chain)


def test_a_regression_goes_back_to_the_last_full_run(chain: ProjectStore) -> None:
    """A change whose first cases failed is not kept below a fix that breaks a passing case."""
    sandbox = slices_green()
    sandbox.add(run(IT, passed=IT_IDS), causes(ST, FORBIDDEN))
    sandbox.add(*green(1, 2, 3))
    sandbox.add_probe(causes(ST, {tc: FORBIDDEN[tc] for tc in ST_IDS[:2]}))
    sandbox.add(*green(1, 2, 3))
    sandbox.add(run(IT, passed=IT_IDS[1:], failed=IT_IDS[:1]), run(ST, passed=ST_IDS))
    result = run_impl(chain, models(named(1), named(2)).picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.system["results"][IT_IDS[0]] == "passed"
    assert code(chain) == ""
