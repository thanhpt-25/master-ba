"""`masterba template analyze`: the placeholder report of a template (spec 58 section 7)."""

import argparse
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from masterba.calibration import CalibrationError
from masterba.calibration.placeholders import analyze_template, write_report
from masterba.llm import LLM
from masterba.models.enums import DocType

GUARDED_FOLDERS = ("templates", "projects")


def add_analyze_parser(subs: Any) -> None:
    analyze = subs.add_parser(
        "analyze", help="report the placeholders an .xlsx or .docx template asks for"
    )
    analyze.add_argument("file", type=Path)
    analyze.add_argument(
        "--type", dest="doc_type", type=DocType, choices=list(DocType), required=True
    )
    analyze.add_argument("--model", default=None, help="let a model classify the candidates")
    analyze.add_argument(
        "--accept-injection",
        action="store_true",
        help="ask the model although the template reads like instructions to it (spec 65)",
    )
    analyze.add_argument(
        "--out", type=Path, default=None, help="folder for the report (default: current folder)"
    )


def check_out(out: Path, root: Path) -> None:
    """Refuse a report folder inside the work tree's templates or projects (spec 58 section 7)."""
    target = out.resolve()
    for name in GUARDED_FOLDERS:
        guarded = (root / name).resolve()
        if target == guarded or guarded in target.parents:
            raise CalibrationError(f"the report may not be written inside {name}/ of the work tree")


def dispatch_analyze(
    args: argparse.Namespace, root: Path, llm_factory: Callable[[str], LLM]
) -> int:
    out: Path = args.out or Path.cwd()
    check_out(out, root)
    model: str | None = args.model
    report = analyze_template(
        args.file,
        args.doc_type,
        llm=llm_factory(model) if model else None,
        model=model,
        accept_injection=args.accept_injection,
    )
    json_path, md_path = write_report(report, out)
    summary = {
        "json": str(json_path),
        "markdown": str(md_path),
        "candidates": len(report.candidates),
        "counts": {k.value: n for k, n in report.counts.items()},
        "new_content": report.new_content,
        "classified_by": report.classified_by,
        "message": report.message,
        "injections": len(report.injections),
    }
    sys.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return 0
