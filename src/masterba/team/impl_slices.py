"""The loop over the slices of the plan (spec 44 section 4)."""

from masterba.impl.budget import REDO, average_stop, take_stop
from masterba.impl.carry import carried_keys
from masterba.impl.code_gates import hashes, snapshot
from masterba.impl.estimate import estimate, read_measures
from masterba.impl.ledger import split_line, token_split
from masterba.impl.workspace import workspace_files
from masterba.llm import LLMError
from masterba.models import Slice
from masterba.models.enums import Level
from masterba.team.impl_briefs import _design_changed, _is_redo, _test_layer
from masterba.team.impl_context import ImplContext, SliceStats
from masterba.team.impl_early import early_cases, path_is_open, run_again, run_first_path
from masterba.team.impl_loop import (
    _green,
    _red,
    _refactor,
    _SliceState,
    _Stop,
    _ut_ids,
    limits_now,
    still_green,
)
from masterba.team.impl_system import _put_back
from masterba.team.models import MessageType, TaskStatus


def _keep_green(ctx: ImplContext, item: Slice, state: _SliceState) -> None:
    """Commit the last green state of a slice the run could not finish (spec 47 section 5.2)."""
    assert state.green is not None
    _put_back(ctx, state.green)
    changed = {p for p, text in state.green.items() if state.before.get(p) != text}
    gone = set(state.before) - set(state.green)
    ctx.green = {
        "slice": item.id,
        "test_files": [p for p in state.test_files if p in state.green],
        "before": {p: state.before.get(p) for p in sorted(changed | gone)},
    }
    ctx.checkpoint(item, ctx.stats)


def _take_green(ctx: ImplContext, item: Slice, state: _SliceState) -> bool:
    """True when a stop left this slice green: `state` is then as it was."""
    if ctx.green.get("slice") != item.id:
        return False
    state.green = dict(state.before)
    for path, text in ctx.green["before"].items():
        if text is None:
            state.before.pop(path, None)
        else:
            state.before[path] = text
    state.test_files = list(ctx.green["test_files"])
    return True


def _costs(ctx: ImplContext, done: list[str]) -> list[tuple[str, int]]:
    """What each finished slice cost in this run, in the order they were finished (spec 55)."""
    redo = ctx.change.redo if ctx.change is not None else frozenset()
    parts = ctx.parts or {}
    keys = [s + REDO if s in redo else s for s in done]
    return [(key, parts.get(key, 0)) for key in keys]


def _estimate_rest(ctx: ImplContext, done: list[str]) -> str:
    """What the slices still to build and the system step may cost (spec 57 section 4)."""
    measures = read_measures(ctx.team.store.root)
    ut = {tc for tc, case in ctx.cases.items() if case.level is Level.UT}
    rows = ctx.ledger.calls()
    for item in ctx.architecture.plan.slices:  # what this run built adds to the measures
        if item.id in done:
            spent = sum(
                int(r.get("tokens_in") or 0) + int(r.get("tokens_out") or 0)
                for r in rows
                if r.get("slice") == item.id
            )
            if spent:
                measures.slice.append(spent / max(len(ut.intersection(item.test_ids)), 1))
    if measures.empty:
        return ""
    later = {
        s.id: len(ut.intersection(s.test_ids))
        for s in ctx.architecture.plan.slices
        if s.id not in done
    }
    system = sum(1 for case in ctx.cases.values() if case.level in (Level.IT, Level.ST))
    found = estimate(
        measures,
        ut_by_slice=later,
        ut=0,
        system_cases=system,
        before=False,
    )
    return f"{found['low']} to {found['high']} tokens"


def _carry_text(stats: SliceStats) -> str:
    """Spec 67 section 4: the notes shown to a slice and those that came back."""
    if not stats.carried:
        return ""
    return f", carried {len(stats.carried)}, repeated {len(stats.repeated)}"


def run_slices(ctx: ImplContext, done: list[str]) -> list[str]:
    """Run every slice not in `done`, in plan order; returns the escalations (empty: all green)."""
    team = ctx.team
    required: list[str] = []
    for item in ctx.architecture.plan.slices:
        if item.id not in done:  # spec 55 section 5: a safe point
            requested = take_stop(team.store, f"before {item.id}")
            if requested:
                return [requested]
        try:
            if path_is_open(ctx, done):
                run_first_path(ctx, done, required)
        except _Stop as stop:
            return [str(stop)]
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
        stats.carried = carried_keys(ctx.carried, item.id, ctx.carry_limit)  # spec 67 section 4
        state.shown = frozenset(stats.carried)
        try:
            team.set_status(tests_task, TaskStatus.IN_PROGRESS)
            changed = not _is_redo(ctx, item) or bool(
                set(item.test_ids) & (ctx.change.changed_tests if ctx.change else set())
            )
            kept = _take_green(ctx, item, state)
            if not kept:
                state.test_files = _red(ctx, item, stats) if changed else []
            state.test_hashes = hashes(ctx.workspace, _test_layer(ctx))
            team.set_status(tests_task, TaskStatus.DONE)
            team.set_status(code_task, TaskStatus.IN_PROGRESS)
            required += _ut_ids(item, ctx.cases)
            feedback = [
                "The design of this slice changed; update the code to match."
                if _is_redo(ctx, item)
                else "The tests of this slice fail; write the code that makes them pass."
            ]
            found: list[str] | None = [] if kept else None
            if not kept and _is_redo(ctx, item) and not _design_changed(ctx, item):
                found, feedback = still_green(ctx, item, stats, state, required)
            advisories = (
                found
                if found is not None
                else _green(
                    ctx,
                    item,
                    stats,
                    state,
                    required,
                    feedback,
                    scout=_is_redo(ctx, item) or bool(item.depends_on),
                )
            )
            state.green = snapshot(ctx.workspace, workspace_files(ctx.workspace))
            passed = early_cases(ctx, item, stats, state, required, done)
            team.set_status(code_task, TaskStatus.DONE)
            team.set_status(review_task, TaskStatus.IN_PROGRESS)
            code = snapshot(ctx.workspace, workspace_files(ctx.workspace))
            later = [s for s in ctx.architecture.plan.slices if s.id not in {*done, item.id}]
            if code != state.before:  # spec 47 section 6.22: no diff, no review
                _refactor(ctx, item, stats, state, required, advisories, later)
            else:  # the log also ends the slice: its last answer is not taken for an untried one
                team.log("review-skipped", f"{item.id}: no file changed")
            if snapshot(ctx.workspace, workspace_files(ctx.workspace)) != code:
                run_again(ctx, stats, passed)
        except _Stop as stop:
            if state.green is not None and "token budget" in str(stop):
                _keep_green(ctx, item, state)
            return [str(stop)]
        except (LLMError, KeyboardInterrupt):
            if state.green is not None:
                _keep_green(ctx, item, state)
            raise
        team.set_status(review_task, TaskStatus.DONE)
        done.append(item.id)
        ctx.green = {}
        ctx.handed.pop(item.id, None)
        ctx.carried += state.found.values()  # spec 67 section 2: a finished slice fixed them
        stats.fixed = list(state.found)  # spec 68 section 2
        last_redo = _is_redo(ctx, item) and ctx.change and set(ctx.change.redo) <= set(done)
        if item.id in ctx.architecture.plan.first_path or last_redo:
            ctx.smoke = False  # built now, or a DR may have changed an account or the start data
        ctx.checkpoint(item, ctx.stats)
        upgraded = f", upgraded: {', '.join(stats.upgraded)}" if stats.upgraded else ""
        team.post(
            "coder",
            "team",
            MessageType.DONE,
            None,
            f"{item.id} green after {stats.green_attempts} coder attempt(s) and "
            f"{stats.review_rounds} review(s){upgraded}{_carry_text(stats)}",
        )
        stages = ("redo",) if _is_redo(ctx, item) else ("slices", "early")
        rows = [
            r for r in ctx.ledger.calls() if r.get("slice") == item.id and r.get("stage") in stages
        ]
        team.emit(f"{team.run_id} {item.id}: green ({split_line(token_split(rows))})")  # spec 56
        rest = _estimate_rest(ctx, done)
        if rest:
            team.emit(f"{team.run_id} estimate of the rest: {rest}")  # spec 57 section 4
        if any(s.id not in done for s in ctx.architecture.plan.slices):
            too_dear = average_stop(_costs(ctx, done), limits_now(ctx))
            if too_dear:
                return [too_dear]
    try:
        if path_is_open(ctx, done):
            run_first_path(ctx, done, required)
    except _Stop as stop:
        return [str(stop)]
    return []


__all__ = ["run_slices"]
