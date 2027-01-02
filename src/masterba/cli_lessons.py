"""`masterba lessons ...`: the ledger (spec 68) and approved lessons (spec 69); no model call."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from masterba.lessons import (
    LEDGER,
    MIN_PROJECTS,
    MIN_RUNS,
    build_ledger,
    lessons_report,
    read_ledger,
    write_ledger,
)
from masterba.lessons.batch import batch_rows
from masterba.lessons.store import LessonError, approve, listing, propose, set_aside

LESSON_ERRORS = (LessonError,)


def _emit(data: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def add_lessons_parsers(commands: Any) -> None:
    lessons = commands.add_parser(
        "lessons", help="what the agents were stopped for, across runs; no model call"
    )
    subs = lessons.add_subparsers(dest="lessons_command", required=True)
    subs.add_parser("ledger", help=f"rebuild {LEDGER} from every run of the work tree")
    report = subs.add_parser("report", help="the ledger per key, most runs first")
    report.add_argument("--stage", default=None, help="only this stage (SRS, CODE, ...)")
    report.add_argument(
        "--source", default=None, choices=["qa", "gate", "code-gate", "review"], help="only this"
    )
    report.add_argument("--top", type=int, default=None, help="at most this many keys")
    report.add_argument("--min-runs", type=int, default=MIN_RUNS)
    report.add_argument("--min-projects", type=int, default=MIN_PROJECTS)
    report.add_argument("--rebuild", action="store_true", help="rebuild the ledger first")

    proposed = subs.add_parser("propose", help="a pending lesson for each new candidate key")
    proposed.add_argument("--min-runs", type=int, default=MIN_RUNS)
    proposed.add_argument("--min-projects", type=int, default=MIN_PROJECTS)
    proposed.add_argument(
        "--batch", type=Path, default=None, help="a benchmark batch instead of the work tree"
    )
    proposed.add_argument(
        "--hold-out", action="append", default=[], help="with --batch: a case left out"
    )
    listed = subs.add_parser("list", help="the lessons, with what happened after an approval")
    listed.add_argument(
        "--status", default=None, choices=["pending", "approved", "rejected", "retired"]
    )
    approved = subs.add_parser("approve", help="put a pending lesson into the prompts")
    approved.add_argument("lesson")
    approved.add_argument("--text", default=None, help="a better text for the lesson")
    for name, what in (("reject", "a pending lesson"), ("retire", "an approved lesson")):
        aside = subs.add_parser(name, help=f"take {what} out of the prompts")
        aside.add_argument("lesson")
        aside.add_argument("--note", default="", help="why, for example: a fault of the harness")


def dispatch_lessons(args: argparse.Namespace, root: Path) -> int:
    command: str = args.lessons_command
    if command == "ledger":
        rows = build_ledger(root)
        path = write_ledger(root, rows)
        runs = {(r.project, r.run_id) for r in rows}
        _emit({"ledger": str(path), "rows": len(rows), "runs": len(runs)})
        return 0
    if command == "propose":
        if args.hold_out and args.batch is None:
            raise LessonError("--hold-out needs --batch")
        from_batch = batch_rows(args.batch, args.hold_out) if args.batch is not None else None
        added = propose(
            root, rows=from_batch, min_runs=args.min_runs, min_projects=args.min_projects
        )
        _emit({"proposed": [x.model_dump(mode="json") for x in added]})
        return 0
    if command == "list":
        _emit({"lessons": listing(root, args.status)})
        return 0
    if command == "approve":
        _emit({"lesson": approve(root, args.lesson, text=args.text).model_dump(mode="json")})
        return 0
    if command in ("reject", "retire"):
        if command == "reject":
            lesson = set_aside(root, args.lesson, "rejected", args.note)
        else:
            lesson = set_aside(root, args.lesson, "retired", args.note)
        _emit({"lesson": lesson.model_dump(mode="json")})
        return 0
    rows_read = None if args.rebuild else read_ledger(root)
    if rows_read is None:
        rows_read = build_ledger(root)
        write_ledger(root, rows_read)
    report = lessons_report(
        rows_read,
        stage=args.stage,
        source=args.source,
        top=args.top,
        min_runs=args.min_runs,
        min_projects=args.min_projects,
    )
    _emit(report)
    return 0 if report["rows"] else 3


__all__ = ["LESSON_ERRORS", "add_lessons_parsers", "dispatch_lessons"]
