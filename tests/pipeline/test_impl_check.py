"""Preflight, check without a model, and the ledger in a run (spec 47 section 3)."""

import json
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from impl.test_docker_sandbox import FakeEngine
from implhelpers import ENV, IT_IDS, ST_IDS, run, system_green, ut
from masterba.cli import build_parser
from masterba.cli_sandbox import impl_check_cli, run_impl_cli
from masterba.impl.report import get_report
from masterba.impl.sandbox import FakeSandbox, SandboxStep
from masterba.llm import FakeLLM, LLMError
from masterba.models.enums import TeamRunStatus
from masterba.pipeline import run_impl
from masterba.pipeline.impl_check import check_code
from masterba.rendering.code_report import code_report_workbook
from masterba.trace_store import InvalidDocumentError, ProjectStore
from pipeline.test_impl_pipeline import NEST, UNIT, happy_models, happy_sandbox

ALL_UT = ut(1, 2, 3)


def state(store: ProjectStore) -> str:
    out = subprocess.run(
        ["git", "status", "--porcelain", "--ignored"],
        cwd=store.root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=store.root, capture_output=True, text=True, check=True
    ).stdout
    return head + out


def built(chain: ProjectStore) -> None:
    result = run_impl(chain, happy_models().picker(), happy_sandbox(), stack=NEST)
    assert result.status is TeamRunStatus.DONE, result.escalations


def test_a_dead_model_stops_the_command_before_a_run_is_opened(
    chain: ProjectStore, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    for key, value in ENV.items():
        monkeypatch.setenv(key, value)
    before = state(chain)
    runs = sorted((chain.path / "runs").glob("*"))
    dead = FakeLLM([], probe_error=LLMError("model request failed: 402 no credits"))
    args = build_parser().parse_args(
        ["run", "impl", "--project", "PRJ-001", "--stack", "nestjs-react"]
    )
    code = run_impl_cli(
        args, chain, lambda n: dead if n == "light" else FakeLLM([]), engine=FakeEngine()
    )
    out = json.loads(capsys.readouterr().out)
    assert code == 1
    assert (out["status"], out["stop_reason"]) == ("not_started", "unreachable")
    assert out["models"] == {"light": "model request failed: 402 no credits"}
    assert sorted((chain.path / "runs").glob("*")) == runs and state(chain) == before


def test_a_run_writes_its_ledger_and_the_report_sums_it(chain: ProjectStore) -> None:
    built(chain)
    report = get_report(chain)
    rows = {(c.by, c.name): c for c in report.calls}
    assert rows["stage", "readiness"].calls == 1
    assert rows["stage", "plan"].calls == 1
    assert rows["stage", "slices"].calls == 11  # test writer, coder and reviewer per slice
    assert rows["slice", "SL-02"].calls == 5  # and the file scout for each writer
    assert rows["role", "e2e-writer"].calls == 1
    assert rows["role", "coder"].chars > 0 and rows["role", "coder"].tokens_in == 300
    assert report.stops == {}
    ledger = chain.path / "runs" / report.run_id / "calls.jsonl"
    assert len(ledger.read_text().splitlines()) == sum(
        c.calls for c in report.calls if c.by == "stage"
    )
    assert "AI呼び出し" in code_report_workbook(chain, report).sheetnames


def test_the_check_groups_failures_by_cause_and_writes_nothing(chain: ProjectStore) -> None:
    built(chain)
    before = state(chain)
    sandbox = FakeSandbox()
    sandbox.add(
        run(SandboxStep.TYPECHECK),
        run(SandboxStep.LINT, exit_code=1),
        run(UNIT, passed=ALL_UT),
        run(SandboxStep.COVERAGE),
        run(SandboxStep.TEST_IT, passed=IT_IDS[1:], failed=IT_IDS[:1]),
        run(SandboxStep.TEST_ST, failed=ST_IDS),
    )
    report = check_code(chain, sandbox)
    assert {x.name: x.passed for x in report.levels} == {
        "typecheck": True,
        "lint": False,
        "UT": True,
        "gates": True,
        "IT": False,
        "ST": False,
    }
    data = report.to_json()
    assert [c["count"] for c in data["causes"]] == sorted([1, len(ST_IDS)], reverse=True)
    assert {c["level"] for c in data["causes"]} == {"IT", "ST"}
    assert state(chain) == before


def test_the_check_goes_on_after_a_failed_level_and_reads_every_file(chain: ProjectStore) -> None:
    built(chain)
    workspace: Path = chain.path / "code" / "workspace"
    (workspace / "backend/src/access/application/extra.ts").write_text("export const x = 1;\n")
    sandbox = FakeSandbox()  # unit tests have no result, so coverage is not run
    report = check_code(chain, sandbox)
    assert not report.passed
    gates = next(x for x in report.levels if x.name == "gates")
    assert "extra.ts: no @trace header" in gates.output
    steps = [step for _, step, _ in sandbox.calls]
    assert SandboxStep.COVERAGE not in steps and SandboxStep.TEST_ST in steps
    assert "no scripted result" in next(x for x in report.levels if x.name == "UT").output


def test_impl_check_needs_no_model(
    chain: ProjectStore, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(InvalidDocumentError, match="no stack chosen"):
        impl_check_cli(chain, engine=FakeEngine())
    built(chain)
    sandbox = FakeSandbox()
    sandbox.add(
        run(SandboxStep.TYPECHECK),
        run(SandboxStep.LINT),
        run(UNIT, passed=ALL_UT),
        run(SandboxStep.COVERAGE),
        *system_green(),
    )
    monkeypatch.setattr("masterba.cli_sandbox.DockerSandbox", lambda *_: sandbox)
    args = build_parser().parse_args(["impl-check", "--project", "PRJ-001"])
    assert args.command == "impl-check"
    code = impl_check_cli(chain, engine=FakeEngine())
    out = json.loads(capsys.readouterr().out)
    assert (code, out["passed"], out["causes"]) == (0, True, []), out
    assert impl_check_cli(chain) == 1  # no Docker


def test_a_stop_is_written_with_its_class(
    chain: ProjectStore, chain_commits: Callable[[], list[str]]
) -> None:
    models = happy_models()
    models.fakes["light"].responses = [LLMError("model request failed: gone")]
    with pytest.raises(LLMError):
        run_impl(chain, models.picker(), happy_sandbox(), stack=NEST)
    stops = next((chain.path / "runs").glob("*/stops.jsonl")).read_text().splitlines()
    assert [json.loads(line)["class"] for line in stops] == ["model"]
