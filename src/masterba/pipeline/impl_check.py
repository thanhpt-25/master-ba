"""`masterba impl-check`: the state of the generated code without a model (spec 47 section 3).

Runs the type check, lint, unit tests, code gates, IT and ST on the workspace as it is and groups
the failing cases by cause. Nothing is written to the project, so it can run before a paid resume.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from masterba.impl.causes import Cause, failures_of, group_causes
from masterba.impl.code_gates import check_coverage, snapshot
from masterba.impl.design_scope import design_scope
from masterba.impl.sandbox import Limits, Sandbox, SandboxResult, SandboxStep
from masterba.impl.stack import STACKS_DIR, StackProfile, load_profile
from masterba.impl.workspace import code_dir, workspace_dir, workspace_files
from masterba.models import DomainModel, StackChoice
from masterba.models.enums import Level
from masterba.models.sandbox_clock import SandboxClock
from masterba.pipeline.impl import api_texts, design_lines, load_inputs, scope_texts
from masterba.pipeline.impl_readiness import manual_cases
from masterba.team.impl_loop import failure_text, static_gates
from masterba.trace_store import InvalidDocumentError, ProjectStore, get_config

OUTPUT_CHARS = 3000


@dataclass(frozen=True)
class LevelCheck:
    name: str  # typecheck, lint, UT, gates, IT or ST
    passed: bool
    seconds: float = 0.0
    total: int = 0  # test cases of the level; 0 for a step that is no test
    ok: int = 0
    output: str = ""  # what a failed step printed, or the problems of the gates


@dataclass(frozen=True)
class CheckReport:
    levels: tuple[LevelCheck, ...]
    causes: tuple[Cause, ...] = ()

    @property
    def passed(self) -> bool:
        return all(level.passed for level in self.levels)

    def to_json(self) -> dict[str, Any]:
        rows = []
        for level in self.levels:
            row: dict[str, Any] = {"level": level.name, "passed": level.passed}
            if level.total:
                row["cases"] = f"{level.ok}/{level.total}"
            row["seconds"] = level.seconds
            if level.output:
                row["output"] = level.output
            rows.append(row)
        return {
            "check": "CODE",
            "passed": self.passed,
            "levels": rows,
            "causes": [c.to_json() for c in self.causes],
        }


def _output(result: SandboxResult) -> str:
    if result.timed_out:
        return f"the {result.step.value} step ran out of time after {result.seconds:.0f} s"
    return failure_text(result)[-OUTPUT_CHARS:]


def _step(name: str, result: SandboxResult) -> LevelCheck:
    text = "" if result.passed else _output(result)
    return LevelCheck(name, result.passed, result.seconds, output=text)


def _tests(
    name: str, result: SandboxResult, wanted: Sequence[str]
) -> tuple[LevelCheck, dict[str, str]]:
    """One test level: the cases that pass, and the message of each that does not."""
    failures = failures_of(result, wanted)
    # a failed step that blames no single case (a suite that did not load) shows its output
    silent = not result.passed and not result.cases
    level = LevelCheck(
        name,
        result.passed and not failures,
        result.seconds,
        len(wanted),
        len(wanted) - len(failures),
        _output(result) if silent or result.timed_out else "",
    )
    return level, failures


def _gates(
    store: ProjectStore,
    profile: StackProfile,
    stack_dir: Path,
    workspace: Path,
    coverage: SandboxResult | None,
) -> LevelCheck:
    """The code gates over every file that differs from the stack's scaffold."""
    scaffold = stack_dir / "scaffold"
    before = snapshot(scaffold, workspace_files(scaffold))
    now = snapshot(workspace, workspace_files(workspace))
    touched = sorted(p for p, text in now.items() if before.get(p) != text)
    inputs = load_inputs(store)
    lines = design_lines(inputs)
    model = DomainModel.model_validate_json(
        (code_dir(store.path) / "domain-model.json").read_text(encoding="utf-8")
    )
    report = static_gates(
        workspace,
        profile,
        touched,
        before,
        design_refs=set(lines),
        domain_refs={e.ref for e in model.elements()},
        scope=design_scope(scope_texts(store, inputs, lines), api_texts(inputs, lines)),
    )
    if coverage is not None:
        report.extend(check_coverage(profile, coverage, touched, failure_text(coverage)))
    seconds = coverage.seconds if coverage is not None else 0.0
    return LevelCheck("gates", report.passed, seconds, output="\n".join(report.problems))


def check_code(
    store: ProjectStore,
    sandbox: Sandbox,
    *,
    stacks_dir: Path = STACKS_DIR,
    limits: Limits | None = None,
) -> CheckReport:
    """Run every level, also after one failed, and group the failing cases by cause."""
    code, workspace = code_dir(store.path), workspace_dir(store.path)
    if not workspace.is_dir() or not (code / "domain-model.json").is_file():
        raise InvalidDocumentError("the project has no generated code; run `masterba run impl`")
    choice = StackChoice.model_validate_json((code / "stack.json").read_text(encoding="utf-8"))
    profile = load_profile(stacks_dir, choice.profile)
    frontend = profile.resolve(choice).options.get("frontend", "react") != "none"
    config = get_config(store)
    bounds = replace(limits or Limits(), clock=SandboxClock(config.sandbox_clock, config.time_zone))
    manual = {m.test_id for m in manual_cases(store)}
    cases = [c for c in load_inputs(store).cases if c.test_id not in manual]

    def run(step: SandboxStep, only: Sequence[str] = ()) -> SandboxResult:
        return sandbox.run(workspace, step, bounds, only)

    def ids(level: Level) -> list[str]:
        return sorted(c.test_id for c in cases if c.level is level)

    levels = [
        _step("typecheck", run(SandboxStep.TYPECHECK)),
        _step("lint", run(SandboxStep.LINT)),
    ]
    unit = run(SandboxStep.TEST_UNIT)
    level, failures = _tests("UT", unit, ids(Level.UT))
    levels.append(level)
    coverage = run(SandboxStep.COVERAGE) if unit.passed else None
    levels.append(_gates(store, profile, stacks_dir / profile.id, workspace, coverage))
    for name, step, wanted in (
        ("IT", SandboxStep.TEST_IT, ids(Level.IT)),
        ("ST", SandboxStep.TEST_ST, ids(Level.ST) if frontend else []),
    ):
        if wanted:
            level, failed = _tests(name, run(step, wanted if manual else ()), wanted)
            levels.append(level)
            failures |= failed
    return CheckReport(tuple(levels), tuple(group_causes(failures)))


__all__ = ["CheckReport", "LevelCheck", "check_code"]
