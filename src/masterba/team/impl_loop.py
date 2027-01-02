"""The TDD loop of the implementation team, one slice at a time (spec 44 sections 4.3 to 4.5).

For each slice: the test writer writes failing tests (red), the coder writes code until every
test written so far passes and the code gates pass (green), the reviewer reads the slice's diff
and its blockers go back to the coder (refactor), then the slice is checkpointed. The coder may
ask the test writer about a test through the mailbox. After the last slice, `impl_system` runs
the integration and system tests.
"""

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, Field

from masterba.impl.agents import (
    CodeChanges,
    CodeIssue,
    CodeReview,
    CoderQuestion,
    FileChanges,
    answer_questions,
    pick_files,
    review_code,
    write_code,
    write_tests,
)
from masterba.impl.budget import (
    REDO,
    TokenLimits,
    part_of,
    part_stop,
    read_limits,
    spent_by_part,
)
from masterba.impl.carry import CarryNote, gate_notes, keep_last, review_notes
from masterba.impl.causes import NOT_RUN, failures_of, group_causes, normalised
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
    is_production,
    is_test_file,
    snapshot,
)
from masterba.impl.design_scope import DesignScope, check_scope
from masterba.impl.edits import resolve_edits
from masterba.impl.env_names import settings_in_tests
from masterba.impl.paths import layer_of
from masterba.impl.readiness import Readiness
from masterba.impl.recorded import keep
from masterba.impl.review import (
    MAX_REVIEW_ROUNDS,
    diff_text,
    issue_line,
    may_wait,
    normalise,
    reviewer_system,
    settle,
    stalled,
)
from masterba.impl.sandbox import SandboxResult, SandboxStep, cut, tc_ids_in
from masterba.impl.stack import StackProfile
from masterba.impl.tiers import UPGRADE_AFTER, Role, upgrade_due
from masterba.impl.ui_gate import check_ui
from masterba.impl.workspace import (
    CODER,
    TEST_WRITER,
    ChangeRefused,
    apply_changes,
    change_problems,
    is_it_file,
    tests_naming,
    without_it_test,
    workspace_files,
)
from masterba.impl.workspace import Role as WriteRole
from masterba.llm import LLM, LLMOutputError, LLMResult
from masterba.models import Layer, Slice, TestCaseItem
from masterba.models.base import FrozenModel
from masterba.models.enums import Level, TestResult
from masterba.models.ids import SliceId
from masterba.team.impl_briefs import (
    _IMPORT_SPEC,
    MAX_PICKS,
    SMOKE_ID,
    Brief,
    _change_lines,
    _failing_files,
    _is_redo,
    _resolve,
    _test_layer,
    answer_now,
    error_files,
    files_to_create,
    imports_of,
    named_files,
    only_asks,
    pick_brief,
    review_brief,
    review_rules,
    slice_brief,
    stores_of,
    unseen,
    wanted_files,
    within_budget,
)
from masterba.team.impl_context import DEFAULT_MAX_ATTEMPTS, ImplContext, SliceStats
from masterba.team.loop import unusable_answer
from masterba.team.models import MessageType
from masterba.team.workspace import RecordingLLM

CASE_OUTPUT_CHARS = 4_000  # runner output per failing test shown to the coder
RUN_OUTPUT_CHARS = 8_000  # tail of a step's stdout and stderr
GREEN_STEPS = (SandboxStep.TYPECHECK, SandboxStep.LINT, SandboxStep.TEST_UNIT)
MAX_QUESTIONS = 2
MAX_TEST_FIXES = 3  # test-only type or lint failures sent to the test writer per slice
_T = TypeVar("_T", bound=BaseModel)
_C = TypeVar("_C", bound=FileChanges)
GATE_STALL = 3  # green attempts in a row failing the gates without fewer problems


@dataclass
class _SliceState:
    """What the loop compares a slice against: the workspace before it and its test files."""

    before: dict[str, str]
    test_files: list[str] = field(default_factory=list)
    test_hashes: dict[str, str] = field(default_factory=dict)
    gate_counts: list[int] = field(default_factory=list)
    test_fixes: int = 0
    # spec 47 section 5.2: the questions asked before the early cases, which have their own
    asked_before: int = 0
    # spec 47 section 6.10: the failures of test files the test writer was already asked about
    asked_fixes: set[str] = field(default_factory=set)
    # spec 47 section 6.18: the coverage of a file when the test writer was asked to raise it
    covered: dict[str, float] = field(default_factory=dict)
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
    # spec 47 section 5.6: who answers a question of the coder about an ST case (early step)
    ask_st: Callable[[Sequence[CoderQuestion]], str] | None = None
    # spec 47 section 5.2: the workspace when the slice was last green
    green: dict[str, str] | None = None
    # spec 47 section 6.6: the failing ST cases (case, message) the e2e writer judged last, and
    # its report
    judged: frozenset[tuple[str, str]] = frozenset()
    report: str = ""
    # spec 67 section 2: what stopped the slice, one note per key, and the keys its brief showed
    found: dict[str, CarryNote] = field(default_factory=dict)
    shown: frozenset[str] = frozenset()
    # spec 72 section 3: what each failed attempt of the coder failed on, the last one last
    coder_failures: list[Any] = field(default_factory=list)


def note_fixes(
    item: Slice, stats: SliceStats, state: _SliceState, notes: Sequence[CarryNote]
) -> None:
    """Keep what stopped the slice (spec 67 section 2) and count a shown key that came back."""
    keep_last(state.found, notes)
    for note in notes:
        if note.key in state.shown and note.key not in stats.repeated:
            stats.repeated.append(note.key)


class _Stop(Exception):
    """The run cannot go on (budget, unusable answers); the message is the escalation."""


RESULT_STEPS = (SandboxStep.TEST_UNIT, SandboxStep.TEST_IT, SandboxStep.TEST_ST)


def run_step(ctx: ImplContext, step: SandboxStep, cases: Sequence[str] = ()) -> SandboxResult:
    """Run one sandbox step and keep its case results and coverage for the run's report."""
    result = ctx.sandbox.run(ctx.workspace, step, ctx.limits, cases)
    if not result.passed:
        keep(ctx.team.run_dir, result, ctx.team.masker.redact)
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


def _part(ctx: ImplContext) -> str | None:
    """The part of the run the next call belongs to (spec 55 section 2)."""
    stage, slice_id = ctx.ledger.stage, ctx.ledger.slice_id
    part = part_of(stage, slice_id)
    if stage == "early" and ctx.change is not None and slice_id in ctx.change.redo:
        part = slice_id + REDO
    return part


def _parts(ctx: ImplContext) -> dict[str, int]:
    if ctx.parts is None:  # a resumed run counts on from its ledger
        redo = ctx.change.redo if ctx.change is not None else frozenset()
        ctx.parts = spent_by_part(ctx.ledger.calls(), redo)
    return ctx.parts


def limits_now(ctx: ImplContext) -> TokenLimits:
    """The limits of `project.json` as it is now (spec 55 section 4); a change is logged."""
    team = ctx.team
    limits = read_limits(team.store)
    before, ctx.token_limits = ctx.token_limits, limits
    team.set_budget(limits.run)
    if before is not None and limits != before:
        changes = limits.changes(before)
        team.log("token-limits", "\n".join(changes))
        others = [c for c in changes if not c.startswith("impl_token_budget ")]
        if others:
            team.emit(f"{team.run_id} token limits read again: {'; '.join(others)}")
    return limits


def _check_limits(ctx: ImplContext, estimate: int) -> None:
    """Stop before a call that would pass a limit of the run or of its part (specs 37, 55)."""
    team = ctx.team
    limits = limits_now(ctx)
    if team.budget_exhausted():
        raise _Stop(f"token budget exhausted ({team.tokens_used}/{team.token_budget})")
    if team.token_budget is not None and team.tokens_used + estimate > team.token_budget:
        raise _Stop(
            f"token budget would be exceeded ({team.tokens_used} + ~{estimate} > "
            f"{team.token_budget})"
        )
    part = _part(ctx)
    if part is not None:
        reason = part_stop(part, _parts(ctx).get(part, 0), estimate, limits)
        if reason:
            raise _Stop(reason)


def _spend(ctx: ImplContext, role: Role, model: str, spent: int) -> None:
    ctx.team.charge(spent)
    part = _part(ctx)
    if part is not None:
        parts = _parts(ctx)
        parts[part] = parts.get(part, 0) + spent
    ctx.tokens_by_model[model] = ctx.tokens_by_model.get(model, 0) + spent
    ctx.tokens_by_role[role.value] = ctx.tokens_by_role.get(role.value, 0) + spent
    ctx.last_cost[role.value] = spent


def unread(ctx: ImplContext, role: Role) -> str:
    """What a role is told when its last answer could not be used (spec 51 section 4)."""
    return f"{ctx.unread[role.value]}; call the tool with files and paths"


def _call(
    ctx: ImplContext,
    role: Role,
    upgraded: bool,
    ask: Callable[[LLM], LLMResult[_T]],
) -> _T | None:
    team = ctx.team
    _parts(ctx)  # read before the call: the ledger gets its line during it
    _check_limits(ctx, ctx.last_cost.get(role.value, 0))
    model, llm = ctx.picker.llm(role, upgraded)
    try:
        result = ask(
            RecordingLLM(ctx.ledger.wrap(llm, role.value, model), team, mark_unusable=False)
        )
    except LLMOutputError as error:
        _spend(ctx, role, model, error.input_tokens + error.output_tokens)
        team.log(f"{role.value}-unusable", str(error))
        ctx.unread[role.value] = unusable_answer(error)
        return None
    _spend(ctx, role, model, result.input_tokens + result.output_tokens)
    return _restore_written_secrets(ctx, _with_edits(ctx, result.value))


def _with_edits(ctx: ImplContext, value: _T) -> _T:
    """Spec 72 section 2: the coder's edits as whole files; their problems wait in `ctx`."""
    if not isinstance(value, CodeChanges):
        return value
    masker = ctx.team.masker
    changes, problems, edited = resolve_edits(ctx.workspace, value, masker.mask_secrets)
    ctx.edit_problems = problems
    if problems:
        ctx.team.log("coder-edits-refused", "\n".join(problems))
    elif edited:
        ctx.team.log("coder-edits", f"{edited} file(s) changed by edits")
    return changes  # type: ignore[return-value]


def answer_problems(ctx: ImplContext, changes: FileChanges) -> list[str]:
    """Why the coder's answer is not applied: edits that do not apply (spec 72), else deletes
    that leave imports behind and rewrites that shrink a file."""
    edits, ctx.edit_problems = ctx.edit_problems, []
    return edits or [*dangling_deletes(ctx, changes), *shrunk_rewrites(ctx, changes)]


def _scout(ctx: ImplContext, brief: str, shown: Collection[str]) -> list[str]:
    """The files the file scout names that exist and are not shown yet (spec 47 section 6.5)."""
    answer = _call(ctx, Role.FILE_SCOUT, False, lambda llm: pick_files(llm, brief=brief))
    if answer is None:
        return []
    files = set(workspace_files(ctx.workspace)).difference(shown)
    picked = [p for p in dict.fromkeys(answer.files) if p in files][:MAX_PICKS]
    if picked:
        ctx.team.log("file-scout-picks", "\n".join(picked))
    return picked


def _slice_pick(
    ctx: ImplContext,
    item: Slice,
    feedback: Sequence[str],
    shown: Collection[str],
    tests: bool = False,
) -> str:
    """The scout's brief for one slice; `tests`: its picks are for the test writer."""
    title, changed = f"{item.id} {item.title}", _change_lines(ctx, item)
    return pick_brief(ctx, title, item.test_ids, feedback, shown, changed, tests)


def _call_with_files(
    ctx: ImplContext,
    role: Role,
    upgraded: bool,
    make: Callable[[Sequence[str]], Brief],
    ask: Callable[[LLM, str], LLMResult[_C]],
    slice_id: str | None = None,
    pick: Callable[[Collection[str]], str] | None = None,
) -> tuple[_C | None, list[str]]:
    """One answer of a role that may first ask for files (spec 47 section 6.4).

    `make` builds the brief with the given files in full. Returns the answer and why it cannot
    be applied: it rewrites files the role still has not seen. With a `slice_id` the files stay
    in the briefs of this role for the rest of the slice. `pick` makes the brief of the file
    scout from the files shown anyway; the files it names are given before the first call.
    """
    known: list[str] = []
    if slice_id is not None:
        known = ctx.asked_files.setdefault((slice_id, role.value), known)
    asked: list[str] = []
    needs, _ = within_budget(ctx, [p for p in known if (ctx.workspace / p).is_file()])
    problems: list[str] = []
    value: _C | None = None
    closing = ""
    first: frozenset[str] = frozenset()  # what a brief of this attempt showed stays shown
    if pick is not None:
        first = make(tuple(needs)).full
        picked = _scout(ctx, pick(first), first)
        if role is Role.TEST_WRITER:  # spec 47 section 6.19: a test comes with its helpers
            chosen = [p for p in picked if layer_of(ctx.profile, p) is Layer.TEST]
            picked += [
                p
                for p in imports_of(ctx, chosen)
                if layer_of(ctx.profile, p) is Layer.TEST and p not in {*picked, *first}
            ]
        if role is Role.CODER and ctx.change is not None and slice_id in ctx.change.redo:
            picked += stores_of(ctx, {*picked, *first})  # spec 47 section 6.22
        if picked:
            needs, _ = within_budget(ctx, list(dict.fromkeys([*picked, *known])))
            known[:] = needs
    for turn in range(3):
        brief = make((*needs, *sorted(first.difference(needs))))
        text = brief.text + closing
        value = _call(ctx, role, upgraded, lambda llm, text=text: ask(llm, text))  # type: ignore[misc]
        if value is None:
            return None, []
        wanted, asks = wanted_files(ctx, value, brief.full), only_asks(value)
        if not wanted and not asks:
            return value, []
        problems = unseen([p for p in wanted if any(f.path == p for f in value.files)])
        ctx.ledger.refused(role.value, "asked for files")
        ctx.team.log(f"{role.value}-asks", "\n".join(wanted))
        if turn and not asks:
            break  # it rewrites unseen files again: the next attempt shows them
        if asks:
            problems = [
                "your answer had no files, only a question for more of them; nothing was "
                "written and no test was run"
            ]
        first |= brief.full  # spec 47 section 6.16
        asked = list(dict.fromkeys([*asked, *wanted]))
        needs, dropped = within_budget(ctx, list(dict.fromkeys([*asked, *known])))
        left = [p for p in dropped if p in asked]
        known[:] = needs
        closing = answer_now(left)
    return value, problems


def _restore_written_secrets(ctx: ImplContext, value: _T) -> _T:
    """Spec 44 10.41: a masked secret that is already in the file it is written back to returns."""
    if not isinstance(value, FileChanges) or not value.files:
        return value
    masker = ctx.team.masker
    fixed = []
    for item in value.files:
        path = ctx.workspace / item.path
        source = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
        content = masker.restore_secrets(item.content, source) if source else item.content
        fixed.append(
            item.model_copy(update={"content": content}) if content != item.content else item
        )
    return value.model_copy(update={"files": fixed})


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


def failed_outside(result: SandboxResult) -> bool:
    """True when every test that ran passed and the runner still ended with an error."""
    bad = (TestResult.FAILED, TestResult.ERROR)
    return (
        result.exit_code != 0
        and bool(result.cases)
        and not result.timed_out
        and result.result_error is None
        and not any(c.result in bad for c in result.cases)
    )


def _without_repeats(text: str) -> str:
    """Each line once, lines that differ only in numbers count as the same."""
    seen: set[str] = set()
    out = []
    for line in text.splitlines():
        key = re.sub(r"\d+", "#", line.strip())
        if key not in seen:
            seen.add(key)
            out.append(line)
    return "\n".join(out)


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
            if case.detail:
                lines.append(case.detail)
    output = plain(f"{result.stdout}\n{result.stderr}").strip()
    if failed_outside(result):
        # spec 47 section 6.21: a message that a timer repeats must not push out the cause
        lines.append("Every test that ran passed; the error happened outside the tests.")
        output = _without_repeats(output)
    tail = cut(output, RUN_OUTPUT_CHARS)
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


def _is_it(ctx: ImplContext, tc: str) -> bool:
    return tc in ctx.cases and ctx.cases[tc].level is Level.IT


def _unnamed_test_files(
    ctx: ImplContext, item: Slice, files: Sequence[str], before: Collection[str]
) -> list[str]:
    """New test files of this slice that name none of its cases (spec 44 section 7.1).

    `before`: the tests of earlier slices, which this one may have to change (47 section 6.17).
    """
    wanted = set(item.test_ids)
    out: list[str] = []
    for rel in files:
        path = ctx.workspace / rel
        if (
            is_test_file(rel)
            and path.is_file()
            and rel not in before
            and not wanted & set(tc_ids_in(path.read_text(encoding="utf-8", errors="replace")))
        ):
            out.append(f"{rel} names no test case of {item.id}")
    return out


def _holding(ctx: ImplContext, cases: Sequence[str]) -> dict[str, list[str]]:
    """The test files that hold these cases, with the cases of each."""
    found = {p: sorted(set(cases) & tests_naming(ctx.workspace, [p])) for p in _test_layer(ctx)}
    return {p: tcs for p, tcs in found.items() if tcs and is_test_file(p)}


def _test_brief(
    ctx: ImplContext, item: Slice, seen: Sequence[str], retry: bool, needs: Sequence[str]
) -> Brief:
    """The brief of the test writer; `seen`: the tests it wrote and the files an error names."""
    own = [p for p in _test_layer(ctx) if set(item.test_ids) & tests_naming(ctx.workspace, [p])]
    # spec 47 section 6.4: a file with a changed case has to be rewritten, so it is always in full
    changed = ctx.change.changed_tests if ctx.change is not None and _is_redo(ctx, item) else ()
    stale = list(_holding(ctx, sorted(set(item.test_ids) & set(changed))))
    must = [*needs, *seen, *stale]
    brief = slice_brief(ctx, item, must=must, tests=own, coder=False, retry=retry)
    return _with_settings(ctx, item, brief)


def _question_brief(
    ctx: ImplContext, item: Slice, about: Sequence[str], own: Sequence[str], needs: Sequence[str]
) -> Brief:
    """What the test writer needs to answer about these files (spec 47 section 6.17).

    `own`: the tests of the slice, in full as far as they fit.
    """
    must = [*needs, *about]
    brief = slice_brief(ctx, item, must=must, tests=own, coder=False, retry=True)
    return _with_settings(ctx, item, brief)


def _with_settings(ctx: ImplContext, item: Slice, brief: Brief) -> Brief:
    """The settings of the application, for a slice with integration cases (section 6.17)."""
    if not any(_is_it(ctx, tc) for tc in item.test_ids):
        return brief
    files = workspace_files(ctx.workspace)
    lines = settings_in_tests(
        ctx.workspace,
        [p for p in files if is_production(ctx.profile, p)],
        [p for p in files if is_it_file(p)],
    )
    if not lines:
        return brief
    head = "\n\n## Settings the application reads, and what integration tests give them\n\n"
    return Brief(brief.text + head + "\n".join(lines) + "\n", brief.full)


def _write_tests(
    ctx: ImplContext, feedback: Sequence[str], llm: LLM, brief: str
) -> LLMResult[FileChanges]:
    return write_tests(llm, brief=brief, feedback=feedback, conventions=ctx.conventions)


def _answer_with(
    ctx: ImplContext, questions: Sequence[CoderQuestion], llm: LLM, brief: str
) -> LLMResult[FileChanges]:
    return answer_questions(llm, brief=brief, questions=questions, conventions=ctx.conventions)


def write_code_with(
    ctx: ImplContext, feedback: Sequence[str], llm: LLM, brief: str
) -> LLMResult[CodeChanges]:
    return write_code(
        llm,
        brief=brief,
        feedback=feedback,
        rules=review_rules(ctx),
        conventions=ctx.conventions,
        edits=ctx.code_edits,
    )


def _coder_brief(
    ctx: ImplContext,
    item: Slice,
    state: "_SliceState",
    feedback: Sequence[str],
    needs: Sequence[str],
) -> Brief:
    changed = _touched(ctx, state)
    return slice_brief(
        ctx,
        item,
        must=[*needs, *state.test_files, *error_files(ctx, feedback)],
        tests=state.test_files,
        changed=[p for p in changed if layer_of(ctx.profile, p) is not Layer.TEST],
        # the first call of a slice sees what it may call; a later one what it has to change
        retry=any(layer_of(ctx.profile, p) is not Layer.TEST for p in changed),
    )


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
    before = frozenset(_test_layer(ctx))
    form = False  # only the form of the last answer was wrong: no file explains it (6.17)
    redo = _is_redo(ctx, item)
    old = _holding(ctx, wanted) if redo else {}
    for attempt in range(1, ctx.max_attempts + 1):
        stats.red_attempts = attempt
        upgraded = attempt > UPGRADE_AFTER
        if upgraded and "test-writer" not in stats.upgraded:
            stats.upgraded.append("test-writer")
            team.emit(f"{team.run_id} {item.id}: test writer moved to the strong tier")
        seen = [*error_files(ctx, feedback), *written]
        changes, problems = _call_with_files(
            ctx,
            Role.TEST_WRITER,
            upgraded,
            partial(_test_brief, ctx, item, seen, bool(written)),  # spec 47 section 6.14
            partial(_write_tests, ctx, tuple(feedback)),
            None if form else item.id,
            partial(_slice_pick, ctx, item, feedback, tests=True)
            if attempt == 1 and (redo or item.depends_on)
            else None,
        )
        if changes is None:
            feedback = [unread(ctx, Role.TEST_WRITER)]
            continue
        team.log("test-writer-files", changes.model_dump_json(indent=2))
        touched: list[str] = []
        if not problems:
            touched, problems = _apply(ctx, TEST_WRITER, changes)
        form = bool(touched)
        written = list(dict.fromkeys([*written, *touched]))
        named = tests_naming(ctx.workspace, written)
        problems += [f"{tc} has no test named after it" for tc in wanted if tc not in named]
        it_cases = [tc for tc in wanted if tc in named and _is_it(ctx, tc)]
        problems += [
            f"{tc} is an integration case: write its test in an integration test file"
            for tc in without_it_test(ctx.workspace, it_cases, written)
        ]
        problems += _unnamed_test_files(ctx, item, touched, before)
        if not problems:
            left = {p: tcs for p, tcs in old.items() if p not in written}
            old = {}  # said once: the writer may find that the old test still holds
            problems = [
                f"{path} already tests {', '.join(tcs)}, whose case changed, and you left it as "
                "it was: correct it there, or take the case out of it"
                for path, tcs in left.items()
                if (ctx.workspace / path).is_file()
            ]
        if not problems:
            form = False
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


def _is_st(ctx: ImplContext, test_id: str) -> bool:
    return test_id == SMOKE_ID or (test_id in ctx.cases and ctx.cases[test_id].level is Level.ST)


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
    st = [q for q in questions if _is_st(ctx, q.test_id)] if state.ask_st else []
    if st and state.ask_st:
        told = state.ask_st(st)
        rest = [q for q in questions if q not in st]
        return f"{told} {_answer(ctx, item, stats, state, rest, counted)}" if rest else told
    if counted and stats.questions - state.asked_before >= MAX_QUESTIONS:
        return (
            f"No more questions on {item.id} ({MAX_QUESTIONS} were asked); "
            "make the tests pass as they are."
        )
    if counted:
        stats.questions += 1
    asked = "; ".join(f"{q.test_id}: {q.question}" for q in questions)
    team.post("coder", "test-writer", MessageType.QUESTION, None, f"{item.id}: {cut(asked, 1000)}")
    asked_ids = {q.test_id for q in questions}
    asked_files = [p for p in _test_layer(ctx) if asked_ids & tests_naming(ctx.workspace, [p])]
    named = sorted(_failing_files(ctx, " ".join(q.question for q in questions)))
    users = [p for p in state.test_files if set(named) & set(imports_of(ctx, [p]))]
    about = [*asked_files, *named, *users]
    make = partial(_question_brief, ctx, item, about, state.test_files)
    answer, problems = _call_with_files(
        ctx, Role.TEST_WRITER, False, make, partial(_answer_with, ctx, tuple(questions))
    )
    if answer is None:
        return "The test writer could not answer; make the tests pass as they are."
    if _empty_change(answer):
        # spec 44 section 10.2: a change described in words only is asked for once more
        team.log("test-writer-answer", answer.model_dump_json(indent=2))
        missing = (
            "\n\n## Your last answer had no files\n\nIf a test must change, return the "
            "corrected test files in `files`; otherwise begin `note` with KEEP."
        )
        again, problems = _call_with_files(
            ctx,
            Role.TEST_WRITER,
            False,
            make,
            lambda llm, text: _answer_with(ctx, tuple(questions), llm, text + missing),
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
    problems = problems or change_problems(ctx.profile, TEST_WRITER, answer)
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


def _green_steps(
    ctx: ImplContext, item: Slice, stats: SliceStats, state: _SliceState
) -> tuple[SandboxResult | None, SandboxResult | None, str]:
    """The step that failed, the last step that ran, and what the test writer said about it."""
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
        if failed is None or state.test_fixes >= MAX_TEST_FIXES or not _only_in_tests(ctx, failed):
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
    return failed, last, test_note


def _missing(last: SandboxResult, required: Sequence[str]) -> list[str]:
    by_tc = last.results_by_tc()
    return [
        f"{tc} did not pass ({(by_tc.get(tc) or 'not run')})"
        for tc in required
        if by_tc.get(tc) is not TestResult.PASSED
    ]


COVERAGE_STAYS = (
    "The test writer added tests for this before and the coverage did not rise: what the tests "
    "call does not reach the uncovered code. Remove it when no case needs it, or let the code "
    "that is called do its work."
)


def _gates_with_tests(
    ctx: ImplContext, item: Slice, stats: SliceStats, state: _SliceState
) -> tuple[GateReport, str, bool]:
    """The code gates; the test writer answers when only tests are missing.

    Returns the gates, its answer for the coder, and True when it changed the tests, so the steps
    and the gates are worth running again before anybody is asked (spec 47 section 6.16).
    """
    gates = _gates(ctx, state)
    if gates.passed:
        return gates, "", False
    stats.gate_failures += 1
    ctx.team.log("code-gates", "\n".join(gates.problems))
    note_fixes(item, stats, state, gate_notes(item.id, gates.problems))
    if not _only_coverage(gates.problems) or state.test_fixes >= MAX_TEST_FIXES:
        return gates, "", False
    low = {p: ctx.coverage.get(p, 0.0) for p in (x.split(": ", 1)[0] for x in gates.problems)}
    if all(p in state.covered and pct <= state.covered[p] for p, pct in low.items()):
        return gates, COVERAGE_STAYS, False  # spec 47 section 6.18
    state.covered.update(low)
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
    before = dict(state.test_hashes)
    note = _answer(ctx, item, stats, state, [asked], counted=False)
    return gates, note, state.test_hashes != before


def _green(
    ctx: ImplContext,
    item: Slice,
    stats: SliceStats,
    state: _SliceState,
    required: list[str],
    feedback: list[str],
    scout: bool = False,
) -> list[str]:
    """Run the coder until the tests and the code gates pass; returns the gate advisories.

    `scout`: the first call has its files picked (spec 47 section 6.5).
    """
    team = ctx.team
    tried = state.coder_failures
    for attempt in range(1, ctx.max_attempts + 1):
        stats.green_attempts += 1
        upgraded = upgrade_due(
            attempt, tried, on_change=ctx.upgrade_on_change, upgraded="coder" in stats.upgraded
        )
        if upgraded and "coder" not in stats.upgraded:
            stats.upgraded.append("coder")
            team.emit(f"{team.run_id} {item.id}: coder moved to the strong tier")
        elif not upgraded and attempt > UPGRADE_AFTER:
            team.log("coder-stays", f"{item.id}: attempt {attempt} after the same failure twice")
        changes, problems = _call_with_files(
            ctx,
            Role.CODER,
            upgraded,
            partial(_coder_brief, ctx, item, state, feedback),
            partial(write_code_with, ctx, tuple(feedback)),
            item.id,
            partial(_slice_pick, ctx, item, feedback) if scout and attempt == 1 else None,
        )
        if changes is None:
            feedback = [unread(ctx, Role.CODER)]
            tried.append(("unusable",))
            continue
        team.log("coder-files", changes.model_dump_json(indent=2))
        refused = answer_problems(ctx, changes)
        problems = problems or refused
        if not problems:
            _, problems = _apply(ctx, CODER, changes)
        ctx.disputes += changes.disputes
        if not problems and not changes.questions:  # the sandbox could only say the same
            problems = [
                f"{path} still does not exist, and the tests import {', '.join(names) or 'it'} "
                "from it: create it at exactly this path"
                for path, names in files_to_create(ctx, state.test_files).items()
            ]
        answer = _answer(ctx, item, stats, state, changes.questions) if changes.questions else ""
        if problems:
            ctx.ledger.refused(Role.CODER.value)
            feedback = [*problems, answer] if answer else problems
            tried.append(("refused", _lines_key(problems)))
            team.post(
                "sandbox", "coder", MessageType.FEEDBACK, None, f"{item.id}: " + "; ".join(problems)
            )
            continue
        failed, last, test_note = _green_steps(ctx, item, stats, state)
        gates, note = None, ""
        while failed is None and last is not None and not _missing(last, required):
            gates, note, again = _gates_with_tests(ctx, item, stats, state)
            if gates.passed:
                return gates.advisories
            if not again:
                break
            failed, last, test_note = _green_steps(ctx, item, stats, state)
        if failed is None and last is not None:
            missing = _missing(last, required)
            ctx.ledger.refused(Role.CODER.value)
            if missing:
                feedback = missing
                tried.append(("missing", frozenset(missing)))
                state.gate_counts.clear()
            else:
                assert gates is not None
                tried.append(("gates", _lines_key(gates.problems)))
                feedback = ["The tests pass, but the code gates failed:", *gates.problems]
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
            tried.append(failed_key(failed, item.test_ids))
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


def _lines_key(lines: Sequence[str]) -> frozenset[str]:
    return frozenset(normalised(line) for line in lines)


def failed_key(failed: SandboxResult, cases: Sequence[str]) -> tuple[Any, ...]:
    """What a failed step failed on (spec 72 section 3): the causes of its failing cases, or
    its output without ids, numbers and values when no case failed (a build, a type check)."""
    found = {tc: m for tc, m in failures_of(failed, cases).items() if m != NOT_RUN}
    causes = group_causes(found)
    if causes:
        return ("tests", failed.step.value, frozenset(c.signature for c in causes))
    return ("tests", failed.step.value, normalised(plain(failure_text(failed))))


def still_green(
    ctx: ImplContext, item: Slice, stats: SliceStats, state: _SliceState, required: list[str]
) -> tuple[list[str] | None, list[str]]:
    """The steps and gates without the coder (spec 47 section 6.22).

    Returns the gate advisories, or None with the failure for the coder.
    """
    failed, last, note = _green_steps(ctx, item, stats, state)
    if failed is not None:
        return None, [failure_text(failed), *([note] if note else [])]
    assert last is not None
    if missing := _missing(last, required):
        return None, missing
    gates, note, _ = _gates_with_tests(ctx, item, stats, state)
    if gates.passed:
        return gates.advisories, []
    problems = ["The tests pass, but the code gates failed:", *gates.problems]
    return None, [*problems, *([note] if note else [])]


def _review(
    ctx: ImplContext,
    item: Slice,
    system: str,
    diff: str,
    advisories: Sequence[str],
    later: Sequence[Slice] = (),
) -> CodeReview:
    for attempt in range(2):
        review = _call(
            ctx,
            Role.REVIEWER,
            False,
            partial(
                review_code,
                system=system,
                brief=review_brief(ctx, item, later),
                diff=diff,
                gates=tuple(advisories),
                disputes=tuple(ctx.disputes),
                feedback=(ctx.unread[Role.REVIEWER.value],) if attempt else (),
            ),
        )
        if review is not None:
            ctx.disputes.clear()
            return review
    raise _Stop(f"{item.id}: the reviewer's answer could not be read twice")


def _hand_over(
    ctx: ImplContext, issues: list[CodeIssue], later: Sequence[Slice]
) -> list[CodeIssue]:
    """Keep the findings only a later slice can settle for that slice; returns the others."""
    left = []
    for issue in issues:
        if may_wait(issue, ctx.checklists, {s.id for s in later}):
            assert issue.later is not None
            ctx.handed.setdefault(issue.later, []).append(issue_line(issue))
            ctx.team.log("review-note", f"{issue.later} gets: {issue_line(issue)}")
        else:
            left.append(issue)
    return left


def _refactor(
    ctx: ImplContext,
    item: Slice,
    stats: SliceStats,
    state: _SliceState,
    required: list[str],
    advisories: list[str],
    later: Sequence[Slice] = (),
) -> None:
    """Review rounds: blockers go back to the coder until a review has none (section 4.5).

    `later`: the slices still to be built, which a finding may wait for (spec 47 section 5.6).
    """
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
        review = _review(ctx, item, system, diff, advisories, later)
        team.log("review", review.model_dump_json(indent=2))
        issues, notes = normalise(review, ctx.checklists, ctx.profile, paths)
        issues = _hand_over(ctx, issues, later)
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
        note_fixes(item, stats, state, review_notes(item.id, settled.blockers))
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
        if state.green is not None:  # a stop from here on keeps the correction (47 section 5.2)
            state.green = snapshot(ctx.workspace, workspace_files(ctx.workspace))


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
    # Spec 47 section 4: the design readiness review; None when the run had none.
    readiness: Readiness | None = None
    # Spec 47 section 5.3: the smoke case of the first path passed.
    smoke: bool = False
    # Spec 47 section 5.2: the slice a stop left green (`ImplContext.green`), or empty.
    green: dict[str, Any] = Field(default_factory=dict)
    # Spec 47 section 5.6: the ST cases that wait for a slice.
    waiting: dict[str, str] = Field(default_factory=dict)
    # Spec 47 section 5.6: review findings by the slice that has to settle them.
    handed: dict[str, list[str]] = Field(default_factory=dict)
    # Spec 67 section 4: what the finished slices had to fix (`CarryNote.to_json`).
    carried: list[dict[str, str]] = Field(default_factory=list)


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
        readiness=ctx.readiness if ctx else None,
        smoke=ctx.smoke if ctx else False,
        green=dict(ctx.green) if ctx else {},
        waiting=dict(ctx.waiting) if ctx else {},
        handed={k: list(v) for k, v in ctx.handed.items()} if ctx else {},
        carried=[n.to_json() for n in ctx.carried] if ctx else [],
    )


def stats_from(data: dict[str, Any] | None) -> tuple[list[str], dict[str, SliceStats]]:
    if not data:
        return [], {}
    progress = ImplProgress.model_validate(data)
    return list(progress.done), {k: SliceStats(**v) for k, v in progress.stats.items()}


__all__ = [
    "named_files",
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
    "run_step",
    "slice_brief",
    "stats_from",
]
