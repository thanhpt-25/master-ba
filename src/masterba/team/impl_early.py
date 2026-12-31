"""IT and ST as soon as they can run (spec 47 section 5).

An IT or ST case is ready when every slice that owns something it verifies is done. The cases a
slice makes ready run with that slice, so a failure is fixed with its brief. The smoke case of
the first path (sign in as each role, create the start data) must pass before anything else is
built on it.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from functools import partial

from masterba.impl.agents import CoderQuestion
from masterba.impl.causes import Signature, signature
from masterba.impl.code_gates import hashes, snapshot
from masterba.impl.docker_sandbox import SandboxUnavailableError, unset_settings
from masterba.impl.paths import layer_of
from masterba.impl.sandbox import SandboxStep, cut, tc_ids_in
from masterba.impl.test_accounts import refused
from masterba.impl.workspace import tests_naming, workspace_files
from masterba.models import Layer, Slice
from masterba.models.enums import Level, TestResult
from masterba.team.impl_briefs import (
    SMOKE_ID,
    _e2e_files,
    _owners,
    _test_layer,
    early_e2e_brief,
    level_ids,
    pick_brief,
)
from masterba.team.impl_context import ImplContext, SliceStats
from masterba.team.impl_loop import (
    _green,
    _only_in_tests,
    _refactor,
    _SliceState,
    _Stop,
    failure_text,
    run_step,
)
from masterba.team.impl_system import (
    SystemStats,
    _answer,
    _case_messages,
    _put_back,
    _write_e2e,
    is_automatic,
    write_missing_it,
)
from masterba.team.models import MessageType


class _Lost(_Stop):
    """The sandbox could not run the cases: it says nothing about the code."""


IT_FIXES = 2  # turns of the coder on the early cases of a slice; what is left waits
ST_FIXES = 2
SMOKE_FIXES = 3
_FAILURE_CHARS = 6_000


@dataclass
class _Work:
    """One slice while its early cases run."""

    item: Slice
    stats: SliceStats
    state: _SliceState
    required: list[str]


def ready_cases(ctx: ImplContext, item: Slice, done: Collection[str], level: Level) -> list[str]:
    """The cases of `level` that become ready with `item`, given the slices done before it."""
    after = {*done, item.id}
    out: list[str] = []
    for tc in level_ids(ctx, level):
        owners = {s.id for s in _owners(ctx, [tc])}
        if item.id in owners and owners <= after:
            out.append(tc)
    return out


def _named_in(ctx: ImplContext) -> set[str]:
    texts = (
        (ctx.workspace / p).read_text(encoding="utf-8", errors="replace") for p in _e2e_files(ctx)
    )
    return set(tc_ids_in(*texts))


def _production(ctx: ImplContext) -> dict[str, str]:
    files = [p for p in workspace_files(ctx.workspace) if layer_of(ctx.profile, p) != Layer.TEST]
    return snapshot(ctx.workspace, files)


def _failing(
    ctx: ImplContext, step: SandboxStep, ids: Sequence[str]
) -> tuple[list[str], str, dict[str, str]]:
    """The cases of `ids` that do not pass, the output for the agents, the message per case."""
    try:
        result = run_step(ctx, step, ids)
    except SandboxUnavailableError as error:
        raise _Lost(f"early {step.value}: the sandbox was lost: {error}") from error
    if result.timed_out:
        raise _Lost(
            f"early {step.value}: the sandbox step ran out of time after {result.seconds:.0f} s"
        )
    if result.passed and not result.cases:
        return [], "", {}  # the stack cannot run single cases: the system step runs them
    by_tc = result.results_by_tc()
    left = [tc for tc in ids if by_tc.get(tc) not in (TestResult.PASSED, TestResult.SKIPPED)]
    if not left:
        return [], "", {}
    text = failure_text(result)
    ctx.team.log(f"early-{step.value}", text)
    head = f"These cases do not pass in the {step.value} step: {', '.join(left)}\n"
    if held := [p for p in _test_layer(ctx) if tests_naming(ctx.workspace, [p]) & set(left)]:
        head += f"Their tests are in {', '.join(held)}\n"  # spec 47 6.18: the briefs show them
    return left, head + cut(text, _FAILURE_CHARS), _case_messages(result, left)


def _ask_writer(ctx: ImplContext, work: _Work, cases: Sequence[str], text: str) -> tuple[str, bool]:
    """The e2e writer reads a failure first: its note, and whether it changed the tests or put a
    case off."""
    before = (dict(work.state.test_hashes), dict(ctx.waiting))
    question = (
        "This test fails against the running app. When the test and the app disagree on a title, "
        "a format or a value the design does not fix, correct the test to match the app. Keep "
        f"what the case checks.\n{text}"
    )
    asked = [
        CoderQuestion(test_id=tc, question=question if n == 0 else "The same run; see above.")
        for n, tc in enumerate(cases)
    ]
    note = _to_writer(ctx, work, cases, asked)
    return note, (work.state.test_hashes, ctx.waiting) != before


def _to_writer(
    ctx: ImplContext, work: _Work, cases: Sequence[str], asked: Sequence[CoderQuestion]
) -> str:
    return _answer(
        ctx,
        SystemStats(),  # not counted in the questions of the system step
        work.state,
        asked,
        sorted({*_named_in(ctx), *cases}),
        make=partial(early_e2e_brief, ctx, cases, [work.item]),
        slice_id=work.item.id,
    )


def _fix(ctx: ImplContext, work: _Work, feedback: list[str]) -> bool:
    """One turn of the coder; False when the slice did not come back green and was put back."""
    saved = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    work.state.gate_counts.clear()
    # Spec 47 5.6: the test writer may not change an end-to-end test.
    work.state.ask_st = lambda asked: _to_writer(ctx, work, [q.test_id for q in asked], asked)
    try:
        _green(ctx, work.item, work.stats, work.state, work.required, feedback, scout=True)
    except _Stop as stop:
        if not str(stop).startswith(f"{work.item.id}: "):
            raise  # the budget
        _put_back(ctx, saved)
        work.state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
        ctx.team.log("early-undone", str(stop))
        return False
    finally:
        work.state.ask_st = None
    if work.state.green is not None:  # inside a slice: a stop from here on keeps this state
        work.state.green = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    return True


def _unset_note(names: Sequence[str]) -> str:
    return (
        f"The system was started without a value for {', '.join(names)}. The test environment "
        "sets a setting of the design to the value .env.example gives it; compose.yaml is not "
        "used there. Give it a working example value in .env.example (never a real secret), and "
        "add no default to the code that the design does not name."
    )


def _causes(left: Sequence[str], messages: dict[str, str]) -> frozenset[tuple[str, Signature]]:
    """The failing cases with the cause of each (spec 54)."""
    return frozenset((tc, signature(tc, messages.get(tc, ""))) for tc in left)


def _prove(
    ctx: ImplContext,
    work: _Work,
    step: SandboxStep,
    ids: Sequence[str],
    *,
    asks: int,
    fixes: int,
    no_gain_ends: bool = True,
) -> tuple[list[str], dict[str, str]]:
    """Run `ids` and fix what fails, the e2e writer and the coder in turn; what still fails.

    `no_gain_ends`: a turn of the coder that leaves the same cases failing for the same causes
    ends the fixes (spec 54); the smoke case keeps its turns, because its failure stops the run.
    """
    writer = asks > 0
    told: list[str] = []
    fixed: frozenset[tuple[str, Signature]] | None = None  # what failed before the coder's turn
    while True:
        ids = [tc for tc in ids if tc not in ctx.waiting and is_automatic(ctx, tc)]
        if not ids:
            return [], {}
        left, text, messages = _failing(ctx, step, ids)
        if not left or not fixes:
            return left, messages
        now = _causes(left, messages)
        if no_gain_ends and now == fixed:
            ctx.team.log("early-no-gain", f"{work.item.id}: the same causes after a fix: {text}")
            return left, messages
        feedback = [text]
        # Spec 47 6.15: neither the test nor a second turn of the coder gives a setting its value.
        if unset := unset_settings(ctx.workspace, ctx.profile, text):
            note = _unset_note(unset)
            if unset == told:
                return left, {tc: f"{note} {messages.get(tc, '')}".strip() for tc in left}
            told, writer = unset, False
            feedback.insert(0, note)
        if writer and asks:
            asks, writer = asks - 1, False
            note, changed = _ask_writer(ctx, work, left, text)
            if changed:
                fixed = None  # the tests changed: the next run is not the coder's result
                continue
            feedback.append(note)
        fixes, writer, fixed = fixes - 1, True, now
        if not _fix(ctx, work, feedback):
            return left, messages


def _write(ctx: ImplContext, work: _Work, ids: Sequence[str]) -> None:
    """The e2e writer writes these cases; its files must compile."""
    first: list[str] = []
    title = f"write the end-to-end tests of {work.item.id} {work.item.title}"
    pick = partial(pick_brief, ctx, title, ids, ())
    for _ in range(2):
        _write_e2e(
            ctx,
            SystemStats(),
            ids,
            first,
            partial(early_e2e_brief, ctx, ids, [work.item]),
            pick if not first and SMOKE_ID not in ids else None,
            work.item.id,
        )
        check = run_step(ctx, SandboxStep.TYPECHECK)
        if not _only_in_tests(ctx, check):
            break
        first = ["The test files do not compile; correct them:", failure_text(check)]
    work.state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))


def _early_st(ctx: ImplContext, work: _Work, ids: Sequence[str]) -> list[str]:
    """Write and run the ST cases that are ready; the cases left to the system step."""
    if not ids:
        return []
    named = _named_in(ctx)
    changed = ctx.change.changed_tests if ctx.change else frozenset()
    new = [tc for tc in ids if tc not in named or tc in changed]
    if new:
        saved = snapshot(ctx.workspace, workspace_files(ctx.workspace))
        try:
            _write(ctx, work, new)
        except _Stop as stop:
            if "token budget" in str(stop):
                raise
            _put_back(ctx, saved)
            work.state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
            ctx.team.log("early-undone", str(stop))
            return list(ids)
    return _prove(ctx, work, SandboxStep.TEST_ST, ids, asks=ST_FIXES, fixes=ST_FIXES)[0]


def _leave(work: _Work, left: Sequence[str]) -> None:
    if left:
        work.stats.advise([f"left to the system step: {', '.join(left)}"])


def early_cases(
    ctx: ImplContext,
    item: Slice,
    stats: SliceStats,
    state: _SliceState,
    required: list[str],
    done: Collection[str],
) -> dict[SandboxStep, list[str]]:
    """Run what this green slice makes ready; returns the cases that pass, per step."""
    work = _Work(item, stats, state, required)
    state.asked_before = stats.questions
    passed: dict[SandboxStep, list[str]] = {}
    stage = ctx.ledger.stage
    ctx.ledger.at("early", item.id)
    ctx.unbuilt = _unbuilt(ctx, {*done, item.id})
    try:
        _run_ready(ctx, work, done, passed)
    except _Lost as lost:  # the slice is green: its work is kept, the system step runs the cases
        ctx.team.log("early-lost", str(lost))
    finally:
        ctx.unbuilt = ()
    if state.green is not None:  # with the tests written here
        state.green = snapshot(ctx.workspace, workspace_files(ctx.workspace))
    ctx.ledger.at(stage, item.id)
    return passed


def _unbuilt(ctx: ImplContext, built: Collection[str]) -> tuple[Slice, ...]:
    return tuple(s for s in ctx.architecture.plan.slices if s.id not in built)


def _run_ready(
    ctx: ImplContext,
    work: _Work,
    done: Collection[str],
    passed: dict[SandboxStep, list[str]],
) -> None:
    item = work.item
    ids = ready_cases(ctx, item, done, Level.IT)
    untested = write_missing_it(ctx, work.state, ids)
    _leave(work, untested)
    ids = [tc for tc in ids if tc not in untested]
    if ids:
        left, _ = _prove(ctx, work, SandboxStep.TEST_IT, ids, asks=0, fixes=IT_FIXES)
        _leave(work, left)
        passed[SandboxStep.TEST_IT] = [tc for tc in ids if tc not in left]
    path = ctx.architecture.plan.first_path
    if path and ctx.frontend and ctx.smoke:  # before the smoke case there is nothing to sign in to
        back = [tc for tc, slice_id in ctx.waiting.items() if slice_id == item.id]
        for tc in back:
            del ctx.waiting[tc]
        ids = [tc for tc in ready_cases(ctx, item, done, Level.ST) if tc not in ctx.waiting]
        ids = [*back, *(tc for tc in ids if tc not in back)]
        try:
            left = _early_st(ctx, work, ids)
        except BaseException:  # a stop, also by Ctrl-C: the resume runs them again
            ctx.waiting = {**dict.fromkeys(back, item.id), **ctx.waiting}
            raise
        _leave(work, left)
        waits = [tc for tc in ids if tc in ctx.waiting]
        if waits:
            work.stats.advise([f"{tc} waits for {ctx.waiting[tc]}" for tc in waits])
        done_now = [tc for tc in ids if is_automatic(ctx, tc)]
        passed[SandboxStep.TEST_ST] = [tc for tc in done_now if tc not in {*left, *waits}]


def run_again(
    ctx: ImplContext, stats: SliceStats, passed: dict[SandboxStep, list[str]]
) -> list[str]:
    """After a review changed the code: the cases that passed before and do not any more."""
    lost: list[str] = []
    try:
        for step, ids in passed.items():
            if ids:
                lost += _failing(ctx, step, ids)[0]
    except _Lost as gone:
        ctx.team.log("early-lost", str(gone))
    if lost:
        stats.advise([f"left to the system step after the review: {', '.join(lost)}"])
    return lost


def path_is_open(ctx: ImplContext, done: Collection[str]) -> bool:
    """True when the first path is built and its smoke case has not passed yet."""
    path = ctx.architecture.plan.first_path
    return bool(ctx.frontend and path and not ctx.smoke and set(path) <= set(done))


def _path_stop(messages: dict[str, str]) -> _Stop:
    text = messages.get(SMOKE_ID, "it did not run; the system did not start")
    if refused(text):
        return _Stop(
            f'first path: design gap: the smoke case is refused with "{cut(text, 300)}" while it '
            "signs in and creates the start data; the design does not say which account may do "
            "that. Settle which role or seed account does it, without loosening an access rule "
            "of a requirement"
        )
    return _Stop(
        "first path: no progress: the smoke case (sign in, create the start data) still fails "
        f"after {SMOKE_FIXES} fixes: {cut(text, 600)}"
    )


def run_first_path(ctx: ImplContext, done: Collection[str], required: list[str]) -> None:
    """Section 5.3: write and pass the smoke case, then the ST cases of the path."""
    path = ctx.architecture.plan.first_path
    items = [s for s in ctx.architecture.plan.slices if s.id in path]
    item = items[-1].model_copy(
        update={"design_refs": list(dict.fromkeys(r for s in items for r in s.design_refs))}
    )
    stats = ctx.stats.setdefault(item.id, SliceStats())
    ctx.ledger.at("early", item.id)
    ctx.team.begin_round()
    state = _SliceState(before=snapshot(ctx.workspace, workspace_files(ctx.workspace)))
    state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
    work = _Work(item, stats, state, required)
    production = _production(ctx)
    try:
        if SMOKE_ID not in _named_in(ctx):
            _write(ctx, work, [SMOKE_ID])
        prove = partial(_prove, ctx, work, SandboxStep.TEST_ST, [SMOKE_ID], no_gain_ends=False)
        left, messages = prove(asks=SMOKE_FIXES, fixes=SMOKE_FIXES)
        if left:
            raise _path_stop(messages)
        built = [s for s in ctx.architecture.plan.slices if s.id in done]
        ready = [
            tc
            for tc in level_ids(ctx, Level.ST)
            if tc not in ctx.waiting
            and (owners := {s.id for s in _owners(ctx, [tc])})
            and owners <= {s.id for s in built}
        ]
        ctx.unbuilt = _unbuilt(ctx, {s.id for s in built})
        if ctx.unbuilt:  # else the system step runs them all
            _leave(work, _early_st(ctx, work, ready))
        if _production(ctx) != production:
            _refactor(ctx, item, stats, state, required, [])
            left, messages = prove(asks=0, fixes=1)
            if left:
                raise _path_stop(messages)
    except _Stop:
        _put_back(ctx, {**state.before, **snapshot(ctx.workspace, _e2e_files(ctx))})
        ctx.checkpoint(item, ctx.stats)  # the tests stay for the resume
        raise
    finally:
        ctx.unbuilt = ()
    ctx.smoke = True
    ctx.checkpoint(item, ctx.stats)
    ctx.team.post(
        "e2e-writer",
        "team",
        MessageType.DONE,
        None,
        f"first path ({', '.join(path)}): the smoke case passes",
    )
    ctx.team.emit(f"{ctx.team.run_id} first path: smoke case green")


__all__ = [
    "early_cases",
    "path_is_open",
    "ready_cases",
    "run_again",
    "run_first_path",
]
