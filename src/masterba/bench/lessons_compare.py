"""Whether the lessons help: first-round keys with and without a lesson in two batches (spec 70)."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from statistics import mean

from masterba.bench.record import RunRecord

# A benchmark stage (spec 15) and the stage a lesson names (the run's document type).
STAGES = {"brd": "BRD", "srs": "SRS", "basic": "BASIC_DESIGN", "detail": "DETAIL_DESIGN"}
LessonKey = tuple[str, str, str]  # stage, role, key


def lesson_keys(records: Iterable[RunRecord]) -> set[LessonKey]:
    out: set[LessonKey] = set()
    for record in records:
        for line in record.lessons:
            parts = line.split(" ", 2)
            if len(parts) == 3:
                out.add((parts[0], parts[1], parts[2]))
    return out


def split_counts(record: RunRecord, keys: set[LessonKey]) -> tuple[int, int]:
    """First-round keys of one run: those with a lesson, and the others (the control)."""
    with_lesson = without = 0
    for stage in record.stages:
        name = STAGES.get(stage.stage, stage.stage)
        for role, found in stage.first_round.items():
            for key in found:
                if (name, role, key) in keys:
                    with_lesson += 1
                else:
                    without += 1
    return with_lesson, without


@dataclass(frozen=True)
class Side:
    runs: int
    with_lesson: float | None
    control: float | None


def side(records: Sequence[RunRecord], keys: set[LessonKey]) -> Side:
    counts = [split_counts(r, keys) for r in records]
    if not counts:
        return Side(0, None, None)
    return Side(
        len(counts), round(mean(c[0] for c in counts), 2), round(mean(c[1] for c in counts), 2)
    )


def _drop(before: float | None, after: float | None) -> float | None:
    if before is None or after is None or before == 0:
        return None
    return (before - after) / before


def _n(value: float | None) -> str:
    return "-" if value is None else f"{value:g}"


def verdict(
    a: Side,
    b: Side,
    *,
    tokens: tuple[float | None, float | None],
    score: tuple[float | None, float | None],
    lesson_drop: float,
) -> str:
    drop = _drop(a.with_lesson, b.with_lesson)
    if drop is None or drop < lesson_drop:
        return "not shown"
    if tokens[0] is not None and tokens[1] is not None and tokens[1] > tokens[0]:
        return "not shown"
    if score[0] is not None and score[1] is not None and score[1] < score[0]:
        return "not shown"
    return "lessons help"


def lessons_markdown(
    before: dict[str, list[RunRecord]],
    after: dict[str, list[RunRecord]],
    *,
    tokens: tuple[float | None, float | None],
    score: tuple[float | None, float | None],
    lesson_drop: float,
) -> str:
    """The section of spec 70 section 5; empty when neither batch ran with lessons."""
    every_before = [r for runs in before.values() for r in runs]
    every_after = [r for runs in after.values() for r in runs]
    keys = lesson_keys(every_after)
    if not keys and not lesson_keys(every_before):
        return ""
    lines = [
        "## Lessons",
        "",
        f"{len(keys)} lesson key(s) in the later batch. First-round keys per run:",
        "",
        "| Case | Measure | Before | After | Drop |",
        "|---|---|---|---|---|",
    ]
    cases = [("all", every_before, every_after)] + [
        (c, before.get(c, []), after.get(c, [])) for c in sorted(set(before) | set(after))
    ]
    for case, x, y in cases:
        a, b = side(x, keys), side(y, keys)
        for name, p, q in (
            ("with a lesson", a.with_lesson, b.with_lesson),
            ("control", a.control, b.control),
        ):
            drop = _drop(p, q)
            shown = "-" if drop is None else f"{drop:.0%}"
            lines.append(f"| {case} | {name} | {_n(p)} | {_n(q)} | {shown} |")
    a, b = side(every_before, keys), side(every_after, keys)
    result = verdict(a, b, tokens=tokens, score=score, lesson_drop=lesson_drop)
    lines += [
        "",
        f"Verdict: **{result}** (keys with a lesson down by at least {lesson_drop:.0%}, tokens "
        "per run not up, reviewer average not down).",
    ]
    return "\n".join(lines) + "\n"


__all__ = [
    "STAGES",
    "Side",
    "lesson_keys",
    "lessons_markdown",
    "side",
    "split_counts",
    "verdict",
]
