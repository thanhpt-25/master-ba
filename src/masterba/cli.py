"""Command line: ``masterba init-project`` and ``masterba run brd`` (spec 03 section 6)."""

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from masterba import calibration, library
from masterba.agents import QaOutputInvalidError
from masterba.api import create_app, settings_from_env
from masterba.api.auth import AuthError
from masterba.calibration import CalibrationError
from masterba.calibration.markdown_sample import calibrate_markdown
from masterba.change import (
    LifecycleError,
    PropagationResult,
    approve_dr,
    approved_dr_ids,
    auto_propagates,
    close_dr,
    dr_diff,
    dr_from_run,
    new_dr,
    order_problem,
    propagate_dr,
    propagate_many,
    reject_dr,
    rows,
)
from masterba.cli_accounts import (
    add_account_parsers,
    dispatch_access,
    dispatch_audit,
    dispatch_user,
)
from masterba.cli_bench import BENCH_ERRORS, add_bench_parsers, dispatch_bench
from masterba.cli_guard import add_guard_parsers, dispatch_guard
from masterba.cli_kb import KB_ERRORS, add_kb_parsers, dispatch_kb
from masterba.cli_lessons import LESSON_ERRORS, add_lessons_parsers, dispatch_lessons
from masterba.cli_library import (
    LIBRARY_ERRORS,
    add_project_parsers,
    add_set_parsers,
    dispatch_project,
    dispatch_sets,
)
from masterba.cli_review import REVIEW_ERRORS, add_review_parsers, dispatch_review
from masterba.cli_sandbox import (
    add_impl_check_parser,
    add_impl_estimate_parser,
    add_impl_parser,
    add_sandbox_parsers,
    add_stop_parser,
    dispatch_sandbox,
    impl_check_cli,
    impl_estimate_cli,
    run_impl_cli,
    stop_cli,
)
from masterba.cli_template_analyze import add_analyze_parser, check_out, dispatch_analyze
from masterba.cli_template_fields import add_fields_parsers, dispatch_fields, dispatch_fill
from masterba.cli_template_word import add_word_parser, dispatch_word
from masterba.cli_trace import add_trace_parser, trace_cli
from masterba.doctor import init_root, run_checks
from masterba.llm import DEFAULT_MODEL, LLM, LLMError, make_llm
from masterba.models import ProjectConfig
from masterba.models.enums import (
    DocLanguage,
    DocType,
    DrTrigger,
    PropagationMode,
    QuestionStatus,
    TeamRunStatus,
)
from masterba.models.ids import PROJECT_ID_PATTERN
from masterba.pipeline import (
    Resume,
    run_basic_design,
    run_brd,
    run_detail_design,
    run_srs,
    stage_summary,
)
from masterba.quality.report import project_quality, to_markdown
from masterba.questions.answer import answer_question, withdraw_question
from masterba.questions.merge import to_propagate
from masterba.reference import create_reference_project
from masterba.rendering import RenderError, markdown_filename, render_bytes, render_markdown
from masterba.rendering.code_report import code_report_bytes, code_report_filename
from masterba.rendering.project import docx_bytes
from masterba.rendering.registers import register_bytes, register_filename
from masterba.rendering.template import template_fields_of
from masterba.team import ResumeError
from masterba.trace_store import (
    ProjectStore,
    TraceStoreError,
    create_project,
    get_decision_record,
    get_document,
    get_dr_extra,
    get_question,
    list_decision_records,
    list_questions,
    open_project,
)
from masterba.trace_store.git import ensure_ready

LLMFactory = Callable[[str], LLM]


def _project_id(value: str) -> str:
    if not re.match(PROJECT_ID_PATTERN, value):
        raise argparse.ArgumentTypeError(f"{value!r} is not a project id like PRJ-001")
    return value


_STAGE_ALIASES = {"basic": DocType.BASIC_DESIGN, "detail": DocType.DETAIL_DESIGN}


def _stage_rounds(value: str) -> tuple[DocType, int]:
    """Parse ``STAGE=N`` for ``init-project --rounds`` (spec 11 section 2.1)."""
    name, sep, count = value.partition("=")
    stage = _STAGE_ALIASES.get(name.lower()) or next(
        (t for t in DocType if t.value == name.upper()), None
    )
    if not sep or stage is None or not count.isdigit() or int(count) < 1:
        raise argparse.ArgumentTypeError(f"{value!r} is not STAGE=N, for example basic=5")
    return stage, int(count)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="masterba", description="Generate V-model deliverables from customer requirements"
    )
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="git work tree to use")
    commands = parser.add_subparsers(dest="command", required=True)

    reference = commands.add_parser(
        "reference-project",
        help="create the small reference project with finished documents; no model is called",
    )
    reference.add_argument("--project", type=_project_id, required=True)

    init = commands.add_parser("init-project", help="create an empty project")
    init.add_argument("--project", type=_project_id, required=True)
    init.add_argument("--company", default="default")
    init.add_argument(
        "--language", type=DocLanguage, choices=list(DocLanguage), default=DocLanguage.JA
    )
    init.add_argument("--team-max-rounds", type=int, default=3)
    init.add_argument(
        "--rounds",
        type=_stage_rounds,
        action="append",
        default=[],
        metavar="STAGE=N",
        help="round limit of one stage (brd, srs, basic, detail); repeatable",
    )
    init.add_argument("--team-token-budget", type=int, default=100_000)
    init.add_argument(
        "--unlimited-token-budget", action="store_true", help="disable the default token cap"
    )
    init.add_argument(
        "--no-review-gates",
        action="store_true",
        help="run stages back to back without a review between them (spec 15)",
    )
    init.add_argument(
        "--propagation-mode",
        type=PropagationMode,
        choices=[PropagationMode.MANUAL_GATE, PropagationMode.AUTO],
        default=PropagationMode.MANUAL_GATE,
        help="auto revises the affected documents as soon as a DR is approved (spec 07 5.1)",
    )

    run = commands.add_parser("run", help="run one stage")
    stages = run.add_subparsers(dest="stage", required=True)
    brd = stages.add_parser("brd", help="intake text -> BRD json + xlsx")
    brd.add_argument("--project", type=_project_id, required=True)
    brd.add_argument(
        "--input",
        type=Path,
        required=True,
        help="intake file: .txt, .md, .docx, .pdf or .xlsx (converted to Markdown)",
    )
    brd.add_argument("--model", default=None)
    brd.add_argument(
        "--qa-model", default=None, help="model for the QA reviewer (default: --model)"
    )
    brd.add_argument("--reuse-intake", action="store_true")
    brd.add_argument(
        "--accept-injection",
        action="store_true",
        help="go on although the intake holds text that reads like instructions to a model "
        "(spec 65); read what the first run reported before using it",
    )
    srs = stages.add_parser("srs", help="stored BRD -> SRS json + xlsx")
    srs.add_argument("--project", type=_project_id, required=True)
    srs.add_argument("--model", default=None)
    srs.add_argument(
        "--qa-model", default=None, help="model for the QA reviewer (default: --model)"
    )
    basic = stages.add_parser("basic", help="stored SRS -> Basic Design + IT/ST tests")
    basic.add_argument("--project", type=_project_id, required=True)
    basic.add_argument("--model", default=None, help="model for the designer")
    basic.add_argument("--test-model", default=None, help="model for the tester (default: --model)")
    basic.add_argument(
        "--qa-model", default=None, help="model for the QA reviewer (default: --model)"
    )
    detail = stages.add_parser("detail", help="stored Basic Design -> Detail Design + UT tests")
    detail.add_argument("--project", type=_project_id, required=True)
    detail.add_argument("--model", default=None, help="model for the designer")
    detail.add_argument(
        "--test-model", default=None, help="model for the tester (default: --model)"
    )
    detail.add_argument(
        "--qa-model", default=None, help="model for the QA reviewer (default: --model)"
    )
    for stage_parser in (brd, srs, basic, detail):
        stage_parser.add_argument(
            "--resume", default=None, metavar="RUN-####", help="continue an escalated run"
        )
        stage_parser.add_argument(
            "--rounds", type=int, default=None, help="with --resume: rounds to add"
        )
    add_impl_parser(stages, _project_id)
    add_stop_parser(stages, _project_id)
    add_trace_parser(stages, _project_id)
    _add_dr_parsers(commands)
    _add_question_parsers(commands)
    add_bench_parsers(commands)
    add_lessons_parsers(commands)
    quality = commands.add_parser("quality", help="quality report of the latest documents")
    quality.add_argument("--project", type=_project_id, required=True)
    quality.add_argument("--out", type=Path, default=None, help="write Markdown here")
    export = commands.add_parser(
        "export",
        help="write the change register (変更管理台帳), the Q&A register (QA管理表), "
        "the implementation report (製造・単体テスト結果報告書) "
        "or one document as Excel or Markdown",
    )
    export.add_argument("register", choices=["changes", "questions", "document", "code-report"])
    export.add_argument("--run", default=None, help="with code-report: default the latest run")
    export.add_argument("--project", type=_project_id, required=True)
    export.add_argument("--doc", default=None, help="with document: the document id")
    export.add_argument("--version", type=int, default=None, help="with document: default latest")
    export.add_argument(
        "--format",
        choices=["xlsx", "md", "docx"],
        default="xlsx",
        help="with document: default xlsx; docx needs a Word template in the set (spec 60)",
    )
    export.add_argument(
        "--out", type=Path, default=None, help="default: <project>_<name>.xlsx or <DOC>.v<n>.<ext>"
    )
    _add_template_parsers(commands)
    add_project_parsers(commands)
    add_kb_parsers(commands, _project_id)
    add_review_parsers(commands, _project_id)
    add_guard_parsers(commands, _project_id)
    add_sandbox_parsers(commands)
    add_impl_check_parser(commands, _project_id)
    add_impl_estimate_parser(commands, _project_id)
    doctor = commands.add_parser("doctor", help="check this root and print what to fix")
    doctor.add_argument("--init", action="store_true", help="prepare an empty folder first")
    serve = commands.add_parser("serve", help="run the dashboard (API and web app)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    add_account_parsers(commands)
    return parser


def _add_template_parsers(commands: Any) -> None:
    template = commands.add_parser("template", help="company templates from Excel samples")
    subs = template.add_subparsers(dest="template_command", required=True)

    def with_target(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        parser.add_argument("--company", required=True)
        parser.add_argument(
            "--type", dest="doc_type", type=DocType, choices=list(DocType), required=True
        )
        return parser

    calibrate = with_target(subs.add_parser("calibrate", help="read a sample, write a draft"))
    calibrate.add_argument("sample", type=Path)
    calibrate.add_argument("--replace", action="store_true")
    calibrate.add_argument("--model", default=None, help="let a model refine the mapping")
    for name in ("show", "check", "unconfirm"):
        with_target(subs.add_parser(name))
    preview = with_target(subs.add_parser("preview", help="render the draft and compare"))
    preview.add_argument("--project", type=_project_id, default=None)
    confirm = with_target(subs.add_parser("confirm"))
    confirm.add_argument("--by", required=True)
    setter = with_target(subs.add_parser("set", help="assign a field to a column"))
    setter.add_argument("--sheet", required=True)
    setter.add_argument("--col", required=True)
    setter.add_argument("--field", default=None, help="omit to leave the column unmapped")
    subs.add_parser("list").add_argument("--company", default=None)
    markdown = with_target(
        subs.add_parser("markdown", help="show, set or remove a set's Markdown template")
    )
    markdown.add_argument("action", choices=["show", "set", "remove", "calibrate"])
    markdown.add_argument(
        "--file", type=Path, default=None, help="with set: the .md template; calibrate: a sample"
    )
    markdown.add_argument("--out", type=Path, default=None, help="with calibrate: the draft")
    markdown.add_argument("--model", default=None, help="with calibrate: let a model improve it")
    markdown.add_argument(
        "--accept-injection",
        action="store_true",
        help="with calibrate: ask the model although the sample reads like instructions",
    )
    add_set_parsers(subs)
    add_analyze_parser(subs)
    add_fields_parsers(subs, _project_id)
    add_word_parser(subs)


def _calibrate_markdown(args: argparse.Namespace, root: Path, llm_factory: LLMFactory) -> int:
    """`template markdown calibrate` (spec 62): a draft from a sample, written outside."""
    if args.file is None or args.out is None:
        raise ValueError("template markdown calibrate needs --file and --out")
    check_out(args.out, root)
    try:
        text = args.file.read_text("utf-8")
    except UnicodeDecodeError as exc:
        raise CalibrationError("the sample is not UTF-8 text") from exc
    fields = template_fields_of(root / "templates", args.company, args.doc_type)
    model: str | None = args.model
    result = calibrate_markdown(
        text,
        args.doc_type,
        template_fields=fields,
        llm=llm_factory(model) if model else None,
        accept_injection=args.accept_injection,
    )
    args.out.write_text(result.template, encoding="utf-8", newline="\n")
    _emit(
        {
            "path": str(args.out),
            "by": result.by,
            "prints": list(result.kinds),
            "tables": list(result.tables),
            "dropped": result.dropped,
            "message": result.message,
            "notes": list(result.notes),
            "injections": list(result.injections),
            "tokens": result.tokens.model_dump(),
        }
    )
    return 0


def _template_markdown(args: argparse.Namespace, root: Path, llm_factory: LLMFactory) -> int:
    """`template markdown show|set|remove` (spec 32 section 5)."""
    company, doc_type = args.company, args.doc_type
    if args.action == "calibrate":
        return _calibrate_markdown(args, root, llm_factory)
    if args.action == "set":
        if args.file is None:
            raise ValueError("template markdown set needs --file")
        path = library.set_markdown_template(root, company, doc_type, args.file.read_bytes())
        _emit({"company": company, "doc_type": doc_type.value, "path": str(path)})
        return 0
    if args.action == "remove":
        removed = library.remove_markdown_template(root, company, doc_type)
        _emit({"company": company, "doc_type": doc_type.value, "removed": removed})
        return 0
    text, source = library.markdown_template_text(root, company, doc_type)
    sys.stdout.write(f"<!-- {company} {doc_type.value}: {source} -->\n{text}")
    return 0


def _dispatch_template(args: argparse.Namespace, root: Path, llm_factory: LLMFactory) -> int:
    command: str = args.template_command
    if command == "list":
        _emit({"templates": calibration.list_templates(root, args.company)})
        return 0
    if command in {"sets", "share", "clone"}:
        return dispatch_sets(args, root)
    if command == "analyze":
        return dispatch_analyze(args, root, llm_factory)
    if command == "fields":
        return dispatch_fields(args, root)
    if command == "fill":
        return dispatch_fill(args, root, llm_factory)
    if command == "word":
        return dispatch_word(args, root)
    company, doc_type = args.company, args.doc_type
    if command == "markdown":
        return _template_markdown(args, root, llm_factory)
    if command == "calibrate":
        model = args.model
        outcome = calibration.calibrate(
            root,
            company,
            doc_type,
            args.sample,
            llm=llm_factory(model) if model else None,
            replace=args.replace,
        )
        _emit(
            {
                "state": "draft",
                "warnings": outcome.draft.warnings,
                "unmapped": outcome.draft.unmapped,
                "messages": list(outcome.messages),
            }
        )
    elif command == "show":
        _emit(
            {
                "state": calibration.state_of(root, company, doc_type),
                "mapping": calibration.load_draft(root, company, doc_type).model_dump(mode="json"),
            }
        )
    elif command == "check":
        problems = calibration.check(root, company, doc_type)
        _emit({"ok": not problems, "problems": problems})
        return 1 if problems else 0
    elif command == "preview":
        project = open_project(root / "projects", args.project) if args.project else None
        shown = calibration.preview(root, company, doc_type, project)
        _emit({"path": str(shown.path), "differences": list(shown.differences)})
    elif command == "confirm":
        _emit(dict(calibration.confirm(root, company, doc_type, args.by)))
    elif command == "unconfirm":
        calibration.unconfirm(root, company, doc_type)
        _emit({"state": "draft"})
    else:
        changed = calibration.set_column(root, company, doc_type, args.sheet, args.col, args.field)
        _emit({"state": "draft", "warnings": changed.warnings})
    return 0


def _add_question_parsers(commands: Any) -> None:
    question = commands.add_parser("question", help="customer questions and their answers")
    subs = question.add_subparsers(dest="question_command", required=True)

    def with_project(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        parser.add_argument("--project", type=_project_id, required=True)
        return parser

    listing = with_project(subs.add_parser("list", help="the ledger, optionally by status"))
    listing.add_argument("--status", type=QuestionStatus, choices=list(QuestionStatus))
    with_project(subs.add_parser("show")).add_argument("question_id")
    answer = with_project(subs.add_parser("answer", help="record an answer as a Decision Record"))
    answer.add_argument("question_id")
    answer.add_argument("--by", required=True, help="who records the answer")
    answer.add_argument("--text", required=True, help="the answer")
    answer.add_argument("--source", default=None, help="who gave it and where, outside the system")
    answer.add_argument(
        "--waive",
        action="store_true",
        help="accept the draft: QA may not block on this objection again (QA blockers only)",
    )
    answer.add_argument(
        "--accept-injection",
        action="store_true",
        help="record it although it reads like instructions to a model (spec 65)",
    )
    answer.add_argument("--model", default=None, help="reviser model when the project is auto")
    answer.add_argument("--qa-model", default=None)
    with_project(subs.add_parser("withdraw")).add_argument("question_id")


def _auto_propagate(
    args: argparse.Namespace,
    store: ProjectStore,
    root: Path,
    llm_factory: LLMFactory,
    dr_id: str,
) -> dict[str, Any] | None:
    """Propagate an approved DR now when the project is `auto` (spec 07 section 5.1)."""
    dr = get_decision_record(store, dr_id)
    if not auto_propagates(store, dr):
        return None
    target, held = to_propagate(store, dr_id)  # spec 63: answers go in together
    if target is None:
        return {"propagation_note": held}
    waiting = order_problem(store, get_decision_record(store, target))
    if waiting is not None:
        return {"propagation_note": waiting}
    result = _propagate(args, store, root, llm_factory, target)
    return result.to_json()


def _propagate(
    args: argparse.Namespace,
    store: ProjectStore,
    root: Path,
    llm_factory: LLMFactory,
    dr_id: str,
) -> PropagationResult:
    model = args.model or os.environ.get("MASTERBA_MODEL") or DEFAULT_MODEL
    reviewer = llm_factory(args.qa_model) if args.qa_model else None
    return propagate_dr(store, root / "templates", dr_id, llm_factory(model), qa_llm=reviewer)


def _attach(data: dict[str, object], propagation: dict[str, Any] | None) -> None:
    """Add the automatic propagation, or the note saying why none ran (spec 07 5.1, 5.3)."""
    if propagation is None:
        return
    if "propagation_note" in propagation:
        data["propagation_note"] = propagation["propagation_note"]
    else:
        data["propagation"] = propagation


def _escalated(propagation: dict[str, Any] | None) -> bool:
    return propagation is not None and any(
        d["outcome"] in ("escalated", "waiting_for_input") for d in propagation.get("documents", [])
    )


def _dispatch_question(
    args: argparse.Namespace, store: ProjectStore, root: Path, llm_factory: LLMFactory
) -> int:
    command: str = args.question_command
    if command == "list":
        found = [q for q in list_questions(store) if args.status in (None, q.status)]
        _emit({"questions": [q.model_dump(mode="json") for q in found]})
        return 0
    if command == "show":
        question = get_question(store, args.question_id)
    elif command == "answer":
        question = answer_question(
            store,
            args.question_id,
            args.text,
            args.by,
            source=args.source,
            waive=args.waive,
            accept_injection=args.accept_injection,
        )
    else:
        question = withdraw_question(store, args.question_id)
    data: dict[str, object] = {"question": question.model_dump(mode="json")}
    if question.dr_id:
        data["dr"] = get_decision_record(store, question.dr_id).model_dump(mode="json")
    propagation = (
        _auto_propagate(args, store, root, llm_factory, question.dr_id)
        if command == "answer" and question.dr_id
        else None
    )
    _attach(data, propagation)
    _emit(data)
    return 3 if _escalated(propagation) else 0


def _add_dr_parsers(commands: Any) -> None:
    dr = commands.add_parser("dr", help="Decision Records: change management")
    drs = dr.add_subparsers(dest="dr_command", required=True)

    def with_project(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
        parser.add_argument("--project", type=_project_id, required=True)
        return parser

    new = with_project(drs.add_parser("new", help="propose a change"))
    new.add_argument("--trigger", type=DrTrigger, choices=list(DrTrigger), required=True)
    new.add_argument("--description", required=True)
    new.add_argument("--item", action="append", default=[], help="REQ-#### or item ref")
    from_run = with_project(drs.add_parser("from-run", help="DR from an escalated run"))
    from_run.add_argument("--run", required=True)
    for name in ("approve", "reject"):
        signed = with_project(drs.add_parser(name))
        signed.add_argument("dr_id")
        signed.add_argument("--approver", required=True)
        signed.add_argument("--decision", required=True)
        signed.add_argument("--rationale", default=None)
        if name == "approve":
            signed.add_argument("--model", default=None, help="reviser model when auto")
            signed.add_argument("--qa-model", default=None)
    propagate = with_project(drs.add_parser("propagate", help="revise the affected documents"))
    propagate.add_argument("dr_ids", nargs="*", metavar="dr_id", help="one or more DR-####")
    propagate.add_argument(
        "--all-approved", action="store_true", help="every approved DR, oldest first"
    )
    propagate.add_argument("--model", default=None)
    propagate.add_argument("--qa-model", default=None)
    with_project(drs.add_parser("close")).add_argument("dr_id")
    with_project(drs.add_parser("list"))
    with_project(drs.add_parser("show")).add_argument("dr_id")
    diff = with_project(drs.add_parser("diff"))
    diff.add_argument("dr_id")
    diff.add_argument("--structural-only", action="store_true")


def _dispatch_dr(
    args: argparse.Namespace, store: ProjectStore, root: Path, llm_factory: LLMFactory
) -> int:
    command: str = args.dr_command
    if command == "new":
        _emit(new_dr(store, args.trigger, args.description, args.item).model_dump(mode="json"))
    elif command == "from-run":
        _emit(dr_from_run(store, args.run).model_dump(mode="json"))
    elif command == "approve":
        dr, impact = approve_dr(store, args.dr_id, args.approver, args.decision, args.rationale)
        data: dict[str, Any] = {"dr": dr.model_dump(mode="json"), "impact": impact.to_json()}
        propagation = _auto_propagate(args, store, root, llm_factory, dr.id)
        _attach(data, propagation)
        _emit(data)
        if _escalated(propagation):
            return 3
    elif command == "reject":
        dr = reject_dr(store, args.dr_id, args.approver, args.decision, args.rationale)
        _emit(dr.model_dump(mode="json"))
    elif command == "close":
        _emit(close_dr(store, args.dr_id).model_dump(mode="json"))
    elif command == "list":
        _emit(
            {"decision_records": [r.model_dump(mode="json") for r in list_decision_records(store)]}
        )
    elif command == "show":
        dr = get_decision_record(store, args.dr_id)
        _emit(
            {
                "dr": dr.model_dump(mode="json"),
                "impact": get_dr_extra(store, dr.id, "impact"),
                "propagation": get_dr_extra(store, dr.id, "propagation"),
            }
        )
    elif command == "diff":
        diffs = dr_diff(store, args.dr_id, args.structural_only)
        _emit(
            {
                "documents": [
                    {
                        "doc_id": d.doc_id,
                        "old_version": d.old_version,
                        "new_version": d.new_version,
                        "rows": rows(d),
                    }
                    for d in diffs
                ]
            }
        )
    else:
        return _propagate_command(args, store, root, llm_factory)
    return 0


def _propagate_command(
    args: argparse.Namespace, store: ProjectStore, root: Path, llm_factory: LLMFactory
) -> int:
    """`dr propagate` with one id (spec 07 section 5) or several (section 5.2)."""
    ids: list[str] = list(args.dr_ids)
    if args.all_approved:
        ids = sorted({*ids, *approved_dr_ids(store)})
    if not ids:
        raise LifecycleError(
            "no approved DR to propagate"
            if args.all_approved
            else "name a DR to propagate, or pass --all-approved"
        )
    if len(ids) == 1 and not args.all_approved:
        result = _propagate(args, store, root, llm_factory, ids[0])
        _emit(result.to_json())
        return 3 if result.stopped else 0
    model = args.model or os.environ.get("MASTERBA_MODEL") or DEFAULT_MODEL
    reviewer = llm_factory(args.qa_model) if args.qa_model else None
    batch = propagate_many(store, root / "templates", ids, llm_factory(model), qa_llm=reviewer)
    _emit(batch.to_json())
    return 3 if batch.stopped else 0


def _default_llm(model: str) -> LLM:
    return make_llm(model)


def _emit(data: dict[str, object]) -> None:
    sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _doctor(args: argparse.Namespace, root: Path) -> int:
    if args.init:
        init_root(root)
    checks = run_checks(root)
    sys.stdout.write("".join(f"{c.line()}\n" for c in checks))
    return 0 if all(c.ok or not c.required for c in checks) else 1


def _serve(args: argparse.Namespace, root: Path) -> int:
    import uvicorn

    uvicorn.run(create_app(settings_from_env(root)), host=args.host, port=args.port)
    return 0


def _init_project(args: argparse.Namespace, root: Path) -> int:
    store = create_project(
        root / "projects",
        ProjectConfig(
            project_id=args.project,
            company_id=args.company,
            document_language=args.language,
            team_max_rounds=args.team_max_rounds,
            team_max_rounds_by_stage=dict(args.rounds),
            team_token_budget=None if args.unlimited_token_budget else args.team_token_budget,
            review_gates=not args.no_review_gates,
            propagation_mode=args.propagation_mode,
        ),
    )
    _emit({"project_id": store.project_id, "path": str(store.path)})
    return 0


def _reference_project(args: argparse.Namespace, root: Path) -> int:
    store = create_reference_project(root, args.project)
    _emit({"project_id": store.project_id, "path": str(store.path)})
    return 0


def _export_document(args: argparse.Namespace, store: ProjectStore, root: Path) -> int:
    if not args.doc:
        raise ValueError("export document needs --doc")
    doc, _ = get_document(store, args.doc, args.version)
    if args.format == "md":
        out = args.out or Path(markdown_filename(doc))
        text = render_markdown(store, doc.id, doc.version, templates_root=root / "templates")
        out.write_text(text, encoding="utf-8")
    elif args.format == "docx":
        out = args.out or Path(f"{doc.id}.v{doc.version}.docx")
        out.write_bytes(docx_bytes(store, doc.id, root / "templates", doc.version))
    else:
        out = args.out or Path(f"{doc.id}.v{doc.version}.xlsx")
        out.write_bytes(render_bytes(store, doc.id, root / "templates", doc.version))
    _emit({"document": doc.id, "version": doc.version, "format": args.format, "path": str(out)})
    return 0


def _export(args: argparse.Namespace, store: ProjectStore, root: Path) -> int:
    if args.register == "document":
        return _export_document(args, store, root)
    if args.register == "code-report":
        out = args.out or Path(code_report_filename(store, args.run))
        out.write_bytes(code_report_bytes(store, args.run))
        _emit({"register": args.register, "path": str(out)})
        return 0
    out = args.out or Path(register_filename(store, args.register))
    out.write_bytes(register_bytes(store, args.register))
    _emit({"register": args.register, "path": str(out)})
    return 0


def _quality(args: argparse.Namespace, store: ProjectStore) -> int:
    text = to_markdown(store.project_id, project_quality(store))
    if args.out is None:
        sys.stdout.write(text)
    else:
        args.out.write_text(text, encoding="utf-8")
        _emit({"report": str(args.out)})
    return 0


def _run_stage(
    args: argparse.Namespace, store: ProjectStore, root: Path, llm_factory: LLMFactory
) -> int:
    if args.stage == "stop":
        return stop_cli(args, store)
    if args.stage == "trace":
        return trace_cli(args, store)
    if args.stage == "impl":
        return run_impl_cli(args, store, llm_factory, templates_root=root / "templates")
    model = args.model or os.environ.get("MASTERBA_MODEL") or DEFAULT_MODEL
    writer = llm_factory(model)
    reviewer = llm_factory(args.qa_model) if args.qa_model else None
    if args.rounds is not None and (args.resume is None or args.rounds < 1):
        raise ValueError("--rounds needs --resume and a positive number")
    resume = Resume(args.resume, args.rounds) if args.resume else None
    templates = root / "templates"
    if args.stage == "brd":
        result = run_brd(
            store,
            templates,
            writer,
            args.input,
            qa_llm=reviewer,
            reuse_intake=args.reuse_intake,
            resume=resume,
            accept_injection=args.accept_injection,
        )
    elif args.stage == "srs":
        result = run_srs(store, templates, writer, qa_llm=reviewer, resume=resume)
    else:
        tester = llm_factory(args.test_model) if args.test_model else None
        stage = run_basic_design if args.stage == "basic" else run_detail_design
        result = stage(store, templates, writer, tester_llm=tester, qa_llm=reviewer, resume=resume)
    _emit(stage_summary(result))
    return 3 if result.status is TeamRunStatus.ESCALATED else 0


Handler = Callable[[argparse.Namespace, Path, LLMFactory], int]
ProjectHandler = Callable[[argparse.Namespace, ProjectStore, Path, LLMFactory], int]

# Commands that work without a ready work tree (they set it up or only read accounts).
BEFORE_READY: dict[str, Handler] = {
    "user": lambda a, root, _: dispatch_user(a, root),
    "access": lambda a, root, _: dispatch_access(a, root),
    "audit": lambda a, root, _: dispatch_audit(a, root),
    "sandbox": lambda a, *_: dispatch_sandbox(a),
    "doctor": lambda a, root, _: _doctor(a, root),
    # spec 17: each run prepares its own scratch work tree
    "bench": lambda a, _, llm: dispatch_bench(a, llm),
}
# Commands on the work tree as a whole.
ON_ROOT: dict[str, Handler] = {
    "serve": lambda a, root, _: _serve(a, root),
    "template": _dispatch_template,
    "kb": lambda a, root, _: dispatch_kb(a, root),
    "lessons": lambda a, root, _: dispatch_lessons(a, root),  # spec 68
    "guard": lambda a, root, _: dispatch_guard(a, root),
    "project": lambda a, root, _: dispatch_project(a, root),
    "init-project": lambda a, root, _: _init_project(a, root),
    "reference-project": lambda a, root, _: _reference_project(a, root),
}
# Commands on one existing project; anything else is `run <stage>`.
ON_PROJECT: dict[str, ProjectHandler] = {
    "question": _dispatch_question,
    "review": lambda a, _, root, llm: dispatch_review(a, root, llm),
    "dr": _dispatch_dr,
    "export": lambda a, store, root, *_: _export(a, store, root),
    "quality": lambda a, store, *_: _quality(a, store),
    "impl-check": lambda _a, store, *_: impl_check_cli(store),
    "impl-estimate": lambda _a, store, *_: impl_estimate_cli(store),
    "run": _run_stage,
}


def _dispatch(args: argparse.Namespace, llm_factory: LLMFactory) -> int:
    root: Path = args.root.resolve()  # git runs inside it, so a relative path would not hold
    if args.command in BEFORE_READY:
        return BEFORE_READY[args.command](args, root, llm_factory)
    ensure_ready(root)
    if args.command in ON_ROOT:
        return ON_ROOT[args.command](args, root, llm_factory)
    store = open_project(root / "projects", args.project)
    return ON_PROJECT[args.command](args, store, root, llm_factory)


def main(argv: Sequence[str] | None = None, *, llm_factory: LLMFactory | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _dispatch(args, llm_factory or _default_llm)
    except (
        TraceStoreError,
        ResumeError,
        AuthError,
        CalibrationError,
        LifecycleError,
        RenderError,
        LLMError,
        QaOutputInvalidError,
        *KB_ERRORS,
        *LIBRARY_ERRORS,
        *REVIEW_ERRORS,
        *BENCH_ERRORS,
        *LESSON_ERRORS,
        OSError,
        ValueError,
    ) as exc:
        sys.stderr.write(f"masterba: error: {exc}\n")
        return 1
