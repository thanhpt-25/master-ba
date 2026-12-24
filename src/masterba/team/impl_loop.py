"""The TDD loop of the implementation team, one slice at a time (spec 44 sections 4.3 to 4.5).

For each slice: the test writer writes failing tests (red), the coder writes code until every
test written so far passes and the code gates pass (green), the reviewer reads the slice's diff
and its blockers go back to the coder (refactor), then the slice is checkpointed. The coder may
ask the test writer about a test through the mailbox. After the last slice, `impl_system` runs
the integration and system tests.
"""

import posixpath
import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, Field

from masterba.agents.qa_reviewer import Checklist
from masterba.impl.agents import (
    CodeReview,
    CoderQuestion,
    FileChanges,
    answer_questions,
    review_code,
    write_code,
    write_tests,
)
from masterba.impl.architecture import Architecture
from masterba.impl.code_gates import (
    GateReport,
    check_auth_contract,
    check_coverage,
    check_imports,
    check_secrets,
    check_size,
    check_tests_untouched,
    check_trace,
    hashes,
    is_test_file,
    snapshot,
)
from masterba.impl.design_scope import DesignScope, check_scope
from masterba.impl.ledger import RunLedger
from masterba.impl.paths import layer_of
from masterba.impl.review import (
    MAX_REVIEW_ROUNDS,
    diff_text,
    issue_line,
    load_checklists,
    normalise,
    reviewer_system,
    settle,
    stalled,
)
from masterba.impl.sandbox import Limits, Sandbox, SandboxResult, SandboxStep, cut, tc_ids_in
from masterba.impl.stack import StackProfile
from masterba.impl.tiers import UPGRADE_AFTER, ModelPicker, Role
from masterba.impl.ui_gate import check_ui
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
from masterba.models import DomainModel, Layer, Slice, TestCaseItem
from masterba.models.base import FrozenModel
from masterba.models.enums import DocLanguage, Level, TestResult
from masterba.models.ids import SliceId
from masterba.team.models import MessageType, TaskStatus
from masterba.team.workspace import RecordingLLM, Team

CASE_OUTPUT_CHARS = 4_000  # runner output per failing test shown to the coder
RUN_OUTPUT_CHARS = 8_000  # tail of a step's stdout and stderr
GREEN_STEPS = (SandboxStep.TYPECHECK, SandboxStep.LINT, SandboxStep.TEST_UNIT)
DEFAULT_MAX_ATTEMPTS = 4
MAX_QUESTIONS = 2
# Spec 44 10.16: the decisions block of a brief is cut here (characters).
DECISION_LIMIT = 30_000  # questions of the coder to the test writer per slice
MAX_TEST_FIXES = 3  # test-only type or lint failures sent to the test writer per slice
MAX_ADVISORIES = 20  # advisories kept per slice in the checkpoint
_T = TypeVar("_T", bound=BaseModel)
GATE_STALL = 3  # green attempts in a row failing the gates without fewer problems


@dataclass
class SliceStats:
    red_attempts: int = 0
    green_attempts: int = 0
    upgraded: list[str] = field(default_factory=list)
    review_rounds: int = 0
    questions: int = 0
    gate_failures: int = 0
    advisories: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "red_attempts": self.red_attempts,
            "green_attempts": self.green_attempts,
            "upgraded": list(self.upgraded),
            "review_rounds": self.review_rounds,
            "questions": self.questions,
            "gate_failures": self.gate_failures,
            "advisories": list(self.advisories),
        }

    def advise(self, lines: Sequence[str]) -> None:
        for line in lines:
            if line not in self.advisories and len(self.advisories) < MAX_ADVISORIES:
                self.advisories.append(line)


@dataclass(frozen=True)
class ChangeBrief:
    """A run that applies a Decision Record (spec 44 section 10.1): what changed since the code."""

    changed_tests: frozenset[str]
    notes: dict[str, list[str]]
    # The slices that ran before and run again; the others in the plan are new work (10.3).
    redo: frozenset[str] = frozenset()
    dr_id: str = ""

    def to_json(self) -> dict[str, Any]:
        return {
            "dr_id": self.dr_id,
            "redo": sorted(self.redo),
            "changed_tests": sorted(self.changed_tests),
            "notes": self.notes,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> "ChangeBrief":
        return cls(
            frozenset(data.get("changed_tests", [])),
            {k: list(v) for k, v in (data.get("notes") or {}).items()},
            frozenset(data.get("redo", [])),
            str(data.get("dr_id", "")),
        )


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
    language: DocLanguage = DocLanguage.JA
    checklists: Sequence[Checklist] = field(default_factory=load_checklists)
    # The tokens each role spent on its last call: the estimate of its next one (spec 37 s. 3).
    last_cost: dict[str, int] = field(default_factory=dict)
    # False when the stack option `frontend` is `none`: no screens in the briefs, no ST step.
    frontend: bool = True
    # The latest result of every test case and the latest coverage per file (the report).
    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    coverage: dict[str, float] = field(default_factory=dict)
    tokens_by_role: dict[str, int] = field(default_factory=dict)
    # Set when the run applies a DR: only changed test cases are red, the brief shows the change.
    change: ChangeBrief | None = None
    # Approved decisions, one line each (spec 44 10.16): they win over the Basic Design.
    decisions: tuple[str, ...] = ()
    # Trace links of the design items: item to what it realizes or refines (spec 44 10.18).
    links: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # The routes and role codes the documents name (spec 45 section 5): the scope gate.
    scope: DesignScope = field(default_factory=DesignScope)
    # The slices the run split after a stall (spec 45 section 4.1): at most one re-plan a run.
    replanned: tuple[str, ...] = ()
    # Spec 47 section 3: one line per model call; the run's folder unless one is given.
    calls: RunLedger | None = None

    @property
    def ledger(self) -> RunLedger:
        if self.calls is None:
            self.calls = RunLedger(self.team.run_dir)
        return self.calls


def decision_lines(ctx: ImplContext) -> list[str]:
    """The block of decisions in force for a brief (spec 44 10.16); empty without any."""
    if not ctx.decisions:
        return []
    out = [
        "## Decisions in force",
        "",
        "A decision wins over the Basic Design when the two differ. Keep what it says.",
        "",
    ]
    used = 0
    for line in ctx.decisions:
        if used + len(line) > DECISION_LIMIT:
            break
        used += len(line)
        out.append(f"- {line}")
    return [*out, ""]


@dataclass
class _SliceState:
    """What the loop compares a slice against: the workspace before it and its test files."""

    before: dict[str, str]
    test_files: list[str] = field(default_factory=list)
    test_hashes: dict[str, str] = field(default_factory=dict)
    gate_counts: list[int] = field(default_factory=list)
    test_fixes: int = 0
    # spec 44 10.46: the failing cases of the last green run (case, head of message), and those
    # already put to the test writer for a repeated failure
    last_failures: frozenset[tuple[str, str]] = frozenset()
    disputed: set[str] = field(default_factory=set)
    # spec 44 10.26: False while the code is known not to compile (no undo for the type check)
    compiles: bool = True
    # spec 44 10.29: what the system step remembers across undone attempts
    earlier: list[str] = field(default_factory=list)
    undone: str = ""
    # spec 44 10.33: False from the start of a coder attempt until IT and ST ran on its result
    proven: bool = True
    # spec 44 10.34: the workspace when IT, ST and the unit tests were last green
    good: dict[str, str] | None = None
    # spec 47 section 6: True when the last fix reached IT or ST; the workspace of the last full
    # run of both; the workspace with the most passing cases, when it compiles
    tested: bool = False
    checked: dict[str, str] | None = None
    best: dict[str, str] | None = None


class _Stop(Exception):
    """The run cannot go on (budget, unusable answers); the message is the escalation."""


RESULT_STEPS = (SandboxStep.TEST_UNIT, SandboxStep.TEST_IT, SandboxStep.TEST_ST)


def run_step(ctx: ImplContext, step: SandboxStep) -> SandboxResult:
    """Run one sandbox step and keep its case results and coverage for the run's report."""
    result = ctx.sandbox.run(ctx.workspace, step, ctx.limits)
    if step in RESULT_STEPS:
        seconds: dict[str, float] = {}
        for case in result.cases:
            for tc in case.tc_ids:
                seconds[tc] = round(seconds.get(tc, 0.0) + case.seconds, 3)
        for tc, outcome in result.results_by_tc().items():
            ctx.results[tc] = {"result": outcome.value, "seconds": seconds.get(tc, 0.0)}
    elif step is SandboxStep.COVERAGE and result.coverage:
        ctx.coverage = dict(result.coverage)
    return result


def _spend(ctx: ImplContext, role: Role, model: str, spent: int) -> None:
    ctx.team.charge(spent)
    ctx.tokens_by_model[model] = ctx.tokens_by_model.get(model, 0) + spent
    ctx.tokens_by_role[role.value] = ctx.tokens_by_role.get(role.value, 0) + spent
    ctx.last_cost[role.value] = spent


def _call(
    ctx: ImplContext,
    role: Role,
    upgraded: bool,
    ask: Callable[[LLM], LLMResult[_T]],
) -> _T | None:
    team = ctx.team
    if team.budget_exhausted():
        raise _Stop(f"token budget exhausted ({team.tokens_used}/{team.token_budget})")
    estimate = ctx.last_cost.get(role.value, 0)
    if team.token_budget is not None and team.tokens_used + estimate > team.token_budget:
        raise _Stop(
            f"token budget would be exceeded ({team.tokens_used} + ~{estimate} > "
            f"{team.token_budget})"
        )
    model, llm = ctx.picker.llm(role, upgraded)
    try:
        result = ask(RecordingLLM(ctx.ledger.wrap(llm, role.value, model), team))
    except LLMOutputError as error:
        _spend(ctx, role, model, error.input_tokens + error.output_tokens)
        team.log(f"{role.value}-unusable", str(error))
        return None
    _spend(ctx, role, model, result.input_tokens + result.output_tokens)
    return _restore_written_secrets(ctx, result.value)


def _restore_written_secrets(ctx: ImplContext, value: _T) -> _T:
    """Spec 44 10.41: a masked secret that is already in the file it is written back to returns."""
    files = getattr(value, "files", None)
    if not files or not hasattr(value, "model_copy"):
        return value
    masker = ctx.team.masker
    fixed = []
    for item in files:
        path = ctx.workspace / item.path
        source = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        content = masker.restore_secrets(item.content, source) if source else item.content
        fixed.append(
            item.model_copy(update={"content": content}) if content != item.content else item
        )
    return value.model_copy(update={"files": fixed})


def _contexts_of(model: DomainModel, item: Slice) -> list[str]:
    names = [
        c.name for c in model.contexts if any(r.startswith(f"{c.id}#") for r in item.domain_refs)
    ]
    return names or [c.name for c in model.contexts]


def _relevant_files(ctx: ImplContext, item: Slice) -> list[str]:
    return _context_files(ctx, _contexts_of(ctx.architecture.model, item), tests=True)


def _context_files(ctx: ImplContext, names: Sequence[str], *, tests: bool) -> list[str]:
    rules = ctx.profile.workspace
    prefixes: list[str] = []
    for name in names:
        folder = rules.folder(name)
        prefixes.append(rules.context_root.format(context=folder) + "/")
        if tests:
            prefixes.append(rules.unit_test_root.format(context=folder) + "/")
    shared = [rules.context_root.format(context=rules.folder("shared")) + "/"]
    roots = [rules.context_root.split("{context}", 1)[0]]
    if ctx.frontend:
        prefixes += [rules.frontend_folder(n) + "/" for n in names]
        shared += [f"{rules.frontend_root}/{folder}/" for folder in rules.frontend_shared]
        roots.append(rules.frontend_root + "/")
    return [
        p
        for p in workspace_files(ctx.workspace)
        if any(p.startswith(x) for x in [*prefixes, *shared])
        or any(p.startswith(root) and "/" not in p[len(root) :] for root in roots)
        or _is_kit_source(ctx, p)
    ]


def _is_kit_source(ctx: ImplContext, path: str) -> bool:
    """Spec 46 section 11: the signatures of the kit parts are always in a screen's brief."""
    if not ctx.frontend:
        return False
    rules = ctx.profile.workspace
    folder = f"{rules.frontend_root}/{rules.frontend_kit}/"
    return (
        path.startswith(folder)
        and path.endswith((".ts", ".tsx"))
        and not path.endswith(".d.ts")
        and not is_test_file(path)
    )


def _show_rank(ctx: ImplContext, path: str, extra_files: Sequence[str]) -> int:
    """Spec 44 10.10: what the size limit of the brief drops last comes first."""
    if path in extra_files:
        return 0
    rules = ctx.profile.workspace
    if _is_kit_source(ctx, path):
        return 1
    if ctx.frontend:
        root = rules.frontend_root + "/"
        shared = [f"{root}{folder}/" for folder in rules.frontend_shared]
        if (path.startswith(root) and "/" not in path[len(root) :]) or path.startswith(
            tuple(shared)
        ):
            return 1
    return 3 if layer_of(ctx.profile, path) is Layer.TEST else 2


def _dependency_files(ctx: ImplContext, item: Slice) -> list[str]:
    """Production files of the slices `item` builds on, transitively (spec 44 10.5)."""
    slices = {s.id: s for s in ctx.architecture.plan.slices}
    seen: dict[str, Slice] = {}
    todo = list(item.depends_on)
    while todo:
        dep = slices.get(todo.pop())
        if dep is not None and dep.id not in seen and dep.id != item.id:
            seen[dep.id] = dep
            todo += dep.depends_on
    names = list(
        dict.fromkeys(n for dep in seen.values() for n in _contexts_of(ctx.architecture.model, dep))
    )
    return _context_files(ctx, names, tests=False)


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
    lines += ["</design>", ""]
    lines += _screen_lines(ctx, item)
    lines += ["<test_cases>"]
    lines += [_case_line(ctx.cases[tc]) for tc in item.test_ids if tc in ctx.cases]
    lines += ["</test_cases>", ""]
    lines += _change_lines(ctx, item)
    lines += decision_lines(ctx)
    lines += ["## Stack conventions", "", ctx.conventions, ""]
    lines += ["## Workspace files", "", *workspace_files(ctx.workspace), ""]
    shown = list(dict.fromkeys([*extra_files, *_relevant_files(ctx, item)]))
    shown += [f for f in _dependency_files(ctx, item) if f not in shown]
    shown.sort(key=lambda f: _show_rank(ctx, f, extra_files))
    if item.depends_on:
        lines += [
            "## File contents",
            "",
            "The files of the slices this one builds on are included. They exist already: call",
            "them by the names they export and do not invent another signature.",
            "",
        ]
    else:
        lines += ["## File contents", ""]
    lines += [files_view(ctx.workspace, shown)]
    return "\n".join(lines)


SCOPE_RULE = (
    "SCOPE (gate): add no HTTP route and no role code that the Detail Design, a test case or "
    "a decision in force does not name, and never widen who may call a route to make a test pass"
)


def review_rules(ctx: ImplContext) -> str:
    """The blocking checks of the review, shown to the coder before its first answer (10.6)."""
    rules = [
        f"- {c.id}: {c.text}"
        for checklist in ctx.checklists
        for c in checklist.checks
        if c.severity == "blocking"
    ]
    # Spec 45 section 5: a gate, not a review check, but the coder must know it first.
    rules.append(f"- {SCOPE_RULE}")
    return "\n".join(rules)


def _screen_lines(ctx: ImplContext, item: Slice) -> list[str]:
    """What to build for the screens of the slice's design items (spec 44 10.9)."""
    refs = [r for r in item.design_refs if " [screen] " in ctx.design_lines.get(r, "")]
    if not ctx.frontend or not refs:
        return []
    return [
        "## Screens to build",
        "",
        f"The design items {', '.join(refs)} are screens. Build each as a React component in "
        "the frontend folder of its context, register it in `App`, add the API client method it "
        "needs, and write its unit test in red like any other test. Use the Japanese labels "
        "of the design.",
        "",
    ]


def _is_redo(ctx: ImplContext, item: Slice) -> bool:
    """True when this slice was built before and the DR makes it run again (spec 44 10.3)."""
    return ctx.change is not None and item.id in ctx.change.redo


def _change_lines(ctx: ImplContext, item: Slice) -> list[str]:
    """The "what changed" block of a slice in a DR run; empty otherwise."""
    if not _is_redo(ctx, item):
        return []
    assert ctx.change is not None
    refs = [*item.design_refs, *(ctx.cases[t].item_id for t in item.test_ids if t in ctx.cases)]
    lines = [f"- {ref}: {note}" for ref in refs for note in ctx.change.notes.get(ref, [])]
    tests = sorted(set(item.test_ids) & ctx.change.changed_tests)
    out = ["## What changed", "", "The approved documents changed after this slice was built."]
    out.append("Change the code and tests to match; keep everything that did not change.")
    if tests:
        out.append(f"Test cases to update or add: {', '.join(tests)}")
    return [*out, *lines, ""]


def _ut_ids(item: Slice, cases: dict[str, TestCaseItem]) -> list[str]:
    return [tc for tc in item.test_ids if tc in cases and cases[tc].level is Level.UT]


_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
ALREADY_PASSES = "already passes; a test must fail before the code exists"


def plain(text: str) -> str:
    """The text without ANSI colour codes (spec 44 section 10.47)."""
    return _ANSI.sub("", text)


_LOAD_FAILURE = re.compile(
    r"error TS\d+|Cannot find module|ModuleNotFoundError|ImportError|Test suite failed to run"
)


def red_problems(
    profile: StackProfile,
    result: SandboxResult,
    ut_ids: Sequence[str],
    test_files: Sequence[str],
    ids_by_file: Mapping[str, Collection[str]] | None = None,
) -> list[str]:
    """Why a red run is not a valid red; empty when every new test fails for a good reason.

    `ids_by_file` maps each new test file to the test case ids it names (spec 44 section 10.22):
    a file that failed to load has no per-case results, so a pass for its ids is an older test's.
    """
    if result.timed_out:
        return ["the tests timed out; keep unit tests fast and free of waits"]
    by_tc = result.results_by_tc()
    output = plain("\n".join([result.stdout, result.stderr, *(c.message for c in result.cases)]))
    names = {Path(p).name for p in test_files}
    unloaded: set[str] = set()
    for path, ids in (ids_by_file or {}).items():
        name = Path(path).name
        if any(name in line and _LOAD_FAILURE.search(line) for line in output.splitlines()):
            unloaded.update(ids)
    problems = [
        f"{tc} {ALREADY_PASSES}"
        for tc in ut_ids
        if by_tc.get(tc) is TestResult.PASSED and tc not in unloaded
    ]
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
                f"FAILED {case.classname} {case.name}: "
                f"{cut(plain(case.message), CASE_OUTPUT_CHARS)}"
            )
    tail = cut(plain(f"{result.stdout}\n{result.stderr}").strip(), RUN_OUTPUT_CHARS)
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


def _test_layer(ctx: ImplContext) -> list[str]:
    return [p for p in workspace_files(ctx.workspace) if layer_of(ctx.profile, p) is Layer.TEST]


def _unnamed_test_files(ctx: ImplContext, item: Slice, files: Sequence[str]) -> list[str]:
    """Test files of this slice that name none of its cases (spec 44 section 7.1)."""
    wanted = set(item.test_ids)
    out: list[str] = []
    for rel in files:
        path = ctx.workspace / rel
        if (
            is_test_file(rel)
            and path.is_file()
            and not wanted & set(tc_ids_in(path.read_text(encoding="utf-8", errors="replace")))
        ):
            out.append(f"{rel} names no test case of {item.id}")
    return out


def _red(ctx: ImplContext, item: Slice, stats: SliceStats) -> list[str]:
    """Run the test writer until the slice's tests are a valid red; returns the test files."""
    team = ctx.team
    wanted = list(item.test_ids)
    ut_ids = _ut_ids(item, ctx.cases)
    if ctx.change is not None and _is_redo(ctx, item):
        # a DR run: only the changed cases must be written and red
        wanted = [tc for tc in wanted if tc in ctx.change.changed_tests]
        ut_ids = [tc for tc in ut_ids if tc in ctx.change.changed_tests]
    written: list[str] = []
    feedback: list[str] = []
    last_built: frozenset[str] = frozenset()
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
        problems += _unnamed_test_files(ctx, item, touched)
        if not problems:
            result = run_step(ctx, SandboxStep.TEST_UNIT)
            team.log("red-run", failure_text(result))
            ids_by_file = {p: tests_naming(ctx.workspace, [p]) for p in written}
            problems = red_problems(ctx.profile, result, ut_ids, written, ids_by_file)
        if not problems:
            team.post(
                "test-writer",
                "coder",
                MessageType.DONE,
                None,
                f"{item.id}: {len(wanted)} test case(s) written and red",
            )
            return written
        built = frozenset(p.split(" ", 1)[0] for p in problems)
        if all(p.endswith(ALREADY_PASSES) for p in problems) and built == last_built:
            # spec 44 section 10.47: the behaviour was built before; confirm it green
            team.log("red-confirmed-built", "; ".join(problems))
            team.post(
                "test-writer",
                "coder",
                MessageType.DONE,
                None,
                f"{item.id}: already built, confirmed green ({', '.join(sorted(built))})",
            )
            return written
        last_built = built if all(p.endswith(ALREADY_PASSES) for p in problems) else frozenset()
        ctx.ledger.refused(Role.TEST_WRITER.value)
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


def _empty_change(answer: FileChanges) -> bool:
    """An answer with no files and no deletion that does not say the tests stay."""
    return (
        not answer.files
        and not answer.delete
        and not answer.note.lstrip().upper().startswith("KEEP")
    )


def _answer(
    ctx: ImplContext,
    item: Slice,
    stats: SliceStats,
    state: _SliceState,
    questions: Sequence[CoderQuestion],
    counted: bool = True,
) -> str:
    """Send the coder's questions to the test writer; returns what the coder is told."""
    team = ctx.team
    if counted and stats.questions >= MAX_QUESTIONS:
        return (
            f"No more questions on {item.id} ({MAX_QUESTIONS} were asked); "
            "make the tests pass as they are."
        )
    if counted:
        stats.questions += 1
    asked = "; ".join(f"{q.test_id}: {q.question}" for q in questions)
    team.post("coder", "test-writer", MessageType.QUESTION, None, f"{item.id}: {cut(asked, 1000)}")
    asked_ids = {q.test_id for q in questions}
    asked_files = [
        p for p in _test_layer(ctx) if asked_ids & tests_naming(ctx.workspace, [p])
    ] + sorted(_failing_files(ctx, " ".join(q.question for q in questions)))
    brief = slice_brief(ctx, item, list(dict.fromkeys([*asked_files, *state.test_files])))
    answer = _call(
        ctx,
        Role.TEST_WRITER,
        False,
        partial(answer_questions, brief=brief, questions=tuple(questions)),
    )
    if answer is None:
        return "The test writer could not answer; make the tests pass as they are."
    if _empty_change(answer):
        # spec 44 section 10.2: a change described in words only is asked for once more
        team.log("test-writer-answer", answer.model_dump_json(indent=2))
        again = _call(
            ctx,
            Role.TEST_WRITER,
            False,
            partial(
                answer_questions,
                brief=brief
                + "\n\n## Your last answer had no files\n\nIf a test must change, return the "
                "corrected test files in `files`; otherwise begin `note` with KEEP.",
                questions=tuple(questions),
            ),
        )
        if again is not None:
            answer = again
        if _empty_change(answer):
            return (
                f"The test writer gave no corrected files ({cut(answer.note.strip(), 300)}); "
                "make the tests pass as they are."
            )
    team.log("test-writer-answer", answer.model_dump_json(indent=2))
    note = answer.note.strip() or "(no explanation)"
    problems = change_problems(ctx.profile, TEST_WRITER, answer)
    if not problems:
        names: set[str] = set()
        changed = {f.path for f in answer.files}
        for f in answer.files:
            names.update(tc_ids_in(f.content))
        others = [p for p in _test_layer(ctx) if p not in changed and p not in answer.delete]
        names |= tests_naming(ctx.workspace, others)
        problems = [f"{tc} would have no test" for tc in item.test_ids if tc not in names]
    if problems:
        team.post("sandbox", "test-writer", MessageType.FEEDBACK, None, "; ".join(problems))
        return (
            f"Answer of the test writer: {note} (its change of the tests was refused: "
            f"{'; '.join(problems)}; the tests stay as they are)"
        )
    touched, _ = _apply(ctx, TEST_WRITER, answer)
    state.test_files = list(dict.fromkeys([*state.test_files, *touched]))
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    team.post("test-writer", "coder", MessageType.ANSWER, None, f"{item.id}: {cut(note, 1000)}")
    changed_text = f" Tests changed: {', '.join(touched)}." if touched else ""
    return f"Answer of the test writer: {note}{changed_text}"


def _touched(ctx: ImplContext, state: _SliceState) -> list[str]:
    now = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    return sorted(p for p in now if state.before.get(p) != now[p])


FAILURE_HEAD = 160
# Spec 44 10.46: a case that fails twice in a row with the same message is put to the test
# writer; False switches it off (the call sequences of unrelated tests do not expect it).
DISPUTE_REPEATED = True


def _repeated_failures(state: _SliceState, failed: SandboxResult) -> list[str]:
    """Spec 44 10.46: cases that failed with the same message head twice in a row, not asked yet."""
    now = frozenset(
        (tc, head)
        for c in failed.cases
        if c.result in (TestResult.FAILED, TestResult.ERROR)
        if (head := " ".join(c.message.split())[:FAILURE_HEAD])  # no message, nothing to compare
        for tc in c.tc_ids
    )
    again = sorted({tc for tc, _ in now & state.last_failures} - state.disputed)
    state.last_failures = now
    state.disputed.update(again)
    return again


def _dispute(cases: Sequence[str], failed: SandboxResult) -> str:
    seen = "\n".join(
        f"{tc}: {' '.join(c.message.split())[:300]}"
        for c in failed.cases
        for tc in c.tc_ids
        if tc in cases
    )
    return (
        "These tests failed twice in a row with the same message while the code was changed in "
        "between. Decide whether a test asserts something the code or the framework cannot give "
        "(an internal field of a library that it never sets, a value the framework fixes, a "
        "timing). If so, correct the test to check the behaviour the case describes (for a "
        "schema, by a query or a round trip, not by the metadata of the ORM) and keep what the "
        f"case checks. If the test is right, answer what the code must do.\n{seen}"
    )


def static_gates(
    workspace: Path,
    profile: StackProfile,
    touched: Sequence[str],
    before: Mapping[str, str],
    *,
    design_refs: Collection[str],
    domain_refs: Collection[str],
    scope: DesignScope,
) -> GateReport:
    """The gates of section 7 that only read files, over `touched` against `before`."""
    report = check_imports(workspace, profile, touched)
    report.extend(check_trace(workspace, profile, touched, design_refs, domain_refs, before))
    report.extend(check_secrets(workspace, profile, touched))
    report.extend(check_auth_contract(workspace, profile, touched))
    report.extend(check_size(workspace, profile, touched))
    report.extend(check_ui(workspace, profile, touched))
    report.extend(check_scope(workspace, profile, touched, before, scope))
    return report


def _gates(ctx: ImplContext, state: _SliceState) -> GateReport:
    """Section 7: the static gates over the touched files, then coverage when they pass."""
    touched = _touched(ctx, state)
    report = check_tests_untouched(state.test_hashes, hashes(ctx.workspace, _test_layer(ctx)))
    report.extend(
        static_gates(
            ctx.workspace,
            ctx.profile,
            touched,
            state.before,
            design_refs=set(ctx.design_lines),
            domain_refs={e.ref for e in ctx.architecture.model.elements()},
            scope=ctx.scope,
        )
    )
    if report.passed:
        coverage = run_step(ctx, SandboxStep.COVERAGE)
        report.extend(check_coverage(ctx.profile, coverage, touched, failure_text(coverage)))
    return report


_PATH_TOKEN = re.compile(r"[\w@./\-]+\.(?:tsx?|py)")


def _failing_files(ctx: ImplContext, output: str) -> set[str]:
    """The workspace files a type check or lint output names."""
    files = workspace_files(ctx.workspace)
    found: set[str] = set()
    for token in set(_PATH_TOKEN.findall(output)):
        name = token.lstrip("./")
        hits = [f for f in files if f == name or f.endswith("/" + name) or name.endswith("/" + f)]
        if len(hits) == 1:
            found.add(hits[0])
    return found


_IMPORT_SPEC = re.compile(r"""(?:from|import)\s+['"](\.[^'"]*)['"]|from\s+(\.[\w.]*)\s+import""")
NEIGHBOURS = 8  # spec 44 10.21: files next to a named file that are shown with it
DECLARED = 6  # spec 44 10.23: files declaring a class the feedback names
_TYPE_NAME = re.compile(r"\b[A-Z][A-Za-z0-9]{5,}\b")
_DECLARATION = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?"
    r"(?:class|interface|type|enum)\s+([A-Z]\w+)",
    re.MULTILINE,
)


def _resolve(files: set[str], base: str, spec: str) -> str | None:
    """The workspace file a relative import of `base` names, when there is one."""
    if spec.startswith("./") or spec.startswith("../"):
        target = posixpath.normpath(posixpath.join(posixpath.dirname(base), spec))
    else:  # a Python relative import such as `.module` or `..pkg.module`
        dots = len(spec) - len(spec.lstrip("."))
        parts = [p for p in spec.lstrip(".").split(".") if p]
        target = posixpath.normpath(
            posixpath.join(posixpath.dirname(base), *([".."] * (dots - 1)), *parts)
        )
    for tail in ("", ".ts", ".tsx", ".py", "/index.ts", "/index.tsx", "/__init__.py"):
        if target + tail in files:
            return target + tail
    return None


def named_files(ctx: ImplContext, texts: Sequence[str]) -> list[str]:
    """Spec 44 10.21: the files an error or a review names, then the ones that import them
    and the ones they import, so the coder sees the code it has to change."""
    output = "\n".join(texts)
    named = sorted(_failing_files(ctx, output))
    files = set(workspace_files(ctx.workspace))
    wanted = set(_TYPE_NAME.findall(output))
    declared: list[str] = []
    for rel in sorted(files):
        if rel in named or layer_of(ctx.profile, rel) is Layer.TEST or len(declared) >= DECLARED:
            continue
        if wanted & set(_DECLARATION.findall((ctx.workspace / rel).read_text(errors="replace"))):
            declared.append(rel)
    shown = [*named, *declared]
    near = _neighbours(ctx, files, named, shown)
    near += [n for n in _neighbours(ctx, files, declared, shown) if n not in near]
    return [*shown, *near[:NEIGHBOURS]]


def _neighbours(
    ctx: ImplContext, files: set[str], roots: Sequence[str], skip: Sequence[str]
) -> list[str]:
    """Production files that import one of `roots`, then the files the roots import."""
    near: list[str] = []
    for rel in sorted(files):
        if rel in skip or layer_of(ctx.profile, rel) is Layer.TEST:
            continue
        text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
        imports = {
            _resolve(files, rel, m.group(1) or m.group(2)) for m in _IMPORT_SPEC.finditer(text)
        }
        if imports & set(roots):
            near.append(rel)
    for rel in roots:
        text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
        for m in _IMPORT_SPEC.finditer(text):
            target = _resolve(files, rel, m.group(1) or m.group(2))
            if target and target not in skip and target not in near:
                near.append(target)
    return near


SHRINK_FROM = 80  # spec 44 10.26: files at least this long are not rewritten much shorter
SHRINK_TO = 0.4


def shrunk_rewrites(ctx: ImplContext, changes: FileChanges) -> list[str]:
    """Spec 44 10.26: production files an answer rewrites to under 40 % of their length."""
    problems: list[str] = []
    for f in changes.files:
        path = ctx.workspace / f.path
        if layer_of(ctx.profile, f.path) is Layer.TEST or not path.is_file():
            continue
        old = len(path.read_text(encoding="utf-8", errors="replace").splitlines())
        new = len(f.content.splitlines())
        if old >= SHRINK_FROM and new < old * SHRINK_TO:
            problems.append(
                f"{f.path} would shrink from {old} to {new} lines; change only what the "
                "failure needs and keep the rest of the file"
            )
    return problems


def dangling_deletes(ctx: ImplContext, changes: FileChanges) -> list[str]:
    """Spec 44 10.24: deleted production files that a file still imports after the answer."""
    gone = {p for p in changes.delete if layer_of(ctx.profile, p) is not Layer.TEST}
    if not gone:
        return []
    written = {f.path: f.content for f in changes.files}
    files = {*workspace_files(ctx.workspace), *written} - set(changes.delete)
    problems: list[str] = []
    for rel in sorted(files):
        if layer_of(ctx.profile, rel) is Layer.TEST and rel not in written:
            continue
        text = written.get(rel)
        if text is None:
            text = (ctx.workspace / rel).read_text(encoding="utf-8", errors="replace")
        every = {*files, *gone}
        found = {
            _resolve(every, rel, m.group(1) or m.group(2)) for m in _IMPORT_SPEC.finditer(text)
        }
        hit = sorted(g for g in gone if g in found)
        problems += [
            f"{rel} still imports {g}, which you delete; change {rel} in the same answer"
            for g in hit
        ]
    return problems


def _only_coverage(problems: Sequence[str]) -> bool:
    return bool(problems) and all(": line coverage " in p for p in problems)


def _only_in_tests(ctx: ImplContext, result: SandboxResult) -> bool:
    """True when a failed type check or lint names test files and nothing else (spec 10.4)."""
    if result.step not in (SandboxStep.TYPECHECK, SandboxStep.LINT) or result.passed:
        return False
    named = _failing_files(ctx, f"{result.stdout}\n{result.stderr}")
    return bool(named) and all(layer_of(ctx.profile, f) is Layer.TEST for f in named)


def _green(
    ctx: ImplContext,
    item: Slice,
    stats: SliceStats,
    state: _SliceState,
    required: list[str],
    feedback: list[str],
) -> list[str]:
    """Run the coder until the tests and the code gates pass; returns the gate advisories."""
    team = ctx.team
    for attempt in range(1, ctx.max_attempts + 1):
        stats.green_attempts += 1
        upgraded = attempt > UPGRADE_AFTER
        if upgraded and "coder" not in stats.upgraded:
            stats.upgraded.append("coder")
            team.emit(f"{team.run_id} {item.id}: coder moved to the strong tier")
        shown = [*named_files(ctx, feedback), *state.test_files]
        brief = slice_brief(ctx, item, list(dict.fromkeys(shown)))
        changes = _call(
            ctx,
            Role.CODER,
            upgraded,
            partial(write_code, brief=brief, feedback=tuple(feedback), rules=review_rules(ctx)),
        )
        if changes is None:
            feedback = ["your answer could not be read; call the tool with files and paths"]
            continue
        team.log("coder-files", changes.model_dump_json(indent=2))
        problems = [*dangling_deletes(ctx, changes), *shrunk_rewrites(ctx, changes)]
        if not problems:
            _, problems = _apply(ctx, CODER, changes)
        answer = _answer(ctx, item, stats, state, changes.questions) if changes.questions else ""
        if problems:
            ctx.ledger.refused(Role.CODER.value)
            feedback = [*problems, answer] if answer else problems
            team.post(
                "sandbox", "coder", MessageType.FEEDBACK, None, f"{item.id}: " + "; ".join(problems)
            )
            continue
        failed: SandboxResult | None = None
        last: SandboxResult | None = None
        test_note = ""
        while True:
            failed, last = None, None
            for step in GREEN_STEPS:
                last = run_step(ctx, step)
                if not last.passed:
                    failed = last
                    break
            if (
                failed is None
                or state.test_fixes >= MAX_TEST_FIXES
                or not _only_in_tests(ctx, failed)
            ):
                break
            # spec 44 section 10.4: the errors are in the tests, which only the test writer edits
            state.test_fixes += 1
            before = dict(state.test_hashes)
            asked = CoderQuestion(
                test_id=item.test_ids[0],
                question=(
                    f"The {failed.step.value} step fails inside the test files, not in the code. "
                    "Correct the test files so they compile and lint against the code as it is "
                    f"(do not change what they check):\n{cut(failure_text(failed), 3000)}"
                ),
            )
            test_note = _answer(ctx, item, stats, state, [asked], counted=False)
            if state.test_hashes == before:
                break  # the test writer changed nothing: the coder gets the failure
        if failed is None and last is not None:
            by_tc = last.results_by_tc()
            missing = [tc for tc in required if by_tc.get(tc) is not TestResult.PASSED]
            if missing:
                ctx.ledger.refused(Role.CODER.value)
                feedback = [f"{tc} did not pass ({(by_tc.get(tc) or 'not run')})" for tc in missing]
                state.gate_counts.clear()
            else:
                gates = _gates(ctx, state)
                if gates.passed:
                    return gates.advisories
                stats.gate_failures += 1
                ctx.ledger.refused(Role.CODER.value)
                team.log("code-gates", "\n".join(gates.problems))
                feedback = ["The tests pass, but the code gates failed:", *gates.problems]
                if _only_coverage(gates.problems) and state.test_fixes < MAX_TEST_FIXES:
                    # spec 44 section 10.10: a test is missing, and only the test writer adds one
                    state.test_fixes += 1
                    asked = CoderQuestion(
                        test_id=item.test_ids[0],
                        question=(
                            "The coverage gate fails: "
                            + "; ".join(gates.problems)
                            + ". Add unit tests for the uncovered paths of the code as it is "
                            "(keep the existing test cases)."
                        ),
                    )
                    note = _answer(ctx, item, stats, state, [asked], counted=False)
                    if note:
                        feedback.append(note)
                state.gate_counts.append(len(gates.problems))
                recent = state.gate_counts[-GATE_STALL:]
                if len(recent) == GATE_STALL and recent[-1] >= recent[0]:
                    raise _Stop(
                        f"{item.id}: no progress: the code gates failed {GATE_STALL} times "
                        f"without fewer problems: " + "; ".join(gates.problems[:5])
                    )
        else:
            assert failed is not None
            ctx.ledger.refused(Role.CODER.value)
            text = failure_text(failed)
            team.log("green-run", text)
            feedback = [text, test_note] if test_note else [text]
            state.gate_counts.clear()
            repeated = _repeated_failures(state, failed) if DISPUTE_REPEATED else []  # 10.46
            if repeated:
                asked = CoderQuestion(test_id=repeated[0], question=_dispute(repeated, failed))
                try:  # advice only: a model that fails here must not stop the slice
                    note = _answer(ctx, item, stats, state, [asked], counted=False)
                except Exception as error:  # noqa: BLE001
                    note = ""
                    team.log("dispute-failed", str(error))
                if note:
                    feedback.append(note)
        if answer:
            feedback.append(answer)
        team.post(
            "sandbox", "coder", MessageType.FEEDBACK, None, f"{item.id}: {cut(feedback[0], 500)}"
        )
    raise _Stop(f"{item.id}: still not green after {ctx.max_attempts} attempts of the coder")


def review_brief(ctx: ImplContext, item: Slice) -> str:
    """The slice as the reviewer sees it: no file contents (the diff carries the code)."""
    brief = slice_brief(ctx, item)
    return brief.split("\n## Workspace files\n", 1)[0]


def _review(
    ctx: ImplContext, item: Slice, system: str, diff: str, advisories: Sequence[str]
) -> CodeReview:
    for _ in range(2):
        review = _call(
            ctx,
            Role.REVIEWER,
            False,
            partial(
                review_code,
                system=system,
                brief=review_brief(ctx, item),
                diff=diff,
                gates=tuple(advisories),
            ),
        )
        if review is not None:
            return review
    raise _Stop(f"{item.id}: the reviewer's answer could not be read twice")


def _refactor(
    ctx: ImplContext,
    item: Slice,
    stats: SliceStats,
    state: _SliceState,
    required: list[str],
    advisories: list[str],
) -> None:
    """Review rounds: blockers go back to the coder until a review has none (section 4.5)."""
    team = ctx.team
    system = reviewer_system(ctx.checklists, ctx.language)
    counts: list[int] = []
    previous: frozenset[tuple[str, str | None]] = frozenset()
    last_seen: dict[str, str] = {}
    for round_no in range(1, MAX_REVIEW_ROUNDS + 1):
        stats.review_rounds = round_no
        now = snapshot(ctx.workspace, workspace_files(ctx.workspace))
        diff, paths = diff_text(state.before, now)
        stats.advise(advisories)
        review = _review(ctx, item, system, diff, advisories)
        team.log("review", review.model_dump_json(indent=2))
        issues, notes = normalise(review, ctx.checklists, ctx.profile, paths)
        changed = [p for p in paths if round_no == 1 or last_seen.get(p) != now.get(p)]
        settled = settle(
            issues, ctx.checklists, first=round_no == 1, previous=previous, changed=changed
        )
        for note in [*notes, *settled.notes]:
            team.log("review-note", note)
        stats.advise([issue_line(i) for i in settled.advisories])
        if not settled.blockers:
            team.post("reviewer", "team", MessageType.DONE, None, f"{item.id}: no blockers")
            return
        lines = [issue_line(i) for i in settled.blockers]
        counts.append(len(lines))
        reason = stalled(counts, round_no > 1 and settled.keys == previous)
        if reason is None and round_no == MAX_REVIEW_ROUNDS:
            reason = f"blockers remain after {MAX_REVIEW_ROUNDS} reviews"
        if reason is not None:
            raise _Stop(f"{item.id}: {reason}: " + "; ".join(lines[:5]))
        previous, last_seen = settled.keys, now
        team.post("reviewer", "coder", MessageType.FEEDBACK, None, cut("; ".join(lines), 2000))
        state.gate_counts.clear()
        advisories = _green(
            ctx,
            item,
            stats,
            state,
            required,
            ["The reviewer found these blocking issues; change the code:", *lines],
        )


def run_slices(ctx: ImplContext, done: list[str]) -> list[str]:
    """Run every slice not in `done`, in plan order; returns the escalations (empty: all green)."""
    team = ctx.team
    required: list[str] = []
    for item in ctx.architecture.plan.slices:
        if item.id in done:
            required += _ut_ids(item, ctx.cases)
            continue
        stats = ctx.stats.setdefault(item.id, SliceStats())
        ctx.ledger.at("redo" if _is_redo(ctx, item) else "slices", item.id)
        tests_task = team.add_task(f"{item.id} tests (red)", "test-writer")
        code_task = team.add_task(f"{item.id} code (green)", "coder", (tests_task,))
        review_task = team.add_task(f"{item.id} review", "reviewer", (code_task,))
        team.begin_round()
        state = _SliceState(before=snapshot(ctx.workspace, workspace_files(ctx.workspace)))
        try:
            team.set_status(tests_task, TaskStatus.IN_PROGRESS)
            changed = not _is_redo(ctx, item) or bool(
                set(item.test_ids) & (ctx.change.changed_tests if ctx.change else set())
            )
            state.test_files = _red(ctx, item, stats) if changed else []
            state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
            team.set_status(tests_task, TaskStatus.DONE)
            team.set_status(code_task, TaskStatus.IN_PROGRESS)
            required += _ut_ids(item, ctx.cases)
            advisories = _green(
                ctx,
                item,
                stats,
                state,
                required,
                [
                    "The design of this slice changed; update the code to match."
                    if _is_redo(ctx, item)
                    else "The tests of this slice fail; write the code that makes them pass."
                ],
            )
            team.set_status(code_task, TaskStatus.DONE)
            team.set_status(review_task, TaskStatus.IN_PROGRESS)
            _refactor(ctx, item, stats, state, required, advisories)
        except _Stop as stop:
            return [str(stop)]
        team.set_status(review_task, TaskStatus.DONE)
        done.append(item.id)
        ctx.checkpoint(item, ctx.stats)
        upgraded = f", upgraded: {', '.join(stats.upgraded)}" if stats.upgraded else ""
        team.post(
            "coder",
            "team",
            MessageType.DONE,
            None,
            f"{item.id} green after {stats.green_attempts} coder attempt(s) and "
            f"{stats.review_rounds} review(s){upgraded}",
        )
        team.emit(f"{team.run_id} {item.id}: green")
    return []


class ImplProgress(FrozenModel):
    """The slices a run finished, kept in its checkpoint so `--resume` skips them."""

    done: list[SliceId] = Field(default_factory=list)
    stats: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # The system step after the last slice (IT and ST, spec 44 section 4.6).
    system_done: bool = False
    system: dict[str, Any] = Field(default_factory=dict)
    # For the report: the latest result per test case, coverage per file, tokens per role.
    results: dict[str, dict[str, Any]] = Field(default_factory=dict)
    coverage: dict[str, float] = Field(default_factory=dict)
    tokens_by_role: dict[str, int] = Field(default_factory=dict)
    # A DR applied to this run (spec 44 section 10.3): `ChangeBrief.to_json`, or empty.
    change: dict[str, Any] = Field(default_factory=dict)
    # Spec 45 section 4.1: the slices this run split after a stall (a run re-plans once).
    replanned: list[SliceId] = Field(default_factory=list)


def progress_of(
    done: Sequence[str],
    stats: dict[str, SliceStats],
    system: dict[str, Any] | None = None,
    system_done: bool = False,
    ctx: "ImplContext | None" = None,
) -> ImplProgress:
    return ImplProgress(
        done=list(done),
        stats={k: v.as_dict() for k, v in stats.items()},
        system_done=system_done,
        system=dict(system or {}),
        results=dict(ctx.results) if ctx else {},
        coverage=dict(ctx.coverage) if ctx else {},
        tokens_by_role=dict(ctx.tokens_by_role) if ctx else {},
        change=ctx.change.to_json() if ctx and ctx.change else {},
        replanned=list(ctx.replanned) if ctx else [],
    )


def stats_from(data: dict[str, Any] | None) -> tuple[list[str], dict[str, SliceStats]]:
    if not data:
        return [], {}
    progress = ImplProgress.model_validate(data)
    return list(progress.done), {k: SliceStats(**v) for k, v in progress.stats.items()}


__all__ = [
    "DEFAULT_MAX_ATTEMPTS",
    "MAX_QUESTIONS",
    "review_brief",
    "ImplContext",
    "SliceStats",
    "failure_text",
    "ImplProgress",
    "progress_of",
    "dangling_deletes",
    "shrunk_rewrites",
    "red_problems",
    "review_rules",
    "run_slices",
    "run_step",
    "slice_brief",
    "stats_from",
]
