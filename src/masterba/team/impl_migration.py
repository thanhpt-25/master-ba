"""The database migration of a finished system (spec 50 section 3): written by the sandbox."""

import re

from masterba.impl.docker_sandbox import SandboxUnavailableError
from masterba.impl.sandbox import SandboxStep, cut
from masterba.team.impl_context import MAX_ADVISORIES, ImplContext
from masterba.team.impl_loop import run_step
from masterba.team.impl_system import SystemStats

_DATA_LOSS = re.compile(r"@data-loss (\S+)")
REASON_CHARS = 600


def _first(stats: SystemStats, lines: list[str]) -> None:
    """These lines lead the advisories: the limit never cuts them."""
    stats.advisories = [*lines, *stats.advisories][:MAX_ADVISORIES]


def write_migration(ctx: ImplContext, stats: SystemStats) -> list[str]:
    """Add the new migration files to the workspace; returns their paths. Never fails the run."""
    rules = ctx.profile.migrations
    if rules is None or not (ctx.workspace / rules.needs).is_file():
        return []
    try:
        result = run_step(ctx, SandboxStep.MIGRATION)
        problem = "" if result.passed else (result.stderr or result.stdout or "no output").strip()
    except SandboxUnavailableError as error:
        result, problem = None, str(error)
    if result is None or problem:
        ctx.team.log("system-migration", problem)
        reason = cut(problem, REASON_CHARS)
        _first(stats, [f"no database migration was written for this version: {reason}"])
        return []
    new = {p: t for p, t in result.files.items() if not (ctx.workspace / p).exists()}
    lost: list[str] = []
    for path, text in sorted(new.items()):
        target = ctx.workspace / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        lost += _DATA_LOSS.findall(text)
        ctx.team.emit(f"{ctx.team.run_id} system: migration {path}")
    if lost:
        _first(
            stats,
            [
                "the new migration drops stored data and stops at start while there is any "
                f"(see the README of the system): {', '.join(lost)}"
            ],
        )
    return sorted(new)
