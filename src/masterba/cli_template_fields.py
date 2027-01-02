"""`masterba template fields ...` and `masterba template fill` (spec 59 section 6)."""

import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from masterba.library import fields as set_fields
from masterba.llm import DEFAULT_MODEL, LLM
from masterba.models import TemplateField
from masterba.models.enums import DocType
from masterba.template_values import fill_document, missing_values
from masterba.template_values.check import unknown_keys
from masterba.template_values.filler import set_fields as project_fields
from masterba.trace_store import get_document, open_project

VALUE_TYPES = ("text", "choice", "date", "number")


def _emit(data: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def add_fields_parsers(subs: Any, project_id: Callable[[str], str]) -> None:
    fields = subs.add_parser("fields", help="the template fields of a set (spec 59)")
    actions = fields.add_subparsers(dest="fields_command", required=True)

    def target(parser: argparse.ArgumentParser, with_type: bool = True) -> None:
        parser.add_argument("--company", required=True)
        if with_type:
            parser.add_argument(
                "--type", dest="doc_type", type=DocType, choices=list(DocType), required=True
            )

    target(actions.add_parser("list", help="the fields a project of the set renders with"))
    add = actions.add_parser("add", help="add one field")
    target(add)
    add.add_argument("--key", required=True)
    add.add_argument("--label", required=True)
    add.add_argument("--value-type", choices=VALUE_TYPES, default="text")
    add.add_argument("--choices", default="", help="comma-separated, for --value-type choice")
    add.add_argument("--optional", action="store_true")
    add.add_argument("--hint", default="")
    adopt = actions.add_parser("adopt", help="add the new-content fields of a placeholder report")
    target(adopt, with_type=False)
    adopt.add_argument("report", type=Path)
    adopt.add_argument("--keys", default=None, help="comma-separated; default: all")
    remove = actions.add_parser("remove", help="remove a field no template prints")
    target(remove)
    remove.add_argument("--key", required=True)
    bind = actions.add_parser("bind", help="print a field in a column of an item table")
    target(bind)
    bind.add_argument("--sheet", required=True)
    bind.add_argument("--col", required=True)
    bind.add_argument("--key", required=True)

    fill = subs.add_parser("fill", help="fill a document's template fields (spec 59)")
    fill.add_argument("--project", type=project_id, required=True)
    fill.add_argument("--doc", required=True)
    fill.add_argument("--model", default=None)
    fill.add_argument(
        "--check", action="store_true", help="only list the required values missing; no model"
    )


def _field_list(fields: list[TemplateField]) -> list[dict[str, object]]:
    return [f.model_dump(mode="json") for f in fields]


def dispatch_fields(args: argparse.Namespace, root: Path) -> int:
    command: str = args.fields_command
    company: str = args.company
    if command == "list":
        listed = set_fields.list_fields(root, company, args.doc_type)
        _emit({"company": company, "doc_type": args.doc_type.value, "fields": _field_list(listed)})
        return 0
    if command == "adopt":
        keys = [k.strip() for k in args.keys.split(",") if k.strip()] if args.keys else None
        path, added = set_fields.adopt_report(root, company, args.report, keys)
        _emit({"company": company, "path": str(path), "added": _field_list(added)})
        return 0
    doc_type: DocType = args.doc_type
    if command == "add":
        choices = [c.strip() for c in args.choices.split(",") if c.strip()]
        field = TemplateField(
            key=args.key,
            label=args.label,
            value_type=args.value_type,
            choices=choices,
            required=not args.optional,
            hint=args.hint,
        )
        path = set_fields.add_field(root, company, doc_type, field)
    elif command == "remove":
        path = set_fields.remove_field(root, company, doc_type, args.key)
    else:
        path = set_fields.bind_field(root, company, doc_type, args.sheet, args.col, args.key)
    _emit({"company": company, "doc_type": doc_type.value, "path": str(path), "action": command})
    return 0


def _gaps(gaps: list[Any]) -> list[dict[str, str]]:
    return [{"item": g.item, "key": g.key} for g in gaps]


def dispatch_fill(args: argparse.Namespace, root: Path, llm_factory: Callable[[str], LLM]) -> int:
    store = open_project(root / "projects", args.project)
    templates = root / "templates"
    if args.check:
        doc, content = get_document(store, args.doc)
        fields = project_fields(templates, store, doc.type)
        _emit(
            {
                "document": doc.id,
                "version": doc.version,
                "fields": [f.key for f in fields],
                "missing": _gaps(missing_values(content, fields)),
                "unknown": _gaps(unknown_keys(content, fields)),
            }
        )
        return 0
    model = args.model or os.environ.get("MASTERBA_MODEL") or DEFAULT_MODEL
    result = fill_document(store, templates, args.doc, llm_factory(model))
    _emit(
        {
            "document": result.document,
            "version": result.version,
            "written": result.written,
            "run_id": result.run_id,
            "filled": result.filled,
            "questions": list(result.questions),
            "missing": _gaps(list(result.missing)),
            "message": result.message,
            "notes": list(result.notes),
        }
    )
    return 0 if result.message is None else 3
