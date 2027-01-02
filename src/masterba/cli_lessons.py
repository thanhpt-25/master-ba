"""`masterba lessons ledger|report`: the memory of lessons (spec 68); no model call."""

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


def dispatch_lessons(args: argparse.Namespace, root: Path) -> int:
    command: str = args.lessons_command
    if command == "ledger":
        rows = build_ledger(root)
        path = write_ledger(root, rows)
        runs = {(r.project, r.run_id) for r in rows}
        _emit({"ledger": str(path), "rows": len(rows), "runs": len(runs)})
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


__all__ = ["add_lessons_parsers", "dispatch_lessons"]
