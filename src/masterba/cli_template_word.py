"""`masterba template word ...`: a set's Word template (spec 60 section 6)."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from masterba.calibration import CalibrationError
from masterba.calibration.placeholders.models import PlaceholderKind, PlaceholderReport
from masterba.calibration.preview import demo_document
from masterba.library.word import (
    check_tagged,
    marker_left,
    remove_word_template,
    set_word_template,
    tag_from_report,
)
from masterba.models.enums import DocType
from masterba.rendering.context import RenderContext
from masterba.rendering.docx_template import docx_document, resolve_docx
from masterba.rendering.errors import TemplateNotFoundError
from masterba.rendering.template import template_fields_of

GUARDED_FOLDERS = ("templates", "projects")


def _emit(data: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def add_word_parser(subs: Any) -> None:
    word = subs.add_parser("word", help="a set's Word template (spec 60)")
    actions = word.add_subparsers(dest="word_command", required=True)

    def target(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        parser.add_argument("--company", required=True)
        parser.add_argument(
            "--type", dest="doc_type", type=DocType, choices=list(DocType), required=True
        )
        return parser

    target(actions.add_parser("set", help="check and commit a tagged .docx")).add_argument(
        "--file", type=Path, required=True
    )
    target(actions.add_parser("show", help="what the set's Word template prints"))
    target(actions.add_parser("remove"))
    preview = target(actions.add_parser("preview", help="fill the template with a demo document"))
    preview.add_argument("--out", type=Path, required=True)
    tag = actions.add_parser("tag", help="write the tags of a placeholder report into a .docx")
    tag.add_argument("file", type=Path)
    tag.add_argument("report", type=Path)
    tag.add_argument("--out", type=Path, required=True, help="the tagged copy (.docx)")


def _outside(out: Path, root: Path) -> None:
    target = out.resolve()
    for name in GUARDED_FOLDERS:
        guarded = (root / name).resolve()
        if target == guarded or guarded in target.parents:
            raise CalibrationError(f"the file may not be written inside {name}/ of the work tree")


def dispatch_word(args: argparse.Namespace, root: Path) -> int:
    command: str = args.word_command
    if command == "tag":
        _outside(args.out, root)
        try:
            report = PlaceholderReport.model_validate_json(args.report.read_text("utf-8"))
        except (OSError, ValueError) as exc:
            raise CalibrationError(f"{args.report.name} is not a placeholder report") from exc
        tagged = tag_from_report(args.file, report)
        args.out.write_bytes(tagged.data)
        keys = [
            c.proposed_key
            for c in report.classes
            if c.kind is PlaceholderKind.NEW_CONTENT and c.proposed_key
        ]
        _emit(
            {
                "path": str(args.out),
                "tagged": tagged.tagged,
                "skipped": tagged.skipped,
                "problems": check_tagged(tagged.data, report.doc_type, keys),
                "markers_left": marker_left(tagged.data),
            }
        )
        return 0
    company: str = args.company
    doc_type: DocType = args.doc_type
    templates = root / "templates"
    if command == "set":
        uploaded = set_word_template(root, company, doc_type, args.file.read_bytes())
        _emit({"company": company, "doc_type": doc_type.value, "prints": list(uploaded.kinds)})
        return 0
    if command == "remove":
        removed = remove_word_template(root, company, doc_type)
        _emit({"company": company, "doc_type": doc_type.value, "removed": removed})
        return 0
    template = resolve_docx(templates, company, doc_type)
    if template is None:
        raise TemplateNotFoundError(f"the set {company} has no Word template of {doc_type.value}")
    if command == "show":
        _emit({"company": company, "doc_type": doc_type.value, "prints": list(template.kinds)})
        return 0
    _outside(args.out, root)
    doc, content = demo_document(doc_type)
    keys = [f.key for f in template_fields_of(templates, company, doc_type)]
    items = [
        i.model_copy(update={"template_fields": {k: f"({k})" for k in keys}}) for i in content.items
    ]
    filled = content.model_copy(update={"items": items})
    args.out.write_bytes(docx_document(doc, filled, RenderContext(company=company), template))
    _emit({"company": company, "doc_type": doc_type.value, "path": str(args.out)})
    return 0
