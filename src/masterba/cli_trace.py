"""`masterba run trace`: a run's calls across its agents, as text, JSON or OTLP (spec 64)."""

import argparse
import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from masterba.trace_store import ProjectStore
from masterba.tracing import read_trace, render_text, summarize, timeline, to_otlp

_RUN = re.compile(r"^RUN-\d{4}$")


def _run_id(value: str) -> str:
    if not _RUN.match(value):
        raise argparse.ArgumentTypeError(f"not a run id: {value!r} (RUN-####)")
    return value


def add_trace_parser(stages: Any, project_id: Callable[[str], str]) -> None:
    trace = stages.add_parser(
        "trace", help="print who called a model in a run, when, for how many tokens (spec 64)"
    )
    trace.add_argument("run", type=_run_id, metavar="RUN-####")
    trace.add_argument("--project", type=project_id, required=True)
    trace.add_argument("--json", action="store_true", help="the summary and timeline as JSON")
    trace.add_argument(
        "--otlp", type=Path, default=None, metavar="FILE", help="also write OTLP JSON to FILE"
    )


def trace_cli(args: argparse.Namespace, store: ProjectStore) -> int:
    """0 with a trace; 3 when the run has none (it ran before spec 64 or never started)."""
    rows = read_trace(store.path / "runs" / args.run)
    if not rows:
        sys.stderr.write(f"{args.run} of {store.project_id} has no trace\n")
        return 3
    summary, entries = summarize(rows), timeline(rows)
    if args.otlp is not None:
        data = to_otlp(rows, store.project_id, args.run)
        args.otlp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if args.json:
        out = {"summary": summary, "timeline": entries}
        if args.otlp is not None:
            out["otlp"] = str(args.otlp)
        sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(render_text(summary, entries))
        if args.otlp is not None:
            sys.stdout.write(f"OTLP written to {args.otlp}\n")
    return 0


__all__ = ["add_trace_parser", "trace_cli"]
