"""The TDD loop of the implementation team, one slice at a time (spec 44 section 4.3).

For each slice: the test writer writes failing tests (red), the coder writes code until every
test written so far passes (green), then the slice is checkpointed. Code gates and review come
in PR 44.4; frontend slices, IT and ST in 44.5.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any

from pydantic import Field

from masterba.impl.agents import FileChanges, write_code, write_tests
from masterba.impl.architecture import Architecture
from masterba.impl.sandbox import Limits, Sandbox, SandboxResult, SandboxStep, cut
from masterba.impl.stack import StackProfile
from masterba.impl.tiers import UPGRADE_AFTER, ModelPicker, Role
from masterba.impl.workspace import (
    CODER,
    TEST_WRITER,
    ChangeRefused,
    apply_changes,
    change_problems,
    files_view,
    tests_naming,
    workspace_files,
)
from masterba.impl.workspace import Role as WriteRole
from masterba.llm import LLM, LLMOutputError, LLMResult
from masterba.models import DomainModel, Slice, TestCaseItem
from masterba.models.base import FrozenModel
from masterba.models.enums import Level, TestResult
from masterba.models.ids import SliceId
from masterba.team.models import MessageType, TaskStatus
from masterba.team.workspace import RecordingLLM, Team

CASE_OUTPUT_CHARS = 4_000  # runner output per failing test shown to the coder
RUN_OUTPUT_CHARS = 8_000  # tail of a step's stdout and stderr
GREEN_STEPS = (SandboxStep.TYPECHECK, SandboxStep.LINT, SandboxStep.TEST_UNIT)
DEFAULT_MAX_ATTEMPTS = 4


@dataclass
class SliceStats:
    red_attempts: int = 0
    green_attempts: int = 0
    upgraded: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "red_attempts": self.red_attempts,
            "green_attempts": self.green_attempts,
            "upgraded": list(self.upgraded),
        }


@dataclass
class ImplContext:
    team: Team
    picker: ModelPicker
    sandbox: Sandbox
    profile: StackProfile
    workspace: Path
    architecture: Architecture
    cases: dict[str, TestCaseItem]
    design_lines: dict[str, str]
    conventions: str
    # Called after a slice is green, to commit it (spec 44 section 2.4).
    checkpoint: Callable[[Slice, dict[str, SliceStats]], None]
    max_attempts: int = DEFAULT_MAX_ATTEMPTS
    limits: Limits = field(default_factory=Limits)
    stats: dict[str, SliceStats] = field(default_factory=dict)
    tokens_by_model: dict[str, int] = field(default_factory=dict)


class _Stop(Exception):
    """The run cannot go on (budget, unusable answers); the message is the escalation."""


def _call(
    ctx: ImplContext,
    role: Role,
    upgraded: bool,
    ask: Callable[[LLM], LLMResult[FileChanges]],
) -> FileChanges | None:
    team = ctx.team
    if team.budget_exhausted():
        raise _Stop(f"token budget exhausted ({team.tokens_used}/{team.token_budget})")
    model, llm = ctx.picker.llm(role, upgraded)
    try:
        result = ask(RecordingLLM(llm, team))
    except LLMOutputError as error:
        spent = error.input_tokens + error.output_tokens
        team.charge(spent)
        ctx.tokens_by_model[model] = ctx.tokens_by_model.get(model, 0) + spent
        team.log(f"{role.value}-unusable", str(error))
        return None
    spent = result.input_tokens + result.output_tokens
    team.charge(spent)
    ctx.tokens_by_model[model] = ctx.tokens_by_model.get(model, 0) + spent
    return result.value


def _contexts_of(model: DomainModel, item: Slice) -> list[str]:
    names = [
        c.name for c in model.contexts if any(r.startswith(f"{c.id}#") for r in item.domain_refs)
    ]
    return names or [c.name for c in model.contexts]


def _relevant_files(ctx: ImplContext, item: Slice) -> list[str]:
    rules = ctx.profile.workspace
    prefixes: list[str] = []
    for name in _contexts_of(ctx.architecture.model, item):
        folder = rules.folder(name)
        prefixes.append(rules.context_root.format(context=folder) + "/")
        prefixes.append(rules.unit_test_root.format(context=folder) + "/")
    shared = rules.context_root.format(context=rules.folder("shared")) + "/"
    wiring = rules.context_root.split("{context}", 1)[0]
    return [
        p
        for p in workspace_files(ctx.workspace)
        if any(p.startswith(x) for x in [*prefixes, shared])
        or (p.startswith(wiring) and "/" not in p[len(wiring) :])
    ]


def _case_line(case: TestCaseItem) -> str:
    steps = " ".join(f"{n}. {s}" for n, s in enumerate(case.steps, start=1))
    return (
        f"{case.test_id} [{case.level.value}] verifies {', '.join(case.verifies)} | "
        f"precondition: {case.precondition} | input: {case.input} | steps: {steps} | "
        f"expected: {case.expected}"
    )


def slice_brief(ctx: ImplContext, item: Slice, extra_files: Sequence[str] = ()) -> str:
    """What the test writer and the coder see of one slice."""
    model = ctx.architecture.model
    elements = {e.ref: e for e in model.elements()}
    lines = [f"## Slice {item.id}: {item.title}", ""]
    if item.depends_on:
        lines += [f"Builds on: {', '.join(item.depends_on)} (already green)", ""]
    lines += ["## Domain elements", ""]
    for ref in item.domain_refs:
        element = elements[ref]
        context = next(c for c in model.contexts if ref.startswith(f"{c.id}#"))
        rules = "; ".join(element.invariants)
        lines.append(
            f"- {ref} {element.kind.value} {element.name} (context {context.name}): "
            f"{element.description}{f' Invariants: {rules}' if rules else ''}"
        )
    lines += ["", "<design>"]
    lines += [ctx.design_lines.get(ref, ref) for ref in item.design_refs]
    lines += ["</design>", "", "<test_cases>"]
    lines += [_case_line(ctx.cases[tc]) for tc in item.test_ids if tc in ctx.cases]
    lines += ["</test_cases>", "", "## Stack conventions", "", ctx.conventions, ""]
    lines += ["## Workspace files", "", *workspace_files(ctx.workspace), ""]
    shown = list(dict.fromkeys([*extra_files, *_relevant_files(ctx, item)]))
    lines += ["## File contents", "", files_view(ctx.workspace, shown)]
    return "\n".join(lines)


def _ut_ids(item: Slice, cases: dict[str, TestCaseItem]) -> list[str]:
    return [tc for tc in item.test_ids if tc in cases and cases[tc].level is Level.UT]


def red_problems(
    profile: StackProfile, result: SandboxResult, ut_ids: Sequence[str], test_files: Sequence[str]
) -> list[str]:
    """Why a red run is not a valid red; empty when every new test fails for a good reason."""
    if result.timed_out:
        return ["the tests timed out; keep unit tests fast and free of waits"]
    by_tc = result.results_by_tc()
    problems = [
        f"{tc} already passes; a test must fail before the code exists"
        for tc in ut_ids
        if by_tc.get(tc) is TestResult.PASSED
    ]
    output = "\n".join([result.stdout, result.stderr, *(c.message for c in result.cases)])
    names = {Path(p).name for p in test_files}
    for pattern in profile.workspace.red_syntax:
        for line in output.splitlines():
            if re.search(pattern, line) and any(name in line for name in names):
                problems.append(f"a test file does not parse: {line.strip()[:300]}")
    if result.passed:
        missing = [tc for tc in ut_ids if tc not in by_tc]
        problems += [f"{tc}: no test with this id was run" for tc in missing]
    return list(dict.fromkeys(problems))


def failure_text(result: SandboxResult) -> str:
    """The runner output the coder gets for a failed step."""
    lines = [f"Step {result.step.value} failed (exit code {result.exit_code})."]
    if result.timed_out:
        lines.append("It timed out.")
    if result.result_error:
        lines.append(f"Its result file is missing or unreadable: {result.result_error}")
    for case in result.cases:
        if case.result in (TestResult.FAILED, TestResult.ERROR):
            lines.append(
                f"FAILED {case.classname} {case.name}: {cut(case.message, CASE_OUTPUT_CHARS)}"
            )
    tail = cut(f"{result.stdout}\n{result.stderr}".strip(), RUN_OUTPUT_CHARS)
    if tail:
        lines += ["Output:", tail]
    return "\n".join(lines)


def _apply(ctx: ImplContext, role: WriteRole, changes: FileChanges) -> tuple[list[str], list[str]]:
    problems = change_problems(ctx.profile, role, changes)
    if problems:
        return [], problems
    try:
        return apply_changes(ctx.workspace, ctx.profile, role, changes), []
    except ChangeRefused as refused:
        return [], [str(refused)]


def _red(ctx: ImplContext, item: Slice, stats: SliceStats) -> list[str]:
    """Run the test writer until the slice's tests are a valid red; returns the test files."""
    team = ctx.team
    wanted = list(item.test_ids)
    ut_ids = _ut_ids(item, ctx.cases)
    written: list[str] = []
    feedback: list[str] = []
    for attempt in range(1, ctx.max_attempts + 1):
        stats.red_attempts = attempt
        upgraded = attempt > UPGRADE_AFTER
        if upgraded and "test-writer" not in stats.upgraded:
            stats.upgraded.append("test-writer")
            team.emit(f"{team.run_id} {item.id}: test writer moved to the strong tier")
        brief = slice_brief(ctx, item, written)
        changes = _call(
            ctx,
            Role.TEST_WRITER,
            upgraded,
            partial(write_tests, brief=brief, feedback=tuple(feedback)),
        )
        if changes is None:
            feedback = ["your answer could not be read; call the tool with files and paths"]
            continue
        team.log("test-writer-files", changes.model_dump_json(indent=2))
        touched, problems = _apply(ctx, TEST_WRITER, changes)
        written = list(dict.fromkeys([*written, *touched]))
        named = tests_naming(ctx.workspace, written)
        problems += [f"{tc} has no test named after it" for tc in wanted if tc not in named]
        if not problems:
            result = ctx.sandbox.run(ctx.workspace, SandboxStep.TEST_UNIT, ctx.limits)
            team.log("red-run", failure_text(result))
            problems = red_problems(ctx.profile, result, ut_ids, written)
        if not problems:
            team.post(
                "test-writer",
                "coder",
                MessageType.DONE,
                None,
                f"{item.id}: {len(wanted)} test case(s) written and red",
            )
            return written
        feedback = problems
        team.post(
            "sandbox",
            "test-writer",
            MessageType.FEEDBACK,
            None,
            f"{item.id}: " + "; ".join(problems),
        )
    raise _Stop(
        f"{item.id}: the test writer did not reach a valid red in {ctx.max_attempts} attempts"
    )


def _green(
    ctx: ImplContext, item: Slice, stats: SliceStats, test_files: list[str], required: list[str]
) -> None:
    team = ctx.team
    feedback: list[str] = ["The tests of this slice fail; write the code that makes them pass."]
    for attempt in range(1, ctx.max_attempts + 1):
        stats.green_attempts = attempt
        upgraded = attempt > UPGRADE_AFTER
        if upgraded and "coder" not in stats.upgraded:
            stats.upgraded.append("coder")
            team.emit(f"{team.run_id} {item.id}: coder moved to the strong tier")
        brief = slice_brief(ctx, item, test_files)
        changes = _call(
            ctx,
            Role.CODER,
            upgraded,
            partial(write_code, brief=brief, feedback=tuple(feedback)),
        )
        if changes is None:
            feedback = ["your answer could not be read; call the tool with files and paths"]
            continue
        team.log("coder-files", changes.model_dump_json(indent=2))
        _, problems = _apply(ctx, CODER, changes)
        if problems:
            feedback = problems
            team.post(
                "sandbox", "coder", MessageType.FEEDBACK, None, f"{item.id}: " + "; ".join(problems)
            )
            continue
        failed: SandboxResult | None = None
        last: SandboxResult | None = None
        for step in GREEN_STEPS:
            last = ctx.sandbox.run(ctx.workspace, step, ctx.limits)
            if not last.passed:
                failed = last
                break
        if failed is None and last is not None:
            by_tc = last.results_by_tc()
            missing = [tc for tc in required if by_tc.get(tc) is not TestResult.PASSED]
            if not missing:
                return
            feedback = [f"{tc} did not pass ({(by_tc.get(tc) or 'not run')})" for tc in missing]
        else:
            assert failed is not None
            text = failure_text(failed)
            team.log("green-run", text)
            feedback = [text]
        team.post(
            "sandbox", "coder", MessageType.FEEDBACK, None, f"{item.id}: {cut(feedback[0], 500)}"
        )
    raise _Stop(f"{item.id}: still red after {ctx.max_attempts} attempts of the coder")


def run_slices(ctx: ImplContext, done: list[str]) -> list[str]:
    """Run every slice not in `done`, in plan order; returns the escalations (empty: all green)."""
    team = ctx.team
    required: list[str] = []
    for item in ctx.architecture.plan.slices:
        if item.id in done:
            required += _ut_ids(item, ctx.cases)
            continue
        stats = ctx.stats.setdefault(item.id, SliceStats())
        tests_task = team.add_task(f"{item.id} tests (red)", "test-writer")
        code_task = team.add_task(f"{item.id} code (green)", "coder", (tests_task,))
        team.begin_round()
        try:
            team.set_status(tests_task, TaskStatus.IN_PROGRESS)
            test_files = _red(ctx, item, stats)
            team.set_status(tests_task, TaskStatus.DONE)
            team.set_status(code_task, TaskStatus.IN_PROGRESS)
            required += _ut_ids(item, ctx.cases)
            _green(ctx, item, stats, test_files, required)
        except _Stop as stop:
            return [str(stop)]
        team.set_status(code_task, TaskStatus.DONE)
        done.append(item.id)
        ctx.checkpoint(item, ctx.stats)
        upgraded = f", upgraded: {', '.join(stats.upgraded)}" if stats.upgraded else ""
        team.post(
            "coder",
            "team",
            MessageType.DONE,
            None,
            f"{item.id} green after {stats.green_attempts} coder attempt(s){upgraded}",
        )
        team.emit(f"{team.run_id} {item.id}: green")
    return []


class ImplProgress(FrozenModel):
    """The slices a run finished, kept in its checkpoint so `--resume` skips them."""

    done: list[SliceId] = Field(default_factory=list)
    stats: dict[str, dict[str, Any]] = Field(default_factory=dict)


def progress_of(done: Sequence[str], stats: dict[str, SliceStats]) -> ImplProgress:
    return ImplProgress(done=list(done), stats={k: v.as_dict() for k, v in stats.items()})


def stats_from(data: dict[str, Any] | None) -> tuple[list[str], dict[str, SliceStats]]:
    if not data:
        return [], {}
    progress = ImplProgress.model_validate(data)
    return list(progress.done), {k: SliceStats(**v) for k, v in progress.stats.items()}


__all__ = [
    "DEFAULT_MAX_ATTEMPTS",
    "ImplContext",
    "SliceStats",
    "failure_text",
    "ImplProgress",
    "progress_of",
    "red_problems",
    "run_slices",
    "slice_brief",
    "stats_from",
]
