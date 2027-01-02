import json
import re
from collections.abc import Callable

import pytest

from impl.test_docker_sandbox import FakeEngine
from implhelpers import (
    ENV,
    IT_IDS,
    OK,
    ST_IDS,
    Reader,
    Scout,
    code_for,
    demo_architecture,
    e2e_tests,
    green,
    run,
    slice_tests,
    system_green,
    ut,
)
from masterba.cli import build_parser
from masterba.cli_sandbox import run_impl_cli
from masterba.impl.agents import CodeChanges, FileChanges, FileWrite
from masterba.impl.docker_sandbox import image_tag
from masterba.impl.sandbox import FakeSandbox, SandboxResult, SandboxStep
from masterba.impl.stack import STACKS_DIR
from masterba.impl.tiers import ModelPicker
from masterba.llm import LLM, FakeLLM, LLMOutputError
from masterba.models import StackChoice
from masterba.models.enums import ItemStatus, TeamRunStatus
from masterba.pipeline import Resume, run_impl
from masterba.trace_store import (
    InvalidDocumentError,
    ProjectStore,
    get_code_index,
    get_config,
    set_config,
)

NEST = StackChoice(profile="nestjs-react")
UNIT = SandboxStep.TEST_UNIT


class Models:
    """One scripted model per tier name, as the picker asks for them."""

    def __init__(self, strong: list[object], std: list[object], light: list[object]) -> None:
        self.fakes = {
            "strong": FakeLLM(strong),  # type: ignore[arg-type]
            "std": FakeLLM(std),  # type: ignore[arg-type]
            "light": FakeLLM(light),  # type: ignore[arg-type]
            "reader": Reader(),
            "scout": Scout(),
        }

    def picker(self) -> ModelPicker:
        def factory(name: str) -> LLM:
            return self.fakes[name]

        return ModelPicker(factory, ENV)


def happy_sandbox() -> FakeSandbox:
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3))
    sandbox.add(*system_green())
    return sandbox


def happy_models() -> Models:
    return Models(
        strong=[demo_architecture(), OK, OK, OK, OK],
        std=[code_for(1), code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )


def test_a_fake_run_goes_red_then_green_per_slice_and_commits(
    chain: ProjectStore, chain_commits: Callable[[], list[str]]
) -> None:
    models, sandbox = happy_models(), happy_sandbox()
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.done == ("SL-01", "SL-02", "SL-03") == result.slices
    run_id = result.run_id
    assert chain_commits()[:10] == [
        f"run(PRJ-001): {run_id} done",
        "doc(PRJ-001): create DOC-TEST_ST-0001 v2",
        "doc(PRJ-001): create DOC-TEST_IT-0001 v2",
        "doc(PRJ-001): create DOC-TEST_UT-0001 v2",
        f"code(PRJ-001): implement {run_id} (nestjs-react, 3 slices)",
        f"code(PRJ-001): system tests {run_id}",
        f"code(PRJ-001): checkpoint {run_id} SL-03",
        f"code(PRJ-001): checkpoint {run_id} SL-02",
        f"code(PRJ-001): checkpoint {run_id} SL-01",
        f"code(PRJ-001): domain model {run_id} (nestjs-react, 2 contexts, 3 slices)",
    ]
    steps = [step for _, step, _ in sandbox.calls]
    slice_steps = [UNIT, SandboxStep.TYPECHECK, SandboxStep.LINT, UNIT, SandboxStep.COVERAGE] * 3
    assert steps == [
        *slice_steps,
        SandboxStep.TYPECHECK,
        SandboxStep.TEST_IT,
        SandboxStep.TEST_ST,
        SandboxStep.MIGRATION,
    ]
    assert result.system["results"] == {tc: "passed" for tc in [*IT_IDS, *ST_IDS]}
    assert result.system["fix_attempts"] == 0
    code = chain.path / "code"
    assert json.loads((code / "stack.json").read_text()) == {
        "profile": "nestjs-react",
        "options": {"database": "postgresql", "frontend": "react"},
    }
    assert "```mermaid" in (code / "domain-model.md").read_text()
    workspace = code / "workspace"
    assert (workspace / "backend/src/order-history/domain/.gitkeep").is_file()
    assert (workspace / "backend/src/identity/domain/user.ts").is_file()
    units = {u.path: u for u in get_code_index(chain).units}
    service = units["backend/src/access/application/slice1.service.ts"]
    assert service.design_refs == ["DOC-DETAIL_DESIGN-0001#item.1"]
    spec = units["backend/test/unit/access/slice1.spec.ts"]
    assert spec.test_ids == ["TC-UT-0001", "TC-UT-0002", "TC-UT-0004"]
    assert all(u.status is ItemStatus.ACTIVE for u in units.values())
    assert result.code_units == len(units)
    assert result.tokens_by_model == {
        "scout": 300,
        "strong": 750,
        "light": 600,
        "std": 450,
        "reader": 150,
    }
    assert "e2e/tests/system.e2e.ts" in units
    assert units["e2e/tests/system.e2e.ts"].test_ids == ST_IDS
    # The test writer saw its slice, the conventions and the workspace; the coder its tests.
    light, std = models.fakes["light"], models.fakes["std"]
    assert "Slice SL-02: Password reset" in light.calls[1].user
    assert "TC-UT-0003 [UT]" in light.calls[1].user
    assert "Conventions: nestjs-react" in light.calls[0].system
    assert 'file path="backend/test/unit/access/slice1.spec.ts"' in std.calls[0].user
    summary = json.loads((chain.path / "runs" / run_id / "team-summary.json").read_text())
    assert summary["stage"] == "CODE"
    with pytest.raises(InvalidDocumentError, match="already has code"):
        run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)


@pytest.mark.usefixtures("count_upgrades")
def test_the_coder_moves_to_the_strong_tier_after_two_failures(chain: ProjectStore) -> None:
    models = Models(
        strong=[demo_architecture(), code_for(1), OK, OK, OK, OK],
        std=[code_for(1), code_for(1), code_for(2), code_for(3, "order-history")],
        light=[slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()],
    )
    broken = SandboxResult(
        step=SandboxStep.TYPECHECK,
        exit_code=2,
        stdout="src/x.ts(1,1): error TS2304: Cannot find name 'Account'.",
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, failed=ut(1)), broken, broken, *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"] == {
        "red_attempts": 1,
        "green_attempts": 3,
        "upgraded": ["coder"],
        "review_rounds": 1,
        "questions": 0,
        "gate_failures": 0,
        "advisories": [],
        "carried": [],
        "repeated": [],
        "fixed": [],
    }
    assert result.stats["SL-02"]["upgraded"] == []
    strong = models.fakes["strong"]
    assert [c.tool_name for c in strong.calls][:3] == [
        "submit_architecture",
        "submit_code",
        "submit_code_review",
    ]
    assert "TS2304" in strong.calls[1].user


def test_a_bad_red_goes_back_to_the_test_writer(chain: ProjectStore) -> None:
    no_names = FileChanges(
        files=[slice_tests(1).files[0].model_copy(update={"content": "it('x', () => 0);"})]
    )
    models = happy_models()
    models.fakes["strong"] = FakeLLM([demo_architecture(), slice_tests(1), OK, OK, OK, OK])
    models.fakes["light"] = FakeLLM(
        [no_names, slice_tests(1), slice_tests(2), slice_tests(3, "order-history"), e2e_tests()]
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1)))  # already passes: proves nothing
    sandbox.add(run(UNIT, failed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["red_attempts"] == 3
    assert result.stats["SL-01"]["upgraded"] == ["test-writer"]
    assert "TC-UT-0001 has no test named after it" in models.fakes["light"].calls[1].user
    strong = models.fakes["strong"]
    assert "TC-UT-0001 already passes" in strong.calls[1].user


def test_a_behaviour_already_built_is_confirmed_green_after_two_equal_passes(
    chain: ProjectStore,
) -> None:
    models = happy_models()
    models.fakes["strong"] = FakeLLM([demo_architecture(), OK, OK, OK, OK])
    models.fakes["light"] = FakeLLM(
        [
            slice_tests(1),
            slice_tests(1),
            slice_tests(2),
            slice_tests(3, "order-history"),
            e2e_tests(),
        ]
    )
    sandbox = FakeSandbox()
    sandbox.add(run(UNIT, passed=ut(1)), run(UNIT, passed=ut(1)), *green(1))
    sandbox.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    sandbox.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    result = run_impl(chain, models.picker(), sandbox, stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    assert result.stats["SL-01"]["red_attempts"] == 2


@pytest.mark.usefixtures("count_upgrades")
def test_an_escalated_run_resumes_after_its_last_green_slice(
    chain: ProjectStore, chain_commits: Callable[[], list[str]]
) -> None:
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
    assert first.status is TeamRunStatus.ESCALATED
    assert first.done == ("SL-01",)
    assert first.escalations == ("SL-02: still not green after 4 attempts of the coder",)
    assert chain_commits()[1] == f"code(PRJ-001): checkpoint {first.run_id} SL-01"
    assert get_code_index(chain).units == []
    leftover = chain.path / "code/workspace/backend/src/half-written.ts"
    leftover.write_text("export const x = 1;\n", encoding="utf-8")  # the stopped slice's code
    assert (chain.path / "code/workspace/backend/src/half-written.ts").exists()
    models.fakes["light"] = FakeLLM([slice_tests(2), slice_tests(3, "order-history"), e2e_tests()])
    models.fakes["std"] = FakeLLM([code_for(2), code_for(3, "order-history")])
    models.fakes["strong"] = FakeLLM([OK, OK, OK])
    again = FakeSandbox()
    again.add(run(UNIT, passed=ut(1), failed=ut(2)), *green(1, 2))
    again.add(run(UNIT, passed=ut(1, 2), failed=ut(3)), *green(1, 2, 3), *system_green())
    second = run_impl(chain, models.picker(), again, resume=Resume(first.run_id))
    assert second.status is TeamRunStatus.DONE, second.escalations
    assert second.run_id == first.run_id
    assert second.done == ("SL-01", "SL-02", "SL-03")
    assert chain_commits()[0] == f"run(PRJ-001): {first.run_id} done (resumed)"
    assert not leftover.exists()  # spec 44 section 10.2: resume starts from the checkpoint


def test_an_architect_that_never_passes_its_gate_escalates_without_code(
    chain: ProjectStore,
) -> None:
    bad = demo_architecture().model_copy(update={"left_out": []})
    models = Models(strong=[bad, bad, bad], std=[], light=[])
    result = run_impl(chain, models.picker(), FakeSandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert re.search(r"failed its gate 3 times: .*item\.4", result.escalations[0])
    assert "is in no slice and not left out" in models.fakes["strong"].calls[1].user
    assert not (chain.path / "code").exists()


def test_a_stack_is_needed_on_the_first_run(chain: ProjectStore) -> None:
    with pytest.raises(InvalidDocumentError, match="no stack chosen"):
        run_impl(chain, happy_models().picker(), FakeSandbox())


def test_refused_changes_and_unreadable_answers_go_back_as_feedback(chain: ProjectStore) -> None:
    sneaky = CodeChanges(
        files=[FileWrite(path="backend/test/unit/access/slice1.spec.ts", content="it.skip('x')")]
    )
    models = happy_models()
    models.fakes["std"] = FakeLLM(
        [
            sneaky,
            LLMOutputError("no tool call", 10, 5),
            code_for(2),
            code_for(3, "order-history"),
        ]
    )
    models.fakes["strong"] = FakeLLM([demo_architecture(), code_for(1), OK, OK, OK, OK])
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations
    std = models.fakes["std"]
    assert "the coder may not change tests" in std.calls[1].user
    # Spec 51 section 4: the reason itself, not only that there was one.
    assert "could not be used: no tool call" in models.fakes["strong"].calls[1].user
    assert result.stats["SL-01"]["green_attempts"] == 3
    assert result.tokens_by_model["std"] == 3 * 150 + 15


def test_the_token_budget_stops_the_run(chain: ProjectStore) -> None:
    set_config(chain, get_config(chain).model_copy(update={"impl_token_budget": 200}))
    models = happy_models()
    result = run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.ESCALATED
    assert result.escalations[0].startswith("token budget exhausted")
    assert result.done == ()


def test_run_impl_builds_the_image_and_runs_the_team(
    chain: ProjectStore, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    fakes = {
        "strong": FakeLLM([demo_architecture(), OK, OK, OK, OK]),
        "std": FakeLLM([code_for(1), code_for(2), code_for(3, "order-history")]),
        "reader": Reader(),
        "scout": Scout(),
        "light": FakeLLM([slice_tests(1), slice_tests(2), slice_tests(3, "order-history")]),
    }
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    made: list[str] = []

    def sandbox(profile: object, tag: str, engine: object) -> FakeSandbox:
        made.append(tag)
        return happy_sandbox()

    monkeypatch.setattr("masterba.cli_sandbox.DockerSandbox", sandbox)
    engine = FakeEngine()
    args = build_parser().parse_args(
        [
            "run",
            "impl",
            "--project",
            "PRJ-001",
            "--stack",
            "nestjs-react",
            "--option",
            "frontend=none",
        ]
    )
    assert run_impl_cli(args, chain, fakes.__getitem__, engine=engine) == 0
    out = json.loads(capsys.readouterr().out)
    assert (out["status"], out["done"]) == ("done", ["SL-01", "SL-02", "SL-03"])
    assert [c for c, _ in engine.calls] == ["ping", "build"]
    assert made == [image_tag(STACKS_DIR / "nestjs-react")]
    stack = json.loads((chain.path / "code" / "stack.json").read_text())
    assert stack["options"]["frontend"] == "none"
    again = build_parser().parse_args(["run", "impl", "--project", "PRJ-001", "--option", "a=b"])
    with pytest.raises(ValueError, match="--option needs --stack"):
        run_impl_cli(again, chain, fakes.__getitem__, engine=engine)


def test_run_impl_without_docker_fails_cleanly(
    chain: ProjectStore, capsys: pytest.CaptureFixture[str]
) -> None:
    args = build_parser().parse_args(
        ["run", "impl", "--project", "PRJ-001", "--stack", "nestjs-react"]
    )
    assert run_impl_cli(args, chain, lambda _: FakeLLM([])) == 1
    assert "error" in capsys.readouterr().err
    resume = build_parser().parse_args(["run", "impl", "--project", "PRJ-001"])
    with pytest.raises(InvalidDocumentError, match="no stack chosen"):
        run_impl_cli(resume, chain, lambda _: FakeLLM([]))
