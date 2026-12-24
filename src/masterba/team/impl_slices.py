"""The loop over the slices of the plan (spec 44 section 4)."""

from masterba.impl.code_gates import hashes, snapshot
from masterba.impl.workspace import workspace_files
from masterba.team.impl_briefs import _is_redo, _test_layer
from masterba.team.impl_context import ImplContext, SliceStats
from masterba.team.impl_early import early_cases, path_is_open, run_again, run_first_path
from masterba.team.impl_loop import _green, _red, _refactor, _SliceState, _Stop, _ut_ids
from masterba.team.models import MessageType, TaskStatus


def run_slices(ctx: ImplContext, done: list[str]) -> list[str]:
    """Run every slice not in `done`, in plan order; returns the escalations (empty: all green)."""
    team = ctx.team
    required: list[str] = []
    for item in ctx.architecture.plan.slices:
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
            passed = early_cases(ctx, item, stats, state, required, done)
            team.set_status(code_task, TaskStatus.DONE)
            team.set_status(review_task, TaskStatus.IN_PROGRESS)
            code = snapshot(ctx.workspace, workspace_files(ctx.workspace))
            _refactor(ctx, item, stats, state, required, advisories)
            if snapshot(ctx.workspace, workspace_files(ctx.workspace)) != code:
                run_again(ctx, stats, passed)
        except _Stop as stop:
            return [str(stop)]
        team.set_status(review_task, TaskStatus.DONE)
        done.append(item.id)
        if item.id in ctx.architecture.plan.first_path:
            ctx.smoke = False  # built now, or again for a DR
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
    try:
        if path_is_open(ctx, done):
            run_first_path(ctx, done, required)
    except _Stop as stop:
        return [str(stop)]
    return []


__all__ = ["run_slices"]
