"""The built-in Markdown templates, generated from the catalog (spec 32 section 2).

`python -m masterba.rendering.md_shells` writes `templates/default/<TYPE>.md`; a test fails when
the committed files drift from `default_markdown_template`.
"""

import sys
from pathlib import Path

from masterba.models.enums import DiagramKind, DocType
from masterba.rendering.catalog import (
    COVER_ROWS,
    JUDGEMENT_CHOICES,
    NOT_RUN,
    TOTAL,
    DocSpec,
    SheetSpec,
    doc_spec,
)
from masterba.rendering.md_template import CASES_COUNT, ITEMS
from masterba.rendering.preview import DIAGRAM_SHEETS

NO_ROWS = "（該当する項目はありません。）"
COVER_HEADERS = ("項目", "内容")
TRACE_KEY = "trace"
REPO_TEMPLATES = Path(__file__).resolve().parents[3] / "templates"


def _value(source: str, value_map: str | None = None) -> str:
    return f"{{{{{source}|{value_map}}}}}" if value_map else f"{{{{{source}}}}}"


def _table_head(headers: list[str]) -> list[str]:
    return ["| " + " | ".join(headers) + " |", "|" + "|".join(" --- " for _ in headers) + "|"]


def _rows(sheet: SheetSpec, source: str, where: str = "") -> list[str]:
    columns = [c for c in sheet.columns if c.field is not None]
    cells = [_value(c.field or "", c.value_map) for c in columns]
    condition = f' where="{where}"' if where else ""
    return [
        f'<!-- rows {source}{condition} empty="{NO_ROWS}" -->',
        *_table_head([c.header for c in columns]),
        "| " + " | ".join(cells) + " |",
        "<!-- /rows -->",
    ]


def _kinds_for(doc_type: DocType, key: str) -> list[DiagramKind]:
    return [k for k, sheet in DIAGRAM_SHEETS.get(doc_type, {}).items() if sheet == key]


def _diagrams(doc_type: DocType, key: str, empty: str | None = None) -> list[str]:
    kinds = _kinds_for(doc_type, key)
    if not kinds:
        return [f"> {empty}"] if empty else []
    names = ",".join(k.value for k in kinds)
    return [f'{{{{diagrams {names} empty="> {empty}"}}}}' if empty else f"{{{{diagrams {names}}}}}"]


def _sheet(spec: DocSpec, sheet: SheetSpec) -> list[str]:
    lines = [f"## {sheet.name}", ""]
    if sheet.section is not None:
        key = sheet.section.value
        return [*lines, f"{{{{section {key}}}}}", "", f"{{{{sources {key}}}}}"]
    if sheet.is_toc:
        rows = [f"| {n} | {s.name} | {s.summary} |" for n, s in enumerate(spec.sheets, start=1)]
        return [*lines, *_table_head(["No.", "シート名", "記載内容"]), *rows]
    if sheet.is_progress:
        rows = [f"| {label} | 0 |" for label in JUDGEMENT_CHOICES]
        rows += [f"| {NOT_RUN} | {_value(CASES_COUNT)} |", f"| {TOTAL} | {_value(CASES_COUNT)} |"]
        return [*lines, *_table_head(["判定", "件数"]), *rows]
    if sheet.is_placeholder:
        return [*lines, *_diagrams(spec.doc_type, sheet.key, sheet.note or "")]
    if sheet.note:
        lines += [f"> {sheet.note}", ""]
    if sheet.source is not None:
        lines += _rows(sheet, sheet.source)
    else:
        lines += _rows(sheet, ITEMS, ",".join(f"{k}={v}" for k, v in sheet.where))
    if sheet.key == TRACE_KEY:
        lines += ["", "{{trace_diagram}}"]
    extra = _diagrams(spec.doc_type, sheet.key)
    return [*lines, *([""] if extra else []), *extra]


def default_markdown_template(doc_type: DocType) -> str:
    """The built-in template of a type: what spec 31 prints, as a template."""
    spec = doc_spec(doc_type)
    lines = [
        "---",
        f"document: {_value('$document.id')}",
        f"type: {_value('$document.type')}",
        f"version: {_value('$document.version')}",
        f"status: {_value('$document.status')}",
        f"title: {_value('$document.title')}",
        "---",
        "",
        f"# {_value('$document.title')}",
        "",
        *_table_head(list(COVER_HEADERS)),
        *(f"| {label} | {_value(source, vmap)} |" for label, source, vmap in COVER_ROWS),
    ]
    for sheet in spec.sheets:
        if sheet.is_cover:
            continue
        lines += ["", *_sheet(spec, sheet)]
    return "\n".join(lines) + "\n"


def write_defaults(root: Path = REPO_TEMPLATES) -> list[Path]:
    written: list[Path] = []
    for doc_type in DocType:
        path = root / "default" / f"{doc_type.value}.md"
        path.write_text(default_markdown_template(doc_type), encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":  # pragma: no cover
    for path in write_defaults():
        sys.stdout.write(f"{path}\n")
