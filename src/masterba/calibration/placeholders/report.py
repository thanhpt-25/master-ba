"""Analyse a template and write its placeholder report (spec 58 section 7)."""

from pathlib import Path

from masterba.calibration.placeholders.agent import classify_by_model
from masterba.calibration.placeholders.classify import classify_by_code, counts_of
from masterba.calibration.placeholders.docx import docx_candidates
from masterba.calibration.placeholders.models import (
    PlaceholderKind,
    PlaceholderReport,
)
from masterba.calibration.placeholders.xlsx import xlsx_candidates
from masterba.calibration.profile import CalibrationError
from masterba.guard import Masker, scan_file, summary
from masterba.llm import LLM
from masterba.models.enums import DocType

KIND_LABELS = {
    PlaceholderKind.EXISTING_FIELD: "existing field",
    PlaceholderKind.DOCUMENT_INFO: "document info",
    PlaceholderKind.MANUAL: "filled by hand",
    PlaceholderKind.NEW_CONTENT: "new content",
    PlaceholderKind.FIXED_TEXT: "fixed text",
}


def analyze_template(
    path: Path,
    doc_type: DocType,
    *,
    llm: LLM | None = None,
    model: str | None = None,
    accept_injection: bool = False,
) -> PlaceholderReport:
    """Candidates and their classes; the file is only read.

    Text that reads like instructions to a model (spec 65) is listed in the report, and the model
    is not asked until a person passes `accept_injection`.
    """
    suffix = path.suffix.lower()
    if suffix in {".xlsx", ".xlsm", ".xls"}:
        candidates, warnings, _ = xlsx_candidates(path, doc_type)
        kind = "xlsx"
    elif suffix in {".docx", ".docm", ".doc"}:
        candidates, warnings = docx_candidates(path)
        kind = "docx"
    else:
        raise CalibrationError("a template must be an .xlsx or a .docx file")
    classes = classify_by_code(candidates, doc_type)
    report = PlaceholderReport(
        template=path.name,
        format=kind,  # type: ignore[arg-type]
        doc_type=doc_type,
        candidates=candidates,
        classes=classes,
        warnings=warnings,
    )
    found = scan_file(path.name, path.read_bytes())
    if found:
        report = report.model_copy(update={"injections": [f.describe() for f in found]})
    if llm is not None and found and not accept_injection:
        report = report.model_copy(
            update={
                "message": "the model was not asked: the template holds text that reads like "
                f"instructions to a model ({summary(found, 1)}); read it, then run again with "
                "--accept-injection"
            }
        )
    elif llm is not None:
        outcome = classify_by_model(llm, candidates, classes, doc_type)
        report = report.model_copy(
            update={
                "classes": outcome.classes,
                "classified_by": "model" if outcome.used_model else "code",
                "model": model,
                "message": outcome.message,
                "notes": outcome.notes,
                "tokens": outcome.tokens,
            }
        )
    counts = counts_of(report.classes)
    return report.model_copy(
        update={"counts": counts, "new_content": counts[PlaceholderKind.NEW_CONTENT]}
    )


def redacted(report: PlaceholderReport) -> PlaceholderReport:
    """The report as written to disk: every finding of the guard replaced (spec 30)."""
    masker = Masker()
    candidates = [
        c.model_copy(
            update={
                "label": masker.redact(c.label),
                "sample": masker.redact(c.sample),
                "context": masker.redact(c.context),
            }
        )
        for c in report.candidates
    ]
    classes = [c.model_copy(update={"reason": masker.redact(c.reason)}) for c in report.classes]
    return report.model_copy(
        update={
            "candidates": candidates,
            "classes": classes,
            "notes": [masker.redact(n) for n in report.notes],
            "warnings": [masker.redact(w) for w in report.warnings],
        }
    )


def _cell(text: str | None) -> str:
    return (text or "").replace("|", "\\|").replace("\n", " ")


def report_markdown(report: PlaceholderReport) -> str:
    by_id = {c.id: c for c in report.candidates}
    who = f"the model {report.model}" if report.classified_by == "model" else "code"
    lines = [
        f"# Placeholder report: {report.template}",
        "",
        f"- Document type: {report.doc_type.value}",
        f"- Format: {report.format}",
        f"- Classified by: {who}",
        f"- Candidates: {len(report.candidates)}",
        f"- New content fields: {report.new_content}",
    ]
    if report.message:
        lines.append(f"- Note: {report.message}")
    if report.tokens.input or report.tokens.output:
        lines.append(
            f"- Tokens: {report.tokens.input} input ({report.tokens.cached} cached), "
            f"{report.tokens.output} output"
        )
    lines += ["", "## Counts", "", "| Kind | Count |", "|---|---|"]
    lines += [f"| {KIND_LABELS[k]} | {report.counts.get(k, 0)} |" for k in PlaceholderKind]
    new = [c for c in report.classes if c.kind is PlaceholderKind.NEW_CONTENT]
    lines += ["", "## New content", ""]
    if new:
        lines += ["| Key | Label | Location | Type | Required |", "|---|---|---|---|---|"]
        for item in new:
            found = by_id[item.candidate]
            lines.append(
                f"| {item.proposed_key} | {_cell(found.label)} | {_cell(found.location)} "
                f"| {item.value_type} | {'yes' if item.required else 'no'} |"
            )
    else:
        lines.append("None: every place the template asks for is already written or filled.")
    lines += [
        "",
        "## Candidates",
        "",
        "| Id | Location | Label | Signals | Kind | Field / source / key | Reason |",
        "|---|---|---|---|---|---|---|",
    ]
    classes = {c.candidate: c for c in report.classes}
    for found in report.candidates:
        item = classes[found.id]
        target = item.field or item.source or item.proposed_key or ""
        signals = ", ".join(s.value for s in found.signals)
        lines.append(
            f"| {found.id} | {_cell(found.location)} | {_cell(found.label)} | {signals} "
            f"| {KIND_LABELS[item.kind]} | {_cell(target)} | {_cell(item.reason)} |"
        )
    sections = (
        ("Text that reads like instructions to a model", report.injections),
        ("Warnings", report.warnings),
        ("Notes", report.notes),
    )
    for title, entries in sections:
        if entries:
            lines += ["", f"## {title}", ""] + [f"- {_cell(e)}" for e in entries]
    return "\n".join(lines) + "\n"


def write_report(report: PlaceholderReport, out: Path) -> tuple[Path, Path]:
    """`<stem>.placeholders.json` and `.md` in `out`, redacted."""
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(report.template).stem
    safe = redacted(report)
    json_path = out / f"{stem}.placeholders.json"
    md_path = out / f"{stem}.placeholders.md"
    json_path.write_text(safe.model_dump_json(indent=2) + "\n", encoding="utf-8")
    md_path.write_text(report_markdown(safe), encoding="utf-8")
    return json_path, md_path
