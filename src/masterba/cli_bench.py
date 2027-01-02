"""`masterba bench run|report|replay`: the quality benchmark (spec 17)."""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from masterba.accounts.prices import PriceTable
from masterba.bench import (
    BenchError,
    CaseError,
    Models,
    Thresholds,
    compare_markdown,
    find_case,
    list_cases,
    load_batch,
    replay_recording,
    run_batch,
    to_markdown,
)
from masterba.bench.replay import REPORT
from masterba.llm import LLM

CASES = Path("benchmarks/cases")
THRESHOLDS = Path("benchmarks/thresholds.json")
BENCH_ERRORS = (BenchError, CaseError)


def add_bench_parsers(commands: Any) -> None:
    bench = commands.add_parser("bench", help="quality benchmark of the document stages")
    subs = bench.add_subparsers(dest="bench_command", required=True)

    run = subs.add_parser("run", help="run the chain on benchmark cases; calls the models")
    run.add_argument("--case", action="append", default=[], help="a case id; repeatable")
    run.add_argument("--all", action="store_true", help="every case of --cases")
    run.add_argument("--cases", type=Path, default=CASES, help="folder of the cases")
    run.add_argument("--model", required=True, help="model of the writers")
    run.add_argument("--qa-model", default=None, help="model of QA (default: --model)")
    run.add_argument("--test-model", default=None, help="model of the testers (default: --model)")
    run.add_argument("--repeat", type=int, default=1, help="runs per case")
    run.add_argument("--out", type=Path, required=True, help="folder of the batch")
    run.add_argument("--prices", type=Path, default=None, help="prices.json for the cost")
    run.add_argument(
        "--transcripts", action="store_true", help="keep the transcripts, for a replay"
    )
    run.add_argument("--work", type=Path, default=None, help="scratch folder of the work trees")
    run.add_argument("--keep-work", action="store_true", help="keep the scratch work trees")
    run.add_argument(
        "--lessons",
        type=Path,
        default=None,
        help="a lessons.json whose approved lessons the runs' prompts get (spec 70)",
    )

    report = subs.add_parser("report", help="Markdown report of a batch; no model call")
    report.add_argument("batch", type=Path)
    report.add_argument("--against", type=Path, default=None, help="an earlier batch")
    report.add_argument("--thresholds", type=Path, default=THRESHOLDS)
    report.add_argument("--out", type=Path, default=None, help="write the report here")

    replay = subs.add_parser("replay", help="replay a run recorded with --transcripts")
    replay.add_argument("recording", type=Path)
    replay.add_argument("--cases", type=Path, default=CASES)
    replay.add_argument("--work", type=Path, default=None)


def _emit(data: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False) + "\n")


def _prices(path: Path | None) -> PriceTable | None:
    if path is None:
        return None
    return PriceTable.from_json(json.loads(path.read_text(encoding="utf-8")))


def _run(args: argparse.Namespace, llm_factory: Callable[[str], LLM]) -> int:
    if args.all and args.case:
        raise BenchError("give --case or --all, not both")
    cases = list_cases(args.cases) if args.all else [find_case(args.cases, c) for c in args.case]
    records = run_batch(
        cases,
        llm_factory,
        Models(args.model, args.qa_model, args.test_model),
        args.out,
        repeat=args.repeat,
        prices=_prices(args.prices),
        transcripts=args.transcripts,
        work=args.work,
        keep_work=args.keep_work,
        lessons=args.lessons,
        log=_emit,
    )
    done = sum(1 for r in records if r.done)
    _emit({"batch": str(args.out), "runs": len(records), "done": done})
    return 0


def _report(args: argparse.Namespace) -> int:
    batch = load_batch(args.batch)
    thresholds = Thresholds.read(args.thresholds)
    text = to_markdown(batch, thresholds)
    if args.against is not None:
        text += "\n" + compare_markdown(batch, load_batch(args.against), thresholds)
    if args.out is None:
        sys.stdout.write(text)
    else:
        args.out.write_text(text, encoding="utf-8")
        _emit({"report": str(args.out)})
    return 0


def _replay(args: argparse.Namespace) -> int:
    result = replay_recording(
        args.recording, args.cases, work=args.work, report=args.recording / REPORT
    )
    _emit(result.as_dict())
    return 0 if result.ok else 1


def dispatch_bench(args: argparse.Namespace, llm_factory: Callable[[str], LLM]) -> int:
    if args.bench_command == "run":
        return _run(args, llm_factory)
    if args.bench_command == "report":
        return _report(args)
    return _replay(args)


__all__ = ["BENCH_ERRORS", "add_bench_parsers", "dispatch_bench"]
